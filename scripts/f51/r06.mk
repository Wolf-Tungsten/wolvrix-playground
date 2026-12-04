SHELL := /bin/bash
.DEFAULT_GOAL := regen

R06_SCRIPTS := $(abspath $(dir $(lastword $(MAKEFILE_LIST))))
ROOT := $(abspath $(R06_SCRIPTS)/../..)
ARCHIVE := $(ROOT)/ptmp/firrtl-ingest
F51 := $(ARCHIVE)/F51
ROUND := $(F51)/rounds/R06
CANDIDATES := $(F51)/candidate
PACKAGE := $(F51)/rounds/R03/compiler/compiler-package
GATE_IDENTITY := $(F51)/frontier/complete/model/generation-identity.json
F50_SOURCES := $(ARCHIVE)/F50/complete/sources.json
F50_IDENTITY := $(ARCHIVE)/F50/complete/model/generation-identity.json
BUILD_LOCK := $(F51)/locks/build.lock
R06_COMPILE_LOCK := $(ROUND)/build/compile.lock
PYTHON ?= $(ROOT)/.venv/bin/python
TOOLCHAIN ?= $(abspath $(ROOT)/../LLVM-22.1.2-Linux-X64/bin)/
JOBS ?= 10
BUILD_CPUS ?= 8-15,24-31
FLATTEN_THREADS ?= 8

export WOLF_ENV_SOURCED := 1
export PYTHONDONTWRITEBYTECODE := 1
export WOLVRIX_GRHSIM_PERF := 0
export WOLVRIX_GRHSIM_SN_TIMING := 0
export WOLVRIX_GRHSIM_WAVEFORM := 0

.PHONY: regen generate verify-c32 verify-c16
.PRECIOUS: $(ROUND)/build/c%/generated
regen: verify-c32 verify-c16
generate: $(ROUND)/build/c32/generated $(ROUND)/build/c16/generated
verify-c32 verify-c16: verify-%: $(CANDIDATES)/%/qualification.json

$(ROUND)/build/input-sources.json: $(F50_SOURCES)
	@mkdir -p "$(@D)"
	@jq '.firrtl_options.lower_threads = 4' "$<" > "$@.new"
	@mv "$@.new" "$@"

$(ROUND)/build/c%/generated: $(ROUND)/build/input-sources.json
	@test -s "$(PACKAGE)/wolvrix/_wolvrix.so"
	@test -s "$(PACKAGE)/wolvrix/libwolvrix-lib.so"
	@jq -e --arg root "$(PACKAGE)/wolvrix/" \
	    '.loaded_libraries | length == 2 and all(.[]; .path | startswith($$root))' "$(GATE_IDENTITY)" > /dev/null
	@jq -r '.loaded_libraries[] | "\(.sha256)  \(.path)"' "$(GATE_IDENTITY)" | sha256sum --check --status
	@mkdir -p "$(CANDIDATES)/c$*/tmp" "$(@D)"
	+@set -e; candidate="$(CANDIDATES)/c$*"; \
	    if [[ ! -s "$$candidate/model/generation-identity.json" || ! -s "$$candidate/xiangshan_grhsim.json" ]]; then \
	        env TMPDIR="$$candidate/tmp" PYTHONPATH="$(PACKAGE)" \
	            /usr/bin/time -v -o "$(@D)/regen.time" flock -s "$(BUILD_LOCK)" \
	            $(MAKE) --no-print-directory -C "$(ROOT)" xs_firrtl_grhsim \
	            PYTHON="$(PYTHON) -S" SKIP_PY_INSTALL=1 XS_GRHSIM_SCRIPT="$(R06_SCRIPTS)/regen.py" \
	            XS_FIRRTL_BUILD="$$candidate" XS_LOG_DIR="$(@D)" RUN_ID=f51-regen \
	            XS_FIRRTL_STAGE_LOG="$(@D)/stages.jsonl" XS_FIRRTL_SOURCES_MANIFEST="$<" \
	            XS_FIRRTL_SIMULATION_MODEL=event XS_FIRRTL_FLATTEN_THREADS="$(FLATTEN_THREADS)" \
	            XS_FIRRTL_GENERATION_TIMEOUT=30m XS_GRHSIM_MAX_SUPERNODE_NODES="$*" \
	            XS_GRHSIM_MERGE_WHEN_SIZE=5 XS_GRHSIM_ROUNDTRIP_VERIFY=0 \
	            XS_GRHSIM_INSPECTION_ARTIFACTS=0 XS_GRHSIM_STORE_GRH_CHECKPOINTS=1 \
	            GRHSIM_CPP_ENABLE= GRHSIM_CPP_DISABLE= > "$(@D)/regen.log" 2>&1; \
	    fi
	@test -s "$(CANDIDATES)/c$*/model/nba-stats.json"
	@test -s "$(CANDIDATES)/c$*/model/grhsim_SimTop_activity_gate_masks.cpp"
	@jq -e --slurpfile frozen "$(F50_IDENTITY)" --slurpfile gate "$(GATE_IDENTITY)" \
	    --argjson capacity "$*" \
	    '$(R06_PROVENANCE)' \
	    "$(CANDIDATES)/c$*/model/generation-identity.json" > "$(@D)/provenance-check.log"
	@jq -e --slurpfile frozen "$(F50_SOURCES)" \
	    '.firrtl_options.lower_threads == 4 and del(.firrtl_options.lower_threads) == ($$frozen[0] | del(.firrtl_options.lower_threads))' \
	    "$(CANDIDATES)/c$*/sources.json" >> "$(@D)/provenance-check.log"
	@touch "$@"

R06_PROVENANCE = .kind == "original-firrtl-mixed" and .emit.model == "event" and \
    .configuration.flow.max_supernode_nodes == $$capacity and .configuration.flow.merge_when_size == 5 and \
    .loaded_libraries == $$gate[0].loaded_libraries and \
    (.emit.options | del(.execution_counters)) == ($$gate[0].emit.options | del(.execution_counters)) and \
    ([.inputs | to_entries[] | select(.key != "sources_manifest") | [.key, .value.sha256]]) == \
    ([$$frozen[0].inputs | to_entries[] | select(.key != "sources_manifest") | [.key, .value.sha256]])

F49_MAKE = $(MAKE) --no-print-directory -f "$(R06_SCRIPTS)/../f49/Makefile" \
	F49_COMPLETE_BUILD="$(@D)" F49_COMPLETE_LOG="$(ROUND)/build/$*" \
	F49_REFERENCE="$(F51)/reference/complete" PYTHON="$(PYTHON)" \
	F49_CLANG_BIN="$(TOOLCHAIN)" JOBS="$(JOBS)" BUILD_CPUS="$(BUILD_CPUS)"

$(CANDIDATES)/%/qualification.json: $(ROUND)/build/%/generated
	+@env TMPDIR="$(@D)/tmp" flock "$(R06_COMPILE_LOCK)" \
	    $(F49_MAKE) complete-compile > "$(ROUND)/build/$*/compile.log" 2>&1
	+@env TMPDIR="$(@D)/tmp" $(F49_MAKE) complete-trace > "$(ROUND)/build/$*/trace.log" 2>&1
	+@env TMPDIR="$(@D)/tmp" $(F49_MAKE) complete-compare > "$(ROUND)/build/$*/verify.log" 2>&1
	@set -e; checkpoint=$$(sha256sum "$(@D)/xiangshan_grhsim.json"); \
	    emulator=$$(sha256sum "$(@D)/emu/grhsim-compile/emu"); \
	    printf '%s\n' R06 > "$(@D)/round-id"; \
	    jq -n --arg checkpoint "$${checkpoint%% *}" --arg emulator "$${emulator%% *}" \
	        '{kind: "regen", sha256: {checkpoint: $$checkpoint, emulator: $$emulator}}' > "$@.new"; \
	    mv "$@.new" "$@"

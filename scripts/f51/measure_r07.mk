R07_SCRIPTS := $(abspath $(dir $(lastword $(MAKEFILE_LIST))))
include $(R07_SCRIPTS)/../f49/Makefile
include $(R07_SCRIPTS)/build.mk
.DEFAULT_GOAL := r07-run

R07_F51 := $(ROOT)/ptmp/firrtl-ingest/F51
R07_ARCHIVE := $(R07_F51)/rounds/R07
ROUND ?= R07
VARIANT ?=
R07_ROUND := $(R07_F51)/rounds/$(ROUND)
R07_SOURCE := $(R07_ARCHIVE)/wolvrix
R07_BASE := $(R07_ROUND)/r03-baseline
R07_BASE_SOURCE ?= $(firstword $(foreach build,$(R07_F51)/frontier/complete $(R07_F51)/previous/complete,\
    $(if $(filter R03,$(file <$(build)/round-id)),$(build))))
R07_BASE_COMPILER := $(R07_F51)/rounds/R03/compiler/source.json
R07_BASE_PROVENANCE := $(R07_BASE)/compiler-source.txt
R07_CHECKPOINT := $(R07_BASE)/xiangshan_grhsim.json
R07_BASE_BIN := $(R07_BASE)/emu
R07_COMPILER := $(R07_ARCHIVE)/compiler
R07_PACKAGE := $(R07_COMPILER)/compiler-package
R07_OFF := $(R07_ROUND)/macro-off
R07_BUILD := $(R07_ROUND)/counting
R07_OUTPUT := $(R07_ROUND)/codex
R07_RUN_ID := f51-$(shell tr '[:upper:]' '[:lower:]' <<< "$(ROUND)")-counting
R07_RUN_TIMEOUT ?= 900s
R07_REFERENCE := $(R07_F51)/reference/complete
R07_CLANG := CC="$(F49_CC)" CXX="$(F49_CXX)"
R07_ROOT_MAKE = $(MAKE) --no-print-directory -C "$(ROOT)"

ifneq ($(strip $(VARIANT)),)
R07_BASE := $(R07_F51)/candidate/$(VARIANT)
R07_CHECKPOINT := $(R07_BASE)/xiangshan_grhsim.json
R07_BASE_BIN := $(R07_BASE)/emu/grhsim-compile/emu
R07_OFF := $(R07_ROUND)/macro-off/$(VARIANT)
R07_BUILD := $(R07_ROUND)/counting/$(VARIANT)
R07_OUTPUT := $(R07_ROUND)/codex/counting/$(VARIANT)
R07_COMPILER_IDENTITY := $(R07_ARCHIVE)/counting/model/generation-identity.json
R07_PREPARED := $(R07_OUTPUT)/compiler-source.txt
R07_SUMMARY := $(R07_SCRIPTS)/measure_r07_variant.py
R07_SUMMARY_ARGS := --r07-tools "$(R07_ARCHIVE)/codex" \
    --qualification "$(R07_BASE)/qualification.json" --baseline "$(R07_ARCHIVE)/codex/summary.json"
else
R07_PREPARED := $(R07_BASE)/prepared
R07_SUMMARY := $(R07_ARCHIVE)/codex/summarize.py
R07_SUMMARY_ARGS := --reproduce 'r07-snapshot r07-compiler r07-emit r07-identity r07-build r07-run r07-summary JOBS=$(JOBS)'
endif

R07_BIN := $(R07_BUILD)/emu/grhsim-compile/emu
R07_IDENTITY := $(R07_OUTPUT)/macro-off-comparison.txt
R07_RUN_LOG := $(R07_BUILD)/xs_grhsim_$(R07_RUN_ID).log
R07_COUNTER_PREFIX := $(R07_BUILD)/schedule
R07_EMIT = env TMPDIR="$(@D)/tmp" PYTHONPATH="$(R07_PACKAGE)" taskset -c "$(BUILD_CPUS)" \
    $(R07_ROOT_MAKE) reemit_grhsim PYTHON="$(PYTHON) -S" SKIP_PY_INSTALL=1 \
    GRHSIM_REEMIT_MODEL="$(R07_CHECKPOINT)" GRHSIM_REEMIT_FLOW="$(@D)" \
    GRHSIM_CPP_DISABLE=inline-supernodes GRHSIM_CPP_ENABLE='guard-compute-batches guard-write-arguments' $(TUNING_LIMITS)

# Invoke these targets under F51/locks/build.lock.
export WOLF_ENV_SOURCED := 1
export PYTHONDONTWRITEBYTECODE := 1

.PHONY: r07-snapshot r07-compiler r07-emit r07-identity r07-build r07-run r07-summary
ifneq ($(strip $(VARIANT)),)
r07-snapshot r07-compiler: $(R07_PREPARED)

$(R07_PREPARED): $(R07_BASE)/qualification.json $(R07_COMPILER)/source-revision.txt $(R07_COMPILER)/source.patch $(R07_COMPILER_IDENTITY)
	@set -euo pipefail; \
	    test "$$(cat "$(R07_BASE)/round-id")" = "$(ROUND)"; \
	    jq -e --argjson capacity "$(patsubst c%,%,$(VARIANT))" \
	        '.configuration.flow.max_supernode_nodes == $$capacity' "$(R07_BASE)/model/generation-identity.json" >/dev/null; \
	    head=$$(git -C "$(ROOT)/wolvrix" rev-parse HEAD); \
	    test "$$(git -C "$(ROOT)/wolvrix" rev-parse --short=7 "$$head")" = 5ed22b2; \
	    parent=$$(cat "$(R07_COMPILER)/source-revision.txt"); \
	    test "$$(git -C "$(ROOT)/wolvrix" rev-parse "$$head^1")" = "$$parent"; \
	    git -C "$(ROOT)/wolvrix" diff --binary "$$parent" "$$head" | cmp - "$(R07_COMPILER)/source.patch"; \
	    git -C "$(R07_SOURCE)" diff --quiet "$$head" --ignore-submodules=none; \
	    test -z "$$(git -C "$(R07_SOURCE)" ls-files --others --exclude-standard)"; \
	    jq -r '.loaded_libraries[] | "\(.sha256)  \(.path)"' "$(R07_COMPILER_IDENTITY)" | sha256sum --check --status; \
	    mkdir -p "$(@D)"; \
	    printf 'Archived R07 compiler source %s plus its recorded patch matches %s\n' "$$parent" "$$head" > "$@"
else
r07-snapshot: $(R07_BASE)/prepared $(R07_BASE_PROVENANCE)

$(R07_BASE)/prepared:
	@test "$$(cat "$(R07_BASE_SOURCE)/round-id")" = R03
	@mkdir -p "$(R07_BASE)"
	@cp -al "$(R07_BASE_SOURCE)/model" "$(R07_BASE)/model"
	@ln "$(R07_BASE_SOURCE)/emu/grhsim-compile/emu" "$(R07_BASE_BIN)"
	@ln "$(R07_F51)/frozen/complete/xiangshan_grhsim.json" "$(R07_CHECKPOINT)"
	@cp "$(R07_BASE_SOURCE)/qualification.json" "$(R07_BASE)/qualification.json"
	@set -o pipefail; sha256sum "$(R07_BASE_BIN)" "$(R07_CHECKPOINT)" > "$(R07_BASE)/sha256sums"; \
	    jq -er '"\(.sha256.emulator)  $(R07_BASE_BIN)\n\(.sha256.checkpoint)  $(R07_CHECKPOINT)"' \
	        "$(R07_BASE)/qualification.json" | diff -u - "$(R07_BASE)/sha256sums"
	@touch "$@"

$(R07_BASE_PROVENANCE): $(R07_BASE)/prepared $(R07_BASE_COMPILER)
	@set -euo pipefail; \
	    parent=$$(jq -er '.head' "$(R07_BASE_COMPILER)"); \
	    revision=$$(git -C "$(R07_SOURCE)" rev-parse '77a4d3c^{commit}'); \
	    test "$$(git -C "$(R07_SOURCE)" rev-parse "$$revision^1")" = "$$parent"; \
	    hash=$$(git -C "$(R07_SOURCE)" diff --binary "$$parent" "$$revision" | \
	        perl -0777 -pe 's/\A\s+|\s+\z//g' | sha256sum | cut -d ' ' -f 1); \
	    jq -e --arg hash "$$hash" '.diff_sha256 == $$hash and .untracked == {}' "$(R07_BASE_COMPILER)" >/dev/null; \
	    printf 'R03 source revision %s plus patch %s matches %s\n' "$$parent" "$$hash" "$$revision" > "$@"

r07-compiler:
	@test "$$(git -C "$(R07_SOURCE)" rev-parse --short=7 HEAD)" = 77a4d3c
	@git -C "$(R07_SOURCE)" submodule update --init --recursive
	@mkdir -p "$(R07_COMPILER)/tmp"
	@test -d "$(R07_COMPILER)/ccache" || cp -a --reflink=auto "$(R07_F51)/compiler-cache/ccache" "$(R07_COMPILER)/ccache"
	+@env TMPDIR="$(R07_COMPILER)/tmp" CCACHE_TEMPDIR="$(R07_COMPILER)/tmp" CCACHE_DIR="$(R07_COMPILER)/ccache" \
	    $(MAKE) --no-print-directory -f "$(R07_SCRIPTS)/measure_r07.mk" _f51-compiler \
	    WOLVRIX_DIR="$(R07_SOURCE)" F51_COMPILER="$(R07_COMPILER)" F51_COMPILER_BUILD="$(R07_COMPILER)/skbuild" \
	    F51_BUILD_CACHE="$(R07_COMPILER)/ccache" F49_COMPLETE_PACKAGE="$(R07_PACKAGE)" \
	    > "$(R07_COMPILER)/make.log" 2>&1
	@git -C "$(R07_SOURCE)" rev-parse HEAD > "$(R07_COMPILER)/source-revision.txt"
	@git -C "$(R07_SOURCE)" diff --binary HEAD > "$(R07_COMPILER)/source.patch"
endif

$(R07_OFF)/emitted $(R07_BUILD)/emitted: $(R07_PREPARED) $(R07_PACKAGE)/wolvrix/libwolvrix-lib.so
	@mkdir -p "$(@D)/tmp"
	+@WOLVRIX_GRHSIM_EMIT_SCHEDULE_COUNTS="$(if $(filter $(R07_BUILD),$(@D)),clock)" \
	    /usr/bin/time -v -o "$(@D)/reemit.time" $(R07_EMIT) GRHSIM_REEMIT_OVERWRITE=1 > "$(@D)/reemit.make.log" 2>&1
	@touch "$@"

r07-emit: $(R07_OFF)/emitted $(R07_BUILD)/emitted

r07-identity: $(R07_IDENTITY)

$(R07_IDENTITY): $(R07_OFF)/emitted $(if $(VARIANT),$(R07_PREPARED),$(R07_BASE_PROVENANCE))
	@mkdir -p "$(@D)"
ifneq ($(strip $(VARIANT)),)
	@LC_ALL=C diff -qr --exclude=generation-identity.json --exclude='*.o' --exclude='*.a' --exclude='*.pch' \
	    "$(R07_BASE)/model" "$(R07_OFF)/model" > "$(R07_OUTPUT)/macro-off.diff" || test "$$?" -eq 1
	@set -euo pipefail; \
	    for model in "$(R07_BASE)/model" "$(R07_OFF)/model"; do \
	        jq -c '.compute_functions' "$$model/manifest.json" | sha256sum; \
	    done > "$(R07_OUTPUT)/macro-off-compute-functions.sha256"; \
	    test "$$(sort -u "$(R07_OUTPUT)/macro-off-compute-functions.sha256" | wc -l)" -eq 1
	@{ cat "$(R07_PREPARED)"; \
	    printf '%s\n' 'Original generation and macro-off checkpoint re-emission have the same Compute manifest.' \
	        'File differences are recorded in macro-off.diff.'; } > "$@"
else
	@LC_ALL=C diff -qr --exclude=generation-identity.json --exclude='*.o' --exclude='*.a' --exclude='*.pch' \
	    "$(R07_BASE)/model" "$(R07_OFF)/model" > "$(R07_OUTPUT)/macro-off.diff"
	@{ find "$(R07_OFF)/model" -type f \( -name '*.cpp' -o -name '*.hpp' \) -printf . | wc -c | \
	    awk '{print $$1, "generated C++ files byte-identical to the R03 event-gate baseline"}'; \
	    cat "$(R07_BASE_PROVENANCE)"; } > "$@"
endif

r07-build: $(R07_BIN)

$(R07_BIN): $(R07_BUILD)/emitted
	+@env TMPDIR="$(R07_BUILD)/tmp" $(R07_ROOT_MAKE) xs_firrtl_harness_inputs \
	    PYTHON="$(PYTHON)" XS_FIRRTL_BUILD="$(R07_BUILD)" XS_FIRRTL_SOURCES_MANIFEST="$(F49_COMPLETE_SOURCES)" \
	    XS_FIRRTL_SIMULATION_MODEL=event XS_FIRRTL_HARNESS_SOURCE="$(F49_GENERATED_SRC)" $(R07_CLANG) \
	    > "$(R07_BUILD)/harness.make.log" 2>&1
	+@env TMPDIR="$(R07_BUILD)/tmp" taskset -c "$(BUILD_CPUS)" \
	    /usr/bin/time -v -o "$(R07_BUILD)/compile.time" \
	    $(R07_ROOT_MAKE) -j$(JOBS) _xs_grhsim_build_emu \
	    XS_GRHSIM_BUILD="$(R07_BUILD)" XS_GRHSIM_EMIT_CPP_DIR="$(R07_BUILD)/model" \
	    XS_DIFFTEST_GEN_DIR="$(R07_BUILD)/harness-inputs/generated-src" THIS_MAKEFILE="$(R07_BUILD)/harness-inputs/build-identity.json" \
	    XS_VM_BUILD_JOBS="$(JOBS)" GRHSIM_MODEL_MAKE_J= EMU_THREADS=0 \
	    EMU_OPTIMIZE="-std=c++20 -O3 -march=native -fno-strict-aliasing" \
	    WOLVRIX_GRHSIM_PERF=1 WOLVRIX_GRHSIM_SN_TIMING=0 WOLVRIX_GRHSIM_WAVEFORM=0 $(TUNING_NO_PGO) $(R07_CLANG) \
	    > "$(R07_BUILD)/compile.make.log" 2>&1
	@sha256sum "$@" > "$(R07_BUILD)/binary.sha256"

r07-run: $(R07_BUILD)/verified

$(R07_BUILD)/verified: $(R07_BIN)
	@rm -f "$(R07_COUNTER_PREFIX).nodes.tsv" "$(R07_COUNTER_PREFIX).rounds.tsv"
	+@env TMPDIR="$(R07_BUILD)/tmp" /usr/bin/time -v -o "$(R07_BUILD)/run.time" $(F49_RUN) $(F49_COMMON_RUN) \
	    XS_FIRRTL_BUILD="$(R07_BUILD)" XS_LOG_DIR="$(R07_BUILD)" RUN_ID="$(R07_RUN_ID)" XS_COMMIT_TRACE=1 \
	    XS_EMU_PREFIX="timeout --signal=KILL $(R07_RUN_TIMEOUT) taskset -c $(CPU) env -u EMU_PHASE_TIMING EMU_RUNTIME_PROFILE=1 WOLVRIX_GRHSIM_SCHEDULE_PREFIX=$(R07_COUNTER_PREFIX) $(F49_LAUNCH) stdbuf -oL -eL" \
	    > "$(R07_BUILD)/run.make.log" 2>&1
	@test -s "$(R07_COUNTER_PREFIX).nodes.tsv" && test -s "$(R07_COUNTER_PREFIX).rounds.tsv"
	@$(F49_PYTHON) "$(F49_SCRIPTS)/models.py" verify-complete \
	    "$(R07_RUN_LOG)" "$(R07_REFERENCE)" "$(R07_BUILD)/correctness.json"
	@touch "$@"

r07-summary: $(R07_BUILD)/verified $(R07_IDENTITY)
	@set -euo pipefail; \
	    for model in "$(R07_BASE)/model" "$(R07_BUILD)/model"; do \
	        jq -c '.compute_functions' "$$model/manifest.json" | sha256sum; \
	    done > "$(R07_OUTPUT)/compute-functions.sha256"; \
	    test "$$(sort -u "$(R07_OUTPUT)/compute-functions.sha256" | wc -l)" -eq 1
	@$(F49_PYTHON) "$(R07_SUMMARY)" \
	    --manifest "$(R07_BUILD)/model/manifest.json" --checkpoint "$(R07_CHECKPOINT)" \
	    --build "$(R07_BUILD)" --run-log "$(R07_RUN_LOG)" --symbols-elf "$(R07_BASE_BIN)" \
	    --identity "$(R07_IDENTITY)" --output "$(R07_OUTPUT)" --profile-prefix "$(R07_COUNTER_PREFIX)" \
	    $(R07_SUMMARY_ARGS)

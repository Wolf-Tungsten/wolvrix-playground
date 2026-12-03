F49_SCRIPTS := $(abspath $(dir $(lastword $(MAKEFILE_LIST))))
F48_SCRIPTS := $(abspath $(F49_SCRIPTS)/../f48)
F49_WORK ?= $(ROOT)/ptmp/firrtl-ingest/F49
F49_ROUNDS_DIR ?= $(F49_WORK)/rounds
F49_INPUTS ?= $(F49_WORK)/inputs
F49_IDENTITY ?= $(F49_WORK)/identity.json
F49_FROZEN ?= $(F49_WORK)/frozen/complete
F49_SINGLE_CLOCK_FROZEN ?= $(F49_WORK)/frozen/single-clock
F49_REFERENCE ?= $(F49_WORK)/reference/complete
F49_SINGLE_CLOCK_REFERENCE ?= $(F49_WORK)/reference/single-clock
F49_GENERATED_SRC ?= $(F49_INPUTS)/generated-src/grh
F49_SINGLE_CLOCK_HARNESS ?= $(F49_INPUTS)/harness-inputs
GRH_BUILD ?= $(F49_WORK)/frontier/single-clock
GSIM_BUILD ?= $(F49_WORK)/gsim
RTL_BUILD ?= $(F49_INPUTS)/rtl-build
F49_GSIM_LOG ?= $(GSIM_BUILD)/coremark-50k.log
F49_GSIM_REFERENCE ?= $(GSIM_BUILD)/coremark-50k.json
LOCK ?= $(F49_WORK)/locks/cpu$(CPU).lock
CPU ?= $(shell "$(PYTHON)" "$(F49_SCRIPTS)/machine.py" --measurement-cpu)
BUILD_CPUS ?= $(shell "$(PYTHON)" "$(F49_SCRIPTS)/machine.py" --exclude "$(CPU)")
JOBS ?= 12
include $(F49_SCRIPTS)/../f47/Makefile
.DEFAULT_GOAL := r00a-generate

F49_ROUND ?= $(F49_WORK)/rounds/R00f
F49_BUILD ?= $(F49_WORK)/frontier/complete
F49_LOG ?= $(F49_ROUND)/codex
F49_COMPILER_DIR := $(F49_ROUND)/tmp/compiler
F49_COMPILER_PACKAGE := $(F49_COMPILER_DIR)/compiler-package
F49_SOURCES ?= $(F49_INPUTS)/event-sources.json
F49_SINGLE_CLOCK_SOURCES ?= $(F49_INPUTS)/single-clock-sources.json
F49_REEMIT := $(F49_ROUND)/tmp/reemit
F49_EMIT_SWITCHES := GRHSIM_CPP_DISABLE=inline-supernodes \
    GRHSIM_CPP_ENABLE='commit-dirty-hints precise-scalar-shadows hoist-commit-word-enable group-commit-events guard-compute-batches unroll-sibling-marking guard-write-arguments split-sibling-marking'
F49_ENV := F49_WORK="$(F49_WORK)" F49_ROUNDS_DIR="$(F49_ROUNDS_DIR)" F49_IDENTITY="$(F49_IDENTITY)" \
    F49_REFERENCE="$(F49_REFERENCE)" F49_SINGLE_CLOCK_REFERENCE="$(F49_SINGLE_CLOCK_REFERENCE)" \
    F49_GSIM_REFERENCE="$(F49_GSIM_REFERENCE)" \
    F49_FROZEN="$(F49_FROZEN)" F49_SINGLE_CLOCK_FROZEN="$(F49_SINGLE_CLOCK_FROZEN)"
F49_PYTHON := $(F49_ENV) PYTHONPATH="$(SCRIPTS):$(ROOT)/scripts" "$(PYTHON)"
export F49_GENERATED_SRC F49_SINGLE_CLOCK_HARNESS F49_REFERENCE F49_SINGLE_CLOCK_REFERENCE

.PHONY: r00a-compiler r00a-generate r00a-freeze r00a-reemit

r00a-compiler:
	+@$(MAKE) --no-print-directory -f "$(ROOT)/scripts/f47/Makefile" tuning-compiler \
	    TUNING="$(F49_COMPILER_DIR)" COMPILER_PACKAGE="$(F49_COMPILER_PACKAGE)" \
	    PYTHON="$(PYTHON)" BUILD_CPUS="$(BUILD_CPUS)" JOBS="$(JOBS)"

r00a-generate:
	@test -s "$(F49_SOURCES)"
	@test -s "$(F49_COMPILER_PACKAGE)/wolvrix/_wolvrix.so"
	@mkdir -p "$(F49_BUILD)/tmp" "$(F49_LOG)"
	+@env TMPDIR="$(F49_BUILD)/tmp" PYTHONPATH="$(F49_COMPILER_PACKAGE)" \
	    $(MAKE) --no-print-directory -C "$(ROOT)" xs_firrtl_resource_capped \
	    PYTHON="$(PYTHON)" SKIP_PY_INSTALL=1 XS_FIRRTL_CAPPED_TARGET=xs_firrtl_grhsim \
	    XS_FIRRTL_BUILD="$(F49_BUILD)" XS_LOG_DIR="$(F49_LOG)" RUN_ID=f49-r00a \
	    XS_FIRRTL_STAGE_LOG="$(F49_LOG)/stages.jsonl" \
	    XS_FIRRTL_SOURCES_MANIFEST="$(F49_SOURCES)" XS_FIRRTL_SIMULATION_MODEL=event \
	    XS_FIRRTL_FLATTEN_THREADS="$(JOBS)" \
	    XS_FIRRTL_GENERATION_TIMEOUT=30m XS_GRHSIM_MAX_SUPERNODE_NODES=64 XS_GRHSIM_MERGE_WHEN_SIZE=5 \
	    XS_GRHSIM_ROUNDTRIP_VERIFY=0 XS_GRHSIM_INSPECTION_ARTIFACTS=0 $(F49_EMIT_SWITCHES) \
	    > "$(F49_LOG)/generation.make.log" 2>&1

r00a-freeze:
	@test -s "$(F49_BUILD)/xiangshan_grhsim.json"
	@mkdir -p "$(F49_FROZEN)"
	@ln "$(F49_BUILD)/xiangshan_grhsim.json" "$(F49_FROZEN)/xiangshan_grhsim.json"
	@cd "$(F49_FROZEN)" && sha256sum xiangshan_grhsim.json > SHA256SUMS

r00a-reemit:
	@test -s "$(F49_FROZEN)/xiangshan_grhsim.json"
	@mkdir -p "$(F49_REEMIT)/tmp"
	+@set -e; \
	    trap 'rm -rf -- "$(F49_REEMIT)/model"' EXIT; \
	    env TMPDIR="$(F49_REEMIT)/tmp" PYTHONPATH="$(F49_COMPILER_PACKAGE)" \
	    /usr/bin/time -v -o "$(F49_LOG)/reemit.time" \
	    $(MAKE) --no-print-directory -C "$(ROOT)" reemit_grhsim PYTHON="$(PYTHON)" SKIP_PY_INSTALL=1 \
	    GRHSIM_REEMIT_MODEL="$(F49_FROZEN)/xiangshan_grhsim.json" GRHSIM_REEMIT_FLOW="$(F49_REEMIT)" \
	    $(TUNING_LIMITS) $(F49_EMIT_SWITCHES) > "$(F49_LOG)/reemit.make.log" 2>&1; \
	    if diff -qr --exclude=generation-identity.json --exclude='*.o' --exclude='*.a' --exclude='*.pch' \
	        "$(F49_BUILD)/model" "$(F49_REEMIT)/model" > "$(F49_LOG)/reemit.diff"; then \
	        exit 0; \
	    fi; \
	    cp "$(F49_REEMIT)/model/generation-identity.json" "$(F49_LOG)/reemit-model-identity.json"; \
	    { for name in grhsim_SimTop.hpp grhsim_SimTop_tu0.cpp activation-stats.json commit-stats.json private-mux-stats.json; do \
	        diff -u "$(F49_BUILD)/model/$$name" "$(F49_REEMIT)/model/$$name" | awk 'NR <= 45'; \
	    done; } > "$(F49_LOG)/reemit-first-differences.log"; \
	    exit 1

F49_HARNESS := $(F49_BUILD)/harness-inputs
F49_SIMULATOR := $(F49_BUILD)/emu/grhsim-compile/emu
F49_PERF ?= 0
F49_CLANG_BIN ?= $(dir $(shell command -v clang-22))
F49_CC := $(F49_CLANG_BIN)clang
F49_CXX := $(F49_CLANG_BIN)clang++
F49_RUN = $(MAKE) --no-print-directory -C "$(ROOT)" run_xs_firrtl_grhsim_emu
F49_COMMON_RUN := XS_RTL_BUILD="$(RTL_BUILD)" XS_FIRRTL_BUILD="$(F49_BUILD)" \
    XS_LOG_DIR="$(F49_LOG)" XS_SIM_MAX_CYCLE=50000 XS_EMU_CPU="$(CPU)" \
    XS_NUM_CORES=1 XS_EMU_THREADS=0 EMU_THREADS=0 XS_LOG_BEGIN=0 XS_LOG_END=50001 \
    XS_RAM_TRACE=0 XS_WAVEFORM=0 XS_WAVEFORM_PATH= XS_PROGRESS_EVERY_CYCLES=0 $(TUNING_NO_PGO)
F49_LAUNCH := prlimit --stack=8388608: setarch $(shell uname -m) -R sh "$(F48_SCRIPTS)/launch.sh"

.PHONY: r00a-compile r00a-correctness r00a-reference r00a-sizing

r00a-compile:
	@test -s "$(F49_BUILD)/model/Makefile"
	@test -x "$(F49_CC)" && test -x "$(F49_CXX)"
	@mkdir -p "$(F49_BUILD)/tmp" "$(F49_LOG)"
	+@$(MAKE) --no-print-directory -C "$(ROOT)" xs_firrtl_harness_inputs \
	    PYTHON="$(PYTHON)" XS_FIRRTL_BUILD="$(F49_BUILD)" XS_FIRRTL_SOURCES_MANIFEST="$(F49_SOURCES)" \
	    XS_FIRRTL_SIMULATION_MODEL=event XS_FIRRTL_HARNESS_SOURCE="$(F49_GENERATED_SRC)" \
	    CC="$(F49_CC)" CXX="$(F49_CXX)" > "$(F49_LOG)/harness.make.log" 2>&1
	@rm -f "$(F49_LOG)/compile-commands.time"
	+@env TMPDIR="$(F49_BUILD)/tmp" \
	    /usr/bin/time -v -o "$(F49_LOG)/compile.time" taskset -c "$(BUILD_CPUS)" \
	    $(MAKE) --no-print-directory -C "$(ROOT)" -j$(JOBS) _xs_grhsim_build_emu \
	    XS_GRHSIM_BUILD="$(F49_BUILD)" XS_GRHSIM_EMIT_CPP_DIR="$(F49_BUILD)/model" \
	    XS_DIFFTEST_GEN_DIR="$(F49_HARNESS)/generated-src" THIS_MAKEFILE="$(F49_HARNESS)/build-identity.json" \
	    XS_VM_BUILD_JOBS="$(JOBS)" GRHSIM_MODEL_MAKE_J= EMU_THREADS=0 \
	    EMU_OPTIMIZE="-std=c++20 -O3 -march=native -fno-strict-aliasing" \
	    WOLVRIX_GRHSIM_PERF=$(F49_PERF) WOLVRIX_GRHSIM_SN_TIMING=0 WOLVRIX_GRHSIM_WAVEFORM=0 $(TUNING_NO_PGO) \
	    CC="$(F49_CC)" CXX="/usr/bin/time -a -o $(F49_LOG)/compile-commands.time -f '%e %x %C' $(F49_CXX)" \
	    > "$(F49_LOG)/compile.make.log" 2>&1
	@awk '$$2 == 0 && / -c /' "$(F49_LOG)/compile-commands.time" | \
	    sort -nr > "$(F49_LOG)/compile-tus.time"
	@size -A "$(F49_SIMULATOR)" > "$(F49_LOG)/binary-sections.txt"
	@sha256sum "$(F49_SIMULATOR)" > "$(F49_LOG)/binary.sha256"

r00a-correctness:
	@test -x "$(F49_SIMULATOR)"
	@mkdir -p "$(F49_LOG)" "$(dir $(LOCK))"
	+@flock "$(LOCK)" $(F49_RUN) $(F49_COMMON_RUN) RUN_ID=f49-r00a XS_COMMIT_TRACE=1 \
	    XS_EMU_PREFIX="timeout --signal=KILL 300s taskset -c $(CPU) stdbuf -oL -eL" \
	    > "$(F49_LOG)/correctness.make.log" 2>&1

r00a-reference:
	@$(F49_PYTHON) "$(F49_SCRIPTS)/reference.py" \
	    --event-log "$(F49_LOG)/xs_grhsim_f49-r00a.log" \
	    --gsim-log "$(F49_GSIM_LOG)" \
	    --output "$(F49_REFERENCE)" --comparison "$(F49_LOG)/correctness-comparison.json" \
	    > "$(F49_LOG)/reference.log" 2>&1

r00a-sizing:
	@test -x "$(F49_SIMULATOR)"
	@mkdir -p "$(F49_ROUND)/tmp" "$(F49_LOG)" "$(dir $(LOCK))"
	+@set -e; \
	    scratch=$$(mktemp -d "$(F49_ROUND)/tmp/run-XXXXXX"); \
	    trap 'rm -rf -- "$$scratch"' EXIT; \
	    cp --reflink=never "$(F49_SIMULATOR)" "$$scratch/emu"; \
	    flock "$(LOCK)" $(F49_RUN) $(F49_COMMON_RUN) RUN_ID=f49-sizing XS_COMMIT_TRACE=0 \
	        XS_EMU_PREFIX="timeout --signal=KILL 300s /usr/bin/time -f wall=%e,exit=%x,rss_kib=%M -o $(F49_LOG)/sizing.time taskset -c $(CPU) $(F49_LAUNCH) --exec $$scratch/emu -- stdbuf -oL -eL" \
	        > "$(F49_LOG)/sizing.make.log" 2>&1

.PHONY: r00a-inventory
r00a-inventory:
	@mkdir -p "$(F49_ROUND)"
	@"$(PYTHON)" "$(F49_SCRIPTS)/inventory.py" \
	    --manifest "$(F49_SOURCES)" --from-manifest "$(F49_SINGLE_CLOCK_SOURCES)" \
	    --generated "$(F49_GENERATED_SRC)" --output "$(F49_ROUND)/inputs.json"

# F49 complete checkpoint re-emission shared by the initial frontier and rounds.
F49_COMPLETE_BUILD ?= $(F49_WORK)/frontier/complete
F49_COMPLETE_LOG ?= $(F49_LOG)
F49_COMPLETE_PACKAGE ?= $(F49_COMPILER_PACKAGE)
F49_COMPLETE_SOURCES ?= $(F49_SOURCES)
F49_NBA_CHECKPOINT ?=
F49_COMPLETE_CHECKPOINT := $(if $(F49_NBA_CHECKPOINT),$(F49_NBA_CHECKPOINT),$(F49_FROZEN)/xiangshan_grhsim.json)
F49_COMPLETE_EMIT_SWITCHES ?= $(if $(F49_NBA_CHECKPOINT),,$(F49_EMIT_SWITCHES))
export F49_COMPLETE_SOURCES
export F49_NBA_CHECKPOINT

.PHONY: complete-emit complete-compile
complete-emit:
	@test -s "$(F49_COMPLETE_CHECKPOINT)"
	@test -s "$(F49_COMPLETE_PACKAGE)/wolvrix/_wolvrix.so"
	@test ! -e "$(F49_COMPLETE_BUILD)/model"
	@mkdir -p "$(F49_COMPLETE_BUILD)/tmp" "$(F49_COMPLETE_LOG)"
	+@env TMPDIR="$(F49_COMPLETE_BUILD)/tmp" PYTHONPATH="$(F49_COMPLETE_PACKAGE)" \
	    /usr/bin/time -v -o "$(F49_COMPLETE_LOG)/reemit.time" \
	    $(MAKE) --no-print-directory -C "$(ROOT)" reemit_grhsim PYTHON="$(PYTHON)" SKIP_PY_INSTALL=1 \
	    GRHSIM_REEMIT_MODEL="$(F49_COMPLETE_CHECKPOINT)" GRHSIM_REEMIT_FLOW="$(F49_COMPLETE_BUILD)" \
	    $(TUNING_LIMITS) $(F49_COMPLETE_EMIT_SWITCHES) > "$(F49_COMPLETE_LOG)/reemit.make.log" 2>&1

complete-compile:
	+@$(MAKE) --no-print-directory -f "$(F49_SCRIPTS)/Makefile" r00a-compile \
	    F49_BUILD="$(F49_COMPLETE_BUILD)" F49_LOG="$(F49_COMPLETE_LOG)" F49_SOURCES="$(F49_COMPLETE_SOURCES)"

.PHONY: complete-trace
complete-trace:
	@mkdir -p "$(F49_COMPLETE_LOG)"
	+@/usr/bin/time -v -o "$(F49_COMPLETE_LOG)/verify.time" \
	    $(MAKE) --no-print-directory -f "$(F49_SCRIPTS)/Makefile" r00a-correctness \
	    F49_BUILD="$(F49_COMPLETE_BUILD)" F49_LOG="$(F49_COMPLETE_LOG)"

F49_GATE := $(F49_PYTHON) "$(F49_SCRIPTS)/run_gate.py"
F49_GATE_SAMPLING := --cpu "$(CPU)" --lock "$(LOCK)" --rtl "$(RTL_BUILD)" \
    --gsim "$(GSIM_BUILD)/gsim-compile/emu"
RUNS ?= 8

.PHONY: complete-compare complete-verify r00b-reemit-compare
complete-compare:
	@$(F49_PYTHON) "$(F49_SCRIPTS)/models.py" verify-complete \
	    "$(F49_COMPLETE_LOG)/xs_grhsim_f49-r00a.log" "$(F49_REFERENCE)" \
	    "$(F49_COMPLETE_LOG)/correctness-comparison.json"

complete-verify: complete-trace complete-compare

r00b-reemit-compare:
	@mkdir -p "$(F49_COMPLETE_LOG)"
	@$(F49_PYTHON) "$(F49_SCRIPTS)/models.py" compare-sources \
	    "$(F49_WORK)/frontier/complete/model" "$(F49_COMPLETE_BUILD)/model" \
	    "$(F49_COMPLETE_LOG)/determinism.json"
	@set +e; diff -u "$(F49_WORK)/frontier/complete/model/generation-identity.json" \
	    "$(F49_COMPLETE_BUILD)/model/generation-identity.json" > "$(F49_COMPLETE_LOG)/generation-identity.diff"; \
	    test $$? -le 1

include $(F49_SCRIPTS)/gate.mk
include $(F49_SCRIPTS)/models.mk

SHELL := /bin/bash
R17_MK := $(abspath $(lastword $(MAKEFILE_LIST)))
ROOT := $(abspath $(dir $(R17_MK))/../..)
F51 := $(ROOT)/ptmp/firrtl-ingest/F51
R17 := $(F51)/rounds/R17
R17_LOCK := $(F51)/locks/build.lock
R17_TREE := $(R17)/wolvrix
R17_BUILD := $(R17)/build-wolvrix
R17_DEPS := $(ROOT)/wolvrix/build/skbuild/_deps
R17_CACHE := $(F51)/compiler-cache/ccache
R17_ACTIVITY := $(F51)/frontier-gen/checkpoints/activity-partition.json
R17_FRONTIER := $(F51)/frontier/complete
R17_CANDIDATE := $(F51)/candidate/$(VARIANT)
R17_OFF := $(R17)/off
R17_LOG := $(R17)/build/$(VARIANT)
R17_EMIT_ENV ?=
R17_OFF_ENV ?=
R17_WARM_JOBS ?= 12
PYTHON ?= $(ROOT)/.venv/bin/python
JOBS ?= 12

.DEFAULT_GOAL := r17-tests
include $(ROOT)/scripts/f49/Makefile
.DEFAULT_GOAL := r17-tests

R17_DEP_ARGS := $(foreach dep,cli11 fmt mimalloc tbb,-DFETCHCONTENT_SOURCE_DIR_$(shell tr a-z A-Z <<< $(dep))=$(R17_DEPS)/$(dep)-src)
R17_CMAKE_ARGS := $(R17_DEP_ARGS) -DCMAKE_C_COMPILER_LAUNCHER=ccache -DCMAKE_CXX_COMPILER_LAUNCHER=ccache -DSKBUILD_PLATLIB_DIR=$(R17)/python-stage
R17_TEST_MAKE = env TMPDIR="$(R17)/tmp" CCACHE_DIR="$(R17_CACHE)" CMAKE_BUILD_PARALLEL_LEVEL=$(R17_WARM_JOBS) \
    $(MAKE) --no-print-directory -C "$(ROOT)" test_wolvrix WOLVRIX_DIR="$(R17_TREE)" \
    WOLVRIX_BUILD_DIR="$(R17_BUILD)" WOLVRIX_TEST_TMP="$(R17)/tmp" WOLVRIX_TEST_CCACHE="$(R17_CACHE)" \
    WOLVRIX_CMAKE_ARGS="$(R17_CMAKE_ARGS)"
R17_TARGETS := r17-tests r17-driver-tests r17-off r17-emit r17-compile r17-qualify

.PHONY: $(R17_TARGETS) $(addsuffix -locked,$(R17_TARGETS))
$(R17_TARGETS):
	+@flock "$(R17_LOCK)" $(MAKE) --no-print-directory -f "$(R17_MK)" $@-locked

r17-tests-locked:
	@mkdir -p "$(R17)/tmp" "$(R17)/codex"
	@test -e "$(R17)/testcase" || ln -s "$(ROOT)/testcase" "$(R17)/testcase"
	@test -e "$(R17)/reference" || ln -s "$(ROOT)/reference" "$(R17)/reference"
	+@/usr/bin/time -f 'wall=%e exit=%x' -o "$(R17)/codex/test.time" \
	    $(R17_TEST_MAKE) > "$(R17)/codex/test_wolvrix.log" 2>&1

r17-driver-tests-locked:
	@test -x "$(R17_BUILD)/bin/grhsim-cpu-st-cpp-tests"
	+@env TMPDIR="$(R17)/tmp" CCACHE_DIR="$(R17_CACHE)" CMAKE_BUILD_PARALLEL_LEVEL=$(R17_WARM_JOBS) \
	    $(MAKE) --no-print-directory -C "$(ROOT)" run_grhsim_cpu_st_cpp WOLVRIX_DIR="$(R17_TREE)" \
	    WOLVRIX_BUILD_DIR="$(R17_BUILD)" WOLVRIX_TEST_TMP="$(R17)/tmp" WOLVRIX_TEST_CCACHE="$(R17_CACHE)" \
	    > "$(R17)/codex/driver-tests.log" 2>&1

R17_EMIT = env TMPDIR="$(OUT)/tmp" PYTHONPATH="$(R17_BUILD)/python" PYTHONDONTWRITEBYTECODE=1 \
    WOLVRIX_GRHSIM_PERF=0 WOLVRIX_GRHSIM_SN_TIMING=0 WOLVRIX_GRHSIM_WAVEFORM=0 $(SWITCH_ENV) \
    /usr/bin/time -v -o "$(LOG)/generation.time" "$(PYTHON)" -S "$(ROOT)/scripts/f51/r17_replay.py" \
    --model "$(R17_ACTIVITY)" --flow "$(OUT)" --no-inspection-artifacts \
    --max-tu-bytes 16777216 --max-output-file-bytes 34359738368

r17-off-locked: OUT := $(R17_OFF)
r17-off-locked: LOG := $(R17)/build/off
r17-off-locked: SWITCH_ENV := $(R17_OFF_ENV)
r17-emit-locked: OUT := $(R17_CANDIDATE)
r17-emit-locked: LOG := $(R17_LOG)
r17-emit-locked: SWITCH_ENV := $(R17_EMIT_ENV)
r17-off-locked r17-emit-locked:
	@test -n "$(VARIANT)" || test "$@" = r17-off-locked
	@test -s "$(R17_BUILD)/python/wolvrix/_wolvrix.so"
	@test ! -e "$(OUT)/model"
	@mkdir -p "$(OUT)/tmp" "$(LOG)"
	@if [[ "$@" = r17-emit-locked ]]; then \
	    printf '%s\n' R17 > "$(OUT)/round-id"; \
	fi
	@$(R17_EMIT) > "$(LOG)/generation.log" 2>&1
	@cmp "$(OUT)/xiangshan_grhsim.json" "$(R17_FRONTIER)/xiangshan_grhsim.json"
	@if [[ "$@" = r17-off-locked ]]; then \
	    diff -qr --exclude=generation-identity.json --exclude='*.o' --exclude='*.a' --exclude='*.pch' \
	        "$(R17_FRONTIER)/model" "$(OUT)/model" > "$(LOG)/identity.diff"; \
	fi

R17_F49_MAKE = $(MAKE) --no-print-directory -f "$(F49_SCRIPTS)/Makefile" \
    F49_COMPLETE_BUILD="$(R17_CANDIDATE)" F49_COMPLETE_LOG="$(R17_LOG)" \
    F49_REFERENCE="$(F51)/reference/complete" PYTHON="$(PYTHON)" JOBS=$(JOBS)

r17-compile-locked:
	@test -n "$(VARIANT)" && test -s "$(R17_CANDIDATE)/model/generation-identity.json"
	+@$(R17_F49_MAKE) complete-compile > "$(R17_LOG)/compile.log" 2>&1

r17-qualify-locked:
	@test -n "$(VARIANT)" && test -x "$(R17_CANDIDATE)/emu/grhsim-compile/emu"
	+@$(R17_F49_MAKE) complete-verify > "$(R17_LOG)/qualification.log" 2>&1
	@set -euo pipefail; \
	    checkpoint=$$(sha256sum "$(R17_CANDIDATE)/xiangshan_grhsim.json"); \
	    emulator=$$(sha256sum "$(R17_CANDIDATE)/emu/grhsim-compile/emu"); \
	    jq -n --arg checkpoint "$${checkpoint%% *}" --arg emulator "$${emulator%% *}" \
	        '{kind: "regen", sha256: {checkpoint: $$checkpoint, emulator: $$emulator}}' > "$(R17_CANDIDATE)/qualification.json.new"; \
	    mv "$(R17_CANDIDATE)/qualification.json.new" "$(R17_CANDIDATE)/qualification.json"

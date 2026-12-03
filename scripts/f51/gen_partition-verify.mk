SHELL := /bin/bash
.DEFAULT_GOAL := partition-package

ROOT := $(abspath $(dir $(lastword $(MAKEFILE_LIST)))/../..)
F51 := $(ROOT)/ptmp/firrtl-ingest/F51
SLICE := $(F51)/rounds/G03/partition-verify
SOURCE := $(SLICE)/wolvrix
BUILD := $(SLICE)/build
FRONTIER ?= $(F51)/frontier-gen
INPUT ?= $(FRONTIER)/checkpoints/dead-code-elim\#4.json
BASELINE ?= $(F51)/rounds/G02/gen/merged/compiler/compiler-package
PACKAGE ?= $(SLICE)/package
OUT ?= $(SLICE)/replay-candidate
REFERENCE ?= $(SLICE)/replay-baseline
DEPS ?= $(ROOT)/wolvrix/build/skbuild/_deps
TOOLCHAIN ?= $(abspath $(ROOT)/../LLVM-22.1.2-Linux-X64/bin)
PYTHON ?= $(ROOT)/.venv/bin/python3
JOBS ?= 12
FETCH_SETTINGS := $(foreach dep,CLI11 FMT MIMALLOC TBB,-Ccmake.define.FETCHCONTENT_SOURCE_DIR_$(dep)=$(DEPS)/$(shell tr 'A-Z' 'a-z' <<<$(dep))-src)
BUILD_LOCK := $(F51)/locks/build.lock
MEMORY_LOCK := $(F51)/locks/bigmem.lock
STAGES := grh-to-grhsim split-event-output activity-partition split-compute-nba

export CC := $(TOOLCHAIN)/clang
export CXX := $(TOOLCHAIN)/clang++
export WOLF_ENV_SOURCED := 1
export PYTHONDONTWRITEBYTECODE := 1
export TMPDIR := $(SLICE)/tmp
export CCACHE_DIR := $(SLICE)/ccache
export CCACHE_TEMPDIR := $(TMPDIR)

.PHONY: partition-package partition-test partition-baseline partition-replay partition-compare

partition-package:
	@mkdir -p "$(TMPDIR)"
	+@flock "$(BUILD_LOCK)" env CMAKE_BUILD_PARALLEL_LEVEL="$(JOBS)" \
	    $(MAKE) --no-print-directory -C "$(ROOT)" py_install \
	    WOLVRIX_DIR="$(SOURCE)" PYTHON="$(PYTHON)" PY_INSTALL_WORK="$(SLICE)/install" \
	    PY_INSTALL_CONFIG_SETTINGS="-Cbuild-dir=$(BUILD) -Cbuild.targets=wolvrix_python -Ccmake.define.CMAKE_C_COMPILER_LAUNCHER=ccache -Ccmake.define.CMAKE_CXX_COMPILER_LAUNCHER=ccache $(FETCH_SETTINGS) --no-deps --no-index --target=$(PACKAGE) --upgrade"

partition-test:
	@mkdir -p "$(TMPDIR)"
	+@flock "$(BUILD_LOCK)" $(MAKE) --no-print-directory -C "$(ROOT)" test_f32_passes \
	    WOLVRIX_DIR="$(SOURCE)" WOLVRIX_BUILD_DIR="$(BUILD)" \
	    WOLVRIX_TEST_TMP="$(TMPDIR)" WOLVRIX_TEST_CCACHE="$(CCACHE_DIR)" F32_WORK="$(SLICE)" \
	    F32_TEST_TARGETS='grhsim-virtual-partition-tests grhsim-nba-schedule-tests' \
	    F32_TEST_REGEX='^(grhsim-virtual-partition-tests|grhsim-nba-schedule-tests)$$'

partition-baseline: PACKAGE = $(BASELINE)
partition-baseline: OUT = $(REFERENCE)
partition-baseline partition-replay:
	@test -s "$(PACKAGE)/wolvrix/_wolvrix.so"
	@mkdir -p "$(TMPDIR)" "$(OUT)"
	@flock --close "$(MEMORY_LOCK)" timeout --signal=KILL 355s \
	    env PYTHONPATH="$(PACKAGE)" WOLVRIX_GRHSIM_PERF=0 WOLVRIX_GRHSIM_SN_TIMING=0 \
	    "$(PYTHON)" -S "$(ROOT)/scripts/f51/gen_partition-verify_replay.py" \
	    --input "$(INPUT)" --identity "$(FRONTIER)/config.json" --out "$(OUT)" \
	    $(STAGES) >"$(OUT)/worker.log" 2>&1

partition-compare:
	@for stage in $(STAGES); do \
	    cmp "$(REFERENCE)/$$stage.json" "$(OUT)/$$stage.json" || exit 1; \
	    echo "$$stage: identical"; \
	done

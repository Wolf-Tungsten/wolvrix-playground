SHELL := /bin/bash
.DEFAULT_GOAL := ingest-package

INGEST_ROOT := $(abspath $(dir $(lastword $(MAKEFILE_LIST)))/../..)
INGEST_F51 := $(INGEST_ROOT)/ptmp/firrtl-ingest/F51
INGEST_SLICE := $(INGEST_F51)/rounds/G01/ingest
INGEST_SOURCE := $(INGEST_SLICE)/wolvrix
INGEST_BUILD := $(INGEST_SLICE)/build
INGEST_PACKAGE := $(INGEST_SLICE)/package
INGEST_DEPS := $(INGEST_ROOT)/wolvrix/build/_deps
INGEST_PYTHON ?= $(INGEST_ROOT)/.venv/bin/python3
INGEST_JOBS ?= 8
INGEST_THREADS ?= 1
INGEST_TEST_LIB ?=
INGEST_FRONTIER ?= $(INGEST_F51)/frontier-gen
INGEST_OUT ?= $(INGEST_SLICE)/replay-$(INGEST_THREADS)t
INGEST_FETCH_SETTINGS := $(foreach dep,CLI11 FMT MIMALLOC TBB,-Ccmake.define.FETCHCONTENT_SOURCE_DIR_$(dep)=$(INGEST_DEPS)/$(shell tr 'A-Z' 'a-z' <<<$(dep))-src)

.PHONY: ingest-package ingest-test ingest-check-driver ingest-check-semantic-tree ingest-compare
ingest-package:
	@mkdir -p "$(INGEST_SLICE)/ccache"
	+CMAKE_BUILD_PARALLEL_LEVEL="$(INGEST_JOBS)" CCACHE_DIR="$(INGEST_SLICE)/ccache" $(MAKE) -C "$(INGEST_ROOT)" py_install \
	    SKIP_WOLF_ENV_CHECK=1 WOLVRIX_DIR="$(INGEST_SOURCE)" PYTHON="$(INGEST_PYTHON)" \
	    PY_INSTALL_WORK="$(INGEST_SLICE)/install" \
	    PY_INSTALL_CONFIG_SETTINGS="-Cbuild-dir=$(INGEST_BUILD) -Ccmake.define.CMAKE_C_COMPILER_LAUNCHER=ccache -Ccmake.define.CMAKE_CXX_COMPILER_LAUNCHER=ccache $(INGEST_FETCH_SETTINGS) --no-deps --no-index --target=$(INGEST_PACKAGE) --upgrade"

ingest-test:
	@mkdir -p "$(INGEST_SLICE)/tmp/test/cwd"
	+CMAKE_BUILD_PARALLEL_LEVEL="$(INGEST_JOBS)" CCACHE_DIR="$(INGEST_SLICE)/ccache" \
	    TMPDIR="$(INGEST_SLICE)/tmp" cmake --build "$(INGEST_BUILD)" --target ingest-driver firrtl-semantic-tree
	@ln -sfn "$(INGEST_ROOT)/AGENTS.md" "$(INGEST_SLICE)/tmp/test/AGENTS.md"
	@ln -sfn "$(INGEST_SOURCE)" "$(INGEST_SLICE)/tmp/test/wolvrix"
	+$(MAKE) -f "$(INGEST_ROOT)/scripts/f51/gen_ingest.mk" ingest-check-semantic-tree ingest-check-driver

ingest-check-driver:
	@cd "$(INGEST_SLICE)/tmp/test/cwd" && TMPDIR="$(INGEST_SLICE)/tmp" \
	    $(if $(INGEST_TEST_LIB),LD_LIBRARY_PATH="$(INGEST_TEST_LIB)") "$(INGEST_BUILD)/bin/ingest-driver"

ingest-check-semantic-tree:
	@cd "$(INGEST_SLICE)/tmp/test" && TMPDIR="$(INGEST_SLICE)/tmp" "$(INGEST_BUILD)/bin/firrtl-semantic-tree"

ingest-compare:
	@test -s "$(INGEST_FRONTIER)/checkpoints/ingest-firrtl.json"
	@mkdir -p "$(INGEST_OUT)" "$(INGEST_SLICE)/tmp"
	@PYTHONDONTWRITEBYTECODE=1 "$(INGEST_PYTHON)" -S "$(INGEST_ROOT)/scripts/f51/gen_ingest_request.py" \
	    "$(INGEST_FRONTIER)/config.json" "$(INGEST_OUT)" "$(INGEST_THREADS)"
	@PYTHONHASHSEED=0 PYTHONDONTWRITEBYTECODE=1 WOLVRIX_FIRRTL_INGEST_PROFILE=1 \
	    PYTHONPATH="$(INGEST_PACKAGE)" TMPDIR="$(INGEST_SLICE)/tmp" \
	    flock --close "$(INGEST_F51)/locks/bigmem.lock" timeout --signal=KILL 355s \
	    "$(INGEST_PYTHON)" -S "$(INGEST_ROOT)/scripts/f51/gen_prep_replay_worker.py" \
	    --mode ingest --stage ingest-firrtl --scratch "$(INGEST_SLICE)/tmp" \
	    --identity "$(INGEST_OUT)/config.json" --output "$(INGEST_OUT)/checkpoint.json" \
	    --metrics "$(INGEST_OUT)/worker.json" >"$(INGEST_OUT)/worker.log" 2>&1
	@cmp "$(INGEST_FRONTIER)/checkpoints/ingest-firrtl.json" "$(INGEST_OUT)/checkpoint.json" \
	    >"$(INGEST_OUT)/compare.log" 2>&1

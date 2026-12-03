SHELL := /bin/bash
.DEFAULT_GOAL := dce-package

DCE_ROOT := $(abspath $(dir $(lastword $(MAKEFILE_LIST)))/../..)
DCE_SLICE := $(DCE_ROOT)/ptmp/firrtl-ingest/F51/rounds/G03/dce
DCE_SOURCE := $(DCE_SLICE)/wolvrix
DCE_BUILD := $(DCE_SLICE)/build
DCE_PACKAGE := $(DCE_SLICE)/package
DCE_LOCK := $(DCE_ROOT)/ptmp/firrtl-ingest/F51/locks/build.lock
DCE_DEPS := $(DCE_ROOT)/wolvrix/build/skbuild/_deps
DCE_PYTHON ?= $(DCE_ROOT)/.venv/bin/python3
DCE_JOBS ?= 12
DCE_CCACHE ?= $(DCE_SLICE)/ccache
DCE_CLANG := $(abspath $(DCE_ROOT)/../LLVM-22.1.2-Linux-X64/bin)
DCE_FETCH_SETTINGS := $(foreach dep,cli11 fmt mimalloc tbb,-Ccmake.define.FETCHCONTENT_SOURCE_DIR_$(shell tr a-z A-Z <<< $(dep))=$(DCE_DEPS)/$(dep)-src)

.PHONY: dce-package dce-test
dce-package:
	@mkdir -p "$(DCE_CCACHE)"
	+flock "$(DCE_LOCK)" env CC="$(DCE_CLANG)/clang" CXX="$(DCE_CLANG)/clang++" \
	    CMAKE_BUILD_PARALLEL_LEVEL="$(DCE_JOBS)" CCACHE_DIR="$(DCE_CCACHE)" \
	    $(MAKE) -C "$(DCE_ROOT)" py_install SKIP_WOLF_ENV_CHECK=1 WOLVRIX_DIR="$(DCE_SOURCE)" \
	    PYTHON="$(DCE_PYTHON)" PY_INSTALL_WORK="$(DCE_SLICE)/install" \
	    PY_INSTALL_CONFIG_SETTINGS="-Cbuild-dir=$(DCE_BUILD) -Ccmake.define.CMAKE_C_COMPILER_LAUNCHER=ccache -Ccmake.define.CMAKE_CXX_COMPILER_LAUNCHER=ccache $(DCE_FETCH_SETTINGS) --no-deps --no-index --target=$(DCE_PACKAGE) --upgrade"

dce-test:
	+flock "$(DCE_LOCK)" $(MAKE) -C "$(DCE_ROOT)" test_transform_dead_code_elim SKIP_WOLF_ENV_CHECK=1 \
	    WOLVRIX_DIR="$(DCE_SOURCE)" WOLVRIX_BUILD_DIR="$(DCE_BUILD)" \
	    WOLVRIX_TEST_TMP="$(DCE_SLICE)/test-tmp" WOLVRIX_TEST_CCACHE="$(DCE_CCACHE)"

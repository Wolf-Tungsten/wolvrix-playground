SHELL := /bin/bash
ROOT := $(abspath $(dir $(lastword $(MAKEFILE_LIST)))/../..)
WORK := $(ROOT)/ptmp/firrtl-ingest/F51/rounds/G01/constant
SOURCE := $(WORK)/wolvrix
BUILD := $(WORK)/build
PYTHON ?= $(ROOT)/.venv/bin/python
TOOLCHAIN ?= $(abspath $(ROOT)/../LLVM-22.1.2-Linux-X64/bin)
JOBS ?= 6
DEPS := $(ROOT)/wolvrix/build/_deps
TARGETS := transform-f33-constant-analysis transform-f33-constant-state

export TMPDIR := $(WORK)/tmp
export PYTHONDONTWRITEBYTECODE := 1

.PHONY: check package
package:
	@mkdir -p "$(TMPDIR)"
	$(CMAKE) -S "$(SOURCE)" -B "$(BUILD)" \
	    -DCMAKE_BUILD_TYPE=Release \
	    -DCMAKE_C_COMPILER="$(TOOLCHAIN)/clang" -DCMAKE_CXX_COMPILER="$(TOOLCHAIN)/clang++" \
	    -DCMAKE_C_COMPILER_LAUNCHER=ccache -DCMAKE_CXX_COMPILER_LAUNCHER=ccache \
	    -DSKBUILD_PURELIB_DIR=. -DSKBUILD_PLATLIB_DIR=. -DPython_EXECUTABLE="$(PYTHON)" \
	    -DFETCHCONTENT_SOURCE_DIR_CLI11="$(DEPS)/cli11-src" \
	    -DFETCHCONTENT_SOURCE_DIR_FMT="$(DEPS)/fmt-src" \
	    -DFETCHCONTENT_SOURCE_DIR_MIMALLOC="$(DEPS)/mimalloc-src" \
	    -DFETCHCONTENT_SOURCE_DIR_TBB="$(DEPS)/tbb-src"
	$(CMAKE) --build "$(BUILD)" --target wolvrix_python -j$(JOBS)
	ln -sfn ../../libwolvrix-lib.so "$(BUILD)/python/wolvrix/libwolvrix-lib.so"

CMAKE ?= cmake

check: package
	$(CMAKE) --build "$(BUILD)" --target $(TARGETS) -j$(JOBS)
	ctest --test-dir "$(BUILD)" -R '^transform-f33-(constant-analysis|constant-state)$$' --output-on-failure

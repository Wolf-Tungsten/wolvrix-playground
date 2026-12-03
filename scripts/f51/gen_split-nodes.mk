SHELL := /bin/bash
ROOT := $(abspath $(dir $(lastword $(MAKEFILE_LIST)))/../..)
WORK := $(ROOT)/ptmp/firrtl-ingest/F51/rounds/G01/split-nodes
SOURCE := $(WORK)/wolvrix
BUILD := $(WORK)/build
DEPS := $(ROOT)/wolvrix/build/_deps
PYTHON ?= $(ROOT)/.venv/bin/python
CMAKE ?= cmake
JOBS ?= 6

ifeq ($(origin CC),default)
CC := clang
endif
ifeq ($(origin CXX),default)
CXX := clang++
endif

export TMPDIR := $(WORK)/tmp
export CCACHE_TEMPDIR := $(WORK)/tmp
export CCACHE_BASEDIR := $(ROOT)
export CCACHE_DIR := $(WORK)/ccache

.PHONY: split-configure split-package split-test
split-configure:
	@mkdir -p "$(TMPDIR)"
	$(CMAKE) -S "$(SOURCE)" -B "$(BUILD)" -DCMAKE_BUILD_TYPE=Release \
	    -DCMAKE_C_COMPILER="$(CC)" -DCMAKE_CXX_COMPILER="$(CXX)" \
	    -DCMAKE_C_COMPILER_LAUNCHER=ccache -DCMAKE_CXX_COMPILER_LAUNCHER=ccache \
	    -DFETCHCONTENT_SOURCE_DIR_CLI11="$(DEPS)/cli11-src" \
	    -DFETCHCONTENT_SOURCE_DIR_FMT="$(DEPS)/fmt-src" \
	    -DFETCHCONTENT_SOURCE_DIR_MIMALLOC="$(DEPS)/mimalloc-src" \
	    -DFETCHCONTENT_SOURCE_DIR_TBB="$(DEPS)/tbb-src" \
	    -DPython_EXECUTABLE="$(PYTHON)" -DSKBUILD_PLATLIB_DIR=.

split-package: split-configure
	$(CMAKE) --build "$(BUILD)" --target wolvrix_python --parallel $(JOBS)

split-test: split-configure
	@mkdir -p "$(WORK)/reference/gsim/test"
	@cp "$(ROOT)/reference/gsim/test/post-dce-semantic-nodes.fir" "$(WORK)/reference/gsim/test/"
	$(CMAKE) --build "$(BUILD)" --target transform-f32-split-nodes grhsim-firrtl-nodes --parallel $(JOBS)
	ctest --test-dir "$(BUILD)" --output-on-failure -R '^(transform-f32-split-nodes|grhsim-firrtl-nodes)$$'

SHELL := /bin/bash
.DEFAULT_GOAL := emit-build

ROOT := $(abspath $(dir $(lastword $(MAKEFILE_LIST)))/../..)
F51 := $(ROOT)/ptmp/firrtl-ingest/F51
EMIT_WORK := $(F51)/rounds/G01/emit
EMIT_SOURCE := $(EMIT_WORK)/wolvrix
EMIT_BUILD := $(EMIT_WORK)/build
EMIT_TEMP := $(EMIT_WORK)/tmp
FRONTIER := $(F51)/rounds/G00/gen
PACKAGE ?= $(EMIT_BUILD)/python
EMIT_FLOW ?= $(EMIT_WORK)
EMIT_REFERENCE ?= $(FRONTIER)/model
PYTHON ?= $(ROOT)/.venv/bin/python3
JOBS ?= 8
CC := $(if $(filter default,$(origin CC)),clang,$(CC))
CXX := $(if $(filter default,$(origin CXX)),clang++,$(CXX))
DEP_SOURCES := $(ROOT)/wolvrix/build/_deps
DEP_ARGS := $(foreach dep,cli11 fmt mimalloc tbb,\
    -DFETCHCONTENT_SOURCE_DIR_$(shell printf '%s' "$(dep)" | tr '[:lower:]' '[:upper:]')="$(DEP_SOURCES)/$(dep)-src")
CACHE_ARGS := $(if $(shell command -v ccache),-DCMAKE_C_COMPILER_LAUNCHER=ccache -DCMAKE_CXX_COMPILER_LAUNCHER=ccache)
BUILD_ENV := env TMPDIR="$(EMIT_TEMP)" CCACHE_DIR="$(EMIT_WORK)/ccache" CC="$(CC)" CXX="$(CXX)"
CMAKE ?= cmake

.PHONY: emit-configure emit-build emit-test emit-replay emit-compare
emit-configure:
	@test -e "$(EMIT_SOURCE)/.git"
	@mkdir -p "$(EMIT_TEMP)" "$(EMIT_WORK)/ccache" "$(EMIT_WORK)/codex"
	@for dep in slang mt-kahypar libfst; do \
	    local_dep="$(EMIT_SOURCE)/external/$$dep"; \
	    if rmdir "$$local_dep" 2>/dev/null; then \
	        ln -s "$(ROOT)/wolvrix/external/$$dep" "$$local_dep" || exit; \
	    fi; \
	done
	@$(BUILD_ENV) $(CMAKE) -S "$(EMIT_SOURCE)" -B "$(EMIT_BUILD)" $(DEP_ARGS) $(CACHE_ARGS) \
	    -DCMAKE_BUILD_TYPE=Release -DPython_EXECUTABLE="$(PYTHON)" \
	    -DSKBUILD_PLATLIB_DIR="$(EMIT_BUILD)/python"

emit-build: emit-configure
	+@$(BUILD_ENV) $(CMAKE) --build "$(EMIT_BUILD)" --parallel "$(JOBS)" --target wolvrix_python

emit-test: emit-configure
	+@$(BUILD_ENV) $(CMAKE) --build "$(EMIT_BUILD)" --parallel "$(JOBS)" --target grhsim-cpu-st-cpp-tests
	@$(BUILD_ENV) ctest --test-dir "$(EMIT_BUILD)" -R '^grhsim-cpu-st-cpp-tests$$' --output-on-failure

emit-replay:
	@test -s "$(PACKAGE)/wolvrix/_wolvrix.so"
	@mkdir -p "$(EMIT_TEMP)" "$(EMIT_FLOW)/codex" "$(F51)/locks"
	+@flock --close "$(F51)/locks/bigmem.lock" timeout --signal=KILL 350s \
	    /usr/bin/time -v -o "$(EMIT_FLOW)/codex/reemit.time" \
	    env TMPDIR="$(EMIT_TEMP)" PYTHONPATH="$(abspath $(PACKAGE))" WOLF_ENV_SOURCED=1 \
	    WOLVRIX_SIMPLIFY_PHASE_TIMING=1 WOLVRIX_GRHSIM_SN_TIMING=0 WOLVRIX_GRHSIM_PERF=0 \
	    $(MAKE) --no-print-directory -C "$(ROOT)" reemit_grhsim PYTHON="$(PYTHON) -S" SKIP_PY_INSTALL=1 \
	    GRHSIM_REEMIT_MODEL="$(FRONTIER)/xiangshan_grhsim.json" GRHSIM_REEMIT_FLOW="$(EMIT_FLOW)" \
	    GRHSIM_REEMIT_MAX_TU_BYTES=16777216 GRHSIM_REEMIT_MAX_OUTPUT_FILE_BYTES=34359738368 \
	    GRHSIM_REEMIT_INSPECTION_ARTIFACTS=0 GRHSIM_REEMIT_OVERWRITE=1 GRHSIM_CPP_ENABLE= GRHSIM_CPP_DISABLE= \
	    > "$(EMIT_FLOW)/codex/reemit.log" 2>&1
	+@$(MAKE) --no-print-directory -f "$(ROOT)/scripts/f51/gen_emit.mk" emit-compare

emit-compare:
	@test -s "$(EMIT_REFERENCE)/manifest.json"
	@test -s "$(EMIT_FLOW)/model/manifest.json"
	@mkdir -p "$(EMIT_FLOW)/codex"
	@set -o pipefail; LC_ALL=C diff -qr --exclude=generation-identity.json \
	    "$(EMIT_REFERENCE)" "$(EMIT_FLOW)/model" | tee "$(EMIT_FLOW)/codex/model.diff"
	@find "$(EMIT_FLOW)/model" -type f ! -name generation-identity.json -printf . | wc -c | \
	    awk '{print $$1, "native output files byte-identical"}' | tee "$(EMIT_FLOW)/codex/model-comparison.txt"

F54_XS_BUILD_MK := $(abspath $(lastword $(MAKEFILE_LIST)))
F54_XS_BUILD_ROOT := $(abspath $(dir $(F54_XS_BUILD_MK))/../..)
F54_XS_WORK ?= $(F54_XS_BUILD_ROOT)/ptmp/firrtl-ingest/F54/rounds/R06
F54_XS_GENERATION ?= $(F54_XS_WORK)/generation
F54_XS_BUILD ?= $(F54_XS_GENERATION)
F54_XS_MODEL ?= $(F54_XS_GENERATION)/model
F54_XS_COMPILE_OUTPUT ?= $(F54_XS_WORK)/compile
F54_XS_EVENT_INPUTS ?= $(F54_XS_BUILD_ROOT)/ptmp/firrtl-ingest/F49/inputs
F54_XS_EVENT_GEN_CSRC := $(F54_XS_EVENT_INPUTS)/generated-src/grh
F54_XS_NOOP_HOME := $(F54_XS_BUILD_ROOT)/testcase/xiangshan
F54_XS_CLANG_BIN ?= $(dir $(shell command -v clang-22))
F54_XS_CC := $(F54_XS_CLANG_BIN)clang
F54_XS_CXX := $(F54_XS_CLANG_BIN)clang++
F54_XS_COMPILE_JOBS ?= 28
F54_XS_COMPILE_TIMEOUT_SECONDS ?= 2400
F54_XS_COMPILE_MEMORY_MAX_BYTES ?= 150323855360
F54_XS_SAMPLE_JOBS ?= 4
F54_XS_SAMPLE_TIMEOUT ?= 5m
F54_XS_PCH_OVERLAY ?=
F54_XS_MODEL_MAKE_ARGS = $(if $(filter 1,$(F54_MODEL_PCH)),$(if $(F54_XS_PCH_OVERLAY),-f Makefile -f $(abspath $(F54_XS_PCH_OVERLAY))))
F54_MODEL_PCH ?= 1
F54_XS_OPTIMIZE := -std=c++20 -O3 -march=native -fno-strict-aliasing
F54_XS_MODEL_OPTIMIZE := $(F54_XS_OPTIMIZE) -DWOLVRIX_GRHSIM_PERF=0 -DWOLVRIX_GRHSIM_SN_TIMING=0
F54_XS_API_OPTIMIZE ?= $(F54_XS_MODEL_OPTIMIZE)
F54_XS_API_TIMEOUT ?= 3m
F54_XS_GSIM_SOURCE ?= $(F54_XS_BUILD_ROOT)/ptmp/firrtl-ingest/F49/gsim/gsim-compile/model
F54_XS_GSIM_BASELINE ?= $(F54_XS_WORK)/gsim-baseline
F54_XS_GSIM_TIMEOUT_SECONDS ?= 1200
F54_XS_GSIM_EMU_THREADS ?= 0
F54_XS_EMU := $(abspath $(F54_XS_BUILD))/emu/grhsim-compile/emu
F54_XS_COMPILE_TMP := $(abspath $(F54_XS_COMPILE_OUTPUT))/tmp
F54_XS_PYTHON_ENV = LC_ALL=C TMPDIR="$(F54_XS_COMPILE_TMP)" PYTHONDONTWRITEBYTECODE=1
F54_XS_BUILD_PYTHON = $(F54_XS_PYTHON_ENV) $(PYTHON) -S "$(F54_XS_BUILD_ROOT)/scripts/f54/xiangshan_build.py"
F54_XS_TIMED_CXX = /usr/bin/time -a -o $(1) -f '%e|%U|%S|%M|%x|%C' $(F54_XS_CXX)
PYTHON ?= python3

.PHONY: sample_f54_xs_compile build_f54_xs_emu refresh_f54_xs_api _f54_xs_compile_check
.PHONY: build_f54_gsim_baseline

# Compile the frozen GSIM sources with the same optimization and job count as F54.
build_f54_gsim_baseline:
	@case "$$(realpath -m "$(F54_XS_GSIM_BASELINE)")" in "$$(realpath -m "$(F54_XS_WORK)")/"*) ;; *) exit 2 ;; esac
	@test ! -e "$(F54_XS_GSIM_BASELINE)/gsim-compile/model"
	@mkdir -p "$(F54_XS_GSIM_BASELINE)/gsim-compile/model" "$(F54_XS_GSIM_BASELINE)/tmp"
	@cp --reflink=auto "$(F54_XS_GSIM_SOURCE)"/*.cpp "$(F54_XS_GSIM_SOURCE)"/*.h "$(F54_XS_GSIM_BASELINE)/gsim-compile/model/"
	+@set -e; output="$(abspath $(F54_XS_GSIM_BASELINE))"; status=0; \
	LC_ALL=C TMPDIR="$$output/tmp" /usr/bin/time -v -o "$$output/compile.time" \
		timeout --signal=KILL "$(F54_XS_GSIM_TIMEOUT_SECONDS)s" \
		$(MAKE) --no-print-directory -C "$(F54_XS_NOOP_HOME)/difftest" -j "$(F54_XS_COMPILE_JOBS)" gsim-build-emu \
		BUILD_DIR="$$output" RTL_DIR="$(F54_XS_EVENT_INPUTS)/rtl-build/rtl" \
		GEN_CSRC_DIR="$(F54_XS_EVENT_INPUTS)/generated-src/gsim" GEN_VSRC_DIR="$(F54_XS_EVENT_INPUTS)/generated-src/gsim" \
		THIS_MAKEFILE="$(F54_XS_EVENT_INPUTS)/SHA256SUMS" NOOP_HOME="$(F54_XS_NOOP_HOME)" \
		NUM_CORES=1 RTL_SUFFIX=sv WITH_CHISELDB=0 WITH_CONSTANTIN=0 GSIM=1 EMU_THREADS="$(F54_XS_GSIM_EMU_THREADS)" \
		EMU_OPTIMIZE="$(F54_XS_OPTIMIZE)" GSIM_EMIT_RUNTIME_PROFILE=0 \
		PGO_WORKLOAD= PGO_CFLAGS= PGO_LDFLAGS= PGO_BOLT=0 CC="$(F54_XS_CC)" GSIM_CXX="$(F54_XS_CXX)" \
		> "$$output/compile.log" 2>&1 || status=$$?; \
	printf '%d\n' "$$status" > "$$output/status"; exit "$$status"

_f54_xs_compile_check:
	@root="$$(realpath -m "$(F54_XS_WORK)")"; \
	for path in "$(F54_XS_MODEL)" "$(F54_XS_BUILD)" "$(F54_XS_COMPILE_OUTPUT)"; do \
		case "$$(realpath -m "$$path")" in "$$root/"*) ;; \
			*) echo "Model, build and compile output must be inside $$root" >&2; exit 2 ;; \
		esac; \
	done
	@test -s "$(F54_XS_MODEL)/Makefile" && test -s "$(F54_XS_MODEL)/grhsim_SimTop.hpp"
	@test -s "$(F54_XS_EVENT_GEN_CSRC)/difftest-dpic.cpp" && test -s "$(F54_XS_EVENT_INPUTS)/SHA256SUMS"
	@test -x "$(F54_XS_CC)" && test -x "$(F54_XS_CXX)"
	@mkdir -p "$(F54_XS_COMPILE_TMP)"

refresh_f54_xs_api: _f54_xs_compile_check
	@test -s "$(F54_XS_MODEL)/libgrhsim_SimTop.a"
	+@output="$(abspath $(F54_XS_COMPILE_OUTPUT))"; command_log="$$output/api-refresh.commands.time"; \
	: > "$$command_log"; \
	LC_ALL=C TMPDIR="$(F54_XS_COMPILE_TMP)" /usr/bin/time -v -o "$$output/api-refresh.time" \
		timeout --kill-after=10s "$(F54_XS_API_TIMEOUT)" \
		$(MAKE) --no-print-directory -j1 -C "$(abspath $(F54_XS_MODEL))" $(F54_XS_MODEL_MAKE_ARGS) \
		--what-if=grhsim_SimTop_api.cpp all F54_MODEL_PCH="$(F54_MODEL_PCH)" \
		CXX="$(call F54_XS_TIMED_CXX,$$command_log)" CXXFLAGS="$(F54_XS_API_OPTIMIZE)" \
		> "$$output/api-refresh.log" 2>&1

sample_f54_xs_compile: _f54_xs_compile_check
	@$(F54_XS_BUILD_PYTHON) prepare "$(F54_XS_MODEL)" "$(F54_XS_COMPILE_OUTPUT)"
	+@set -e; output="$(abspath $(F54_XS_COMPILE_OUTPUT))"; \
	overall_status=0; for mode in plain pch; do \
		pch=0; if [ "$$mode" = pch ]; then pch=1; fi; \
		sample="$$output/$$mode"; command_log="$$sample/commands.time"; \
		set -- -f Makefile; \
		if [ "$$pch" = 1 ] && [ -n "$(F54_XS_PCH_OVERLAY)" ]; then \
			set -- -f Makefile -f "$(abspath $(F54_XS_PCH_OVERLAY))"; \
		fi; \
		: > "$$command_log"; \
		status=0; LC_ALL=C TMPDIR="$(F54_XS_COMPILE_TMP)" /usr/bin/time -v -o "$$sample/compile.time" \
			timeout --kill-after=10s "$(F54_XS_SAMPLE_TIMEOUT)" \
			$(MAKE) --no-print-directory -B -j "$(F54_XS_SAMPLE_JOBS)" -C "$$sample" "$$@" \
			CXX="$(call F54_XS_TIMED_CXX,$$command_log)" CXXFLAGS="$(F54_XS_MODEL_OPTIMIZE)" \
			F54_MODEL_PCH="$$pch" $$(cat "$$sample/targets.txt") > "$$sample/compile.log" 2>&1 || status=$$?; \
		printf '%d\n' "$$status" > "$$sample/status"; \
		if [ "$$status" -ne 0 ]; then tail -n 20 "$$sample/compile.log"; overall_status=$$status; fi; \
	done; \
	$(F54_XS_BUILD_PYTHON) sample-summary "$$output" "$(F54_XS_SAMPLE_JOBS)" "$(F54_XS_COMPILE_JOBS)"; \
	exit "$$overall_status"

build_f54_xs_emu: _f54_xs_compile_check
	@if [ "$(F54_MODEL_PCH)" = 1 ] && [ -z "$(F54_XS_PCH_OVERLAY)" ]; then \
		rg -q --fixed-strings 'F54_MODEL_PCH' "$(F54_XS_MODEL)/Makefile" || \
			{ echo "Generated Makefile needs a PCH rule or F54_XS_PCH_OVERLAY" >&2; exit 2; }; \
	fi
	@cd "$(F54_XS_EVENT_INPUTS)" && \
		awk '$$2 ~ /^(.\/)?generated-src\/grh\//' SHA256SUMS | sha256sum --strict -c - > "$(abspath $(F54_XS_COMPILE_OUTPUT))/harness.sha256.check.log"
	+@set -e; output="$(abspath $(F54_XS_COMPILE_OUTPUT))"; command_log="$$output/commands.time"; \
	: > "$$command_log"; \
	rm -f "$$output/compile.time"; \
	status=0; $(F54_XS_PYTHON_ENV) $(PYTHON) -S "$(F54_XS_BUILD_ROOT)/scripts/run_resource_capped.py" \
		--memory-max-bytes "$(F54_XS_COMPILE_MEMORY_MAX_BYTES)" --runtime-max-seconds "$(F54_XS_COMPILE_TIMEOUT_SECONDS)" \
		--output "$$output/resources.json" -- /usr/bin/time -v -o "$$output/compile.time" \
		$(MAKE) --no-print-directory -C "$(F54_XS_NOOP_HOME)/difftest" -j "$(F54_XS_COMPILE_JOBS)" emu \
		BUILD_DIR="$(abspath $(F54_XS_BUILD))/emu" GEN_CSRC_DIR="$(abspath $(F54_XS_EVENT_GEN_CSRC))" \
		THIS_MAKEFILE="$(abspath $(F54_XS_EVENT_INPUTS))/SHA256SUMS" \
		NOOP_HOME="$(F54_XS_NOOP_HOME)" NUM_CORES=1 WITH_CHISELDB=0 WITH_CONSTANTIN=0 \
		VM_BUILD_JOBS="$(F54_XS_COMPILE_JOBS)" GRHSIM_MODEL_MAKE_J="$(F54_XS_MODEL_MAKE_ARGS)" \
		GRHSIM=1 GRHSIM_MODEL_DIR="$(abspath $(F54_XS_MODEL))" \
		EMU_THREADS=0 EMU_OPTIMIZE="$(F54_XS_OPTIMIZE)" GRHSIM_MODEL_CXXFLAGS="$(F54_XS_MODEL_OPTIMIZE)" \
		WOLVRIX_GRHSIM_PERF=0 WOLVRIX_GRHSIM_SN_TIMING=0 WOLVRIX_GRHSIM_WAVEFORM=0 \
		PGO_WORKLOAD= PGO_CFLAGS= PGO_LDFLAGS= PGO_BOLT=0 \
		CC="$(F54_XS_CC)" CXX="$(call F54_XS_TIMED_CXX,$$command_log)" F54_MODEL_PCH="$(F54_MODEL_PCH)" \
		> "$$output/compile.log" 2>&1 || status=$$?; \
	printf '%d\n' "$$status" > "$$output/status"; \
	$(F54_XS_BUILD_PYTHON) build-summary "$$output" "$(F54_XS_EMU)" "$(F54_XS_COMPILE_JOBS)" "$(F54_MODEL_PCH)"; \
	if [ "$$status" -ne 0 ]; then tail -n 20 "$$output/compile.log"; fi; \
	exit "$$status"

GRHSIM_XS_BUILD_MK := $(abspath $(lastword $(MAKEFILE_LIST)))
GRHSIM_XS_BUILD_ROOT := $(abspath $(dir $(GRHSIM_XS_BUILD_MK))/../..)
GRHSIM_XIANGSHAN_BENCH_WORK ?= $(GRHSIM_XS_BUILD_ROOT)/ptmp/firrtl-ingest/F54/rounds/R06
GRHSIM_XIANGSHAN_BENCH_GENERATION_DIR ?= $(GRHSIM_XIANGSHAN_BENCH_WORK)/generation
GRHSIM_XIANGSHAN_BENCH_BUILD_DIR ?= $(GRHSIM_XIANGSHAN_BENCH_GENERATION_DIR)
GRHSIM_XIANGSHAN_BENCH_MODEL_DIR ?= $(GRHSIM_XIANGSHAN_BENCH_GENERATION_DIR)/model
GRHSIM_XS_COMPILE_OUTPUT ?= $(GRHSIM_XIANGSHAN_BENCH_WORK)/compile
GRHSIM_XIANGSHAN_BENCH_FROZEN_INPUTS ?= $(GRHSIM_XS_BUILD_ROOT)/ptmp/firrtl-ingest/F49/inputs
GRHSIM_XIANGSHAN_BENCH_FROZEN_GEN_CSRC := $(GRHSIM_XIANGSHAN_BENCH_FROZEN_INPUTS)/generated-src/grh
GRHSIM_XS_NOOP_HOME := $(GRHSIM_XS_BUILD_ROOT)/testcase/xiangshan
GRHSIM_XS_CLANG_BIN ?= $(dir $(shell command -v clang-22))
GRHSIM_XS_CC := $(GRHSIM_XS_CLANG_BIN)clang
GRHSIM_XS_CXX := $(GRHSIM_XS_CLANG_BIN)clang++
GRHSIM_XIANGSHAN_BENCH_COMPILE_JOBS ?= 28
GRHSIM_XS_COMPILE_TIMEOUT_SECONDS ?= 2400
GRHSIM_XS_COMPILE_MEMORY_MAX_BYTES ?= 150323855360
GRHSIM_XIANGSHAN_BENCH_SAMPLE_JOBS ?= 4
GRHSIM_XS_SAMPLE_TIMEOUT ?= 5m
GRHSIM_XIANGSHAN_BENCH_PCH_OVERLAY ?=
GRHSIM_XIANGSHAN_BENCH_MODEL_MAKE_ARGS = $(if $(filter 1,$(GRHSIM_MODEL_PCH)),$(if $(GRHSIM_XIANGSHAN_BENCH_PCH_OVERLAY),-f Makefile -f $(abspath $(GRHSIM_XIANGSHAN_BENCH_PCH_OVERLAY))))
GRHSIM_MODEL_PCH ?= 1
GRHSIM_XS_OPTIMIZE := -std=c++20 -O3 -march=native -fno-strict-aliasing
GRHSIM_XIANGSHAN_BENCH_MODEL_CXXFLAGS := $(GRHSIM_XS_OPTIMIZE) -DWOLVRIX_GRHSIM_PERF=0 -DWOLVRIX_GRHSIM_SN_TIMING=0
GRHSIM_XS_API_OPTIMIZE ?= $(GRHSIM_XIANGSHAN_BENCH_MODEL_CXXFLAGS)
GRHSIM_XS_API_TIMEOUT ?= 3m
GRHSIM_XS_GSIM_SOURCE ?= $(GRHSIM_XS_BUILD_ROOT)/ptmp/firrtl-ingest/F49/gsim/gsim-compile/model
GRHSIM_XS_GSIM_BASELINE ?= $(GRHSIM_XIANGSHAN_BENCH_WORK)/gsim-baseline
GRHSIM_XS_GSIM_TIMEOUT_SECONDS ?= 1200
GRHSIM_XIANGSHAN_BENCH_GSIM_THREADS ?= 0
GRHSIM_XIANGSHAN_BENCH_EMU := $(abspath $(GRHSIM_XIANGSHAN_BENCH_BUILD_DIR))/emu/grhsim-compile/emu
GRHSIM_XS_COMPILE_TMP := $(abspath $(GRHSIM_XS_COMPILE_OUTPUT))/tmp
GRHSIM_XS_PYTHON_ENV = LC_ALL=C TMPDIR="$(GRHSIM_XS_COMPILE_TMP)" PYTHONDONTWRITEBYTECODE=1
GRHSIM_XS_BUILD_PYTHON = $(GRHSIM_XS_PYTHON_ENV) $(PYTHON) -S "$(GRHSIM_XS_BUILD_ROOT)/scripts/grhsim/xiangshan_build.py"
GRHSIM_XS_TIMED_CXX = /usr/bin/time -a -o $(1) -f '%e|%U|%S|%M|%x|%C' $(GRHSIM_XS_CXX)
PYTHON ?= python3

.PHONY: sample_grhsim_xiangshan_bench_compile build_grhsim_xiangshan_bench_emu refresh_grhsim_xiangshan_bench_api _grhsim_xiangshan_bench_compile_check
.PHONY: build_grhsim_xiangshan_gsim_baseline

# Compile the frozen GSIM sources with the same optimization and job count as F54.
build_grhsim_xiangshan_gsim_baseline:
	@case "$$(realpath -m "$(GRHSIM_XS_GSIM_BASELINE)")" in "$$(realpath -m "$(GRHSIM_XIANGSHAN_BENCH_WORK)")/"*) ;; *) exit 2 ;; esac
	@test ! -e "$(GRHSIM_XS_GSIM_BASELINE)/gsim-compile/model"
	@mkdir -p "$(GRHSIM_XS_GSIM_BASELINE)/gsim-compile/model" "$(GRHSIM_XS_GSIM_BASELINE)/tmp"
	@cp --reflink=auto "$(GRHSIM_XS_GSIM_SOURCE)"/*.cpp "$(GRHSIM_XS_GSIM_SOURCE)"/*.h "$(GRHSIM_XS_GSIM_BASELINE)/gsim-compile/model/"
	+@set -e; output="$(abspath $(GRHSIM_XS_GSIM_BASELINE))"; status=0; \
	LC_ALL=C TMPDIR="$$output/tmp" /usr/bin/time -v -o "$$output/compile.time" \
		timeout --signal=KILL "$(GRHSIM_XS_GSIM_TIMEOUT_SECONDS)s" \
		$(MAKE) --no-print-directory -C "$(GRHSIM_XS_NOOP_HOME)/difftest" -j "$(GRHSIM_XIANGSHAN_BENCH_COMPILE_JOBS)" gsim-build-emu \
		BUILD_DIR="$$output" RTL_DIR="$(GRHSIM_XIANGSHAN_BENCH_FROZEN_INPUTS)/rtl-build/rtl" \
		GEN_CSRC_DIR="$(GRHSIM_XIANGSHAN_BENCH_FROZEN_INPUTS)/generated-src/gsim" GEN_VSRC_DIR="$(GRHSIM_XIANGSHAN_BENCH_FROZEN_INPUTS)/generated-src/gsim" \
		THIS_MAKEFILE="$(GRHSIM_XIANGSHAN_BENCH_FROZEN_INPUTS)/SHA256SUMS" NOOP_HOME="$(GRHSIM_XS_NOOP_HOME)" \
		NUM_CORES=1 RTL_SUFFIX=sv WITH_CHISELDB=0 WITH_CONSTANTIN=0 GSIM=1 EMU_THREADS="$(GRHSIM_XIANGSHAN_BENCH_GSIM_THREADS)" \
		EMU_OPTIMIZE="$(GRHSIM_XS_OPTIMIZE)" GSIM_EMIT_RUNTIME_PROFILE=0 \
		PGO_WORKLOAD= PGO_CFLAGS= PGO_LDFLAGS= PGO_BOLT=0 CC="$(GRHSIM_XS_CC)" GSIM_CXX="$(GRHSIM_XS_CXX)" \
		> "$$output/compile.log" 2>&1 || status=$$?; \
	printf '%d\n' "$$status" > "$$output/status"; exit "$$status"

_grhsim_xiangshan_bench_compile_check:
	@root="$$(realpath -m "$(GRHSIM_XIANGSHAN_BENCH_WORK)")"; \
	for path in "$(GRHSIM_XIANGSHAN_BENCH_MODEL_DIR)" "$(GRHSIM_XIANGSHAN_BENCH_BUILD_DIR)" "$(GRHSIM_XS_COMPILE_OUTPUT)"; do \
		case "$$(realpath -m "$$path")" in "$$root/"*) ;; \
			*) echo "Model, build and compile output must be inside $$root" >&2; exit 2 ;; \
		esac; \
	done
	@test -s "$(GRHSIM_XIANGSHAN_BENCH_MODEL_DIR)/Makefile" && test -s "$(GRHSIM_XIANGSHAN_BENCH_MODEL_DIR)/grhsim_SimTop.hpp"
	@test -s "$(GRHSIM_XIANGSHAN_BENCH_FROZEN_GEN_CSRC)/difftest-dpic.cpp" && test -s "$(GRHSIM_XIANGSHAN_BENCH_FROZEN_INPUTS)/SHA256SUMS"
	@test -x "$(GRHSIM_XS_CC)" && test -x "$(GRHSIM_XS_CXX)"
	@mkdir -p "$(GRHSIM_XS_COMPILE_TMP)"

refresh_grhsim_xiangshan_bench_api: _grhsim_xiangshan_bench_compile_check
	@test -s "$(GRHSIM_XIANGSHAN_BENCH_MODEL_DIR)/libgrhsim_SimTop.a"
	+@output="$(abspath $(GRHSIM_XS_COMPILE_OUTPUT))"; command_log="$$output/api-refresh.commands.time"; \
	: > "$$command_log"; \
	LC_ALL=C TMPDIR="$(GRHSIM_XS_COMPILE_TMP)" /usr/bin/time -v -o "$$output/api-refresh.time" \
		timeout --kill-after=10s "$(GRHSIM_XS_API_TIMEOUT)" \
		$(MAKE) --no-print-directory -j1 -C "$(abspath $(GRHSIM_XIANGSHAN_BENCH_MODEL_DIR))" $(GRHSIM_XIANGSHAN_BENCH_MODEL_MAKE_ARGS) \
		--what-if=grhsim_SimTop_api.cpp all GRHSIM_MODEL_PCH="$(GRHSIM_MODEL_PCH)" \
		CXX="$(call GRHSIM_XS_TIMED_CXX,$$command_log)" CXXFLAGS="$(GRHSIM_XS_API_OPTIMIZE)" \
		> "$$output/api-refresh.log" 2>&1

sample_grhsim_xiangshan_bench_compile: _grhsim_xiangshan_bench_compile_check
	@$(GRHSIM_XS_BUILD_PYTHON) prepare "$(GRHSIM_XIANGSHAN_BENCH_MODEL_DIR)" "$(GRHSIM_XS_COMPILE_OUTPUT)"
	+@set -e; output="$(abspath $(GRHSIM_XS_COMPILE_OUTPUT))"; \
	overall_status=0; for mode in plain pch; do \
		pch=0; if [ "$$mode" = pch ]; then pch=1; fi; \
		sample="$$output/$$mode"; command_log="$$sample/commands.time"; \
		set -- -f Makefile; \
		if [ "$$pch" = 1 ] && [ -n "$(GRHSIM_XIANGSHAN_BENCH_PCH_OVERLAY)" ]; then \
			set -- -f Makefile -f "$(abspath $(GRHSIM_XIANGSHAN_BENCH_PCH_OVERLAY))"; \
		fi; \
		: > "$$command_log"; \
		status=0; LC_ALL=C TMPDIR="$(GRHSIM_XS_COMPILE_TMP)" /usr/bin/time -v -o "$$sample/compile.time" \
			timeout --kill-after=10s "$(GRHSIM_XS_SAMPLE_TIMEOUT)" \
			$(MAKE) --no-print-directory -B -j "$(GRHSIM_XIANGSHAN_BENCH_SAMPLE_JOBS)" -C "$$sample" "$$@" \
			CXX="$(call GRHSIM_XS_TIMED_CXX,$$command_log)" CXXFLAGS="$(GRHSIM_XIANGSHAN_BENCH_MODEL_CXXFLAGS)" \
			GRHSIM_MODEL_PCH="$$pch" $$(cat "$$sample/targets.txt") > "$$sample/compile.log" 2>&1 || status=$$?; \
		printf '%d\n' "$$status" > "$$sample/status"; \
		if [ "$$status" -ne 0 ]; then tail -n 20 "$$sample/compile.log"; overall_status=$$status; fi; \
	done; \
	$(GRHSIM_XS_BUILD_PYTHON) sample-summary "$$output" "$(GRHSIM_XIANGSHAN_BENCH_SAMPLE_JOBS)" "$(GRHSIM_XIANGSHAN_BENCH_COMPILE_JOBS)"; \
	exit "$$overall_status"

build_grhsim_xiangshan_bench_emu: _grhsim_xiangshan_bench_compile_check
	@if [ "$(GRHSIM_MODEL_PCH)" = 1 ] && [ -z "$(GRHSIM_XIANGSHAN_BENCH_PCH_OVERLAY)" ]; then \
		rg -q --fixed-strings 'GRHSIM_MODEL_PCH' "$(GRHSIM_XIANGSHAN_BENCH_MODEL_DIR)/Makefile" || \
			{ echo "Generated Makefile needs a PCH rule or GRHSIM_XIANGSHAN_BENCH_PCH_OVERLAY" >&2; exit 2; }; \
	fi
	@cd "$(GRHSIM_XIANGSHAN_BENCH_FROZEN_INPUTS)" && \
		awk '$$2 ~ /^(.\/)?generated-src\/grh\//' SHA256SUMS | sha256sum --strict -c - > "$(abspath $(GRHSIM_XS_COMPILE_OUTPUT))/harness.sha256.check.log"
	+@set -e; output="$(abspath $(GRHSIM_XS_COMPILE_OUTPUT))"; command_log="$$output/commands.time"; \
	: > "$$command_log"; \
	rm -f "$$output/compile.time"; \
	status=0; $(GRHSIM_XS_PYTHON_ENV) $(PYTHON) -S "$(GRHSIM_XS_BUILD_ROOT)/scripts/run_resource_capped.py" \
		--memory-max-bytes "$(GRHSIM_XS_COMPILE_MEMORY_MAX_BYTES)" --runtime-max-seconds "$(GRHSIM_XS_COMPILE_TIMEOUT_SECONDS)" \
		--output "$$output/resources.json" -- /usr/bin/time -v -o "$$output/compile.time" \
		$(MAKE) --no-print-directory -C "$(GRHSIM_XS_NOOP_HOME)/difftest" -j "$(GRHSIM_XIANGSHAN_BENCH_COMPILE_JOBS)" emu \
		BUILD_DIR="$(abspath $(GRHSIM_XIANGSHAN_BENCH_BUILD_DIR))/emu" GEN_CSRC_DIR="$(abspath $(GRHSIM_XIANGSHAN_BENCH_FROZEN_GEN_CSRC))" \
		THIS_MAKEFILE="$(abspath $(GRHSIM_XIANGSHAN_BENCH_FROZEN_INPUTS))/SHA256SUMS" \
		NOOP_HOME="$(GRHSIM_XS_NOOP_HOME)" NUM_CORES=1 WITH_CHISELDB=0 WITH_CONSTANTIN=0 \
		VM_BUILD_JOBS="$(GRHSIM_XIANGSHAN_BENCH_COMPILE_JOBS)" GRHSIM_MODEL_MAKE_J="$(GRHSIM_XIANGSHAN_BENCH_MODEL_MAKE_ARGS)" \
		GRHSIM=1 GRHSIM_MODEL_DIR="$(abspath $(GRHSIM_XIANGSHAN_BENCH_MODEL_DIR))" \
		EMU_THREADS=0 EMU_OPTIMIZE="$(GRHSIM_XS_OPTIMIZE)" GRHSIM_MODEL_CXXFLAGS="$(GRHSIM_XIANGSHAN_BENCH_MODEL_CXXFLAGS)" \
		WOLVRIX_GRHSIM_PERF=0 WOLVRIX_GRHSIM_SN_TIMING=0 WOLVRIX_GRHSIM_WAVEFORM=0 \
		PGO_WORKLOAD= PGO_CFLAGS= PGO_LDFLAGS= PGO_BOLT=0 \
		CC="$(GRHSIM_XS_CC)" CXX="$(call GRHSIM_XS_TIMED_CXX,$$command_log)" GRHSIM_MODEL_PCH="$(GRHSIM_MODEL_PCH)" \
		> "$$output/compile.log" 2>&1 || status=$$?; \
	printf '%d\n' "$$status" > "$$output/status"; \
	$(GRHSIM_XS_BUILD_PYTHON) build-summary "$$output" "$(GRHSIM_XIANGSHAN_BENCH_EMU)" "$(GRHSIM_XIANGSHAN_BENCH_COMPILE_JOBS)" "$(GRHSIM_MODEL_PCH)"; \
	if [ "$$status" -ne 0 ]; then tail -n 20 "$$output/compile.log"; fi; \
	exit "$$status"

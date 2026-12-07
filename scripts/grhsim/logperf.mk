# Standalone LogPerfEndpoint from the frozen F49 XiangShan input.
LOGPERF_ROOT ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F54/logperf/r60
LOGPERF_ROUND ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F54/rounds/R60
LOGPERF_INPUT := $(abspath $(LOGPERF_ROOT))/input
LOGPERF_F49 := $(REPO_ROOT)/ptmp/firrtl-ingest/F49
LOGPERF_PYTHON ?= $(REPO_ROOT)/.venv/bin/python
LOGPERF_SCRIPTS := $(REPO_ROOT)/scripts/grhsim
LOGPERF_STAGED_BUILD ?= $(LOGPERF_ROUND)/../R56/build
LOGPERF_EVENT_PACKAGE ?= $(ROB_FRONTIER_PACKAGE)
LOGPERF_GSIM ?= $(ROB_GSIM)
LOGPERF_CXX ?= $(GRHSIM_XS_CXX)
LOGPERF_JOBS ?= 28
LOGPERF_THREADS ?= 16
LOGPERF_TU_FUNCTIONS ?= 256
LOGPERF_MODELS ?= gsim event-staged
LOGPERF_ORDERS ?= original shuffle-43 shuffle-44
LOGPERF_TASK_MEMORY := 17179869184
LOGPERF_GENERATE_MEMORY := 34359738368
LOGPERF_COMPILE_MEMORY := 51539607552
LOGPERF_GENERATE_LIMIT := 300
LOGPERF_COMPILE_LIMIT := 247
LOGPERF_EXTRACT_LIMIT := 120
LOGPERF_TRACE ?= $(abspath $(LOGPERF_ROOT))/trace.bin
LOGPERF_WIDTH_INVENTORY ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F54/logperf/trace/historical-signals.tsv
LOGPERF_DYNAMIC ?= 0
LOGPERF_PROVENANCE ?= 1
LOGPERF_ATTEMPT ?=
LOGPERF_WAIT_LOCK ?= 0
LOGPERF_ROUTE ?=
LOGPERF_REGRESSION := $(LOGPERF_ROUND)/regression
LOGPERF_REGRESSION_DEPS := $(WOLVRIX_DIR)/build/_deps
LOGPERF_REGRESSION_CMAKE = -DFETCHCONTENT_FULLY_DISCONNECTED=ON \
    -DFETCHCONTENT_SOURCE_DIR_CLI11=$(LOGPERF_REGRESSION_DEPS)/cli11-src \
    -DFETCHCONTENT_SOURCE_DIR_FMT=$(LOGPERF_REGRESSION_DEPS)/fmt-src \
    -DFETCHCONTENT_SOURCE_DIR_MIMALLOC=$(LOGPERF_REGRESSION_DEPS)/mimalloc-src \
    -DFETCHCONTENT_SOURCE_DIR_TBB=$(LOGPERF_REGRESSION_DEPS)/tbb-src
logperf_model_root = $(abspath $(LOGPERF_ROOT))/$(1)$(if $(and $(filter 1,$(LOGPERF_DYNAMIC)),$(filter event-staged,$(1))),-counts)$(LOGPERF_ATTEMPT)
LOGPERF_MODEL := $(call logperf_model_root,$(LOGPERF_ROUTE))
LOGPERF_CXXFLAGS := $(GRHSIM_XS_OPTIMIZE)
LOGPERF_EVENT_CXXFLAGS := $(GRHSIM_XIANGSHAN_BENCH_MODEL_CXXFLAGS) $(if $(filter 1,$(LOGPERF_PROVENANCE)),-gline-tables-only)
LOGPERF_GSIM_CXXFLAGS := $(LOGPERF_CXXFLAGS) -gline-tables-only -DGSIM -fbracket-depth=2048 -Wno-parentheses-equality
LOGPERF_ENV = env TMPDIR="$(abspath $(LOGPERF_ROOT))/tmp" LC_ALL=C PYTHONDONTWRITEBYTECODE=1 CCACHE_DISABLE=1 DEBUGINFOD_URLS=
logperf_cap = $(LOGPERF_ENV) flock $(if $(filter 1,$(LOGPERF_WAIT_LOCK)),-w 120,-n) "$(LOGPERF_ROUND)/workflow.lock" \
    "$(LOGPERF_PYTHON)" -S "$(REPO_ROOT)/scripts/run_resource_capped.py" --memory-max-bytes "$(3)" --runtime-max-seconds "$(2)" \
    --output "$(LOGPERF_ROUND)/$(1).resources.json" --
logperf_recursive = $(MAKE) --no-print-directory -j1
logperf_note = printf -- '- %s %s\n' "$$(date +%T)" "$(1)" >>"$(LOGPERF_ROUND)/progress.md"
logperf_result = $$(jq -r '[.result,.elapsed_s,.memory_peak_bytes] | join(" / ")' "$(LOGPERF_ROUND)/$(1).resources.json")

.PHONY: logperf_preflight logperf_extract logperf_generate logperf_compile logperf_regression
.PHONY: _logperf_generate _logperf_compile _logperf_link

logperf_preflight:
	@mkdir -p "$(abspath $(LOGPERF_ROOT))/tmp"
	@$(call logperf_cap,preflight-generate,15,$(LOGPERF_GENERATE_MEMORY)) /usr/bin/true
	@$(call logperf_cap,preflight-compile,15,$(LOGPERF_COMPILE_MEMORY)) /usr/bin/true

logperf_extract:
	@mkdir -p "$(LOGPERF_INPUT)" "$(abspath $(LOGPERF_ROOT))/tmp"
	@$(call logperf_note,开始抽取端点并补全宽度)
	@status=0; $(call logperf_cap,extract,$(LOGPERF_EXTRACT_LIMIT),$(LOGPERF_TASK_MEMORY)) "$(LOGPERF_PYTHON)" -S \
	    "$(LOGPERF_SCRIPTS)/logperf_extract.py" "$(LOGPERF_F49)/inputs/SimTop.fir" \
	    "$(LOGPERF_F49)/inputs/event-sources.json" "$(LOGPERF_F49)/identity.json" "$(LOGPERF_INPUT)" \
	    "$(LOGPERF_WIDTH_INVENTORY)" \
	    "$(LOGPERF_F49)/inputs/rtl-build/rtl/LogPerfEndpoint.sv" \
	    >"$(LOGPERF_ROUND)/extract.log" 2>&1 || status=$$?; \
	    $(call logperf_note,端点抽取退出 $$status，$(call logperf_result,extract)); exit $$status

logperf_generate:
	@mkdir -p "$(abspath $(LOGPERF_ROOT))/tmp"
	@set -eu; result=0; for route in $(LOGPERF_MODELS); do \
	    name="$$route$(if $(filter 1,$(LOGPERF_DYNAMIC)),-counts)$(LOGPERF_ATTEMPT)"; status=0; \
	    $(call logperf_note,开始生成 $$name); \
	    $(call logperf_cap,generate-$$name,$(LOGPERF_GENERATE_LIMIT),$(LOGPERF_GENERATE_MEMORY)) \
	        $(logperf_recursive) _logperf_generate LOGPERF_ROUTE="$$route" \
	        >"$(LOGPERF_ROUND)/generate-$$name.log" 2>&1 || status=$$?; \
	    if (( status == 0 )); then test -f "$(call logperf_model_root,$$route)/.generated" || status=$$?; fi; \
	    $(call logperf_note,生成 $$name 退出 $$status，$(call logperf_result,generate-$$name)); \
	    if (( status != 0 )); then result=$$status; fi; \
	done; exit $$result

_logperf_generate:
	@test -s "$(LOGPERF_INPUT)/LogPerfEndpoint.fir" && test -s "$(LOGPERF_INPUT)/event-sources.json"
	@test ! -e "$(LOGPERF_MODEL)/.generated" && test ! -e "$(LOGPERF_MODEL)/.generation-incomplete"
	@mkdir -p "$(LOGPERF_MODEL)/model"
	@touch "$(LOGPERF_MODEL)/.generation-incomplete"
ifeq ($(LOGPERF_ROUTE),gsim)
	@test -s "$(LOGPERF_INPUT)/LogPerfEndpoint_gsim.fir"
	@printf '%s  %s\n' "$$(jq -er '.tool.sha256' "$(LOGPERF_F49)/gsim/build-identity.json")" "$(LOGPERF_GSIM)" | sha256sum -c -
	@/usr/bin/time -v -o "$(LOGPERF_MODEL)/generation.time" \
	    env GSIM_EMIT_RUNTIME_PROFILE=0 "$(LOGPERF_GSIM)" $(ROB_GSIM_FLAGS) \
	    --dump-stats-json --dump-stages=Final --dir "$(LOGPERF_MODEL)/model" "$(LOGPERF_INPUT)/LogPerfEndpoint_gsim.fir"
	@"$(LOGPERF_PYTHON)" -S "$(ROB_COMPONENT_SCRIPTS)/fix_gsim_array_ports.py" \
	    --top LogPerfEndpoint --dir "$(LOGPERF_MODEL)/model"
	@test -s "$(LOGPERF_MODEL)/model/LogPerfEndpoint.h"
	@test -s "$(LOGPERF_MODEL)/model/LogPerfEndpoint0.cpp"
	@test -s "$(LOGPERF_MODEL)/model/LogPerfEndpoint_supernode_stats.json"
else ifneq ($(filter $(LOGPERF_ROUTE),event-staged event),)
	@/usr/bin/time -v -o "$(LOGPERF_MODEL)/generation.time" \
	    env WOLVRIX_INGEST_TRANSACTION_DIR="$(LOGPERF_MODEL)/transactions" \
	    $(if $(filter event-staged,$(LOGPERF_ROUTE)),\
	        GRHSIM_TRACK_PROVENANCE=$(LOGPERF_PROVENANCE) WOLVRIX_GRHSIM_CROSS_NODE_VALUES=1 PYTHONPATH="$(abspath $(LOGPERF_STAGED_BUILD))/python",\
	        WOLVRIX_GRHSIM_ELIDE_REDUNDANT_MASKS=1 WOLVRIX_GRHSIM_STANDALONE_SUPERNODE_MAX_LINES=8192 \
	        WOLVRIX_GRHSIM_SHARED_COMPUTE_BYTES=all WOLVRIX_GRHSIM_SHARED_PENDING_COMPUTE_BYTES=all \
	        WOLVRIX_GRHSIM_SHARED_SCALAR_WRITERS=all PYTHONPATH="$(abspath $(LOGPERF_EVENT_PACKAGE))") \
	    "$(LOGPERF_PYTHON)" -S "$(REPO_ROOT)/scripts/wolvrix_xs_grhsim.py" \
	    "$(LOGPERF_INPUT)/event-sources.json" LogPerfEndpoint \
	    "$(LOGPERF_MODEL)/flat.json" "$(LOGPERF_MODEL)/final.json" "$(LOGPERF_MODEL)/roundtrip.json" \
	    "$(LOGPERF_INPUT)/event-sources.json" info --sources-manifest "$(LOGPERF_INPUT)/event-sources.json" \
	    --no-roundtrip-verify --no-store-grh-checkpoints --no-inspection-artifacts \
	    --emit-cpp-dir "$(LOGPERF_MODEL)/model" \
	    $(if $(filter event-staged,$(LOGPERF_ROUTE)),\
	        $(GRHSIM_EVENT_ENTRY_FLAGS) --checkpoint-dir "$(LOGPERF_MODEL)" --max-supernode-nodes "$(GRHSIM_EVENT_PARTITION_CAPACITY)" \
	        --event-staged-duplicate-epsilon 0 --max-round "$(GRHSIM_EVENT_MAX_EVAL_ROUNDS)",\
	        --simulation-model event --flatten-threads "$(GRHSIM_PIPELINE_THREADS)" $(ROB_FRONTIER_FLAGS))
	@test -s "$(LOGPERF_MODEL)/model/grhsim_LogPerfEndpoint.hpp"
ifeq ($(LOGPERF_ROUTE)$(LOGPERF_PROVENANCE),event-staged1)
	@test -s "$(LOGPERF_MODEL)/model/provenance.tsv"
endif
else
	@echo 'Invalid LOGPERF_ROUTE' >&2; exit 2
endif
	@mv "$(LOGPERF_MODEL)/.generation-incomplete" "$(LOGPERF_MODEL)/.generated"

_logperf_generate: private GRHSIM_PIPELINE_THREADS = $(LOGPERF_THREADS)
_logperf_generate: private GRHSIM_EMIT_MAX_TU_FUNCTIONS = $(LOGPERF_TU_FUNCTIONS)

logperf_compile:
	@mkdir -p "$(abspath $(LOGPERF_ROOT))/tmp"
	@set -eu; result=0; for route in $(LOGPERF_MODELS); do \
	    name="$$route$(if $(filter 1,$(LOGPERF_DYNAMIC)),-counts)$(LOGPERF_ATTEMPT)"; status=0; \
	    $(call logperf_note,开始编译 $$name); \
	    $(call logperf_cap,compile-$$name,$(LOGPERF_COMPILE_LIMIT),$(LOGPERF_COMPILE_MEMORY)) \
	        $(logperf_recursive) _logperf_compile LOGPERF_ROUTE="$$route" \
	        >"$(LOGPERF_ROUND)/compile-$$name.log" 2>&1 || status=$$?; \
	    if (( status == 0 )); then test -x "$(call logperf_model_root,$$route)/smoke" || status=$$?; fi; \
	    $(call logperf_note,编译 $$name 退出 $$status，$(call logperf_result,compile-$$name)); \
	    if (( status != 0 )); then result=$$status; fi; \
	done; exit $$result

_logperf_compile:
ifneq ($(filter $(LOGPERF_ROUTE),gsim event-staged event),)
	@test -f "$(LOGPERF_MODEL)/.generated" && test ! -e "$(LOGPERF_MODEL)/.generation-incomplete"
endif
ifeq ($(LOGPERF_ROUTE),gsim)
	@mkdir -p "$(LOGPERF_MODEL)/obj"
	+@/usr/bin/time -v -o "$(LOGPERF_MODEL)/compile.time" \
	    $(MAKE) --no-print-directory -f "$(LOGPERF_SCRIPTS)/rob-gsim-build.mk" -j"$(LOGPERF_JOBS)" \
	    MODEL="$(LOGPERF_MODEL)" TOP=LogPerfEndpoint CXX="$(LOGPERF_CXX)" CXXFLAGS="$(LOGPERF_GSIM_CXXFLAGS)"
else ifneq ($(filter $(LOGPERF_ROUTE),event-staged event),)
	+@/usr/bin/time -v -o "$(LOGPERF_MODEL)/compile.time" \
	    $(MAKE) --no-print-directory -C "$(LOGPERF_MODEL)/model" -j"$(LOGPERF_JOBS)" \
	    GRHSIM_MODEL_PCH="$(GRHSIM_MODEL_PCH)" CXX="$(LOGPERF_CXX)" CXXFLAGS="$(LOGPERF_EVENT_CXXFLAGS)"
	@set -o pipefail; ar t "$(LOGPERF_MODEL)/model/libgrhsim_LogPerfEndpoint.a" | \
	    sed 's|^|$(LOGPERF_MODEL)/model/|' >"$(LOGPERF_MODEL)/objects.rsp"
endif
	+@$(logperf_recursive) _logperf_link

_logperf_link:
	@test -s "$(LOGPERF_MODEL)/objects.rsp"
	@"$(LOGPERF_CXX)" $(LOGPERF_CXXFLAGS) -I"$(LOGPERF_MODEL)/model" \
	    $(if $(filter gsim,$(LOGPERF_ROUTE)),-DLOGPERF_GSIM=1 -fbracket-depth=2048) \
	    -c "$(LOGPERF_SCRIPTS)/logperf_smoke.cpp" -o "$(LOGPERF_MODEL)/smoke.o"
	@"$(LOGPERF_CXX)" $(LOGPERF_CXXFLAGS) "$(LOGPERF_MODEL)/smoke.o" \
	    @"$(LOGPERF_MODEL)/objects.rsp" -o "$(LOGPERF_MODEL)/smoke.partial"
	@mv "$(LOGPERF_MODEL)/smoke.partial" "$(LOGPERF_MODEL)/smoke"
	@"$(LOGPERF_MODEL)/smoke"

logperf_regression:
	@mkdir -p "$(abspath $(LOGPERF_ROOT))/tmp" "$(LOGPERF_REGRESSION)"
	@status=0; $(call logperf_note,开始 make test_grhsim_all); \
	    $(call logperf_cap,regression,1000,$(LOGPERF_TASK_MEMORY)) \
	    env GRHSIM_TRACK_PROVENANCE=0 PATH="$(dir $(LOGPERF_PYTHON)):$(dir $(LOGPERF_CXX)):$$PATH" taskset -c 24-31 \
	    $(logperf_recursive) test_grhsim_all PYTHON="$(LOGPERF_PYTHON)" \
	    CC="$(GRHSIM_XS_CC)" CXX="$(LOGPERF_CXX)" \
	    GRHSIM_EMIT_WORK="$(LOGPERF_REGRESSION)" WOLVRIX_BUILD_DIR="$(LOGPERF_REGRESSION)/build" \
	    WOLVRIX_CMAKE_ARGS="$(LOGPERF_REGRESSION_CMAKE)" \
	    WOLVRIX_TEST_TMP="$(LOGPERF_REGRESSION)/tmp" WOLVRIX_TEST_CCACHE="$(LOGPERF_REGRESSION)/ccache" \
	    GRHSIM_FROZEN_EVENT_BASELINE="$(LOGPERF_ROUND)/../R50/regression" \
	    GRHSIM_BUILD_JOBS=8 GRHSIM_TEST_CASE_JOBS=1 >"$(LOGPERF_REGRESSION)/test_grhsim_all.log" 2>&1 || status=$$?; \
	    $(call logperf_note,make test_grhsim_all 退出 $$status，$(call logperf_result,regression)); \
	    exit $$status

include $(LOGPERF_SCRIPTS)/logperf-gsim.mk
include $(LOGPERF_SCRIPTS)/logperf-r61.mk
-include $(LOGPERF_SCRIPTS)/logperf-trace.mk
include $(LOGPERF_SCRIPTS)/logperf-replay.mk
include $(LOGPERF_SCRIPTS)/logperf-measure.mk
include $(LOGPERF_SCRIPTS)/logperf-count.mk
include $(LOGPERF_SCRIPTS)/logperf-r62-iteration.mk

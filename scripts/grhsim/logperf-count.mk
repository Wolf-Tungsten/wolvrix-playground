# Instrumented LogPerfEndpoint builds for execution counts only.
LOGPERF_COUNTS_ROOT := $(LOGPERF_R62_ROOT)/counts
LOGPERF_COUNTS_OUT := $(LOGPERF_R62_ROUND)/counts
LOGPERF_COUNTS_STAGED := $(LOGPERF_COUNTS_ROOT)/event-staged-counts
LOGPERF_COUNTS_GSIM := $(LOGPERF_COUNTS_ROOT)/gsim
LOGPERF_COUNTS_ROUTE ?= event-staged
LOGPERF_COUNTS_MODEL = $(if $(filter gsim,$(LOGPERF_COUNTS_ROUTE)),$(LOGPERF_COUNTS_GSIM),$(LOGPERF_COUNTS_STAGED))
LOGPERF_COUNTS_BINARY = $(LOGPERF_COUNTS_MODEL)/measure
LOGPERF_COUNTS_GSIM_FLAGS := $(filter-out -O3,$(LOGPERF_GSIM_CXXFLAGS)) -O1

logperf_counts_cap = flock -w 120 "$(LOGPERF_R62_LOCK)" env TMPDIR="$(LOGPERF_COUNTS_ROOT)/tmp" \
    LC_ALL=C PYTHONDONTWRITEBYTECODE=1 CCACHE_DISABLE=1 DEBUGINFOD_URLS= $(LOGPERF_R62_CAPPER) \
    --memory-max-bytes "$(3)" --runtime-max-seconds "$(2)" \
    --output "$(LOGPERF_COUNTS_OUT)/$(1).resources.json" --
logperf_counts_note = printf -- '- %s %s\n' "$$(date '+%F %T %Z')" "$(1)" >>"$(LOGPERF_R62_ROUND)/progress.md"

.PHONY: logperf_count_staged_build logperf_count_gsim_build logperf_count_run test_logperf_counts_compat _logperf_counts_dirs
.PHONY: _logperf_count_staged_prepare _logperf_count_gsim_generate _logperf_count_gsim_objects _logperf_count_gsim_tu7
.PHONY: _logperf_count_link _logperf_count_run

_logperf_counts_dirs:
	@mkdir -p "$(LOGPERF_COUNTS_ROOT)/tmp" "$(LOGPERF_COUNTS_OUT)/event-staged" "$(LOGPERF_COUNTS_OUT)/gsim"

test_logperf_counts_compat:
	@mkdir -p "$(REPO_ROOT)/ptmp/firrtl-ingest/F58/rounds/R19"
	@PYTHONDONTWRITEBYTECODE=1 "$(LOGPERF_PYTHON)" -S -m unittest discover \
	    -s "$(LOGPERF_SCRIPTS)" -p test_logperf_counts.py \
	    >"$(REPO_ROOT)/ptmp/firrtl-ingest/F58/rounds/R19/logperf-counts-test.log" 2>&1 || \
	    { cat "$(REPO_ROOT)/ptmp/firrtl-ingest/F58/rounds/R19/logperf-counts-test.log"; exit 1; }

logperf_count_staged_build: _logperf_counts_dirs
	+@$(call logperf_counts_cap,staged-generate,300,$(LOGPERF_TASK_MEMORY)) \
	    $(logperf_recursive) _logperf_generate LOGPERF_ROOT="$(LOGPERF_COUNTS_ROOT)" \
	    LOGPERF_ROUND="$(LOGPERF_COUNTS_OUT)" LOGPERF_INPUT="$(LOGPERF_REPLAY_R60)/input" \
	    LOGPERF_STAGED_BUILD="$(LOGPERF_R62_ROUND)/../R56/build" LOGPERF_ROUTE=event-staged \
	    GRHSIM_EVENT_DYNAMIC_COUNTS=1 LOGPERF_DYNAMIC=1 LOGPERF_PROVENANCE=0 >"$(LOGPERF_COUNTS_OUT)/staged-generate.log" 2>&1
	+@$(call logperf_counts_cap,staged-prepare,120,$(LOGPERF_TASK_MEMORY)) \
	    $(logperf_recursive) _logperf_count_staged_prepare >"$(LOGPERF_COUNTS_OUT)/staged-prepare.log" 2>&1
	+@$(call logperf_counts_cap,staged-compile,247,$(LOGPERF_TASK_MEMORY)) \
	    $(logperf_recursive) _logperf_compile LOGPERF_ROOT="$(LOGPERF_COUNTS_ROOT)" \
	    LOGPERF_ROUND="$(LOGPERF_COUNTS_OUT)" LOGPERF_ROUTE=event-staged \
	    GRHSIM_EVENT_DYNAMIC_COUNTS=1 LOGPERF_DYNAMIC=1 LOGPERF_PROVENANCE=0 >"$(LOGPERF_COUNTS_OUT)/staged-compile.log" 2>&1
	+@$(call logperf_counts_cap,staged-link,120,$(LOGPERF_TASK_MEMORY)) \
	    $(logperf_recursive) _logperf_count_link LOGPERF_COUNTS_ROUTE=event-staged >"$(LOGPERF_COUNTS_OUT)/staged-link.log" 2>&1
	@$(call logperf_counts_note,event-staged 动态计数构建完成)

_logperf_count_staged_prepare:
	@"$(LOGPERF_PYTHON)" -S "$(LOGPERF_SCRIPTS)/logperf_counts.py" prepare-event "$(LOGPERF_COUNTS_STAGED)/model"

logperf_count_gsim_build: _logperf_counts_dirs
	+@$(call logperf_counts_cap,gsim-generate,300,$(LOGPERF_TASK_MEMORY)) \
	    $(logperf_recursive) _logperf_count_gsim_generate >"$(LOGPERF_COUNTS_OUT)/gsim-generate.log" 2>&1
	+@$(call logperf_counts_cap,gsim-objects,247,$(LOGPERF_TASK_MEMORY)) \
	    $(logperf_recursive) _logperf_count_gsim_objects >"$(LOGPERF_COUNTS_OUT)/gsim-objects.log" 2>&1
	+@$(call logperf_counts_cap,gsim-tu7,2400,$(LOGPERF_COMPILE_MEMORY)) taskset -c "$(LOGPERF_GSIM_TU7_CPU)" \
	    $(logperf_recursive) _logperf_count_gsim_tu7 >"$(LOGPERF_COUNTS_OUT)/gsim-tu7.log" 2>&1
	+@$(call logperf_counts_cap,gsim-link,120,$(LOGPERF_TASK_MEMORY)) \
	    $(logperf_recursive) _logperf_count_link LOGPERF_COUNTS_ROUTE=gsim >"$(LOGPERF_COUNTS_OUT)/gsim-link.log" 2>&1
	@$(call logperf_counts_note,GSIM 动态计数构建完成)

_logperf_count_gsim_generate:
	@test ! -e "$(LOGPERF_COUNTS_GSIM)/model"
	@mkdir -p "$(LOGPERF_COUNTS_GSIM)/model" "$(LOGPERF_COUNTS_GSIM)/obj"
	@printf '%s  %s\n' "$$(jq -er '.tool.sha256' "$(LOGPERF_F49)/gsim/build-identity.json")" "$(LOGPERF_GSIM)" | sha256sum -c -
	@GSIM_EMIT_RUNTIME_PROFILE=1 "$(LOGPERF_GSIM)" $(ROB_GSIM_FLAGS) --dump-stats-json --dump-stages=Final \
	    --dir "$(LOGPERF_COUNTS_GSIM)/model" "$(LOGPERF_REPLAY_R60)/input/LogPerfEndpoint_gsim.fir"
	@"$(LOGPERF_PYTHON)" -S "$(ROB_COMPONENT_SCRIPTS)/fix_gsim_array_ports.py" \
	    --top LogPerfEndpoint --dir "$(LOGPERF_COUNTS_GSIM)/model"
	@for name in LogPerfEndpoint_0Final_Stats.json LogPerfEndpoint_supernode_stats.json; do \
	    cmp "$(LOGPERF_COUNTS_GSIM)/model/$$name" "$(LOGPERF_GSIM_R60)/model/$$name" || exit; \
	done

_logperf_count_gsim_objects:
	+@$(MAKE) --no-print-directory -f "$(LOGPERF_SCRIPTS)/rob-gsim-build.mk" -j"$(LOGPERF_JOBS)" \
	    MODEL="$(LOGPERF_COUNTS_GSIM)" TOP=LogPerfEndpoint CXX="$(LOGPERF_CXX)" CXXFLAGS="$(LOGPERF_COUNTS_GSIM_FLAGS)" \
	    $(foreach unit,0 1 2 3 4 5 6 8,"$(LOGPERF_COUNTS_GSIM)/obj/LogPerfEndpoint$(unit).o")

_logperf_count_gsim_tu7:
	+@$(MAKE) --no-print-directory -f "$(LOGPERF_SCRIPTS)/rob-gsim-build.mk" -j1 \
	    MODEL="$(LOGPERF_COUNTS_GSIM)" TOP=LogPerfEndpoint CXX="$(LOGPERF_CXX)" CXXFLAGS="$(LOGPERF_COUNTS_GSIM_FLAGS)"

_logperf_count_link:
	@test -s "$(LOGPERF_COUNTS_MODEL)/objects.rsp"
	@printf 'name\toffset\thandle\twidth\tsample\n' >"$(LOGPERF_COUNTS_MODEL)/empty-registers.tsv"
	@"$(LOGPERF_PYTHON)" -S "$(LOGPERF_SCRIPTS)/logperf_replay_adapter.py" \
	    "$(LOGPERF_REPLAY_R60)/input/LogPerfEndpoint.fir" \
	    "$(LOGPERF_COUNTS_MODEL)/model/$(if $(filter gsim,$(LOGPERF_COUNTS_ROUTE)),LogPerfEndpoint.h,grhsim_LogPerfEndpoint.hpp)" \
	    "$(LOGPERF_COUNTS_MODEL)/empty-registers.tsv" "$(LOGPERF_COUNTS_MODEL)/logperf_adapter.inc" \
	    $(if $(filter gsim,$(LOGPERF_COUNTS_ROUTE)),--gsim)
	@"$(LOGPERF_CXX)" -std=c++20 -O2 -fbracket-depth=2048 \
	    $(if $(filter gsim,$(LOGPERF_COUNTS_ROUTE)),-DLOGPERF_GSIM=1 -DLOGPERF_MEASURE_COUNTS=1) \
	    -I"$(LOGPERF_COUNTS_MODEL)/model" -I"$(LOGPERF_COUNTS_MODEL)" \
	    "$(LOGPERF_SCRIPTS)/logperf_measure.cpp" @"$(LOGPERF_COUNTS_MODEL)/objects.rsp" -o "$(LOGPERF_COUNTS_BINARY).partial"
	@mv "$(LOGPERF_COUNTS_BINARY).partial" "$(LOGPERF_COUNTS_BINARY)"

logperf_count_run: _logperf_counts_dirs
	@test "$(LOGPERF_COUNTS_ROUTE)" = event-staged -o "$(LOGPERF_COUNTS_ROUTE)" = gsim
	@test -x "$(LOGPERF_COUNTS_BINARY)"
	+@$(call logperf_counts_cap,$(LOGPERF_COUNTS_ROUTE)-run,120,$(LOGPERF_TASK_MEMORY)) \
	    $(logperf_recursive) _logperf_count_run >"$(LOGPERF_COUNTS_OUT)/$(LOGPERF_COUNTS_ROUTE)/run.log" 2>&1
	@$(call logperf_counts_note,$(LOGPERF_COUNTS_ROUTE) 动态计数窗口完成)

_logperf_count_run:
	@set -eu; output="$(LOGPERF_COUNTS_OUT)/$(LOGPERF_COUNTS_ROUTE)"; \
	    copy="$$(mktemp -d "$(LOGPERF_COUNTS_ROOT)/tmp/run.XXXXXXXX")"; \
	    test "$$(findmnt -T "$$copy" -n -o FSTYPE)" = ext4; \
	    cp --reflink=never "$(LOGPERF_COUNTS_BINARY)" "$$copy/measure"; \
	    taskset -c 2 setarch -R env WOLVRIX_GRHSIM_COUNTS_PATH="$$output/counts" \
	        WOLVRIX_GRHSIM_COUNTS_EVAL_OFFSET=98 WOLVRIX_GRHSIM_COUNTS_EVALS_PER_CYCLE=2 \
	        EMU_RUNTIME_PROFILE=0 GSIM_SUPERNODE_TSV="$$output/fires.tsv" \
	        "$$copy/measure" "$(LOGPERF_R62_INPUT)" "$(LOGPERF_R62_EDGES)" --plain; \
	    "$(LOGPERF_PYTHON)" -S "$(LOGPERF_SCRIPTS)/logperf_counts.py" \
	        $(if $(filter gsim,$(LOGPERF_COUNTS_ROUTE)),summarize-gsim,summarize-event) "$(LOGPERF_COUNTS_MODEL)/model" "$$output"

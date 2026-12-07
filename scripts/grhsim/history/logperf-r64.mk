# Invoke from the repository root with make -f scripts/grhsim/history/logperf-r64.mk.
R64_MAKEFILE := $(abspath $(lastword $(MAKEFILE_LIST)))
include $(dir $(R64_MAKEFILE))/../../../Makefile

.DEFAULT_GOAL := logperf_r64_variant
R64_F54 := $(REPO_ROOT)/ptmp/firrtl-ingest/F54
R64_ROUND := $(R64_F54)/rounds/R64
R64_ROOT := $(R64_F54)/logperf/r64
R64_VARIANT ?= default
R64_LOG := $(R64_ROUND)/variants/$(R64_VARIANT)
R64_WORK := $(R64_ROOT)/$(R64_VARIANT)
R64_MODEL := $(R64_WORK)/event-staged/model
R64_FROZEN := $(R64_F54)/logperf/r61/replay
R64_ORDERS ?= original
R64_PMU_TAG ?= pmu
R64_JOBS ?= 12
R64_THREADS ?= 8
R64_COUNT_CPU ?= 2
R64_LOCK := $(R64_ROUND)/workload.lock
R64_PY := "$(LOGPERF_PYTHON)" -S "$(dir $(R64_MAKEFILE))logperf_r64.py"
R64_LOCAL_MAKE := $(MAKE) --no-print-directory -j1 -f "$(R64_MAKEFILE)"
R64_INPUT := $(LOGPERF_REPLAY_R60)/input
R64_BUILD = $(logperf_recursive) LOGPERF_ROOT="$(R64_WORK)" LOGPERF_ROUND="$(R64_LOG)" \
	LOGPERF_INPUT="$(R64_INPUT)" LOGPERF_STAGED_BUILD="$(R64_F54)/rounds/R56/build" \
	LOGPERF_ROUTE=event-staged LOGPERF_JOBS="$(R64_JOBS)" LOGPERF_THREADS="$(R64_THREADS)"
R64_COUNTS = LOGPERF_COUNTS_ROOT="$(R64_WORK)" LOGPERF_COUNTS_OUT="$(R64_LOG)/counts" \
	LOGPERF_COUNTS_ROUTE=event-staged LOGPERF_R62_ROOT="$(R64_WORK)" \
	LOGPERF_R62_EDGES="$(R64_FROZEN)/state-edges.tsv"
R64_MEASURE = LOGPERF_R62_ROOT="$(R64_WORK)" LOGPERF_R62_ROUND="$(R64_LOG)" \
	LOGPERF_R62_HEADER_staged="$(R64_MODEL)/grhsim_LogPerfEndpoint.hpp" \
	LOGPERF_R62_RSP_staged="$(R64_WORK)/event-staged/objects.rsp" \
	LOGPERF_R62_MODELS=event-staged LOGPERF_R62_ORDERS="$(R64_ORDERS)"
r64_elf = $(R64_WORK)/measure/build/event-staged/$(1)/logperf_measure
r64_env = env TMPDIR="$(R64_WORK)/tmp" LC_ALL=C PYTHONDONTWRITEBYTECODE=1 CCACHE_DISABLE=1 DEBUGINFOD_URLS=
r64_cap = $(r64_env) $(LOGPERF_R62_CAPPER) --memory-max-bytes 17179869184 \
	--runtime-max-seconds "$(2)" --output "$(R64_LOG)/$(1).resources.json" --
r64_note = printf -- '- %s %s\n' "$$(date '+%F %T %Z')" "$(R64_VARIANT) $(1)" >>"$(R64_ROUND)/progress.md"
r64_phase = status=0; $(call r64_cap,$(1),$(2)) $(3) >"$(R64_LOG)/$(1).log" 2>&1 || status=$$?; \
	$(call r64_note,$(1) 退出 $$status $$(jq -r '[.result,.elapsed_s,.memory_peak_bytes] | @tsv' "$(R64_LOG)/$(1).resources.json")); exit $$status

.PHONY: logperf_r64_variant logperf_r64_build logperf_r64_measure logperf_r64_relink logperf_r64_guards
.PHONY: _logperf_r64_build _logperf_r64_measure _logperf_r64_relink _logperf_r64_dirs
.PHONY: _logperf_r64_count_link _logperf_r64_count_run

logperf_r64_variant:
	+@$(R64_LOCAL_MAKE) logperf_r64_build
	+@$(R64_LOCAL_MAKE) logperf_r64_measure

_logperf_r64_dirs:
	@case "$(R64_VARIANT)" in ''|*[!a-zA-Z0-9_-]*) exit 2;; esac
	@case "$(R64_PMU_TAG)" in ''|*[!a-zA-Z0-9_-]*) exit 2;; esac
	@mkdir -p "$(R64_WORK)/tmp" "$(R64_LOG)/counts/event-staged" "$(R64_WORK)/replay"

logperf_r64_build: _logperf_r64_dirs
	+@flock -s -w 480 "$(R64_LOCK)" $(R64_LOCAL_MAKE) _logperf_r64_build

_logperf_r64_build:
	@mkdir "$(R64_LOG)/build-attempt"
	@for name in state.bin state-edges.tsv; do \
	    ln -s "$(R64_FROZEN)/$$name" "$(R64_WORK)/replay/$$name" || exit; \
	done
	@$(call r64_note,开始构建)
	+@$(call r64_phase,generate,60,$(R64_BUILD) _logperf_generate LOGPERF_DYNAMIC=0 GRHSIM_EVENT_DYNAMIC_COUNTS=0 LOGPERF_PROVENANCE=1)
	@$(if $(filter default,$(R64_VARIANT)),$(r64_env) $(R64_PY) compare "$(R64_MODEL)" \
	    "$(R64_F54)/logperf/r62/iteration/event-staged/model" "$(R64_LOG)/default-compare.json",:)
	@$(r64_env) $(R64_PY) registers "$(R64_MODEL)" "$(R64_FROZEN)/registers.tsv" \
	    "$(R64_WORK)/replay/registers.tsv" >"$(R64_LOG)/register-map.log" 2>&1
	+@$(call r64_phase,compile,120,$(R64_BUILD) _logperf_compile LOGPERF_DYNAMIC=0 GRHSIM_EVENT_DYNAMIC_COUNTS=0 LOGPERF_PROVENANCE=1)
	+@status=0; $(logperf_recursive) logperf_replay LOGPERF_REPLAY_ROUTE=event-staged \
	    LOGPERF_REPLAY_ROOT="$(R64_WORK)" LOGPERF_REPLAY_ROUND="$(R64_LOG)" \
	    LOGPERF_REPLAY_STAGED="$(R64_MODEL)" LOGPERF_REPLAY_LIMIT=120 \
	    >"$(R64_LOG)/replay.log" 2>&1 || status=$$?; \
	    $(call r64_note,严格回放退出 $$status $$(rg -m1 '^LOGPERF_DIFF ' "$(R64_WORK)/replay/replay-event-staged.log" 2>/dev/null || :)); exit $$status
	@rg -q '^LOGPERF_VERIFY status=pass mode=strict records=20049 .*mismatch_values=0 .*assertions=0 ' \
	    "$(R64_WORK)/replay/replay-event-staged.log"
	+@$(call r64_phase,count-generate,60,$(R64_BUILD) _logperf_generate LOGPERF_DYNAMIC=1 GRHSIM_EVENT_DYNAMIC_COUNTS=1 LOGPERF_PROVENANCE=0)
	+@$(call r64_phase,count-prepare,60,$(R64_BUILD) _logperf_count_staged_prepare $(R64_COUNTS))
	+@$(call r64_phase,count-compile,120,$(R64_BUILD) _logperf_compile LOGPERF_DYNAMIC=1 GRHSIM_EVENT_DYNAMIC_COUNTS=1 LOGPERF_PROVENANCE=0)
	+@$(call r64_phase,count-link,120,$(R64_LOCAL_MAKE) _logperf_r64_count_link)
	+@$(call r64_phase,count-run,120,$(R64_LOCAL_MAKE) _logperf_r64_count_run)
	+@$(call r64_phase,measure-build,120,$(logperf_recursive) _logperf_measure_build $(R64_MEASURE))
	@touch "$(R64_LOG)/.built"
	@$(call r64_note,生成编译回放和计数完成)

_logperf_r64_count_link:
	@set -eu; model="$(R64_WORK)/event-staged-counts"; \
	    printf 'name\toffset\thandle\twidth\tsample\n' >"$$model/empty-registers.tsv"; \
	    "$(LOGPERF_PYTHON)" -S "$(LOGPERF_SCRIPTS)/logperf_replay_adapter.py" \
	        "$(R64_INPUT)/LogPerfEndpoint.fir" "$$model/model/grhsim_LogPerfEndpoint.hpp" \
	        "$$model/empty-registers.tsv" "$$model/logperf_adapter.inc"; \
	    $(R64_PY) count-driver "$(LOGPERF_SCRIPTS)/logperf_measure.cpp" "$$model/count_driver.cpp"; \
	    "$(LOGPERF_CXX)" -std=c++20 -O2 -fbracket-depth=2048 \
	        -I"$$model/model" -I"$$model" -I"$(LOGPERF_SCRIPTS)" \
	        "$$model/count_driver.cpp" @"$$model/objects.rsp" -o "$$model/measure.partial"; \
	    mv "$$model/measure.partial" "$$model/measure"

_logperf_r64_count_run:
	@set -eu; output="$(R64_LOG)/counts/event-staged"; model="$(R64_WORK)/event-staged-counts"; \
	    copy="$$(mktemp -d "$(R64_WORK)/tmp/run.XXXXXXXX")"; \
	    test "$$(findmnt -T "$$copy" -n -o FSTYPE)" = ext4; \
	    cp --reflink=never "$$model/measure" "$$copy/measure"; \
	    taskset -c "$(R64_COUNT_CPU)" setarch -R env WOLVRIX_GRHSIM_COUNTS_PATH="$$output/counts" \
	        WOLVRIX_GRHSIM_COUNTS_EVAL_OFFSET=98 WOLVRIX_GRHSIM_COUNTS_EVALS_PER_CYCLE=2 \
	        "$$copy/measure" "$(LOGPERF_R62_INPUT)" "$(R64_FROZEN)/state-edges.tsv" --plain; \
	    "$(LOGPERF_PYTHON)" -S "$(LOGPERF_SCRIPTS)/logperf_counts.py" summarize-event "$$model/model" "$$output"

logperf_r64_relink: _logperf_r64_dirs
	+@flock -s -w 480 "$(R64_LOCK)" $(R64_LOCAL_MAKE) _logperf_r64_relink

_logperf_r64_relink:
	@test -f "$(R64_LOG)/.built"
	+@$(call r64_phase,relink-$(R64_PMU_TAG),120,$(logperf_recursive) _logperf_measure_build $(R64_MEASURE))

logperf_r64_measure: _logperf_r64_dirs
	+@flock -x -w 480 "$(R64_LOCK)" $(R64_LOCAL_MAKE) _logperf_r64_measure

_logperf_r64_measure:
	@test -f "$(R64_LOG)/.built"
	@$(r64_env) $(R64_PY) measure --trace "$(LOGPERF_R62_INPUT)" --edges "$(R64_FROZEN)/state-edges.tsv" \
	    --output "$(R64_LOG)/$(R64_PMU_TAG)" --progress "$(R64_ROUND)/progress.md" --variant "$(R64_VARIANT)" \
	    $(foreach order,$(R64_ORDERS),--elf "$(order)" "$(call r64_elf,$(order))") \
	    >"$(R64_LOG)/$(R64_PMU_TAG).log" 2>&1
	@$(r64_env) $(R64_PY) result "$(R64_VARIANT)" "$(R64_LOG)" "$(R64_WORK)" "$(R64_PMU_TAG)"

logperf_r64_guards:
	@$(r64_env) $(R64_PY) guards "$(R64_WORK)" "$(R64_LOG)"

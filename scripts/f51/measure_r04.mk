R04_SCRIPTS := $(abspath $(dir $(lastword $(MAKEFILE_LIST))))
include $(R04_SCRIPTS)/../f49/Makefile
.DEFAULT_GOAL := r04-measure

R04_WORK := $(ROOT)/ptmp/firrtl-ingest/F51
R04_ROUND := $(R04_WORK)/rounds/R04
R04_OUT := $(R04_ROUND)/codex
R04_ENV := $(F49_ENV) PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPATH="$(F48_SCRIPTS):$(F49_SCRIPTS):$(SCRIPTS):$(ROOT)/scripts"
R04_ARGS = --round "$(R04_ROUND)" --cpu "$(CPU)" --lock "$(LOCK)" --rtl "$(RTL_BUILD)" \
    --single-clock "$(GRH_BUILD)" --gsim "$(GSIM_BUILD)"
R04_PHASE ?= all
R04_SIDE ?= all
R04_COMPLETE_BINARY ?=

.PHONY: r04-measure r04-topdown-summary r04-fetch-summary r04-host r04-report r04-layout r04-data-summary r05-ibs
r04-measure:
	+@$(R04_ENV) "$(PYTHON)" "$(R04_SCRIPTS)/measure_r04_run.py" $(R04_ARGS) \
	    --phase "$(R04_PHASE)" --side "$(R04_SIDE)" \
	    $(if $(R04_COMPLETE_BINARY),--complete-binary "$(R04_COMPLETE_BINARY)")

r05-ibs:
	@test -n "$(VARIANT)" || { printf 'Set VARIANT to the R05 candidate name.\n' >&2; exit 2; }
	+@$(MAKE) --no-print-directory -f "$(R04_SCRIPTS)/measure_r04.mk" r04-measure \
	    R04_ROUND="$(R04_WORK)/rounds/R05" R04_PHASE=sample R04_SIDE=complete \
	    R04_COMPLETE_BINARY="$(R04_WORK)/candidate/$(VARIANT)/emu/grhsim-compile/emu"
	+@$(MAKE) --no-print-directory -f "$(R04_SCRIPTS)/measure_r04.mk" r04-fetch-summary \
	    R04_ROUND="$(R04_WORK)/rounds/R05"

r04-topdown-summary:
	@$(R04_ENV) "$(PYTHON)" "$(R04_SCRIPTS)/measure_r04_run.py" $(R04_ARGS) --phase summarize

r04-report: $(R04_OUT)/host.txt r04-topdown-summary r04-layout r04-data-summary
	@$(R04_ENV) "$(PYTHON)" "$(R04_SCRIPTS)/measure_r04_report.py" --output "$(R04_OUT)"

r04-fetch-summary:
	@$(R04_ENV) taskset -c 9 "$(PYTHON)" "$(R04_SCRIPTS)/measure_r04_fetch.py" --output "$(R04_OUT)"

r04-host: $(R04_OUT)/host.txt

$(R04_OUT)/host.txt:
	@mkdir -p "$(R04_OUT)"
	@{ date -Ins; uname -a; lscpu; perf --version; \
	    ls /sys/bus/event_source/devices; \
	    for path in /proc/sys/kernel/{perf_event_paranoid,nmi_watchdog} \
	        /sys/devices/system/cpu/cpu$(CPU)/{cache/index3/{size,shared_cpu_list},topology/thread_siblings_list}; do \
	        printf '%s: ' "$$path"; cat "$$path"; \
	    done; \
	    perf list --details PipelineL1 PipelineL2 total_dispatch_slots ls_not_halted_cyc \
	        ic_cache_fill_l2 ic_cache_fill_sys ls_dmnd_fills_from_sys \
	        ls_any_fills_from_sys l2_cache_req_stat.ls_rd_blk_c ls_dispatch.ld_dispatch \
	        ls_bad_status2.stli_other ls_stlf; \
	    perf stat --topdown -- true || :; \
	} > "$(R04_OUT)/host.txt" 2>&1

r04-layout: r04-fetch-summary
	@$(R04_ENV) taskset -c 9 "$(PYTHON)" "$(R04_SCRIPTS)/measure_r04_layout.py" --output "$(R04_OUT)"

r04-data-summary:
	@$(R04_ENV) taskset -c 10 "$(PYTHON)" "$(R04_SCRIPTS)/measure_r04_data.py" --output "$(R04_OUT)"

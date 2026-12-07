# R61 correctness replay uses the R60 models and writes new artifacts in R61.
LOGPERF_R61_ROOT ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F54/logperf/r61
LOGPERF_R61_ROUND ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F54/rounds/R61
LOGPERF_R61_BASE ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F54/logperf/r60
LOGPERF_R61_GSIM_LOCK ?= $(LOGPERF_R61_ROUND)/gsim-tu7.lock
LOGPERF_R61_FST ?= $(REPO_ROOT)/build/logs/xs/xs_ref_wave20k_ref_20260609.fst
LOGPERF_R61_FST_TOOL ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F54/rob/trace/fst-diff/fst_diff

logperf_r61_cap = env TMPDIR="$(LOGPERF_R61_ROOT)/tmp" LC_ALL=C PYTHONDONTWRITEBYTECODE=1 CCACHE_DISABLE=1 DEBUGINFOD_URLS= \
    "$(LOGPERF_PYTHON)" -S "$(REPO_ROOT)/scripts/run_resource_capped.py" \
    --memory-max-bytes "$(3)" --runtime-max-seconds "$(2)" \
    --output "$(LOGPERF_R61_ROUND)/$(1).resources.json" --

.PHONY: logperf_r61_reference _logperf_r61_reference
logperf_r61_reference:
	@mkdir -p "$(LOGPERF_R61_ROOT)/tmp" "$(LOGPERF_R61_ROUND)/reference"
	+@$(call logperf_r61_cap,reference,60,$(LOGPERF_TASK_MEMORY)) \
	    $(logperf_recursive) _logperf_r61_reference >"$(LOGPERF_R61_ROUND)/reference.log" 2>&1

_logperf_r61_reference:
	@set -eu; set -o pipefail; for signal in clock reset io_timer io_clean io_dump io_logEnable; do \
	    "$(LOGPERF_R61_FST_TOOL)" get "$(LOGPERF_R61_FST)" "TOP.SimTop.logEndpoint.$$signal" \
	        | awk -v signal="TOP.SimTop.logEndpoint.$$signal" '/^#/ { keep=($$2==signal); found+=keep } \
	            keep { print } END { exit (found != 1) }' \
	        >"$(LOGPERF_R61_ROUND)/reference/$$signal.tsv"; \
	done
	@awk '/^    regreset / { n++; if ($$4 != "UInt<64>," || $$5 != "clock," || \
	    $$6 != "reset," || $$7 != "UInt<64>(0h0)") bad++ } \
	    /^    reg / { bad++ } END { print n, bad+0; exit (n != 33037 || bad != 0) }' \
	    "$(LOGPERF_R61_BASE)/input/LogPerfEndpoint.fir" >"$(LOGPERF_R61_ROUND)/reference/register-resets.tsv"

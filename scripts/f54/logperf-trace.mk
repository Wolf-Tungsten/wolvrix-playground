# R59 trace acquisition and compact packing.
REPO_ROOT ?= $(abspath $(dir $(lastword $(MAKEFILE_LIST)))/../..)
PYTHON ?= $(REPO_ROOT)/.venv/bin/python
LOGPERF_ROOT ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F54/logperf
LOGPERF_ROUND ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F54/rounds/R59
LOGPERF_TRACE_DIR := $(abspath $(LOGPERF_ROOT))/trace
LOGPERF_FST ?= $(REPO_ROOT)/build/logs/xs/xs_ref_wave20k_ref_20260609.fst
LOGPERF_FST_TOOL ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F54/rob/trace/fst-diff/fst_diff
LOGPERF_FST_FILTER ?= .logEndpoint.
LOGPERF_TRACE_LOCK ?= $(LOGPERF_ROUND)/workflow.lock
LOGPERF_TRACE_CAP = env LC_ALL=C PYTHONDONTWRITEBYTECODE=1 TMPDIR="$(LOGPERF_TRACE_DIR)/tmp" \
    "$(PYTHON)" -S "$(REPO_ROOT)/scripts/run_resource_capped.py" --memory-max-bytes 17179869184

.PHONY: logperf_trace_inventory
logperf_trace_inventory:
	@mkdir -p "$(LOGPERF_TRACE_DIR)/tmp"
	@flock -n "$(LOGPERF_TRACE_LOCK)" $(LOGPERF_TRACE_CAP) --runtime-max-seconds 60 \
	    --output "$(LOGPERF_TRACE_DIR)/inventory.resources.json" -- \
    bash -c 'exec "$$1" signals "$$2" --filter "$$4" > "$$3"' bash \
    "$(LOGPERF_FST_TOOL)" "$(LOGPERF_FST)" "$(LOGPERF_TRACE_DIR)/historical-signals.tsv" \
    "$(LOGPERF_FST_FILTER)"

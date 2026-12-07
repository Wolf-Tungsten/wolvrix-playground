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
LOGPERF_R61 := $(REPO_ROOT)/ptmp/firrtl-ingest/F54/rounds/R61
LOGPERF_R61_TRACE ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F54/logperf/r61/trace
LOGPERF_R61_TRACE_RESOURCES ?= $(LOGPERF_R61)
LOGPERF_R61_FROZEN ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F49/inputs/SimTop.fir
LOGPERF_R61_REFERENCE ?= $(REPO_ROOT)/build/xs/rtl/rtl/SimTop.fir
LOGPERF_R61_INPUT ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F54/logperf/r60/input
LOGPERF_R61_FST_OBJS := $(addprefix $(dir $(LOGPERF_FST_TOOL)),fstapi.o fastlz.o lz4.o)
LOGPERF_R61_PACKER := $(LOGPERF_R61_TRACE)/pack_logperf_fst
LOGPERF_R61_TRACE_FILE ?= $(LOGPERF_R61_TRACE)/trace.bin
LOGPERF_R61_SUPPLEMENTS ?= $(wildcard $(LOGPERF_SCRIPTS)/logperf-trace-*.tsv)
LOGPERF_R61_CAP = env LC_ALL=C PYTHONDONTWRITEBYTECODE=1 TMPDIR="$(LOGPERF_R61_TRACE)/tmp" \
    "$(LOGPERF_PYTHON)" -S "$(REPO_ROOT)/scripts/run_resource_capped.py" --memory-max-bytes 17179869184

.PHONY: logperf_trace_inventory
logperf_trace_inventory:
	@mkdir -p "$(LOGPERF_TRACE_DIR)/tmp"
	@flock -n "$(LOGPERF_TRACE_LOCK)" $(LOGPERF_TRACE_CAP) --runtime-max-seconds 60 \
	    --output "$(LOGPERF_TRACE_DIR)/inventory.resources.json" -- \
    bash -c 'exec "$$1" signals "$$2" --filter "$$4" > "$$3"' bash \
    "$(LOGPERF_FST_TOOL)" "$(LOGPERF_FST)" "$(LOGPERF_TRACE_DIR)/historical-signals.tsv" \
    "$(LOGPERF_FST_FILTER)"

.PHONY: logperf_trace_prepare
logperf_trace_prepare:
	@mkdir -p "$(LOGPERF_R61_TRACE)/tmp" "$(LOGPERF_R61_TRACE_RESOURCES)"
	@$(LOGPERF_R61_CAP) --runtime-max-seconds 60 \
	    --output "$(LOGPERF_R61_TRACE_RESOURCES)/trace-inventory.resources.json" -- \
	    bash -c 'exec "$$1" signals "$$2" > "$$3"' bash \
	    "$(LOGPERF_FST_TOOL)" "$(LOGPERF_FST)" "$(LOGPERF_R61_TRACE)/signals.tsv"

.PHONY: logperf_trace_map
logperf_trace_map:
	@$(LOGPERF_R61_CAP) --runtime-max-seconds 300 \
	    --output "$(LOGPERF_R61_TRACE_RESOURCES)/trace-map.resources.json" -- \
	    "$(LOGPERF_PYTHON)" -S "$(LOGPERF_SCRIPTS)/logperf_trace.py" \
	    --work "$(LOGPERF_R61_TRACE)" --input "$(LOGPERF_R61_INPUT)" \
	    --frozen "$(LOGPERF_R61_FROZEN)" --reference "$(LOGPERF_R61_REFERENCE)" \
	    $(foreach path,$(LOGPERF_R61_SUPPLEMENTS),--supplement "$(path)")

.PHONY: logperf_trace_build logperf_trace_pack logperf_trace_check logperf_trace_incomplete logperf_trace
logperf_trace_build:
	@mkdir -p "$(LOGPERF_R61_TRACE)/tmp"
	@$(LOGPERF_R61_CAP) --runtime-max-seconds 60 \
	    --output "$(LOGPERF_R61_TRACE_RESOURCES)/trace-build.resources.json" -- \
	    $(LOGPERF_CXX) -std=c++20 -O2 -Wall -Wextra \
	    -I"$(WOLVRIX_DIR)/external/libfst/src" "$(LOGPERF_SCRIPTS)/logperf_pack.cpp" \
	    $(LOGPERF_R61_FST_OBJS) -lz -o "$(LOGPERF_R61_PACKER)"

logperf_trace_pack:
	@$(LOGPERF_R61_CAP) --runtime-max-seconds 300 \
	    --output "$(LOGPERF_R61_TRACE_RESOURCES)/trace-pack.resources.json" -- \
	    "$(LOGPERF_R61_PACKER)" "$(LOGPERF_FST)" "$(LOGPERF_R61_TRACE)" \
	    "$(LOGPERF_R61_TRACE_FILE)" 20049

logperf_trace_check:
	@$(LOGPERF_R61_CAP) --runtime-max-seconds 300 \
	    --output "$(LOGPERF_R61_TRACE_RESOURCES)/trace-check.resources.json" -- \
	    "$(LOGPERF_R61_PACKER)" "$(LOGPERF_FST)" "$(LOGPERF_R61_TRACE)" \
	    "$(LOGPERF_R61_TRACE_FILE)" 20049 --checks-only

logperf_trace_incomplete:
	@$(LOGPERF_R61_CAP) --runtime-max-seconds 300 \
	    --output "$(LOGPERF_R61_TRACE_RESOURCES)/trace-incomplete.resources.json" -- \
	    "$(LOGPERF_R61_PACKER)" "$(LOGPERF_FST)" "$(LOGPERF_R61_TRACE)" \
	    "$(LOGPERF_R61_TRACE)/incomplete-trace.bin" 20049 --allow-missing

logperf_trace:
	+@$(MAKE) --no-print-directory -j1 logperf_trace_prepare logperf_trace_map logperf_trace_build logperf_trace_pack

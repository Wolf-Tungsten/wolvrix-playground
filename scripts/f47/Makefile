SHELL := /bin/bash
SCRIPTS := $(abspath $(dir $(lastword $(MAKEFILE_LIST))))
ROOT := $(abspath $(SCRIPTS)/../..)
WORK := $(ROOT)/ptmp/firrtl-ingest/F47
PYTHON ?= $(ROOT)/.venv/bin/python
CPU ?= 2
OUTPUT ?= $(WORK)/results
LOCK ?= $(ROOT)/ptmp/firrtl-ingest/F40/section7/candidate/cpu$(CPU).lock
GRH_BUILD ?= $(ROOT)/ptmp/firrtl-ingest/F46/r13/benchmark
GSIM_BUILD ?= $(ROOT)/ptmp/firrtl-ingest/F43/commit-share/gsim-lines
RTL_BUILD ?= $(ROOT)/build/xs/rtl
export WOLF_ENV_SOURCED := 1
export LC_ALL := C
export PYTHONDONTWRITEBYTECODE := 1

.DEFAULT_GOAL := perf
RUN_ARGS := --root "$(ROOT)" --output "$(OUTPUT)/runs" \
    --grh "$(GRH_BUILD)/emu/grhsim-compile/emu" \
    --gsim "$(GSIM_BUILD)/gsim-compile/emu" --rtl "$(RTL_BUILD)" --cpu "$(CPU)"
TRACE_ARGS := XS_RTL_BUILD="$(RTL_BUILD)" XS_LOG_DIR="$(OUTPUT)/correctness" \
    XS_SIM_MAX_CYCLE=50000 XS_EMU_CPU="$(CPU)" \
    XS_EMU_PREFIX="timeout --signal=KILL 300s taskset -c $(CPU) stdbuf -oL -eL" \
    XS_NUM_CORES=1 XS_EMU_THREADS=0 EMU_THREADS=0 XS_LOG_BEGIN=0 XS_LOG_END=50001 XS_COMMIT_TRACE=1 \
    XS_RAM_TRACE=0 XS_WAVEFORM=0 XS_WAVEFORM_PATH= XS_PROGRESS_EVERY_CYCLES=0 \
    PGO_WORKLOAD= PGO_CFLAGS= PGO_LDFLAGS= PGO_BOLT=0

.NOTPARALLEL:
.PHONY: check-scripts check-output verify validate-evidence perf summarize

check-scripts:
	@PYTHONPYCACHEPREFIX="$(WORK)/pycache" "$(PYTHON)" -m py_compile \
	    "$(SCRIPTS)/coremark_trace.py" "$(SCRIPTS)/validate.py" "$(SCRIPTS)/run_perf.py" \
	    "$(SCRIPTS)/tuning.py" "$(SCRIPTS)/node_activity.py" "$(SCRIPTS)/runtime_attribution.py"

check-output:
	@test ! -e "$(OUTPUT)/runs/registration.json" || { \
	    echo "Set OUTPUT to a fresh directory for a new perf run"; exit 1; }

verify:
	@mkdir -p "$(OUTPUT)/correctness" "$(dir $(LOCK))"
	@flock "$(LOCK)" $(MAKE) --no-print-directory -C "$(ROOT)" run_xs_gsim_emu $(TRACE_ARGS) \
	    XS_GSIM_BUILD="$(GSIM_BUILD)/gsim-compile" RUN_ID=f47-gsim > "$(OUTPUT)/correctness/gsim.make.log" 2>&1
	@flock "$(LOCK)" $(MAKE) --no-print-directory -C "$(ROOT)" run_xs_firrtl_grhsim_emu $(TRACE_ARGS) \
	    XS_FIRRTL_BUILD="$(GRH_BUILD)" RUN_ID=f47-grh > "$(OUTPUT)/correctness/grh.make.log" 2>&1
	@$(MAKE) --no-print-directory -f "$(SCRIPTS)/Makefile" validate-evidence OUTPUT="$(OUTPUT)"

validate-evidence: check-scripts
	@test -s "$(OUTPUT)/correctness/xs_gsim_f47-gsim.log" -a \
	    -s "$(OUTPUT)/correctness/xs_grhsim_f47-grh.log"
	@$(PYTHON) "$(SCRIPTS)/validate.py" "$(OUTPUT)/correctness/xs_gsim_f47-gsim.log" \
	    "$(OUTPUT)/correctness/xs_grhsim_f47-grh.log" "$(OUTPUT)/correctness/comparison.json"

perf: check-output verify
	@mkdir -p "$(OUTPUT)/runs"
	@PYTHONPATH="$(ROOT)/scripts" \
	    flock "$(LOCK)" "$(PYTHON)" "$(SCRIPTS)/run_perf.py" $(RUN_ARGS)

summarize: check-scripts
	@PYTHONPATH="$(ROOT)/scripts" "$(PYTHON)" "$(SCRIPTS)/run_perf.py" $(RUN_ARGS) --summarize-only

ACTIVITY := $(WORK)/node-activity
ACTIVITY_MAPPING ?= $(ACTIVITY)/mapping/archived-node-pairs.tsv.gz
ACTIVITY_GSIM_GROUPS ?= $(ACTIVITY)/mapping/gsim-archived-groups.tsv
ACTIVITY_OUTPUT ?= $(ACTIVITY)/comparison

.PHONY: node-activity
node-activity:
	@"$(PYTHON)" "$(SCRIPTS)/node_activity.py" \
	    --mapping "$(ACTIVITY_MAPPING)" --output "$(ACTIVITY_OUTPUT)" \
	    --grh-groups "$(ACTIVITY)/mapping/grh-groups.tsv" --gsim-groups "$(ACTIVITY_GSIM_GROUPS)" \
	    --grh-fires "$(ACTIVITY)/grh/run/supernode.tsv" \
	    --grh-startup-fires "$(ACTIVITY)/grh/run-reset/supernode.tsv" \
	    --grh-log "$(ACTIVITY)/grh/run/xs_grhsim_grh-r13-profile.log" \
	    --grh-startup-log "$(ACTIVITY)/grh/run-reset/launch.log" \
	    --gsim-windows "$(ACTIVITY)/gsim/activity-windows.tsv" \
	    --gsim-log "$(ACTIVITY)/gsim/logs/xs_gsim_f47-node-activity-gsim-trace.log" \
	    --correctness "$(WORK)/results/correctness/comparison.json"

include $(SCRIPTS)/tuning.mk

ATTRIBUTION ?= $(TUNING)/tiered-work
GSIM_LINE_PROFILE ?= $(ROOT)/ptmp/firrtl-ingest/F43/commit-share/line-build-profile/gsim
FOLLOWUP_ARRAY := $(TUNING)/followup-array
FOLLOWUP_ARRAY_MODEL ?= $(if $(wildcard $(FOLLOWUP_ARRAY)/model/manifest.json),$(FOLLOWUP_ARRAY)/model,$(FOLLOWUP_ARRAY)/model-evidence)
.PHONY: tuning-gsim-lines tuning-grh-activity-summary tuning-grh-array-cost
tuning-gsim-lines:
	@PYTHONPATH="$(ROOT)/scripts" "$(PYTHON)" "$(SCRIPTS)/runtime_attribution.py" gsim \
	    --output "$(ATTRIBUTION)/gsim-lines" --profile "$(GSIM_LINE_PROFILE)" \
	    --binary "$(GSIM_BUILD)/gsim-compile/emu" --grh-model "$(FOLLOWUP_ARRAY_MODEL)" \
	    --mapping "$(ACTIVITY_MAPPING)" --gsim-fires "$(ACTIVITY)/gsim/activity-windows.tsv"

tuning-grh-activity-summary:
	@PYTHONPATH="$(ROOT)/scripts" "$(PYTHON)" "$(SCRIPTS)/runtime_attribution.py" grh \
	    --output "$(TUNING_ACTIVITY_OUTPUT)" --activity "$(TUNING_ACTIVITY_OUTPUT)" \
	    --reference "$(ACTIVITY)/grh/run/supernode.tsv" --grh-model "$(FOLLOWUP_ARRAY_MODEL)"

tuning-grh-array-cost:
	@PYTHONPATH="$(ROOT)/scripts" "$(PYTHON)" "$(SCRIPTS)/runtime_attribution.py" grh-cost \
	    --output "$(ATTRIBUTION)/array-cost" --grh-model "$(FOLLOWUP_ARRAY_MODEL)" \
	    --reference-profile "$(TUNING)/stage5-no-mux-fusion/paired/profile" \
	    --reference-activity "$(ATTRIBUTION)/activity-four/activity" \
	    --candidate-profile "$(TUNING)/followup-array/paired/profile" \
	    --candidate-activity "$(ATTRIBUTION)/activity-baseline/aligned"

.PHONY: tuning-grh-writer-cost
tuning-grh-writer-cost:
	@PYTHONPATH="$(ROOT)/scripts" "$(PYTHON)" "$(SCRIPTS)/runtime_attribution.py" grh-writer-cost \
	    --tier-root "$(ATTRIBUTION)" --output "$(ATTRIBUTION)/writer-cost"

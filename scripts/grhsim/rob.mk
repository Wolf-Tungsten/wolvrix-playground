# Independent ROB replay and sampling (included from the root Makefile).
ROB_ROOT ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F54/rob
ROB_WORK ?= $(ROB_ROOT)
ROB_CANDIDATE_DIR ?= $(abspath $(ROB_WORK))/event-staged
ROB_TRACE ?= $(ROB_ROOT)/trace/rob-trace.bin
ROB_TRACE_MASK ?= $(ROB_ROOT)/trace/fst_output_mask.bin
ROB_MODELS ?= gsim event-staged event
ROB_COMPARE_MODELS ?= $(ROB_MODELS)
ROB_ORDERS := original shuffle-43 shuffle-44
ROB_SAMPLE_LIMIT ?= 30
ROB_REPLAY_LIMIT ?= 60
ROB_MEASURE_LIMIT ?= 300
ROB_PROGRESS ?=
ROB_RUN_ID ?= $(shell date +%Y%m%dT%H%M%S-%N)
ROB_RUN_ID := $(ROB_RUN_ID)
ROB_REPLAY_OUT ?= $(ROB_ROOT)/replays/$(ROB_RUN_ID)
ROB_MEASURE_OUT ?= $(ROB_ROOT)/measurements/$(ROB_RUN_ID)
ROB_WORK_LOCK := $(REPO_ROOT)/ptmp/firrtl-ingest/F54/rob/work.lock

ROB_ELF = $(or $(call rob_model_root,$(1)),$(abspath $(ROB_WORK))/$(1))/bin/$(2)/rob_replay
ROB_RUN = PYTHONDONTWRITEBYTECODE=1 LC_ALL=C "$(PYTHON)" "$(REPO_ROOT)/scripts/grhsim/rob_measure.py"
ROB_ELF_ARGS = $(foreach model,$(1),$(foreach order,$(2),--elf "$(model)" "$(order)" "$(call ROB_ELF,$(model),$(order))"))
ROB_PROGRESS_ARG = $(if $(strip $(ROB_PROGRESS)),--progress "$(ROB_PROGRESS)")

include $(REPO_ROOT)/scripts/grhsim/rob-models.mk
include $(REPO_ROOT)/scripts/grhsim/rob-trace.mk
include $(REPO_ROOT)/scripts/grhsim/rob-link.mk

.PHONY: rob_replay rob_measure

rob_replay:
	@mkdir -p "$(dir $(ROB_WORK_LOCK))"
	+@flock -n "$(ROB_WORK_LOCK)" timeout --kill-after=5s "$(ROB_MEASURE_LIMIT)s" \
	    bash -ec '"$$1" --no-print-directory rob_check_replay ROB_READY_MODELS="$$2"; shift 2; exec "$$@"' \
	    bash "$(MAKE)" "$(ROB_COMPARE_MODELS)" \
	    env $(ROB_RUN) replay --root "$(ROB_ROOT)" --work "$(ROB_WORK)" --out "$(ROB_REPLAY_OUT)" --trace "$(ROB_TRACE)" \
	    --mask "$(ROB_TRACE_MASK)" --limit "$(ROB_REPLAY_LIMIT)" $(ROB_PROGRESS_ARG) \
	    $(call ROB_ELF_ARGS,$(ROB_COMPARE_MODELS),original)

rob_measure:
	@mkdir -p "$(dir $(ROB_WORK_LOCK))"
	+@flock -n "$(ROB_WORK_LOCK)" timeout --kill-after=5s "$(ROB_MEASURE_LIMIT)s" \
	    bash -ec '"$$1" --no-print-directory rob_check_replay ROB_READY_MODELS="$$2"; shift 2; exec "$$@"' \
	    bash "$(MAKE)" "$(ROB_COMPARE_MODELS) empty" \
	    env $(ROB_RUN) measure --root "$(ROB_ROOT)" --work "$(ROB_WORK)" --out "$(ROB_MEASURE_OUT)" --trace "$(ROB_TRACE)" \
	    --mask "$(ROB_TRACE_MASK)" --limit "$(ROB_SAMPLE_LIMIT)" $(ROB_PROGRESS_ARG) \
	    $(call ROB_ELF_ARGS,$(ROB_COMPARE_MODELS),$(ROB_ORDERS)) \
	    $(call ROB_ELF_ARGS,empty,original)

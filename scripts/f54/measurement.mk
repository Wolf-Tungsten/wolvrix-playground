SHELL := /bin/bash
SCRIPTS := $(abspath $(dir $(lastword $(MAKEFILE_LIST))))
ROOT := $(abspath $(SCRIPTS)/../..)
ROUNDS := $(ROOT)/ptmp/firrtl-ingest/F54/rounds
R33 := $(ROUNDS)/R33
PYTHON ?= $(ROOT)/.venv/bin/python
COMPARE_OUT := $(or $(OUT),$(R33)/comparison-$(shell date +%Y%m%dT%H%M%S-%N))
OUT ?= $(R33)/samples
SAMPLES ?= 5
START ?= 8000
END ?= 20000
RELINK_COMMAND_LOG ?= $(dir $(abspath $(RELINK_MODEL)))compile/commands.time

MEASURE = PYTHONDONTWRITEBYTECODE=1 LC_ALL=C "$(PYTHON)" "$(SCRIPTS)/measurement.py"
SIDE_LABEL = $(word 1,$(subst =, ,$(1)))

.PHONY: compare compare-many frontend-preflight relink r33 summarize window-study history verify-traces
compare:
	@$(MEASURE) --out "$(COMPARE_OUT)" --start "$(START)" --end "$(END)" \
	    --samples "$(SAMPLES)" --side baseline "$(BASELINE)" --side candidate "$(CANDIDATE)" \
	    $(if $(strip $(REFERENCE)),--reference GSIM "$(REFERENCE)" --reference-samples "$(REFERENCE_SAMPLES)")

compare-many:
	$(if $(filter file,$(origin OUT)),$(error compare-many requires an explicit OUT))
	@GRHSIM_MEASUREMENT_LOCK="$(abspath $(dir $(OUT)))/measurement.lock" \
	    $(MEASURE) --out "$(OUT)" --start "$(START)" --end "$(END)" \
	    --samples "$(SAMPLES)" --rotate --frontend-counters \
	    $(foreach side,$(SIDES),--side "$(call SIDE_LABEL,$(side))" "$(patsubst $(call SIDE_LABEL,$(side))=%,%,$(side))") \
	    $(if $(strip $(REFERENCE)),--reference GSIM "$(REFERENCE)" --reference-samples "$(or $(REFERENCE_SAMPLES),3)") \
	    $(if $(strip $(PROGRESS)),--progress "$(PROGRESS)") \
	    $(if $(strip $(DEADLINE_FILE)),--deadline-file "$(DEADLINE_FILE)" --deadline-minutes "$(or $(DEADLINE_MINUTES),64)")

frontend-preflight:
	@$(MEASURE) --frontend-preflight

# RELINK_MODEL is a cold build's model directory. RELINK_OUT is a new directory
# under the active round. Override RELINK_COMMAND_LOG for a custom build layout.
relink:
	@test -n "$(RELINK_MODEL)" && test -n "$(RELINK_OUT)"
	+@set -eu; output="$$(realpath -m -- "$(RELINK_OUT)")"; \
	    case "$$output" in "$(ROUNDS)"/*/*) ;; *) exit 2 ;; esac; \
	    mkdir -- "$$output"; mkdir -- "$$output/tmp"; \
	    LC_ALL=C TMPDIR="$$output/tmp" PYTHONDONTWRITEBYTECODE=1 \
	    "$(PYTHON)" -S "$(ROOT)/scripts/run_resource_capped.py" --memory-max-bytes 51539607552 \
	      --runtime-max-seconds 60 --output "$$output/resources.json" -- \
	    "$(PYTHON)" -S "$(SCRIPTS)/relink.py" --model "$(abspath $(RELINK_MODEL))" \
	      --command-log "$(abspath $(RELINK_COMMAND_LOG))" --out "$$output" \
	      --make "$(MAKE_COMMAND)" --ar "$(AR)"

r33:
	@$(MEASURE) --out "$(R33)/samples" --progress "$(R33)/progress.md" \
	    --deadline-file "$(R33)/start.epoch" --start 8000 --end 20000 --samples 5 \
	    --side R25 "$(ROUNDS)/R25/attempt-1/emu/grhsim-compile/emu" \
	    --side R32 "$(ROUNDS)/R32/attempt-1/emu/grhsim-compile/emu" \
	    --side R30 "$(ROUNDS)/R30/attempt-1/emu/grhsim-compile/emu" \
	    --reference GSIM "$(ROUNDS)/R12/run/gsim/emu/emu" \
	    --reference frontier "$(ROUNDS)/R12/run/frontier/emu/emu"

summarize:
	@$(MEASURE) --out "$(OUT)" --summarize

window-study:
	@PYTHONDONTWRITEBYTECODE=1 LC_ALL=C "$(PYTHON)" "$(SCRIPTS)/measurement_summary.py" \
	    window-study "$(R33)/samples"

history:
	@PYTHONDONTWRITEBYTECODE=1 LC_ALL=C "$(PYTHON)" "$(SCRIPTS)/measurement_summary.py" \
	    history "$(ROUNDS)" --start "$(START)" --end "$(END)"

verify-traces:
	@PYTHONPATH="$(ROOT)/scripts/f47" PYTHONDONTWRITEBYTECODE=1 LC_ALL=C \
	    "$(PYTHON)" "$(SCRIPTS)/verify_measurement_trace.py" "$(OUT)"

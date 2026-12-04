F51_GATE_GOALS := clock-start candidate regen screen round extend calibrate baseline quiet-baseline promote discard check
RUNS ?= 3
export PYTHONDONTWRITEBYTECODE := 1
export F51_ROUND := $(ROUND)
export F51_VARIANT := $(VARIANT)
export F51_VARIANTS := $(VARIANTS)
export F51_EXPECT := $(EXPECT)
export F51_TIER := $(TIER)
export F51_RUNS := $(RUNS)
export F51_GSIM_RUNS := $(GSIM_RUNS)
export F51_CALIBRATION_BATCHES := $(CALIBRATION_BATCHES)
export F51_EMIT_SWITCHES := $(EMIT_SWITCHES)
export F51_EMU_OPTIMIZE := $(EMU_OPTIMIZE)

.PHONY: $(F51_GATE_GOALS)
$(F51_GATE_GOALS):
	+@PYTHONPATH="$(ROOT)/scripts:$(ROOT)/scripts/f49:$(ROOT)/scripts/f47" \
	    "$(PYTHON)" "$(F51_SCRIPTS)/run_gate.py" $@ --work "$(F51_WORK)" \
	    --make "$(MAKE_COMMAND)" --python "$(PYTHON)" --jobs "$(JOBS)"

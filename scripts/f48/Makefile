F48_SCRIPTS := $(abspath $(dir $(lastword $(MAKEFILE_LIST))))
include $(F48_SCRIPTS)/../f47/Makefile

.DEFAULT_GOAL := check

F48_WORK := $(ROOT)/ptmp/firrtl-ingest/F48
F48_ROUND = $(F48_WORK)/rounds/$(ROUND)
F48_PYTHON := PYTHONPATH="$(SCRIPTS):$(ROOT)/scripts" "$(PYTHON)"
F48_GATE := $(F48_PYTHON) "$(F48_SCRIPTS)/gate.py"
F48_SAMPLING := --cpu "$(CPU)" --lock "$(LOCK)" --rtl "$(RTL_BUILD)" \
    --gsim "$(GSIM_BUILD)/gsim-compile/emu"
# Reuse the configured F47 compiler build and put this round's installation in candidate scratch.
F48_F47 := "$(MAKE_COMMAND)" --no-print-directory -f "$(SCRIPTS)/Makefile" \
    "PYTHON=$(PYTHON)" "CANDIDATE=$(F48_WORK)/candidate" "FROZEN=$(FROZEN)" \
    "TUNING=$(F48_WORK)/candidate/tmp/compiler" "COMPILER_BUILD=$(COMPILER_BUILD)" \
    "BUILD_CPUS=$(BUILD_CPUS)" "JOBS=$(JOBS)" "CPU=$(CPU)" \
    "RTL_BUILD=$(RTL_BUILD)" "TUNING_PERF=0" "TUNING_SN_TIMING=0"

RUNS ?= 5
.PHONY: check baseline attribute dispatch gap round extend promote discard gc layout-after noise measure-pmu class-events isomorphism

ISOMORPHISM_JOBS ?= 12

isomorphism:
	@PYTHONDONTWRITEBYTECODE=1 "$(PYTHON)" "$(F48_SCRIPTS)/isomorphism.py" "$(ROUND)" --jobs "$(ISOMORPHISM_JOBS)" $(ISOMORPHISM_ARGS)

check:
	@$(MAKE) --no-print-directory -f "$(SCRIPTS)/Makefile" check-scripts WORK="$(F48_WORK)" PYTHON="$(PYTHON)"
	@PYTHONPYCACHEPREFIX="$(F48_WORK)/pycache" "$(PYTHON)" -m py_compile \
	    "$(F48_SCRIPTS)/gate.py" "$(F48_SCRIPTS)/attribution.py" \
	    "$(F48_SCRIPTS)/dispatch.py" "$(F48_SCRIPTS)/gap.py" "$(F48_SCRIPTS)/noise.py" \
	    "$(F48_SCRIPTS)/measure_pmu.py"
	@$(F48_GATE) check

baseline:
	@$(F48_GATE) baseline "$(ROUND)" $(F48_SAMPLING) --runs "$(RUNS)"

attribute:
	@$(F48_PYTHON) "$(F48_SCRIPTS)/attribution.py" "$(ROUND)" $(F48_SAMPLING)

measure-pmu:
	@PYTHONDONTWRITEBYTECODE=1 $(F48_PYTHON) "$(F48_SCRIPTS)/measure_pmu.py" "$(ROUND)" $(F48_SAMPLING)

class-events:
	@PYTHONDONTWRITEBYTECODE=1 $(F48_PYTHON) "$(F48_SCRIPTS)/attribution.py" "$(ROUND)" $(F48_SAMPLING) --class-events

dispatch:
	@$(F48_PYTHON) "$(F48_SCRIPTS)/dispatch.py" \
	    --binary "$(F48_WORK)/frontier/emu/grhsim-compile/emu" \
	    --samples "$(F48_ROUND)/tmp/profile-base/samples.txt" \
	    --cache-samples "$(F48_ROUND)/tmp/profile-cache/samples.txt" \
	    --attribution "$(F48_ROUND)/attribution.json"

gap:
	@$(F48_PYTHON) "$(F48_SCRIPTS)/gap.py" "$(ROUND)"

round:
	@$(F48_GATE) round "$(ROUND)" $(F48_SAMPLING) --stage "$(STAGE)" \
	    --steps tuning-compiler tuning-emit tuning-compile tuning-verify --f47 $(F48_F47)

extend:
	@$(F48_GATE) extend "$(ROUND)" $(F48_SAMPLING)

promote discard:
	@$(F48_GATE) $@ "$(ROUND)"

layout-after: # Preserve layout evidence before discarding R01.
	@test "$(ROUND)" = R01 && test "$$(cat "$(F48_WORK)/candidate/round-id")" = R01
	@$(F48_PYTHON) "$(F48_ROUND)/measure-layout.py" \
	    "$(F48_WORK)/candidate/model" "$(F48_ROUND)/layout-after.json"

noise:
	@$(F48_PYTHON) "$(F48_SCRIPTS)/noise.py" "$(ROUND)" $(F48_SAMPLING) $(if $(filter 1,$(RESUME)),--resume)

gc:
	@$(F48_GATE) gc

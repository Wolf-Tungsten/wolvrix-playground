F48_SCRIPTS := $(abspath $(dir $(lastword $(MAKEFILE_LIST))))
FROZEN ?= $(F48_WORK)/frozen-cap64
PARTITION_REFERENCE ?= $(FROZEN)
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
    "PARTITION_REFERENCE=$(PARTITION_REFERENCE)" \
    "TUNING=$(F48_WORK)/candidate/tmp/compiler" "COMPILER_BUILD=$(COMPILER_BUILD)" \
    "BUILD_CPUS=$(BUILD_CPUS)" "JOBS=$(JOBS)" "CPU=$(CPU)" \
    "RTL_BUILD=$(RTL_BUILD)" "TUNING_PERF=0" "TUNING_SN_TIMING=0"

RUNS ?= 5
.PHONY: check baseline attribute dispatch gap round extend promote discard gc layout-after noise measure-pmu class-events isomorphism line-table-build mispredict-constructs static-counts construct-attribution finalize-r17

ISOMORPHISM_JOBS ?= 12

isomorphism:
	@PYTHONDONTWRITEBYTECODE=1 "$(PYTHON)" "$(F48_SCRIPTS)/isomorphism.py" "$(ROUND)" --jobs "$(ISOMORPHISM_JOBS)" $(ISOMORPHISM_ARGS)

check:
	@$(MAKE) --no-print-directory -f "$(SCRIPTS)/Makefile" check-scripts WORK="$(F48_WORK)" PYTHON="$(PYTHON)"
	@PYTHONPYCACHEPREFIX="$(F48_WORK)/pycache" "$(PYTHON)" -m py_compile \
	    "$(F48_SCRIPTS)/gate.py" "$(F48_SCRIPTS)/attribution.py" \
	    "$(F48_SCRIPTS)/dispatch.py" "$(F48_SCRIPTS)/gap.py" "$(F48_SCRIPTS)/noise.py" \
	    "$(F48_SCRIPTS)/placement.py" \
	    "$(F48_SCRIPTS)/measure_pmu.py" "$(F48_SCRIPTS)/branch_record.py" \
	    "$(F48_SCRIPTS)/branch_classify.py" "$(F48_SCRIPTS)/mispredict_constructs.py" \
	    "$(F48_SCRIPTS)/static_counts.py" "$(F48_SCRIPTS)/construct_attribution.py" \
	    "$(F48_SCRIPTS)/finalize_r17.py"
	@$(F48_GATE) check

F48_LINE_TABLE_FLAGS ?= -gline-tables-only
F48_LINE_TABLE_BUILD = $(F48_ROUND)/tmp/line-table-build
F48_BRANCH_ATTRIBUTION := PYTHONDONTWRITEBYTECODE=1 $(F48_PYTHON) "$(F48_SCRIPTS)/mispredict_constructs.py"

line-table-build:
	@$(F48_BRANCH_ATTRIBUTION) "$(ROUND)" prepare
	+@env MAKEFILES="$(F48_SCRIPTS)/line-tables.mk" F48_LINE_TABLE_FLAGS="$(F48_LINE_TABLE_FLAGS)" \
	    $(MAKE) --no-print-directory -f "$(SCRIPTS)/Makefile" tuning-compile \
	    "CANDIDATE=$(F48_LINE_TABLE_BUILD)" "BUILD_CPUS=$(BUILD_CPUS)" "JOBS=$(JOBS)" \
	    "PYTHON=$(PYTHON)" "TUNING_PERF=0" "TUNING_SN_TIMING=0"
	@readelf -SW "$(F48_LINE_TABLE_BUILD)/emu/grhsim-compile/emu" | rg -q ' \.debug_line '
	@mv "$(F48_LINE_TABLE_BUILD)/compile-resources.log" "$(F48_ROUND)/line-table-compile-resources.log"
	@mv "$(F48_LINE_TABLE_BUILD)/compile.log" "$(F48_ROUND)/line-table-compile.log"

mispredict-constructs:
	@$(F48_BRANCH_ATTRIBUTION) "$(ROUND)" measure --cpu "$(CPU)" --lock "$(LOCK)" --rtl "$(RTL_BUILD)"

static-counts:
	@PYTHONDONTWRITEBYTECODE=1 $(F48_PYTHON) "$(F48_SCRIPTS)/static_counts.py" \
	    --model "$(F48_WORK)/frontier/model" \
	    --executions "$(ROOT)/ptmp/firrtl-ingest/F47/tuning/tiered-work/array-512-activity/activity/supernode.tsv" \
	    --output "$(F48_ROUND)/static-counts.json"

construct-attribution:
	@PYTHONDONTWRITEBYTECODE=1 $(F48_PYTHON) "$(F48_SCRIPTS)/construct_attribution.py" "$(ROUND)" \
	    --cpu "$(CPU)" --lock "$(LOCK)" --rtl "$(RTL_BUILD)" $(if $(filter 1,$(RECLASSIFY)),--reclassify)

finalize-r17:
	@PYTHONDONTWRITEBYTECODE=1 $(F48_PYTHON) "$(F48_SCRIPTS)/finalize_r17.py"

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
	@$(F48_PYTHON) "$(F48_SCRIPTS)/noise.py" "$(ROUND)" $(F48_SAMPLING) \
	    $(if $(filter 1,$(PLACEMENT)),--placement) $(if $(filter 1,$(RESUME)),--resume)

gc:
	@$(F48_GATE) gc

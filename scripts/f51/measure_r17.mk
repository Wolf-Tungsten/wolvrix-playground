SHELL := /bin/bash
R17_SCRIPTS := $(abspath $(dir $(lastword $(MAKEFILE_LIST))))
R17_ROOT := $(abspath $(R17_SCRIPTS)/../..)
R17_F51 := $(R17_ROOT)/ptmp/firrtl-ingest/F51
R17_OUT := $(R17_F51)/rounds/R17
R17_BASELINE := $(R17_F51)/rounds/R15s
R17_PYTHON ?= python3
R17_CPUS ?= 16-23
R17_RUN = PYTHONDONTWRITEBYTECODE=1 taskset -c "$(R17_CPUS)" "$(R17_PYTHON)"
R17_LOCK := $(R17_F51)/locks/build.lock
R17_VARIANT ?= a1
R17_CANDIDATE ?= $(R17_F51)/candidate/$(R17_VARIANT)
R17_CANDIDATE_OUT := $(R17_OUT)/$(R17_VARIANT)
R17_BLOCKED_START ?= 0x1907100
R17_CAL_UNITS ?= 30 31 300 301
R17_BIT_PROVENANCE ?= $(wildcard $(R17_OUT)/bit-provenance.tsv)
R17_SHAPE_ARGS = $(if $(R17_BIT_PROVENANCE),--bit-provenance "$(R17_BIT_PROVENANCE)")
R17_MEASURE := $(R17_SCRIPTS)/measure_r17_shapes.py
R17_R09B := $(R17_SCRIPTS)/measure_r09b.mk
R17_BASELINE_ENV := R09B_COMPLETE="$(R17_BASELINE)/frozen/emu" R09B_COMPLETE_MODEL="$(R17_BASELINE)/frozen/model"
R17_CANDIDATE_ENV := R09B_COMPLETE="$(R17_CANDIDATE)/emu/grhsim-compile/emu" R09B_COMPLETE_MODEL="$(R17_CANDIDATE)/model" R09B_CAL_UNITS="$(R17_CAL_UNITS)"
R17_R09B_ARGS := ROUND=R17/$(R17_VARIANT) COMPLETE_ELF="$(R17_CANDIDATE)/emu/grhsim-compile/emu" COMPLETE_MODEL="$(R17_CANDIDATE)/model" R09B_COMPLETE_MODEL="$(R17_CANDIDATE)/model"

.DEFAULT_GOAL := r17-shapes
.PHONY: r17-shapes r17-complete r17-gsim r17-candidate r17-refresh r17-provenance
r17-shapes: r17-complete r17-gsim

r17-complete:
	@cd "$(R17_ROOT)" && flock "$(R17_LOCK)" env $(R17_BASELINE_ENV) $(R17_RUN) "$(R17_MEASURE)" --side complete --attribution "$(R17_BASELINE)" --output "$(R17_OUT)/frontier-shapes.json" $(R17_SHAPE_ARGS)

r17-provenance:
	@cd "$(R17_ROOT)" && flock "$(R17_LOCK)" env $(R17_BASELINE_ENV) $(R17_RUN) "$(R17_MEASURE)" --side complete --attribution "$(R17_BASELINE)" --output "$(R17_OUT)/frontier-shapes.json" $(R17_SHAPE_ARGS) --provenance-only

r17-gsim:
	@cd "$(R17_ROOT)" && flock "$(R17_LOCK)" env $(R17_RUN) "$(R17_MEASURE)" --side gsim --attribution "$(R17_BASELINE)" --output "$(R17_OUT)/gsim-shapes.json"

r17-refresh:
	+@$(MAKE) -C "$(R17_ROOT)" -f "$(R17_SCRIPTS)/measure_r09.mk" \
	    R09_COMPLETE_MODEL="$(R17_CANDIDATE)/model" R09_CAL_DIR="$(R17_CANDIDATE_OUT)/calibration" \
	    $(addprefix r09-calibrate-complete-tu,$(R17_CAL_UNITS))
	+@flock "$(R17_LOCK)" env R09B_BLOCKED_START="$(R17_BLOCKED_START)" R09B_CAL_UNITS="$(R17_CAL_UNITS)" \
	    $(MAKE) -C "$(R17_ROOT)" -f "$(R17_R09B)" $(R17_R09B_ARGS) r09b-complete

r17-candidate: r17-refresh
	@cd "$(R17_ROOT)" && flock "$(R17_LOCK)" env $(R17_CANDIDATE_ENV) $(R17_RUN) "$(R17_MEASURE)" --side complete --attribution "$(R17_CANDIDATE_OUT)" --output "$(R17_CANDIDATE_OUT)/instruction-shapes.json" $(R17_SHAPE_ARGS)


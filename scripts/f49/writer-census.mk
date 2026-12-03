SHELL := /bin/bash
F49_CENSUS_SCRIPTS := $(abspath $(dir $(lastword $(MAKEFILE_LIST))))
F49_CENSUS_ROOT := $(abspath $(F49_CENSUS_SCRIPTS)/../..)
F49_CENSUS_WORK ?= $(F49_CENSUS_ROOT)/ptmp/firrtl-ingest/F49
F49_CENSUS_ROUND ?= $(F49_CENSUS_WORK)/rounds/R00g
F49_CENSUS_OUTPUT ?= $(F49_CENSUS_ROUND)/p3
F49_CENSUS_GRAPH ?= $(F49_CENSUS_WORK)/frozen/complete/xiangshan_grhsim.json
F49_CENSUS_MODEL ?= $(F49_CENSUS_WORK)/builds/R00/complete/model
F49_CENSUS_EXECUTIONS ?= $(F49_CENSUS_ROUND)/codex/counting-writers.tsv
PYTHON ?= $(F49_CENSUS_ROOT)/.venv/bin/python

.PHONY: r00c-writer-census r00c-writer-census-weighted
r00c-writer-census:
	@mkdir -p "$(F49_CENSUS_OUTPUT)" "$(F49_CENSUS_ROUND)"
	@date '+%FT%T%z P3 frozen writer census start' >> "$(F49_CENSUS_ROUND)/timeline.log"
	@set -o errexit; \
	    TMPDIR="$(F49_CENSUS_OUTPUT)" /usr/bin/time -v -o "$(F49_CENSUS_OUTPUT)/static.time" \
	    "$(PYTHON)" "$(F49_CENSUS_SCRIPTS)/writer_census.py" \
	    --graph "$(F49_CENSUS_GRAPH)" --model "$(F49_CENSUS_MODEL)" --output "$(F49_CENSUS_OUTPUT)" \
	    > "$(F49_CENSUS_OUTPUT)/static.log" 2>&1; \
	    date '+%FT%T%z P3 frozen writer census done' >> "$(F49_CENSUS_ROUND)/timeline.log"

r00c-writer-census-weighted:
	@test -s "$(F49_CENSUS_EXECUTIONS)" && test -s "$(F49_CENSUS_OUTPUT)/writers.tsv"
	@"$(PYTHON)" "$(F49_CENSUS_SCRIPTS)/writer_census.py" \
	    --executions "$(F49_CENSUS_EXECUTIONS)" --output "$(F49_CENSUS_OUTPUT)" \
	    > "$(F49_CENSUS_OUTPUT)/weighted.log" 2>&1
	@date '+%FT%T%z P3 execution-weighted writer census done' >> "$(F49_CENSUS_ROUND)/timeline.log"

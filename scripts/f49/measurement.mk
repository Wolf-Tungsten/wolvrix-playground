F49_MEASURE_DIR := $(abspath $(dir $(lastword $(MAKEFILE_LIST))))
include $(F49_MEASURE_DIR)/Makefile
.DEFAULT_GOAL := r00c-attribute

F49_MEASURE_ROUND ?= $(F49_WORK)/rounds/R00g
F49_MEASURE_OUTPUT ?= $(F49_MEASURE_ROUND)/codex
F49_MEASURE_FRONTIER ?= $(F49_WORK)/frontier/complete
F49_MEASURE_BASELINE ?= $(F49_ROUNDS_DIR)/R00e/baseline.json
F49_LINE_TABLE_BUILD := $(F49_MEASURE_ROUND)/tmp/line-table-build
F49_LINE_TABLE_LOG := $(F49_MEASURE_OUTPUT)/line-table-build
F49_MEASURE_TOOL := $(F49_ENV) PYTHONPATH="$(F48_SCRIPTS):$(SCRIPTS):$(ROOT)/scripts" "$(PYTHON)" "$(F49_MEASURE_DIR)/measurement.py"
F49_MEASURE_ARGS := --round-dir "$(F49_MEASURE_ROUND)" --frontier "$(F49_MEASURE_FRONTIER)" \
    --baseline "$(F49_MEASURE_BASELINE)" --cpu "$(CPU)" --lock "$(LOCK)" --rtl "$(RTL_BUILD)"

.PHONY: check-measurement r00c-attribute r00c-topdown r00c-screen r00c-line-table-build r00c-line-table-check r00c-ibs

check-measurement:
	@$(F49_ENV) PYTHONPATH="$(F48_SCRIPTS):$(SCRIPTS):$(ROOT)/scripts" \
	    "$(PYTHON)" "$(F49_MEASURE_DIR)/measurement_check.py"

r00c-attribute:
	@$(F49_MEASURE_TOOL) attribute $(F49_MEASURE_ARGS)

r00c-topdown:
	@$(F49_MEASURE_TOOL) topdown $(F49_MEASURE_ARGS)

r00c-screen:
	@test -n "$(SCREEN_BUILD)" && test -n "$(SCREEN_NAME)"
	@$(F49_MEASURE_TOOL) screen $(F49_MEASURE_ARGS) --candidate "$(SCREEN_BUILD)" --label "$(SCREEN_NAME)"

r00c-line-table-build:
	@test ! -e "$(F49_LINE_TABLE_BUILD)/model"
	@mkdir -p "$(F49_LINE_TABLE_BUILD)/model" "$(F49_LINE_TABLE_LOG)"
	@cd "$(F49_MEASURE_FRONTIER)/model" && ln *.cpp *.hpp Makefile "$(F49_LINE_TABLE_BUILD)/model/"
	@date '+%FT%T%z P2 line-table compile start' >> "$(F49_MEASURE_ROUND)/timeline.log"
	+@env MAKEFILES="$(F48_SCRIPTS)/line-tables.mk" F48_LINE_TABLE_FLAGS=-gline-tables-only \
	    $(MAKE) --no-print-directory -f "$(F49_MEASURE_DIR)/Makefile" complete-compile \
	    F49_COMPLETE_BUILD="$(F49_LINE_TABLE_BUILD)" F49_COMPLETE_LOG="$(F49_LINE_TABLE_LOG)"
	@readelf -SW "$(F49_LINE_TABLE_BUILD)/emu/grhsim-compile/emu" | rg -q ' \.debug_line '
	@date '+%FT%T%z P2 line-table compile complete' >> "$(F49_MEASURE_ROUND)/timeline.log"

r00c-ibs:
	@$(F49_MEASURE_TOOL) ibs $(F49_MEASURE_ARGS) --candidate "$(F49_LINE_TABLE_BUILD)"

r00c-line-table-check:
	@$(F49_MEASURE_TOOL) line-table-check $(F49_MEASURE_ARGS) --candidate "$(F49_LINE_TABLE_BUILD)"

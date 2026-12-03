F49_COUNT_DIR := $(abspath $(dir $(lastword $(MAKEFILE_LIST))))
include $(F49_COUNT_DIR)/Makefile
.DEFAULT_GOAL := r00c-counting

F49_COUNT_ROUND := $(F49_WORK)/rounds/R00c
F49_COUNT_OUTPUT ?= $(F49_COUNT_ROUND)/codex
F49_COUNT_BUILD ?= $(F49_COUNT_ROUND)/tmp/counting
F49_COUNT_INPUT ?= $(F49_WORK)/frontier/complete
F49_COUNT_LOG := $(F49_COUNT_OUTPUT)/counting
F49_COUNT_BIN := $(F49_COUNT_BUILD)/emu/grhsim-compile/emu
F49_COUNT_TOOL := $(F49_PYTHON) "$(F49_COUNT_DIR)/counting.py"

.PHONY: r00c-counting r00c-counting-prepare r00c-counting-build r00c-counting-run r00c-counting-summary

r00c-counting: r00c-counting-summary

$(F49_COUNT_BUILD)/prepared:
	@mkdir -p "$(F49_COUNT_LOG)"
	@date '+%FT%T%z R00c census instrumentation start' >> "$(F49_COUNT_ROUND)/timeline.log"
	@$(F49_COUNT_TOOL) prepare "$(F49_COUNT_INPUT)/model" "$(F49_COUNT_BUILD)/model" "$(F49_COUNT_LOG)/writer-sites.tsv" > "$(F49_COUNT_LOG)/prepare.log" 2>&1
	@touch "$@"
	@date '+%FT%T%z R00c census instrumentation complete' >> "$(F49_COUNT_ROUND)/timeline.log"

r00c-counting-prepare: $(F49_COUNT_BUILD)/prepared

$(F49_COUNT_BIN): $(F49_COUNT_BUILD)/prepared
	@date '+%FT%T%z R00c census build start' >> "$(F49_COUNT_ROUND)/timeline.log"
	+@$(MAKE) --no-print-directory -f "$(F49_COUNT_DIR)/Makefile" complete-compile \
	    F49_COMPLETE_BUILD="$(F49_COUNT_BUILD)" F49_COMPLETE_LOG="$(F49_COUNT_LOG)" F49_PERF=1
	@date '+%FT%T%z R00c census build complete' >> "$(F49_COUNT_ROUND)/timeline.log"

r00c-counting-build: $(F49_COUNT_BIN)

r00c-counting-run: $(F49_COUNT_BIN)
	@test -x "$(F49_COUNT_BIN)"
	@date '+%FT%T%z R00c census run start' >> "$(F49_COUNT_ROUND)/timeline.log"
	+@env TMPDIR="$(F49_COUNT_BUILD)/tmp" flock "$(LOCK)" $(F49_RUN) $(F49_COMMON_RUN) \
	    XS_FIRRTL_BUILD="$(F49_COUNT_BUILD)" XS_LOG_DIR="$(F49_COUNT_LOG)" RUN_ID=f49-r00c-counting XS_COMMIT_TRACE=1 \
	    XS_EMU_PREFIX="timeout --signal=KILL 420s /usr/bin/time -f wall=%e,exit=%x,rss_kib=%M -o $(F49_COUNT_LOG)/run.time taskset -c $(CPU) env EMU_RUNTIME_PROFILE=1 F49_CENSUS_DIR=$(F49_COUNT_LOG) $(F49_LAUNCH)" \
	    > "$(F49_COUNT_LOG)/run.make.log" 2>&1
	@date '+%FT%T%z R00c census run complete' >> "$(F49_COUNT_ROUND)/timeline.log"

r00c-counting-summary: r00c-counting-run
	@$(F49_PYTHON) "$(F49_COUNT_DIR)/models.py" verify-complete \
	    "$(F49_COUNT_LOG)/xs_grhsim_f49-r00c-counting.log" "$(F49_WORK)/reference" "$(F49_COUNT_LOG)/correctness.json"
	@$(F49_COUNT_TOOL) summarize "$(F49_COUNT_LOG)" "$(F49_COUNT_OUTPUT)"
	@$(F49_COUNT_TOOL) sibling-calls "$(F49_COUNT_INPUT)/model" "$(F49_COUNT_OUTPUT)"
	@date '+%FT%T%z R00c census summary complete' >> "$(F49_COUNT_ROUND)/timeline.log"

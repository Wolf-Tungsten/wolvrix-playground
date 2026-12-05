SHELL := /bin/bash
F53_SCRIPTS := $(abspath $(dir $(lastword $(MAKEFILE_LIST))))
ROOT := $(abspath $(F53_SCRIPTS)/../..)
ARCHIVE := $(ROOT)/ptmp/firrtl-ingest
WORK ?= $(ARCHIVE)/F53
ROUND ?= R00
ROUND_DIR := $(WORK)/rounds/$(ROUND)
PYTHON ?= $(ROOT)/.venv/bin/python
F51_FRONTIER := $(ARCHIVE)/F51/frontier/complete
R18_EVENT := $(F51_FRONTIER)/emu/grhsim-compile/emu
EVENT ?= $(if $(strip $(VARIANT)),$(F53_TRIAL_ELF),$(R18_EVENT))
GSIM := $(ARCHIVE)/F49/gsim/gsim-compile/emu
OUTPUT ?= $(ROUND_DIR)/static.json
PHASE ?= planning
VERDICT ?= $(ROUND_DIR)/decision.json
EVIDENCE ?=
RUNS ?= 3
BATCHES ?= 1
SAMPLE_DIR ?= $(ROUND_DIR)

export PYTHONDONTWRITEBYTECODE := 1
export PYTHONPATH := $(ROOT)/scripts:$(ROOT)/scripts/f51:$(ROOT)/scripts/f49:$(ROOT)/scripts/f47
export LC_ALL := C
CLOCK := "$(PYTHON)" "$(F53_SCRIPTS)/round_clock.py"
FRONTIER := "$(PYTHON)" "$(F53_SCRIPTS)/frontier.py"
RECURSE = $(MAKE) --no-print-directory -f "$(F53_SCRIPTS)/Makefile"

.DEFAULT_GOAL := status
.PHONY: start status watch phase finish count check-static check-clock check baseline calibrate sample register promote frontier
start status watch:
	$(CLOCK) $@ --round-dir "$(ROUND_DIR)"

phase:
	$(CLOCK) phase --round-dir "$(ROUND_DIR)" --name "$(PHASE)" --evidence "$(EVIDENCE)"

finish:
	$(CLOCK) finish --round-dir "$(ROUND_DIR)" --verdict "$(VERDICT)"

register:
	$(FRONTIER) register --work "$(WORK)" --round-dir "$(ROUND_DIR)"

frontier:
	@$(FRONTIER) resolve --work "$(WORK)"

promote:
	$(FRONTIER) promote --work "$(WORK)" --round-dir "$(ROUND_DIR)" --variant "$(VARIANT)" --decision "$(VERDICT)"

count:
	+$(CLOCK) run --round-dir "$(ROUND_DIR)" --phase static-count -- $(RECURSE) _count

.PHONY: _count _sample
_count:
	"$(PYTHON)" "$(F53_SCRIPTS)/static_count.py" --event "$(EVENT)" --gsim "$(GSIM)" --output "$(OUTPUT)"

check: check-static check-clock

check-static check-clock:
	"$(PYTHON)" -m unittest discover -s "$(F53_SCRIPTS)" -p "test_$(if $(filter check-static,$@),static_count,round_clock).py"

baseline calibrate sample:
	+$(CLOCK) run --round-dir "$(ROUND_DIR)" --phase $@ -- $(RECURSE) _sample SAMPLE_MODE=$@

_sample:
	@set -eu; \
	    frontier="$(R18_EVENT)"; \
	    if [[ "$(SAMPLE_MODE)" == sample ]]; then frontier=$$($(FRONTIER) resolve --work "$(WORK)"); fi; \
	    "$(PYTHON)" "$(F53_SCRIPTS)/sample.py" "$(SAMPLE_MODE)" --work "$(WORK)" --round-dir "$(SAMPLE_DIR)" \
	        --frontier "$$frontier" --event "$(EVENT)" --runs "$(RUNS)" --batches "$(BATCHES)"

include $(F53_SCRIPTS)/build.mk
include $(F53_SCRIPTS)/frame_stats.mk

SHELL := /bin/bash
.DEFAULT_GOAL := gen-candidate

GEN_ROOT := $(abspath $(dir $(lastword $(MAKEFILE_LIST)))/../..)
GEN_ROUNDS := $(GEN_ROOT)/ptmp/firrtl-ingest/F51/rounds
GEN_F50 := $(GEN_ROOT)/ptmp/firrtl-ingest/F50/complete
PYTHON ?= $(GEN_ROOT)/.venv/bin/python3
ROUND ?= G00
VARIANT ?= baseline
GEN_ROUND := $(GEN_ROUNDS)/$(ROUND)
GEN_BASELINE := $(and $(filter G00,$(ROUND)),$(filter baseline,$(VARIANT)))
GEN_OUTPUT := $(GEN_ROUND)/gen$(if $(GEN_BASELINE),,/$(VARIANT))
GEN_PACKAGE ?= $(if $(GEN_BASELINE),$(GEN_ROOT)/wolvrix/build/python)
GEN_PERF ?= $(if $(GEN_BASELINE),1,0)
GEN_INGEST_TIMING ?= $(if $(GEN_BASELINE),1,0)
GEN_PHASE_TIMING ?= 0

.PHONY: gen-candidate
gen-candidate:
	@PYTHONDONTWRITEBYTECODE=1 "$(PYTHON)" "$(GEN_ROOT)/scripts/f51/gen_run.py" \
	    --round "$(ROUND)" --variant "$(VARIANT)" --gen-dir "$(GEN_OUTPUT)" \
	    --python "$(PYTHON)" --make "$(MAKE_COMMAND)" --package "$(GEN_PACKAGE)" --perf "$(GEN_PERF)" \
	    --ingest-timing "$(GEN_INGEST_TIMING)" --phase-timing "$(GEN_PHASE_TIMING)"

FRONTIER ?= $(if $(GEN_BASELINE),$(GEN_F50),$(GEN_ROUNDS)/G00/gen)

.PHONY: gen-compare
gen-compare:
	@PYTHONDONTWRITEBYTECODE=1 "$(PYTHON)" "$(GEN_ROOT)/scripts/f51/gen_compare.py" \
	    --reference "$(FRONTIER)" --candidate "$(GEN_OUTPUT)" \
	    --output "$(GEN_OUTPUT)/gen-verdict.json" \
	    $(if $(filter $(GEN_F50),$(abspath $(FRONTIER))),--f50) \
	    $(if $(GEN_BASELINE),--checkpoints)

GEN_PROFILE_OUTPUT ?= $(GEN_OUTPUT)/profile.json

.PHONY: gen-profile gen-report
gen-profile:
	@PYTHONDONTWRITEBYTECODE=1 "$(PYTHON)" "$(GEN_ROOT)/scripts/f51/gen_profile.py" \
	    --record "$(GEN_OUTPUT)/perf.data" --metrics "$(GEN_OUTPUT)/metrics.jsonl" \
	    --output "$(GEN_PROFILE_OUTPUT)" $(if $(SYMBOL_ROOT),--symfs "$(SYMBOL_ROOT)")

gen-report:
	@PYTHONDONTWRITEBYTECODE=1 "$(PYTHON)" "$(GEN_ROOT)/scripts/f51/gen_report.py" \
	    --gen "$(GEN_OUTPUT)" --f50 "$(GEN_F50)" --output "$(GEN_ROUND)/codex"

GEN_UNWIND_DIR := $(GEN_ROUNDS)/G00/gen/perf-analysis
.PHONY: gen-unwind-bias
gen-unwind-bias: $(GEN_UNWIND_DIR)/unwind-bias.so

$(GEN_UNWIND_DIR)/unwind-bias.so: $(GEN_UNWIND_DIR)/unwind-bias.c
	$(CC) -std=c17 -O2 -Wall -Wextra -shared -fPIC -o "$@" "$<" -ldl

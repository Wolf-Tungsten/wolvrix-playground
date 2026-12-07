SHELL := /bin/bash
.SHELLFLAGS := -eu -o pipefail -c
.ONESHELL:

R63_HISTORY_ROOT := $(abspath $(dir $(lastword $(MAKEFILE_LIST)))/../../..)
R63_HISTORY_OUT := $(R63_HISTORY_ROOT)/ptmp/firrtl-ingest/F54/rounds/R63
R63_HISTORY_PYTHON ?= $(R63_HISTORY_ROOT)/.venv/bin/python

.PHONY: r63-history
r63-history:
	@mkdir -p "$(R63_HISTORY_OUT)/tmp"
	env PYTHONDONTWRITEBYTECODE=1 TMPDIR="$(R63_HISTORY_OUT)/tmp" LC_ALL=C \
		"$(R63_HISTORY_PYTHON)" -S "$(R63_HISTORY_ROOT)/scripts/run_resource_capped.py" \
		--memory-max-bytes 34359738368 --runtime-max-seconds 60 \
		--output "$(R63_HISTORY_OUT)/history.resources.json" -- \
		"$(R63_HISTORY_PYTHON)" -S "$(R63_HISTORY_ROOT)/scripts/grhsim/history/r63_history.py" \
		"$(R63_HISTORY_OUT)" >"$(R63_HISTORY_OUT)/history.log" 2>&1

SHELL := /bin/bash
.SHELLFLAGS := -eu -o pipefail -c
.ONESHELL:

R63_ROOT := $(abspath $(dir $(lastword $(MAKEFILE_LIST)))/../../..)
R63_ROUNDS := $(R63_ROOT)/ptmp/firrtl-ingest/F54/rounds
R63_OUT := $(R63_ROUNDS)/R63
R63_PYTHON ?= $(R63_ROOT)/.venv/bin/python

.PHONY: r63-whole
r63-whole:
	@mkdir -p "$(R63_OUT)/tmp"
	env PYTHONDONTWRITEBYTECODE=1 OPENBLAS_NUM_THREADS=1 TMPDIR="$(R63_OUT)/tmp" LC_ALL=C \
		"$(R63_PYTHON)" -S "$(R63_ROOT)/scripts/run_resource_capped.py" \
		--memory-max-bytes 34359738368 --runtime-max-seconds 120 \
		--output "$(R63_OUT)/whole-resources.json" -- \
		"$(R63_PYTHON)" "$(R63_ROOT)/scripts/grhsim/history/r63_whole.py" "$(R63_ROUNDS)" \
		>"$(R63_OUT)/whole.log" 2>&1

SHELL := /bin/bash

R63_METRICS_ROOT := $(abspath $(dir $(lastword $(MAKEFILE_LIST)))/../../..)
R63_METRICS_OUT := $(R63_METRICS_ROOT)/ptmp/firrtl-ingest/F54/rounds/R63
R63_METRICS_PYTHON := $(R63_METRICS_ROOT)/.venv/bin/python

.PHONY: r63-metrics
r63-metrics:
	@env PYTHONDONTWRITEBYTECODE=1 TMPDIR="$(R63_METRICS_OUT)" \
	    "$(R63_METRICS_PYTHON)" -S "$(R63_METRICS_ROOT)/scripts/run_resource_capped.py" \
	    --memory-max-bytes 34359738368 --runtime-max-seconds 600 \
	    --output "$(R63_METRICS_OUT)/metrics.resources.json" -- \
	    "$(R63_METRICS_PYTHON)" -S "$(R63_METRICS_ROOT)/scripts/grhsim/history/r63_metrics.py" "$(R63_METRICS_OUT)"

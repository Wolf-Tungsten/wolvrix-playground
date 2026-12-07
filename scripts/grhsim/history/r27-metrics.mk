SHELL := /bin/bash
.SHELLFLAGS := -eu -o pipefail -c

ROOT := $(abspath $(dir $(lastword $(MAKEFILE_LIST)))/../../..)
R27_ROUND := $(ROOT)/ptmp/firrtl-ingest/F54/rounds/R27
PYTHON ?= $(ROOT)/.venv/bin/python

export LC_ALL := C
export PYTHONDONTWRITEBYTECODE := 1
export TMPDIR := $(R27_ROUND)

.PHONY: metrics baseline-metrics
metrics:
	@"$(PYTHON)" -S "$(R27_ROUND)/measure-metrics.py" "$(RUN_DIR)"

baseline-metrics:
	@"$(PYTHON)" -S "$(R27_ROUND)/measure-metrics.py" --baseline

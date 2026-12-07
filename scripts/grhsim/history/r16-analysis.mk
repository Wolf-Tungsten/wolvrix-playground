SHELL := /bin/bash
.SHELLFLAGS := -eu -o pipefail -c

ROOT := $(abspath $(dir $(lastword $(MAKEFILE_LIST)))/../../..)
ROUND := $(ROOT)/ptmp/firrtl-ingest/F54/rounds/R16
PYTHON ?= $(ROOT)/.venv/bin/python
RUN ?= $(ROUND)/run
OUTPUT ?= $(ROUND)
SIDES ?= r15 frontier gsim

.PHONY: segments
segments:
	@PYTHONDONTWRITEBYTECODE=1 TMPDIR="$(ROUND)" "$(PYTHON)" "$(ROUND)/perf-segments.py" "$(RUN)" "$(OUTPUT)" $(SIDES)

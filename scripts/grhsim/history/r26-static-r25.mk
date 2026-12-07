SHELL := /bin/bash
.SHELLFLAGS := -eu -o pipefail -c

ROOT := $(abspath $(dir $(lastword $(MAKEFILE_LIST)))/../../..)
ROUND := $(ROOT)/ptmp/firrtl-ingest/F54/rounds/R26
PYTHON ?= $(ROOT)/.venv/bin/python

.PHONY: static-r25
static-r25:
	@ulimit -v 16777216; export TMPDIR="$(ROUND)" PYTHONDONTWRITEBYTECODE=1; \
	/usr/bin/time -v -o "$(ROUND)/static-r25.time" taskset -c 10 nice -n 10 \
	"$(PYTHON)" "$(ROUND)/static_r25.py" >"$(ROUND)/static-r25.json"

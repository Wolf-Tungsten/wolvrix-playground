SHELL := /bin/bash
.SHELLFLAGS := -eu -o pipefail -c

ROOT := $(abspath $(dir $(lastword $(MAKEFILE_LIST)))/../../..)
ROUND := $(ROOT)/ptmp/firrtl-ingest/F54/rounds/R26
PYTHON ?= $(ROOT)/.venv/bin/python
RUN ?= $(ROUND)/run
OUTPUT ?= $(ROUND)
START ?= 8000
END ?= 24000

.PHONY: perf-analysis
perf-analysis:
	@PYTHONDONTWRITEBYTECODE=1 TMPDIR="$(ROUND)" prlimit --as=17179869184 \
	    "$(PYTHON)" "$(ROUND)/perf-analysis.py" --run "$(RUN)" --output "$(OUTPUT)" \
	    --start $(START) --end $(END)

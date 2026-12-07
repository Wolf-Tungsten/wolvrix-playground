SHELL := /bin/bash
.SHELLFLAGS := -eu -o pipefail -c

ROOT := $(abspath $(dir $(lastword $(MAKEFILE_LIST)))/../../..)
ROUNDS := $(ROOT)/ptmp/firrtl-ingest/F54/rounds
ROUND := $(ROUNDS)/R16
RUN ?= $(ROUND)/run/r15
MODEL := $(ROUNDS)/R15/attempt-1/model
ANALYSIS := $(ROUND)/samples
PYTHON ?= python3

.PHONY: samples sample-index sample-fanout
samples: $(ANALYSIS)/functions.tsv $(ANALYSIS)/perf-script.txt
	$(PYTHON) "$(ROUND)/samples.py" summarize "$(ANALYSIS)" "$(RUN)"

sample-index: $(ANALYSIS)/functions.tsv

sample-fanout:
	mkdir -p "$(ANALYSIS)"
	$(PYTHON) "$(ROUND)/samples.py" fanout "$(MODEL)" "$(ANALYSIS)/fanout.json"

$(ANALYSIS)/functions.tsv: $(ROUND)/samples.py
	mkdir -p "$(ANALYSIS)"
	$(PYTHON) "$(ROUND)/samples.py" index "$(MODEL)" "$@.new"
	mv "$@.new" "$@"

$(ANALYSIS)/perf-script.txt: $(RUN)/perf.data
	mkdir -p "$(ANALYSIS)"
	LC_ALL=C PERF_BUILDID_DIR="$(ANALYSIS)/.build-id" perf script -i "$<" -c emu --ns --show-lost-events -F comm,pid,time,period,ip,sym,dso > "$@.new" 2> "$(ANALYSIS)/perf-script.log"
	mv "$@.new" "$@"

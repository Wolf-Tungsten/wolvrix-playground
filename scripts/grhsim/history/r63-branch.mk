SHELL := /bin/bash
.SHELLFLAGS := -eu -o pipefail -c

ROOT := $(abspath $(dir $(lastword $(MAKEFILE_LIST)))/../../..)
ROUNDS := $(ROOT)/ptmp/firrtl-ingest/F54/rounds
F54 := $(abspath $(ROUNDS)/..)
ROUND := $(ROUNDS)/R63
PROVENANCE := $(ROUNDS)/R62/provenance-v2
OUT := $(ROUND)/branch
PYTHON := $(ROOT)/.venv/bin/python
LLVM ?= /home/gaoruihao/wksp/LLVM-22.1.2-Linux-X64/bin
CAP = "$(PYTHON)" -S "$(ROOT)/scripts/run_resource_capped.py" \
	--memory-max-bytes 34359738368 --runtime-max-seconds $(1) \
	--output "$(OUT)/$(2).resources.json" --

export PYTHONDONTWRITEBYTECODE := 1
export LC_ALL := C
export DEBUGINFOD_URLS :=
export TMPDIR := $(OUT)
export PATH := $(LLVM):$(PATH)

.PHONY: r63-branch-inspect r63-branch-probe r63-branch-record r63-branch-decode r63-branch-attribute r63-branch-summary
r63-branch-inspect:
	@mkdir -p "$(OUT)"
	$(call CAP,30,inspect) perf evlist -v -i "$(PROVENANCE)/event-staged-1/perf.data" >"$(OUT)/events.txt"

r63-branch-probe:
	@mkdir -p "$(OUT)"
	$(call CAP,20,probe) bash -c '\
	    for event in branch-misses:upp ibs_op/cnt_ctl=1,swfilt/u; do \
	        printf "=== %s ===\n" "$$event"; \
	        perf record -R -c 8000 -e "$$event" --no-buildid-cache -o "$$TMPDIR/probe.data" -- /usr/bin/true; \
	        printf "exit=%s\n" "$$?"; \
	    done' >"$(OUT)/probe.log" 2>&1

r63-branch-record:
	@mkdir "$(OUT)/capture"
	$(call CAP,165,capture) "$(PYTHON)" -S "$(ROOT)/scripts/grhsim/history/r63_branch.py" record \
	    "$(OUT)/capture" "$(PROVENANCE)/event-staged-1/logperf_replay" \
	    "$(F54)/logperf/r61/trace/trace.bin" "$(F54)/logperf/r61/replay/state-edges.tsv" \
	    >"$(OUT)/capture.resources.log" 2>&1

r63-branch-decode:
	@cd "$(OUT)/capture" && $(call CAP,60,decode) bash -o pipefail -c '\
	    perf script -D --ns -i perf.data | rg "PERF_RECORD_SAMPLE|PERF_RECORD_LOST|ibs_op_data:" > raw-branches.txt \
	    && perf script --ns --no-demangle -i perf.data -F time,event,period,ip,sym,dso,dsoff > samples.txt' \
	    >"$(OUT)/decode.resources.log" 2>&1

r63-branch-attribute:
	@$(call CAP,60,prepare) "$(PYTHON)" -S "$(ROOT)/scripts/grhsim/history/r63_branch.py" prepare "$(OUT)/capture"
	$(call CAP,180,attribute) "$(PYTHON)" -S "$(ROOT)/scripts/grhsim/provenance.py" analyze \
	    --elf "$(OUT)/capture/logperf_replay" --sample-dso logperf_replay \
	    --map "$(F54)/logperf/r60/event-staged/model/provenance.tsv" \
	    --fir "$(F54)/logperf/r60/input/LogPerfEndpoint.fir" \
	    --sample "$(OUT)/capture/misses-sample.tsv" --sim-cycles 1 --cycles 1 \
	    --ips --audit-size 0 --workers 8 --profile-top-only --out "$(OUT)/attribution" \
	    >"$(OUT)/attribute.log" 2>&1

r63-branch-summary:
	@$(call CAP,30,summarize) "$(PYTHON)" -S "$(ROOT)/scripts/grhsim/history/r63_branch.py" summarize "$(OUT)" \
	    "$(F54)/logperf/r62/measure/samples-v2/summary.json"

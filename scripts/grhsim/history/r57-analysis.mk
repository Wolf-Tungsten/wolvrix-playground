SHELL := /bin/bash
.SHELLFLAGS := -eu -o pipefail -c
.ONESHELL:
.NOTPARALLEL:

ROOT := $(abspath $(dir $(lastword $(MAKEFILE_LIST)))/../../..)
F54 := $(ROOT)/ptmp/firrtl-ingest/F54
ROUND := $(F54)/rounds/R57
R56 := $(F54)/rounds/R56
R55 := $(F54)/rounds/R55
ROB := $(F54)/rob
PYTHON := $(ROOT)/.venv/bin/python
LLVM ?= /home/gaoruihao/wksp/LLVM-22.1.2-Linux-X64/bin
WORKERS ?= 16
SMOKE_FRACTION ?= 0.1

export PATH := $(LLVM):$(ROOT)/.venv/bin:$(PATH)
export TMPDIR := $(ROUND)/tmp
export LC_ALL := C
export PYTHONDONTWRITEBYTECODE := 1

CAP = "$(PYTHON)" -S "$(ROOT)/scripts/run_resource_capped.py" \
	--memory-max-bytes 34359738368 --runtime-max-seconds $(1) \
	--output "$(ROUND)/$(2).resources.json" --
PROVENANCE = "$(PYTHON)" -S "$(ROOT)/scripts/grhsim/provenance.py"
LOCK = exec 9>"$(ROUND)/workflow.lock"; flock -n 9
ROB_RUNS = $(foreach trial,1 2 3,--run "$(R56)/rob-frozen-samples/samples-$(trial)")
ROB_REFERENCE := $(R56)/rob-tables-final
ROB_OUT := $(ROUND)/rob-tables
ROB_CHECK ?= $(ROUND)/rob-check
ROB_LABEL ?= rob
WHOLE := $(R56)/attempt-1
WHOLE_FIR := $(F54)/../F49/inputs/SimTop.fir
SAMPLES := $(ROUND)/samples
WHOLE_INPUTS = --elf "$(WHOLE)/emu/grhsim-compile/emu" \
    --map "$(WHOLE)/model/provenance.tsv" --fir "$(WHOLE_FIR)" \
    --sample-dso emu --workers $(WORKERS) --ips --profile-top-only

.PHONY: rob-analysis rob-compare smoke-analysis full-analysis

rob-analysis:
	@$(LOCK)
	mkdir -p "$(TMPDIR)" "$(ROB_OUT)"
	$(call CAP,600,$(ROB_LABEL)-analysis) taskset -c 16-23 $(PROVENANCE) analyze \
	    --elf "$(ROB)/r56/profile/bin/original/rob_replay" \
	    --map "$(ROB)/r56/on/model/provenance.tsv" --fir "$(ROB)/input/Rob.fir" \
	    --sample-dso rob_replay $(ROB_RUNS) --ips --audit-seed 540055 \
	    --node-counts "$(F54)/rounds/R53/rob-count/nodes.tsv" --node-cycles 12050 \
	    --out "$(ROB_OUT)" >"$(ROUND)/$(ROB_LABEL)-analysis.log" 2>&1

rob-compare:
	@$(LOCK)
	mkdir -p "$(TMPDIR)" "$(ROB_CHECK)"
	$(call CAP,600,$(ROB_LABEL)-compare) "$(PYTHON)" -S "$(R56)/rob-identity.py" compare-tables \
	    "$(ROB_CHECK)" "$(ROB_REFERENCE)" "$(ROB_OUT)"
	cmp "$(ROB_REFERENCE)/sampled-ips.tsv" "$(ROB_OUT)/sampled-ips.tsv"

smoke-analysis:
	@$(LOCK)
	mkdir -p "$(TMPDIR)"
	$(call CAP,600,smoke-analysis) $(PROVENANCE) analyze $(WHOLE_INPUTS) \
	    --pilot-fraction $(SMOKE_FRACTION) --run "$(SAMPLES)/R56-1" --out "$(ROUND)/smoke" \
	    >"$(ROUND)/smoke-analysis.log" 2>&1

full-analysis:
	@$(LOCK)
	mkdir -p "$(TMPDIR)"
	$(call CAP,600,full-analysis) $(PROVENANCE) analyze $(WHOLE_INPUTS) \
	    --run "$(SAMPLES)/R56-1" --run "$(SAMPLES)/R56-2" --out "$(ROUND)/whole" \
	    >"$(ROUND)/full-analysis.log" 2>&1

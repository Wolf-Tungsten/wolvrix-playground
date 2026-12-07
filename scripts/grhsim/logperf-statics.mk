# Read-only static analysis of the linked standalone LogPerfEndpoint models.
SHELL := /bin/bash
.SHELLFLAGS := -eu -o pipefail -c
.ONESHELL:
.NOTPARALLEL:

REPO_ROOT := $(abspath $(dir $(lastword $(MAKEFILE_LIST)))/../..)
GRHSIM_LOGPERF_ARCHIVE_ROOT := $(REPO_ROOT)/ptmp/firrtl-ingest/F54
ROUND := $(GRHSIM_LOGPERF_ARCHIVE_ROOT)/rounds/R60
LOGPERF_ROOT ?= $(GRHSIM_LOGPERF_ARCHIVE_ROOT)/logperf/r60
LOGPERF_GSIM_ROOT ?= $(LOGPERF_ROOT)/gsim
LOGPERF_STAGED_ROOT ?= $(LOGPERF_ROOT)/event-staged
LOGPERF_GSIM_ELF ?= $(LOGPERF_GSIM_ROOT)/smoke
LOGPERF_STAGED_ELF ?= $(LOGPERF_STAGED_ROOT)/smoke
LOGPERF_STATIC_INPUT ?= $(LOGPERF_ROOT)/input/LogPerfEndpoint.fir
LOGPERF_STATIC_MANIFEST ?= $(LOGPERF_ROOT)/input/manifest.json
LOGPERF_STATIC_OUTPUT ?= $(ROUND)/statics
LOGPERF_STATIC_PYTHON ?= $(REPO_ROOT)/.venv/bin/python
LOGPERF_STATIC_LLVM ?= /home/gaoruihao/wksp/LLVM-22.1.2-Linux-X64/bin
LOGPERF_STATIC_ALLOW_PARTIAL ?= 0
LOGPERF_STATIC_TREE := $(REPO_ROOT)/scripts/grhsim

export PATH := $(LOGPERF_STATIC_LLVM):$(PATH)
export TMPDIR := $(ROUND)/tmp
export LC_ALL := C
export PYTHONDONTWRITEBYTECODE := 1

ANALYSIS = "$(LOGPERF_STATIC_PYTHON)" -S "$(LOGPERF_STATIC_TREE)/logperf_static.py"
CAP = "$(LOGPERF_STATIC_PYTHON)" -S "$(REPO_ROOT)/scripts/run_resource_capped.py" \
	--memory-max-bytes 34359738368 --runtime-max-seconds 300 \
	--output "$(LOGPERF_STATIC_OUTPUT)/$(1).resources.json" --
START = mkdir -p "$(TMPDIR)" "$(LOGPERF_STATIC_OUTPUT)"; \
	exec 9>"$(ROUND)/workflow.lock"; flock -n 9
NOTE = printf -- '- %s %s\n' "$$(date +%T)" "$(1)" >>"$(ROUND)/progress.md"
FINISH = $(call NOTE,静态分析 $(1) 退出 $$status，$$(jq -r '[.result,.elapsed_s,.memory_peak_bytes] | join(" / ")' "$(LOGPERF_STATIC_OUTPUT)/$(1).resources.json"))

.PHONY: logperf-static-event-staged logperf-static-gsim logperf-static-provenance logperf-static-input-batches

logperf-static-event-staged:
	@$(START)
	$(call NOTE,开始静态分析 event-staged)
	status=0
	$(call CAP,event-staged) $(ANALYSIS) model --route event-staged \
	    --model "$(LOGPERF_STAGED_ROOT)" --elf "$(LOGPERF_STAGED_ELF)" \
	    --manifest "$(LOGPERF_STATIC_MANIFEST)" --out "$(LOGPERF_STATIC_OUTPUT)/event-staged.json" \
	    >"$(LOGPERF_STATIC_OUTPUT)/event-staged.log" 2>&1 || status=$$?
	$(call FINISH,event-staged)
	exit "$$status"

logperf-static-gsim:
	@$(START)
	$(call NOTE,开始静态分析 gsim)
	status=0
	$(call CAP,gsim) $(ANALYSIS) model --route gsim \
	    --model "$(LOGPERF_GSIM_ROOT)" --elf "$(LOGPERF_GSIM_ELF)" \
	    $(if $(filter 1,$(LOGPERF_STATIC_ALLOW_PARTIAL)),--allow-partial) \
	    --manifest "$(LOGPERF_STATIC_MANIFEST)" --out "$(LOGPERF_STATIC_OUTPUT)/gsim.json" \
	    >"$(LOGPERF_STATIC_OUTPUT)/gsim.log" 2>&1 || status=$$?
	$(call FINISH,gsim)
	exit "$$status"

logperf-static-provenance:
	@$(START)
	$(call NOTE,开始静态分析 provenance)
	status=0
	$(call CAP,provenance) $(ANALYSIS) provenance \
	    --model "$(LOGPERF_STAGED_ROOT)" --elf "$(LOGPERF_STAGED_ELF)" \
	    --fir "$(LOGPERF_STATIC_INPUT)" --out "$(LOGPERF_STATIC_OUTPUT)" \
	    --whole "$(GRHSIM_LOGPERF_ARCHIVE_ROOT)/rounds/R57/whole" \
	    >"$(LOGPERF_STATIC_OUTPUT)/provenance.log" 2>&1 || status=$$?
	$(call FINISH,provenance)
	exit "$$status"

logperf-static-input-batches:
	@$(START)
	$(call NOTE,开始静态分析 input-batches)
	status=0
	$(call CAP,input-batches) $(ANALYSIS) event-input-batches \
	    --model "$(LOGPERF_STAGED_ROOT)" --elf "$(LOGPERF_STAGED_ELF)" \
	    --out "$(LOGPERF_STATIC_OUTPUT)/input-batches.json" \
	    >"$(LOGPERF_STATIC_OUTPUT)/input-batches.log" 2>&1 || status=$$?
	$(call FINISH,input-batches)
	exit "$$status"

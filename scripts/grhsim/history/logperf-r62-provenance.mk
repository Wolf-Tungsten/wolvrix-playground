# Sample the original-order standalone LogPerfEndpoint models in the R62 window.
SHELL := /bin/bash
.SHELLFLAGS := -eu -o pipefail -c
.ONESHELL:
.NOTPARALLEL:

LOGPERF_PROFILE_SCRIPTS := $(abspath $(dir $(lastword $(MAKEFILE_LIST))))
LOGPERF_PROFILE_REPO := $(abspath $(LOGPERF_PROFILE_SCRIPTS)/../../..)
LOGPERF_PROFILE_F54 := $(LOGPERF_PROFILE_REPO)/ptmp/firrtl-ingest/F54
LOGPERF_PROFILE_ROUND := $(LOGPERF_PROFILE_F54)/rounds/R62
LOGPERF_PROFILE_OUT ?= $(LOGPERF_PROFILE_ROUND)/provenance
LOGPERF_PROFILE_PYTHON ?= $(LOGPERF_PROFILE_REPO)/.venv/bin/python
LOGPERF_PROFILE_LLVM ?= /home/gaoruihao/wksp/LLVM-22.1.2-Linux-X64/bin
LOGPERF_PROFILE_WORK := $(LOGPERF_PROFILE_F54)/logperf/r62
LOGPERF_PROFILE_R60 := $(LOGPERF_PROFILE_F54)/logperf/r60
LOGPERF_PROFILE_TRACE ?= $(LOGPERF_PROFILE_F54)/logperf/r61/trace/trace.bin
LOGPERF_PROFILE_EDGES ?= $(LOGPERF_PROFILE_F54)/logperf/r61/replay/state-edges.tsv
LOGPERF_PROFILE_STAGED ?= $(LOGPERF_PROFILE_WORK)/measure/build/event-staged/original/logperf_measure
LOGPERF_PROFILE_GSIM ?= $(LOGPERF_PROFILE_WORK)/measure/build/gsim/original/logperf_measure
LOGPERF_PROFILE_NODES ?= $(LOGPERF_PROFILE_ROUND)/counts/event-staged/nodes.tsv
LOGPERF_PROFILE_ORDINALS ?= 1 2
LOGPERF_PROFILE_PERIOD ?= 200017

export LC_ALL := C
export PYTHONDONTWRITEBYTECODE := 1
export DEBUGINFOD_URLS :=
export PATH := $(LOGPERF_PROFILE_LLVM):$(PATH)
export TMPDIR := $(LOGPERF_PROFILE_OUT)/tmp

logperf_profile_cap = "$(LOGPERF_PROFILE_PYTHON)" -S "$(LOGPERF_PROFILE_REPO)/scripts/run_resource_capped.py" \
    --memory-max-bytes 17179869184 --runtime-max-seconds "$(1)" --output "$(2)" --
logperf_profile_note = printf -- '- %s %s\n' "$$(date '+%F %T %Z')" "$(1)" >>"$(LOGPERF_PROFILE_ROUND)/progress.md"
LOGPERF_PROFILE_ANALYSIS = "$(LOGPERF_PROFILE_PYTHON)" -S "$(LOGPERF_PROFILE_REPO)/scripts/grhsim/provenance.py"
LOGPERF_PROFILE_REDUCE = "$(LOGPERF_PROFILE_PYTHON)" -S "$(LOGPERF_PROFILE_SCRIPTS)/logperf_provenance.py"
LOGPERF_PROFILE_PATHS = $(foreach ordinal,$(LOGPERF_PROFILE_ORDINALS),--run "$(LOGPERF_PROFILE_OUT)/event-staged-$(ordinal)")

.PHONY: logperf_profile_record logperf_profile_analyze

logperf_profile_record:
	@mkdir -p "$(TMPDIR)"
	exec 9<>"$(LOGPERF_PROFILE_ROUND)/heavy.lock"
	flock -n 9
	test -s "$(LOGPERF_PROFILE_TRACE)" -a -s "$(LOGPERF_PROFILE_EDGES)"
	test "$$(findmnt -n -o FSTYPE -T "$(LOGPERF_PROFILE_OUT)")" = ext4
	for route in event-staged gsim; do
	    if [[ $$route == event-staged ]]; then
	        elf="$(LOGPERF_PROFILE_STAGED)"
	    else
	        elf="$(LOGPERF_PROFILE_GSIM)"
	    fi
	    test -x "$$elf"
	    for ordinal in $(LOGPERF_PROFILE_ORDINALS); do
	        dir="$(LOGPERF_PROFILE_OUT)/$$route-$$ordinal"
	        mkdir "$$dir"
	        $(call logperf_profile_note,开始用途采样 $$route 第 $$ordinal 趟)
	        $(call logperf_profile_cap,120,$$dir/resources.json) \
	            "$(LOGPERF_PROFILE_PYTHON)" -S "$(LOGPERF_PROFILE_SCRIPTS)/logperf_provenance.py" \
	            record --directory "$$dir" --elf "$$elf" --trace "$(LOGPERF_PROFILE_TRACE)" \
	            --edges "$(LOGPERF_PROFILE_EDGES)" \
	            --period "$(LOGPERF_PROFILE_PERIOD)"
	        $(call logperf_profile_note,完成用途采样 $$route 第 $$ordinal 趟)
	    done
	done

logperf_profile_analyze:
	@mkdir -p "$(TMPDIR)"
	exec 9<>"$(LOGPERF_PROFILE_ROUND)/heavy.lock"
	flock -w 120 9
	for route in event-staged gsim; do
	    if [[ $$route == event-staged ]]; then
	        elf="$(LOGPERF_PROFILE_STAGED)"
	    else
	        elf="$(LOGPERF_PROFILE_GSIM)"
	    fi
	    for ordinal in $(LOGPERF_PROFILE_ORDINALS); do
	        dir="$(LOGPERF_PROFILE_OUT)/$$route-$$ordinal"
	        $(call logperf_profile_cap,120,$$dir/reduction.resources.json) \
	            $(LOGPERF_PROFILE_REDUCE) reduce --directory "$$dir" --elf "$$elf"
	    done
	done
	$(call logperf_profile_cap,300,$(LOGPERF_PROFILE_OUT)/analysis.resources.json) \
	    $(LOGPERF_PROFILE_ANALYSIS) analyze --elf "$(LOGPERF_PROFILE_STAGED)" \
	    --map "$(LOGPERF_PROFILE_R60)/event-staged/model/provenance.tsv" \
	    --fir "$(LOGPERF_PROFILE_R60)/input/LogPerfEndpoint.fir" \
	    $(LOGPERF_PROFILE_PATHS) --ips --audit-size 0 --workers 8 --profile-top-only \
	    --out "$(LOGPERF_PROFILE_OUT)/event-staged" >"$(LOGPERF_PROFILE_OUT)/analysis.log" 2>&1
	$(call logperf_profile_cap,30,$(LOGPERF_PROFILE_OUT)/comparison.resources.json) \
	    $(LOGPERF_PROFILE_REDUCE) compare --out "$(LOGPERF_PROFILE_OUT)" \
	    --whole "$(LOGPERF_PROFILE_F54)/rounds/R57/tables/modules.tsv" \
	    --analysis "$(LOGPERF_PROFILE_OUT)/event-staged" \
	    --staged "$(LOGPERF_PROFILE_STAGED)" --gsim "$(LOGPERF_PROFILE_GSIM)" \
	    --nodes "$(LOGPERF_PROFILE_NODES)" \
	    --dispatch "$(LOGPERF_PROFILE_R60)/event-staged/model/provenance-dispatch.tsv"
	$(call logperf_profile_note,用途分解和触及函数字节对照已写入 provenance)

SHELL := /bin/bash
.SHELLFLAGS := -eu -o pipefail -c
.ONESHELL:
.DEFAULT_GOAL := r57-tables

R57_TABLE_ROOT := $(abspath $(dir $(lastword $(MAKEFILE_LIST)))/../../..)
R57_TABLE_ROUND := $(R57_TABLE_ROOT)/ptmp/firrtl-ingest/F54/rounds/R57
R57_TABLE_PYTHON ?= $(R57_TABLE_ROOT)/.venv/bin/python
R57_TABLE_RAW ?= $(R57_TABLE_ROUND)/whole
R57_TABLE_OUT ?= $(R57_TABLE_ROUND)/tables
R57_TABLE_FIR ?= $(R57_TABLE_ROOT)/ptmp/firrtl-ingest/F49/inputs/SimTop.fir
R57_TABLE_INVENTORY ?= $(R57_TABLE_ROUND)/../R55/tables/firrtl-module-inventory.tsv

.PHONY: r57-tables
r57-tables:
	@exec 9>"$(R57_TABLE_ROUND)/workflow.lock"
	flock -w 600 9
	case "$$(realpath -m -- "$(R57_TABLE_OUT)")" in "$(R57_TABLE_ROUND)"/*) ;; *) exit 2 ;; esac
	mkdir -p "$(R57_TABLE_ROUND)/tmp" "$(R57_TABLE_OUT)"
	printf -- '- %s 开始汇总整机归因表。\n' "$$(date +%T)" >>"$(R57_TABLE_ROUND)/progress.md"
	status=0
	env PYTHONDONTWRITEBYTECODE=1 TMPDIR="$(R57_TABLE_ROUND)/tmp" LC_ALL=C \
		"$(R57_TABLE_PYTHON)" -S "$(R57_TABLE_ROOT)/scripts/run_resource_capped.py" \
		--memory-max-bytes 34359738368 --runtime-max-seconds 600 --output "$(R57_TABLE_OUT)/resources.json" -- \
		"$(R57_TABLE_PYTHON)" -S "$(R57_TABLE_ROOT)/scripts/grhsim/provenance.py" whole-report \
		--raw "$(R57_TABLE_RAW)" --out "$(R57_TABLE_OUT)" --fir "$(R57_TABLE_FIR)" \
		$(if $(R57_TABLE_INVENTORY),--inventory "$(R57_TABLE_INVENTORY)") \
		>"$(R57_TABLE_OUT)/tables.log" 2>&1 || status=$$?
	printf '%s\n' "$$status" >"$(R57_TABLE_OUT)/exit-status"
	if test -s "$(R57_TABLE_OUT)/resources.json"; then
		result=$$(jq -r '[.result, .elapsed_s, .memory_peak_bytes] | @tsv' "$(R57_TABLE_OUT)/resources.json")
		printf -- '- %s 整机归因表汇总 %s。\n' "$$(date +%T)" "$$result" >>"$(R57_TABLE_ROUND)/progress.md"
	fi
	exit "$$status"

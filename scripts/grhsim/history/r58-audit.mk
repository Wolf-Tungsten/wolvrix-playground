SHELL := /bin/bash
.SHELLFLAGS := -eu -o pipefail -c
.ONESHELL:

R58_AUDIT_SCRIPTS := $(abspath $(dir $(lastword $(MAKEFILE_LIST))))
R58_AUDIT_ROOT := $(abspath $(R58_AUDIT_SCRIPTS)/../../..)
R58_AUDIT_ROUND := $(R58_AUDIT_ROOT)/ptmp/firrtl-ingest/F54/rounds/R58

export LC_ALL := C
export TMPDIR := $(R58_AUDIT_ROUND)/tmp
export PYTHONDONTWRITEBYTECODE := 1
export DEBUGINFOD_URLS :=

.PHONY: r58-audit-unmapped
r58-audit-unmapped:
	@exec 9>"$(R58_AUDIT_ROUND)/workflow.lock"
	flock -n 9
	"$(R58_AUDIT_ROOT)/.venv/bin/python" -S "$(R58_AUDIT_ROOT)/scripts/run_resource_capped.py" \
		--memory-max-bytes 17179869184 --runtime-max-seconds 30 \
		--output "$(R58_AUDIT_ROUND)/audit-unmapped.resources.json" -- \
		bash -eu -o pipefail -c '\
		    for ip in "$${@:2}"; do \
		        printf "IP %s\n" "$$ip"; \
		        addr2line -f -C -e "$$1" "$$ip"; \
		        objdump -l -d --start-address="$$ip" \
		            --stop-address="$$((ip + 32))" "$$1"; \
		    done' audit "$(R58_AUDIT_ROUND)/line-build/gsim-compile/emu" 0x1e1170 0x21c01ca \
		>"$(R58_AUDIT_ROUND)/audit-unmapped.log" 2>&1

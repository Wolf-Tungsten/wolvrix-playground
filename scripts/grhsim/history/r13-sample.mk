SHELL := /bin/bash
.SHELLFLAGS := -eu -o pipefail -c
.ONESHELL:

ROOT := $(abspath $(dir $(lastword $(MAKEFILE_LIST)))/../../..)
ARCHIVE := $(ROOT)/ptmp/firrtl-ingest
ROUNDS := $(ARCHIVE)/F54/rounds
BINARY := $(ROUNDS)/R11/attempt-1/emu/grhsim-compile/emu
F49 := $(ARCHIVE)/F49
ATTEMPT ?= sample-1
RUN := $(ROUNDS)/R13/$(ATTEMPT)
READY := $(ROOT)/testcase/xiangshan/ready-to-run

.PHONY: sample
sample:
	@case "$(ATTEMPT)" in sample-1|sample-2) ;; *) exit 2 ;; esac
	cd "$(ROOT)"
	sha256sum -c "$(F49)/$$(jq -er '.runtime_inputs' '$(F49)/identity.json')"
	printf '%s  %s\n' 1dcc3b9e83abda4c7293687421e47b563f2073f921f465fb1a3fbe8628b31050 "$(BINARY)" | sha256sum -c -
	mkdir "$(RUN)"
	cd "$(RUN)"
	export TMPDIR="$(RUN)" LC_ALL=C EMU_PROGRESS_EVERY_CYCLES=100 EMU_RUNTIME_PROFILE=0 EMU_PHASE_TIMING=0
	# The outer watchdog covers perf and its workload process group. The inner
	# watchdog stops counters with time left for perf record to flush its data.
	timeout --signal=KILL 120s perf record -F 99 -e cycles:u -D 74000-104000 \
	    --no-buildid-cache -o perf.data -- \
	    perf stat -I 1000 -x ';' -o perf-stat.csv -D 74000 \
	    -e cycles:u,instructions:u,branches:u,branch-misses:u,stalled-cycles-frontend:u,de_no_dispatch_per_slot.no_ops_from_frontend:u -- \
	    timeout --foreground --signal=TERM --kill-after=2s 107s taskset -c 2 stdbuf -oL -eL \
	    "$(BINARY)" -i "$(READY)/coremark-2-iteration.bin" \
	    --diff "$(READY)/riscv64-nemu-interpreter-so" -b 0 -e 50001 -C 50000 --dump-commit-trace \
	    > emu.log 2> perf-record.log

SHELL := /bin/bash
.SHELLFLAGS := -eu -o pipefail -c
HERE := $(abspath $(dir $(lastword $(MAKEFILE_LIST))))
ROOT := $(abspath $(HERE)/../..)
F62 := $(ROOT)/ptmp/firrtl-ingest/F62
F63 := $(ROOT)/ptmp/firrtl-ingest/F63
V := $(F62)/rounds/V146src-pgo
G := $(F62)/deps/rounds/R00S/gsim
PY := $(ROOT)/.venv/bin/python
BASE = $(MAKE) --no-print-directory -C $(ROOT) -f scripts/f62/Makefile
export DRAMSIM3_HOME := $(F62)/DRAMsim3
export TMPDIR := $(F63)/tmp
export PERF_BUILDID_DIR := $(F63)/perf-cache
export PYTHONDONTWRITEBYTECODE := 1
export LC_ALL := C
unexport F62_X3D_GSIM_BINARY F62_X3D_GSIM_PROFILE
LABEL ?= R00
DIAG ?= D24a
SIDE ?= grhsim
CAPTURE := $(F63)/$(DIAG)/$(SIDE)
MODEL := $(F63)/source/grhsim

.PHONY: inputs baseline report source check-source record worker verify-record
inputs:
	@mkdir -p $(TMPDIR) $(PERF_BUILDID_DIR) $(F63)/logs
	@sha256sum --quiet --strict -c $(F62)/inputs.sha256 $(V)/tools.sha256 {$(V)/grhsim,$(G)}/{use/binary,pgo/profile}.sha256
	@echo 'ab3a5e2f5589fca94c438e8f57250cb4c1379794be52dfdee25c57065bf02de1  $(F62)/inputs.sha256' | sha256sum -c -
	@echo '9ac48e09346399e6264a0a3937187079cf3109590abde4d70a1ac4b8458ee416  $(V)/grhsim/model.sha256' | sha256sum -c -
	@test "$$(git -C $(F62)/XiangShan rev-parse HEAD)" = b0ff794eeb27bc6131fef1f634cc60a9c36cc0f2
	@test "$$(git -C $(F62)/gsim rev-parse HEAD)" = 4ffac7663488600c5f73519a2a9414b8b8e1091c
	@test "$$(git -C $(F62)/XiangShan/difftest rev-parse HEAD)" = e84e4f900ad280f76fc49c38bd98a350de168621
	@test "$$(git -C $(F62)/XiangShan/ready-to-run rev-parse HEAD)" = 05f8ea688bfae924d1189edd8aaec05b5e2f5ab8
	@test "$$(git -C $(F62)/DRAMsim3 rev-parse HEAD)" = 1d2a9bf6da8e050d975ef2669c42faa93943f489
	@echo '659b29d8311cf1b6eff7ff9991dd0d1d77287737ecbfba6461d5f0946628dada  $(V)/grhsim/use/gsim-compile/emu' | sha256sum -c -
	@echo '0453ae57e57c509a8d90102c858539d2ad7b2b9ec55a2efbe2c7c0a63daad7a6  $(V)/grhsim/pgo/default.profdata' | sha256sum -c -

baseline: inputs
	+$(BASE) x3d-pairs ROUND=V146src-pgo X3D_ROOT=$(F63)/$(LABEL)
report: inputs
	+$(BASE) x3d-report ROUND=V146src-pgo X3D_ROOT=$(F63)/$(LABEL)

# Restore the exact generated lines referenced by the frozen PGO binary.
source: inputs
	+cd $(ROOT) && source $(F62)/iteration-8/tmp/project-env.sh && source .venv/bin/activate && \
		$(BASE) grh-gen RUN=$(F63)/source TOOLS=$(F62)/iteration-8/build \
		LOWER_THREADS=4 GEN_ALLOCATOR=/lib/x86_64-linux-gnu/libjemalloc.so.2 \
		GEN_EXTRA='GRHSIM_EMIT_GSIM_BYTE_NODE_BUDGET=65536 GRHSIM_EMIT_GSIM_BYTE_BATCH_BUDGET=262144 GRHSIM_EMIT_MAX_FUNCTION_OPS=128 GRHSIM_PARTITION_SEGMENT_MAX_OPS=3840 GRHSIM_EVENT_PARTITION_CAPACITY=16'
	+$(MAKE) --no-print-directory -f $(HERE)/Makefile check-source
check-source:
	@cmp $(V)/tools.sha256 $(F63)/source/tools.sha256
	@cmp $(V)/sources.json $(F63)/source/sources.json
	@cmp $(V)/grhsim/model.sha256 $(MODEL)/model.sha256
	@cd $(MODEL)/model && sha256sum --quiet -c ../model.sha256

# Keep the standard five-counter timing runs isolated. For this diagnostic
# reserve three PMU slots for sampling and two for non-multiplexed totals.
record: inputs
	@taskset -c 2 numactl --membind=0 setarch x86_64 -R $(PY) -S -u $(HERE)/capture.py \
		record $(CAPTURE) $(V)/grhsim $(G) $(MAKE) --no-print-directory -f $(HERE)/Makefile worker
verify-record:
	@$(PY) -S $(HERE)/capture.py verify $(CAPTURE) $(V)/grhsim $(G)
ifeq ($(CPU),2)
RECORDER = taskset -c 10 perf record -o $(RUN)/perf.data \
	-e cycles/period=1000003/u -e instructions/period=1000003/u -e branch-misses/period=20011/u \
	-- taskset -c 2
endif
worker:
	@test -n "$(RUN)" -a -n "$(X3D_BARRIER)" -a -n "$(CPU)"
	@mkdir -p $(RUN)
	+$(RECORDER) $(BASE) run TRAIN_SLP=0 EVENTS=cycles:u,instructions:u,task-clock,duration_time

.PHONY: decode summary lines
decode: verify-record
	@cd $(CAPTURE) && pid=$$(jq -er .pid capture.json) && \
		perf script -i cpu2/perf.data --pid $$pid --show-mmap-events --show-lost-events -F ip 2>map.log | \
			awk '/PERF_RECORD_MMAP2.*gsim-compile\/emu|PERF_RECORD_LOST/' > mappings.txt && \
		perf script -i cpu2/perf.data --pid $$pid -F pid,period,event,ip,sym,dso 2>script.log | gzip -1 > samples.gz && \
		perf report --stdio --no-children -n --percent-limit 100 --sort symbol -i cpu2/perf.data > report.txt 2>report.log && \
		sha256sum cpu2/perf.data samples.gz > data.sha256
summary: verify-record
	@cd $(CAPTURE) && sha256sum --quiet -c data.sha256
	@$(PY) -S $(HERE)/samples.py $(CAPTURE)
lines: check-source
	+$(MAKE) --no-print-directory -f $(HERE)/Makefile verify-record SIDE=grhsim
	@cd $(F63)/$(DIAG)/grhsim && sha256sum --quiet -c data.sha256
	@$(PY) -S $(HERE)/samples.py $(F63)/$(DIAG)/grhsim $(MODEL)/model

# Sideband source coverage, never passed to profile-use or an F62 score.
PROBE := $(F63)/D25/probe
COVER ?= full
OBS := $(F63)/D25/$(COVER)
LLVM ?= $(dir $(shell command -v clang++))
export CPLUS_INCLUDE_PATH := $(F62)/deps/apt-prefix/usr/include$(if $(CPLUS_INCLUDE_PATH),:$(CPLUS_INCLUDE_PATH))
.PHONY: cover-build cover-run cover-worker cover-export cover-verify cover-trace
cover-build: inputs check-source
	@test ! -e "$(PROBE)/use"
	+$(BASE) compile PHASE=fast SIDE=grhsim OUT=$(PROBE) STAGE=$(PROBE)/use \
		GRH_SOURCE=$(MODEL)/model PGO='-fprofile-instr-generate -fcoverage-mapping -fno-slp-vectorize'
	@cd $(PROBE)/use/model && sha256sum --quiet -c $(MODEL)/model.sha256

cover-run: inputs
	@taskset -c 2 numactl --membind=0 setarch x86_64 -R $(PY) -S -u $(HERE)/coverage_run.py \
		$(OBS) $(PROBE) $(MAKE) --no-print-directory -f $(HERE)/Makefile cover-worker

XS := $(F62)/XiangShan
WORKER_DIR := $(RUN)/measure/full-grhsim
cover-worker:
	@test -n "$(RUN)" -a -n "$(X3D_BARRIER)" -a -n "$(CPU)"
	@mkdir -p $(WORKER_DIR)
	@sha256sum --quiet --strict -c $(F62)/inputs.sha256 $(OUT)/use/binary.sha256
	@cd $(WORKER_DIR) && cp $(F62)/inputs.sha256 $(OUT)/use/binary.sha256 . && echo $(CPU) > cpu && \
		exec 9>$(F62)/cpu$(CPU).lock && flock -n 9 && touch ready && flock -s $(X3D_BARRIER) true && \
		test -e $(X3D_BARRIER).go && cp /proc/stat before && \
		LLVM_PROFILE_FILE=$(WORKER_DIR)/coverage.profraw perf stat -x, -o stat.csv \
			-e cycles:u,instructions:u,task-clock,duration_time /usr/bin/time -v -o time.txt \
			$(OUT)/use/gsim-compile/emu -i $(XS)/ready-to-run/coremark-2-iteration.bin \
			--diff $(XS)/ready-to-run/riscv64-nemu-interpreter-so --dramsim3-ini $(DRAMSIM3_HOME)/configs/XiangShan.ini \
			-b 0 -e 0 --dramsim3-outdir $(WORKER_DIR) >emu.log 2>&1 && cp /proc/stat after

cover-verify:
	@sha256sum --quiet --strict -c $(PROBE)/use/binary.sha256
	@cd $(PROBE)/use/model && sha256sum --quiet --strict -c $(MODEL)/model.sha256
	@$(PY) -S $(HERE)/coverage_run.py $(OBS) $(PROBE)
TRACE := $(OBS)/trace
cover-trace: cover-verify
	@sha256sum --quiet --strict -c $(F62)/inputs.sha256 $(PROBE)/use/binary.sha256
	@mkdir $(TRACE)
	@cd $(TRACE) && LLVM_PROFILE_FILE=$(TRACE)/trace.profraw flock $(F62)/cpu2.lock \
		taskset -c 2 numactl --membind=0 setarch x86_64 -R $(PROBE)/use/gsim-compile/emu \
		-i $(XS)/ready-to-run/coremark-2-iteration.bin --diff $(XS)/ready-to-run/riscv64-nemu-interpreter-so \
		--dramsim3-ini $(DRAMSIM3_HOME)/configs/XiangShan.ini -b 0 -e 1000000000 \
		--dump-commit-trace --dramsim3-outdir $(TRACE) >emu.log 2>&1
	@rg 'HIT GOOD TRAP' $(TRACE)/emu.log
	@$(PY) -S $(ROOT)/scripts/f62/trace.py $(TRACE) $(V)/trace/grhsim
cover-export: cover-verify
	@cd $(OBS) && $(LLVM)/llvm-profdata merge cpu2/measure/full-grhsim/coverage.profraw -o counts.profdata
	@cd $(OBS) && $(LLVM)/llvm-cov export -format=lcov -instr-profile=counts.profdata \
		image/use/gsim-compile/emu -ignore-filename-regex='(/usr/|\.hpp$$|\.h$$)' | gzip -1 > counts.lcov.gz
	@cd $(OBS) && sha256sum counts.profdata counts.lcov.gz > counts.sha256

.PHONY: cover-summary cover-compare check audit
MODEL_RECORDS = awk '/^SF:/{model=($$0 ~ /\/model\/grhsim_SimTop.*\.cpp$$/); files+=model} model; END{if (!files) exit 1}'
cover-compare: cover-verify
	@cd $(OBS); sha256sum --quiet -c counts.sha256; \
		gzip -dc counts.lcov.gz | $(MODEL_RECORDS) | sha256sum > model.sha256; \
		cpus=$$(jq -er '.profiles | to_entries | unique_by(.value) | .[].key' coverage.json); \
		for cpu in $$cpus; do \
			$(LLVM)/llvm-profdata merge cpu$$cpu/measure/full-grhsim/coverage.profraw -o cpu$$cpu/profile.profdata; \
			$(LLVM)/llvm-profdata merge -text cpu$$cpu/measure/full-grhsim/coverage.profraw -o cpu$$cpu/profile.txt; \
			$(LLVM)/llvm-cov export -format=lcov -instr-profile=cpu$$cpu/profile.profdata image/use/gsim-compile/emu \
				-ignore-filename-regex='(/usr/|\.hpp$$|\.h$$)' | $(MODEL_RECORDS) | sha256sum > cpu$$cpu/model.sha256; \
			cmp model.sha256 cpu$$cpu/model.sha256; \
		done; cat model.sha256
cover-summary: cover-verify check-source
	@cd $(OBS) && sha256sum --quiet -c counts.sha256
	@$(PY) -S $(HERE)/coverage.py $(OBS) $(MODEL)/model $(F63)/$(DIAG)/grhsim
	@cat $(OBS)/{density,guards,writes}.tsv
check:
	@mkdir -p $(TMPDIR)
	@$(PY) -S $(HERE)/test_diagnostics.py
	+$(BASE) check

# Replay the archived runs. No generation, training or timed executions.
audit: report check
	+$(MAKE) --no-print-directory -f $(V)/eight-core/Makefile check-inputs trace-compare
	+$(MAKE) --no-print-directory -f $(HERE)/Makefile summary SIDE=gsim
	+$(MAKE) --no-print-directory -f $(HERE)/Makefile lines SIDE=grhsim
	+$(MAKE) --no-print-directory -f $(HERE)/Makefile cover-compare cover-summary
	@cmp $(TRACE)/trace.json $(V)/trace/grhsim/trace.json
	@PYTHONPATH=$(ROOT)/scripts/f62 $(PY) -S -c 'from pathlib import Path; import json, trace; d = Path("$(TRACE)"); assert trace.trace(d / "emu.log") == json.loads((d / "trace.json").read_text())'

include $(HERE)/d26.mk
include $(HERE)/d27.mk
include $(HERE)/d28.mk
include $(HERE)/prereq.mk

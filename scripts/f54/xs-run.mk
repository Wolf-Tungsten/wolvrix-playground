SHELL := /bin/bash
GRHSIM_RUN_SCRIPTS := $(abspath $(dir $(lastword $(MAKEFILE_LIST))))
GRHSIM_XS_RUN_REPO_ROOT := $(abspath $(GRHSIM_RUN_SCRIPTS)/../..)
GRHSIM_ARCHIVE := $(GRHSIM_XS_RUN_REPO_ROOT)/ptmp/firrtl-ingest
GRHSIM_XS_ROUND ?= $(GRHSIM_ARCHIVE)/F54/rounds/R06
GRHSIM_XIANGSHAN_BENCH_BUILD_DIR ?= $(GRHSIM_XS_ROUND)/generation
GRHSIM_XS_RUN_DIR ?= $(GRHSIM_XS_ROUND)/run
GRHSIM_XS_TIMEOUT ?= 300s
GRHSIM_XIANGSHAN_BENCH_PROGRESS_CYCLES ?= 100
PYTHON ?= $(GRHSIM_XS_RUN_REPO_ROOT)/.venv/bin/python
GRHSIM_XIANGSHAN_BENCH_CPU ?= $(shell "$(PYTHON)" "$(GRHSIM_XS_RUN_REPO_ROOT)/scripts/f49/machine.py" --measurement-cpu)
GRHSIM_F49 := $(GRHSIM_ARCHIVE)/F49
GRHSIM_F53_FRONTIER := $(GRHSIM_ARCHIVE)/F53/frontier.json
GRHSIM_F49_REFERENCE := $(GRHSIM_F49)/reference/complete
GRHSIM_RUN_LOG := xs_grhsim_f49-r00a.log
GRHSIM_TRACE_LOG ?= $(GRHSIM_XS_RUN_DIR)/candidate/$(GRHSIM_RUN_LOG)
GRHSIM_FROZEN_RUNTIME := $(GRHSIM_F49)/$(shell jq -er '.runtime_inputs' "$(GRHSIM_F49)/identity.json")
GRHSIM_FROZEN_EMU := $(shell jq -er '.current.path' "$(GRHSIM_F53_FRONTIER)")
GRHSIM_FROZEN_EMU_SHA := $(shell jq -er '.current.sha256' "$(GRHSIM_F53_FRONTIER)")
GRHSIM_TRACE := PYTHONPATH="$(GRHSIM_XS_RUN_REPO_ROOT)/scripts/f47" "$(PYTHON)" "$(GRHSIM_RUN_SCRIPTS)/xs_trace.py"

export LC_ALL := C
export PYTHONDONTWRITEBYTECODE := 1
export WOLF_ENV_SOURCED := 1
.DEFAULT_GOAL := run-check
.NOTPARALLEL:
.PHONY: run-check run-candidate run-frontier run-evidence static-count

run-check:
	@case "$$(realpath -m -- "$(GRHSIM_XS_RUN_DIR)")" in "$(GRHSIM_XS_ROUND)/"*) ;; \
	    *) echo "GRHSIM_XS_RUN_DIR must be inside $(GRHSIM_XS_ROUND)" >&2; exit 2 ;; esac
	@case "$$(realpath -m -- "$(GRHSIM_XIANGSHAN_BENCH_BUILD_DIR)")" in "$(GRHSIM_XS_ROUND)/"*) ;; \
	    *) echo "GRHSIM_XIANGSHAN_BENCH_BUILD_DIR must be inside $(GRHSIM_XS_ROUND)" >&2; exit 2 ;; esac
	@test -x "$(GRHSIM_FROZEN_EMU)"
	@cd "$(GRHSIM_XS_RUN_REPO_ROOT)" && sha256sum -c "$(GRHSIM_FROZEN_RUNTIME)"
	@cd "$(GRHSIM_F49_REFERENCE)" && sha256sum -c SHA256SUMS
	@printf '%s  %s\n' "$(GRHSIM_FROZEN_EMU_SHA)" "$(GRHSIM_FROZEN_EMU)" | sha256sum -c -
	@taskset -c "$(GRHSIM_XIANGSHAN_BENCH_CPU)" true

# Keep the working directories and logs local even when launching the frozen ELF.
run-candidate: GRHSIM_RUN_BUILD = $(abspath $(GRHSIM_XIANGSHAN_BENCH_BUILD_DIR))
run-frontier: GRHSIM_RUN_BUILD = $(abspath $(GRHSIM_XS_RUN_DIR))/frontier
run-candidate: GRHSIM_SIDE = candidate
run-frontier: GRHSIM_SIDE = frontier
run-candidate run-frontier: GRHSIM_SIDE_DIR = $(abspath $(GRHSIM_XS_RUN_DIR))/$(GRHSIM_SIDE)
run-candidate run-frontier: run-check
	@mkdir -p "$(abspath $(GRHSIM_XS_RUN_DIR))"
	@mkdir "$(GRHSIM_SIDE_DIR)"
	@if [ "$(GRHSIM_SIDE)" = frontier ]; then \
	    mkdir "$(GRHSIM_SIDE_DIR)/emu" && ln -s "$(GRHSIM_FROZEN_EMU)" "$(GRHSIM_SIDE_DIR)/emu/emu"; \
	fi
	@test -x "$(GRHSIM_RUN_BUILD)/emu/emu"
	@sha256sum "$(GRHSIM_RUN_BUILD)/emu/emu" > "$(GRHSIM_SIDE_DIR)/binary.sha256"
	+@status=0; \
	TMPDIR="$(GRHSIM_SIDE_DIR)" EMU_RUNTIME_PROFILE=0 EMU_PHASE_TIMING=0 flock "$(GRHSIM_XS_ROUND)/simulation.lock" \
	    $(MAKE) --no-print-directory -C "$(GRHSIM_XS_RUN_REPO_ROOT)" run_xs_firrtl_grhsim_emu \
	    XS_RTL_BUILD="$(GRHSIM_F49)/inputs/rtl-build" XS_FIRRTL_BUILD="$(GRHSIM_RUN_BUILD)" \
	    XS_LOG_DIR="$(GRHSIM_SIDE_DIR)" XS_WAVEFORM_DIR="$(GRHSIM_SIDE_DIR)" RUN_ID=f49-r00a \
	    XS_SIM_MAX_CYCLE=50000 XS_EMU_CPU="$(GRHSIM_XIANGSHAN_BENCH_CPU)" XS_NUM_CORES=1 XS_EMU_THREADS=0 EMU_THREADS=0 \
	    XS_EMU_DIFF_ARGS="--diff $(GRHSIM_XS_RUN_REPO_ROOT)/testcase/xiangshan/ready-to-run/riscv64-nemu-interpreter-so" \
	    XS_EMU_PREFIX="/usr/bin/time -v -o $(GRHSIM_SIDE_DIR)/simulation.time timeout --signal=KILL $(GRHSIM_XS_TIMEOUT) $(PYTHON) $(GRHSIM_RUN_SCRIPTS)/xs_guard.py --evidence $(GRHSIM_SIDE_DIR)/speed.json -- taskset -c $(GRHSIM_XIANGSHAN_BENCH_CPU) stdbuf -oL -eL" \
	    XS_LOG_BEGIN=0 XS_LOG_END=50001 XS_COMMIT_TRACE=1 XS_RAM_TRACE=0 \
	    XS_WAVEFORM=0 XS_WAVEFORM_PATH= XS_PROGRESS_EVERY_CYCLES=$(GRHSIM_XIANGSHAN_BENCH_PROGRESS_CYCLES) \
	    PGO_WORKLOAD= PGO_CFLAGS= PGO_LDFLAGS= PGO_BOLT=0 \
	    > "$(GRHSIM_SIDE_DIR)/simulation.make.log" 2>&1 || status=$$?; \
	printf '%s\n' "$$status" > "$(GRHSIM_SIDE_DIR)/make-exit-status"; \
	$(GRHSIM_TRACE) "$(GRHSIM_SIDE_DIR)/$(GRHSIM_RUN_LOG)" "$(GRHSIM_F49_REFERENCE)/coremark-50k.json" \
	    > "$(GRHSIM_SIDE_DIR)/milestones.json"; \
	if [ "$$status" -ne 0 ]; then exit "$$status"; fi; \
	$(MAKE) --no-print-directory -f "$(GRHSIM_XS_RUN_REPO_ROOT)/scripts/f49/Makefile" complete-compare \
	    F49_COMPLETE_LOG="$(GRHSIM_SIDE_DIR)" F49_REFERENCE="$(GRHSIM_F49_REFERENCE)" PYTHON="$(PYTHON)" \
	    > "$(GRHSIM_SIDE_DIR)/comparison.log" 2>&1 || exit $$?; \
	exit "$$status"

# This can read a growing candidate log. The full verifier runs after the emulator exits.
run-evidence:
	@$(GRHSIM_TRACE) "$(GRHSIM_TRACE_LOG)" "$(GRHSIM_F49_REFERENCE)/coremark-50k.json"

static-count: run-check
	@test -x "$(GRHSIM_XIANGSHAN_BENCH_BUILD_DIR)/emu/emu"
	@mkdir -p "$(GRHSIM_XS_RUN_DIR)"
	@PYTHONPATH="$(GRHSIM_XS_RUN_REPO_ROOT)/scripts/f53" "$(PYTHON)" -c \
	    'from pathlib import Path; import sys; from static_count import count_elf, publish; publish(Path(sys.argv[2]), count_elf(Path(sys.argv[1])))' \
	    "$(GRHSIM_XIANGSHAN_BENCH_BUILD_DIR)/emu/emu" "$(GRHSIM_XS_RUN_DIR)/static-count.json"

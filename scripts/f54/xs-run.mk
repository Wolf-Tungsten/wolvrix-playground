SHELL := /bin/bash
F54_RUN_SCRIPTS := $(abspath $(dir $(lastword $(MAKEFILE_LIST))))
F54_ROOT := $(abspath $(F54_RUN_SCRIPTS)/../..)
F54_ARCHIVE := $(F54_ROOT)/ptmp/firrtl-ingest
F54_XS_ROUND ?= $(F54_ARCHIVE)/F54/rounds/R06
F54_XS_BUILD ?= $(F54_XS_ROUND)/generation
F54_XS_RUN_DIR ?= $(F54_XS_ROUND)/run
F54_XS_TIMEOUT ?= 300s
F54_XS_PROGRESS ?= 100
PYTHON ?= $(F54_ROOT)/.venv/bin/python
F54_XS_CPU ?= $(shell "$(PYTHON)" "$(F54_ROOT)/scripts/f49/machine.py" --measurement-cpu)
F54_F49 := $(F54_ARCHIVE)/F49
F54_F53_FRONTIER := $(F54_ARCHIVE)/F53/frontier.json
F54_F49_REFERENCE := $(F54_F49)/reference/complete
F54_RUN_LOG := xs_grhsim_f49-r00a.log
F54_TRACE_LOG ?= $(F54_XS_RUN_DIR)/candidate/$(F54_RUN_LOG)
F54_FROZEN_RUNTIME := $(F54_F49)/$(shell jq -er '.runtime_inputs' "$(F54_F49)/identity.json")
F54_FROZEN_EMU := $(shell jq -er '.current.path' "$(F54_F53_FRONTIER)")
F54_FROZEN_EMU_SHA := $(shell jq -er '.current.sha256' "$(F54_F53_FRONTIER)")
F54_TRACE := PYTHONPATH="$(F54_ROOT)/scripts/f47" "$(PYTHON)" "$(F54_RUN_SCRIPTS)/xs_trace.py"

export LC_ALL := C
export PYTHONDONTWRITEBYTECODE := 1
export WOLF_ENV_SOURCED := 1
.DEFAULT_GOAL := run-check
.NOTPARALLEL:
.PHONY: run-check run-candidate run-frontier run-evidence static-count

run-check:
	@case "$$(realpath -m -- "$(F54_XS_RUN_DIR)")" in "$(F54_XS_ROUND)/"*) ;; \
	    *) echo "F54_XS_RUN_DIR must be inside $(F54_XS_ROUND)" >&2; exit 2 ;; esac
	@case "$$(realpath -m -- "$(F54_XS_BUILD)")" in "$(F54_XS_ROUND)/"*) ;; \
	    *) echo "F54_XS_BUILD must be inside $(F54_XS_ROUND)" >&2; exit 2 ;; esac
	@test -x "$(F54_FROZEN_EMU)"
	@cd "$(F54_ROOT)" && sha256sum -c "$(F54_FROZEN_RUNTIME)"
	@cd "$(F54_F49_REFERENCE)" && sha256sum -c SHA256SUMS
	@printf '%s  %s\n' "$(F54_FROZEN_EMU_SHA)" "$(F54_FROZEN_EMU)" | sha256sum -c -
	@taskset -c "$(F54_XS_CPU)" true

# Keep the working directories and logs local even when launching the frozen ELF.
run-candidate: F54_RUN_BUILD = $(abspath $(F54_XS_BUILD))
run-frontier: F54_RUN_BUILD = $(abspath $(F54_XS_RUN_DIR))/frontier
run-candidate: F54_SIDE = candidate
run-frontier: F54_SIDE = frontier
run-candidate run-frontier: F54_SIDE_DIR = $(abspath $(F54_XS_RUN_DIR))/$(F54_SIDE)
run-candidate run-frontier: run-check
	@mkdir -p "$(abspath $(F54_XS_RUN_DIR))"
	@mkdir "$(F54_SIDE_DIR)"
	@if [ "$(F54_SIDE)" = frontier ]; then \
	    mkdir "$(F54_SIDE_DIR)/emu" && ln -s "$(F54_FROZEN_EMU)" "$(F54_SIDE_DIR)/emu/emu"; \
	fi
	@test -x "$(F54_RUN_BUILD)/emu/emu"
	@sha256sum "$(F54_RUN_BUILD)/emu/emu" > "$(F54_SIDE_DIR)/binary.sha256"
	+@status=0; \
	TMPDIR="$(F54_SIDE_DIR)" EMU_RUNTIME_PROFILE=0 EMU_PHASE_TIMING=0 flock "$(F54_XS_ROUND)/simulation.lock" \
	    $(MAKE) --no-print-directory -C "$(F54_ROOT)" run_xs_firrtl_grhsim_emu \
	    XS_RTL_BUILD="$(F54_F49)/inputs/rtl-build" XS_FIRRTL_BUILD="$(F54_RUN_BUILD)" \
	    XS_LOG_DIR="$(F54_SIDE_DIR)" XS_WAVEFORM_DIR="$(F54_SIDE_DIR)" RUN_ID=f49-r00a \
	    XS_SIM_MAX_CYCLE=50000 XS_EMU_CPU="$(F54_XS_CPU)" XS_NUM_CORES=1 XS_EMU_THREADS=0 EMU_THREADS=0 \
	    XS_EMU_DIFF_ARGS="--diff $(F54_ROOT)/testcase/xiangshan/ready-to-run/riscv64-nemu-interpreter-so" \
	    XS_EMU_PREFIX="/usr/bin/time -v -o $(F54_SIDE_DIR)/simulation.time timeout --signal=KILL $(F54_XS_TIMEOUT) $(PYTHON) $(F54_RUN_SCRIPTS)/xs_guard.py --evidence $(F54_SIDE_DIR)/speed.json -- taskset -c $(F54_XS_CPU) stdbuf -oL -eL" \
	    XS_LOG_BEGIN=0 XS_LOG_END=50001 XS_COMMIT_TRACE=1 XS_RAM_TRACE=0 \
	    XS_WAVEFORM=0 XS_WAVEFORM_PATH= XS_PROGRESS_EVERY_CYCLES=$(F54_XS_PROGRESS) \
	    PGO_WORKLOAD= PGO_CFLAGS= PGO_LDFLAGS= PGO_BOLT=0 \
	    > "$(F54_SIDE_DIR)/simulation.make.log" 2>&1 || status=$$?; \
	printf '%s\n' "$$status" > "$(F54_SIDE_DIR)/make-exit-status"; \
	$(F54_TRACE) "$(F54_SIDE_DIR)/$(F54_RUN_LOG)" "$(F54_F49_REFERENCE)/coremark-50k.json" \
	    > "$(F54_SIDE_DIR)/milestones.json"; \
	if [ "$$status" -ne 0 ]; then exit "$$status"; fi; \
	$(MAKE) --no-print-directory -f "$(F54_ROOT)/scripts/f49/Makefile" complete-compare \
	    F49_COMPLETE_LOG="$(F54_SIDE_DIR)" F49_REFERENCE="$(F54_F49_REFERENCE)" PYTHON="$(PYTHON)" \
	    > "$(F54_SIDE_DIR)/comparison.log" 2>&1 || exit $$?; \
	exit "$$status"

# This can read a growing candidate log. The full verifier runs after the emulator exits.
run-evidence:
	@$(F54_TRACE) "$(F54_TRACE_LOG)" "$(F54_F49_REFERENCE)/coremark-50k.json"

static-count: run-check
	@test -x "$(F54_XS_BUILD)/emu/emu"
	@mkdir -p "$(F54_XS_RUN_DIR)"
	@PYTHONPATH="$(F54_ROOT)/scripts/f53" "$(PYTHON)" -c \
	    'from pathlib import Path; import sys; from static_count import count_elf, publish; publish(Path(sys.argv[2]), count_elf(Path(sys.argv[1])))' \
	    "$(F54_XS_BUILD)/emu/emu" "$(F54_XS_RUN_DIR)/static-count.json"

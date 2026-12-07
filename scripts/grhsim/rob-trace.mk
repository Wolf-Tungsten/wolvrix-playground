# Plain Verilator FST capture and replay packing for the standalone ROB.
SHELL := /bin/bash
REPO_ROOT ?= $(abspath $(dir $(lastword $(MAKEFILE_LIST)))/../..)
PYTHON ?= $(REPO_ROOT)/.venv/bin/python
ROB_ROOT ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F54/rob
ROB_WORK_LOCK ?= $(ROB_ROOT)/work.lock
ROB_TRACE_DIR := $(abspath $(ROB_ROOT))/trace
ROB_TRACE ?= $(ROB_TRACE_DIR)/rob-trace.bin
ROB_TRACE_CYCLES ?= 20000
ROB_TRACE_CAPTURE_SECONDS ?= 1800
ROB_TRACE_PACK_SECONDS ?= 120
ROB_TRACE_ROUND := $(REPO_ROOT)/ptmp/firrtl-ingest/F54/rounds/R48
ROB_TRACE_REF ?= $(REPO_ROOT)/build/xs/ref
ROB_TRACE_PLAIN_FIR ?= $(REPO_ROOT)/build/xs/rtl/rtl/SimTop.fir
ROB_TRACE_F49 := $(REPO_ROOT)/ptmp/firrtl-ingest/F49
ROB_TRACE_FROZEN_FIR := $(ROB_TRACE_F49)/inputs/SimTop.fir
ROB_TRACE_CAPTURE_ID := rob_coremark$(ROB_TRACE_CYCLES)
ROB_TRACE_CAPTURE_DIR := $(ROB_TRACE_DIR)/capture
ROB_TRACE_HISTORICAL := $(REPO_ROOT)/build/logs/xs/xs_ref_wave20k_ref_20260609
ROB_TRACE_FST ?= $(ROB_TRACE_HISTORICAL).fst
ROB_TRACE_REF_LOG ?= $(ROB_TRACE_HISTORICAL).log
ROB_TRACE_REF_BUILD_LOG ?= $(REPO_ROOT)/build/logs/xs/xs_ref_build_wave20k_ref_wavebuild_20260609.log
ROB_TRACE_GSIM_DIR ?= $(ROB_ROOT)/gsim/model
ROB_TRACE_LAYOUT ?= $(ROB_TRACE_DIR)/layout.json
ROB_TRACE_PAIRING ?= $(ROB_TRACE_DIR)/port_pairing.tsv
ROB_TRACE_FST_TOOL := $(ROB_TRACE_DIR)/fst-diff/fst_diff
ROB_TRACE_PACKER := $(ROB_TRACE_DIR)/pack_rob_fst
ROB_TRACE_LEGACY := $(REPO_ROOT)/testcase/xs-components
ROB_TRACE_CAP = env LC_ALL=C PYTHONDONTWRITEBYTECODE=1 TMPDIR="$(ROB_TRACE_DIR)/tmp" CCACHE_DISABLE=1 \
	"$(PYTHON)" -S "$(REPO_ROOT)/scripts/run_resource_capped.py"
ROB_TRACE_CAP16 = $(ROB_TRACE_CAP) --memory-max-bytes 17179869184
ROB_TAP_VARIANT ?= full
ROB_TAP_RESUME ?= 0
ROB_TAP_DIR = $(ROB_TRACE_DIR)/$(ROB_TAP_VARIANT)
ROB_TAP_RTL := $(ROB_TRACE_F49)/inputs/rtl-build/rtl
ROB_TAP_GEN := $(ROB_TRACE_F49)/inputs/generated-src/gsim
ROB_TAP_XS := $(REPO_ROOT)/testcase/xiangshan
ROB_TAP_SCRIPTS := $(ROB_TRACE_LEGACY)/scripts
ROB_TAP_BUILD_SECONDS = $(if $(filter 2,$(ROB_TAP_RESUME)),450,$(if $(filter 1,$(ROB_TAP_RESUME)),940,$(if $(filter full-hier-log-overlay,$(ROB_TAP_VARIANT)),990,$(if $(filter full-hier,$(ROB_TAP_VARIANT)),1060,1260))))
ROB_TAP_RUN_SECONDS := 480
ROB_TAP_TOTAL_SECONDS = $(if $(filter 2,$(ROB_TAP_RESUME)),960,$(if $(filter 1,$(ROB_TAP_RESUME)),1450,$(if $(filter full-hier-log-overlay,$(ROB_TAP_VARIANT)),1500,$(if $(filter full-hier,$(ROB_TAP_VARIANT)),1570,1800))))
ROB_TAP_JOBS ?= 8
ROB_TAP_HIER_FLAGS = $(if $(filter full-hier%,$(ROB_TAP_VARIANT)),--hierarchical -j 1)
ROB_TAP_HIER_VSRC = $(if $(ROB_TAP_HIER_FLAGS),$(REPO_ROOT)/scripts/grhsim/rob-tap-hier.vlt)
ROB_TAP_OVERLAY = $(if $(filter full-hier-log-overlay,$(ROB_TAP_VARIANT)),$(ROB_TAP_DIR)/SimTop.sv)
ROB_TAP_TOP = $(or $(ROB_TAP_OVERLAY),$(ROB_TAP_RTL)/SimTop.sv)
ROB_TAP_BUILD_ACTION = $(if $(filter 0,$(ROB_TAP_RESUME)),_rob_trace_tap_build,_rob_trace_tap_resume)
ROB_TAP_BUILD_LOG = $(if $(filter 2,$(ROB_TAP_RESUME)),finish-build,$(if $(filter 1,$(ROB_TAP_RESUME)),resume-build,build))

.PHONY: rob_trace_prepare rob_trace_pack rob_trace_capture rob_trace_tap_check rob_trace_full rob_trace_full_hier rob_trace_full_hier_log_overlay rob_trace_resume_hier_log_overlay rob_trace_finish_hier_log_overlay _rob_trace_full _rob_trace_tap_build _rob_trace_tap_resume _rob_trace_tap_capture
rob_trace_prepare:
	@mkdir -p "$(ROB_TRACE_DIR)/tmp" "$(dir $(ROB_WORK_LOCK))"
	@timeout --kill-after=5s 45s env PYTHONDONTWRITEBYTECODE=1 "$(PYTHON)" -S \
	    "$(REPO_ROOT)/scripts/grhsim/rob_trace_identity.py" "$(ROB_TRACE_PLAIN_FIR)" \
	    "$(ROB_TRACE_FROZEN_FIR)" "$(ROB_TRACE_F49)/identity.json" "$(ROB_TRACE_DIR)/identity.json"
	+@TMPDIR="$(ROB_TRACE_DIR)/tmp" timeout --kill-after=5s 90s $(MAKE) --no-print-directory \
	    -C "$(REPO_ROOT)/tools/fst_tools/fst_diff" all BUILD_DIR="$(dir $(ROB_TRACE_FST_TOOL))"
	+@TMPDIR="$(ROB_TRACE_DIR)/tmp" timeout --kill-after=5s 90s $(MAKE) --no-print-directory \
	    -C "$(ROB_TRACE_LEGACY)" -f rob.mk ROB_TRACE_DIR="$(ROB_TRACE_DIR)" "$(ROB_TRACE_PACKER)"
	@flock -n "$(ROB_WORK_LOCK)" $(ROB_TRACE_CAP16) --runtime-max-seconds 90 \
	    --output "$(ROB_TRACE_DIR)/signals.resources.json" -- \
	    bash -c 'exec "$$@" > "$$ROB_FST_LIST"' bash \
	    "$(ROB_TRACE_FST_TOOL)" signals "$(ROB_TRACE_FST)" --filter '.rob.'
rob_trace_prepare: export ROB_FST_LIST = $(ROB_TRACE_DIR)/plain_rob_signals.tsv

rob_trace_pack: rob_trace_prepare
	@flock -n "$(ROB_WORK_LOCK)" $(ROB_TRACE_CAP16) --runtime-max-seconds 60 \
	    --output "$(ROB_TRACE_DIR)/map.resources.json" -- \
	    "$(PYTHON)" -S "$(ROB_TRACE_LEGACY)/scripts/map_rob_fst.py" \
	    --signals "$(ROB_TRACE_DIR)/plain_rob_signals.tsv" --layout "$(ROB_TRACE_LAYOUT)" \
	    --pairing "$(ROB_TRACE_PAIRING)" --gsim-dir "$(ROB_TRACE_GSIM_DIR)" \
	    --mask "$(ROB_TRACE_DIR)/fst_output_mask.bin" --reference-log "$(ROB_TRACE_REF_LOG)" \
	    --cycles "$(ROB_TRACE_CYCLES)" --out "$(ROB_TRACE_DIR)/fst_plan.tsv" \
	    --audit "$(ROB_TRACE_DIR)/fst_mapping.json"
	@set -eu; read -r in_words out_words < "$(ROB_TRACE_DIR)/fst_plan.tsv"; \
	    used="$$(du -sB1 -c "$(ROB_ROOT)" "$(ROB_TRACE_ROUND)" | tail -1 | cut -f1)"; \
	    reserve=$$((24 + ($(ROB_TRACE_CYCLES) + 100) * 8 * (1 + in_words + out_words))); \
	    if (( used + reserve >= 30 * 1024 ** 3 )); then \
	        echo "ROB trace would exceed the round disk limit (used=$$used reserve=$$reserve bytes)" >&2; exit 1; \
	    fi
	@flock -n "$(ROB_WORK_LOCK)" $(ROB_TRACE_CAP16) --runtime-max-seconds "$(ROB_TRACE_PACK_SECONDS)" \
	    --output "$(ROB_TRACE_DIR)/pack.resources.json" -- \
	    "$(ROB_TRACE_PACKER)" "$(ROB_TRACE_FST)" "$(ROB_TRACE_DIR)/fst_plan.tsv" \
	    "$(abspath $(ROB_TRACE))" "$(ROB_TRACE_DIR)/capture_summary.json" \
	    "$(ROB_TRACE_CYCLES)" "$$(( $(ROB_TRACE_CYCLES) + 100 ))"
	@timeout --kill-after=5s 90s sha256sum "$(ROB_TRACE_LAYOUT)" "$(ROB_TRACE)" \
	    "$(ROB_TRACE_DIR)/fst_output_mask.bin" > "$(ROB_TRACE_DIR)/replay.sha256"
	@timeout --kill-after=5s 90s sha256sum "$(ROB_TRACE_FST)" "$(ROB_TRACE_REF_LOG)" \
	    "$(ROB_TRACE_REF_BUILD_LOG)" "$(ROB_TRACE_DIR)/identity.json" \
	    "$(ROB_TRACE_DIR)/fst_mapping.json" "$(ROB_TRACE_DIR)/fst_plan.tsv" \
	    "$(ROB_TRACE_GSIM_DIR)"/Rob*.cpp "$(ROB_TRACE_LEGACY)/scripts/map_rob_fst.py" \
	    "$(ROB_TRACE_LEGACY)/scripts/pack_rob_fst.cpp" > "$(ROB_TRACE_DIR)/fst_sources.sha256"

# Override ROB_TRACE_FST and ROB_TRACE_REF_LOG with the resulting paths when packing.
rob_trace_capture:
	@test -x "$(ROB_TRACE_REF)/emu" || { echo 'Set ROB_TRACE_REF to a working plain Verilator FST build' >&2; exit 1; }
	@mkdir -p "$(ROB_TRACE_DIR)/tmp" "$(ROB_TRACE_CAPTURE_DIR)/reference" "$(dir $(ROB_WORK_LOCK))"
	@ln -sfn "$(abspath $(ROB_TRACE_REF))/emu" "$(ROB_TRACE_CAPTURE_DIR)/reference/emu"
	@timeout --kill-after=5s 90s sha256sum "$(ROB_TRACE_CAPTURE_DIR)/reference/emu" \
	    "$(REPO_ROOT)/testcase/xiangshan/ready-to-run/coremark-2-iteration.bin" \
	    "$(REPO_ROOT)/testcase/xiangshan/ready-to-run/riscv64-nemu-interpreter-so" \
	    > "$(ROB_TRACE_CAPTURE_DIR)/reference.sha256"
	+@flock -n "$(ROB_WORK_LOCK)" $(ROB_TRACE_CAP) --memory-max-bytes 34359738368 \
	    --runtime-max-seconds "$(ROB_TRACE_CAPTURE_SECONDS)" \
	    --output "$(ROB_TRACE_CAPTURE_DIR)/capture.resources.json" -- \
	    "$(MAKE)" --no-print-directory -C "$(REPO_ROOT)" run_xs_ref_emu \
	    XS_REF_BUILD="$(ROB_TRACE_CAPTURE_DIR)/reference" XS_LOG_DIR="$(ROB_TRACE_CAPTURE_DIR)" \
	    XS_WAVEFORM_DIR="$(ROB_TRACE_CAPTURE_DIR)" XS_SIM_MAX_CYCLE="$(ROB_TRACE_CYCLES)" \
	    XS_WAVEFORM=1 XS_WAVEFORM_FULL=1 XS_COMMIT_TRACE=1 XS_PROGRESS_EVERY_CYCLES=1000 \
	    XS_LOG_BEGIN=0 XS_LOG_END=-1 RUN_ID="$(ROB_TRACE_CAPTURE_ID)"

# F10 verified the Verilator generator's -O0 path with assertions enabled.
# Bind before Verilator optimizes the whole chip, then stream just the ROB ports.
rob_trace_tap_check:
	@mkdir -p "$(ROB_TAP_DIR)" "$(ROB_TRACE_DIR)/tmp"
	@timeout --kill-after=5s 30s env PYTHONDONTWRITEBYTECODE=1 "$(PYTHON)" -S \
	    "$(ROB_TAP_SCRIPTS)/gen_rob_tap.py" --sv "$(ROB_TAP_RTL)/Rob.sv" \
	    --out "$(ROB_TAP_DIR)/rob_tap.sv" --manifest "$(ROB_TAP_DIR)/tap_ports.json"
	@timeout --kill-after=5s 30s env PYTHONDONTWRITEBYTECODE=1 "$(PYTHON)" -S \
	    "$(ROB_TAP_SCRIPTS)/pack_rob_trace.py" --check-layout \
	    --manifest "$(ROB_TAP_DIR)/tap_ports.json" --layout "$(ROB_TRACE_LAYOUT)"
	$(if $(ROB_TAP_OVERLAY),@timeout --kill-after=5s 30s env PYTHONDONTWRITEBYTECODE=1 "$(PYTHON)" -S \
	    "$(REPO_ROOT)/scripts/grhsim/rob_tap_perf_overlay.py" "$(ROB_TAP_RTL)" \
	    "$(ROB_TAP_OVERLAY)" "$(ROB_TAP_DIR)/perf-overlay.json")

rob_trace_full_hier: private ROB_TAP_VARIANT = full-hier
rob_trace_full_hier_log_overlay: private ROB_TAP_VARIANT = full-hier-log-overlay
rob_trace_resume_hier_log_overlay: private ROB_TAP_VARIANT = full-hier-log-overlay
rob_trace_resume_hier_log_overlay: private ROB_TAP_RESUME = 1
rob_trace_finish_hier_log_overlay: private ROB_TAP_VARIANT = full-hier-log-overlay
rob_trace_finish_hier_log_overlay: private ROB_TAP_RESUME = 2
rob_trace_full rob_trace_full_hier rob_trace_full_hier_log_overlay rob_trace_resume_hier_log_overlay rob_trace_finish_hier_log_overlay:
	@mkdir -p "$(dir $(ROB_WORK_LOCK))"
	+@set -eu; flock -n --no-fork "$(ROB_WORK_LOCK)" timeout --kill-after=5s "$(ROB_TAP_TOTAL_SECONDS)s" \
	    $(MAKE) --no-print-directory -f "$(REPO_ROOT)/scripts/grhsim/rob-trace.mk" _rob_trace_full \
	    REPO_ROOT="$(REPO_ROOT)" PYTHON="$(PYTHON)" ROB_ROOT="$(ROB_ROOT)" \
	    ROB_TRACE_LAYOUT="$(ROB_TRACE_LAYOUT)" ROB_TRACE_CYCLES="$(ROB_TRACE_CYCLES)" \
	    ROB_TAP_VARIANT="$(ROB_TAP_VARIANT)" ROB_TAP_RESUME="$(ROB_TAP_RESUME)" & capture=$$!; \
	    trap 'kill "$$capture" 2>/dev/null || :; wait "$$capture" 2>/dev/null || :' EXIT; \
	    while kill -0 "$$capture" 2>/dev/null; do \
	        used="$$(du -sB1 -c "$(ROB_ROOT)" "$(ROB_TRACE_ROUND)" | tail -1 | cut -f1)"; \
	        if (( used >= 26 * 1024 ** 3 )); then \
	            echo "Stopping ROB capture at $$used bytes to keep the round below 30 GiB" >&2; exit 1; \
	        fi; \
	        sleep 2; \
	    done; \
	    wait "$$capture"; trap - EXIT

_rob_trace_full: $(if $(filter 0,$(ROB_TAP_RESUME)),rob_trace_tap_check)
	@test ! -e "$(ROB_TAP_DIR)/rob-trace.bin"
	+@$(ROB_TRACE_CAP16) --runtime-max-seconds "$(ROB_TAP_BUILD_SECONDS)" \
	    --output "$(ROB_TAP_DIR)/$(ROB_TAP_BUILD_LOG).resources.json" -- \
	    "$(MAKE)" -j1 --no-print-directory -f "$(REPO_ROOT)/scripts/grhsim/rob-trace.mk" $(ROB_TAP_BUILD_ACTION) \
	    REPO_ROOT="$(REPO_ROOT)" PYTHON="$(PYTHON)" ROB_ROOT="$(ROB_ROOT)" \
	    ROB_TAP_VARIANT="$(ROB_TAP_VARIANT)" ROB_TAP_RESUME="$(ROB_TAP_RESUME)" \
	    > "$(ROB_TAP_DIR)/$(ROB_TAP_BUILD_LOG).log" 2>&1
	@test -x "$(ROB_TAP_DIR)/emu/emu"
	+@$(ROB_TRACE_CAP) --memory-max-bytes 34359738368 \
	    --runtime-max-seconds "$(ROB_TAP_RUN_SECONDS)" --output "$(ROB_TAP_DIR)/capture.resources.json" -- \
	    "$(MAKE)" -j1 --no-print-directory -f "$(REPO_ROOT)/scripts/grhsim/rob-trace.mk" _rob_trace_tap_capture \
	    REPO_ROOT="$(REPO_ROOT)" PYTHON="$(PYTHON)" ROB_ROOT="$(ROB_ROOT)" \
	    ROB_TRACE_LAYOUT="$(ROB_TRACE_LAYOUT)" ROB_TRACE_CYCLES="$(ROB_TRACE_CYCLES)" ROB_TAP_VARIANT="$(ROB_TAP_VARIANT)" \
	    > "$(ROB_TAP_DIR)/capture.log" 2>&1
	@timeout --kill-after=5s 20s "$(PYTHON)" -S -c 'import json,struct,sys; n=json.load(open(sys.argv[1]))["out_words"]; open(sys.argv[2],"wb").write(struct.pack("<Q",1)*n)' \
	    "$(ROB_TRACE_LAYOUT)" "$(ROB_TAP_DIR)/fst_output_mask.bin"
	@timeout --kill-after=5s 20s sha256sum "$(ROB_TAP_DIR)/emu/emu" "$(ROB_TAP_DIR)/rob_tap.sv" $(ROB_TAP_HIER_VSRC) \
	    "$(ROB_TAP_TOP)" \
	    "$(ROB_TAP_RTL)/Rob.sv" "$(ROB_TRACE_FROZEN_FIR)" "$(ROB_TAP_GEN)/difftest-dpic.cpp" \
	    "$(ROB_TAP_XS)/ready-to-run/coremark-2-iteration.bin" "$(ROB_TAP_XS)/ready-to-run/riscv64-nemu-interpreter-so" \
	    "$(ROB_TAP_DIR)/xs_ref_rob_full.log" "$(ROB_TAP_DIR)/fst_output_mask.bin" \
	    "$(ROB_TRACE_LAYOUT)" "$(ROB_TAP_DIR)/capture_summary.json" \
	    > "$(ROB_TAP_DIR)/capture.sha256"
	@mv "$(ROB_TAP_DIR)/rob-trace.bin.partial" "$(ROB_TAP_DIR)/rob-trace.bin"

_rob_trace_tap_build:
	+@set -eu; vsrc="$$(find "$(ROB_TAP_XS)/difftest/src/test/vsrc/common" -type f \( -name '*.v' -o -name '*.sv' \) -printf '%p ' )"; \
	    $(MAKE) -j1 --no-print-directory -C "$(ROB_TAP_XS)/difftest" emu \
	    NOOP_HOME="$(ROB_TAP_XS)" BUILD_DIR="$(ROB_TAP_DIR)/emu" \
	    GEN_CSRC_DIR="$(ROB_TAP_GEN)" GEN_VSRC_DIR="$(ROB_TAP_GEN)" \
	    RTL_DIR="$(ROB_TAP_RTL)" SIM_TOP_V="$(ROB_TAP_TOP)" RTL_SUFFIX=sv \
	    NUM_CORES=1 EMU_THREADS=1 VM_BUILD_JOBS="$(ROB_TAP_JOBS)" EMU_RANDOMIZE=0 EMU_OPTIMIZE=-O0 \
	    WITH_CHISELDB=0 WITH_CONSTANTIN=0 WITH_DRAMSIM3=0 \
	    SIM_VFLAGS='+define+DIFFTEST --language 1800-2005 -Wno-fatal $(ROB_TAP_HIER_FLAGS)' \
	    SIM_VSRC="$(ROB_TAP_HIER_VSRC) $$vsrc $(ROB_TAP_DIR)/rob_tap.sv"

# Resume from the plan written before the combined planner/child exhausted its cgroup.
_rob_trace_tap_resume:
	@printf '%s  %s\n' "$$(jq -er '.overlay_sha256' "$(ROB_TAP_DIR)/perf-overlay.json")" "$(ROB_TAP_TOP)" | sha256sum -c -
ifeq ($(ROB_TAP_RESUME),2)
	@set -eu; generated="$(ROB_TAP_DIR)/emu/verilator-compile/VSimTop.mk"; \
	    sed -E -i.before-noop-home 's|-DNOOP_HOME=\\(/[^ ]+)\\ -I|-DNOOP_HOME=\\"\1\\" -I|' "$$generated"; \
	    rg -Fq -- '-DNOOP_HOME=\"$(ROB_TAP_XS)\" -I$(ROB_TAP_GEN)' "$$generated"
else
	+@$(MAKE) --no-print-directory -j1 -C "$(ROB_TAP_DIR)/emu/verilator-compile" \
	    -f VSimTop_hier.mk hier_verilation NOOP_HOME="$(ROB_TAP_XS)"
endif
	+@$(MAKE) --no-print-directory -j"$(ROB_TAP_JOBS)" -C "$(ROB_TAP_DIR)/emu/verilator-compile" \
	    -f VSimTop_hier.mk hier_build NOOP_HOME="$(ROB_TAP_XS)" VM_PARALLEL_BUILDS=1 OPT_FAST=-O3 OPT_SLOW=-O0
	@ln -sfn "$(ROB_TAP_DIR)/emu/verilator-compile/emu" "$(ROB_TAP_DIR)/emu/emu"

_rob_trace_tap_capture:
	+@set -eu; fifo="$(ROB_TAP_DIR)/emu/rob_trace.txt"; mkfifo "$$fifo"; \
	    "$(PYTHON)" -S "$(ROB_TAP_SCRIPTS)/pack_rob_trace.py" --in "$$fifo" \
	    --manifest "$(ROB_TAP_DIR)/tap_ports.json" --layout "$(ROB_TRACE_LAYOUT)" \
	    --out "$(ROB_TAP_DIR)/rob-trace.bin.partial" --summary "$(ROB_TAP_DIR)/capture_summary.json" \
	    --min-cycles "$(ROB_TRACE_CYCLES)" > "$(ROB_TAP_DIR)/pack.log" 2>&1 & packer=$$!; \
	    trap 'kill "$$packer" 2>/dev/null || :; rm -f -- "$$fifo"' EXIT; \
	    $(MAKE) --no-print-directory -C "$(REPO_ROOT)" run_xs_ref_emu WOLF_ENV_SOURCED=1 \
	    XS_REF_BUILD="$(ROB_TAP_DIR)/emu" XS_LOG_DIR="$(ROB_TAP_DIR)" \
	    XS_SIM_MAX_CYCLE="$(ROB_TRACE_CYCLES)" XS_WAVEFORM=0 XS_WAVEFORM_PATH= \
	    XS_COMMIT_TRACE=1 XS_PROGRESS_EVERY_CYCLES=1000 XS_LOG_BEGIN=0 XS_LOG_END=-1 RUN_ID=rob_full; \
	    rg -Fq "[CYCLE_LIMIT] cycles=$(ROB_TRACE_CYCLES) max_cycles=$(ROB_TRACE_CYCLES)" "$(ROB_TAP_DIR)/xs_ref_rob_full.log"; \
	    rg -Fq 'EXCEEDING CYCLE/INSTR LIMIT' "$(ROB_TAP_DIR)/xs_ref_rob_full.log"; \
	    wait "$$packer"; trap 'rm -f -- "$$fifo"' EXIT

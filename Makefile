SHELL := /bin/bash
REPO_ROOT := $(abspath $(dir $(lastword $(MAKEFILE_LIST))))

FST_ROI_DISCOVERY_GOALS := build_fst_roi_discovery test_fst_roi_discovery clean_fst_roi_discovery
GRHSIM32_P22D_GOALS := xs_wolf_grhsim_repcut_p22d_emu xs_grhsim_p22d build_xs_repcut_grhsim_p22d \
	xs_wolf_grhsim_repcut_p22d_perf_emu xs_grhsim_p22d_perf build_xs_repcut_grhsim_p22d_perf \
	xs_wolf_grhsim_repcut_p22d_build_only xs_grhsim_p22d_build \
	run_xs_wolf_grhsim_repcut_p22d_emu run_xs_grhsim_p22d run_xs_repcut_grhsim_p22d \
	run_xs_wolf_grhsim_repcut_p22d_perf_emu run_xs_grhsim_p22d_perf run_xs_repcut_grhsim_p22d_perf \
	xs_wolf_grhsim_repcut_p22d_plan grhsim32_p22d_plan \
	xs_wolf_grhsim_repcut_p22d_perf_plan grhsim32_p22d_perf_plan
GRHSIM32_WALLJ_GOALS := $(subst _p22d,_wallj,$(GRHSIM32_P22D_GOALS))
GRHSIM32_GOALS := xs_wolf_grhsim_repcut_emu xs_grhsim build_xs_repcut_grhsim \
	run_xs_wolf_grhsim_repcut_emu run_xs_repcut_grhsim \
	xs_wolf_grhsim_repcut_plan grhsim32_plan xs_wolf_grhsim_repcut_critical_path xs_grhsim_critical_path \
	xs_wolf_grhsim_repcut_perf_emu xs_grhsim_perf build_xs_repcut_grhsim_perf \
	run_xs_wolf_grhsim_repcut_perf_emu run_xs_repcut_grhsim_perf \
	xs_wolf_grhsim_repcut_perf_plan grhsim32_perf_plan \
	xs_wolf_grhsim_repcut_g2f_emu xs_grhsim_g2f build_xs_repcut_grhsim_g2f \
	xs_wolf_grhsim_repcut_g2f_perf_emu xs_grhsim_g2f_perf build_xs_repcut_grhsim_g2f_perf \
	xs_wolf_grhsim_repcut_g2f_build_only xs_grhsim_g2f_build \
	run_xs_wolf_grhsim_repcut_g2f_emu run_xs_grhsim_g2f run_xs_repcut_grhsim_g2f \
	run_xs_wolf_grhsim_repcut_g2f_perf_emu run_xs_grhsim_g2f_perf run_xs_repcut_grhsim_g2f_perf \
	xs_wolf_grhsim_repcut_g2f_plan grhsim32_g2f_plan \
	xs_wolf_grhsim_repcut_g2f_perf_plan grhsim32_g2f_perf_plan \
	xs_grhsim_route_i xs_grhsim_route_i_perf xs_grhsim_route_i_build \
	grhsim32_route_i_plan grhsim32_route_i_perf_plan \
	$(GRHSIM32_P22D_GOALS) $(GRHSIM32_WALLJ_GOALS)
ifneq ($(filter $(FST_ROI_DISCOVERY_GOALS) $(GRHSIM32_GOALS),$(MAKECMDGOALS)),)
SKIP_WOLF_ENV_CHECK := 1
endif

WOLVRIX_DIR ?= $(CURDIR)/wolvrix
PYTHON ?= python3
ifeq ($(origin CC), default)
CC := clang
endif
ifeq ($(origin CC), undefined)
CC := clang
endif
ifeq ($(origin CXX), default)
CXX := clang++
endif
ifeq ($(origin CXX), undefined)
CXX := clang++
endif
export CC
export CXX

# Check env.sh must exist and has been sourced
ENV_FILE := $(CURDIR)/env.sh
ifeq ($(SKIP_WOLF_ENV_CHECK),)
ifeq (,$(wildcard $(ENV_FILE)))
    $(error env.sh not found. Please run: cp $(CURDIR)/env.sh.template $(CURDIR)/env.sh && source $(CURDIR)/env.sh)
endif

ifeq ($(WOLF_ENV_SOURCED),)
    $(error env.sh exists but not sourced. Please run: source $(CURDIR)/env.sh)
endif
endif

# Auto-load environment from env.sh
export TOOL_EXTENSION := $(or $(TOOL_EXTENSION),$(shell grep '^export TOOL_EXTENSION=' $(ENV_FILE) 2>/dev/null | cut -d'"' -f2))
export VERILATOR := $(or $(VERILATOR),$(shell grep '^export VERILATOR=' $(ENV_FILE) 2>/dev/null | cut -d'"' -f2))

DUT ?=
CASE ?=
LOG_ONLY_SIM ?= 0

BUILD_DIR ?= build
WOLVRIX_BUILD_DIR ?= $(WOLVRIX_DIR)/build
FST_ROI_DISCOVERY_DIR := $(REPO_ROOT)/tools/fst_tools/roi_discovery
CMAKE ?= cmake
WOLVRIX_APP := $(WOLVRIX_BUILD_DIR)/bin/wolvrix
PIP ?= $(PYTHON) -m pip
RUN_ID ?= $(shell date +%Y%m%d_%H%M%S)

# Verilator path (can be overridden via environment or env.sh)
VERILATOR ?= $(or $(shell echo $$VERILATOR),verilator)
VERILATOR_FLAGS ?= -Wall -Wno-DECLFILENAME -Wno-UNUSEDSIGNAL -Wno-UNDRIVEN \
	-Wno-SYNCASYNCNET

ifeq ($(origin WOLF_LOG), undefined)
WOLF_LOG := info
endif
WOLF_TIMER ?= 0

ifneq ($(strip $(WOLF_TIMER)),0)
WOLF_LOG := debug
endif

WOLVRIX_GRHSIM_WAVEFORM ?= 0
WOLVRIX_GRHSIM_PERF ?= 0

HDLBITS_ROOT := $(CURDIR)/testcase/hdlbits
HDLBITS_WOLVRIX_SCRIPT := $(CURDIR)/scripts/wolvrix_hdlbits_emit.py
HDLBITS_GRHSIM_SCRIPT := $(CURDIR)/scripts/wolvrix_hdlbits_grhsim.py

# OpenC910 paths / options
C910_ROOT := $(CURDIR)/testcase/openc910
C910_SMART_RUN_DIR := $(C910_ROOT)/smart_run
C910_WORK_DIR ?= $(C910_SMART_RUN_DIR)/work
C910_SMART_CODE_BASE ?= $(abspath $(C910_ROOT)/C910_RTL_FACTORY)
C910_SMART_ENV ?= $(C910_SMART_RUN_DIR)/env.sh
C910_SMART_SIM ?= verilator
C910_SMART_CASE ?= coremark
C910_SIM_MAX_CYCLE ?= 0
C910_WAVEFORM ?= 0
C910_LOG_DIR := $(BUILD_DIR)/logs/c910
C910_WAVEFORM_DIR ?= $(C910_LOG_DIR)
C910_LOG_DIR_ABS = $(abspath $(C910_LOG_DIR))
C910_WAVEFORM_DIR_ABS = $(abspath $(C910_WAVEFORM_DIR))
C910_WAVEFORM_PATH_ABS = $(if $(C910_WAVEFORM_PATH),$(if $(filter /%,$(C910_WAVEFORM_PATH)),$(C910_WAVEFORM_PATH),$(abspath $(C910_WAVEFORM_PATH))),)

# XiangShan paths / options
XS_ROOT := $(CURDIR)/testcase/xiangshan
XS_WOLVRIX_SCRIPT := $(CURDIR)/scripts/wolvrix_xs_emit.py
XS_WOLVRIX_HIER_JSON_SCRIPT := $(CURDIR)/grh-ir-visualize/tools/export_xiangshan_hier_json.py
XS_WOLVRIX_GRHSIM_SCRIPT := $(CURDIR)/scripts/wolvrix_xs_grhsim.py
XS_WOLVRIX_REPCUT_SCRIPT := $(CURDIR)/scripts/wolvrix_xs_repcut.py
REF_GSIM_ROOT ?= $(CURDIR)/reference/gsim
REF_GSIM_BIN ?= $(REF_GSIM_ROOT)/build/gsim/gsim

XS_SIM_MAX_CYCLE ?= 0
XS_WAVEFORM ?= 0
XS_WAVEFORM_FULL ?= 0
XS_COMMIT_TRACE ?= 0
XS_PROGRESS_EVERY_CYCLES ?= 0
XS_LOG_BEGIN ?= 0
XS_LOG_END ?= $(if $(filter 1,$(XS_WAVEFORM_FULL)),-1,0)
XS_RAM_TRACE ?= 0
XS_REPCUT_STEP_TIMING ?= 0
XS_NUM_CORES ?= 1
XS_EMU_THREADS ?= 2
XS_VM_BUILD_JOBS ?= $(shell nproc)
XS_SIM_TOP ?= SimTop
XS_RTL_SUFFIX ?= sv
XS_WITH_CHISELDB ?= 0
XS_WITH_CONSTANTIN ?= 0
XS_ZERO_INIT ?= 0
ifeq ($(XS_ZERO_INIT),1)
XS_ZERO_INIT_DEFINES := RANDOMIZE_REG_INIT RANDOMIZE_MEM_INIT RANDOMIZE_DELAY=0 RANDOM=32'h0
else
XS_ZERO_INIT_DEFINES :=
endif
XS_ZERO_INIT_SIM_DEFINES := $(subst 32'h0,32\'h0,$(XS_ZERO_INIT_DEFINES))
XS_SIM_VFLAGS ?= +define+DIFFTEST $(foreach d,$(XS_ZERO_INIT_SIM_DEFINES),+define+$(d))
XS_EMU_PREFIX ?= $(shell if command -v stdbuf >/dev/null 2>&1; then echo "stdbuf -oL -eL"; fi)
XS_RAM_TRACE_ARGS := $(if $(filter 1,$(XS_RAM_TRACE)),+trace_difftest_ram,)
XS_LOG_DIR := $(BUILD_DIR)/logs/xs
XS_WAVEFORM_DIR ?= $(XS_LOG_DIR)
XS_LOG_DIR_ABS = $(abspath $(XS_LOG_DIR))
XS_WAVEFORM_DIR_ABS = $(abspath $(XS_WAVEFORM_DIR))
XS_WAVEFORM_PATH_ABS = $(if $(XS_WAVEFORM_PATH),$(if $(filter /%,$(XS_WAVEFORM_PATH)),$(XS_WAVEFORM_PATH),$(abspath $(XS_WAVEFORM_PATH))),)

XS_WORK_BASE ?= $(BUILD_DIR)/xs
XS_RTL_BUILD ?= $(XS_WORK_BASE)/rtl
XS_REF_BUILD ?= $(XS_WORK_BASE)/ref
XS_GSIM_BUILD ?= $(XS_WORK_BASE)/gsim
XS_WOLF_BUILD ?= $(XS_WORK_BASE)/wolf
XS_GRHSIM_BUILD ?= $(XS_WORK_BASE)/grhsim
XS_REPCUT_BUILD ?= $(XS_WORK_BASE)/repcut
XS_RTL_DIR := $(XS_RTL_BUILD)/rtl
XS_VSRC_DIR ?= $(XS_ROOT)/difftest/src/test/vsrc/common
XS_WOLF_EMIT_DIR ?= $(XS_WOLF_BUILD)/wolf_emit
XS_WOLF_EMIT ?= $(XS_WOLF_EMIT_DIR)/wolf_emit.sv
XS_WOLF_FILELIST ?= $(XS_WOLF_EMIT_DIR)/xs_wolf.f
XS_WOLF_HIER_JSON ?= $(XS_WOLF_EMIT_DIR)/xs_wolf_hier.json
XS_WOLF_HIER_JSON_ROUNDTRIP ?= 1
XS_WOLF_HIER_JSON_SKIP_SAFE_PASSES ?= 0
XS_WOLF_GRHSIM_EMIT_DIR ?= $(XS_GRHSIM_BUILD)/grhsim_emit
XS_WOLF_GRHSIM_ENABLE_STATS ?= 0
WOLVRIX_XS_GRHSIM_ACCUMULATE_BANK ?= 1
# Lane packing precedes both checkpoints. Keep bank and scalar caches separate.
XS_WOLF_GRHSIM_BANK_ENABLED := $(if $(filter 1,$(WOLVRIX_GRHSIM_WAVEFORM)),0,$(if $(filter 1 on true yes,$(WOLVRIX_XS_GRHSIM_ACCUMULATE_BANK)),1,0))
XS_WOLF_GRHSIM_BANK_CHECKPOINT_SUFFIX := $(if $(filter 1,$(XS_WOLF_GRHSIM_BANK_ENABLED)),_accumulate_bank)
# An explicit resume can also read a legacy checkpoint. Automatic reuse below
# looks only for the selected mode, so upgrading or toggling rebuilds from RTL.
xs_grhsim_checkpoint = $(or $(if $(filter 1,$(2)),$(or $(wildcard $(1)$(XS_WOLF_GRHSIM_BANK_CHECKPOINT_SUFFIX).json),$(wildcard $(1).json))),$(1)$(XS_WOLF_GRHSIM_BANK_CHECKPOINT_SUFFIX).json)
XS_WOLF_GRHSIM_EXPLICIT_PRE_RESUME := $(XS_WOLF_GRHSIM_RESUME_FROM_PRE_REG_TO_MEM_JSON)
XS_WOLF_GRHSIM_PRE_REG_TO_MEM_JSON ?= $(call xs_grhsim_checkpoint,$(XS_GRHSIM_BUILD)/wolvrix_xs_pre_reg_to_mem,$(XS_WOLF_GRHSIM_EXPLICIT_PRE_RESUME))
XS_WOLF_GRHSIM_POST_STATS_JSON ?= $(call xs_grhsim_checkpoint,$(XS_GRHSIM_BUILD)/wolvrix_xs_post_stats,$(XS_WOLF_GRHSIM_RESUME_FROM_STATS_JSON))
XS_WOLF_GRHSIM_RESUME_FROM_STATS_JSON ?= 0
XS_WOLF_GRHSIM_RESUME_FROM_PRE_REG_TO_MEM_JSON ?= $(if $(filter 1,$(XS_WOLF_GRHSIM_RESUME_FROM_STATS_JSON)),0,$(if $(wildcard $(XS_WOLF_GRHSIM_PRE_REG_TO_MEM_JSON)),1,0))
XS_SIM_DEFINES ?= DIFFTEST
XS_SIM_DEFINES += $(XS_ZERO_INIT_DEFINES)
XS_ROOT_ABS := $(abspath $(XS_ROOT))
XS_NOOP_HOME ?= $(XS_ROOT_ABS)
XS_RTL_BUILD_ABS := $(abspath $(XS_RTL_BUILD))
XS_REF_BUILD_ABS := $(abspath $(XS_REF_BUILD))
XS_GSIM_BUILD_ABS := $(abspath $(XS_GSIM_BUILD))
XS_WOLF_BUILD_ABS := $(abspath $(XS_WOLF_BUILD))
XS_GRHSIM_BUILD_ABS := $(abspath $(XS_GRHSIM_BUILD))
XS_RTL_DIR_ABS := $(abspath $(XS_RTL_DIR))
XS_VSRC_DIR_ABS := $(abspath $(XS_VSRC_DIR))
XS_WOLF_EMIT_DIR_ABS := $(abspath $(XS_WOLF_EMIT_DIR))
XS_WOLF_EMIT_ABS := $(abspath $(XS_WOLF_EMIT))
XS_WOLF_FILELIST_ABS := $(abspath $(XS_WOLF_FILELIST))
XS_WOLF_HIER_JSON_ABS := $(abspath $(XS_WOLF_HIER_JSON))
XS_WOLF_GRHSIM_EMIT_DIR_ABS := $(abspath $(XS_WOLF_GRHSIM_EMIT_DIR))
XS_WOLF_GRHSIM_POST_STATS_JSON_ABS := $(abspath $(XS_WOLF_GRHSIM_POST_STATS_JSON))
XS_WOLF_GRHSIM_PRE_REG_TO_MEM_JSON_ABS := $(abspath $(XS_WOLF_GRHSIM_PRE_REG_TO_MEM_JSON))
XS_SIM_TOP_V := $(XS_RTL_DIR_ABS)/$(XS_SIM_TOP).$(XS_RTL_SUFFIX)
XS_SIM_TOP_FIR := $(XS_RTL_DIR_ABS)/$(XS_SIM_TOP).fir
XS_WOLF_JSON ?= $(XS_WOLF_EMIT_DIR_ABS)/xs_wolf.json
XS_WOLF_GRHSIM_JSON ?= $(XS_WOLF_GRHSIM_EMIT_DIR_ABS)/xs_wolf_grhsim.json
XS_GSIM_SUPERNODE_MAX_SIZE ?= 15
# Let the single-model frontend choose the ordinary or PGO scheduling limits.
XS_WOLF_GRHSIM_MAX_OP_IN_COMPUTE_SUPERNODE ?=
XS_WOLF_GRHSIM_COMPUTE_CAP_ENV = $(if $(strip $(XS_WOLF_GRHSIM_MAX_OP_IN_COMPUTE_SUPERNODE)),WOLVRIX_XS_GRHSIM_MAX_OP_IN_COMPUTE_SUPERNODE="$(XS_WOLF_GRHSIM_MAX_OP_IN_COMPUTE_SUPERNODE)")
XS_WOLF_GRHSIM_MAX_OP_IN_COMMIT_SUPERNODE ?=
XS_WOLF_GRHSIM_MAX_OP_IN_COMMIT_SUPERNODE_OVERRIDE = $(strip $(if $(XS_WOLF_GRHSIM_MAX_OP_IN_COMMIT_SUPERNODE),$(XS_WOLF_GRHSIM_MAX_OP_IN_COMMIT_SUPERNODE),$(WOLVRIX_XS_GRHSIM_MAX_OP_IN_COMMIT_SUPERNODE)))
XS_WOLF_GRHSIM_SCHED_BATCH_MAX_OPS ?= 2048
XS_WOLF_GRHSIM_SCHED_BATCH_MAX_ESTIMATED_LINES ?= 8192
XS_WOLF_GRHSIM_SCHED_BATCH_TARGET_COUNT ?= 64
XS_WOLF_GRHSIM_SCHED_BATCHES_PER_CPP ?= 1
XS_WOLF_GRHSIM_EMIT_PARALLELISM ?= 4
XS_WOLF_REPCUT_JSON ?= $(XS_REPCUT_BUILD)/xs_wolf_repcut.json
XS_REPCUT_BACKEND ?= verilator
export XS_REPCUT_BACKEND
XS_REPCUT_WEIGHT_MODE ?= closure-aware
XS_REPCUT_INITIAL_ASSIGNMENT ?= solver
XS_REPCUT_INITIAL_CORE_IMBALANCE_FACTOR ?= 0.05
export XS_REPCUT_INITIAL_ASSIGNMENT XS_REPCUT_INITIAL_CORE_IMBALANCE_FACTOR
XS_REPCUT_COST_MODEL ?= $(if $(filter grhsim-terminal-v1 grhsim-terminal-state-v1,$(XS_REPCUT_INITIAL_ASSIGNMENT)),grhsim-v1,$(if $(filter grhsim,$(XS_REPCUT_BACKEND)),legacy,verilator-v1))
XS_REPCUT_MEMORY_WRITE_COALESCE ?= 1
XS_REPCUT_REG_TO_MEM ?= 1
XS_REPCUT_REG_TO_MEM_PROFITABILITY_FILTER ?= $(if $(filter grhsim,$(XS_REPCUT_BACKEND)),none,verilator-v1)
XS_WOLF_REPCUT_EMIT_DIR ?= $(XS_WOLF_REPCUT_JSON:.json=)
XS_WOLF_REPCUT_EMIT ?= $(XS_WOLF_REPCUT_EMIT_DIR)/$(XS_SIM_TOP).sv
XS_REPCUT_PACKAGE_ROOT ?= $(XS_REPCUT_BUILD)/package
XS_WOLF_REPCUT_PACKAGE_DIR ?= $(XS_REPCUT_PACKAGE_ROOT)/xs_wolf_repcut_partitioned
XS_REPCUT_WORK_DIR ?= $(XS_REPCUT_BUILD)/work
XS_REPCUT_EMU_BUILD ?= $(XS_REPCUT_BUILD)/partitioned-emu
XS_REPCUT_LEGACY_EMU_DIR ?= $(XS_REPCUT_BUILD)/emu
XS_REPCUT_WORK_DIR_ABS := $(abspath $(XS_REPCUT_WORK_DIR))
XS_REPCUT_BUILD_ABS := $(abspath $(XS_REPCUT_BUILD))
XS_REPCUT_EMU_BUILD_ABS := $(abspath $(XS_REPCUT_EMU_BUILD))
XS_REPCUT_LEGACY_EMU_DIR_ABS := $(abspath $(XS_REPCUT_LEGACY_EMU_DIR))
XS_WOLF_REPCUT_EMIT_DIR_ABS := $(abspath $(XS_WOLF_REPCUT_EMIT_DIR))
XS_WOLF_REPCUT_EMIT_ABS := $(abspath $(XS_WOLF_REPCUT_EMIT))
XS_WOLF_REPCUT_PACKAGE_DIR_ABS := $(abspath $(XS_WOLF_REPCUT_PACKAGE_DIR))
XS_JSON_ROUNDTRIP ?= 0
XS_REPCUT_LOG_DIR ?= $(BUILD_DIR)/logs/xs-repcut
XS_REPCUT_LOG_DIR_ABS := $(abspath $(XS_REPCUT_LOG_DIR))
# Keep the two backends' generated packages and emulator builds independent.
XS_REPCUT_GRHSIM_BUILD ?= $(XS_WORK_BASE)/repcut-grhsim
XS_REPCUT_GRHSIM_JSON ?= $(XS_REPCUT_GRHSIM_BUILD)/xs_wolf_repcut.json
XS_REPCUT_GRHSIM_PACKAGE_DIR ?= $(XS_REPCUT_GRHSIM_BUILD)/package
XS_REPCUT_GRHSIM_WORK_DIR ?= $(XS_REPCUT_GRHSIM_BUILD)/work
XS_REPCUT_GRHSIM_EMU_BUILD ?= $(XS_REPCUT_GRHSIM_BUILD)/partitioned-emu
# Optimize for the build CPU; clear MARCH for a portable generated model.
XS_REPCUT_GRHSIM_MARCH ?= native
ifeq ($(origin GRHSIM_MODEL_CXXFLAGS), undefined)
XS_REPCUT_GRHSIM_MODEL_CXXFLAGS ?= -std=c++20 -O3 $(if $(strip $(XS_REPCUT_GRHSIM_MARCH)),-march=$(XS_REPCUT_GRHSIM_MARCH))
else
XS_REPCUT_GRHSIM_MODEL_CXXFLAGS ?= $(GRHSIM_MODEL_CXXFLAGS)
endif
XS_REPCUT_GRHSIM_PACKAGE_DIR_ABS := $(abspath $(XS_REPCUT_GRHSIM_PACKAGE_DIR))
XS_REPCUT_GRHSIM_WORK_DIR_ABS := $(abspath $(XS_REPCUT_GRHSIM_WORK_DIR))
XS_REPCUT_GRHSIM_EMU_BUILD_ABS := $(abspath $(XS_REPCUT_GRHSIM_EMU_BUILD))

# Portable clean Verilog -> 32-thread GrhSIM pipeline. It owns all defaults;
# no historical build product or manually supplied partition pair is an input.
XS_BPU_MODEL ?= rtl
XS_ROB_WB_META_MODEL ?= rtl
XS_SSIT_VALID_MODEL ?= rtl
XS_DISPATCH_MODEL ?= rtl
XS_DIFF_RAT_MODEL ?= rtl
XS_SSIT_VALID_SUFFIX = $(if $(filter-out rtl,$(XS_SSIT_VALID_MODEL)),-ssit-valid-$(XS_SSIT_VALID_MODEL))
XS_ROB_WB_META_SUFFIX = $(if $(filter-out rtl,$(XS_ROB_WB_META_MODEL)),-rob-wb-$(XS_ROB_WB_META_MODEL))
XS_BPU_SUFFIX = $(if $(filter-out rtl,$(XS_BPU_MODEL)),-$(XS_BPU_MODEL))
XS_DISPATCH_SUFFIX = $(if $(filter-out rtl,$(XS_DISPATCH_MODEL)),-dispatch-$(XS_DISPATCH_MODEL))
XS_DIFF_RAT_SUFFIX = $(if $(filter-out rtl,$(XS_DIFF_RAT_MODEL)),-diff-rat-$(XS_DIFF_RAT_MODEL))
XS_GRHSIM32_OUTPUT ?= $(BUILD_DIR)/xs/grhsim32$(XS_BPU_SUFFIX)$(XS_ROB_WB_META_SUFFIX)$(XS_SSIT_VALID_SUFFIX)$(XS_DISPATCH_SUFFIX)$(XS_DIFF_RAT_SUFFIX)
XS_TMP_SCRATCH ?= 1
XS_TMP_SCRATCH_FLAG = $(if $(filter 0 false no off,$(XS_TMP_SCRATCH)),--no-tmp-scratch,)
XS_GRHSIM32_ARGS ?=
# Keep the performance protocol on the same Python pipeline, with a separate
# output directory so a measurement build cannot replace the user build.
XS_GRHSIM32_PERF_OUTPUT ?= $(BUILD_DIR)/xs/grhsim32-perf$(XS_BPU_SUFFIX)$(XS_ROB_WB_META_SUFFIX)$(XS_SSIT_VALID_SUFFIX)$(XS_DISPATCH_SUFFIX)$(XS_DIFF_RAT_SUFFIX)
XS_GRHSIM32_PERF_ARGS ?=

# One-click G2f & subsequent experiment entrypoints: built by overriding parameters
# on top of the formal GrhSIM32 targets while leaving formal target defaults unchanged.
XS_G2F_BPU_MODEL ?= cpp
XS_G2F_ROB_WB_META_MODEL ?= cpp
XS_G2F_SSIT_VALID_MODEL ?= rtl
XS_G2F_DISPATCH_MODEL ?= rtl
XS_G2F_DIFF_RAT_MODEL ?= cpp
XS_G2F_EMIT_JOBS ?= $(XS_VM_BUILD_JOBS)
XS_G2F_OBJCACHE ?= $(BUILD_DIR)/xs/grhsim32-g2f-objcache
XS_G2F_PIPELINE_FLAGS ?= --pre-bank-accumulate --postcut-refine --postcut-fused-barrier \
	--repcut-fuse-load-epoch --repcut-skip-empty-update --sparse-batch-dispatch \
	--repcut-input-summary --mux1h-table-read --repcut-defer-negedge \
	--repcut-receiver-pull --compact-input-changes --repcut-replicate-clock-gate \
	--repcut-tsc-timing --repcut-emit-jobs $(XS_G2F_EMIT_JOBS) \
	$(if $(strip $(XS_G2F_OBJCACHE)),--objcache $(abspath $(XS_G2F_OBJCACHE)))
XS_G2F_ARGS ?=
XS_G2F_PERF_ARGS ?= $(XS_G2F_ARGS)
XS_GRHSIM32_G2F_OUTPUT ?= $(BUILD_DIR)/xs/grhsim32-g2f
XS_GRHSIM32_G2F_PERF_OUTPUT ?= $(BUILD_DIR)/xs/grhsim32-g2f-perf

# Experimental Route-I (N-P0a + N-P0b + N-P1b; --sparse-commit-dirty remains separate opt-in)
# opt-in flags & targets; leaves default xs_grhsim / xs_grhsim_perf / xs_grhsim_g2f completely unchanged.
XS_ROUTE_I_OBJCACHE ?= $(BUILD_DIR)/xs/grhsim32-route-i-objcache
XS_ROUTE_I_COLD_ASSERT_DPI_IMPORTS ?= xs_assert_v2
XS_ROUTE_I_PIPELINE_FLAGS ?= --pre-bank-accumulate --postcut-refine --postcut-fused-barrier \
	--repcut-fuse-load-epoch --repcut-skip-empty-update --sparse-batch-dispatch \
	--repcut-input-summary --mux1h-table-read --repcut-defer-negedge \
	--repcut-receiver-pull --compact-input-changes --repcut-replicate-clock-gate \
	--decouple-cold-event-sinks \
	$(if $(strip $(XS_ROUTE_I_COLD_ASSERT_DPI_IMPORTS)),--cold-assert-dpi-imports '$(XS_ROUTE_I_COLD_ASSERT_DPI_IMPORTS)') \
	--fold-clock-gate --repcut-single-eval-fused \
	--postcut-model-np1b \
	--repcut-tsc-timing --repcut-emit-jobs $(XS_G2F_EMIT_JOBS) \
	$(if $(strip $(XS_ROUTE_I_OBJCACHE)),--objcache $(abspath $(XS_ROUTE_I_OBJCACHE)))
XS_ROUTE_I_ARGS ?=
XS_ROUTE_I_PERF_ARGS ?= $(XS_ROUTE_I_ARGS)
XS_GRHSIM32_ROUTE_I_OUTPUT ?= $(BUILD_DIR)/xs/grhsim32-route-i
XS_GRHSIM32_ROUTE_I_PERF_OUTPUT ?= $(BUILD_DIR)/xs/grhsim32-route-i-perf

# P22d PGO-calibrated global repartition target (Route-I/I5 chassis + two-stage PGO
# emittedStmtQ4 + per-site RDTSC DPI timing + clean 84k delta + empirical comm-scale
# calibration + 6-axis reweight + parallel 16-seed POSTCUT3 refine before select-seed).
# Built by overriding parameters on top of the formal GrhSIM32 base targets while leaving
# xs_grhsim / xs_grhsim_g2f / xs_grhsim_route_i unchanged.
XS_P22D_BPU_MODEL ?= $(XS_G2F_BPU_MODEL)
XS_P22D_ROB_WB_META_MODEL ?= $(XS_G2F_ROB_WB_META_MODEL)
XS_P22D_SSIT_VALID_MODEL ?= $(XS_G2F_SSIT_VALID_MODEL)
XS_P22D_DISPATCH_MODEL ?= $(XS_G2F_DISPATCH_MODEL)
XS_P22D_DIFF_RAT_MODEL ?= $(XS_G2F_DIFF_RAT_MODEL)
XS_P22D_EMIT_JOBS ?= $(XS_G2F_EMIT_JOBS)
XS_P22D_OBJCACHE ?= $(BUILD_DIR)/xs/grhsim32-p22d-objcache
XS_P22D_COLD_ASSERT_DPI_IMPORTS ?= $(XS_ROUTE_I_COLD_ASSERT_DPI_IMPORTS)
XS_P22D_WARMUP_CYCLES ?= 16000
XS_P22D_SAMPLE_CYCLES ?= 84000
XS_P22D_LAMBDA ?= 0.05
XS_P22D_P2_SEEDS ?= 16
XS_P22D_EXTRA_IMAGES ?= $(XS_ROOT)/ready-to-run/linux.bin
XS_P22D_ENVELOPE_FLOOR ?= 0.70
XS_P22D_BUCKETS ?= 32
XS_P22D_PIPELINE_FLAGS ?= --pre-bank-accumulate --postcut-refine --postcut-fused-barrier \
	--repcut-fuse-load-epoch --repcut-skip-empty-update --sparse-batch-dispatch \
	--repcut-input-summary --mux1h-table-read --repcut-defer-negedge \
	--repcut-receiver-pull --compact-input-changes --repcut-replicate-clock-gate \
	--decouple-cold-event-sinks \
	$(if $(strip $(XS_P22D_COLD_ASSERT_DPI_IMPORTS)),--cold-assert-dpi-imports '$(XS_P22D_COLD_ASSERT_DPI_IMPORTS)') \
	--fold-clock-gate --repcut-single-eval-fused \
	--postcut-model-np1b \
	--pgo-calibrate --pgo-global-repartition \
	--pgo-p2-seeds $(XS_P22D_P2_SEEDS) \
	--pgo-warmup-cycles $(XS_P22D_WARMUP_CYCLES) \
	--pgo-sample-cycles $(XS_P22D_SAMPLE_CYCLES) \
	--pgo-lambda $(XS_P22D_LAMBDA) \
	$(foreach img,$(XS_P22D_EXTRA_IMAGES),--pgo-extra-image $(abspath $(img))) \
	--pgo-envelope-floor $(XS_P22D_ENVELOPE_FLOOR) \
	--pgo-buckets $(XS_P22D_BUCKETS) \
	--repcut-tsc-timing --repcut-emit-jobs $(XS_P22D_EMIT_JOBS) \
	$(if $(strip $(XS_P22D_OBJCACHE)),--objcache $(abspath $(XS_P22D_OBJCACHE)))
XS_P22D_ARGS ?=
XS_P22D_PERF_ARGS ?= $(XS_P22D_ARGS)
XS_GRHSIM32_P22D_OUTPUT ?= $(BUILD_DIR)/xs/grhsim32-p22d
XS_GRHSIM32_P22D_PERF_OUTPUT ?= $(BUILD_DIR)/xs/grhsim32-p22d-perf

# wallJ adds the accepted emitter settings to P22d's two-stage PGO pipeline.
# Only probe and clean timing runs use the runtime CPUs during a build.
XS_WALLJ_LLVM_BIN ?= $(realpath $(REPO_ROOT)/../LLVM-23.1.7-fix-Linux-X64/bin)
XS_WALLJ_JOBS ?= 128
XS_WALLJ_EMIT_JOBS ?= 64
XS_WALLJ_OBJCACHE ?=
XS_WALLJ_RUNTIME_CPUS ?= 96-127
XS_WALLJ_PIPELINE_FLAGS ?= --jobs $(XS_WALLJ_JOBS) --pgo-runtime-cpus $(XS_WALLJ_RUNTIME_CPUS) \
	--codepages auto --whole-graph-dce --repcut-cut-registered-memory-reads \
	--ccx-groups 4 --repcut-bitmask-boundary --pgo-parallel-solve \
	--tzcnt-compute-dispatch --pgo-cold-split \
	--no-sparse-commit-dirty --pgo-stage2-sparse-commit --pgo-stage2-keep-cmov \
	--model-option WOLVRIX_GRHSIM_SPARSE_COMMIT_EAGER_MAX_WRITES=2 \
	--model-option WOLVRIX_REPCUT_PROPAGATE_COPIES=1 \
	--model-option WOLVRIX_REPCUT_PRODUCER_ORDER=1 \
	--model-option WOLVRIX_GRHSIM_FACTOR_REDUCTION_PRODUCTS=1 \
	--model-option WOLVRIX_GRHSIM_PACKED_WORD_SLICES=1 \
	--model-option WOLVRIX_REPCUT_RETAIN_BROADCAST=1
XS_WALLJ_ARGS ?=
XS_WALLJ_PERF_ARGS ?= $(XS_WALLJ_ARGS)
XS_GRHSIM32_WALLJ_OUTPUT ?= $(BUILD_DIR)/xs/grhsim32-wallj
XS_GRHSIM32_WALLJ_PERF_OUTPUT ?= $(BUILD_DIR)/xs/grhsim32-wallj-perf

XS_DIFFTEST_GEN_DIR ?= $(XS_ROOT)/build/generated-src
XS_DIFFTEST_GEN_DIR_ABS := $(abspath $(XS_DIFFTEST_GEN_DIR))
XS_WOLF_INCLUDE_DIRS ?= $(XS_RTL_DIR_ABS) $(XS_VSRC_DIR_ABS) $(XS_DIFFTEST_GEN_DIR_ABS)
XS_WOLF_INCLUDE_FLAGS := $(foreach d,$(XS_WOLF_INCLUDE_DIRS),-I $(d))
XS_WOLF_DEFINE_FLAGS := $(foreach d,$(XS_SIM_DEFINES),-D "$(d)")
XS_DIFFTEST_MACROS := $(XS_ROOT)/build/generated-src/DifftestMacros.svh
XS_DIFFTEST_GSIM_EXTMODULE := $(XS_ROOT)/build/generated-src/difftest-extmodule.cpp
XS_GSIM_BIN ?= $(REF_GSIM_BIN)

# HDLBits paths
HDLBITS_DUT_SRC := $(HDLBITS_ROOT)/dut/dut_$(DUT).v
HDLBITS_TB_SRC := $(HDLBITS_ROOT)/tb/tb_$(DUT).cpp
HDLBITS_GRHTB_SRC := $(HDLBITS_ROOT)/grhtb/grhtb_$(DUT).cpp
HDLBITS_OUT_DIR := $(BUILD_DIR)/hdlbits/$(DUT)
HDLBITS_EMITTED_DUT := $(HDLBITS_OUT_DIR)/dut_$(DUT).v
HDLBITS_EMITTED_JSON := $(HDLBITS_OUT_DIR)/dut_$(DUT).json
HDLBITS_GRHSIM_BUILD_DIR := $(BUILD_DIR)/hdlbits-grhsim
HDLBITS_SIM_BIN_NAME := sim_$(DUT)
HDLBITS_SIM_BIN := $(HDLBITS_OUT_DIR)/$(HDLBITS_SIM_BIN_NAME)
HDLBITS_VERILATOR_PREFIX := Vdut_$(DUT)
HDLBITS_TB_SOURCES := $(wildcard $(HDLBITS_ROOT)/tb/tb_*.cpp)
HDLBITS_DUTS := $(sort $(patsubst tb_%,%,$(basename $(notdir $(HDLBITS_TB_SOURCES)))))
HDLBITS_GRHTB_SOURCES := $(wildcard $(HDLBITS_ROOT)/grhtb/grhtb_*.cpp)
HDLBITS_GRHSIM_DUTS := $(sort $(patsubst grhtb_%,%,$(basename $(notdir $(HDLBITS_GRHTB_SOURCES)))))

.PHONY: all build init_submodule check_id build_fst_roi_discovery test_fst_roi_discovery clean_fst_roi_discovery run_hdlbits_test run_all_hdlbits_tests run_c910_test run_c910_ref_test \
	run_hdlbits_grhsim run_all_hdlbits_grhsim_tests xs_rtl xs_gsim_rtl xs_wolf_filelist xs_wolf_emit xs_wolf_hier_json xs_wolf_grhsim_emit xs_ref_emu xs_gsim_emu xs_wolf_emu xs_wolf_grhsim_emu run_xs_json_test \
	run_xs_repcut run_xs_repcut_partitioned_smoke build_xs_repcut_verilator run_xs_repcut_verilator xs_diff_clean run_xs_ref_emu run_xs_gsim_emu run_xs_wolf_emu run_xs_wolf_grhsim_emu run_xs_diff \
	$(GRHSIM32_GOALS) build_xs_repcut_grhsim_legacy run_xs_repcut_grhsim_legacy build_xs_repcut_sim run_xs_repcut_sim \
	xs_no0076_stats clean

all: build

init_submodule:
	@git submodule update --init --recursive wolvrix testcase/hdlbits testcase/openc910
	@git submodule update --init testcase/xiangshan
	@git submodule update --init reference/gsim
	@$(MAKE) --no-print-directory -C testcase/xiangshan init

check_id:
	@if [[ ! "$(DUT)" =~ ^[0-9]{3}$$ ]]; then \
		echo "DUT must be a three-digit number (e.g. DUT=001)"; \
		exit 1; \
	fi
	@test -f $(HDLBITS_DUT_SRC) || { echo "Missing DUT source: $(HDLBITS_DUT_SRC)"; exit 1; }
	@test -f $(HDLBITS_TB_SRC) || { echo "Missing testbench: $(HDLBITS_TB_SRC)"; exit 1; }

check_grhsim_id:
	@if [[ ! "$(DUT)" =~ ^[0-9]{3}$$ ]]; then \
		echo "DUT must be a three-digit number (e.g. DUT=001)"; \
		exit 1; \
	fi
	@test -f $(HDLBITS_DUT_SRC) || { echo "Missing DUT source: $(HDLBITS_DUT_SRC)"; exit 1; }
	@test -f $(HDLBITS_GRHTB_SRC) || { echo "Missing GrhSIM testbench: $(HDLBITS_GRHTB_SRC)"; exit 1; }

build:
	env -u MAKE_TERMOUT $(CMAKE) -S $(WOLVRIX_DIR) -B $(WOLVRIX_BUILD_DIR) \
		-DCMAKE_BUILD_TYPE=Release \
		-DCMAKE_C_COMPILER=$(CC) \
		-DCMAKE_CXX_COMPILER=$(CXX)
	$(CMAKE) --build $(WOLVRIX_BUILD_DIR)

build_fst_roi_discovery:
	@$(MAKE) --no-print-directory -C $(FST_ROI_DISCOVERY_DIR) all

test_fst_roi_discovery:
	@$(MAKE) --no-print-directory -C $(FST_ROI_DISCOVERY_DIR) test

clean_fst_roi_discovery:
	@$(MAKE) --no-print-directory -C $(FST_ROI_DISCOVERY_DIR) clean

$(WOLVRIX_APP): build

.PHONY: py_install
py_install:
	@echo "[PY] Installing wolvrix into the current Python environment via scikit-build-core"
	@PIP_DISABLE_PIP_VERSION_CHECK=1 $(PIP) install --no-build-isolation $(PIP_CONFIG_SETTINGS) -e $(WOLVRIX_DIR)

$(HDLBITS_EMITTED_DUT) $(HDLBITS_EMITTED_JSON): $(HDLBITS_DUT_SRC) $(HDLBITS_WOLVRIX_SCRIPT) check_id
	@mkdir -p $(HDLBITS_OUT_DIR)
	$(PYTHON) $(HDLBITS_WOLVRIX_SCRIPT) $(DUT) $(HDLBITS_OUT_DIR)

$(HDLBITS_SIM_BIN): $(HDLBITS_EMITTED_DUT) $(HDLBITS_TB_SRC) check_id
	@mkdir -p $(HDLBITS_OUT_DIR)
	$(VERILATOR) $(VERILATOR_FLAGS) --cc $(HDLBITS_EMITTED_DUT) --exe $(HDLBITS_TB_SRC) \
		--top-module top_module --prefix $(HDLBITS_VERILATOR_PREFIX) -Mdir $(HDLBITS_OUT_DIR) -o $(HDLBITS_SIM_BIN_NAME)
	CCACHE_DISABLE=1 $(MAKE) -C $(HDLBITS_OUT_DIR) -f $(HDLBITS_VERILATOR_PREFIX).mk $(HDLBITS_SIM_BIN_NAME)

run_hdlbits_test:
ifneq ($(strip $(DUT)),)
  ifeq ($(DUT),$(filter $(DUT),$(HDLBITS_DUTS)))
	@if [ "$(SKIP_PY_INSTALL)" != "1" ]; then \
		$(MAKE) --no-print-directory py_install; \
	fi
	@$(MAKE) --no-print-directory $(HDLBITS_SIM_BIN)
	@echo "[RUN] ./$(HDLBITS_SIM_BIN)"
	@cd $(HDLBITS_OUT_DIR) && ./$(HDLBITS_SIM_BIN_NAME)
  else
	$(error DUT=$(DUT) not found; available: $(HDLBITS_DUTS))
  endif
else
	@echo "DUT not set; running all available DUTs: $(HDLBITS_DUTS)"
	@$(MAKE) --no-print-directory run_all_hdlbits_tests
endif

run_all_hdlbits_tests:
	@$(MAKE) --no-print-directory py_install
	@for dut in $(HDLBITS_DUTS); do \
		echo "==== Running DUT=$$dut ===="; \
		$(MAKE) --no-print-directory run_hdlbits_test DUT=$$dut SKIP_PY_INSTALL=1 || exit $$?; \
	done

run_hdlbits_grhsim:
ifneq ($(strip $(DUT)),)
  ifeq ($(DUT),$(filter $(DUT),$(HDLBITS_GRHSIM_DUTS)))
	@if [ "$(SKIP_PY_INSTALL)" != "1" ]; then \
		$(MAKE) --no-print-directory py_install; \
	fi
	@$(MAKE) --no-print-directory -C $(HDLBITS_ROOT) run_grhtb \
		DUT=$(DUT) \
		PYTHON=$(PYTHON) \
		BUILD_DIR=$(abspath $(HDLBITS_GRHSIM_BUILD_DIR)) \
		GRHSIM_SCRIPT=$(HDLBITS_GRHSIM_SCRIPT) \
		WOLVRIX_GRHSIM_WAVEFORM=$(WOLVRIX_GRHSIM_WAVEFORM) \
		WOLVRIX_GRHSIM_PERF=$(WOLVRIX_GRHSIM_PERF)
  else
	$(error DUT=$(DUT) not found in grhtb; available: $(HDLBITS_GRHSIM_DUTS))
  endif
else
	@echo "DUT not set; running all available GrhSIM DUTs: $(HDLBITS_GRHSIM_DUTS)"
	@$(MAKE) --no-print-directory run_all_hdlbits_grhsim_tests
endif

run_all_hdlbits_grhsim_tests:
	@$(MAKE) --no-print-directory py_install
	@for dut in $(HDLBITS_GRHSIM_DUTS); do \
		echo "==== Running GrhSIM DUT=$$dut ===="; \
		$(MAKE) --no-print-directory run_hdlbits_grhsim DUT=$$dut SKIP_PY_INSTALL=1 || exit $$?; \
	done

ifneq ($(strip $(SKIP_WOLF_BUILD)),1)
RUN_C910_TEST_DEPS := py_install
endif

run_c910_test: $(RUN_C910_TEST_DEPS)
	@CASE_NAME="$(if $(CASE),$(CASE),$(C910_SMART_CASE))"; \
	LOG_FILE="$(if $(LOG_FILE),$(LOG_FILE),$(C910_LOG_DIR)/c910_$${CASE_NAME}_$(shell date +%Y%m%d_%H%M%S).log)"; \
	WAVEFORM_FILE="$(if $(C910_WAVEFORM_PATH_ABS),$(C910_WAVEFORM_PATH_ABS),$(C910_WAVEFORM_DIR_ABS)/c910_$${CASE_NAME}_$(shell date +%Y%m%d_%H%M%S).fst)"; \
	WAVEFORM_DIR="$$(dirname "$$WAVEFORM_FILE")"; \
	mkdir -p "$(C910_LOG_DIR_ABS)" "$$WAVEFORM_DIR"; \
	if [ -z "$(TOOL_EXTENSION)" ] && [ -f "$(C910_SMART_ENV)" ]; then \
		. "$(C910_SMART_ENV)"; \
	fi; \
	echo "[RUN] smart_run CASE=$$CASE_NAME SIM=$(C910_SMART_SIM)"; \
	echo "[RUN] C910_SIM_MAX_CYCLE=$(C910_SIM_MAX_CYCLE) C910_WAVEFORM=$(C910_WAVEFORM)"; \
	echo "[LOG] Capturing output to: $$LOG_FILE"; \
	if [ "$(C910_WAVEFORM)" = "1" ]; then \
		echo "[WAVEFORM] Will save FST to: $$WAVEFORM_FILE"; \
	fi; \
	if [ "$(LOG_ONLY_SIM)" != "0" ]; then \
		C910_SIM_MAX_CYCLE=$(C910_SIM_MAX_CYCLE) C910_WAVEFORM=$(C910_WAVEFORM) C910_WAVEFORM_PATH="$$WAVEFORM_FILE" \
		$(MAKE) --no-print-directory -C $(C910_SMART_RUN_DIR) runcase \
			CASE=$$CASE_NAME SIM=$(C910_SMART_SIM) \
			C910_SIM_MAX_CYCLE=$(C910_SIM_MAX_CYCLE) C910_WAVEFORM=$(C910_WAVEFORM) \
			BUILD_DIR="$(abspath $(C910_WORK_DIR))" \
			CODE_BASE_PATH="$${CODE_BASE_PATH:-$(C910_SMART_CODE_BASE)}" \
			TOOL_EXTENSION="$$TOOL_EXTENSION" \
			VERILATOR="$(VERILATOR)" \
			PYTHON="$(PYTHON)" 2>&1 | \
			tee >(awk 'f{print} index($$0,"obj_dir/Vsim_top"){f=1; next}' > "$$LOG_FILE"); \
	else \
		C910_SIM_MAX_CYCLE=$(C910_SIM_MAX_CYCLE) C910_WAVEFORM=$(C910_WAVEFORM) C910_WAVEFORM_PATH="$$WAVEFORM_FILE" \
		$(MAKE) --no-print-directory -C $(C910_SMART_RUN_DIR) runcase \
			CASE=$$CASE_NAME SIM=$(C910_SMART_SIM) \
			C910_SIM_MAX_CYCLE=$(C910_SIM_MAX_CYCLE) C910_WAVEFORM=$(C910_WAVEFORM) \
			BUILD_DIR="$(abspath $(C910_WORK_DIR))" \
			CODE_BASE_PATH="$${CODE_BASE_PATH:-$(C910_SMART_CODE_BASE)}" \
			TOOL_EXTENSION="$$TOOL_EXTENSION" \
			VERILATOR="$(VERILATOR)" \
			PYTHON="$(PYTHON)" 2>&1 | tee "$$LOG_FILE"; \
	fi

run_c910_ref_test:
	@CASE_NAME="$(if $(CASE),$(CASE),$(C910_SMART_CASE))"; \
	LOG_FILE="$(if $(LOG_FILE),$(LOG_FILE),$(C910_LOG_DIR)/c910_ref_$${CASE_NAME}_$(shell date +%Y%m%d_%H%M%S).log)"; \
	WAVEFORM_FILE="$(if $(C910_WAVEFORM_PATH_ABS),$(C910_WAVEFORM_PATH_ABS),$(C910_WAVEFORM_DIR_ABS)/c910_ref_$${CASE_NAME}_$(shell date +%Y%m%d_%H%M%S).fst)"; \
	WAVEFORM_DIR="$$(dirname "$$WAVEFORM_FILE")"; \
	mkdir -p "$(C910_LOG_DIR_ABS)" "$$WAVEFORM_DIR"; \
	if [ -z "$(TOOL_EXTENSION)" ] && [ -f "$(C910_SMART_ENV)" ]; then \
		. "$(C910_SMART_ENV)"; \
	fi; \
	echo "[RUN] smart_run CASE=$$CASE_NAME SIM=verilator_ref"; \
	echo "[RUN] C910_SIM_MAX_CYCLE=$(C910_SIM_MAX_CYCLE) C910_WAVEFORM=1"; \
	echo "[LOG] Capturing output to: $$LOG_FILE"; \
	echo "[WAVEFORM] Will save FST to: $$WAVEFORM_FILE"; \
	if [ "$(LOG_ONLY_SIM)" != "0" ]; then \
		C910_SIM_MAX_CYCLE=$(C910_SIM_MAX_CYCLE) C910_WAVEFORM=1 C910_WAVEFORM_PATH="$$WAVEFORM_FILE" \
		$(MAKE) --no-print-directory -C $(C910_SMART_RUN_DIR) runcase \
			CASE=$$CASE_NAME SIM=verilator_ref \
			C910_SIM_MAX_CYCLE=$(C910_SIM_MAX_CYCLE) C910_WAVEFORM=1 \
			BUILD_DIR="$(abspath $(C910_WORK_DIR))" \
			CODE_BASE_PATH="$${CODE_BASE_PATH:-$(C910_SMART_CODE_BASE)}" \
			TOOL_EXTENSION="$$TOOL_EXTENSION" \
			VERILATOR="$(VERILATOR)" \
			PYTHON="$(PYTHON)" 2>&1 | \
			tee >(awk 'f{print} index($$0,"obj_dir/Vsim_top"){f=1; next}' > "$$LOG_FILE"); \
	else \
		C910_SIM_MAX_CYCLE=$(C910_SIM_MAX_CYCLE) C910_WAVEFORM=1 C910_WAVEFORM_PATH="$$WAVEFORM_FILE" \
		$(MAKE) --no-print-directory -C $(C910_SMART_RUN_DIR) runcase \
			CASE=$$CASE_NAME SIM=verilator_ref \
			C910_SIM_MAX_CYCLE=$(C910_SIM_MAX_CYCLE) C910_WAVEFORM=1 \
			BUILD_DIR="$(abspath $(C910_WORK_DIR))" \
			CODE_BASE_PATH="$${CODE_BASE_PATH:-$(C910_SMART_CODE_BASE)}" \
			TOOL_EXTENSION="$$TOOL_EXTENSION" \
			VERILATOR="$(VERILATOR)" \
			PYTHON="$(PYTHON)" 2>&1 | tee "$$LOG_FILE"; \
	fi

# XiangShan: generate sim-verilog
$(XS_SIM_TOP_V):
	@echo "[RUN] Generating XiangShan sim-verilog into $(XS_RTL_BUILD_ABS)..."
	@mkdir -p "$(XS_LOG_DIR_ABS)"
	@mkdir -p "$(XS_ROOT)/build"
	@$(eval LOG_FILE := $(XS_LOG_DIR_ABS)/xs_simverilog_$(RUN_ID).log)
	@echo "[LOG] Recording sim-verilog command to: $(LOG_FILE)"
	@printf '' > "$(LOG_FILE)"
	@echo "[CMD] $(MAKE) -C $(XS_ROOT) sim-verilog BUILD_DIR=$(XS_RTL_BUILD_ABS) NUM_CORES=$(XS_NUM_CORES) RTL_SUFFIX=$(XS_RTL_SUFFIX)" | tee -a "$(LOG_FILE)"
	NOOP_HOME=$(XS_NOOP_HOME) $(MAKE) -C $(XS_ROOT) sim-verilog \
		BUILD_DIR=$(XS_RTL_BUILD_ABS) \
		NUM_CORES=$(XS_NUM_CORES) \
		RTL_SUFFIX=$(XS_RTL_SUFFIX)

xs_rtl: $(XS_SIM_TOP_V)

xs_gsim_rtl:
	@echo "[RUN] Generating XiangShan GSIM sim-verilog into $(XS_RTL_BUILD_ABS)..."
	@mkdir -p "$(XS_LOG_DIR_ABS)"
	@mkdir -p "$(XS_ROOT)/build"
	@$(eval LOG_FILE := $(XS_LOG_DIR_ABS)/xs_gsim_simverilog_$(RUN_ID).log)
	@echo "[LOG] Recording GSIM sim-verilog command to: $(LOG_FILE)"
	@printf '' > "$(LOG_FILE)"
	@FORCE_FLAG="$(if $(wildcard $(XS_DIFFTEST_GSIM_EXTMODULE)),,-B)"; \
		echo "[CMD] $(MAKE) $$FORCE_FLAG -C $(XS_ROOT) sim-verilog BUILD_DIR=$(XS_RTL_BUILD_ABS) NUM_CORES=$(XS_NUM_CORES) RTL_SUFFIX=$(XS_RTL_SUFFIX) GSIM=1" | tee -a "$(LOG_FILE)"; \
		NOOP_HOME=$(XS_NOOP_HOME) $(MAKE) $$FORCE_FLAG -C "$(XS_ROOT)" sim-verilog \
			BUILD_DIR="$(XS_RTL_BUILD_ABS)" \
			NUM_CORES="$(XS_NUM_CORES)" \
			RTL_SUFFIX="$(XS_RTL_SUFFIX)" \
			GSIM=1
	@if [ ! -f "$(XS_DIFFTEST_GSIM_EXTMODULE)" ]; then \
		echo "[FAIL] xs gsim sim-verilog: missing generated extmodule $(XS_DIFFTEST_GSIM_EXTMODULE)"; \
		exit 1; \
	fi

$(XS_WOLF_FILELIST_ABS): $(XS_SIM_TOP_V)
	@mkdir -p "$(dir $@)"
	@{ \
		find "$(XS_RTL_DIR_ABS)" -type f -name "*.sv" -o -type f -name "*.v"; \
		find "$(XS_VSRC_DIR_ABS)" -type f -name "*.sv" -o -type f -name "*.v"; \
	} | LC_ALL=C sort > "$@"

xs_wolf_filelist: $(XS_WOLF_FILELIST_ABS)

XS_WOLF_DEPS := py_install

xs_wolf_emit: $(XS_WOLF_FILELIST_ABS) $(XS_WOLF_DEPS)
	@if [ ! -f "$(XS_DIFFTEST_MACROS)" ]; then \
		$(MAKE) --no-print-directory -B xs_rtl; \
	fi
	@mkdir -p "$(XS_WOLF_REPCUT_EMIT_DIR_ABS)"
	@mkdir -p "$(XS_LOG_DIR_ABS)"
	@$(eval RUN_ID := $(RUN_ID))
	@$(eval XS_BUILD_LOG_FILE := $(XS_LOG_DIR_ABS)/xs_wolf_build_$(RUN_ID).log)
	@$(eval XS_READ_ARGS_FILE := $(XS_WOLF_EMIT_DIR_ABS)/wolvrix_read_args.txt)
	@echo "[LOG] Capturing wolf emit output to: $(XS_BUILD_LOG_FILE)"
	@printf '' > "$(XS_BUILD_LOG_FILE)"
	@printf '' > "$(XS_READ_ARGS_FILE)"
	@printf "%s\n" $(XS_WOLF_INCLUDE_FLAGS) $(XS_WOLF_DEFINE_FLAGS) >> "$(XS_READ_ARGS_FILE)"
	@{ \
		echo "[CMD] $(PYTHON) $(XS_WOLVRIX_SCRIPT) $(XS_WOLF_FILELIST_ABS) $(XS_SIM_TOP) $(XS_WOLF_EMIT_ABS) $(XS_WOLF_JSON) $(XS_READ_ARGS_FILE) $(WOLF_LOG)"; \
		$(PYTHON) $(XS_WOLVRIX_SCRIPT) \
			$(XS_WOLF_FILELIST_ABS) \
			$(XS_SIM_TOP) \
			$(XS_WOLF_EMIT_ABS) \
			$(XS_WOLF_JSON) \
			$(XS_READ_ARGS_FILE) \
			$(WOLF_LOG); \
	} 2>&1 | tee -a "$(XS_BUILD_LOG_FILE)"

xs_wolf_hier_json: $(XS_WOLF_FILELIST_ABS) $(XS_WOLF_DEPS)
	@if [ ! -f "$(XS_DIFFTEST_MACROS)" ]; then \
		$(MAKE) --no-print-directory -B xs_rtl; \
	fi
	@mkdir -p "$(XS_WOLF_EMIT_DIR_ABS)"
	@mkdir -p "$(XS_LOG_DIR_ABS)"
	@$(eval RUN_ID := $(RUN_ID))
	@$(eval XS_BUILD_LOG_FILE := $(XS_LOG_DIR_ABS)/xs_wolf_hier_json_$(RUN_ID).log)
	@$(eval XS_READ_ARGS_FILE := $(XS_WOLF_EMIT_DIR_ABS)/wolvrix_read_args.txt)
	@echo "[LOG] Capturing hierarchical wolf json output to: $(XS_BUILD_LOG_FILE)"
	@printf '' > "$(XS_BUILD_LOG_FILE)"
	@printf '' > "$(XS_READ_ARGS_FILE)"
	@printf "%s\n" $(XS_WOLF_INCLUDE_FLAGS) $(XS_WOLF_DEFINE_FLAGS) >> "$(XS_READ_ARGS_FILE)"
	@{ \
		echo "[CMD] $(PYTHON) $(XS_WOLVRIX_HIER_JSON_SCRIPT) $(XS_WOLF_FILELIST_ABS) $(XS_SIM_TOP) $(XS_WOLF_HIER_JSON_ABS) $(XS_READ_ARGS_FILE) $(if $(filter 1,$(XS_WOLF_HIER_JSON_ROUNDTRIP)),--roundtrip,) $(if $(filter 1,$(XS_WOLF_HIER_JSON_SKIP_SAFE_PASSES)),--skip-safe-passes,) --log-level $(WOLF_LOG)"; \
		$(PYTHON) $(XS_WOLVRIX_HIER_JSON_SCRIPT) \
			$(XS_WOLF_FILELIST_ABS) \
			$(XS_SIM_TOP) \
			$(XS_WOLF_HIER_JSON_ABS) \
			$(XS_READ_ARGS_FILE) \
			$(if $(filter 1,$(XS_WOLF_HIER_JSON_ROUNDTRIP)),--roundtrip,) \
			$(if $(filter 1,$(XS_WOLF_HIER_JSON_SKIP_SAFE_PASSES)),--skip-safe-passes,) \
			--log-level $(WOLF_LOG); \
	} 2>&1 | tee -a "$(XS_BUILD_LOG_FILE)"

XS_GRHSIM_SITE_PGO ?= off
ifneq ($(strip $(PGO_WORKLOAD)),)
ifneq ($(filter-out off,$(strip $(XS_GRHSIM_SITE_PGO))),)
xs_wolf_grhsim_emit: private export WOLVRIX_GRHSIM_CHANGE_SITE_PGO := 1
endif
endif
xs_wolf_grhsim_emit: $(XS_WOLF_FILELIST_ABS) $(XS_WOLF_DEPS)
	@if [ ! -f "$(XS_DIFFTEST_MACROS)" ]; then \
		$(MAKE) --no-print-directory -B xs_rtl; \
	fi
	@rm -rf "$(XS_WOLF_GRHSIM_EMIT_DIR_ABS)"
	@mkdir -p "$(XS_WOLF_GRHSIM_EMIT_DIR_ABS)"
	@mkdir -p "$(dir $(XS_WOLF_GRHSIM_POST_STATS_JSON_ABS))"
	@mkdir -p "$(dir $(XS_WOLF_GRHSIM_PRE_REG_TO_MEM_JSON_ABS))"
	@mkdir -p "$(XS_LOG_DIR_ABS)"
	@$(eval RUN_ID := $(RUN_ID))
	@$(eval XS_BUILD_LOG_FILE := $(XS_LOG_DIR_ABS)/xs_wolf_grhsim_build_$(RUN_ID).log)
	@$(eval XS_READ_ARGS_FILE := $(XS_WOLF_GRHSIM_EMIT_DIR_ABS)/wolvrix_read_args.txt)
	@echo "[LOG] Capturing wolf grhsim emit output to: $(XS_BUILD_LOG_FILE)"
	@printf '' > "$(XS_BUILD_LOG_FILE)"
	@printf '' > "$(XS_READ_ARGS_FILE)"
	@printf "%s\n" $(XS_WOLF_INCLUDE_FLAGS) $(XS_WOLF_DEFINE_FLAGS) >> "$(XS_READ_ARGS_FILE)"
	@set -o pipefail; { \
		echo "[CMD] WOLVRIX_XS_GRHSIM_ACCUMULATE_BANK=$(XS_WOLF_GRHSIM_BANK_ENABLED) WOLVRIX_XS_GRHSIM_RESUME_FROM_PRE_REG_TO_MEM_JSON=$(XS_WOLF_GRHSIM_RESUME_FROM_PRE_REG_TO_MEM_JSON) WOLVRIX_XS_GRHSIM_PRE_REG_TO_MEM_JSON=$(XS_WOLF_GRHSIM_PRE_REG_TO_MEM_JSON_ABS) WOLVRIX_XS_GRHSIM_ENABLE_STATS=$(XS_WOLF_GRHSIM_ENABLE_STATS) WOLVRIX_XS_GRHSIM_RESUME_FROM_STATS_JSON=$(XS_WOLF_GRHSIM_RESUME_FROM_STATS_JSON) WOLVRIX_XS_GRHSIM_POST_STATS_JSON=$(XS_WOLF_GRHSIM_POST_STATS_JSON_ABS) $(XS_WOLF_GRHSIM_COMPUTE_CAP_ENV) WOLVRIX_XS_GRHSIM_MAX_OP_IN_COMMIT_SUPERNODE=$(if $(XS_WOLF_GRHSIM_MAX_OP_IN_COMMIT_SUPERNODE_OVERRIDE),$(XS_WOLF_GRHSIM_MAX_OP_IN_COMMIT_SUPERNODE_OVERRIDE),cpp-default) WOLVRIX_XS_GRHSIM_SCHED_BATCH_TARGET_COUNT=$(XS_WOLF_GRHSIM_SCHED_BATCH_TARGET_COUNT) WOLVRIX_XS_GRHSIM_EMIT_PARALLELISM=$(XS_WOLF_GRHSIM_EMIT_PARALLELISM) $(PYTHON) $(XS_WOLVRIX_GRHSIM_SCRIPT) $(XS_WOLF_FILELIST_ABS) $(XS_SIM_TOP) $(XS_WOLF_GRHSIM_EMIT_DIR_ABS) $(XS_WOLF_GRHSIM_JSON) $(XS_READ_ARGS_FILE) $(WOLF_LOG) --waveform $(if $(filter 1,$(WOLVRIX_GRHSIM_WAVEFORM)),declared-symbols,off) --perf $(if $(filter 1,$(WOLVRIX_GRHSIM_PERF)),eval,off)"; \
		WOLVRIX_XS_GRHSIM_RESUME_FROM_PRE_REG_TO_MEM_JSON="$(XS_WOLF_GRHSIM_RESUME_FROM_PRE_REG_TO_MEM_JSON)" \
		WOLVRIX_XS_GRHSIM_ACCUMULATE_BANK="$(XS_WOLF_GRHSIM_BANK_ENABLED)" \
		WOLVRIX_XS_GRHSIM_PRE_REG_TO_MEM_JSON="$(XS_WOLF_GRHSIM_PRE_REG_TO_MEM_JSON_ABS)" \
		WOLVRIX_XS_GRHSIM_ENABLE_STATS="$(XS_WOLF_GRHSIM_ENABLE_STATS)" \
		WOLVRIX_XS_GRHSIM_RESUME_FROM_STATS_JSON="$(XS_WOLF_GRHSIM_RESUME_FROM_STATS_JSON)" \
		WOLVRIX_XS_GRHSIM_POST_STATS_JSON="$(XS_WOLF_GRHSIM_POST_STATS_JSON_ABS)" \
		$(XS_WOLF_GRHSIM_COMPUTE_CAP_ENV) \
		$(if $(XS_WOLF_GRHSIM_MAX_OP_IN_COMMIT_SUPERNODE_OVERRIDE),WOLVRIX_XS_GRHSIM_MAX_OP_IN_COMMIT_SUPERNODE="$(XS_WOLF_GRHSIM_MAX_OP_IN_COMMIT_SUPERNODE_OVERRIDE)" )WOLVRIX_XS_GRHSIM_SCHED_BATCH_MAX_OPS="$(XS_WOLF_GRHSIM_SCHED_BATCH_MAX_OPS)" \
		WOLVRIX_XS_GRHSIM_SCHED_BATCH_MAX_ESTIMATED_LINES="$(XS_WOLF_GRHSIM_SCHED_BATCH_MAX_ESTIMATED_LINES)" \
		WOLVRIX_XS_GRHSIM_SCHED_BATCH_TARGET_COUNT="$(XS_WOLF_GRHSIM_SCHED_BATCH_TARGET_COUNT)" \
		WOLVRIX_XS_GRHSIM_SCHED_BATCHES_PER_CPP="$(XS_WOLF_GRHSIM_SCHED_BATCHES_PER_CPP)" \
		WOLVRIX_XS_GRHSIM_EMIT_PARALLELISM="$(XS_WOLF_GRHSIM_EMIT_PARALLELISM)" \
		$(PYTHON) $(XS_WOLVRIX_GRHSIM_SCRIPT) \
			$(XS_WOLF_FILELIST_ABS) \
			$(XS_SIM_TOP) \
			$(XS_WOLF_GRHSIM_EMIT_DIR_ABS) \
			$(XS_WOLF_GRHSIM_JSON) \
			$(XS_READ_ARGS_FILE) \
			$(WOLF_LOG) \
			--waveform $(if $(filter 1,$(WOLVRIX_GRHSIM_WAVEFORM)),declared-symbols,off) \
			--perf $(if $(filter 1,$(WOLVRIX_GRHSIM_PERF)),eval,off); \
	} 2>&1 | tee -a "$(XS_BUILD_LOG_FILE)"; \
	status=$$?; \
	echo "[EXIT] xs_wolf_grhsim_emit $$status" | tee -a "$(XS_BUILD_LOG_FILE)"; \
	exit $$status

run_xs_repcut: py_install
	@if [ ! -f "$(XS_WOLF_JSON)" ]; then \
		echo "[FAIL] xs repcut: missing json $(XS_WOLF_JSON)"; \
		exit 1; \
	fi
	@if [ -d "$(XS_REPCUT_LEGACY_EMU_DIR_ABS)" ]; then \
		echo "[CLEAN] Removing stale legacy repcut emu dir: $(XS_REPCUT_LEGACY_EMU_DIR_ABS)"; \
		rm -rf "$(XS_REPCUT_LEGACY_EMU_DIR_ABS)"; \
	fi
	@mkdir -p "$(XS_WOLF_REPCUT_EMIT_DIR_ABS)"
	@mkdir -p "$(XS_REPCUT_BUILD_ABS)"
	@mkdir -p "$(XS_REPCUT_WORK_DIR_ABS)"
	@mkdir -p "$(XS_REPCUT_LOG_DIR_ABS)"
	@$(eval XS_REPCUT_LOG_FILE := $(XS_REPCUT_LOG_DIR_ABS)/xs_repcut_$(RUN_ID).log)
	@echo "[RUN] xs repcut"
	@echo "[LOG] repcut: $(XS_REPCUT_LOG_FILE)"
	@echo "[CMD] XS_REPCUT_WEIGHT_MODE=$(XS_REPCUT_WEIGHT_MODE) XS_REPCUT_COST_MODEL=$(XS_REPCUT_COST_MODEL) XS_REPCUT_MEMORY_WRITE_COALESCE=$(XS_REPCUT_MEMORY_WRITE_COALESCE) XS_REPCUT_REG_TO_MEM=$(XS_REPCUT_REG_TO_MEM) XS_REPCUT_REG_TO_MEM_PROFITABILITY_FILTER=$(XS_REPCUT_REG_TO_MEM_PROFITABILITY_FILTER) $(PYTHON) $(XS_WOLVRIX_REPCUT_SCRIPT) $(XS_WOLF_JSON) $(XS_WOLF_REPCUT_JSON) $(XS_REPCUT_WORK_DIR_ABS) $(WOLF_LOG)"
	@set -o pipefail; XS_REPCUT_WEIGHT_MODE="$(XS_REPCUT_WEIGHT_MODE)" XS_REPCUT_COST_MODEL="$(XS_REPCUT_COST_MODEL)" XS_REPCUT_MEMORY_WRITE_COALESCE="$(XS_REPCUT_MEMORY_WRITE_COALESCE)" XS_REPCUT_REG_TO_MEM="$(XS_REPCUT_REG_TO_MEM)" XS_REPCUT_REG_TO_MEM_PROFITABILITY_FILTER="$(XS_REPCUT_REG_TO_MEM_PROFITABILITY_FILTER)" $(PYTHON) $(XS_WOLVRIX_REPCUT_SCRIPT) \
		$(XS_WOLF_JSON) \
		$(XS_WOLF_REPCUT_JSON) \
		$(XS_REPCUT_WORK_DIR_ABS) \
		$(WOLF_LOG) \
		2>&1 | tee "$(XS_REPCUT_LOG_FILE)"
	@if [ ! -f "$(XS_WOLF_REPCUT_EMIT_ABS)" ]; then \
		echo "[FAIL] xs repcut: missing emitted top sv $(XS_WOLF_REPCUT_EMIT_ABS)"; \
		exit 1; \
	fi
	@$(eval XS_REPCUT_BUILD_LOG_FILE := $(XS_REPCUT_LOG_DIR_ABS)/xs_repcut_build_$(RUN_ID).log)
	@echo "[RUN] Building XiangShan repcut emu..."
	@echo "[LOG] repcut build: $(XS_REPCUT_BUILD_LOG_FILE)"
	@printf '' > "$(XS_REPCUT_BUILD_LOG_FILE)"
	@echo "[CLEAN] Removing stale verilator-compile: $(XS_REPCUT_BUILD_ABS)/verilator-compile" | tee -a "$(XS_REPCUT_BUILD_LOG_FILE)"
	@rm -rf "$(XS_REPCUT_BUILD_ABS)/verilator-compile"
	@echo "[CMD] NOOP_HOME=$(XS_NOOP_HOME) $(MAKE) -C $(XS_ROOT)/difftest emu BUILD_DIR=$(XS_REPCUT_BUILD_ABS) GEN_CSRC_DIR=$(XS_DIFFTEST_GEN_DIR_ABS) GEN_VSRC_DIR=$(XS_DIFFTEST_GEN_DIR_ABS) RTL_DIR=$(XS_WOLF_REPCUT_EMIT_DIR_ABS) SIM_TOP_V=$(XS_WOLF_REPCUT_EMIT_ABS) NUM_CORES=$(XS_NUM_CORES) RTL_SUFFIX=$(XS_RTL_SUFFIX) EMU_THREADS=$(XS_EMU_THREADS) VM_BUILD_JOBS=$(XS_VM_BUILD_JOBS) EMU_RANDOMIZE=0 SIM_VFLAGS=\"$(XS_SIM_VFLAGS)\" WITH_CHISELDB=$(XS_WITH_CHISELDB) WITH_CONSTANTIN=$(XS_WITH_CONSTANTIN) SIM_VSRC= $(if $(filter 1,$(XS_WAVEFORM)),EMU_TRACE=fst,)" | tee -a "$(XS_REPCUT_BUILD_LOG_FILE)"
	@set -o pipefail; NOOP_HOME=$(XS_NOOP_HOME) $(MAKE) -C $(XS_ROOT)/difftest emu \
		BUILD_DIR=$(XS_REPCUT_BUILD_ABS) \
		GEN_CSRC_DIR=$(XS_DIFFTEST_GEN_DIR_ABS) \
		GEN_VSRC_DIR=$(XS_DIFFTEST_GEN_DIR_ABS) \
		RTL_DIR=$(XS_WOLF_REPCUT_EMIT_DIR_ABS) \
		SIM_TOP_V=$(XS_WOLF_REPCUT_EMIT_ABS) \
		NUM_CORES=$(XS_NUM_CORES) \
		RTL_SUFFIX=$(XS_RTL_SUFFIX) \
		EMU_THREADS=$(XS_EMU_THREADS) \
		VM_BUILD_JOBS=$(XS_VM_BUILD_JOBS) \
		EMU_RANDOMIZE=0 \
		SIM_VFLAGS="$(XS_SIM_VFLAGS)" \
		WITH_CHISELDB=$(XS_WITH_CHISELDB) \
		WITH_CONSTANTIN=$(XS_WITH_CONSTANTIN) \
		SIM_VSRC= \
		$(if $(filter 1,$(XS_WAVEFORM)),EMU_TRACE=fst,) \
		2>&1 | tee -a "$(XS_REPCUT_BUILD_LOG_FILE)"
	@if [ ! -x "$(XS_REPCUT_BUILD_ABS)/emu" ]; then \
		echo "[FAIL] xs repcut: emu build did not produce executable $(XS_REPCUT_BUILD_ABS)/emu"; \
		exit 1; \
	fi
	@RUN_ID="$(if $(RUN_ID),$(RUN_ID),$$(date +%Y%m%d_%H%M%S))"; \
		REPCUT_RUN_LOG="$(XS_REPCUT_LOG_DIR_ABS)/xs_repcut_$${RUN_ID}.log"; \
		REPCUT_WAVEFORM="$(XS_WAVEFORM_DIR_ABS)/xs_repcut_$${RUN_ID}.fst"; \
		printf '' > "$$REPCUT_RUN_LOG"; \
		echo "[RUN] xs repcut emu"; \
		echo "[RUN] XS_SIM_MAX_CYCLE=$(XS_SIM_MAX_CYCLE) XS_WAVEFORM=$(XS_WAVEFORM) XS_WAVEFORM_FULL=$(XS_WAVEFORM_FULL)"; \
		echo "[LOG] repcut run: $$REPCUT_RUN_LOG"; \
		if [ "$(XS_WAVEFORM)" = "1" ]; then \
			echo "[WAVEFORM] repcut: $$REPCUT_WAVEFORM"; \
		fi; \
		echo "[CMD] cd $(XS_REPCUT_BUILD_ABS) && $(XS_EMU_PREFIX) ./emu -i $(XS_ROOT_ABS)/ready-to-run/coremark-2-iteration.bin --diff $(XS_ROOT_ABS)/ready-to-run/riscv64-nemu-interpreter-so -b 0 $(if $(filter 1,$(XS_WAVEFORM_FULL)),-e -1,-e 0) $(if $(filter-out 0,$(XS_SIM_MAX_CYCLE)),-C $(XS_SIM_MAX_CYCLE),) $(XS_RAM_TRACE_ARGS) $(if $(filter 1,$(XS_WAVEFORM)),$(if $(filter 1,$(XS_WAVEFORM_FULL)),--dump-wave-full,--dump-wave),) $(if $(filter 1,$(XS_WAVEFORM))$(XS_WAVEFORM_PATH),--wave-path $$REPCUT_WAVEFORM,)"; \
		set -o pipefail; cd "$(XS_REPCUT_BUILD_ABS)" && $(XS_EMU_PREFIX) ./emu \
			-i "$(XS_ROOT_ABS)/ready-to-run/coremark-2-iteration.bin" \
			--diff "$(XS_ROOT_ABS)/ready-to-run/riscv64-nemu-interpreter-so" \
			-b 0 $(if $(filter 1,$(XS_WAVEFORM_FULL)),-e -1,-e 0) \
			$(if $(filter-out 0,$(XS_SIM_MAX_CYCLE)),-C $(XS_SIM_MAX_CYCLE),) \
			$(XS_RAM_TRACE_ARGS) \
			$(if $(filter 1,$(XS_WAVEFORM)),$(if $(filter 1,$(XS_WAVEFORM_FULL)),--dump-wave-full,--dump-wave),) \
			$(if $(filter 1,$(XS_WAVEFORM))$(XS_WAVEFORM_PATH),--wave-path $$REPCUT_WAVEFORM,) \
			2>&1 | tee "$$REPCUT_RUN_LOG"

run_xs_repcut_partitioned_smoke: py_install
	@if [ ! -f "$(XS_WOLF_JSON)" ]; then \
		echo "[FAIL] xs repcut partitioned: missing json $(XS_WOLF_JSON)"; \
		exit 1; \
	fi
	@mkdir -p "$(XS_WOLF_REPCUT_EMIT_DIR_ABS)"
	@mkdir -p "$(XS_WOLF_REPCUT_PACKAGE_DIR_ABS)"
	@mkdir -p "$(XS_REPCUT_BUILD_ABS)"
	@mkdir -p "$(XS_REPCUT_WORK_DIR_ABS)"
	@mkdir -p "$(XS_REPCUT_EMU_BUILD_ABS)"
	@mkdir -p "$(XS_REPCUT_LOG_DIR_ABS)"
	@$(eval XS_REPCUT_LOG_FILE := $(XS_REPCUT_LOG_DIR_ABS)/xs_repcut_partitioned_$(RUN_ID).log)
	@echo "[RUN] xs repcut partitioned package"
	@echo "[LOG] repcut partitioned: $(XS_REPCUT_LOG_FILE)"
	@echo "[CMD] XS_REPCUT_WEIGHT_MODE=$(XS_REPCUT_WEIGHT_MODE) XS_REPCUT_COST_MODEL=$(XS_REPCUT_COST_MODEL) XS_REPCUT_MEMORY_WRITE_COALESCE=$(XS_REPCUT_MEMORY_WRITE_COALESCE) XS_REPCUT_REG_TO_MEM=$(XS_REPCUT_REG_TO_MEM) XS_REPCUT_REG_TO_MEM_PROFITABILITY_FILTER=$(XS_REPCUT_REG_TO_MEM_PROFITABILITY_FILTER) $(PYTHON) $(XS_WOLVRIX_REPCUT_SCRIPT) $(XS_WOLF_JSON) $(XS_WOLF_REPCUT_JSON) $(XS_REPCUT_WORK_DIR_ABS) $(WOLF_LOG) $(XS_WOLF_REPCUT_PACKAGE_DIR_ABS)"
	@set -o pipefail; XS_REPCUT_WEIGHT_MODE="$(XS_REPCUT_WEIGHT_MODE)" XS_REPCUT_COST_MODEL="$(XS_REPCUT_COST_MODEL)" XS_REPCUT_MEMORY_WRITE_COALESCE="$(XS_REPCUT_MEMORY_WRITE_COALESCE)" XS_REPCUT_REG_TO_MEM="$(XS_REPCUT_REG_TO_MEM)" XS_REPCUT_REG_TO_MEM_PROFITABILITY_FILTER="$(XS_REPCUT_REG_TO_MEM_PROFITABILITY_FILTER)" $(PYTHON) $(XS_WOLVRIX_REPCUT_SCRIPT) \
		$(XS_WOLF_JSON) \
		$(XS_WOLF_REPCUT_JSON) \
		$(XS_REPCUT_WORK_DIR_ABS) \
		$(WOLF_LOG) \
		$(XS_WOLF_REPCUT_PACKAGE_DIR_ABS) \
		2>&1 | tee "$(XS_REPCUT_LOG_FILE)"
	@$(eval XS_REPCUT_PACKAGE_BUILD_LOG_FILE := $(XS_REPCUT_LOG_DIR_ABS)/xs_repcut_partitioned_build_$(RUN_ID).log)
	@echo "[RUN] Building repcut partitioned smoke package..."
	@echo "[LOG] repcut partitioned build: $(XS_REPCUT_PACKAGE_BUILD_LOG_FILE)"
	@printf '' > "$(XS_REPCUT_PACKAGE_BUILD_LOG_FILE)"
	@echo "[CMD] $(MAKE) -C $(XS_WOLF_REPCUT_PACKAGE_DIR_ABS) -j$$(nproc)" | tee -a "$(XS_REPCUT_PACKAGE_BUILD_LOG_FILE)"
	@set -o pipefail; $(MAKE) -C "$(XS_WOLF_REPCUT_PACKAGE_DIR_ABS)" -j"$$(nproc)" \
		2>&1 | tee -a "$(XS_REPCUT_PACKAGE_BUILD_LOG_FILE)"
	@if [ ! -x "$(XS_WOLF_REPCUT_PACKAGE_DIR_ABS)/build/partitioned-smoke" ]; then \
		echo "[FAIL] xs repcut partitioned: missing smoke binary $(XS_WOLF_REPCUT_PACKAGE_DIR_ABS)/build/partitioned-smoke"; \
		exit 1; \
	fi
	@$(eval XS_REPCUT_PACKAGE_RUN_LOG_FILE := $(XS_REPCUT_LOG_DIR_ABS)/xs_repcut_partitioned_run_$(RUN_ID).log)
	@echo "[RUN] repcut partitioned smoke binary"
	@echo "[LOG] repcut partitioned run: $(XS_REPCUT_PACKAGE_RUN_LOG_FILE)"
	@printf '' > "$(XS_REPCUT_PACKAGE_RUN_LOG_FILE)"
	@echo "[CMD] $(XS_WOLF_REPCUT_PACKAGE_DIR_ABS)/build/partitioned-smoke" | tee -a "$(XS_REPCUT_PACKAGE_RUN_LOG_FILE)"
	@set -o pipefail; "$(XS_WOLF_REPCUT_PACKAGE_DIR_ABS)/build/partitioned-smoke" \
		2>&1 | tee -a "$(XS_REPCUT_PACKAGE_RUN_LOG_FILE)"

run_xs_repcut run_xs_repcut_partitioned_smoke build_xs_repcut_verilator run_xs_repcut_verilator: override XS_REPCUT_BACKEND := verilator
build_xs_repcut_grhsim run_xs_repcut_grhsim: override XS_REPCUT_BACKEND := grhsim

build_xs_repcut_sim:
	@case "$(XS_REPCUT_BACKEND)" in \
		verilator|grhsim) $(MAKE) --no-print-directory build_xs_repcut_$(XS_REPCUT_BACKEND) ;; \
		*) echo "[FAIL] XS_REPCUT_BACKEND must be verilator or grhsim"; exit 1 ;; \
	esac

run_xs_repcut_sim:
	@case "$(XS_REPCUT_BACKEND)" in \
		verilator|grhsim) $(MAKE) --no-print-directory run_xs_repcut_$(XS_REPCUT_BACKEND) ;; \
		*) echo "[FAIL] XS_REPCUT_BACKEND must be verilator or grhsim"; exit 1 ;; \
	esac

build_xs_repcut_verilator:
	@echo "[RUN] Installing Wolvrix for XiangShan repcut emu via scikit-build-core..."
	@$(MAKE) --no-print-directory py_install
	@if [ "$(XS_WAVEFORM)" != "0" ] || [ "$(XS_WAVEFORM_FULL)" != "0" ]; then \
		echo "[FAIL] xs verilator repcut: waveform is not supported in partitioned backend yet"; \
		exit 1; \
	fi
	@if [ ! -f "$(XS_WOLF_JSON)" ]; then \
		echo "[FAIL] xs verilator repcut: missing json $(XS_WOLF_JSON)"; \
		exit 1; \
	fi
	@mkdir -p "$(XS_REPCUT_LOG_DIR_ABS)"
	@echo "[CLEAN] Removing stale repcut package/work/emu build dirs"
	@rm -rf "$(XS_WOLF_REPCUT_EMIT_DIR_ABS)" \
		"$(XS_WOLF_REPCUT_PACKAGE_DIR_ABS)" \
		"$(XS_REPCUT_WORK_DIR_ABS)" \
		"$(XS_REPCUT_EMU_BUILD_ABS)"
	@mkdir -p "$(XS_WOLF_REPCUT_EMIT_DIR_ABS)"
	@mkdir -p "$(XS_WOLF_REPCUT_PACKAGE_DIR_ABS)"
	@mkdir -p "$(XS_REPCUT_BUILD_ABS)"
	@mkdir -p "$(XS_REPCUT_WORK_DIR_ABS)"
	@mkdir -p "$(XS_REPCUT_EMU_BUILD_ABS)"
	@$(eval XS_REPCUT_LOG_FILE := $(XS_REPCUT_LOG_DIR_ABS)/xs_verilator_repcut_$(RUN_ID).log)
	@echo "[RUN] xs verilator repcut package"
	@echo "[LOG] xs verilator repcut: $(XS_REPCUT_LOG_FILE)"
	@echo "[CMD] XS_REPCUT_WEIGHT_MODE=$(XS_REPCUT_WEIGHT_MODE) XS_REPCUT_COST_MODEL=$(XS_REPCUT_COST_MODEL) XS_REPCUT_MEMORY_WRITE_COALESCE=$(XS_REPCUT_MEMORY_WRITE_COALESCE) XS_REPCUT_REG_TO_MEM=$(XS_REPCUT_REG_TO_MEM) XS_REPCUT_REG_TO_MEM_PROFITABILITY_FILTER=$(XS_REPCUT_REG_TO_MEM_PROFITABILITY_FILTER) $(PYTHON) $(XS_WOLVRIX_REPCUT_SCRIPT) $(XS_WOLF_JSON) $(XS_WOLF_REPCUT_JSON) $(XS_REPCUT_WORK_DIR_ABS) $(WOLF_LOG) $(XS_WOLF_REPCUT_PACKAGE_DIR_ABS)"
	@set -o pipefail; XS_REPCUT_WEIGHT_MODE="$(XS_REPCUT_WEIGHT_MODE)" XS_REPCUT_COST_MODEL="$(XS_REPCUT_COST_MODEL)" XS_REPCUT_MEMORY_WRITE_COALESCE="$(XS_REPCUT_MEMORY_WRITE_COALESCE)" XS_REPCUT_REG_TO_MEM="$(XS_REPCUT_REG_TO_MEM)" XS_REPCUT_REG_TO_MEM_PROFITABILITY_FILTER="$(XS_REPCUT_REG_TO_MEM_PROFITABILITY_FILTER)" $(PYTHON) $(XS_WOLVRIX_REPCUT_SCRIPT) \
		$(XS_WOLF_JSON) \
		$(XS_WOLF_REPCUT_JSON) \
		$(XS_REPCUT_WORK_DIR_ABS) \
		$(WOLF_LOG) \
		$(XS_WOLF_REPCUT_PACKAGE_DIR_ABS) \
		2>&1 | tee "$(XS_REPCUT_LOG_FILE)"
	@$(eval XS_REPCUT_BUILD_LOG_FILE := $(XS_REPCUT_LOG_DIR_ABS)/xs_verilator_repcut_build_$(RUN_ID).log)
	@echo "[RUN] Building XiangShan repcut verilator emu..."
	@echo "[LOG] xs verilator repcut build: $(XS_REPCUT_BUILD_LOG_FILE)"
	@printf '' > "$(XS_REPCUT_BUILD_LOG_FILE)"
	@echo "[CMD] NOOP_HOME=$(XS_NOOP_HOME) $(MAKE) -C $(XS_ROOT)/difftest emu BUILD_DIR=$(XS_REPCUT_EMU_BUILD_ABS) GEN_CSRC_DIR=$(XS_DIFFTEST_GEN_DIR_ABS) GEN_VSRC_DIR=$(XS_DIFFTEST_GEN_DIR_ABS) RTL_DIR=$(XS_WOLF_REPCUT_EMIT_DIR_ABS) SIM_TOP_V=$(XS_WOLF_REPCUT_EMIT_ABS) NUM_CORES=$(XS_NUM_CORES) RTL_SUFFIX=$(XS_RTL_SUFFIX) EMU_THREADS=0 VM_BUILD_JOBS=$(XS_VM_BUILD_JOBS) EMU_RANDOMIZE=0 SIM_VFLAGS=\"$(XS_SIM_VFLAGS)\" WITH_CHISELDB=$(XS_WITH_CHISELDB) WITH_CONSTANTIN=$(XS_WITH_CONSTANTIN) WOLVRIX_PARTITIONED_PACKAGE_DIR=$(XS_WOLF_REPCUT_PACKAGE_DIR_ABS)" | tee -a "$(XS_REPCUT_BUILD_LOG_FILE)"
	@set -o pipefail; NOOP_HOME=$(XS_NOOP_HOME) $(MAKE) -C $(XS_ROOT)/difftest emu \
		BUILD_DIR=$(XS_REPCUT_EMU_BUILD_ABS) \
		GEN_CSRC_DIR=$(XS_DIFFTEST_GEN_DIR_ABS) \
		GEN_VSRC_DIR=$(XS_DIFFTEST_GEN_DIR_ABS) \
		RTL_DIR=$(XS_WOLF_REPCUT_EMIT_DIR_ABS) \
		SIM_TOP_V=$(XS_WOLF_REPCUT_EMIT_ABS) \
		NUM_CORES=$(XS_NUM_CORES) \
		RTL_SUFFIX=$(XS_RTL_SUFFIX) \
		EMU_THREADS=0 \
		VM_BUILD_JOBS=$(XS_VM_BUILD_JOBS) \
		EMU_RANDOMIZE=0 \
		SIM_VFLAGS="$(XS_SIM_VFLAGS)" \
		WITH_CHISELDB=$(XS_WITH_CHISELDB) \
		WITH_CONSTANTIN=$(XS_WITH_CONSTANTIN) \
		WOLVRIX_PARTITIONED_PACKAGE_DIR=$(XS_WOLF_REPCUT_PACKAGE_DIR_ABS) \
		2>&1 | tee -a "$(XS_REPCUT_BUILD_LOG_FILE)"
	@if [ ! -x "$(XS_REPCUT_EMU_BUILD_ABS)/emu" ]; then \
		echo "[FAIL] xs verilator repcut: emu build did not produce executable $(XS_REPCUT_EMU_BUILD_ABS)/emu"; \
		exit 1; \
	fi

run_xs_repcut_verilator:
	@if [ ! -x "$(XS_REPCUT_EMU_BUILD_ABS)/emu" ]; then \
		echo "[FAIL] xs verilator repcut: missing emu $(XS_REPCUT_EMU_BUILD_ABS)/emu; run 'make build_xs_repcut_verilator' first"; \
		exit 1; \
	fi
	@mkdir -p "$(XS_REPCUT_LOG_DIR_ABS)"
	@RUN_ID="$(if $(RUN_ID),$(RUN_ID),$$(date +%Y%m%d_%H%M%S))"; \
		REPCUT_RUN_LOG="$(XS_REPCUT_LOG_DIR_ABS)/xs_verilator_repcut_$${RUN_ID}.log"; \
		REPCUT_TIMING_JSONL="$(XS_REPCUT_LOG_DIR_ABS)/xs_verilator_repcut_$${RUN_ID}.timing.jsonl"; \
		printf '' > "$$REPCUT_RUN_LOG"; \
		echo "[RUN] xs verilator repcut emu"; \
		echo "[RUN] XS_SIM_MAX_CYCLE=$(XS_SIM_MAX_CYCLE) XS_EMU_THREADS=$(XS_EMU_THREADS) XS_REPCUT_STEP_TIMING=$(XS_REPCUT_STEP_TIMING)"; \
		echo "[LOG] xs verilator repcut run: $$REPCUT_RUN_LOG"; \
		echo "[LOG] xs verilator repcut timing: $$REPCUT_TIMING_JSONL"; \
		echo "[CMD] cd $(XS_REPCUT_EMU_BUILD_ABS) && XS_EMU_THREADS=$(XS_EMU_THREADS) XS_REPCUT_STEP_TIMING=$(XS_REPCUT_STEP_TIMING) WOLVI_REPCUT_TIMING_JSONL=$$REPCUT_TIMING_JSONL $(XS_EMU_PREFIX) ./emu -i $(XS_ROOT_ABS)/ready-to-run/coremark-2-iteration.bin --diff $(XS_ROOT_ABS)/ready-to-run/riscv64-nemu-interpreter-so -b 0 -e 0 $(if $(filter-out 0,$(XS_SIM_MAX_CYCLE)),-C $(XS_SIM_MAX_CYCLE),) $(XS_RAM_TRACE_ARGS)"; \
		set -o pipefail; cd "$(XS_REPCUT_EMU_BUILD_ABS)" && XS_EMU_THREADS="$(XS_EMU_THREADS)" XS_REPCUT_STEP_TIMING="$(XS_REPCUT_STEP_TIMING)" WOLVI_REPCUT_TIMING_JSONL="$$REPCUT_TIMING_JSONL" $(XS_EMU_PREFIX) ./emu \
			-i "$(XS_ROOT_ABS)/ready-to-run/coremark-2-iteration.bin" \
			--diff "$(XS_ROOT_ABS)/ready-to-run/riscv64-nemu-interpreter-so" \
			-b 0 \
			-e 0 \
			$(if $(filter-out 0,$(XS_SIM_MAX_CYCLE)),-C $(XS_SIM_MAX_CYCLE),) \
			$(XS_RAM_TRACE_ARGS) \
			2>&1 | tee "$$REPCUT_RUN_LOG"

xs_wolf_grhsim_repcut_emu xs_grhsim build_xs_repcut_grhsim:
	@$(PYTHON) "$(REPO_ROOT)/scripts/grhsim32.py" --bpu-model "$(XS_BPU_MODEL)" --rob-wb-meta-model "$(XS_ROB_WB_META_MODEL)" --ssit-valid-model "$(XS_SSIT_VALID_MODEL)" --dispatch-model "$(XS_DISPATCH_MODEL)" --diff-rat-model "$(XS_DIFF_RAT_MODEL)" --clean \
		--output "$(abspath $(XS_GRHSIM32_OUTPUT))" $(XS_TMP_SCRATCH_FLAG) $(XS_GRHSIM32_ARGS)

xs_wolf_grhsim_repcut_perf_emu xs_grhsim_perf build_xs_repcut_grhsim_perf:
	@$(PYTHON) "$(REPO_ROOT)/scripts/grhsim32.py" --bpu-model "$(XS_BPU_MODEL)" --rob-wb-meta-model "$(XS_ROB_WB_META_MODEL)" --ssit-valid-model "$(XS_SSIT_VALID_MODEL)" --dispatch-model "$(XS_DISPATCH_MODEL)" --diff-rat-model "$(XS_DIFF_RAT_MODEL)" --clean --performance \
		--output "$(abspath $(XS_GRHSIM32_PERF_OUTPUT))" $(XS_TMP_SCRATCH_FLAG) $(XS_GRHSIM32_PERF_ARGS)

XS_GRHSIM_CRITICAL_ARGS ?=
xs_wolf_grhsim_repcut_critical_path xs_grhsim_critical_path:
	@$(PYTHON) "$(REPO_ROOT)/scripts/grhsim_critical_path.py" run \
		--build "$(abspath $(XS_GRHSIM32_OUTPUT))" $(XS_GRHSIM_CRITICAL_ARGS)

xs_wolf_grhsim_repcut_plan grhsim32_plan:
	@$(PYTHON) "$(REPO_ROOT)/scripts/grhsim32.py" --bpu-model "$(XS_BPU_MODEL)" --rob-wb-meta-model "$(XS_ROB_WB_META_MODEL)" --ssit-valid-model "$(XS_SSIT_VALID_MODEL)" --dispatch-model "$(XS_DISPATCH_MODEL)" --diff-rat-model "$(XS_DIFF_RAT_MODEL)" --dry-run \
		--output "$(abspath $(XS_GRHSIM32_OUTPUT))" $(XS_TMP_SCRATCH_FLAG) $(XS_GRHSIM32_ARGS)

xs_wolf_grhsim_repcut_perf_plan grhsim32_perf_plan:
	@$(PYTHON) "$(REPO_ROOT)/scripts/grhsim32.py" --bpu-model "$(XS_BPU_MODEL)" --rob-wb-meta-model "$(XS_ROB_WB_META_MODEL)" --ssit-valid-model "$(XS_SSIT_VALID_MODEL)" --dispatch-model "$(XS_DISPATCH_MODEL)" --diff-rat-model "$(XS_DIFF_RAT_MODEL)" --dry-run --performance \
		--output "$(abspath $(XS_GRHSIM32_PERF_OUTPUT))" $(XS_TMP_SCRATCH_FLAG) $(XS_GRHSIM32_PERF_ARGS)

run_xs_wolf_grhsim_repcut_emu run_xs_repcut_grhsim:
	@$(PYTHON) "$(REPO_ROOT)/scripts/grhsim32.py" --bpu-model "$(XS_BPU_MODEL)" --rob-wb-meta-model "$(XS_ROB_WB_META_MODEL)" --ssit-valid-model "$(XS_SSIT_VALID_MODEL)" --dispatch-model "$(XS_DISPATCH_MODEL)" --diff-rat-model "$(XS_DIFF_RAT_MODEL)" --run-only \
		--output "$(abspath $(XS_GRHSIM32_OUTPUT))" $(XS_GRHSIM32_ARGS)

run_xs_wolf_grhsim_repcut_perf_emu run_xs_repcut_grhsim_perf:
	@$(PYTHON) "$(REPO_ROOT)/scripts/grhsim32.py" --bpu-model "$(XS_BPU_MODEL)" --rob-wb-meta-model "$(XS_ROB_WB_META_MODEL)" --ssit-valid-model "$(XS_SSIT_VALID_MODEL)" --dispatch-model "$(XS_DISPATCH_MODEL)" --diff-rat-model "$(XS_DIFF_RAT_MODEL)" --run-only --performance \
		--output "$(abspath $(XS_GRHSIM32_PERF_OUTPUT))" $(XS_GRHSIM32_PERF_ARGS)

xs_wolf_grhsim_repcut_g2f_emu xs_grhsim_g2f build_xs_repcut_grhsim_g2f:
	@$(MAKE) --no-print-directory xs_wolf_grhsim_repcut_emu \
		XS_BPU_MODEL="$(XS_G2F_BPU_MODEL)" \
		XS_ROB_WB_META_MODEL="$(XS_G2F_ROB_WB_META_MODEL)" \
		XS_SSIT_VALID_MODEL="$(XS_G2F_SSIT_VALID_MODEL)" \
		XS_DISPATCH_MODEL="$(XS_G2F_DISPATCH_MODEL)" \
		XS_DIFF_RAT_MODEL="$(XS_G2F_DIFF_RAT_MODEL)" \
		XS_GRHSIM32_OUTPUT="$(XS_GRHSIM32_G2F_OUTPUT)" \
		XS_GRHSIM32_ARGS="$(XS_G2F_PIPELINE_FLAGS) $(XS_G2F_ARGS)"

xs_wolf_grhsim_repcut_g2f_perf_emu xs_grhsim_g2f_perf build_xs_repcut_grhsim_g2f_perf:
	@$(MAKE) --no-print-directory xs_wolf_grhsim_repcut_perf_emu \
		XS_BPU_MODEL="$(XS_G2F_BPU_MODEL)" \
		XS_ROB_WB_META_MODEL="$(XS_G2F_ROB_WB_META_MODEL)" \
		XS_SSIT_VALID_MODEL="$(XS_G2F_SSIT_VALID_MODEL)" \
		XS_DISPATCH_MODEL="$(XS_G2F_DISPATCH_MODEL)" \
		XS_DIFF_RAT_MODEL="$(XS_G2F_DIFF_RAT_MODEL)" \
		XS_GRHSIM32_PERF_OUTPUT="$(XS_GRHSIM32_G2F_PERF_OUTPUT)" \
		XS_GRHSIM32_PERF_ARGS="$(XS_G2F_PIPELINE_FLAGS) $(XS_G2F_PERF_ARGS)"

xs_wolf_grhsim_repcut_g2f_build_only xs_grhsim_g2f_build:
	@$(MAKE) --no-print-directory xs_wolf_grhsim_repcut_perf_emu \
		XS_BPU_MODEL="$(XS_G2F_BPU_MODEL)" \
		XS_ROB_WB_META_MODEL="$(XS_G2F_ROB_WB_META_MODEL)" \
		XS_SSIT_VALID_MODEL="$(XS_G2F_SSIT_VALID_MODEL)" \
		XS_DISPATCH_MODEL="$(XS_G2F_DISPATCH_MODEL)" \
		XS_DIFF_RAT_MODEL="$(XS_G2F_DIFF_RAT_MODEL)" \
		XS_GRHSIM32_PERF_OUTPUT="$(XS_GRHSIM32_G2F_PERF_OUTPUT)" \
		XS_GRHSIM32_PERF_ARGS="$(XS_G2F_PIPELINE_FLAGS) --build-only $(XS_G2F_PERF_ARGS)"

xs_wolf_grhsim_repcut_g2f_plan grhsim32_g2f_plan:
	@$(MAKE) --no-print-directory xs_wolf_grhsim_repcut_plan \
		XS_BPU_MODEL="$(XS_G2F_BPU_MODEL)" \
		XS_ROB_WB_META_MODEL="$(XS_G2F_ROB_WB_META_MODEL)" \
		XS_SSIT_VALID_MODEL="$(XS_G2F_SSIT_VALID_MODEL)" \
		XS_DISPATCH_MODEL="$(XS_G2F_DISPATCH_MODEL)" \
		XS_DIFF_RAT_MODEL="$(XS_G2F_DIFF_RAT_MODEL)" \
		XS_GRHSIM32_OUTPUT="$(XS_GRHSIM32_G2F_OUTPUT)" \
		XS_GRHSIM32_ARGS="$(XS_G2F_PIPELINE_FLAGS) $(XS_G2F_ARGS)"

xs_wolf_grhsim_repcut_g2f_perf_plan grhsim32_g2f_perf_plan:
	@$(MAKE) --no-print-directory xs_wolf_grhsim_repcut_perf_plan \
		XS_BPU_MODEL="$(XS_G2F_BPU_MODEL)" \
		XS_ROB_WB_META_MODEL="$(XS_G2F_ROB_WB_META_MODEL)" \
		XS_SSIT_VALID_MODEL="$(XS_G2F_SSIT_VALID_MODEL)" \
		XS_DISPATCH_MODEL="$(XS_G2F_DISPATCH_MODEL)" \
		XS_DIFF_RAT_MODEL="$(XS_G2F_DIFF_RAT_MODEL)" \
		XS_GRHSIM32_PERF_OUTPUT="$(XS_GRHSIM32_G2F_PERF_OUTPUT)" \
		XS_GRHSIM32_PERF_ARGS="$(XS_G2F_PIPELINE_FLAGS) $(XS_G2F_PERF_ARGS)"

run_xs_wolf_grhsim_repcut_g2f_emu run_xs_grhsim_g2f run_xs_repcut_grhsim_g2f:
	@$(MAKE) --no-print-directory run_xs_wolf_grhsim_repcut_emu \
		XS_BPU_MODEL="$(XS_G2F_BPU_MODEL)" \
		XS_ROB_WB_META_MODEL="$(XS_G2F_ROB_WB_META_MODEL)" \
		XS_SSIT_VALID_MODEL="$(XS_G2F_SSIT_VALID_MODEL)" \
		XS_DISPATCH_MODEL="$(XS_G2F_DISPATCH_MODEL)" \
		XS_DIFF_RAT_MODEL="$(XS_G2F_DIFF_RAT_MODEL)" \
		XS_GRHSIM32_OUTPUT="$(XS_GRHSIM32_G2F_OUTPUT)" \
		XS_GRHSIM32_ARGS="$(XS_G2F_PIPELINE_FLAGS) $(XS_G2F_ARGS)"

run_xs_wolf_grhsim_repcut_g2f_perf_emu run_xs_grhsim_g2f_perf run_xs_repcut_grhsim_g2f_perf:
	@$(MAKE) --no-print-directory run_xs_wolf_grhsim_repcut_perf_emu \
		XS_BPU_MODEL="$(XS_G2F_BPU_MODEL)" \
		XS_ROB_WB_META_MODEL="$(XS_G2F_ROB_WB_META_MODEL)" \
		XS_SSIT_VALID_MODEL="$(XS_G2F_SSIT_VALID_MODEL)" \
		XS_DISPATCH_MODEL="$(XS_G2F_DISPATCH_MODEL)" \
		XS_DIFF_RAT_MODEL="$(XS_G2F_DIFF_RAT_MODEL)" \
		XS_GRHSIM32_PERF_OUTPUT="$(XS_GRHSIM32_G2F_PERF_OUTPUT)" \
		XS_GRHSIM32_PERF_ARGS="$(XS_G2F_PIPELINE_FLAGS) $(XS_G2F_PERF_ARGS)"

xs_grhsim_route_i:
	@$(MAKE) --no-print-directory xs_wolf_grhsim_repcut_emu \
		XS_BPU_MODEL="$(XS_G2F_BPU_MODEL)" \
		XS_ROB_WB_META_MODEL="$(XS_G2F_ROB_WB_META_MODEL)" \
		XS_SSIT_VALID_MODEL="$(XS_G2F_SSIT_VALID_MODEL)" \
		XS_DISPATCH_MODEL="$(XS_G2F_DISPATCH_MODEL)" \
		XS_DIFF_RAT_MODEL="$(XS_G2F_DIFF_RAT_MODEL)" \
		XS_GRHSIM32_OUTPUT="$(XS_GRHSIM32_ROUTE_I_OUTPUT)" \
		XS_GRHSIM32_ARGS="$(XS_ROUTE_I_PIPELINE_FLAGS) $(XS_ROUTE_I_ARGS)"

xs_grhsim_route_i_perf:
	@$(MAKE) --no-print-directory xs_wolf_grhsim_repcut_perf_emu \
		XS_BPU_MODEL="$(XS_G2F_BPU_MODEL)" \
		XS_ROB_WB_META_MODEL="$(XS_G2F_ROB_WB_META_MODEL)" \
		XS_SSIT_VALID_MODEL="$(XS_G2F_SSIT_VALID_MODEL)" \
		XS_DISPATCH_MODEL="$(XS_G2F_DISPATCH_MODEL)" \
		XS_DIFF_RAT_MODEL="$(XS_G2F_DIFF_RAT_MODEL)" \
		XS_GRHSIM32_PERF_OUTPUT="$(XS_GRHSIM32_ROUTE_I_PERF_OUTPUT)" \
		XS_GRHSIM32_PERF_ARGS="$(XS_ROUTE_I_PIPELINE_FLAGS) $(XS_ROUTE_I_PERF_ARGS)"

xs_grhsim_route_i_build:
	@$(MAKE) --no-print-directory xs_wolf_grhsim_repcut_perf_emu \
		XS_BPU_MODEL="$(XS_G2F_BPU_MODEL)" \
		XS_ROB_WB_META_MODEL="$(XS_G2F_ROB_WB_META_MODEL)" \
		XS_SSIT_VALID_MODEL="$(XS_G2F_SSIT_VALID_MODEL)" \
		XS_DISPATCH_MODEL="$(XS_G2F_DISPATCH_MODEL)" \
		XS_DIFF_RAT_MODEL="$(XS_G2F_DIFF_RAT_MODEL)" \
		XS_GRHSIM32_PERF_OUTPUT="$(XS_GRHSIM32_ROUTE_I_PERF_OUTPUT)" \
		XS_GRHSIM32_PERF_ARGS="$(XS_ROUTE_I_PIPELINE_FLAGS) --build-only $(XS_ROUTE_I_PERF_ARGS)"

grhsim32_route_i_plan:
	@$(MAKE) --no-print-directory xs_wolf_grhsim_repcut_plan \
		XS_BPU_MODEL="$(XS_G2F_BPU_MODEL)" \
		XS_ROB_WB_META_MODEL="$(XS_G2F_ROB_WB_META_MODEL)" \
		XS_SSIT_VALID_MODEL="$(XS_G2F_SSIT_VALID_MODEL)" \
		XS_DISPATCH_MODEL="$(XS_G2F_DISPATCH_MODEL)" \
		XS_DIFF_RAT_MODEL="$(XS_G2F_DIFF_RAT_MODEL)" \
		XS_GRHSIM32_OUTPUT="$(XS_GRHSIM32_ROUTE_I_OUTPUT)" \
		XS_GRHSIM32_ARGS="$(XS_ROUTE_I_PIPELINE_FLAGS) $(XS_ROUTE_I_ARGS)"

grhsim32_route_i_perf_plan:
	@$(MAKE) --no-print-directory xs_wolf_grhsim_repcut_perf_plan \
		XS_BPU_MODEL="$(XS_G2F_BPU_MODEL)" \
		XS_ROB_WB_META_MODEL="$(XS_G2F_ROB_WB_META_MODEL)" \
		XS_SSIT_VALID_MODEL="$(XS_G2F_SSIT_VALID_MODEL)" \
		XS_DISPATCH_MODEL="$(XS_G2F_DISPATCH_MODEL)" \
		XS_DIFF_RAT_MODEL="$(XS_G2F_DIFF_RAT_MODEL)" \
		XS_GRHSIM32_PERF_OUTPUT="$(XS_GRHSIM32_ROUTE_I_PERF_OUTPUT)" \
		XS_GRHSIM32_PERF_ARGS="$(XS_ROUTE_I_PIPELINE_FLAGS) $(XS_ROUTE_I_PERF_ARGS)"

xs_wolf_grhsim_repcut_p22d_emu xs_grhsim_p22d build_xs_repcut_grhsim_p22d:
	@$(MAKE) --no-print-directory xs_wolf_grhsim_repcut_emu \
		XS_BPU_MODEL="$(XS_P22D_BPU_MODEL)" \
		XS_ROB_WB_META_MODEL="$(XS_P22D_ROB_WB_META_MODEL)" \
		XS_SSIT_VALID_MODEL="$(XS_P22D_SSIT_VALID_MODEL)" \
		XS_DISPATCH_MODEL="$(XS_P22D_DISPATCH_MODEL)" \
		XS_DIFF_RAT_MODEL="$(XS_P22D_DIFF_RAT_MODEL)" \
		XS_GRHSIM32_OUTPUT="$(XS_GRHSIM32_P22D_OUTPUT)" \
		XS_GRHSIM32_ARGS="$(XS_P22D_PIPELINE_FLAGS) $(XS_P22D_ARGS)"

xs_wolf_grhsim_repcut_p22d_perf_emu xs_grhsim_p22d_perf build_xs_repcut_grhsim_p22d_perf:
	@$(MAKE) --no-print-directory xs_wolf_grhsim_repcut_perf_emu \
		XS_BPU_MODEL="$(XS_P22D_BPU_MODEL)" \
		XS_ROB_WB_META_MODEL="$(XS_P22D_ROB_WB_META_MODEL)" \
		XS_SSIT_VALID_MODEL="$(XS_P22D_SSIT_VALID_MODEL)" \
		XS_DISPATCH_MODEL="$(XS_P22D_DISPATCH_MODEL)" \
		XS_DIFF_RAT_MODEL="$(XS_P22D_DIFF_RAT_MODEL)" \
		XS_GRHSIM32_PERF_OUTPUT="$(XS_GRHSIM32_P22D_PERF_OUTPUT)" \
		XS_GRHSIM32_PERF_ARGS="$(XS_P22D_PIPELINE_FLAGS) $(XS_P22D_PERF_ARGS)"

xs_wolf_grhsim_repcut_p22d_build_only xs_grhsim_p22d_build:
	@$(MAKE) --no-print-directory xs_wolf_grhsim_repcut_perf_emu \
		XS_BPU_MODEL="$(XS_P22D_BPU_MODEL)" \
		XS_ROB_WB_META_MODEL="$(XS_P22D_ROB_WB_META_MODEL)" \
		XS_SSIT_VALID_MODEL="$(XS_P22D_SSIT_VALID_MODEL)" \
		XS_DISPATCH_MODEL="$(XS_P22D_DISPATCH_MODEL)" \
		XS_DIFF_RAT_MODEL="$(XS_P22D_DIFF_RAT_MODEL)" \
		XS_GRHSIM32_PERF_OUTPUT="$(XS_GRHSIM32_P22D_PERF_OUTPUT)" \
		XS_GRHSIM32_PERF_ARGS="$(XS_P22D_PIPELINE_FLAGS) --build-only $(XS_P22D_PERF_ARGS)"

xs_wolf_grhsim_repcut_p22d_plan grhsim32_p22d_plan:
	@$(MAKE) --no-print-directory xs_wolf_grhsim_repcut_plan \
		XS_BPU_MODEL="$(XS_P22D_BPU_MODEL)" \
		XS_ROB_WB_META_MODEL="$(XS_P22D_ROB_WB_META_MODEL)" \
		XS_SSIT_VALID_MODEL="$(XS_P22D_SSIT_VALID_MODEL)" \
		XS_DISPATCH_MODEL="$(XS_P22D_DISPATCH_MODEL)" \
		XS_DIFF_RAT_MODEL="$(XS_P22D_DIFF_RAT_MODEL)" \
		XS_GRHSIM32_OUTPUT="$(XS_GRHSIM32_P22D_OUTPUT)" \
		XS_GRHSIM32_ARGS="$(XS_P22D_PIPELINE_FLAGS) $(XS_P22D_ARGS)"

xs_wolf_grhsim_repcut_p22d_perf_plan grhsim32_p22d_perf_plan:
	@$(MAKE) --no-print-directory xs_wolf_grhsim_repcut_perf_plan \
		XS_BPU_MODEL="$(XS_P22D_BPU_MODEL)" \
		XS_ROB_WB_META_MODEL="$(XS_P22D_ROB_WB_META_MODEL)" \
		XS_SSIT_VALID_MODEL="$(XS_P22D_SSIT_VALID_MODEL)" \
		XS_DISPATCH_MODEL="$(XS_P22D_DISPATCH_MODEL)" \
		XS_DIFF_RAT_MODEL="$(XS_P22D_DIFF_RAT_MODEL)" \
		XS_GRHSIM32_PERF_OUTPUT="$(XS_GRHSIM32_P22D_PERF_OUTPUT)" \
		XS_GRHSIM32_PERF_ARGS="$(XS_P22D_PIPELINE_FLAGS) $(XS_P22D_PERF_ARGS)"

run_xs_wolf_grhsim_repcut_p22d_emu run_xs_grhsim_p22d run_xs_repcut_grhsim_p22d:
	@$(MAKE) --no-print-directory run_xs_wolf_grhsim_repcut_emu \
		XS_BPU_MODEL="$(XS_P22D_BPU_MODEL)" \
		XS_ROB_WB_META_MODEL="$(XS_P22D_ROB_WB_META_MODEL)" \
		XS_SSIT_VALID_MODEL="$(XS_P22D_SSIT_VALID_MODEL)" \
		XS_DISPATCH_MODEL="$(XS_P22D_DISPATCH_MODEL)" \
		XS_DIFF_RAT_MODEL="$(XS_P22D_DIFF_RAT_MODEL)" \
		XS_GRHSIM32_OUTPUT="$(XS_GRHSIM32_P22D_OUTPUT)" \
		XS_GRHSIM32_ARGS="$(XS_P22D_PIPELINE_FLAGS) $(XS_P22D_ARGS)"

run_xs_wolf_grhsim_repcut_p22d_perf_emu run_xs_grhsim_p22d_perf run_xs_repcut_grhsim_p22d_perf:
	@$(MAKE) --no-print-directory run_xs_wolf_grhsim_repcut_perf_emu \
		XS_BPU_MODEL="$(XS_P22D_BPU_MODEL)" \
		XS_ROB_WB_META_MODEL="$(XS_P22D_ROB_WB_META_MODEL)" \
		XS_SSIT_VALID_MODEL="$(XS_P22D_SSIT_VALID_MODEL)" \
		XS_DISPATCH_MODEL="$(XS_P22D_DISPATCH_MODEL)" \
		XS_DIFF_RAT_MODEL="$(XS_P22D_DIFF_RAT_MODEL)" \
		XS_GRHSIM32_PERF_OUTPUT="$(XS_GRHSIM32_P22D_PERF_OUTPUT)" \
		XS_GRHSIM32_PERF_ARGS="$(XS_P22D_PIPELINE_FLAGS) $(XS_P22D_PERF_ARGS)"

$(GRHSIM32_WALLJ_GOALS):
	@$(MAKE) --no-print-directory $(subst _wallj,_p22d,$@) \
		$(if $(and $(XS_WALLJ_LLVM_BIN),$(filter file,$(origin CC))),CC="$(XS_WALLJ_LLVM_BIN)/clang") \
		$(if $(and $(XS_WALLJ_LLVM_BIN),$(filter file,$(origin CXX))),CXX="$(XS_WALLJ_LLVM_BIN)/clang++") \
		XS_P22D_EMIT_JOBS="$(XS_WALLJ_EMIT_JOBS)" XS_P22D_OBJCACHE="$(XS_WALLJ_OBJCACHE)" \
		XS_GRHSIM32_P22D_OUTPUT="$(XS_GRHSIM32_WALLJ_OUTPUT)" \
		XS_GRHSIM32_P22D_PERF_OUTPUT="$(XS_GRHSIM32_WALLJ_PERF_OUTPUT)" \
		XS_P22D_ARGS="$(XS_WALLJ_PIPELINE_FLAGS) $(XS_WALLJ_ARGS)" \
		XS_P22D_PERF_ARGS="$(XS_WALLJ_PIPELINE_FLAGS) --runtime-cpus $(XS_WALLJ_RUNTIME_CPUS) --measure-cycles 200000 $(XS_WALLJ_PERF_ARGS)"

build_xs_repcut_grhsim_legacy:
	@if [ "$(XS_WAVEFORM)" != "0" ] || [ "$(XS_WAVEFORM_FULL)" != "0" ] || [ "$(WOLVRIX_GRHSIM_WAVEFORM)" != "0" ]; then \
		echo "[FAIL] xs grhsim repcut: waveform is not supported in partitioned backend yet"; \
		exit 1; \
	fi
	@if [ "$(WOLVRIX_GRHSIM_PERF)" != "0" ]; then \
		echo "[FAIL] xs grhsim repcut: per-model perf is unsupported; use RepCut timing JSONL"; \
		exit 1; \
	fi
	@if [ ! -f "$(XS_WOLF_JSON)" ]; then \
		echo "[FAIL] xs grhsim repcut: missing json $(XS_WOLF_JSON)"; \
		exit 1; \
	fi
	@$(MAKE) --no-print-directory py_install
	@mkdir -p "$(XS_REPCUT_LOG_DIR_ABS)"
	@echo "[CLEAN] Removing stale GrhSIM repcut package/work/emu build dirs"
	@rm -rf "$(XS_REPCUT_GRHSIM_PACKAGE_DIR_ABS)" \
		"$(XS_REPCUT_GRHSIM_WORK_DIR_ABS)" \
		"$(XS_REPCUT_GRHSIM_EMU_BUILD_ABS)"
	@mkdir -p "$(XS_REPCUT_GRHSIM_PACKAGE_DIR_ABS)" \
		"$(XS_REPCUT_GRHSIM_WORK_DIR_ABS)" \
		"$(XS_REPCUT_GRHSIM_EMU_BUILD_ABS)"
	@$(eval XS_REPCUT_GRHSIM_LOG_FILE := $(XS_REPCUT_LOG_DIR_ABS)/xs_grhsim_repcut_$(RUN_ID).log)
	@echo "[RUN] xs grhsim repcut package"
	@echo "[LOG] xs grhsim repcut: $(XS_REPCUT_GRHSIM_LOG_FILE)"
	@echo "[CMD] XS_REPCUT_BACKEND=grhsim XS_REPCUT_WEIGHT_MODE=$(XS_REPCUT_WEIGHT_MODE) XS_REPCUT_COST_MODEL=$(XS_REPCUT_COST_MODEL) XS_REPCUT_MEMORY_WRITE_COALESCE=$(XS_REPCUT_MEMORY_WRITE_COALESCE) XS_REPCUT_REG_TO_MEM=$(XS_REPCUT_REG_TO_MEM) XS_REPCUT_REG_TO_MEM_PROFITABILITY_FILTER=$(XS_REPCUT_REG_TO_MEM_PROFITABILITY_FILTER) $(PYTHON) $(XS_WOLVRIX_REPCUT_SCRIPT) $(XS_WOLF_JSON) $(XS_REPCUT_GRHSIM_JSON) $(XS_REPCUT_GRHSIM_WORK_DIR_ABS) $(WOLF_LOG) $(XS_REPCUT_GRHSIM_PACKAGE_DIR_ABS)"
	@set -o pipefail; XS_REPCUT_BACKEND=grhsim XS_REPCUT_WEIGHT_MODE="$(XS_REPCUT_WEIGHT_MODE)" XS_REPCUT_COST_MODEL="$(XS_REPCUT_COST_MODEL)" XS_REPCUT_MEMORY_WRITE_COALESCE="$(XS_REPCUT_MEMORY_WRITE_COALESCE)" XS_REPCUT_REG_TO_MEM="$(XS_REPCUT_REG_TO_MEM)" XS_REPCUT_REG_TO_MEM_PROFITABILITY_FILTER="$(XS_REPCUT_REG_TO_MEM_PROFITABILITY_FILTER)" $(PYTHON) $(XS_WOLVRIX_REPCUT_SCRIPT) \
		$(XS_WOLF_JSON) \
		$(XS_REPCUT_GRHSIM_JSON) \
		$(XS_REPCUT_GRHSIM_WORK_DIR_ABS) \
		$(WOLF_LOG) \
		$(XS_REPCUT_GRHSIM_PACKAGE_DIR_ABS) \
		2>&1 | tee "$(XS_REPCUT_GRHSIM_LOG_FILE)"
	@$(eval XS_REPCUT_GRHSIM_BUILD_LOG_FILE := $(XS_REPCUT_LOG_DIR_ABS)/xs_grhsim_repcut_build_$(RUN_ID).log)
	@echo "[RUN] Building XiangShan repcut GrhSIM emu..."
	@echo "[LOG] xs grhsim repcut build: $(XS_REPCUT_GRHSIM_BUILD_LOG_FILE)"
	@echo "[CXXFLAGS] GrhSIM model: $(XS_REPCUT_GRHSIM_MODEL_CXXFLAGS)" | tee -a "$(XS_REPCUT_GRHSIM_BUILD_LOG_FILE)"
	@set -o pipefail; NOOP_HOME=$(XS_NOOP_HOME) $(MAKE) -C $(XS_ROOT)/difftest emu \
		BUILD_DIR=$(XS_REPCUT_GRHSIM_EMU_BUILD_ABS) \
		GEN_CSRC_DIR=$(XS_DIFFTEST_GEN_DIR_ABS) \
		NUM_CORES=$(XS_NUM_CORES) \
		WITH_CHISELDB=$(XS_WITH_CHISELDB) \
		WITH_CONSTANTIN=$(XS_WITH_CONSTANTIN) \
		GRHSIM=1 \
		GRHSIM_MODEL_DIR=$(XS_REPCUT_GRHSIM_PACKAGE_DIR_ABS) \
		GRHSIM_MODEL_CXXFLAGS="$(XS_REPCUT_GRHSIM_MODEL_CXXFLAGS)" \
		GRHSIM_MODEL_BUILD_JOBS=$(XS_VM_BUILD_JOBS) \
		GRHSIM_LDFLAGS='$$(SIM_LDFLAGS) -ldl $$(PGO_LDFLAGS) -pthread' \
		WOLVRIX_GRHSIM_WAVEFORM=0 \
		2>&1 | tee -a "$(XS_REPCUT_GRHSIM_BUILD_LOG_FILE)"
	@if [ ! -x "$(XS_REPCUT_GRHSIM_EMU_BUILD_ABS)/emu" ]; then \
		echo "[FAIL] xs grhsim repcut: emu build did not produce executable $(XS_REPCUT_GRHSIM_EMU_BUILD_ABS)/emu"; \
		exit 1; \
	fi

run_xs_repcut_grhsim_legacy:
	@if [ "$(XS_WAVEFORM)" != "0" ] || [ "$(XS_WAVEFORM_FULL)" != "0" ] || [ "$(WOLVRIX_GRHSIM_WAVEFORM)" != "0" ]; then \
		echo "[FAIL] xs grhsim repcut: waveform is not supported in partitioned backend yet"; \
		exit 1; \
	fi
	@if [ "$(WOLVRIX_GRHSIM_PERF)" != "0" ]; then \
		echo "[FAIL] xs grhsim repcut: per-model perf is unsupported; use RepCut timing JSONL"; \
		exit 1; \
	fi
	@if [ ! -x "$(XS_REPCUT_GRHSIM_EMU_BUILD_ABS)/emu" ]; then \
		echo "[FAIL] xs grhsim repcut: missing emu $(XS_REPCUT_GRHSIM_EMU_BUILD_ABS)/emu; run 'make build_xs_repcut_grhsim' first"; \
		exit 1; \
	fi
	@mkdir -p "$(XS_REPCUT_LOG_DIR_ABS)"
	@RUN_ID="$(if $(RUN_ID),$(RUN_ID),$$(date +%Y%m%d_%H%M%S))"; \
		REPCUT_RUN_LOG="$(XS_REPCUT_LOG_DIR_ABS)/xs_grhsim_repcut_$${RUN_ID}.log"; \
		REPCUT_TIMING_JSONL="$(XS_REPCUT_LOG_DIR_ABS)/xs_grhsim_repcut_$${RUN_ID}.timing.jsonl"; \
		echo "[RUN] xs grhsim repcut emu: XS_EMU_THREADS=$(XS_EMU_THREADS) XS_REPCUT_STEP_TIMING=$(XS_REPCUT_STEP_TIMING)"; \
		echo "[LOG] xs grhsim repcut run: $$REPCUT_RUN_LOG"; \
		echo "[LOG] xs grhsim repcut timing: $$REPCUT_TIMING_JSONL"; \
		set -o pipefail; cd "$(XS_REPCUT_GRHSIM_EMU_BUILD_ABS)" && XS_EMU_THREADS="$(XS_EMU_THREADS)" XS_REPCUT_STEP_TIMING="$(XS_REPCUT_STEP_TIMING)" WOLVI_REPCUT_TIMING_JSONL="$$REPCUT_TIMING_JSONL" $(XS_EMU_PREFIX) ./emu \
			-i "$(XS_ROOT_ABS)/ready-to-run/coremark-2-iteration.bin" \
			--diff "$(XS_ROOT_ABS)/ready-to-run/riscv64-nemu-interpreter-so" \
			-b 0 \
			-e 0 \
			$(if $(filter-out 0,$(XS_SIM_MAX_CYCLE)),-C $(XS_SIM_MAX_CYCLE),) \
			$(XS_RAM_TRACE_ARGS) \
			2>&1 | tee "$$REPCUT_RUN_LOG"

xs_ref_emu: $(XS_SIM_TOP_V)
	@if [ ! -f "$(XS_DIFFTEST_MACROS)" ]; then \
		$(MAKE) --no-print-directory -B xs_rtl; \
	fi
	@echo "[RUN] Building XiangShan ref emu..."
	@mkdir -p "$(XS_LOG_DIR_ABS)"
	@$(eval RUN_ID := $(if $(RUN_ID),$(RUN_ID),$(shell date +%Y%m%d_%H%M%S)))
	@$(eval XS_BUILD_LOG_FILE := $(XS_LOG_DIR_ABS)/xs_ref_build_$(RUN_ID).log)
	@echo "[LOG] Capturing build output to: $(XS_BUILD_LOG_FILE)"
	@printf '' > "$(XS_BUILD_LOG_FILE)"
	@echo "[CMD] NOOP_HOME=$(XS_NOOP_HOME) $(MAKE) -C $(XS_ROOT)/difftest emu BUILD_DIR=$(XS_REF_BUILD_ABS) GEN_CSRC_DIR=$(XS_DIFFTEST_GEN_DIR_ABS) GEN_VSRC_DIR=$(XS_DIFFTEST_GEN_DIR_ABS) RTL_DIR=$(XS_RTL_DIR_ABS) SIM_TOP_V=$(XS_SIM_TOP_V) NUM_CORES=$(XS_NUM_CORES) RTL_SUFFIX=$(XS_RTL_SUFFIX) EMU_THREADS=$(XS_EMU_THREADS) VM_BUILD_JOBS=$(XS_VM_BUILD_JOBS) EMU_RANDOMIZE=0 SIM_VFLAGS=\"$(XS_SIM_VFLAGS)\" WITH_CHISELDB=$(XS_WITH_CHISELDB) WITH_CONSTANTIN=$(XS_WITH_CONSTANTIN) $(if $(filter 1,$(XS_WAVEFORM)),EMU_TRACE=fst,)" | tee -a "$(XS_BUILD_LOG_FILE)"
	NOOP_HOME=$(XS_NOOP_HOME) $(MAKE) -C $(XS_ROOT)/difftest emu \
		BUILD_DIR=$(XS_REF_BUILD_ABS) \
		GEN_CSRC_DIR=$(XS_DIFFTEST_GEN_DIR_ABS) \
		GEN_VSRC_DIR=$(XS_DIFFTEST_GEN_DIR_ABS) \
		RTL_DIR=$(XS_RTL_DIR_ABS) \
		SIM_TOP_V=$(XS_SIM_TOP_V) \
		NUM_CORES=$(XS_NUM_CORES) \
		RTL_SUFFIX=$(XS_RTL_SUFFIX) \
		EMU_THREADS=$(XS_EMU_THREADS) \
		VM_BUILD_JOBS=$(XS_VM_BUILD_JOBS) \
		EMU_RANDOMIZE=0 \
		SIM_VFLAGS="$(XS_SIM_VFLAGS)" \
		WITH_CHISELDB=$(XS_WITH_CHISELDB) \
		WITH_CONSTANTIN=$(XS_WITH_CONSTANTIN) \
		$(if $(filter 1,$(XS_WAVEFORM)),EMU_TRACE=fst,) \
		2>&1 | tee "$(XS_BUILD_LOG_FILE)"

xs_gsim_emu: xs_gsim_rtl
	@if [ ! -x "$(XS_GSIM_BIN)" ] && [ -f "$(REF_GSIM_ROOT)/Makefile" ]; then \
		echo "[RUN] Building reference gsim..."; \
		$(MAKE) --no-print-directory -C "$(REF_GSIM_ROOT)" build-gsim; \
	fi
	@echo "[RUN] Building XiangShan gsim emu..."
	@mkdir -p "$(XS_LOG_DIR_ABS)"
	@$(eval RUN_ID := $(if $(RUN_ID),$(RUN_ID),$(shell date +%Y%m%d_%H%M%S)))
	@$(eval XS_BUILD_LOG_FILE := $(XS_LOG_DIR_ABS)/xs_gsim_build_$(RUN_ID).log)
	@echo "[LOG] Capturing build output to: $(XS_BUILD_LOG_FILE)"
	@printf '' > "$(XS_BUILD_LOG_FILE)"
	@echo "[CMD] NOOP_HOME=$(XS_NOOP_HOME) $(MAKE) $(if $(strip $(XS_VM_BUILD_JOBS)),-j $(XS_VM_BUILD_JOBS),) -C $(XS_ROOT)/difftest emu BUILD_DIR=$(XS_GSIM_BUILD_ABS) GEN_CSRC_DIR=$(XS_DIFFTEST_GEN_DIR_ABS) GEN_VSRC_DIR=$(XS_DIFFTEST_GEN_DIR_ABS) RTL_DIR=$(XS_RTL_DIR_ABS) SIM_TOP_V=$(XS_SIM_TOP_V) NUM_CORES=$(XS_NUM_CORES) RTL_SUFFIX=$(XS_RTL_SUFFIX) EMU_THREADS=$(XS_EMU_THREADS) VM_BUILD_JOBS=$(XS_VM_BUILD_JOBS) EMU_RANDOMIZE=0 WITH_CHISELDB=$(XS_WITH_CHISELDB) WITH_CONSTANTIN=$(XS_WITH_CONSTANTIN) GSIM=1 GSIM_BIN=$(XS_GSIM_BIN)" | tee -a "$(XS_BUILD_LOG_FILE)"
	NOOP_HOME=$(XS_NOOP_HOME) $(MAKE) $(if $(strip $(XS_VM_BUILD_JOBS)),-j $(XS_VM_BUILD_JOBS),) -C $(XS_ROOT)/difftest emu \
		BUILD_DIR=$(XS_GSIM_BUILD_ABS) \
		GEN_CSRC_DIR=$(XS_DIFFTEST_GEN_DIR_ABS) \
		GEN_VSRC_DIR=$(XS_DIFFTEST_GEN_DIR_ABS) \
		RTL_DIR=$(XS_RTL_DIR_ABS) \
		SIM_TOP_V=$(XS_SIM_TOP_V) \
		NUM_CORES=$(XS_NUM_CORES) \
		RTL_SUFFIX=$(XS_RTL_SUFFIX) \
		EMU_THREADS=$(XS_EMU_THREADS) \
		VM_BUILD_JOBS=$(XS_VM_BUILD_JOBS) \
		EMU_RANDOMIZE=0 \
		WITH_CHISELDB=$(XS_WITH_CHISELDB) \
		WITH_CONSTANTIN=$(XS_WITH_CONSTANTIN) \
		GSIM=1 \
		GSIM_BIN="$(XS_GSIM_BIN)" \
		2>&1 | tee "$(XS_BUILD_LOG_FILE)"

xs_wolf_emu: xs_wolf_emit
	@echo "[RUN] Building XiangShan wolf emu..."
	@mkdir -p "$(XS_LOG_DIR_ABS)"
	@$(eval RUN_ID := $(if $(RUN_ID),$(RUN_ID),$(shell date +%Y%m%d_%H%M%S)))
	@$(eval XS_BUILD_LOG_FILE := $(XS_LOG_DIR_ABS)/xs_wolf_build_$(RUN_ID).log)
	@echo "[LOG] Capturing build output to: $(XS_BUILD_LOG_FILE)"
	@printf '' >> "$(XS_BUILD_LOG_FILE)"
	@echo "[CMD] NOOP_HOME=$(XS_NOOP_HOME) $(MAKE) -C $(XS_ROOT)/difftest emu BUILD_DIR=$(XS_WOLF_BUILD_ABS) GEN_CSRC_DIR=$(XS_DIFFTEST_GEN_DIR_ABS) GEN_VSRC_DIR=$(XS_DIFFTEST_GEN_DIR_ABS) RTL_DIR=$(XS_WOLF_EMIT_DIR_ABS) SIM_TOP_V=$(XS_WOLF_EMIT_ABS) NUM_CORES=$(XS_NUM_CORES) RTL_SUFFIX=$(XS_RTL_SUFFIX) EMU_THREADS=$(XS_EMU_THREADS) VM_BUILD_JOBS=$(XS_VM_BUILD_JOBS) EMU_RANDOMIZE=0 SIM_VFLAGS=\"$(XS_SIM_VFLAGS)\" WITH_CHISELDB=$(XS_WITH_CHISELDB) WITH_CONSTANTIN=$(XS_WITH_CONSTANTIN) SIM_VSRC= $(if $(filter 1,$(XS_WAVEFORM)),EMU_TRACE=fst,)" | tee -a "$(XS_BUILD_LOG_FILE)"
	NOOP_HOME=$(XS_NOOP_HOME) $(MAKE) -C $(XS_ROOT)/difftest emu \
		BUILD_DIR=$(XS_WOLF_BUILD_ABS) \
		GEN_CSRC_DIR=$(XS_DIFFTEST_GEN_DIR_ABS) \
		GEN_VSRC_DIR=$(XS_DIFFTEST_GEN_DIR_ABS) \
		RTL_DIR=$(XS_WOLF_EMIT_DIR_ABS) \
		SIM_TOP_V=$(XS_WOLF_EMIT_ABS) \
		NUM_CORES=$(XS_NUM_CORES) \
		RTL_SUFFIX=$(XS_RTL_SUFFIX) \
		EMU_THREADS=$(XS_EMU_THREADS) \
		VM_BUILD_JOBS=$(XS_VM_BUILD_JOBS) \
		EMU_RANDOMIZE=0 \
		SIM_VFLAGS="$(XS_SIM_VFLAGS)" \
		WITH_CHISELDB=$(XS_WITH_CHISELDB) \
		WITH_CONSTANTIN=$(XS_WITH_CONSTANTIN) \
		SIM_VSRC= \
		$(if $(filter 1,$(XS_WAVEFORM)),EMU_TRACE=fst,) \
		2>&1 | tee -a "$(XS_BUILD_LOG_FILE)"

xs_wolf_grhsim_emu: private export GRHSIM_MODEL_CXXFLAGS ?= -std=c++20 -O3 -march=native
xs_wolf_grhsim_emu: private export EMU_OPTIMIZE ?= -O3 -march=native
xs_wolf_grhsim_emu: xs_wolf_grhsim_emit
	@echo "[RUN] Building XiangShan wolf grhsim emu..."
	@mkdir -p "$(XS_LOG_DIR_ABS)"
	@$(eval RUN_ID := $(if $(RUN_ID),$(RUN_ID),$(shell date +%Y%m%d_%H%M%S)))
	@$(eval XS_BUILD_LOG_FILE := $(XS_LOG_DIR_ABS)/xs_wolf_grhsim_build_$(RUN_ID).log)
	@echo "[LOG] Capturing build output to: $(XS_BUILD_LOG_FILE)"
	@printf '' >> "$(XS_BUILD_LOG_FILE)"
ifneq ($(strip $(PGO_WORKLOAD)),)
	@set -o pipefail; NOOP_HOME="$(XS_NOOP_HOME)" $(PYTHON) scripts/xs_grhsim_pgo.py \
		--model "$(XS_WOLF_GRHSIM_EMIT_DIR_ABS)" --build-dir "$(XS_GRHSIM_BUILD_ABS)" \
		--workload "$(abspath $(PGO_WORKLOAD))" --cycles "$(or $(PGO_MAX_CYCLE),100000)" \
		--emu-args="$(or $(PGO_EMU_ARGS),--diff $(XS_ROOT_ABS)/ready-to-run/riscv64-nemu-interpreter-so -b 0 -e 0 -s 0)" \
		--change-sites "$(XS_GRHSIM_SITE_PGO)" --sparse-permille "$(or $(XS_GRHSIM_SPARSE_PERMILLE),5)" \
		$(if $(XS_GRHSIM_SITE_PROFILE),--site-profile "$(abspath $(XS_GRHSIM_SITE_PROFILE))") \
		--profdata "$(or $(LLVM_PROFDATA),llvm-profdata)" --model-flags="$$GRHSIM_MODEL_CXXFLAGS" \
		-- $(MAKE) -C "$(XS_ROOT)/difftest" $(if $(XS_VM_BUILD_JOBS),-j$(XS_VM_BUILD_JOBS)) \
		GEN_CSRC_DIR="$(XS_DIFFTEST_GEN_DIR_ABS)" GEN_VSRC_DIR="$(XS_DIFFTEST_GEN_DIR_ABS)" NUM_CORES=$(XS_NUM_CORES) \
		WITH_CHISELDB=$(XS_WITH_CHISELDB) WITH_CONSTANTIN=$(XS_WITH_CONSTANTIN) GRHSIM=1 \
		WOLVRIX_GRHSIM_WAVEFORM=$(WOLVRIX_GRHSIM_WAVEFORM) 2>&1 | tee -a "$(XS_BUILD_LOG_FILE)"
else
	@echo "[CMD] NOOP_HOME=$(XS_NOOP_HOME) $(MAKE) -C $(XS_ROOT)/difftest emu BUILD_DIR=$(XS_GRHSIM_BUILD_ABS) GEN_CSRC_DIR=$(XS_DIFFTEST_GEN_DIR_ABS) NUM_CORES=$(XS_NUM_CORES) WITH_CHISELDB=$(XS_WITH_CHISELDB) WITH_CONSTANTIN=$(XS_WITH_CONSTANTIN) GRHSIM=1 GRHSIM_MODEL_DIR=$(XS_WOLF_GRHSIM_EMIT_DIR_ABS) WOLVRIX_GRHSIM_WAVEFORM=$(WOLVRIX_GRHSIM_WAVEFORM)" | tee -a "$(XS_BUILD_LOG_FILE)"
	NOOP_HOME=$(XS_NOOP_HOME) $(MAKE) -C $(XS_ROOT)/difftest emu \
		BUILD_DIR=$(XS_GRHSIM_BUILD_ABS) \
		GEN_CSRC_DIR=$(XS_DIFFTEST_GEN_DIR_ABS) \
		NUM_CORES=$(XS_NUM_CORES) \
		WITH_CHISELDB=$(XS_WITH_CHISELDB) \
		WITH_CONSTANTIN=$(XS_WITH_CONSTANTIN) \
		GRHSIM=1 \
		GRHSIM_MODEL_DIR=$(XS_WOLF_GRHSIM_EMIT_DIR_ABS) \
		WOLVRIX_GRHSIM_WAVEFORM=$(WOLVRIX_GRHSIM_WAVEFORM) \
		2>&1 | tee -a "$(XS_BUILD_LOG_FILE)"
endif

xs_diff_clean:
	rm -rf "$(XS_REF_BUILD_ABS)/verilator-compile" \
		"$(XS_GSIM_BUILD_ABS)/gsim-compile" \
		"$(XS_WOLF_BUILD_ABS)/verilator-compile" \
		"$(XS_GRHSIM_BUILD_ABS)/grhsim-compile" \
		"$(XS_GRHSIM_BUILD_ABS)/emu" \
		"$(XS_GRHSIM_BUILD_ABS)/grhsim.profdata" \
		"$(XS_GRHSIM_BUILD_ABS)/grhsim-sites.tsv.gz" \
		"$(XS_WOLF_EMIT_DIR_ABS)" \
		"$(XS_WOLF_GRHSIM_EMIT_DIR_ABS)" \
		"$(XS_WOLF_GRHSIM_POST_STATS_JSON_ABS)" \
		"$(XS_WOLF_REPCUT_PACKAGE_DIR_ABS)" \
		"$(XS_REPCUT_EMU_BUILD_ABS)" \
		"$(XS_REPCUT_LEGACY_EMU_DIR_ABS)" \
		"$(XS_REPCUT_WORK_DIR_ABS)"

run_xs_ref_emu:
	@RUN_ID="$(if $(RUN_ID),$(RUN_ID),$$(date +%Y%m%d_%H%M%S))"; \
	LOG_DIR="$(XS_LOG_DIR_ABS)"; \
	mkdir -p "$$LOG_DIR"; \
	REF_LOG="$$LOG_DIR/xs_ref_$${RUN_ID}.log"; \
	REF_WAVEFORM="$(XS_WAVEFORM_DIR_ABS)/xs_ref_$${RUN_ID}.fst"; \
	printf '' > "$$REF_LOG"; \
	echo "[RUN] xs ref emu"; \
		echo "[RUN] XS_SIM_MAX_CYCLE=$(XS_SIM_MAX_CYCLE) XS_WAVEFORM=$(XS_WAVEFORM) XS_WAVEFORM_FULL=$(XS_WAVEFORM_FULL) XS_COMMIT_TRACE=$(XS_COMMIT_TRACE) XS_PROGRESS_EVERY_CYCLES=$(XS_PROGRESS_EVERY_CYCLES) XS_LOG_BEGIN=$(XS_LOG_BEGIN) XS_LOG_END=$(XS_LOG_END)"; \
		echo "[LOG] ref : $$REF_LOG"; \
		if [ "$(XS_WAVEFORM)" = "1" ]; then \
			echo "[WAVEFORM] ref : $$REF_WAVEFORM"; \
		fi; \
		echo "[CMD] cd $(XS_REF_BUILD_ABS) && EMU_PROGRESS_EVERY_CYCLES=$(XS_PROGRESS_EVERY_CYCLES) $(XS_EMU_PREFIX) ./emu -i $(XS_ROOT_ABS)/ready-to-run/coremark-2-iteration.bin --diff $(XS_ROOT_ABS)/ready-to-run/riscv64-nemu-interpreter-so -b $(XS_LOG_BEGIN) -e $(XS_LOG_END) $(if $(filter-out 0,$(XS_SIM_MAX_CYCLE)),-C $(XS_SIM_MAX_CYCLE),) $(XS_RAM_TRACE_ARGS) $(if $(filter 1,$(XS_COMMIT_TRACE)),--dump-commit-trace,) $(if $(filter 1,$(XS_WAVEFORM)),$(if $(filter 1,$(XS_WAVEFORM_FULL)),--dump-wave-full,--dump-wave),) $(if $(filter 1,$(XS_WAVEFORM))$(XS_WAVEFORM_PATH),--wave-path $$REF_WAVEFORM,)"; \
		cd $(XS_REF_BUILD_ABS) && EMU_PROGRESS_EVERY_CYCLES="$(XS_PROGRESS_EVERY_CYCLES)" $(XS_EMU_PREFIX) ./emu \
			-i $(XS_ROOT_ABS)/ready-to-run/coremark-2-iteration.bin \
			--diff $(XS_ROOT_ABS)/ready-to-run/riscv64-nemu-interpreter-so \
			-b $(XS_LOG_BEGIN) -e $(XS_LOG_END) \
			$(if $(filter-out 0,$(XS_SIM_MAX_CYCLE)),-C $(XS_SIM_MAX_CYCLE),) \
			$(XS_RAM_TRACE_ARGS) \
			$(if $(filter 1,$(XS_COMMIT_TRACE)),--dump-commit-trace,) \
			$(if $(filter 1,$(XS_WAVEFORM)),$(if $(filter 1,$(XS_WAVEFORM_FULL)),--dump-wave-full,--dump-wave),) \
			$(if $(filter 1,$(XS_WAVEFORM))$(XS_WAVEFORM_PATH),--wave-path $$REF_WAVEFORM,) \
			2>&1 | tee "$$REF_LOG"

run_xs_gsim_emu:
	@if [ "$(XS_WAVEFORM)" != "0" ] || [ -n "$(XS_WAVEFORM_PATH)" ]; then \
		echo "[FAIL] xs gsim: waveform is unsupported in the current gsim simulator path"; \
		exit 1; \
	fi
	@RUN_ID="$(if $(RUN_ID),$(RUN_ID),$$(date +%Y%m%d_%H%M%S))"; \
	LOG_DIR="$(XS_LOG_DIR_ABS)"; \
	mkdir -p "$$LOG_DIR"; \
	GSIM_LOG="$$LOG_DIR/xs_gsim_$${RUN_ID}.log"; \
	printf '' > "$$GSIM_LOG"; \
	echo "[RUN] xs gsim emu"; \
		echo "[RUN] XS_SIM_MAX_CYCLE=$(XS_SIM_MAX_CYCLE) XS_COMMIT_TRACE=$(XS_COMMIT_TRACE) XS_PROGRESS_EVERY_CYCLES=$(XS_PROGRESS_EVERY_CYCLES) XS_LOG_BEGIN=$(XS_LOG_BEGIN) XS_LOG_END=$(XS_LOG_END)"; \
		echo "[LOG] gsim: $$GSIM_LOG"; \
		echo "[CMD] cd $(XS_GSIM_BUILD_ABS) && EMU_PROGRESS_EVERY_CYCLES=$(XS_PROGRESS_EVERY_CYCLES) $(XS_EMU_PREFIX) ./emu -i $(XS_ROOT_ABS)/ready-to-run/coremark-2-iteration.bin --diff $(XS_ROOT_ABS)/ready-to-run/riscv64-nemu-interpreter-so -b $(XS_LOG_BEGIN) -e $(XS_LOG_END) $(if $(filter-out 0,$(XS_SIM_MAX_CYCLE)),-C $(XS_SIM_MAX_CYCLE),) $(XS_RAM_TRACE_ARGS) $(if $(filter 1,$(XS_COMMIT_TRACE)),--dump-commit-trace,)"; \
		cd $(XS_GSIM_BUILD_ABS) && EMU_PROGRESS_EVERY_CYCLES="$(XS_PROGRESS_EVERY_CYCLES)" $(XS_EMU_PREFIX) ./emu \
			-i $(XS_ROOT_ABS)/ready-to-run/coremark-2-iteration.bin \
			--diff $(XS_ROOT_ABS)/ready-to-run/riscv64-nemu-interpreter-so \
			-b $(XS_LOG_BEGIN) -e $(XS_LOG_END) \
			$(if $(filter-out 0,$(XS_SIM_MAX_CYCLE)),-C $(XS_SIM_MAX_CYCLE),) \
			$(XS_RAM_TRACE_ARGS) \
			$(if $(filter 1,$(XS_COMMIT_TRACE)),--dump-commit-trace,) \
			2>&1 | tee "$$GSIM_LOG"

xs_no0076_stats:
	@$(eval RUN_ID := $(if $(RUN_ID),$(RUN_ID),$(shell date +%Y%m%d_%H%M%S)))
	@echo "[RUN] NO0076 fixed-parameter stats chain"
	@$(MAKE) --no-print-directory xs_gsim_rtl RUN_ID="$(RUN_ID)"
	@$(MAKE) --no-print-directory xs_wolf_grhsim_emit \
		RUN_ID="$(RUN_ID)" \
		XS_WOLF_GRHSIM_ENABLE_STATS=1 \
		XS_WOLF_GRHSIM_RESUME_FROM_STATS_JSON=0 \
		XS_WOLF_GRHSIM_MAX_OP_IN_COMPUTE_SUPERNODE=$(or $(XS_WOLF_GRHSIM_MAX_OP_IN_COMPUTE_SUPERNODE),108)
	@if [ ! -x "$(XS_GSIM_BIN)" ] && [ -f "$(REF_GSIM_ROOT)/Makefile" ]; then \
		echo "[RUN] Building reference gsim..."; \
		$(MAKE) --no-print-directory -C "$(REF_GSIM_ROOT)" build-gsim; \
	fi
	@mkdir -p "$(XS_LOG_DIR_ABS)"
	@$(eval XS_NO0076_LOG_FILE := $(XS_LOG_DIR_ABS)/xs_no0076_stats_$(RUN_ID).log)
	@echo "[LOG] Capturing NO0076 stats output to: $(XS_NO0076_LOG_FILE)"
	@printf '' > "$(XS_NO0076_LOG_FILE)"
	@echo "[RUN] Regenerating gsim stats json" | tee -a "$(XS_NO0076_LOG_FILE)"
	@echo "[CMD] $(XS_GSIM_BIN) --supernode-max-size=$(XS_GSIM_SUPERNODE_MAX_SIZE) --cpp-max-size-KB=8192 --sep-mod=__DOT__ --sep-aggr=__DOT__ --dump-stats-json --dump-stages=Final --dir $(XS_GSIM_BUILD_ABS)/gsim-compile/model $(XS_SIM_TOP_FIR)" | tee -a "$(XS_NO0076_LOG_FILE)"
	@set -o pipefail; $(XS_GSIM_BIN) \
		--supernode-max-size=$(XS_GSIM_SUPERNODE_MAX_SIZE) \
		--cpp-max-size-KB=8192 \
		--sep-mod=__DOT__ \
		--sep-aggr=__DOT__ \
		--dump-stats-json \
		--dump-stages=Final \
		--dir "$(XS_GSIM_BUILD_ABS)/gsim-compile/model" \
		"$(XS_SIM_TOP_FIR)" \
		2>&1 | tee -a "$(XS_NO0076_LOG_FILE)"
	@echo "[RUN] Summarizing NO0076 aligned stats" | tee -a "$(XS_NO0076_LOG_FILE)"
	@echo "[CMD] $(PYTHON) $(CURDIR)/scripts/xs_no0076_stats.py --gsim-stats $(XS_GSIM_BUILD_ABS)/gsim-compile/model/$(XS_SIM_TOP)_supernode_stats.json --grhsim-supernode-stats $(XS_WOLF_GRHSIM_EMIT_DIR_ABS)/activity_schedule_supernode_stats.json --grhsim-post-summary $(XS_WOLF_GRHSIM_EMIT_DIR_ABS)/wolvrix_xs_post_stats_summary.json --grhsim-post-stats $(XS_WOLF_GRHSIM_POST_STATS_JSON_ABS) --grhsim-log $(XS_LOG_DIR_ABS)/xs_wolf_grhsim_build_$(RUN_ID).log --top $(XS_SIM_TOP) --out $(XS_GRHSIM_BUILD_ABS)/no0076_stats_summary.json" | tee -a "$(XS_NO0076_LOG_FILE)"
	@$(PYTHON) $(CURDIR)/scripts/xs_no0076_stats.py \
		--gsim-stats "$(XS_GSIM_BUILD_ABS)/gsim-compile/model/$(XS_SIM_TOP)_supernode_stats.json" \
		--grhsim-supernode-stats "$(XS_WOLF_GRHSIM_EMIT_DIR_ABS)/activity_schedule_supernode_stats.json" \
		--grhsim-post-summary "$(XS_WOLF_GRHSIM_EMIT_DIR_ABS)/wolvrix_xs_post_stats_summary.json" \
		--grhsim-post-stats "$(XS_WOLF_GRHSIM_POST_STATS_JSON_ABS)" \
		--grhsim-log "$(XS_LOG_DIR_ABS)/xs_wolf_grhsim_build_$(RUN_ID).log" \
		--top "$(XS_SIM_TOP)" \
		--out "$(XS_GRHSIM_BUILD_ABS)/no0076_stats_summary.json" \
		| tee -a "$(XS_NO0076_LOG_FILE)"

run_xs_wolf_emu:
	@RUN_ID="$(if $(RUN_ID),$(RUN_ID),$$(date +%Y%m%d_%H%M%S))"; \
	LOG_DIR="$(XS_LOG_DIR_ABS)"; \
	mkdir -p "$$LOG_DIR"; \
	WOLF_LOG="$$LOG_DIR/xs_wolf_$${RUN_ID}.log"; \
	WOLF_WAVEFORM="$(XS_WAVEFORM_DIR_ABS)/xs_wolf_$${RUN_ID}.fst"; \
	printf '' > "$$WOLF_LOG"; \
	echo "[RUN] xs wolf emu"; \
		echo "[RUN] XS_SIM_MAX_CYCLE=$(XS_SIM_MAX_CYCLE) XS_WAVEFORM=$(XS_WAVEFORM) XS_WAVEFORM_FULL=$(XS_WAVEFORM_FULL) XS_COMMIT_TRACE=$(XS_COMMIT_TRACE) XS_PROGRESS_EVERY_CYCLES=$(XS_PROGRESS_EVERY_CYCLES) XS_LOG_BEGIN=$(XS_LOG_BEGIN) XS_LOG_END=$(XS_LOG_END)"; \
		echo "[LOG] wolf: $$WOLF_LOG"; \
		if [ "$(XS_WAVEFORM)" = "1" ]; then \
			echo "[WAVEFORM] wolf: $$WOLF_WAVEFORM"; \
		fi; \
		echo "[CMD] cd $(XS_WOLF_BUILD_ABS) && EMU_PROGRESS_EVERY_CYCLES=$(XS_PROGRESS_EVERY_CYCLES) $(XS_EMU_PREFIX) ./emu -i $(XS_ROOT_ABS)/ready-to-run/coremark-2-iteration.bin --diff $(XS_ROOT_ABS)/ready-to-run/riscv64-nemu-interpreter-so -b $(XS_LOG_BEGIN) -e $(XS_LOG_END) $(if $(filter-out 0,$(XS_SIM_MAX_CYCLE)),-C $(XS_SIM_MAX_CYCLE),) $(XS_RAM_TRACE_ARGS) $(if $(filter 1,$(XS_COMMIT_TRACE)),--dump-commit-trace,) $(if $(filter 1,$(XS_WAVEFORM)),$(if $(filter 1,$(XS_WAVEFORM_FULL)),--dump-wave-full,--dump-wave),) $(if $(filter 1,$(XS_WAVEFORM))$(XS_WAVEFORM_PATH),--wave-path $$WOLF_WAVEFORM,)"; \
		cd $(XS_WOLF_BUILD_ABS) && EMU_PROGRESS_EVERY_CYCLES="$(XS_PROGRESS_EVERY_CYCLES)" $(XS_EMU_PREFIX) ./emu \
			-i $(XS_ROOT_ABS)/ready-to-run/coremark-2-iteration.bin \
			--diff $(XS_ROOT_ABS)/ready-to-run/riscv64-nemu-interpreter-so \
			-b $(XS_LOG_BEGIN) -e $(XS_LOG_END) \
			$(if $(filter-out 0,$(XS_SIM_MAX_CYCLE)),-C $(XS_SIM_MAX_CYCLE),) \
			$(XS_RAM_TRACE_ARGS) \
			$(if $(filter 1,$(XS_COMMIT_TRACE)),--dump-commit-trace,) \
			$(if $(filter 1,$(XS_WAVEFORM)),$(if $(filter 1,$(XS_WAVEFORM_FULL)),--dump-wave-full,--dump-wave),) \
			$(if $(filter 1,$(XS_WAVEFORM))$(XS_WAVEFORM_PATH),--wave-path $$WOLF_WAVEFORM,) \
			2>&1 | tee "$$WOLF_LOG"

run_xs_wolf_grhsim_emu:
	@if { [ "$(XS_WAVEFORM)" != "0" ] || [ -n "$(XS_WAVEFORM_PATH)" ]; } && [ "$(WOLVRIX_GRHSIM_WAVEFORM)" != "1" ]; then \
		echo "[FAIL] xs wolf grhsim: runtime waveform requested, but model was emitted without waveform support; rebuild with WOLVRIX_GRHSIM_WAVEFORM=1"; \
		exit 1; \
	fi
	@RUN_ID="$(if $(RUN_ID),$(RUN_ID),$$(date +%Y%m%d_%H%M%S))"; \
	LOG_DIR="$(XS_LOG_DIR_ABS)"; \
	GRHSIM_LOG="$$LOG_DIR/xs_wolf_grhsim_$${RUN_ID}.log"; \
	GRHSIM_WAVEFORM="$(if $(XS_WAVEFORM_PATH_ABS),$(XS_WAVEFORM_PATH_ABS),$(XS_WAVEFORM_DIR_ABS)/xs_wolf_grhsim_$${RUN_ID}.fst)"; \
	mkdir -p "$$LOG_DIR" "$$(dirname "$$GRHSIM_WAVEFORM")"; \
	printf '' > "$$GRHSIM_LOG"; \
	echo "[RUN] xs wolf grhsim emu"; \
		echo "[RUN] XS_SIM_MAX_CYCLE=$(XS_SIM_MAX_CYCLE) XS_WAVEFORM=$(XS_WAVEFORM) XS_WAVEFORM_FULL=$(XS_WAVEFORM_FULL) XS_COMMIT_TRACE=$(XS_COMMIT_TRACE) XS_PROGRESS_EVERY_CYCLES=$(XS_PROGRESS_EVERY_CYCLES) XS_LOG_BEGIN=$(XS_LOG_BEGIN) XS_LOG_END=$(XS_LOG_END) XS_WAVEFORM_PATH=$(if $(XS_WAVEFORM_PATH_ABS),$(XS_WAVEFORM_PATH_ABS),)"; \
		echo "[LOG] wolf grhsim: $$GRHSIM_LOG"; \
		if [ "$(XS_WAVEFORM)" = "1" ] || [ -n "$(XS_WAVEFORM_PATH)" ]; then \
			echo "[WAVEFORM] wolf grhsim: $$GRHSIM_WAVEFORM"; \
		fi; \
		echo "[CMD] cd $(XS_GRHSIM_BUILD_ABS) && EMU_PROGRESS_EVERY_CYCLES=$(XS_PROGRESS_EVERY_CYCLES) $(XS_EMU_PREFIX) ./emu -i $(XS_ROOT_ABS)/ready-to-run/coremark-2-iteration.bin --diff $(XS_ROOT_ABS)/ready-to-run/riscv64-nemu-interpreter-so -b $(XS_LOG_BEGIN) -e $(XS_LOG_END) $(if $(filter-out 0,$(XS_SIM_MAX_CYCLE)),-C $(XS_SIM_MAX_CYCLE),) $(XS_RAM_TRACE_ARGS) $(if $(filter 1,$(XS_COMMIT_TRACE)),--dump-commit-trace,) $(if $(filter 1,$(XS_WAVEFORM))$(XS_WAVEFORM_PATH),$(if $(filter 1,$(XS_WAVEFORM_FULL)),--dump-wave-full,--dump-wave),) $(if $(filter 1,$(XS_WAVEFORM))$(XS_WAVEFORM_PATH),--wave-path $$GRHSIM_WAVEFORM,)"; \
		cd $(XS_GRHSIM_BUILD_ABS) && EMU_PROGRESS_EVERY_CYCLES="$(XS_PROGRESS_EVERY_CYCLES)" $(XS_EMU_PREFIX) ./emu \
			-i $(XS_ROOT_ABS)/ready-to-run/coremark-2-iteration.bin \
			--diff $(XS_ROOT_ABS)/ready-to-run/riscv64-nemu-interpreter-so \
			-b $(XS_LOG_BEGIN) -e $(XS_LOG_END) \
			$(if $(filter-out 0,$(XS_SIM_MAX_CYCLE)),-C $(XS_SIM_MAX_CYCLE),) \
			$(XS_RAM_TRACE_ARGS) \
			$(if $(filter 1,$(XS_COMMIT_TRACE)),--dump-commit-trace,) \
			$(if $(filter 1,$(XS_WAVEFORM))$(XS_WAVEFORM_PATH),$(if $(filter 1,$(XS_WAVEFORM_FULL)),--dump-wave-full,--dump-wave),) \
			$(if $(filter 1,$(XS_WAVEFORM))$(XS_WAVEFORM_PATH),--wave-path $$GRHSIM_WAVEFORM,) \
		2>&1 | tee "$$GRHSIM_LOG"

run_xs_json_test:
	@RUN_ID="$$(date +%Y%m%d_%H%M%S)"; \
	$(MAKE) --no-print-directory xs_wolf_emu RUN_ID=$$RUN_ID XS_JSON_ROUNDTRIP=1; \
	$(MAKE) --no-print-directory run_xs_wolf_emu RUN_ID=$$RUN_ID

run_xs_diff:
	@$(MAKE) --no-print-directory xs_diff_clean
	@$(MAKE) --no-print-directory xs_ref_emu xs_wolf_emu
	@RUN_ID="$$(date +%Y%m%d_%H%M%S)"; \
	echo "[RUN] parallel xs diff"; \
	{ start=$$(date +%s); \
	  $(MAKE) --no-print-directory run_xs_wolf_emu RUN_ID=$$RUN_ID; \
	  wolf_status=$$?; \
	  end=$$(date +%s); \
	  wolf_log="$(XS_LOG_DIR_ABS)/xs_wolf_$${RUN_ID}.log"; \
	  mkdir -p "$(XS_LOG_DIR_ABS)"; \
	  echo "[TIME] xs wolf emu: $$((end-start))s" | tee -a "$$wolf_log"; \
	  exit $$wolf_status; } & wolf_pid=$$!; \
	{ start=$$(date +%s); \
	  $(MAKE) --no-print-directory run_xs_ref_emu RUN_ID=$$RUN_ID; \
	  ref_status=$$?; \
	  end=$$(date +%s); \
	  ref_log="$(XS_LOG_DIR_ABS)/xs_ref_$${RUN_ID}.log"; \
	  mkdir -p "$(XS_LOG_DIR_ABS)"; \
	  echo "[TIME] xs ref emu: $$((end-start))s" | tee -a "$$ref_log"; \
	  exit $$ref_status; } & ref_pid=$$!; \
	wait $$wolf_pid; wolf_status=$$?; \
	wait $$ref_pid; ref_status=$$?; \
	if [ $$wolf_status -ne 0 ] || [ $$ref_status -ne 0 ]; then \
		echo "[FAIL] xs diff: wolf=$$wolf_status ref=$$ref_status"; \
		exit 1; \
	fi

clean:
	@rm -rf build
	@rm -rf $(C910_WORK_DIR)
	@rm -rf $(XS_ROOT)/build

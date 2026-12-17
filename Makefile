SHELL := /bin/bash
REPO_ROOT := $(abspath $(dir $(lastword $(MAKEFILE_LIST))))

FST_ROI_DISCOVERY_GOALS := build_fst_roi_discovery test_fst_roi_discovery clean_fst_roi_discovery
FST_DIFF_GOALS := build_fst_diff clean_fst_diff
ifneq ($(filter $(FST_ROI_DISCOVERY_GOALS) $(FST_DIFF_GOALS),$(MAKECMDGOALS)),)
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
WOLVRIX_CMAKE_ARGS ?=
WOLVRIX_BUILD_TARGETS ?=
WOLVRIX_TEST_REGEX ?=
WOLVRIX_TEST_TMP ?= $(CURDIR)/ptmp/ctest_tmp
WOLVRIX_TEST_CCACHE ?= $(CURDIR)/ptmp/ctest_ccache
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
export WOLVRIX_GRHSIM_PERF
# Per-supernode rdtscp timing probes in generated model code (module-level time
# attribution, see pdocs/grhsim.md section 6). Default off: zero
# generated-code and compile-time impact.
WOLVRIX_GRHSIM_SN_TIMING ?= 0
export WOLVRIX_GRHSIM_SN_TIMING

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
XS_HIER_JSON_SCRIPT := $(CURDIR)/grh-ir-visualize/tools/export_xiangshan_hier_json.py
XS_GRHSIM_SCRIPT := $(CURDIR)/scripts/wolvrix_xs_grhsim.py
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
XS_NUM_CORES ?= 1
XS_EMU_THREADS ?= 2
XS_VM_BUILD_JOBS ?= $(if $(filter single-clock,$(XS_FIRRTL_SIMULATION_MODEL)),2,$(shell nproc))
XS_SIM_TOP ?= SimTop
XS_RTL_SUFFIX ?= sv
# GSIM/GrhSIM RTL preserves aggregates. The Verilator reference uses its own
# directory and the upstream default SV generation below.
XS_PRESERVE_AGGREGATE ?= all
ifneq ($(XS_PRESERVE_AGGREGATE),all)
$(error XiangShan requires preserve-aggregate=all; scalar RTL generation was removed)
endif
# mill 0.12.15 (testcase/xiangshan/.mill-version) needs JDK 17 and the repo-root
# mill launcher on PATH; empty XS_JAVA_HOME = rely on the ambient environment.
XS_JAVA_HOME ?= $(firstword $(wildcard /usr/lib/jvm/java-17-openjdk-amd64))
ifneq ($(strip $(XS_JAVA_HOME)),)
XS_MILL_ENV := JAVA_HOME="$(XS_JAVA_HOME)" PATH="$(XS_JAVA_HOME)/bin:$(CURDIR):$$PATH"
else
XS_MILL_ENV := PATH="$(CURDIR):$$PATH"
endif
XS_WITH_CHISELDB ?= 0
XS_WITH_CONSTANTIN ?= 0
XS_ZERO_INIT ?= 0
XS_EMU_CPU ?= 2
ifeq ($(XS_ZERO_INIT),1)
XS_ZERO_INIT_DEFINES := RANDOMIZE_REG_INIT RANDOMIZE_MEM_INIT RANDOMIZE_DELAY=0 RANDOM=32'h0
else
XS_ZERO_INIT_DEFINES :=
endif
XS_ZERO_INIT_SIM_DEFINES := $(subst 32'h0,32\'h0,$(XS_ZERO_INIT_DEFINES))
XS_SIM_VFLAGS ?= +define+DIFFTEST $(foreach d,$(XS_ZERO_INIT_SIM_DEFINES),+define+$(d))
XS_EMU_PREFIX ?= taskset -c $(XS_EMU_CPU) $(shell if command -v stdbuf >/dev/null 2>&1; then echo "stdbuf -oL -eL"; fi)
# Reference-difftest CLI args shared by the gsim/grhsim run targets; override
# (e.g. XS_EMU_DIFF_ARGS=--no-diff) only for diagnostic no-difftest runs.
XS_EMU_DIFF_ARGS ?= --diff $(XS_ROOT_ABS)/ready-to-run/riscv64-nemu-interpreter-so
XS_RAM_TRACE_ARGS := $(if $(filter 1,$(XS_RAM_TRACE)),+trace_difftest_ram,)
XS_LOG_DIR ?= $(REPO_ROOT)/ptmp/xs/logs
XS_WAVEFORM_DIR ?= $(XS_LOG_DIR)
XS_LOG_DIR_ABS = $(abspath $(XS_LOG_DIR))
XS_WAVEFORM_DIR_ABS = $(abspath $(XS_WAVEFORM_DIR))
XS_WAVEFORM_PATH_ABS = $(if $(XS_WAVEFORM_PATH),$(if $(filter /%,$(XS_WAVEFORM_PATH)),$(XS_WAVEFORM_PATH),$(abspath $(XS_WAVEFORM_PATH))),)

XS_WORK_BASE ?= $(REPO_ROOT)/ptmp/xs
XS_RTL_BUILD ?= $(XS_WORK_BASE)/rtl
XS_REF_BUILD ?= $(XS_WORK_BASE)/ref
XS_REF_RTL_BUILD ?= $(XS_WORK_BASE)/ref-rtl
XS_GSIM_BUILD ?= $(XS_WORK_BASE)/gsim
XS_GSIM_PGO_BUILD ?= $(XS_WORK_BASE)/gsim-pgo
XS_GRHSIM_BUILD ?= $(XS_WORK_BASE)/grhsim
XS_RTL_DIR := $(XS_RTL_BUILD)/rtl
XS_VSRC_DIR ?= $(XS_ROOT)/difftest/src/test/vsrc/common
XS_GRHSIM_FILELIST ?= $(XS_GRHSIM_BUILD)/xs_grhsim.f
XS_GRHSIM_HIER_JSON ?= $(XS_GRHSIM_BUILD)/xs_grhsim_hier.json
XS_GRHSIM_HIER_JSON_ROUNDTRIP ?= 1
XS_GRHSIM_HIER_JSON_SKIP_SAFE_PASSES ?= 0
XS_GRHSIM_ROUNDTRIP_VERIFY ?= 1
XS_GRHSIM_STORE_GRH_CHECKPOINTS ?= 1
XS_GRHSIM_INSPECTION_ARTIFACTS ?= 1
XS_GRHSIM_FLAT_GRH_JSON ?= $(XS_GRHSIM_BUILD)/xiangshan_flat_grh.json
XS_GRHSIM_JSON ?= $(XS_GRHSIM_BUILD)/xiangshan_grhsim.json
XS_GRHSIM_ROUNDTRIP_JSON ?= $(XS_GRHSIM_BUILD)/xiangshan_grhsim_roundtrip.json
XS_GRHSIM_RESUME_FROM_FLAT_GRH_JSON ?= 0
XS_GRHSIM_EMIT_CPP_DIR ?= $(XS_GRHSIM_BUILD)/model
XS_GRHSIM_OVERWRITE_CPP ?= 1
# Function and translation-unit budgets apply only inside the emitter.
XS_GRHSIM_MAX_FUNCTION_LINES ?=
XS_GRHSIM_MAX_TU_BYTES ?= 1048576
XS_GRHSIM_MAX_OUTPUT_FILE_BYTES ?= 4294967296
XS_GRHSIM_MAX_SUPERNODE_NODES ?= 35
XS_GRHSIM_MERGE_WHEN_SIZE ?= 5
XS_GRHSIM_MERGE_TRACE ?=
XS_SIM_DEFINES ?= DIFFTEST
XS_SIM_DEFINES += $(XS_ZERO_INIT_DEFINES)
XS_ROOT_ABS := $(abspath $(XS_ROOT))
XS_NOOP_HOME ?= $(XS_ROOT_ABS)
XS_RTL_BUILD_ABS := $(abspath $(XS_RTL_BUILD))
XS_REF_BUILD_ABS := $(abspath $(XS_REF_BUILD))
XS_REF_RTL_BUILD_ABS := $(abspath $(XS_REF_RTL_BUILD))
XS_REF_RTL_DIR_ABS := $(XS_REF_RTL_BUILD_ABS)/rtl
XS_REF_SIM_TOP_V := $(XS_REF_RTL_DIR_ABS)/$(XS_SIM_TOP).$(XS_RTL_SUFFIX)
XS_GSIM_BUILD_ABS := $(abspath $(XS_GSIM_BUILD))
XS_GSIM_PGO_BUILD_ABS := $(abspath $(XS_GSIM_PGO_BUILD))
XS_GSIM_RTPROF_BUILD ?= $(XS_WORK_BASE)/gsim-rtprof
XS_GSIM_RTPROF_BUILD_ABS := $(abspath $(XS_GSIM_RTPROF_BUILD))
XS_GRHSIM_BUILD_ABS := $(abspath $(XS_GRHSIM_BUILD))
XS_RTL_DIR_ABS := $(abspath $(XS_RTL_DIR))
XS_VSRC_DIR_ABS := $(abspath $(XS_VSRC_DIR))
XS_GRHSIM_FILELIST_ABS := $(abspath $(XS_GRHSIM_FILELIST))
XS_GRHSIM_HIER_JSON_ABS := $(abspath $(XS_GRHSIM_HIER_JSON))
XS_GRHSIM_FLAT_GRH_JSON_ABS := $(abspath $(XS_GRHSIM_FLAT_GRH_JSON))
XS_GRHSIM_JSON_ABS := $(abspath $(XS_GRHSIM_JSON))
XS_GRHSIM_ROUNDTRIP_JSON_ABS := $(abspath $(XS_GRHSIM_ROUNDTRIP_JSON))
XS_SIM_TOP_V := $(XS_RTL_DIR_ABS)/$(XS_SIM_TOP).$(XS_RTL_SUFFIX)
XS_SIM_TOP_FIR := $(XS_RTL_DIR_ABS)/$(XS_SIM_TOP).fir
XS_GSIM_SUPERNODE_MAX_SIZE ?= 15
XS_DIFFTEST_GEN_DIR ?= $(XS_ROOT)/build/generated-src
XS_DIFFTEST_GEN_DIR_ABS := $(abspath $(XS_DIFFTEST_GEN_DIR))
XS_GRHSIM_INCLUDE_DIRS ?= $(XS_RTL_DIR_ABS) $(XS_VSRC_DIR_ABS) $(XS_DIFFTEST_GEN_DIR_ABS)
XS_GRHSIM_INCLUDE_FLAGS := $(foreach d,$(XS_GRHSIM_INCLUDE_DIRS),-I $(d))
XS_GRHSIM_DEFINE_FLAGS := $(foreach d,$(XS_SIM_DEFINES),-D "$(d)")
XS_DIFFTEST_MACROS := $(XS_ROOT)/build/generated-src/DifftestMacros.svh
XS_DIFFTEST_GSIM_EXTMODULE := $(XS_ROOT)/build/generated-src/difftest-extmodule.cpp
XS_GSIM_BIN ?= $(REF_GSIM_BIN)

# Native FIRRTL route: separate generator and model directories, no generated SV.
XS_FIRRTL_RTL_BUILD ?= $(XS_WORK_BASE)/firrtl-rtl
XS_FIRRTL_BUILD ?= $(XS_WORK_BASE)/firrtl-grhsim
XS_FIRRTL_SIMULATION_MODEL ?= event
XS_FIRRTL_CLOCK_PORT ?= clock
XS_FIRRTL_RESET_PORT ?= reset
XS_FIRRTL_SINGLE_CLOCK_MODELS := $(if $(filter single-clock,$(XS_FIRRTL_SIMULATION_MODEL)),--single-clock-models,)
# Keep generic SV/API emitter budgets unchanged. Snapshot legacy shared
# environment overrides before the FIRRTL target shadows the shared variables;
# an immediate value avoids a shared-to-specific recursive reference cycle.
# Shared command-line values retain GNU Make's higher priority at the target.
ifeq ($(origin XS_FIRRTL_GRHSIM_MAX_TU_BYTES),undefined)
XS_FIRRTL_GRHSIM_MAX_TU_BYTES := $(if $(filter environment,$(origin XS_GRHSIM_MAX_TU_BYTES)),$(XS_GRHSIM_MAX_TU_BYTES),16777216)
endif
ifeq ($(origin XS_FIRRTL_GRHSIM_MAX_OUTPUT_FILE_BYTES),undefined)
XS_FIRRTL_GRHSIM_MAX_OUTPUT_FILE_BYTES := $(if $(filter environment,$(origin XS_GRHSIM_MAX_OUTPUT_FILE_BYTES)),$(XS_GRHSIM_MAX_OUTPUT_FILE_BYTES),34359738368)
endif
# Same-input GSIM whole-route reference is 779.02 s; 1.1x is 856.922 s. Keep the
# default hard kill below that budget so a slow full-chip run cannot consume an
# unbounded worker while the performance gate is being investigated.
XS_FIRRTL_GENERATION_TIMEOUT ?= 14m
# Set this from the same-input GSIM C++ compilation wall time (at most 1.1x).
# Generation time is a separate measurement and cannot provide this budget.
XS_FIRRTL_COMPILE_TIMEOUT ?=
# Run full-chip work in a separate cgroup so a memory limit cannot kill the
# invoking agent or its recorder. The inner targets retain their time budgets.
XS_FIRRTL_MEMORY_MAX_BYTES ?= $(if $(filter single-clock,$(XS_FIRRTL_SIMULATION_MODEL)),103079215104,137438953472)
XS_FIRRTL_MANAGED_OOM_PREFERENCE ?= none
XS_FIRRTL_MEMORY_PRESSURE_PERCENT ?= $(if $(filter single-clock,$(XS_FIRRTL_SIMULATION_MODEL)),15,)
XS_FIRRTL_MEMORY_PRESSURE_SECONDS ?= 3
# Optional service-wide hard deadline; empty preserves the inner-target budgets.
XS_FIRRTL_RUNTIME_MAX_SECONDS ?=
XS_FIRRTL_CAPPED_TARGET ?= xs-firrtl-grhsim
XS_FIRRTL_RESOURCE_REPORT ?= $(XS_FIRRTL_BUILD)/resource-$(XS_FIRRTL_CAPPED_TARGET).json
# A prepared ingest request owns its sources and options; the legacy variables
# below remain defaults only for requests generated from XS_FIRRTL_INPUT.
XS_FIRRTL_SOURCES_MANIFEST ?=
XS_FIRRTL_INPUT_EXPLICIT := $(if $(filter undefined,$(origin XS_FIRRTL_INPUT)),0,1)
XS_FIRRTL_GENERATE_DEFAULT := $(if $(strip $(XS_FIRRTL_SOURCES_MANIFEST)),0,$(if $(filter 1,$(XS_FIRRTL_INPUT_EXPLICIT)),0,1))
XS_FIRRTL_INPUT ?= $(abspath $(XS_FIRRTL_RTL_BUILD))/rtl/$(XS_SIM_TOP).fir
XS_FIRRTL_MANIFEST ?= $(XS_FIRRTL_BUILD)/sources.json
XS_FIRRTL_HARNESS_INPUTS ?= $(XS_FIRRTL_BUILD)/harness-inputs
XS_FIRRTL_HARNESS_SOURCE ?= $(XS_DIFFTEST_GEN_DIR_ABS)
XS_FIRRTL_HARNESS_REFRESH ?= 0
# SimJTAG has no source annotation in the frozen Chisel FIRRTL.
XS_FIRRTL_SV_SOURCES ?= $(XS_VSRC_DIR_ABS)/SimJTAG.v
XS_FIRRTL_INCLUDE_DIRS ?= $(XS_VSRC_DIR_ABS) $(XS_DIFFTEST_GEN_DIR_ABS)
XS_FIRRTL_RESOURCE_ROOTS ?= $(XS_VSRC_DIR_ABS)
XS_FIRRTL_ANNOTATION_FILES ?=
XS_FIRRTL_NODE_ANNOTATIONS ?= on
XS_FIRRTL_LOWER_THREADS ?= 1
XS_FIRRTL_FLATTEN_THREADS ?=
XS_FIRRTL_INIT_POLICY ?= unknown
XS_FIRRTL_INVALID_POLICY ?= unknown
XS_FIRRTL_ENABLED_LAYERS ?= Verification.Assert Verification.Assume Verification.Cover
XS_GRHSIM_MODEL_OUTPUT ?= $(XS_GRHSIM_EMIT_CPP_DIR)
# JSONL lifecycle journal for every FIRRTL/GRH pass and C++ emission stage.
# Keep it under ptmp so a full-chip run can be audited without polluting the
# source tree; override this path for a separately archived evidence bundle.
XS_FIRRTL_STAGE_LOG ?= $(XS_LOG_DIR)/xs_firrtl_stage_$(RUN_ID).jsonl
XS_FIRRTL_PIPELINE_MANIFEST ?= $(XS_FIRRTL_BUILD)/pipeline-manifest.json
FIRRTL_INGEST_BENCH_WORK ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F12/whole-chip
FIRRTL_INGEST_BENCH_ARGS ?=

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
	run_hdlbits_grhsim run_all_hdlbits_grhsim_tests xs_rtl xs_gsim_rtl xs_grhsim_filelist xs_grhsim_hier_json xs_grhsim xs_ref_emu xs_gsim_emu \
	run_xs_ref_emu run_xs_gsim_emu \
	xs_gsim_emu_pgo xs_gsim_emu_rtprof xs_gsim_export_precoarsen \
	xs_grhsim_emu xs_grhsim_build_emu xs_grhsim_emu_pgo xs_grhsim_build_emu_pgo \
	clean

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
		-DCMAKE_CXX_COMPILER=$(CXX) $(WOLVRIX_CMAKE_ARGS)
	$(CMAKE) --build $(WOLVRIX_BUILD_DIR) $(if $(strip $(WOLVRIX_BUILD_TARGETS)),--target $(WOLVRIX_BUILD_TARGETS))

build_fst_roi_discovery:
	@$(MAKE) --no-print-directory -C $(FST_ROI_DISCOVERY_DIR) all

test_fst_roi_discovery:
	@$(MAKE) --no-print-directory -C $(FST_ROI_DISCOVERY_DIR) test

clean_fst_roi_discovery:
	@$(MAKE) --no-print-directory -C $(FST_ROI_DISCOVERY_DIR) clean

FST_DIFF_DIR := $(REPO_ROOT)/tools/fst_tools/fst_diff

build_fst_diff:
	@$(MAKE) --no-print-directory -C $(FST_DIFF_DIR) all

clean_fst_diff:
	@$(MAKE) --no-print-directory -C $(FST_DIFF_DIR) clean

$(WOLVRIX_APP): build

.PHONY: test_wolvrix
test_wolvrix: build
	mkdir -p $(WOLVRIX_TEST_TMP) $(WOLVRIX_TEST_CCACHE)
	TMPDIR=$(WOLVRIX_TEST_TMP) CCACHE_DIR=$(WOLVRIX_TEST_CCACHE) ctest --test-dir $(WOLVRIX_BUILD_DIR) --output-on-failure $(if $(strip $(WOLVRIX_TEST_REGEX)),--no-tests=error -R '$(WOLVRIX_TEST_REGEX)')

.PHONY: test_grh_semantic_tree
test_grh_semantic_tree:
	mkdir -p $(WOLVRIX_TEST_TMP) $(WOLVRIX_TEST_CCACHE)
	TMPDIR=$(WOLVRIX_TEST_TMP) CCACHE_DIR=$(WOLVRIX_TEST_CCACHE) $(CMAKE) -S $(WOLVRIX_DIR) -B $(WOLVRIX_BUILD_DIR)
	TMPDIR=$(WOLVRIX_TEST_TMP) CCACHE_DIR=$(WOLVRIX_TEST_CCACHE) $(CMAKE) --build $(WOLVRIX_BUILD_DIR) --target grh-semantic-tree -j 4
	TMPDIR=$(WOLVRIX_TEST_TMP) CCACHE_DIR=$(WOLVRIX_TEST_CCACHE) ctest --test-dir $(WOLVRIX_BUILD_DIR) -R '^grh-semantic-tree$$' --output-on-failure

.PHONY: test_f19_semantic_json
test_f19_semantic_json:
	mkdir -p $(WOLVRIX_TEST_TMP) $(WOLVRIX_TEST_CCACHE)
	TMPDIR=$(WOLVRIX_TEST_TMP) CCACHE_DIR=$(WOLVRIX_TEST_CCACHE) $(CMAKE) -S $(WOLVRIX_DIR) -B $(WOLVRIX_BUILD_DIR)
	TMPDIR=$(WOLVRIX_TEST_TMP) CCACHE_DIR=$(WOLVRIX_TEST_CCACHE) $(CMAKE) --build $(WOLVRIX_BUILD_DIR) --target store-semantic-tree-json store-json load-json-file grh-tests grh-semantic-tree firrtl-semantic-tree -j 4
	TMPDIR=$(WOLVRIX_TEST_TMP) CCACHE_DIR=$(WOLVRIX_TEST_CCACHE) ctest --test-dir $(WOLVRIX_BUILD_DIR) -R '^(store-semantic-tree-json|store-json|load-json-file|grh-tests|grh-semantic-tree|firrtl-semantic-tree)$$' --output-on-failure

F19_ASAN_BUILD_DIR ?= $(WOLVRIX_DIR)/build/asan-f19
F19_ASAN_FLAGS := -fsanitize=address -fno-omit-frame-pointer
.PHONY: test_f19_semantic_json_asan
test_f19_semantic_json_asan:
	mkdir -p $(WOLVRIX_TEST_TMP) $(WOLVRIX_TEST_CCACHE)
	TMPDIR=$(WOLVRIX_TEST_TMP) CCACHE_DIR=$(WOLVRIX_TEST_CCACHE) $(CMAKE) -S $(WOLVRIX_DIR) -B $(F19_ASAN_BUILD_DIR) \
		-DCMAKE_BUILD_TYPE=Debug -DCMAKE_C_FLAGS="$(F19_ASAN_FLAGS)" -DCMAKE_CXX_FLAGS="$(F19_ASAN_FLAGS)" \
		-DCMAKE_EXE_LINKER_FLAGS="-fsanitize=address" -DCMAKE_SHARED_LINKER_FLAGS="-fsanitize=address"
	TMPDIR=$(WOLVRIX_TEST_TMP) CCACHE_DIR=$(WOLVRIX_TEST_CCACHE) $(CMAKE) --build $(F19_ASAN_BUILD_DIR) --target store-semantic-tree-json grh-semantic-tree firrtl-semantic-tree -j 4
	ASAN_OPTIONS=detect_leaks=1 TMPDIR=$(WOLVRIX_TEST_TMP) CCACHE_DIR=$(WOLVRIX_TEST_CCACHE) ctest --test-dir $(F19_ASAN_BUILD_DIR) -R '^(store-semantic-tree-json|grh-semantic-tree|firrtl-semantic-tree)$$' --output-on-failure

# F28 replaces source provenance with named leaf Nodes and real op membership.
F28_WORK ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F28
F28_INPUT ?= $(REPO_ROOT)/reference/gsim/test/dump-semantic-lineage.fir
F28_MANIFEST ?=
F28_GSIM_BINARY ?= $(REF_GSIM_ROOT)/build/gsim/gsim
F28_CAPTURE_ARGS ?=
F28_COMPARE_ARGS ?=
F28_TEST_ARGS ?=
.PHONY: test_f28_semantic_tree capture_f28_semantic_tree compare_f28_semantic_tree test_f28_semantic_comparison
test_f28_semantic_tree:
	@mkdir -p "$(F28_WORK)/tests" $(WOLVRIX_TEST_TMP) $(WOLVRIX_TEST_CCACHE)
	@set -o pipefail; TMPDIR=$(WOLVRIX_TEST_TMP) CCACHE_DIR=$(WOLVRIX_TEST_CCACHE) $(CMAKE) -S $(WOLVRIX_DIR) -B $(WOLVRIX_BUILD_DIR) 2>&1 | tee "$(F28_WORK)/tests/configure.log"
	@set -o pipefail; TMPDIR=$(WOLVRIX_TEST_TMP) CCACHE_DIR=$(WOLVRIX_TEST_CCACHE) $(CMAKE) --build $(WOLVRIX_BUILD_DIR) --target grh-semantic-tree store-semantic-tree-json store-json load-json-file grh-tests firrtl-semantic-tree ingest-mixed firrtl-comb firrtl-aggregate firrtl-state firrtl-memory firrtl-effects transform-hier-flatten transform-xmr-resolve-inout transform-xmr-resolve-storage transform-xmr-resolve-generate transform-split-static-array transform-dead-code-elim transform-comb-loop-elim grh-to-grhsim-tests grhsim-transform-tests grhsim-firrtl-nodes -j 4 2>&1 | tee "$(F28_WORK)/tests/build.log"
	@set -o pipefail; TMPDIR=$(WOLVRIX_TEST_TMP) CCACHE_DIR=$(WOLVRIX_TEST_CCACHE) ctest --test-dir $(WOLVRIX_BUILD_DIR) -R '^(grh-semantic-tree|store-semantic-tree-json|store-json|load-json-file|grh-tests|firrtl-semantic-tree|firrtl-semantic-abi|firrtl-(comb|aggregate|state|memory|effects)|transform-hier-flatten|transform-xmr-resolve-(inout|storage|generate)|transform-(split-static-array|dead-code-elim|comb-loop-elim)|grh-to-grhsim-tests|grhsim-transform-tests|grhsim-firrtl-nodes)$$' --output-on-failure $(F28_TEST_ARGS) 2>&1 | tee "$(F28_WORK)/tests/test.log"

capture_f28_semantic_tree:
	@mkdir -p "$(F28_WORK)"
	@set -o pipefail; PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/capture_f28_semantic_tree.py --firrtl "$(abspath $(F28_INPUT))" --output "$(abspath $(F28_WORK))" --gsim-binary "$(abspath $(F28_GSIM_BINARY))" $(if $(F28_MANIFEST),--manifest "$(abspath $(F28_MANIFEST))",) $(F28_CAPTURE_ARGS) 2>&1 | tee "$(F28_WORK)/capture.log"

compare_f28_semantic_tree:
	@mkdir -p "$(F28_WORK)/comparison"
	@set -o pipefail; PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/compare_f28_semantic_tree.py --grh "$(abspath $(F28_WORK))/flatten.json" --gsim-dir "$(abspath $(F28_WORK))/gsim" --output "$(abspath $(F28_WORK))/comparison" $(F28_COMPARE_ARGS) 2>&1 | tee "$(F28_WORK)/comparison/run.log"

test_f28_semantic_comparison:
	@mkdir -p "$(F28_WORK)/comparison-tests"
	@set -o pipefail; TMPDIR="$(abspath $(F28_WORK))/comparison-tests" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover -s scripts -p 'test_semantic_bitvector.py' -v 2>&1 | tee "$(F28_WORK)/comparison-tests/bitvector.log"
	@set -o pipefail; TMPDIR="$(abspath $(F28_WORK))/comparison-tests" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover -s scripts -p 'test_compare_f28_semantic_tree.py' -v 2>&1 | tee "$(F28_WORK)/comparison-tests/test.log"

# Frozen GSIM binary for the F32 formal no-export/no-trace benchmark group.
F32_GSIM_BENCH_BUILD ?= $(F32_WORK)/phase6/gsim-build
F32_GSIM_BENCH_GMP_ROOT ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F26/gsim-upstream/gmp/root
F32_GSIM_BENCH_CXXFLAGS ?=
.PHONY: f32_gsim_benchmark_build
f32_gsim_benchmark_build:
	@mkdir -p "$(F32_WORK)/phase6/build"
	@set -o pipefail; f32_build_log="$(F32_WORK)/phase6/build/gsim-build-$$(date -u +%Y%m%dT%H%M%S%N).log"; \
		CXXFLAGS="-I$(abspath $(F32_GSIM_BENCH_GMP_ROOT))/usr/include/x86_64-linux-gnu $(F32_GSIM_BENCH_CXXFLAGS)" \
		LIBRARY_PATH="$(abspath $(F32_GSIM_BENCH_GMP_ROOT))/usr/lib/x86_64-linux-gnu" \
		$(MAKE) --no-print-directory -C "$(REPO_ROOT)/reference/gsim" build-gsim \
		BUILD_DIR="$(abspath $(F32_GSIM_BENCH_BUILD))" \
		2>&1 | tee "$$f32_build_log"

# Legacy F26 source-SID analysis and F27 offline replay entry points retired by F28.

F29_WORK ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F29
F29_INPUT ?= $(F28_INPUT)
F29_MANIFEST ?=
F29_GSIM_BUILD ?= $(abspath $(F29_WORK))/gsim-build
F29_GSIM_BINARY ?= $(F29_GSIM_BUILD)/gsim/gsim
F29_GMP_ROOT ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F26/gsim-upstream/gmp/root
F29_CAPTURE_ARGS ?=
F29_TEST_ARGS ?= --timeout 60
F29_NATIVE_TRACE_ARTIFACTS ?=
.PHONY: test_f29_exchange_contract verify_f29_exchange test_f29_exchange_gsim export_f29_full_split_exchange compare_f29_full_exchange benchmark_f29_pass_trace
test_f29_exchange_contract:
	@mkdir -p "$(F29_WORK)/tests"
	@set -o pipefail; PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover -s scripts -p 'test_semantic_node_exchange.py' -v 2>&1 | tee "$(F29_WORK)/tests/exchange-contract.log"

test_f29_exchange_gsim:
	@mkdir -p "$(F29_WORK)/tests"
	@set -o pipefail; CXXFLAGS="-I$(F29_GMP_ROOT)/usr/include/x86_64-linux-gnu" LIBRARY_PATH="$(F29_GMP_ROOT)/usr/lib/x86_64-linux-gnu" $(MAKE) -C reference/gsim test-semantic-node-exchange BUILD_DIR="$(F29_GSIM_BUILD)" SEMANTIC_EXCHANGE_TEST_OUTPUT="$(abspath $(F29_WORK))/gsim-exchange-tests" PYTHON="$(if $(findstring /,$(PYTHON)),$(abspath $(PYTHON)),$(PYTHON))" -j4 2>&1 | tee "$(F29_WORK)/tests/gsim-exchange.log"

F29_EXCHANGE_BUNDLE ?= $(F29_WORK)/exchange/gsim
F29_EXCHANGE_ARGS ?=
verify_f29_exchange:
	@mkdir -p "$(F29_WORK)/tests" "$(F29_WORK)/tmp"
	@set -o pipefail; TMPDIR="$(abspath $(F29_WORK))/tmp" SQLITE_TMPDIR="$(abspath $(F29_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/semantic_node_exchange.py --bundle "$(F29_EXCHANGE_BUNDLE)" $(F29_EXCHANGE_ARGS) 2>&1 | tee "$(F29_WORK)/tests/exchange-verification.log"

.PHONY: test_f29_exchange_pipeline
test_f29_exchange_pipeline: $(if $(filter 1,$(SKIP_PY_INSTALL)),,py_install)
	@mkdir -p "$(F29_WORK)/tests"
	@set -o pipefail; F29_WORK="$(abspath $(F29_WORK))" F29_GSIM_BINARY="$(abspath $(F29_GSIM_BINARY))" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover -s scripts -p 'test_f29_exchange_pipeline.py' -v 2>&1 | tee "$(F29_WORK)/tests/exchange-pipeline.log"

F29_FULL_INPUT ?= $(REPO_ROOT)/build/xs/rtl/rtl/SimTop.fir
F29_FULL_MANIFEST ?= $(REPO_ROOT)/ptmp/semantic-bindings/F26/grh/ingest-request.json
F29_FULL_WORK ?= $(F29_WORK)/full-split-array
F29_FULL_SKIP_COMB ?= 1
F29_FULL_INDEPENDENT_SNAPSHOTS ?= 0
F29_FULL_REUSE_GRH_SPLIT ?=
F29_FULL_REUSE_GRH_COMB ?=
.PHONY: export_f29_full_split_exchange
export_f29_full_split_exchange: $(if $(filter 1,$(SKIP_PY_INSTALL)),,py_install)
	@mkdir -p "$(abspath $(F29_FULL_WORK))/tests" "$(abspath $(F29_FULL_WORK))/tmp"
	@set -o pipefail; TMPDIR="$(abspath $(F29_FULL_WORK))/tmp" SQLITE_TMPDIR="$(abspath $(F29_FULL_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/export_f29_full_split_exchange.py \
		--firrtl "$(abspath $(F29_FULL_INPUT))" \
		--manifest "$(abspath $(F29_FULL_MANIFEST))" \
		--gsim-binary "$(abspath $(F29_GSIM_BINARY))" \
		--output "$(abspath $(F29_FULL_WORK))" \
		$(if $(filter 1,$(F29_FULL_SKIP_COMB)),--skip-comb,) \
		$(if $(strip $(F29_FULL_REUSE_GRH_SPLIT)),--reuse-grh-split "$(abspath $(F29_FULL_REUSE_GRH_SPLIT))",) \
		$(if $(strip $(F29_FULL_REUSE_GRH_COMB)),--reuse-grh-comb "$(abspath $(F29_FULL_REUSE_GRH_COMB))",) \
		$(if $(filter 0,$(F29_FULL_INDEPENDENT_SNAPSHOTS)),--no-independent-snapshots,) 2>&1 | tee "$(abspath $(F29_FULL_WORK))/tests/export.log"

compare_f29_full_exchange:
	@mkdir -p "$(abspath $(F29_FULL_WORK))/tests" "$(abspath $(F29_FULL_WORK))/tmp"
	@set -o pipefail; TMPDIR="$(abspath $(F29_FULL_WORK))/tmp" SQLITE_TMPDIR="$(abspath $(F29_FULL_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/compare_f29_full_exchange.py \
		--output "$(abspath $(F29_FULL_WORK))" 2>&1 | tee "$(abspath $(F29_FULL_WORK))/tests/compare.log"

F29_NODE_NAMES_GRH ?= $(F29_FULL_WORK)/grh-split
F29_NODE_NAMES_GSIM ?= $(F29_FULL_WORK)/gsim-split
F29_NODE_NAMES_WORK ?= $(F29_FULL_WORK)/node-names
.PHONY: compare_f29_node_names
compare_f29_node_names:
	@mkdir -p "$(abspath $(F29_NODE_NAMES_WORK))/tests" "$(abspath $(F29_NODE_NAMES_WORK))/tmp"
	@set -o pipefail; TMPDIR="$(abspath $(F29_NODE_NAMES_WORK))/tmp" SQLITE_TMPDIR="$(abspath $(F29_NODE_NAMES_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/compare_f29_node_names.py \
		--grh-bundle "$(abspath $(F29_NODE_NAMES_GRH))" \
		--gsim-bundle "$(abspath $(F29_NODE_NAMES_GSIM))" \
		--output "$(abspath $(F29_NODE_NAMES_WORK))" 2>&1 | tee "$(abspath $(F29_NODE_NAMES_WORK))/tests/compare.log"

F29_UNMATCHED_NAMES ?= $(F29_FULL_WORK)/node-names-v2
F29_UNMATCHED_WORK ?= $(F29_FULL_WORK)/unmatched-analysis
.PHONY: analyze_f29_unmatched
analyze_f29_unmatched:
	@mkdir -p "$(abspath $(F29_UNMATCHED_WORK))/tests" "$(abspath $(F29_UNMATCHED_WORK))/tmp"
	@set -o pipefail; TMPDIR="$(abspath $(F29_UNMATCHED_WORK))/tmp" SQLITE_TMPDIR="$(abspath $(F29_UNMATCHED_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/analyze_f29_unmatched.py \
		--full-work "$(abspath $(F29_FULL_WORK))" --names-work "$(abspath $(F29_UNMATCHED_NAMES))" \
		--output "$(abspath $(F29_UNMATCHED_WORK))" 2>&1 | tee "$(abspath $(F29_UNMATCHED_WORK))/tests/analyze.log"

F29_PASS_TRACE_WORK ?= $(F29_WORK)/pass-trace-benchmark
F29_PASS_TRACE_FLATTEN_JSON ?=
F29_PASS_TRACE_TOP ?= SimTop
F29_PASS_TRACE_SOURCE_ONLY ?= 0
F29_PASS_TRACE_SKIP_COMB ?= 0
F29_PASS_TRACE_VALIDATE_AFTER ?= 0
F29_PASS_TRACE_PROFILE_SPLIT ?= 0
F29_PASS_TRACE_VERIFY_AFTER ?= 0
F29_PASS_TRACE_MODE ?= both
F29_PASS_TRACE_SPLIT_TIMEOUT_S ?= 49.046
.PHONY: benchmark_f29_pass_trace
benchmark_f29_pass_trace: $(if $(filter 1,$(SKIP_PY_INSTALL)),,py_install)
	@mkdir -p "$(abspath $(F29_PASS_TRACE_WORK))"
	@set -o pipefail; WOLVRIX_SPLIT_STATIC_ARRAY_PROGRESS_MARKER="$(abspath $(F29_PASS_TRACE_WORK))/split-progress.marker" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/benchmark_f29_pass_trace.py \
		--firrtl "$(abspath $(F29_FULL_INPUT))" \
		--manifest "$(abspath $(F29_FULL_MANIFEST))" \
		--output "$(abspath $(F29_PASS_TRACE_WORK))" \
		--top "$(F29_PASS_TRACE_TOP)" \
		--mode "$(F29_PASS_TRACE_MODE)" \
		--split-timeout-s "$(F29_PASS_TRACE_SPLIT_TIMEOUT_S)" \
		$(if $(filter 1,$(F29_PASS_TRACE_SOURCE_ONLY)),--source-only,) \
		$(if $(filter 1,$(F29_PASS_TRACE_SKIP_COMB)),--skip-comb,) \
		$(if $(filter 1,$(F29_PASS_TRACE_VALIDATE_AFTER)),--validate-after,) \
		$(if $(filter 1,$(F29_PASS_TRACE_PROFILE_SPLIT)),--profile-split,) \
		$(if $(filter 1,$(F29_PASS_TRACE_VERIFY_AFTER)),--verify-after,) \
		$(if $(strip $(F29_PASS_TRACE_FLATTEN_JSON)),--flatten-json "$(abspath $(F29_PASS_TRACE_FLATTEN_JSON))",) \
		2>&1 | tee "$(abspath $(F29_PASS_TRACE_WORK))/benchmark.log"

F30_WORK ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F30
F30_BENCH_WORK ?= $(F30_WORK)/benchmark
F30_BENCH_PACKAGE ?=
F30_BENCH_IDENTITY ?=
F30_BENCH_MODE ?= no-trace
F30_BENCH_VERIFY ?= 0
F30_BENCH_PROFILE_FLATTEN ?= 0
F30_BENCH_PROFILE_SPLIT ?= 0
F30_BENCH_RESOURCE_GUARD ?= 0
F30_BENCH_RESOURCE_RSS_GIB ?= 96
F30_BENCH_RESOURCE_PSI_PERCENT ?= 25
F30_BENCH_RESOURCE_PSI_SECONDS ?= 8
F30_BENCH_RESOURCE_INTERVAL_S ?= 0.25
F30_BENCH_GSIM_REFERENCE ?=
.PHONY: snapshot_f30_package
.PHONY: test_f30_package_snapshot
.PHONY: test_f30_benchmark_contract
.PHONY: test_f30_resource_guard
.PHONY: test_f30_alignment_contract analyze_f30_alignment diagnose_f30_alignment_queries resume_f30_alignment_export
test_f30_alignment_contract:
	@mkdir -p "$(F30_WORK)/tests"
	@set -o pipefail; PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover -s scripts -p 'test_analyze_f30_alignment.py' -v 2>&1 | tee "$(F30_WORK)/tests/alignment-contract.log"

F30_ALIGN_COMB ?= $(F30_WORK)/candidate/pilot-trace-verified/trace/comb-loop-elim
F30_ALIGN_SPLIT ?= $(F30_WORK)/candidate/pilot-trace-verified/trace/split-static-array
F30_ALIGN_GSIM ?= $(F29_WORK)/full-split-fallback-readers-v2-20261114
F30_ALIGN_WORK ?= $(F30_WORK)/alignment
F30_ALIGN_VERIFY_WORKERS ?= 3
F30_CONNECTION_DIFF_ANALYSIS ?= $(F30_ALIGN_WORK)
F30_CONNECTION_DIFF_WORK ?= $(F30_CONNECTION_DIFF_ANALYSIS)/connection-differences
F30_CONNECTION_DIFF_TOP_COUNT ?= 20
.PHONY: export_f30_connection_differences test_f30_connection_differences
export_f30_connection_differences:
	@mkdir -p "$(abspath $(F30_CONNECTION_DIFF_WORK))/tmp"
	@TMPDIR="$(abspath $(F30_CONNECTION_DIFF_WORK))/tmp" SQLITE_TMPDIR="$(abspath $(F30_CONNECTION_DIFF_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/export_f30_connection_differences.py --analysis "$(abspath $(F30_CONNECTION_DIFF_ANALYSIS))" --output "$(abspath $(F30_CONNECTION_DIFF_WORK))" --top-count "$(F30_CONNECTION_DIFF_TOP_COUNT)" > "$(abspath $(F30_CONNECTION_DIFF_WORK))/run.log" 2>&1

test_f30_connection_differences:
	@mkdir -p "$(F30_WORK)/tests" "$(F30_WORK)/tmp"
	@set -o pipefail; TMPDIR="$(abspath $(F30_WORK))/tmp" SQLITE_TMPDIR="$(abspath $(F30_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover -s scripts -p 'test_export_f30_connection_differences.py' -v 2>&1 | tee "$(F30_WORK)/tests/connection-differences-contract.log"

F30_CASES_WORK ?= $(F30_ALIGN_WORK)/case-inspection
F30_CASE_IDS ?= 1811547 1811548 1811549 7706875 243195 76035 184565 9335326 9494308
F30_CASE_ENGINE ?= grh
F30_CASES_QUERY_PLANS_ONLY ?= 0
F30_CASES_ALL_UNMATCHED ?= 0
.PHONY: inspect_f30_alignment_cases test_f30_alignment_cases
inspect_f30_alignment_cases:
	@mkdir -p "$(F30_CASES_WORK)"
	@set -o pipefail; PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/inspect_f30_alignment_cases.py --analysis "$(abspath $(F30_ALIGN_WORK))" --output "$(abspath $(F30_CASES_WORK))" --engine "$(F30_CASE_ENGINE)" --ids "$(F30_CASE_IDS)" $(if $(filter 1,$(F30_CASES_QUERY_PLANS_ONLY)),--query-plans-only,) $(if $(filter 1,$(F30_CASES_ALL_UNMATCHED)),--all-unmatched,) 2>&1 | tee "$(F30_CASES_WORK)/run.log"

test_f30_alignment_cases:
	@mkdir -p "$(F30_WORK)/tests" "$(F30_WORK)/tmp"
	@set -o pipefail; TMPDIR="$(abspath $(F30_WORK))/tmp" SQLITE_TMPDIR="$(abspath $(F30_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover -s scripts -p 'test_inspect_f30_alignment_cases.py' -v 2>&1 | tee "$(F30_WORK)/tests/alignment-cases.log"

diagnose_f30_alignment_queries:
	@PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/analyze_f30_alignment.py --output "$(abspath $(F30_ALIGN_WORK))" --query-plans

resume_f30_alignment_export:
	@mkdir -p "$(F30_ALIGN_WORK)/tmp"
	@TMPDIR="$(abspath $(F30_ALIGN_WORK))/tmp" SQLITE_TMPDIR="$(abspath $(F30_ALIGN_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/analyze_f30_alignment.py --output "$(abspath $(F30_ALIGN_WORK))" --resume-export > "$(F30_ALIGN_WORK)/resume-export.log" 2>&1

analyze_f30_alignment:
	@mkdir -p "$(F30_ALIGN_WORK)/tmp"
	@TMPDIR="$(abspath $(F30_ALIGN_WORK))/tmp" SQLITE_TMPDIR="$(abspath $(F30_ALIGN_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/analyze_f30_alignment.py --grh-comb "$(abspath $(F30_ALIGN_COMB))" --grh-split "$(abspath $(F30_ALIGN_SPLIT))" --gsim-work "$(abspath $(F30_ALIGN_GSIM))" --output "$(abspath $(F30_ALIGN_WORK))" --verification-workers "$(F30_ALIGN_VERIFY_WORKERS)" > "$(F30_ALIGN_WORK)/run.log" 2>&1

test_f30_benchmark_contract:
	@mkdir -p "$(F30_WORK)/tests"
	@set -o pipefail; PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover -s scripts -p 'test_benchmark_f30_pipeline.py' -v 2>&1 | tee "$(F30_WORK)/tests/benchmark-contract.log"

test_f30_resource_guard:
	@mkdir -p "$(F30_WORK)/tests"
	@set -o pipefail; PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover -s scripts -p 'test_f30_resource_guard.py' -v 2>&1 | tee "$(F30_WORK)/tests/resource-guard-contract.log"

test_f30_package_snapshot:
	@mkdir -p "$(F30_WORK)/tests"
	@set -o pipefail; PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover -s scripts -p 'test_snapshot_f30_package.py' -v 2>&1 | tee "$(F30_WORK)/tests/package-snapshot-contract.log"

F30_SNAPSHOT_OUTPUT ?= $(F30_WORK)/candidate/package
F30_SNAPSHOT_ARGS ?=
snapshot_f30_package:
	@mkdir -p "$(F30_WORK)/tests"
	@PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/snapshot_f30_package.py --output "$(abspath $(F30_SNAPSHOT_OUTPUT))" $(F30_SNAPSHOT_ARGS) > "$(F30_WORK)/tests/snapshot-package.log" 2>&1

.PHONY: test_f30_performance_contract compare_f30_performance
test_f30_performance_contract:
	@mkdir -p "$(F30_WORK)/tests"
	@set -o pipefail; PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover -s scripts -p 'test_compare_f30_performance.py' -v 2>&1 | tee "$(F30_WORK)/tests/performance-contract.log"

F30_PERF_BEFORE ?=
F30_PERF_AFTER ?=
F30_PERF_WORK ?= $(F30_WORK)/performance-comparison
F30_PERF_JITTER_RELATIVE ?= 0.03
F30_PERF_JITTER_ABSOLUTE_S ?= 0.010
compare_f30_performance:
	@mkdir -p "$(F30_PERF_WORK)"
	@PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/compare_f30_performance.py --before $(F30_PERF_BEFORE) --after $(F30_PERF_AFTER) --jitter-relative "$(F30_PERF_JITTER_RELATIVE)" --jitter-absolute-s "$(F30_PERF_JITTER_ABSOLUTE_S)" --output "$(abspath $(F30_PERF_WORK))" > "$(F30_PERF_WORK)/run.log" 2>&1

# F30 GSIM reference: direct raw FIRRTL through SplitArray, always without trace.
F30_GSIM_BENCH_BINARY ?= $(F29_GSIM_BINARY)
F30_GSIM_BENCH_SOURCE ?= $(REPO_ROOT)/reference/gsim
F30_GSIM_BENCH_WORK ?= $(F30_WORK)/gsim-reference/run-1
.PHONY: benchmark_f30_gsim
benchmark_f30_gsim:
	@mkdir -p "$(abspath $(F30_GSIM_BENCH_WORK))/tmp"
	@TMPDIR="$(abspath $(F30_GSIM_BENCH_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/benchmark_f30_gsim.py --binary "$(abspath $(F30_GSIM_BENCH_BINARY))" --source-root "$(abspath $(F30_GSIM_BENCH_SOURCE))" --firrtl "$(abspath $(F29_FULL_INPUT))" --output "$(abspath $(F30_GSIM_BENCH_WORK))" > "$(abspath $(F30_GSIM_BENCH_WORK))/run.log" 2>&1

# Export only the native GSIM pass bundle; analysis/replay is a separate target.
F30_GSIM_EXPORT_WORK ?= $(F30_WORK)/gsim-export
F30_GSIM_EXPORT_TIMEOUT ?= 900
.PHONY: export_f30_gsim_split
export_f30_gsim_split:
	@test ! -e "$(abspath $(F30_GSIM_EXPORT_WORK))/gsim-split/evolution.tsv"
	@mkdir -p "$(abspath $(F30_GSIM_EXPORT_WORK))/model" "$(abspath $(F30_GSIM_EXPORT_WORK))/tmp"
	@sha256sum "$(abspath $(F29_GSIM_BINARY))" "$(abspath $(F29_FULL_INPUT))" > "$(abspath $(F30_GSIM_EXPORT_WORK))/inputs.sha256"
	@TMPDIR="$(abspath $(F30_GSIM_EXPORT_WORK))/tmp" /usr/bin/time -v -o "$(abspath $(F30_GSIM_EXPORT_WORK))/resources.log" timeout --signal=TERM --kill-after=15 "$(F30_GSIM_EXPORT_TIMEOUT)" \
		"$(abspath $(F29_GSIM_BINARY))" --dir "$(abspath $(F30_GSIM_EXPORT_WORK))/model" --stop-after-stage=SplitArray \
		--semantic-node-exchange="$(abspath $(F30_GSIM_EXPORT_WORK))/gsim-split" --semantic-node-exchange-mode=trace \
		--trace-input-sha256="$$(sha256sum "$(abspath $(F29_FULL_INPUT))" | cut -d ' ' -f1)" "$(abspath $(F29_FULL_INPUT))" > "$(abspath $(F30_GSIM_EXPORT_WORK))/gsim.log" 2>&1

F30_NAMING_GRH ?= $(F30_ALIGN_SPLIT)
F30_NAMING_GSIM ?= $(F30_GSIM_EXPORT_WORK)/gsim-split
F30_NAMING_BASELINE_GRH ?= $(F30_WORK)/candidate-v11/guarded-trace-verify-1/trace/split-static-array
F30_NAMING_BASELINE_GSIM ?= $(F29_WORK)/full-split-fallback-readers-v2-20261114/gsim-split
F30_NAMING_WORK ?= $(F30_WORK)/split-naming
F30_CACHE_DIRS ?= $(F30_WORK) $(F29_WORK)
.PHONY: check_f30_split_naming test_f30_split_naming release_f30_analysis_cache
release_f30_analysis_cache:
	@$(PYTHON) -c 'import os,pathlib; paths=(p for root in map(pathlib.Path, __import__("sys").argv[1:]) for p in root.rglob("*") if p.is_file() and p.suffix in (".tsv", ".sqlite", ".jsonl") and p.stat().st_size >= 1048576); count=0; size=0; exec("for path in paths:\n with path.open(\"rb\") as stream: os.posix_fadvise(stream.fileno(),0,0,os.POSIX_FADV_DONTNEED)\n count+=1; size+=path.stat().st_size"); print("cache eviction hints: files=%d bytes=%d" % (count,size))' $(foreach f30_cache_dir,$(F30_CACHE_DIRS),"$(abspath $(f30_cache_dir))")

check_f30_split_naming:
	@mkdir -p "$(abspath $(F30_NAMING_WORK))/tmp"
	@TMPDIR="$(abspath $(F30_NAMING_WORK))/tmp" SQLITE_TMPDIR="$(abspath $(F30_NAMING_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/check_f30_split_naming.py \
		--grh-bundle "$(abspath $(F30_NAMING_GRH))" --gsim-bundle "$(abspath $(F30_NAMING_GSIM))" \
		--baseline-grh-bundle "$(abspath $(F30_NAMING_BASELINE_GRH))" --baseline-gsim-bundle "$(abspath $(F30_NAMING_BASELINE_GSIM))" \
		--output "$(abspath $(F30_NAMING_WORK))" > "$(abspath $(F30_NAMING_WORK))/run.log" 2>&1

test_f30_split_naming:
	@mkdir -p "$(F30_WORK)/tests" "$(F30_WORK)/tmp"
	@set -o pipefail; TMPDIR="$(abspath $(F30_WORK))/tmp" SQLITE_TMPDIR="$(abspath $(F30_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover -s scripts -p 'test_check_f30_split_naming.py' -v 2>&1 | tee "$(F30_WORK)/tests/split-naming.log"

F30_SPLIT_GAP_ANALYSIS ?= $(F30_WORK)/alignment-v11-20261114
F30_SPLIT_GAP_NAMING ?= $(F30_WORK)/naming-fix-20261114/comparison
F30_SPLIT_GAP_GRH ?= $(F30_WORK)/naming-fix-20261114/full-grh-retry/trace/split-static-array
F30_SPLIT_GAP_GSIM ?= $(F30_WORK)/naming-fix-20261114/full-gsim/gsim-split
F30_SPLIT_GAP_WORK ?= $(F30_WORK)/split-gap
.PHONY: analyze_f30_split_gap test_f30_split_gap
analyze_f30_split_gap:
	@mkdir -p "$(abspath $(F30_SPLIT_GAP_WORK))/tmp"
	@TMPDIR="$(abspath $(F30_SPLIT_GAP_WORK))/tmp" SQLITE_TMPDIR="$(abspath $(F30_SPLIT_GAP_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/analyze_f30_split_gap.py \
		--analysis "$(abspath $(F30_SPLIT_GAP_ANALYSIS))" --naming "$(abspath $(F30_SPLIT_GAP_NAMING))" \
		--grh "$(abspath $(F30_SPLIT_GAP_GRH))" --gsim "$(abspath $(F30_SPLIT_GAP_GSIM))" \
		--output "$(abspath $(F30_SPLIT_GAP_WORK))" > "$(abspath $(F30_SPLIT_GAP_WORK))/run.log" 2>&1

test_f30_split_gap:
	@mkdir -p "$(F30_WORK)/tests" "$(F30_WORK)/tmp"
	@set -o pipefail; TMPDIR="$(abspath $(F30_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover -s scripts -p 'test_f30_split_gap_accounting.py' -v 2>&1 | tee "$(F30_WORK)/tests/split-gap.log"

F30_SPLIT_ENHANCEMENT_BASELINE ?= $(F30_WORK)/split-gap-analysis-20261114/final/summary.json
F30_SPLIT_ENHANCEMENT_GRH ?= $(F30_WORK)/split-enhance-20261114/v3-full-trace-verify/trace/split-static-array
F30_SPLIT_ENHANCEMENT_GSIM ?= $(F30_SPLIT_GAP_GSIM)
F30_SPLIT_ENHANCEMENT_WORK ?= $(F30_WORK)/split-enhancement
.PHONY: analyze_f30_split_enhancement test_f30_split_enhancement
analyze_f30_split_enhancement:
	@mkdir -p "$(abspath $(F30_SPLIT_ENHANCEMENT_WORK))/tmp"
	@TMPDIR="$(abspath $(F30_SPLIT_ENHANCEMENT_WORK))/tmp" SQLITE_TMPDIR="$(abspath $(F30_SPLIT_ENHANCEMENT_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/analyze_f30_split_enhancement.py \
		--baseline-report "$(abspath $(F30_SPLIT_ENHANCEMENT_BASELINE))" \
		--grh-bundle "$(abspath $(F30_SPLIT_ENHANCEMENT_GRH))" --gsim-bundle "$(abspath $(F30_SPLIT_ENHANCEMENT_GSIM))" \
		--output "$(abspath $(F30_SPLIT_ENHANCEMENT_WORK))" > "$(abspath $(F30_SPLIT_ENHANCEMENT_WORK))/run.log" 2>&1

test_f30_split_enhancement:
	@mkdir -p "$(F30_WORK)/tests" "$(F30_WORK)/tmp"
	@set -o pipefail; TMPDIR="$(abspath $(F30_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover -s scripts -p 'test_analyze_f30_split_enhancement.py' -v 2>&1 | tee "$(F30_WORK)/tests/split-enhancement.log"

F30_GSIM_COMPARE_GRH ?=
F30_GSIM_COMPARE_REFERENCE ?=
F30_GSIM_COMPARE_WORK ?= $(F30_WORK)/gsim-comparison
.PHONY: compare_f30_gsim test_f30_gsim_contract
compare_f30_gsim:
	@mkdir -p "$(abspath $(F30_GSIM_COMPARE_WORK))"
	@PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/compare_f30_gsim.py --grh $(F30_GSIM_COMPARE_GRH) --gsim $(F30_GSIM_COMPARE_REFERENCE) --output "$(abspath $(F30_GSIM_COMPARE_WORK))" --jitter-relative "$(F30_PERF_JITTER_RELATIVE)" --jitter-absolute-s "$(F30_PERF_JITTER_ABSOLUTE_S)" > "$(abspath $(F30_GSIM_COMPARE_WORK))/run.log" 2>&1

test_f30_gsim_contract:
	@mkdir -p "$(F30_WORK)/tests"
	@set -o pipefail; PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover -s scripts -p 'test_compare_f30_gsim.py' -v 2>&1 | tee "$(F30_WORK)/tests/gsim-contract.log"

.PHONY: test_f30_array_update
F30_TEST_TARGETS := array-update-tests transform-split-array-update firrtl-array-update grh-tests grhsim-dialect-tests grh-clone-tests store-json load-json-file store-semantic-tree-json grh-semantic-tree firrtl-semantic-tree ingest-mixed firrtl-comb firrtl-aggregate firrtl-widths firrtl-state firrtl-memory firrtl-effects transform-hier-flatten transform-xmr-resolve-inout transform-xmr-resolve-storage transform-xmr-resolve-generate transform-comb-loop-elim transform-split-static-array transform-pass-manager transform-verify emit-base
F30_TEST_REGEX ?= ^(array-update-tests|transform-split-array-update|firrtl-array-update|grh-tests|grhsim-dialect-tests|grh-clone-tests|store-json|load-json-file|store-semantic-tree-json|grh-semantic-tree|firrtl-semantic-tree|firrtl-prefix-no-compaction|firrtl-(comb|aggregate|widths|state|memory|effects)|transform-hier-flatten|transform-xmr-resolve-(inout|storage|generate)|transform-(comb-loop-elim|split-static-array|pass-manager|verify)|emit-base)$$
test_f30_array_update:
	@mkdir -p "$(F30_WORK)/tests" $(WOLVRIX_TEST_TMP) $(WOLVRIX_TEST_CCACHE)
	@TMPDIR=$(WOLVRIX_TEST_TMP) CCACHE_DIR=$(WOLVRIX_TEST_CCACHE) $(CMAKE) -S $(WOLVRIX_DIR) -B $(WOLVRIX_BUILD_DIR) > "$(F30_WORK)/tests/configure.log" 2>&1
	@TMPDIR=$(WOLVRIX_TEST_TMP) CCACHE_DIR=$(WOLVRIX_TEST_CCACHE) $(CMAKE) --build $(WOLVRIX_BUILD_DIR) --target $(F30_TEST_TARGETS) -j 4 > "$(F30_WORK)/tests/build.log" 2>&1
	@set -o pipefail; TMPDIR=$(WOLVRIX_TEST_TMP) CCACHE_DIR=$(WOLVRIX_TEST_CCACHE) ctest --test-dir $(WOLVRIX_BUILD_DIR) -R '$(F30_TEST_REGEX)' --output-on-failure --timeout 120 2>&1 | tee "$(F30_WORK)/tests/test.log"

F32_WORK ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F32
F32_TEST_TARGETS ?= transform-f32-foundation transform-f32-used-bits transform-f32-used-bits-array-state transform-f32-observable-boundaries transform-f32-split-nodes transform-f32-split-unknown-literals transform-f32-pipeline array-update-tests op-definition-tests grh-semantic-tree grh-semantic-node-details store-semantic-tree-json transform-pass-manager grhsim-dialect-tests grhsim-transform-tests transform-verify transform-dead-code-elim transform-dce-array-update firrtl-array-update store-json
F32_TEST_REGEX ?= ^(transform-f32-(foundation|used-bits|used-bits-array-state|observable-boundaries|split-nodes|split-unknown-literals|pipeline)|array-update-tests|op-definition-tests|grh-semantic-tree|grh-semantic-node-details|store-semantic-tree-json|transform-pass-manager|grhsim-dialect-tests|grhsim-transform-tests|transform-verify|transform-dead-code-elim|transform-dce-array-update|firrtl-array-update|store-json)$$
.PHONY: test_f32_foundation test_f32_passes test_f32_used_bits test_f32_split_nodes
test_f32_used_bits:
	@$(MAKE) --no-print-directory test_f32_passes F32_TEST_TARGETS=transform-f32-used-bits F32_TEST_REGEX='^transform-f32-used-bits$$' F32_WORK="$(F32_WORK)/used-bits"
test_f32_split_nodes:
	@$(MAKE) --no-print-directory test_f32_passes F32_TEST_TARGETS=transform-f32-split-nodes F32_TEST_REGEX='^transform-f32-split-nodes$$' F32_WORK="$(F32_WORK)/split-nodes"
test_f32_foundation test_f32_passes:
	@mkdir -p "$(F32_WORK)/tests" $(WOLVRIX_TEST_TMP) $(WOLVRIX_TEST_CCACHE)
	@TMPDIR=$(WOLVRIX_TEST_TMP) CCACHE_DIR=$(WOLVRIX_TEST_CCACHE) $(CMAKE) -S $(WOLVRIX_DIR) -B $(WOLVRIX_BUILD_DIR) > "$(F32_WORK)/tests/configure.log" 2>&1
	@TMPDIR=$(WOLVRIX_TEST_TMP) CCACHE_DIR=$(WOLVRIX_TEST_CCACHE) $(CMAKE) --build $(WOLVRIX_BUILD_DIR) --target $(F32_TEST_TARGETS) -j 4 > "$(F32_WORK)/tests/build.log" 2>&1
	@set -o pipefail; TMPDIR=$(WOLVRIX_TEST_TMP) CCACHE_DIR=$(WOLVRIX_TEST_CCACHE) ctest --test-dir $(WOLVRIX_BUILD_DIR) -R '$(F32_TEST_REGEX)' --output-on-failure --timeout 180 2>&1 | tee "$(F32_WORK)/tests/test.log"

F33_WORK ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F33
F33_GSIM_BUILD ?= $(F33_WORK)/gsim-build
F33_GSIM_BINARY ?= $(F33_GSIM_BUILD)/gsim/gsim
F33_TEST_TARGETS ?= transform-f33-constant-analysis transform-f33-constant-state transform-f33-pipeline
F33_TEST_REGEX ?= ^transform-f33-(constant-analysis|constant-state|pipeline)$$
F33_INPUT ?= $(F28_INPUT)
F33_MANIFEST ?= $(REPO_ROOT)/ptmp/semantic-bindings/F26/grh/ingest-request.json
F33_PACKAGE ?= $(F33_WORK)/candidate/package
F33_CAPTURE_ENGINE ?= grh
F33_CAPTURE_MODE ?= capture
F33_CAPTURE_OUTPUT ?= $(F33_WORK)/$(F33_CAPTURE_MODE)/$(F33_CAPTURE_ENGINE)
F33_CAPTURE_ARGS ?=
F33_REFERENCE ?=
F33_TEST_PYTHONPATH ?=
.PHONY: f33_gsim_build test_f33_passes test_f33_guard test_f33_capture_contract test_f33_native_batch test_f33_flow_contract capture_f33_pipeline
f33_gsim_build:
	@$(MAKE) --no-print-directory f32_gsim_benchmark_build F32_WORK="$(F33_WORK)" F32_GSIM_BENCH_BUILD="$(F33_GSIM_BUILD)"
test_f33_passes:
	@$(MAKE) --no-print-directory test_f32_passes F32_WORK="$(F33_WORK)" F32_TEST_TARGETS="$(F33_TEST_TARGETS)" F32_TEST_REGEX='$(F33_TEST_REGEX)'
test_f33_guard:
	@mkdir -p "$(F33_WORK)/tool-tests" "$(F33_WORK)/tmp"
	@set -o pipefail; TMPDIR="$(abspath $(F33_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover -s scripts -p 'test_f33_guard.py' -v 2>&1 | tee "$(F33_WORK)/tool-tests/guard.log"
test_f33_capture_contract:
	@mkdir -p "$(F33_WORK)/tool-tests" "$(F33_WORK)/tmp"
	@set -o pipefail; TMPDIR="$(abspath $(F33_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover -s scripts -p 'test_capture_f33_pipeline.py' -v 2>&1 | tee "$(F33_WORK)/tool-tests/capture.log"
test_f33_native_batch:
	@mkdir -p "$(F33_WORK)/tool-tests" "$(F33_WORK)/tmp"
	@set -o pipefail; TMPDIR="$(abspath $(F33_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$(F33_TEST_PYTHONPATH):$(CURDIR)/scripts" $(PYTHON) -m unittest discover -s scripts -p 'test_f33_native_batch.py' -v 2>&1 | tee "$(F33_WORK)/tool-tests/native-batch.log"
test_f33_flow_contract:
	@mkdir -p "$(F33_WORK)/tool-tests" "$(F33_WORK)/tmp"
	@set -o pipefail; TMPDIR="$(abspath $(F33_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$(CURDIR)/scripts" $(PYTHON) -m unittest -v test_xs_firrtl_workflow.XsFirrtlWorkflowTests.test_f24_firrtl_pipeline_order_is_explicit test_grhsim_flow.FlowTest.test_nonsink_semantic_tree_configuration_validation 2>&1 | tee "$(F33_WORK)/tool-tests/flow.log"
capture_f33_pipeline:
	@mkdir -p "$(F33_WORK)/tmp" "$(F33_WORK)/launch"
	@set -o pipefail; TMPDIR="$(abspath $(F33_WORK))/tmp" SQLITE_TMPDIR="$(abspath $(F33_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/capture_f33_pipeline.py \
		--mode="$(F33_CAPTURE_MODE)" --engine="$(F33_CAPTURE_ENGINE)" --firrtl="$(abspath $(F33_INPUT))" \
		--manifest="$(abspath $(F33_MANIFEST))" --package="$(abspath $(F33_PACKAGE))" --binary="$(abspath $(F33_GSIM_BINARY))" \
		--output="$(abspath $(F33_CAPTURE_OUTPUT))" $(if $(F33_REFERENCE),--reference="$(abspath $(F33_REFERENCE))",) $(F33_CAPTURE_ARGS) \
		2>&1 | tee "$(F33_WORK)/launch/$(F33_CAPTURE_MODE)-$(F33_CAPTURE_ENGINE)-$$(date -u +%Y%m%dT%H%M%S%N).log"

F33_PERFORMANCE_WORK ?= $(F33_WORK)/phase5/formal-v1
.PHONY: snapshot_f34_package
F34_WORK ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F34
F34_PACKAGE ?= $(F33_PERFORMANCE_WORK)/package
F34_CANDIDATE_PACKAGE ?= $(F34_WORK)/candidate/package
F34_GSIM_BUILD ?= $(F34_WORK)/gsim-build
F34_GSIM_BINARY ?= $(F34_GSIM_BUILD)/gsim/gsim
F34_INPUT ?= $(F29_FULL_INPUT)
F34_MANIFEST ?= $(F33_MANIFEST)
F34_MODE ?= reference
F34_ENGINE ?= gsim
F34_OUTPUT ?= $(F34_WORK)/$(F34_MODE)-$(F34_ENGINE)
F34_ARGS ?=
F34_ALIGNMENT_TABLES ?= $(F34_WORK)/alias-alignment-tables
F34_ALIGNMENT_GRH ?= $(F34_WORK)/alias-iteration10/capture
F34_ALIGNMENT_GSIM ?= $(F34_WORK)/r4-capture-gsim-v2
F34_TEST_TARGETS ?= transform-f34-alias-analysis transform-f34-pattern-detect transform-f34-common-expr transform-f33-pipeline grhsim-transform-tests
F34_TEST_REGEX ?= ^(transform-f34-.*|transform-f33-pipeline|grhsim-transform-tests)$$
F34_PASS_TRACE_OUTPUT ?= $(F34_WORK)/pass-trace/$(F34_ENGINE)
F34_PASS_TRACE_PACKAGE ?=
F34_PASS_TRACE_ARGS ?=
.PHONY: f34_gsim_build capture_f34_pipeline capture_f34_pass_trace export_f34_alignment_tables test_f34_alignment_tables test_f34_passes test_f34_contract test_f34_gsim_stop
f34_gsim_build:
	@$(MAKE) --no-print-directory f32_gsim_benchmark_build F32_WORK="$(F34_WORK)" \
		F32_GSIM_BENCH_BUILD="$(F34_GSIM_BUILD)" F32_GSIM_BENCH_CXXFLAGS="-DNR_THREAD=1"
snapshot_f34_package:
	@$(MAKE) --no-print-directory snapshot_f30_package F30_WORK="$(F34_WORK)" \
		F30_SNAPSHOT_OUTPUT="$(F34_CANDIDATE_PACKAGE)" \
		F30_SNAPSHOT_ARGS='--build-cache "$(WOLVRIX_DIR)/build/skbuild/CMakeCache.txt" --source-root "$(WOLVRIX_DIR)"'
capture_f34_pipeline:
	@mkdir -p "$(F34_WORK)/tmp" "$(F34_WORK)/launch"
	@set -o pipefail; TMPDIR="$(abspath $(F34_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/capture_f34_pipeline.py \
		--mode="$(F34_MODE)" --engine="$(F34_ENGINE)" --firrtl="$(abspath $(F34_INPUT))" \
		--manifest="$(abspath $(F34_MANIFEST))" --package="$(abspath $(F34_PACKAGE))" --binary="$(abspath $(F34_GSIM_BINARY))" \
		--output="$(abspath $(F34_OUTPUT))" $(F34_ARGS) 2>&1 | tee "$(F34_WORK)/launch/$(F34_MODE)-$(F34_ENGINE)-$$(date -u +%Y%m%dT%H%M%S%N).log"
capture_f34_pass_trace:
	@mkdir -p "$(F34_WORK)/tmp" "$(F34_WORK)/launch"
	@set -o pipefail; TMPDIR="$(abspath $(F34_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/capture_f34_pass_trace.py \
		--engine="$(F34_ENGINE)" --firrtl="$(abspath $(F34_INPUT))" --manifest="$(abspath $(F34_MANIFEST))" \
		--binary="$(abspath $(F34_GSIM_BINARY))" --output="$(abspath $(F34_PASS_TRACE_OUTPUT))" \
		$(if $(strip $(F34_PASS_TRACE_PACKAGE)),--package="$(abspath $(F34_PASS_TRACE_PACKAGE))",) $(F34_PASS_TRACE_ARGS) \
		2>&1 | tee "$(F34_WORK)/launch/pass-trace-$(F34_ENGINE)-$$(date -u +%Y%m%dT%H%M%S%N).log"
export_f34_alignment_tables:
	@mkdir -p "$(F34_WORK)/tmp" "$(F34_WORK)/launch"
	@set -o pipefail; TMPDIR="$(abspath $(F34_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/export_f34_alignment_tables.py \
		--grh-capture="$(abspath $(F34_ALIGNMENT_GRH))" --gsim-capture="$(abspath $(F34_ALIGNMENT_GSIM))" \
		--output="$(abspath $(F34_ALIGNMENT_TABLES))" $(if $(filter 1,$(F34_ALIGNMENT_FINALIZE)),--finalize-existing,) \
		$(if $(filter 1,$(F34_ALIGNMENT_REPAIR)),--repair-truncated,) \
		2>&1 | tee "$(F34_WORK)/launch/export-alignment-tables-$$(date -u +%Y%m%dT%H%M%S%N).log"
test_f34_alignment_tables:
	@mkdir -p "$(F34_WORK)/tool-tests" "$(F34_WORK)/tmp"
	@set -o pipefail; TMPDIR="$(abspath $(F34_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover -s scripts -p 'test_export_f34_alignment_tables.py' -v 2>&1 | tee "$(F34_WORK)/tool-tests/test_f34_alignment_tables.log"
test_f34_passes:
	@$(MAKE) --no-print-directory test_f32_passes F32_WORK="$(F34_WORK)" F32_TEST_TARGETS="$(F34_TEST_TARGETS)" F32_TEST_REGEX='$(F34_TEST_REGEX)'
test_f34_contract test_f34_gsim_stop:
	@mkdir -p "$(F34_WORK)/tool-tests" "$(F34_WORK)/tmp"
	@set -o pipefail; TMPDIR="$(abspath $(F34_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1 \
		F34_GSIM_BINARY="$(abspath $(F34_GSIM_BINARY))" $(PYTHON) -m unittest discover -s scripts \
		-p '$(if $(filter test_f34_gsim_stop,$@),test_f34_gsim_stop.py,test_capture_f34_pipeline.py)' -v 2>&1 | tee "$(F34_WORK)/tool-tests/$@.log"

F35_WORK ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F35
F35_INPUT ?= $(F34_INPUT)
F35_MANIFEST ?= $(F34_WORK)/alias-full-input/ingest-request.json
F35_GSIM_BUILD ?= $(F35_WORK)/gsim-build
F35_GSIM_BINARY ?= $(F35_GSIM_BUILD)/gsim/gsim
F35_REFERENCE ?= $(F35_WORK)/gsim-reference
F35_GRH_CAPTURE ?= $(F35_WORK)/grh-current
F35_REPORT ?= $(F35_WORK)/comparison.json
F35_GRH_R4 ?= $(F35_GRH_CAPTURE)/R4
F35_GRH_NODES ?= $(F35_GRH_R4)/nodes.tsv
F35_GRH_ENDPOINTS ?= $(F35_GRH_R4)/node-endpoints.tsv
F35_GRH_CONNECTIONS ?= $(F35_GRH_R4)/connections.tsv
F35_GSIM_NODES ?= $(F35_REFERENCE)/dce-3/after.nodes.tsv
F35_GSIM_HISTORY ?=
F35_COMPARE_ARGS ?=
F35_SAMPLE_REPORT ?= $(F35_WORK)/samples.json
F35_SAMPLE_ARGS ?=
F35_CPUS ?= 0-31
F35_XMR_LIMIT ?= 180
F35_FLATTEN_LIMIT ?= 300
F35_MEMORY_MAX_BYTES ?= 120259084288
F35_RESOURCE_REPORT ?= $(F35_WORK)/launch/grh-resources.json
F35_ARGS ?=
F35_MODULE ?=
F35_CAPTURE_OUTPUT ?=
F35_CAPTURE_REFERENCE ?=
F35_CAPTURE_ARGS ?=
F35_MODULE_REPRO_OUTPUT ?= $(F35_WORK)/module-repro
F35_MODULE_REPRO_SAMPLES ?=
F35_MODULE_REPRO_PASSES ?=
F35_MODULE_REPRO_ARGS ?=
F35_MODULE_REPRO_THREADS ?= 4
F35_ENV = TMPDIR="$(abspath $(F35_WORK))/tmp" SQLITE_TMPDIR="$(abspath $(F35_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1
F35_CAPTURE_INPUT = --firrtl="$(abspath $(F35_INPUT))" --manifest="$(abspath $(F35_MANIFEST))"
.PHONY: f35_gsim_build f35_work f35_gsim_reference f35_grh_capture f35_grh_capture_capped f35_capture_both f35_module_repro compare_f35_alignment trace_f35_samples test_f35_tools
f35_gsim_build:
	@$(MAKE) --no-print-directory f34_gsim_build F34_WORK="$(F35_WORK)" F34_GSIM_BUILD="$(F35_GSIM_BUILD)"

F38_WORK ?= $(CURDIR)/ptmp/firrtl-ingest/F38
F38_GSIM_BUILD ?= $(F38_WORK)/gsim-build
F38_INPUT ?= $(WOLVRIX_DIR)/tests/ingest/data/firrtl/state/compute-partition.fir
F38_TOP ?= top
F38_OUTPUT ?= $(F38_WORK)/module
F38_MAX_SUPERNODE_NODES ?= 35
F38_WHEN_SIZE ?= 5
F38_THREADS ?= 8
F38_EMIT ?= 0
F38_TRACE ?= 1
F38_INSPECTION_ARTIFACTS ?= 1
F38_INLINE_COMPUTE_SEGMENT_BYTES ?= 0
F38_PARTITION_CHECKPOINT ?=
F38_SOURCES_MANIFEST ?=
F38_FOURTH_DCE_CHECKPOINT ?=
F38_RESUME_FOURTH_DCE ?= 0
F38_GSIM_TRACE ?= $(F38_OUTPUT)/gsim.tsv
F38_WOLVRIX_TRACE ?= $(F38_OUTPUT)/wolvrix.tsv
F38_COMPARISON_SAMPLES ?= 5
GRHSIM_CPP_DISABLE ?=
GRHSIM_CPP_ENABLE ?=
GRHSIM_CPP_SPARSE_COMPUTE_BYTES ?=
GRHSIM_CPP_SMALL_NEXT_ARRAY_BYTES ?=
GRHSIM_CPP_COMPUTE_INLINE_MAX_LINES ?=
grhsim_cpp_switches = $(foreach feature,$(GRHSIM_CPP_DISABLE),--no-$(feature)) \
	$(foreach feature,$(GRHSIM_CPP_ENABLE),--$(feature)) \
	$(if $(strip $(GRHSIM_CPP_SPARSE_COMPUTE_BYTES)),--sparse-compute-bytes "$(GRHSIM_CPP_SPARSE_COMPUTE_BYTES)",) \
	$(if $(strip $(GRHSIM_CPP_SMALL_NEXT_ARRAY_BYTES)),--small-next-array-bytes "$(GRHSIM_CPP_SMALL_NEXT_ARRAY_BYTES)",) \
	$(if $(strip $(GRHSIM_CPP_COMPUTE_INLINE_MAX_LINES)),--compute-inline-max-lines "$(GRHSIM_CPP_COMPUTE_INLINE_MAX_LINES)",)
.PHONY: f38_gsim_build f38_python f38_trace_gsim f38_trace_wolvrix compare_f38_partition_traces f38_replay_gsim_trace
.PHONY: test_f38_partition_traces
f38_gsim_build:
	@$(MAKE) --no-print-directory f34_gsim_build F34_WORK="$(F38_WORK)" F34_GSIM_BUILD="$(F38_GSIM_BUILD)"
f38_python:
	@$(MAKE) --no-print-directory py_install PY_INSTALL_WORK="$(F38_WORK)/py-install" \
		PY_INSTALL_CONFIG_SETTINGS="-Cbuild.targets=wolvrix_python"
f38_trace_gsim:
	@mkdir -p "$(F38_OUTPUT)/gsim"
	"$(F38_GSIM_BUILD)/gsim/gsim" --dir="$(F38_OUTPUT)/gsim" \
		--trace-partition="$(F38_GSIM_TRACE)" --stop-after-stage=DpProfileAfterInitPartition \
		--trace-input-sha256="$$(sha256sum "$(F38_INPUT)" | cut -d' ' -f1)" \
		--supernode-max-size=$(F38_MAX_SUPERNODE_NODES) --when-size=$(F38_WHEN_SIZE) "$(F38_INPUT)"
f38_trace_wolvrix:
	@mkdir -p "$(F38_WORK)/tmp" "$(F38_OUTPUT)"
	TMPDIR="$(F38_WORK)/tmp" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/capture_f38_compute_trace.py \
		--input "$(F38_INPUT)" --top "$(F38_TOP)" --output "$(F38_OUTPUT)" --threads $(F38_THREADS) \
		--supernode-max-size $(F38_MAX_SUPERNODE_NODES) --when-size $(F38_WHEN_SIZE) \
		--max-tu-bytes $(XS_FIRRTL_GRHSIM_MAX_TU_BYTES) --max-output-file-bytes $(XS_FIRRTL_GRHSIM_MAX_OUTPUT_FILE_BYTES) \
		--inline-compute-segment-bytes $(F38_INLINE_COMPUTE_SEGMENT_BYTES) \
		$(grhsim_cpp_switches) \
		$(if $(strip $(F38_SOURCES_MANIFEST)),--sources-manifest "$(F38_SOURCES_MANIFEST)",) \
		$(if $(strip $(F38_FOURTH_DCE_CHECKPOINT)),--fourth-dce-checkpoint "$(F38_FOURTH_DCE_CHECKPOINT)",) \
		$(if $(filter 1,$(F38_RESUME_FOURTH_DCE)),--resume-fourth-dce,) \
		$(if $(filter 0,$(F38_TRACE)),--no-trace,) \
		$(if $(filter 0,$(F38_INSPECTION_ARTIFACTS)),--no-inspection-artifacts,) \
		$(if $(strip $(F38_PARTITION_CHECKPOINT)),--partition-checkpoint "$(F38_PARTITION_CHECKPOINT)",) \
		$(if $(filter 1,$(F38_EMIT)),--emit,)
compare_f38_partition_traces:
	@mkdir -p "$(F38_OUTPUT)"
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/compare_f38_partition_traces.py \
		--wolvrix "$(F38_WOLVRIX_TRACE)" --gsim "$(F38_GSIM_TRACE)" \
		--samples "$(F38_COMPARISON_SAMPLES)" --unmatched "$(F38_OUTPUT)/unmatched.tsv" \
		--output "$(F38_OUTPUT)/comparison.json"
f38_replay_gsim_trace:
	@mkdir -p "$(F38_OUTPUT)"
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/compare_f38_partition_traces.py \
		--replay-gsim --gsim "$(F38_GSIM_TRACE)" --output "$(F38_OUTPUT)/gsim-replay.json"
test_f38_partition_traces:
	@mkdir -p "$(F38_WORK)/tmp"
	TMPDIR="$(F38_WORK)/tmp" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover -s scripts -p test_f38_partition_traces.py

F39_WORK ?= ptmp/firrtl-ingest/F39
F39_MEMBERSHIP_BASELINE ?= $(F38_WORK)/xiangshan-source-owner/wolvrix.tsv
F39_MEMBERSHIP_CANDIDATE ?=
F39_MEMBERSHIP_GSIM ?= $(F38_WORK)/xiangshan/gsim.tsv
F39_MEMBERSHIP_OUTPUT ?= $(F39_WORK)/membership-census.json
F39_MEMBERSHIP_SAMPLES ?= 5
.PHONY: f39_compute_membership
f39_compute_membership:
	@mkdir -p "$(dir $(F39_MEMBERSHIP_OUTPUT))"
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/census_f39_compute_membership.py \
		--baseline "$(F39_MEMBERSHIP_BASELINE)" --gsim "$(F39_MEMBERSHIP_GSIM)" \
		$(if $(strip $(F39_MEMBERSHIP_CANDIDATE)),--candidate "$(F39_MEMBERSHIP_CANDIDATE)",) \
		--samples "$(F39_MEMBERSHIP_SAMPLES)" --output "$(F39_MEMBERSHIP_OUTPUT)"

F46_MEMBERSHIP_INPUT ?= $(F39_MEMBERSHIP_OUTPUT)
F46_MERGE_PAIRS_OUTPUT ?= $(dir $(F46_MEMBERSHIP_INPUT))merge-pairs.json
.PHONY: f46_merge_pairs
f46_merge_pairs:
	@mkdir -p "$(dir $(F46_MERGE_PAIRS_OUTPUT))"
	@set -eu; output=$$(mktemp "$(F46_MERGE_PAIRS_OUTPUT).XXXXXX"); \
		trap 'rm -f "$$output"' EXIT; \
		jq -e -f scripts/report_f46_merge_pairs.jq "$(F46_MEMBERSHIP_INPUT)" > "$$output"; \
		mv "$$output" "$(F46_MERGE_PAIRS_OUTPUT)"

F46_SUPERNODE_ALIGNMENT_OUTPUT ?= ptmp/firrtl-ingest/F46/supernode-alignment.json
.PHONY: f46_supernode_alignment
f46_supernode_alignment:
	@mkdir -p "$(dir $(F46_SUPERNODE_ALIGNMENT_OUTPUT))"
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/compare_f46_supernode_members.py \
		--baseline "$(F39_MEMBERSHIP_BASELINE)" --gsim "$(F39_MEMBERSHIP_GSIM)" \
		$(if $(strip $(F39_MEMBERSHIP_CANDIDATE)),--candidate "$(F39_MEMBERSHIP_CANDIDATE)",) \
		--output "$(F46_SUPERNODE_ALIGNMENT_OUTPUT)"

F44_WORK ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F44
F44_PREPARTITION_OUTPUT ?= $(F44_WORK)/single-clock-prepartition-nodes
F44_PREPARTITION_FLAT_GRH ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F42/xiangshan-step-checkpoint/xiangshan_flat_grh.json
F44_PREPARTITION_GRH_IDENTITY ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F42/xiangshan-step-checkpoint/model/generation-identity.json
F44_PREPARTITION_FLAT_IDENTITY ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F42/xiangshan-step-checkpoint/xiangshan_flat_grh.prefix-identity.json
F44_PREPARTITION_FIRRTL ?= $(REPO_ROOT)/build/xs/rtl/rtl/SimTop.fir
F44_GSIM_BUILD ?= $(F44_WORK)/gsim-build
F44_GSIM_BINARY ?= $(F44_GSIM_BUILD)/gsim/gsim
F44_GSIM_PERFORMANCE_BINARY ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F42/benchmark/gsim-matched/gsim-compile/emu
F44_PREPARTITION_GSIM_REGISTRATION ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F43/r05-vs-gsim/registration.json
.PHONY: f44_gsim_build f44_prepartition_gsim_snapshot f44_prepartition_nodes
f44_gsim_build:
	@$(MAKE) --no-print-directory f34_gsim_build F34_WORK="$(F44_WORK)" F34_GSIM_BUILD="$(F44_GSIM_BUILD)"
f44_prepartition_gsim_snapshot: f44_gsim_build
	@mkdir -p "$(abspath $(F44_PREPARTITION_OUTPUT))/gsim/model"
	@set -o pipefail; "$(abspath $(F44_GSIM_BINARY))" \
		--dir="$(abspath $(F44_PREPARTITION_OUTPUT))/gsim/model" \
		--stop-after-stage=RemoveDeadNodes3 \
		--semantic-node-exchange="$(abspath $(F44_PREPARTITION_OUTPUT))/gsim" \
		--semantic-node-exchange-mode=snapshot --semantic-node-exchange-stage=RemoveDeadNodes3 \
		--trace-input-sha256="$$(sha256sum "$(abspath $(F44_PREPARTITION_FIRRTL))" | cut -d' ' -f1)" \
		"$(abspath $(F44_PREPARTITION_FIRRTL))" > "$(abspath $(F44_PREPARTITION_OUTPUT))/gsim/gsim.log" 2>&1

f44_prepartition_nodes: f44_gsim_build
	@mkdir -p "$(abspath $(F44_WORK))/tmp" "$(abspath $(F44_WORK))/launch"
	@set -o pipefail; TMPDIR="$(abspath $(F44_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/capture_f44_prepartition_nodes.py \
		--flat-grh "$(abspath $(F44_PREPARTITION_FLAT_GRH))" \
		--grh-identity "$(abspath $(F44_PREPARTITION_GRH_IDENTITY))" \
		--flat-prefix-identity "$(abspath $(F44_PREPARTITION_FLAT_IDENTITY))" \
		--firrtl "$(abspath $(F44_PREPARTITION_FIRRTL))" \
		--gsim-binary "$(abspath $(F44_GSIM_BINARY))" \
		--gsim-performance-binary "$(abspath $(F44_GSIM_PERFORMANCE_BINARY))" \
		--gsim-registration "$(abspath $(F44_PREPARTITION_GSIM_REGISTRATION))" \
		--output "$(abspath $(F44_PREPARTITION_OUTPUT))" 2>&1 | tee "$(abspath $(F44_WORK))/launch/prepartition-nodes.log"

F45_WORK ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F45
F45_FIRRTL ?= $(F44_PREPARTITION_FIRRTL)
F45_GRH_CHECKPOINT_DIR ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F42/xiangshan-step-checkpoint
F45_GRH_THREADS ?= 10
F45_GRH_STAGES ?= ingest final-dce
F45_GRH_REPLAY_FINAL_DCE ?= 0
F45_GRH_AUDIT_VALUE_CYCLES ?= 0
F45_GSIM_BUILD ?= $(F45_WORK)/gsim/gsim-build
F45_GSIM_BINARY ?= $(F45_GSIM_BUILD)/gsim/gsim
F45_COMPARE_GRH_INGEST ?= $(F45_WORK)/grh/ingest
F45_COMPARE_GRH_DCE ?= $(F45_WORK)/grh/final-dce
F45_COMPARE_GSIM_INGEST ?= $(F45_WORK)/gsim/ingest
F45_COMPARE_GSIM_DCE ?= $(F45_WORK)/gsim/final-dce

.PHONY: f45_capture_grh f45_gsim_build f45_capture_gsim f45_compare_node_edges f45_test_node_edges
f45_capture_grh:
	@mkdir -p "$(abspath $(F45_WORK))/grh/tmp"
	@set -e; for stage in $(F45_GRH_STAGES); do \
		replay=; if [ "$$stage" = final-dce ] && [ "$(F45_GRH_REPLAY_FINAL_DCE)" = 1 ]; then replay=--replay-final-dce; fi; \
		audit=; if [ "$$stage" = final-dce ] && [ "$(F45_GRH_AUDIT_VALUE_CYCLES)" = 1 ]; then audit=--audit-value-cycles; fi; \
		TMPDIR="$(abspath $(F45_WORK))/grh/tmp" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/capture_f45_grh.py \
			$$replay $$audit \
			--stage "$$stage" --output "$(abspath $(F45_WORK))/grh/$$stage" --firrtl "$(abspath $(F45_FIRRTL))" \
			--sources-manifest "$(abspath $(F45_GRH_CHECKPOINT_DIR))/sources.json" \
			--generation-identity "$(abspath $(F45_GRH_CHECKPOINT_DIR))/model/generation-identity.json" \
			--final-checkpoint "$(abspath $(F45_GRH_CHECKPOINT_DIR))/xiangshan_flat_grh.json" --threads "$(F45_GRH_THREADS)" \
			> "$(abspath $(F45_WORK))/grh/$$stage.log" 2>&1; \
	done

f45_gsim_build:
	@$(MAKE) --no-print-directory f34_gsim_build F34_WORK="$(F45_WORK)/gsim" F34_GSIM_BUILD="$(F45_GSIM_BUILD)"

f45_capture_gsim: f45_gsim_build
	@mkdir -p "$(abspath $(F45_WORK))/gsim/tmp"
	@set -e; sha=$$(sha256sum "$(abspath $(F45_FIRRTL))" | cut -d' ' -f1); \
	for stage in ingest final-dce; do \
		case "$$stage" in ingest) native_stage=Init;; final-dce) native_stage=RemoveDeadNodes3;; esac; \
		output="$(abspath $(F45_WORK))/gsim/$$stage"; \
		mkdir -p "$$output/model"; \
		TMPDIR="$(abspath $(F45_WORK))/gsim/tmp" "$(abspath $(F45_GSIM_BINARY))" --dir="$$output/model" \
			--stop-after-stage="$$native_stage" --semantic-node-exchange="$$output" \
			--semantic-node-exchange-mode=snapshot --semantic-node-exchange-stage="$$native_stage" \
			--trace-input-sha256="$$sha" "$(abspath $(F45_FIRRTL))" \
			> "$(abspath $(F45_WORK))/gsim/$$stage.log" 2>&1; \
	done

f45_compare_node_edges:
	@mkdir -p "$(abspath $(F45_WORK))/comparison/tmp"
	@set -o pipefail; TMPDIR="$(abspath $(F45_WORK))/comparison/tmp" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/compare_f45_node_edges.py \
		--input-sha256 "$$(sha256sum "$(abspath $(F45_FIRRTL))" | cut -d' ' -f1)" \
		--grh-ingest "$(abspath $(F45_COMPARE_GRH_INGEST))" --grh-dce "$(abspath $(F45_COMPARE_GRH_DCE))" \
		--gsim-ingest "$(abspath $(F45_COMPARE_GSIM_INGEST))" --gsim-dce "$(abspath $(F45_COMPARE_GSIM_DCE))" \
		--output "$(abspath $(F45_WORK))/comparison" 2>&1 | tee "$(abspath $(F45_WORK))/comparison/run.log"

f45_test_node_edges:
	@mkdir -p "$(abspath $(F45_WORK))/tests"
	@set -o pipefail; TMPDIR="$(abspath $(F45_WORK))/tests" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) \
		-m unittest discover -s scripts -p 'test_compare_f45_node_edges.py' -v 2>&1 | tee "$(abspath $(F45_WORK))/tests/run.log"

f35_work:
	@mkdir -p "$(F35_WORK)/tmp" "$(F35_WORK)/launch"
f35_gsim_reference f35_grh_capture f35_capture_both f35_module_repro compare_f35_alignment trace_f35_samples test_f35_tools: | f35_work
f35_capture_both:
	@set -o pipefail; $(F35_ENV) taskset -c "$(F35_CPUS)" $(PYTHON) scripts/f35_capture_both.py \
		$(F35_CAPTURE_INPUT) \
		--xmr-limit="$(F35_XMR_LIMIT)" --flatten-limit="$(F35_FLATTEN_LIMIT)" \
		$(if $(F35_MODULE),--module="$(F35_MODULE)",) \
		$(if $(F35_CAPTURE_OUTPUT),--output="$(abspath $(F35_CAPTURE_OUTPUT))",) \
		--work-root="$(abspath $(F35_WORK))" \
		$(if $(F35_CAPTURE_REFERENCE),--reference="$(abspath $(F35_CAPTURE_REFERENCE))",--binary="$(abspath $(F35_GSIM_BINARY))") \
		$(if $(F35_PACKAGE),--package="$(abspath $(F35_PACKAGE))",) $(F35_CAPTURE_ARGS) \
		2>&1 | tee "$(F35_WORK)/launch/capture-both-$$(date -u +%Y%m%dT%H%M%S%N).log"
f35_module_repro:
	@set -o pipefail; $(F35_ENV) taskset -c "$(F35_CPUS)" $(PYTHON) scripts/f35_module_repro.py \
		--firrtl="$(abspath $(F35_INPUT))" --manifest="$(abspath $(F35_MANIFEST))" \
		--module="$(F35_MODULE)" --out="$(abspath $(F35_MODULE_REPRO_OUTPUT))" --threads="$(F35_MODULE_REPRO_THREADS)" \
		--wolvrix-lib="$(abspath $(WOLVRIX_DIR)/build/libwolvrix-lib.so)" \
		$(foreach sample,$(F35_MODULE_REPRO_SAMPLES),--sample="$(sample)") \
		$(foreach pass,$(F35_MODULE_REPRO_PASSES),--pass="$(subst @hash@,#,$(pass))") $(F35_CAPTURE_ARGS) $(F35_MODULE_REPRO_ARGS) \
		2>&1 | tee "$(F35_WORK)/launch/module-repro-$$(date -u +%Y%m%dT%H%M%S%N).log"
f35_gsim_reference:
	@set -o pipefail; $(F35_ENV) taskset -c "$(F35_CPUS)" $(PYTHON) scripts/capture_f35_pipeline.py gsim \
		$(F35_CAPTURE_INPUT) --binary="$(abspath $(F35_GSIM_BINARY))" --output="$(abspath $(F35_REFERENCE))" $(F35_ARGS) \
		2>&1 | tee "$(F35_WORK)/launch/gsim-$$(date -u +%Y%m%dT%H%M%S%N).log"
f35_grh_capture:
	@set -o pipefail; $(F35_ENV) taskset -c "$(F35_CPUS)" $(PYTHON) scripts/capture_f35_pipeline.py grh \
		$(F35_CAPTURE_INPUT) --reference="$(abspath $(F35_REFERENCE))" --output="$(abspath $(F35_GRH_CAPTURE))" \
		--xmr-limit="$(F35_XMR_LIMIT)" --flatten-limit="$(F35_FLATTEN_LIMIT)" \
		$(if $(F35_PACKAGE),--package="$(abspath $(F35_PACKAGE))",) $(F35_ARGS) \
		2>&1 | tee "$(F35_WORK)/launch/grh-$$(date -u +%Y%m%dT%H%M%S%N).log"
f35_grh_capture_capped: | f35_work
	+$(F35_ENV) $(PYTHON) scripts/run_resource_capped.py \
		--memory-max-bytes "$(F35_MEMORY_MAX_BYTES)" --managed-oom-preference omit \
		--output "$(abspath $(F35_RESOURCE_REPORT))" \
		-- $(MAKE) --no-print-directory -j1 f35_grh_capture
compare_f35_alignment:
	@set -o pipefail; $(F35_ENV) $(PYTHON) scripts/f35_compare.py \
		--grh-nodes="$(abspath $(F35_GRH_NODES))" --gsim-nodes="$(abspath $(F35_GSIM_NODES))" \
		--grh-endpoints="$(abspath $(F35_GRH_ENDPOINTS))" --grh-connections="$(abspath $(F35_GRH_CONNECTIONS))" \
		$(if $(F35_GSIM_HISTORY),--gsim-history="$(abspath $(F35_GSIM_HISTORY))",) \
		--output="$(abspath $(F35_REPORT))" $(F35_COMPARE_ARGS) \
		2>&1 | tee "$(F35_WORK)/launch/compare-$$(date -u +%Y%m%dT%H%M%S%N).log"
trace_f35_samples:
	@set -o pipefail; $(F35_ENV) $(PYTHON) scripts/f35_trace_samples.py \
		--grh="$(abspath $(F35_GRH_CAPTURE))" --gsim="$(abspath $(F35_REFERENCE))" \
		--comparison="$(abspath $(F35_REPORT))" --output="$(abspath $(F35_SAMPLE_REPORT))" $(F35_SAMPLE_ARGS) \
		2>&1 | tee "$(F35_WORK)/launch/samples-$$(date -u +%Y%m%dT%H%M%S%N).log"
test_f35_tools:
	@set -o pipefail; $(F35_ENV) F35_GSIM_BINARY="$(abspath $(F35_GSIM_BINARY))" \
		$(PYTHON) -m unittest discover -s scripts -p 'test_f35_*.py' -v \
		2>&1 | tee "$(F35_WORK)/launch/tool-tests.log"

F35_TIMING_REPORT ?= $(F35_WORK)/timing-report.json
.PHONY: report_f35_timing
report_f35_timing: | f35_work
	@set -o pipefail; $(F35_ENV) $(PYTHON) scripts/f35_timing_report.py \
		--grh="$(abspath $(F35_GRH_CAPTURE))" --reference="$(abspath $(F35_REFERENCE))" \
		--xmr-limit="$(F35_XMR_LIMIT)" --flatten-limit="$(F35_FLATTEN_LIMIT)" \
		--output="$(abspath $(F35_TIMING_REPORT))" \
		2>&1 | tee "$(F35_WORK)/launch/timing-$$(date -u +%Y%m%dT%H%M%S%N).log"

F36_WORK ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F36
F36_INPUT ?= $(F35_INPUT)
F36_MANIFEST ?= $(F35_MANIFEST)
F36_REFERENCE ?= $(F35_REFERENCE)
F36_GSIM_BUILD ?= $(F36_WORK)/phase6/gsim-build
F36_GSIM_BINARY ?= $(F36_GSIM_BUILD)/gsim/gsim
F36_GSIM_RECOVERY_LOG ?=
F36_PACKAGE ?= $(F36_WORK)/package-r2
F36_CAPTURE ?= $(F36_WORK)/capture-v2
F36_COMPARE_GSIM ?= $(F36_CAPTURE)/gsim
F36_REPORT ?= $(F36_WORK)/analysis-simtop-access
F36_COMPARE_ARGS ?=
F36_GRH_CAPTURE_ARGS ?=
F36_CPUS ?= $(F35_CPUS)
F36_XMR_LIMIT ?= $(F35_XMR_LIMIT)
F36_FLATTEN_LIMIT ?= $(F35_FLATTEN_LIMIT)
F36_ENV = TMPDIR="$(abspath $(F36_WORK))/tmp" SQLITE_TMPDIR="$(abspath $(F36_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1
.PHONY: f36_gsim_build f36_package f36_grh_install f36_work f36_gsim_inventory f36_grh_capture f36_capture f36_compare test_f36_tools test_f36_gsim_inventory
f36_gsim_build:
	@$(MAKE) --no-print-directory f32_gsim_benchmark_build F32_WORK="$(F36_WORK)" \
		F32_GSIM_BENCH_BUILD="$(F36_GSIM_BUILD)" F32_GSIM_BENCH_CXXFLAGS="-DNR_THREAD=1"
f36_grh_install:
	@$(MAKE) --no-print-directory py_install PY_INSTALL_WORK="$(F36_WORK)/py-install"
f36_package: f36_gsim_build
	@$(MAKE) --no-print-directory snapshot_f30_package F30_WORK="$(F36_WORK)" \
		F30_SNAPSHOT_OUTPUT="$(F36_PACKAGE)" \
		F30_SNAPSHOT_ARGS='--build-cache "$(WOLVRIX_DIR)/build/skbuild/CMakeCache.txt" --source-root "$(WOLVRIX_DIR)"'
f36_work:
	@mkdir -p "$(F36_WORK)/tmp" "$(F36_WORK)/launch"
f36_gsim_inventory: f36_work
	@test -x "$(F36_GSIM_BINARY)" || (echo "Build F36_GSIM_BINARY first" >&2; exit 1)
	@set -o pipefail; $(F36_ENV) $(PYTHON) scripts/capture_f36_gsim_inventory.py \
		--binary "$(abspath $(F36_GSIM_BINARY))" --firrtl "$(abspath $(F36_INPUT))" \
		--manifest "$(abspath $(F36_MANIFEST))" --output "$(abspath $(F36_CAPTURE))/gsim" \
		$(if $(F36_GSIM_RECOVERY_LOG),--recover-launch-log "$(abspath $(F36_GSIM_RECOVERY_LOG))",) \
		2>&1 | tee "$(F36_WORK)/launch/gsim-inventory-$$(date -u +%Y%m%dT%H%M%S%N).log"
f36_grh_capture: f36_work f36_grh_install
	@test -d "$(F36_PACKAGE)" || (echo "Snapshot F36_PACKAGE first" >&2; exit 1)
	@set -o pipefail; $(F36_ENV) taskset -c "$(F36_CPUS)" $(PYTHON) scripts/capture_f36_grh_states.py \
		--firrtl "$(abspath $(F36_INPUT))" --manifest "$(abspath $(F36_MANIFEST))" \
		--reference "$(abspath $(F36_REFERENCE))" --package "$(abspath $(F36_PACKAGE))" \
		--output "$(abspath $(F36_CAPTURE))/grh" --work-root "$(abspath $(F36_WORK))" \
		--xmr-limit "$(F36_XMR_LIMIT)" --flatten-limit "$(F36_FLATTEN_LIMIT)" \
		$(F36_GRH_CAPTURE_ARGS) \
		2>&1 | tee "$(F36_WORK)/launch/grh-capture-$$(date -u +%Y%m%dT%H%M%S%N).log"
f36_capture: f36_gsim_inventory f36_grh_capture
f36_compare: f36_work
	@set -o pipefail; $(F36_ENV) $(PYTHON) scripts/f36_state_port_compare.py \
		--grh "$(abspath $(F36_CAPTURE))/grh/state-actions.jsonl" \
		--gsim "$(abspath $(F36_COMPARE_GSIM))" --output "$(abspath $(F36_REPORT))" $(F36_COMPARE_ARGS) \
		2>&1 | tee "$(F36_WORK)/launch/compare-$$(date -u +%Y%m%dT%H%M%S%N).log"
test_f36_tools: f36_work
	@set -o pipefail; $(F36_ENV) $(PYTHON) -m unittest discover -s scripts -p 'test_f36_*.py' -v \
		2>&1 | tee "$(F36_WORK)/tool-tests.log"
test_f36_gsim_inventory: f36_work
	@set -o pipefail; CXXFLAGS="-I$(F29_GMP_ROOT)/usr/include/x86_64-linux-gnu" \
		LIBRARY_PATH="$(F29_GMP_ROOT)/usr/lib/x86_64-linux-gnu" \
		$(MAKE) --no-print-directory -C reference/gsim test-state-port-inventory \
		BUILD_DIR="$(abspath $(F36_GSIM_BUILD))" FIR_TEST_OUTPUT_DIR="$(abspath $(F36_WORK))/gsim-smoke" \
		PYTHON="$(if $(findstring /,$(PYTHON)),$(abspath $(PYTHON)),$(PYTHON))" -j4 \
		2>&1 | tee "$(F36_WORK)/launch/gsim-inventory-test.log"

.PHONY: test_f37_core_dialects
F37_WORK ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F37
F37_TEST_TARGETS ?= op-definition-tests grh-tests grh-roundtrip-tests grh-sim-foundation-tests array-update-tests firrtl-array-update store-json store-json-ir store-load-origin-attrs load-json-file store-semantic-tree-json transform-pass-manager transform-verify grh-to-grhsim-tests grhsim-dialect-tests grhsim-virtual-partition-tests grhsim-nba-schedule-tests grhsim-readable-store transform-f32-pipeline grhsim-transform-tests transform-f33-pipeline grhsim-firrtl-nodes grhsim-cpu-st-cpp-tests
F37_EMPTY :=
F37_SPACE := $(F37_EMPTY) $(F37_EMPTY)
F37_TEST_REGEX ?= ^($(subst $(F37_SPACE),|,$(strip $(F37_TEST_TARGETS))))$$
test_f37_core_dialects:
	@$(MAKE) --no-print-directory test_f32_foundation F32_WORK="$(F37_WORK)/native" \
		F32_TEST_TARGETS='$(F37_TEST_TARGETS)' F32_TEST_REGEX='$(subst $$,$$$$,$(F37_TEST_REGEX))'

.PHONY: build_grh_ir_visualize
GRH_IR_VISUALIZE_BUILD ?= $(REPO_ROOT)/ptmp/grh-ir-visualize/dist
build_grh_ir_visualize:
	npm --prefix "$(REPO_ROOT)/grh-ir-visualize" run build -- --outDir "$(abspath $(GRH_IR_VISUALIZE_BUILD))"

F34_RHS_WORK ?= $(F34_WORK)/culprit-ledger/f34-5b
F34_RHS_GSIM_STAGE ?= all
F34_RHS_BOUNDARIES ?= B0,B1,P0,P1,P2,P3,P4,Q1,R0,R1
F34_RHS_GSIM ?= $(F34_RHS_WORK)/gsim
F34_RHS_GRH ?= $(F34_RHS_WORK)/grh
F34_RHS_LEDGER ?= $(F34_RHS_WORK)/ledger.tsv
F34_RHS_SOURCES ?= $(F34_RHS_WORK)/replacement-sources.tsv
F34_RHS_MIGRATION_INDEX ?= $(F34_WORK)/alias-capture/retained-analysis/gsim/migrations.tsv
F34_RHS_GSIM_R0 ?= $(F34_WORK)/alias-capture/gsim-native/R0/nodes.tsv
F34_RHS_NAMES ?=
F34_RHS_PACKAGE ?=
F34_RHS_ENV = TMPDIR="$(abspath $(F34_RHS_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1
F34_RHS_NAME_ARGS = $(foreach path,$(F34_RHS_NAMES),--names="$(abspath $(path))")
.PHONY: export_f34_rhs_gsim export_f34_rhs_grh compare_f34_rhs_signatures prepare_f34_rhs_sources test_f34_rhs_contract f34_rhs_work
export_f34_rhs_gsim export_f34_rhs_grh compare_f34_rhs_signatures prepare_f34_rhs_sources test_f34_rhs_contract: | f34_rhs_work
f34_rhs_work:
	@mkdir -p "$(F34_RHS_WORK)/tmp"
export_f34_rhs_gsim:
	@set -o pipefail; $(F34_RHS_ENV) $(PYTHON) scripts/f34_rhs_signatures.py gsim \
		--binary="$(abspath $(F34_GSIM_BINARY))" --firrtl="$(abspath $(F34_INPUT))" \
		--stage="$(F34_RHS_GSIM_STAGE)" --output="$(abspath $(F34_RHS_GSIM))" $(F34_RHS_NAME_ARGS) \
		2>&1 | tee "$(F34_RHS_WORK)/gsim-signatures.log"
export_f34_rhs_grh:
	@set -o pipefail; $(F34_RHS_ENV) $(PYTHON) scripts/f34_rhs_signatures.py grh \
		--manifest="$(abspath $(F34_MANIFEST))" --boundaries="$(F34_RHS_BOUNDARIES)" \
		$(if $(strip $(F34_RHS_PACKAGE)),--package="$(abspath $(F34_RHS_PACKAGE))",) \
		--output="$(abspath $(F34_RHS_GRH))" $(F34_RHS_NAME_ARGS) 2>&1 | tee "$(F34_RHS_WORK)/grh-signatures.log"
compare_f34_rhs_signatures:
	@set -o pipefail; $(F34_RHS_ENV) $(PYTHON) scripts/f34_rhs_signatures.py compare \
		--grh="$(abspath $(F34_RHS_GRH))" --gsim="$(abspath $(F34_RHS_GSIM))" \
		--boundaries="$(F34_RHS_BOUNDARIES)" --output="$(abspath $(F34_RHS_LEDGER))" $(F34_RHS_NAME_ARGS) \
		2>&1 | tee "$(F34_RHS_WORK)/compare-signatures.log"
prepare_f34_rhs_sources:
	@set -o pipefail; $(F34_RHS_ENV) $(PYTHON) scripts/f34_rhs_signatures.py sources \
		--migration-index="$(abspath $(F34_RHS_MIGRATION_INDEX))" --gsim-r0="$(abspath $(F34_RHS_GSIM_R0))" \
		--output="$(abspath $(F34_RHS_SOURCES))" $(F34_RHS_NAME_ARGS) 2>&1 | tee "$(F34_RHS_WORK)/rhs-sources.log"
test_f34_rhs_contract:
	@set -o pipefail; $(F34_RHS_ENV) $(PYTHON) -m unittest discover -s scripts -p 'test_f34_rhs_signatures.py' -v \
		2>&1 | tee "$(F34_RHS_WORK)/test_f34_rhs_contract.log"

F33_PERFORMANCE_PACKAGE ?= $(F33_PERFORMANCE_WORK)/package
F33_PERFORMANCE_GSIM_BUILD ?= $(F33_PERFORMANCE_WORK)/gsim-build
F33_PERFORMANCE_GROUP ?= $(F33_PERFORMANCE_WORK)/group
F33_PERFORMANCE_REPORT ?= $(F33_PERFORMANCE_WORK)/report
F33_PERFORMANCE_REPEATS ?= 3
F33_PERFORMANCE_RSS_GIB ?= 144
.PHONY: snapshot_f33_performance_package build_f33_performance_gsim test_f33_performance_contract smoke_f33_performance_timers benchmark_f33_performance compare_f33_performance
snapshot_f33_performance_package:
	@mkdir -p "$(F33_PERFORMANCE_WORK)/package-log"
	@PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/snapshot_f30_package.py \
		--output "$(abspath $(F33_PERFORMANCE_PACKAGE))" \
		--existing-package "$(abspath $(F33_WORK)/assert-prune/candidate-v3/package)" \
		--build-cache "$(abspath $(WOLVRIX_DIR))/build/skbuild/CMakeCache.txt" \
		--source-root "$(abspath $(WOLVRIX_DIR))" \
		> "$(abspath $(F33_PERFORMANCE_WORK))/package-log/snapshot.log" 2>&1
build_f33_performance_gsim:
	@$(MAKE) --no-print-directory f32_gsim_benchmark_build F32_WORK="$(F33_PERFORMANCE_WORK)" \
		F32_GSIM_BENCH_BUILD="$(F33_PERFORMANCE_GSIM_BUILD)" \
		F32_GSIM_BENCH_CXXFLAGS="-DNR_THREAD=1"
test_f33_performance_contract:
	@mkdir -p "$(F33_PERFORMANCE_WORK)/tests" "$(F33_PERFORMANCE_WORK)/tmp"
	@set -o pipefail; TMPDIR="$(abspath $(F33_PERFORMANCE_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1 \
		$(PYTHON) -m unittest discover -s scripts -p 'test_compare_f33_performance.py' -v \
		2>&1 | tee "$(abspath $(F33_PERFORMANCE_WORK))/tests/compare.log"
smoke_f33_performance_timers:
	@mkdir -p "$(F33_PERFORMANCE_WORK)/tests/timer-smoke"
	@set -o pipefail; "$(if $(F33_PERFORMANCE_GSIM_BINARY),$(abspath $(F33_PERFORMANCE_GSIM_BINARY)),$(abspath $(F33_PERFORMANCE_GSIM_BUILD))/gsim/gsim)" \
		--dir="$(abspath $(F33_PERFORMANCE_WORK))/tests/timer-smoke/model" \
		--stop-after-stage=RemoveDeadNodes2 \
		--timing-output="$(abspath $(F33_PERFORMANCE_WORK))/tests/timer-smoke/timing.jsonl" \
		--stage-events="$(abspath $(F33_PERFORMANCE_WORK))/tests/timer-smoke/events.jsonl" \
		--run-id=f33-window-smoke reference/gsim/test/post-dce-semantic-nodes.fir \
		> "$(abspath $(F33_PERFORMANCE_WORK))/tests/timer-smoke/run.log" 2>&1
	@$(PYTHON) -c 'import json,pathlib; p=pathlib.Path("$(abspath $(F33_PERFORMANCE_WORK))/tests/timer-smoke/timing.jsonl"); r=[json.loads(x) for x in p.read_text().splitlines() if x]; q=[x for x in r if x.get("scope")=="pass"]; w=[x for x in r if x.get("scope")=="window"]; assert [(x["stage"],x["pass_instance"]) for x in q[-2:]]==[("ConstantAnalysis","ConstantAnalysis#0"),("RemoveDeadNodes2","RemoveDeadNodes#1")]; assert len(w)==1 and w[0]["stage"]=="F33Window" and w[0]["pass_instance"]=="F33Window#0" and w[0]["wall_s"]>=sum(x["wall_s"] for x in q[-2:]); print(json.dumps({"passes":q[-2:],"window":w[0]},sort_keys=True))'
benchmark_f33_performance: build_f33_performance_gsim
	@mkdir -p "$(abspath $(dir $(F33_PERFORMANCE_GROUP)))" "$(abspath $(F33_PERFORMANCE_WORK))/tmp"
	@set -o pipefail; TMPDIR="$(abspath $(F33_PERFORMANCE_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/benchmark_f33_performance.py \
		--firrtl "$(abspath $(F29_FULL_INPUT))" --manifest "$(abspath $(F29_FULL_MANIFEST))" \
		--package "$(abspath $(F33_PERFORMANCE_PACKAGE))" \
		--binary "$(abspath $(F33_PERFORMANCE_GSIM_BUILD))/gsim/gsim" \
		--source-root "$(abspath reference/gsim)" --output "$(abspath $(F33_PERFORMANCE_GROUP))" \
		--repeats "$(F33_PERFORMANCE_REPEATS)" --rss-gib "$(F33_PERFORMANCE_RSS_GIB)" \
		2>&1 | tee "$(abspath $(F33_PERFORMANCE_GROUP)).log"
compare_f33_performance:
	@mkdir -p "$(abspath $(dir $(F33_PERFORMANCE_REPORT)))"
	@set -o pipefail; PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/compare_f33_performance.py \
		--benchmark "$(abspath $(F33_PERFORMANCE_GROUP))/results.json" \
		--output "$(abspath $(F33_PERFORMANCE_REPORT))" \
		2>&1 | tee "$(abspath $(F33_PERFORMANCE_REPORT)).log"

F32_CAPTURE_ENGINE ?= grh
F32_CAPTURE_WORK ?= $(F32_WORK)/capture/$(F32_CAPTURE_ENGINE)
F32_PACKAGE ?= $(F32_WORK)/candidate/package
F32_GSIM_BINARY ?= $(F32_WORK)/gsim-dev/build/gsim/gsim
F32_CAPTURE_ARGS ?= --dump-structure
F32_COMPARE_WORK ?= $(F32_WORK)/comparison
F32_COMPARE_GRH ?= $(F32_WORK)/capture/grh
F32_COMPARE_GSIM ?= $(F32_WORK)/capture/gsim
F32_COMPARE_ARGS ?=
F32_INVENTORY_WORK ?= $(F32_WORK)/inventory-report
F32_INVENTORY_STAGE ?= P4
F32_BENCH_GROUP ?= $(F32_WORK)/phase6/formal-group
F32_BENCH_REPORT ?= $(F32_WORK)/phase6/performance-report
F32_USED_BITS_PROFILE ?= $(F32_WORK)/phase6/used-bits-profile
F32_USED_BITS_PROFILE_ARGS ?=
.PHONY: report_f32_inventory test_f32_inventory_report benchmark_f32_passes compare_f32_performance
.PHONY: test_f32_benchmark_contract test_f32_performance_contract f32_gsim_window_timer_smoke
.PHONY: profile_f32_used_bits
profile_f32_used_bits:
	@mkdir -p "$(abspath $(dir $(F32_USED_BITS_PROFILE)))" "$(F32_WORK)/phase6/tmp"
	@set -o pipefail; TMPDIR="$(abspath $(F32_WORK))/phase6/tmp" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/profile_f32_used_bits.py \
		--firrtl "$(abspath $(F29_FULL_INPUT))" --manifest "$(abspath $(F29_FULL_MANIFEST))" \
		--package "$(abspath $(F32_PACKAGE))" --output "$(abspath $(F32_USED_BITS_PROFILE))" \
		$(F32_USED_BITS_PROFILE_ARGS) \
		2>&1 | tee "$(abspath $(F32_USED_BITS_PROFILE)).log"
test_f32_benchmark_contract:
	@mkdir -p "$(F32_WORK)/phase6/tests" "$(F32_WORK)/tmp"
	@set -o pipefail; F32_BENCHMARK_TEST_ROOT="$(abspath $(F32_WORK))/phase6/tests/benchmark-contract" TMPDIR="$(abspath $(F32_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover -s scripts -p 'test_benchmark_f32_passes.py' -v 2>&1 | tee "$(F32_WORK)/phase6/tests/benchmark-contract.log"
test_f32_performance_contract:
	@mkdir -p "$(F32_WORK)/phase6/tests" "$(F32_WORK)/tmp"
	@set -o pipefail; F32_PERFORMANCE_TEST_ROOT="$(abspath $(F32_WORK))/phase6/tests/performance-contract" TMPDIR="$(abspath $(F32_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover -s scripts -p 'test_compare_f32_performance.py' -v 2>&1 | tee "$(F32_WORK)/phase6/tests/performance-contract.log"
benchmark_f32_passes: f32_gsim_benchmark_build
	@mkdir -p "$(abspath $(dir $(F32_BENCH_GROUP)))" "$(F32_WORK)/phase6/tmp"
	@set -o pipefail; TMPDIR="$(abspath $(F32_WORK))/phase6/tmp" SQLITE_TMPDIR="$(abspath $(F32_WORK))/phase6/tmp" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/benchmark_f32_passes.py \
		--firrtl "$(abspath $(F29_FULL_INPUT))" --manifest "$(abspath $(F29_FULL_MANIFEST))" \
		--package "$(abspath $(F32_PACKAGE))" --binary "$(abspath $(F32_GSIM_BENCH_BUILD))/gsim/gsim" \
		--source-root "$(abspath reference/gsim)" --output "$(abspath $(F32_BENCH_GROUP))" $(F32_BENCH_ARGS) 2>&1 | tee "$(abspath $(F32_BENCH_GROUP)).log"
compare_f32_performance:
	@mkdir -p "$(abspath $(dir $(F32_BENCH_REPORT)))" "$(F32_WORK)/phase6/tmp"
	@set -o pipefail; TMPDIR="$(abspath $(F32_WORK))/phase6/tmp" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/compare_f32_performance.py \
		--benchmark "$(abspath $(F32_BENCH_GROUP))/results.json" --output "$(abspath $(F32_BENCH_REPORT))" 2>&1 | tee "$(abspath $(F32_BENCH_REPORT)).log"
f32_gsim_window_timer_smoke:
	@mkdir -p "$(F32_WORK)/phase6/tests/gsim-window-smoke/model"
	@"$(abspath $(F32_GSIM_BENCH_BUILD))/gsim/gsim" --dir "$(abspath $(F32_WORK))/phase6/tests/gsim-window-smoke/model" \
		--stop-after-stage=RemoveDeadNodes1 --timing-output="$(abspath $(F32_WORK))/phase6/tests/gsim-window-smoke/timing.jsonl" \
		reference/gsim/test/post-dce-semantic-nodes.fir > "$(F32_WORK)/phase6/tests/gsim-window-smoke/run.log" 2>&1
	@$(PYTHON) -c 'import json, pathlib; p=pathlib.Path("$(abspath $(F32_WORK))/phase6/tests/gsim-window-smoke/timing.jsonl"); rows=[json.loads(x) for x in p.read_text().splitlines() if x]; w=[x for x in rows if x.get("scope")=="window"]; assert len(w)==1 and w[0]["stage"]=="F32Window" and w[0]["pass_instance"]=="F32Window#0" and w[0]["complete"] is True; print(json.dumps(w[0], sort_keys=True))'
test_f32_inventory_report:
	@mkdir -p "$(F32_WORK)/tool-tests" "$(F32_WORK)/tmp"
	@set -o pipefail; TMPDIR="$(abspath $(F32_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover -s scripts -p 'test_report_f32_inventory.py' -v 2>&1 | tee "$(F32_WORK)/tool-tests/inventory-report-contract.log"
report_f32_inventory:
	@mkdir -p "$(abspath $(dir $(F32_INVENTORY_WORK)))" "$(F32_WORK)/tmp"
	@TMPDIR="$(abspath $(F32_WORK))/tmp" SQLITE_TMPDIR="$(abspath $(F32_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/report_f32_inventory.py \
		--grh "$(abspath $(F32_COMPARE_GRH))" --gsim "$(abspath $(F32_COMPARE_GSIM))" \
		--output "$(abspath $(F32_INVENTORY_WORK))" --stage "$(F32_INVENTORY_STAGE)" > "$(abspath $(F32_INVENTORY_WORK)).log" 2>&1
.PHONY: test_f32_capture_contract test_f32_semantics_contract capture_f32_pipeline compare_f32_semantics
test_f32_capture_contract:
	@mkdir -p "$(F32_WORK)/tool-tests" "$(F32_WORK)/tmp"
	@set -o pipefail; TMPDIR="$(abspath $(F32_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover -s scripts -p 'test_capture_f32_pipeline.py' -v 2>&1 | tee "$(F32_WORK)/tool-tests/capture-contract.log"
test_f32_semantics_contract:
	@mkdir -p "$(F32_WORK)/tool-tests" "$(F32_WORK)/tmp"
	@set -o pipefail; TMPDIR="$(abspath $(F32_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover -s scripts -p 'test_compare_f32_semantics.py' -v 2>&1 | tee "$(F32_WORK)/tool-tests/semantics-contract.log"
capture_f32_pipeline:
	@mkdir -p "$(abspath $(dir $(F32_CAPTURE_WORK)))" "$(F32_WORK)/tmp"
	@TMPDIR="$(abspath $(F32_WORK))/tmp" SQLITE_TMPDIR="$(abspath $(F32_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/capture_f32_pipeline.py \
		--engine "$(F32_CAPTURE_ENGINE)" --firrtl "$(abspath $(F29_FULL_INPUT))" --manifest "$(abspath $(F29_FULL_MANIFEST))" \
		--package "$(abspath $(F32_PACKAGE))" --binary "$(abspath $(F32_GSIM_BINARY))" --source-root "$(abspath reference/gsim)" \
		--output "$(abspath $(F32_CAPTURE_WORK))" $(F32_CAPTURE_ARGS) > "$(abspath $(F32_CAPTURE_WORK)).log" 2>&1
compare_f32_semantics:
	@mkdir -p "$(abspath $(dir $(F32_COMPARE_WORK)))" "$(F32_WORK)/tmp"
	@TMPDIR="$(abspath $(F32_WORK))/tmp" SQLITE_TMPDIR="$(abspath $(F32_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/compare_f32_semantics.py \
		--grh "$(abspath $(F32_COMPARE_GRH))" --gsim "$(abspath $(F32_COMPARE_GSIM))" --output "$(abspath $(F32_COMPARE_WORK))" $(F32_COMPARE_ARGS) > "$(abspath $(F32_COMPARE_WORK)).log" 2>&1

F32_SEED_SOURCE ?=
F32_SEED_WORK ?= $(F32_WORK)/comparison-seeded
F32_SEED_REUSE ?= grh:P0 grh:P1 grh:P2
.PHONY: seed_f32_inventory test_f32_inventory_seed_contract
seed_f32_inventory:
	@mkdir -p "$(abspath $(dir $(F32_SEED_WORK)))" "$(F32_WORK)/tmp"
	@TMPDIR="$(abspath $(F32_WORK))/tmp" SQLITE_TMPDIR="$(abspath $(F32_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/seed_f32_inventory.py \
		--source-comparison "$(abspath $(F32_SEED_SOURCE))" --grh "$(abspath $(F32_COMPARE_GRH))" \
		--gsim "$(abspath $(F32_COMPARE_GSIM))" --output "$(abspath $(F32_SEED_WORK))" \
		$(foreach part,$(F32_SEED_REUSE),--reuse $(part)) > "$(abspath $(F32_SEED_WORK)).log" 2>&1
test_f32_inventory_seed_contract:
	@mkdir -p "$(F32_WORK)/tool-tests" "$(F32_WORK)/seed-contract-tmp" "$(F32_WORK)/tmp"
	@set -o pipefail; F32_SEED_TEST_ROOT="$(abspath $(F32_WORK))/seed-contract-tmp" TMPDIR="$(abspath $(F32_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover -s scripts -p 'test_seed_f32_inventory.py' -v 2>&1 | tee "$(F32_WORK)/tool-tests/inventory-seed-contract.log"

F32_IDENTITY_BEFORE ?= $(F32_WORK)/capture-v12/grh
F32_IDENTITY_AFTER ?= $(F32_WORK)/capture-v15/grh
F32_IDENTITY_WORK ?= $(F32_WORK)/capture-data-identity
.PHONY: audit_f32_capture_identity test_f32_capture_identity_contract
audit_f32_capture_identity:
	@mkdir -p "$(abspath $(dir $(F32_IDENTITY_WORK)))" "$(F32_WORK)/tmp"
	@TMPDIR="$(abspath $(F32_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/audit_f32_capture_identity.py \
		--before "$(abspath $(F32_IDENTITY_BEFORE))" --after "$(abspath $(F32_IDENTITY_AFTER))" \
		--output "$(abspath $(F32_IDENTITY_WORK))" > "$(abspath $(F32_IDENTITY_WORK)).log" 2>&1
test_f32_capture_identity_contract:
	@mkdir -p "$(F32_WORK)/tool-tests" "$(F32_WORK)/capture-identity-contract-tmp" "$(F32_WORK)/tmp"
	@set -o pipefail; F32_CAPTURE_IDENTITY_TEST_ROOT="$(abspath $(F32_WORK))/capture-identity-contract-tmp" TMPDIR="$(abspath $(F32_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover -s scripts -p 'test_audit_f32_capture_identity.py' -v 2>&1 | tee "$(F32_WORK)/tool-tests/capture-identity-contract.log"

F32_STRUCTURE_STAGE ?= P0
F32_STRUCTURE_WORK ?= $(F32_WORK)/structure-prebuild/$(F32_STRUCTURE_STAGE)
F32_STRUCTURE_REUSE_FROM ?=
.PHONY: index_f32_structure test_f32_structure_index_contract
index_f32_structure:
	@mkdir -p "$(abspath $(dir $(F32_STRUCTURE_WORK)))" "$(F32_WORK)/tmp"
	@TMPDIR="$(abspath $(F32_WORK))/tmp" SQLITE_TMPDIR="$(abspath $(F32_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/index_f32_structure.py \
		--grh "$(abspath $(F32_COMPARE_GRH))" --gsim "$(abspath $(F32_COMPARE_GSIM))" \
		--stage "$(F32_STRUCTURE_STAGE)" --output "$(abspath $(F32_STRUCTURE_WORK))" \
		$(if $(strip $(F32_STRUCTURE_REUSE_FROM)),--reuse-from "$(abspath $(F32_STRUCTURE_REUSE_FROM))") > "$(abspath $(F32_STRUCTURE_WORK)).log" 2>&1
test_f32_structure_index_contract:
	@mkdir -p "$(F32_WORK)/tool-tests" "$(F32_WORK)/tmp"
	@set -o pipefail; TMPDIR="$(abspath $(F32_WORK))/tmp" SQLITE_TMPDIR="$(abspath $(F32_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover -s scripts -p 'test_index_f32_structure.py' -v 2>&1 | tee "$(F32_WORK)/tool-tests/structure-index-contract.log"

F32_PREFIX_CAPTURE ?= $(F32_COMPARE_GRH)
F32_ORIGIN_COMPARISON ?= $(F32_COMPARE_WORK)
F32_ORIGIN_WORK ?= $(F32_WORK)/window-origin-audit
F32_ORIGIN_ARGS ?=
.PHONY: audit_f32_window_origins test_f32_window_origin_contract
audit_f32_window_origins:
	@mkdir -p "$(abspath $(dir $(F32_ORIGIN_WORK)))"
	@PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/audit_f32_window_origins.py \
		--comparison "$(abspath $(F32_ORIGIN_COMPARISON))" --output "$(abspath $(F32_ORIGIN_WORK))" \
		$(F32_ORIGIN_ARGS) > "$(abspath $(F32_ORIGIN_WORK)).log" 2>&1
test_f32_window_origin_contract:
	@mkdir -p "$(F32_WORK)/tool-tests" "$(F32_WORK)/origin-contract-tmp"
	@set -o pipefail; F32_ORIGIN_TEST_ROOT="$(abspath $(F32_WORK))/origin-contract-tmp" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover -s scripts -p 'test_audit_f32_window_origins.py' -v 2>&1 | tee "$(F32_WORK)/tool-tests/window-origin-contract.log"

F32_RECONSTRUCTION_COMPARISON ?= $(F32_COMPARE_WORK)
F32_RECONSTRUCTION_WORK ?= $(F32_WORK)/reconstruction-certificates
F32_RECONSTRUCTION_TARGETS ?=
.PHONY: prove_f32_reconstruction test_f32_reconstruction_contract
prove_f32_reconstruction:
	@mkdir -p "$(abspath $(dir $(F32_RECONSTRUCTION_WORK)))" "$(F32_WORK)/tmp"
	@TMPDIR="$(abspath $(F32_WORK))/tmp" SQLITE_TMPDIR="$(abspath $(F32_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/prove_f32_reconstruction.py \
		--comparison "$(abspath $(F32_RECONSTRUCTION_COMPARISON))" --grh "$(abspath $(F32_COMPARE_GRH))" \
		--gsim "$(abspath $(F32_COMPARE_GSIM))" --output "$(abspath $(F32_RECONSTRUCTION_WORK))" \
		$(foreach target,$(F32_RECONSTRUCTION_TARGETS),--target $(target)) > "$(abspath $(F32_RECONSTRUCTION_WORK)).log" 2>&1
test_f32_reconstruction_contract:
	@mkdir -p "$(F32_WORK)/tool-tests" "$(F32_WORK)/reconstruction-contract-tmp" "$(F32_WORK)/tmp"
	@set -o pipefail; F32_RECONSTRUCTION_TEST_ROOT="$(abspath $(F32_WORK))/reconstruction-contract-tmp" TMPDIR="$(abspath $(F32_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover -s scripts -p 'test_prove_f32_reconstruction.py' -v 2>&1 | tee "$(F32_WORK)/tool-tests/reconstruction-contract.log"

F32_PRESERVATION_COMPARISON ?= $(F32_COMPARE_WORK)
F32_PRESERVATION_GRH ?= $(F32_COMPARE_GRH)
F32_PRESERVATION_WORK ?= $(F32_WORK)/pass-preservation
.PHONY: prove_f32_pass_preservation test_f32_pass_preservation_contract
prove_f32_pass_preservation:
	@mkdir -p "$(abspath $(dir $(F32_PRESERVATION_WORK)))" "$(F32_WORK)/tmp"
	@TMPDIR="$(abspath $(F32_WORK))/tmp" SQLITE_TMPDIR="$(abspath $(F32_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/prove_f32_pass_preservation.py \
		--comparison "$(abspath $(F32_PRESERVATION_COMPARISON))" --grh "$(abspath $(F32_PRESERVATION_GRH))" \
		--output "$(abspath $(F32_PRESERVATION_WORK))" > "$(abspath $(F32_PRESERVATION_WORK)).log" 2>&1
test_f32_pass_preservation_contract:
	@mkdir -p "$(F32_WORK)/tool-tests" "$(F32_WORK)/preservation-contract-tmp" "$(F32_WORK)/tmp"
	@set -o pipefail; F32_PRESERVATION_TEST_ROOT="$(abspath $(F32_WORK))/preservation-contract-tmp" TMPDIR="$(abspath $(F32_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover -s scripts -p 'test_prove_f32_pass_preservation.py' -v 2>&1 | tee "$(F32_WORK)/tool-tests/pass-preservation-contract.log"

F32_PREFIX_BASELINE ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F31/v51-helper-static-closure/grh/after
F32_PREFIX_REPORT ?= $(F32_WORK)/prefix-audit.json
F32_PREFIX_ARGS ?=
.PHONY: audit_f32_prefix
audit_f32_prefix:
	@mkdir -p "$(abspath $(dir $(F32_PREFIX_REPORT)))"
	@PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/audit_f32_prefix.py \
		--capture "$(abspath $(F32_PREFIX_CAPTURE))" --baseline "$(abspath $(F32_PREFIX_BASELINE))" \
		--output "$(abspath $(F32_PREFIX_REPORT))" $(F32_PREFIX_ARGS) > "$(abspath $(F32_PREFIX_REPORT)).log" 2>&1

F32_CACHE_ROOTS ?= $(F32_WORK)/capture-v1/grh $(F32_WORK)/capture-v2/gsim $(F32_WORK)/capture-v3/gsim
F32_CACHE_REPORT ?= $(F32_WORK)/closed-capture-cache-release.json
.PHONY: release_f32_cache
release_f32_cache:
	@mkdir -p "$(abspath $(dir $(F32_CACHE_REPORT)))"
	@PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/release_f32_cache.py \
		$(foreach path,$(F32_CACHE_ROOTS),--root "$(abspath $(path))") \
		--output "$(abspath $(F32_CACHE_REPORT))" > "$(abspath $(F32_CACHE_REPORT)).log" 2>&1

F31_WORK ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F31
F31_TEST_TARGETS ?= grh-semantic-node-details transform-f31-dce-alias-retirement transform-f31-dce-helper-ownership transform-f31-dce-write-coverage transform-f31-dce-singleton-index transform-f31-dce-singleton-state-index transform-dead-code-elim transform-dce-array-update grh-semantic-tree transform-pass-manager transform-comb-loop-elim transform-split-static-array transform-simplify
F31_TEST_REGEX ?= ^(grh-semantic-node-details|transform-f31-dce-(alias-retirement|helper-ownership|write-coverage|singleton-index|singleton-state-index)|transform-dead-code-elim|transform-dce-array-update|grh-semantic-tree|transform-pass-manager|transform-comb-loop-elim|transform-split-static-array|transform-simplify)$$
F31_BENCH_ENGINE ?= grh
F31_BENCH_MODE ?= no-trace
F31_BENCH_WORK ?= $(F31_WORK)/benchmark
F31_PACKAGE ?= $(F31_WORK)/package
F31_GSIM_BINARY ?= $(F31_WORK)/gsim-dev/build/gsim/gsim
F31_GSIM_REFERENCE ?=
F31_BENCH_ARGS ?=
F31_RESOURCE_RSS_GIB ?= 96
F31_RESOURCE_PSI_PERCENT ?= 25
F31_RESOURCE_PSI_SECONDS ?= 8
F31_RESOURCE_INTERVAL_S ?= 0.25
F31_PERF_GSIM ?=
F31_PERF_GRH_OFF ?=
F31_PERF_GRH_ON ?=
F31_PERF_WORK ?= $(F31_WORK)/performance
F31_PERF_SUITE_WORK ?= $(F31_WORK)/production-performance
F31_EQUIVALENCE_OFF ?=
F31_EQUIVALENCE_ON ?=
F31_EQUIVALENCE_REPORT ?= $(F31_WORK)/equivalence/verification.json
.PHONY: benchmark_f31_dce test_f31_dce test_f31_trace_compat test_f31_analysis test_f31_gsim test_f31_pipeline test_f31_performance_contract compare_f31_dce_performance analyze_f31_dce_alignment verify_f31_exchange test_f31_benchmark_guard

.PHONY: benchmark_f31_dce_suite
benchmark_f31_dce_suite:
	@$(MAKE) --no-print-directory benchmark_f31_dce F31_BENCH_ENGINE=grh F31_BENCH_MODE=no-trace F31_BENCH_ARGS= F31_BENCH_WORK="$(abspath $(F31_PERF_SUITE_WORK))/no-trace-1"
	@$(MAKE) --no-print-directory benchmark_f31_dce F31_BENCH_ENGINE=grh F31_BENCH_MODE=no-trace F31_BENCH_ARGS= F31_BENCH_WORK="$(abspath $(F31_PERF_SUITE_WORK))/no-trace-2"
	@$(MAKE) --no-print-directory benchmark_f31_dce F31_BENCH_ENGINE=grh F31_BENCH_MODE=no-trace F31_BENCH_ARGS= F31_BENCH_WORK="$(abspath $(F31_PERF_SUITE_WORK))/no-trace-3"
	@$(MAKE) --no-print-directory benchmark_f31_dce F31_BENCH_ENGINE=grh F31_BENCH_MODE=trace F31_BENCH_ARGS= F31_BENCH_WORK="$(abspath $(F31_PERF_SUITE_WORK))/trace-1"
	@$(MAKE) --no-print-directory compare_f31_dce_performance F31_PERF_GSIM="$(F31_GSIM_REFERENCE)" \
		F31_PERF_GRH_OFF="$(abspath $(F31_PERF_SUITE_WORK))/no-trace-1/summary.json $(abspath $(F31_PERF_SUITE_WORK))/no-trace-2/summary.json $(abspath $(F31_PERF_SUITE_WORK))/no-trace-3/summary.json" \
		F31_PERF_GRH_ON="$(abspath $(F31_PERF_SUITE_WORK))/trace-1/summary.json" F31_PERF_WORK="$(abspath $(F31_PERF_SUITE_WORK))/comparison"

.PHONY: compare_f31_dce_equivalence test_f31_equivalence
compare_f31_dce_equivalence:
	@mkdir -p "$(abspath $(dir $(F31_EQUIVALENCE_REPORT)))"
	@PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/compare_f31_dce_equivalence.py \
		--no-trace "$(abspath $(F31_EQUIVALENCE_OFF))" --trace "$(abspath $(F31_EQUIVALENCE_ON))" \
		--report "$(abspath $(F31_EQUIVALENCE_REPORT))" > "$(abspath $(dir $(F31_EQUIVALENCE_REPORT)))/run.log" 2>&1

test_f31_equivalence:
	@mkdir -p "$(F31_WORK)/tests" "$(F31_WORK)/tmp"
	@set -o pipefail; TMPDIR="$(abspath $(F31_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover -s scripts -p 'test_compare_f31_dce_equivalence.py' -v 2>&1 | tee "$(F31_WORK)/tests/equivalence.log"

test_f31_trace_compat:
	@$(MAKE) --no-print-directory test_f31_dce F31_WORK="$(abspath $(F31_WORK))/trace-compat" \
		F31_TEST_TARGETS='transform-dead-code-elim transform-dce-array-update grh-semantic-tree transform-pass-manager transform-comb-loop-elim transform-split-static-array transform-simplify' \
		F31_TEST_REGEX='^(transform-dead-code-elim|transform-dce-array-update|grh-semantic-tree|transform-pass-manager|transform-comb-loop-elim|transform-split-static-array|transform-simplify)$$'

test_f31_pipeline:
	@mkdir -p "$(F31_WORK)/pipeline-tests" "$(F31_WORK)/tmp"
	@set -o pipefail; F31_PACKAGE="$(abspath $(F31_PACKAGE))" F31_WORK="$(abspath $(F31_WORK))" TMPDIR="$(abspath $(F31_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover -s scripts -p 'test_f31_dce_pipeline.py' -v 2>&1 | tee "$(F31_WORK)/pipeline-tests/test.log"

test_f31_performance_contract:
	@mkdir -p "$(F31_WORK)/tests" "$(F31_WORK)/tmp"
	@set -o pipefail; TMPDIR="$(abspath $(F31_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover -s scripts -p 'test_compare_f31_dce_performance.py' -v 2>&1 | tee "$(F31_WORK)/tests/performance-contract.log"
compare_f31_dce_performance:
	@mkdir -p "$(abspath $(F31_PERF_WORK))"
	@PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/compare_f31_dce_performance.py \
		--gsim $(F31_PERF_GSIM) --grh-no-trace $(F31_PERF_GRH_OFF) --grh-trace $(F31_PERF_GRH_ON) \
		--output "$(abspath $(F31_PERF_WORK))" > "$(abspath $(F31_PERF_WORK))/run.log" 2>&1

F31_GRH_BUNDLE ?=
F31_GSIM_BUNDLE ?=
F31_GSIM_PREPARATION ?=
F31_GSIM_SPLIT_BUNDLE ?=
F31_ALIGNMENT_WORK ?= $(F31_WORK)/alignment
F31_FAST_ALIGNMENT_WORK ?= $(F31_WORK)/fast-analysis/$(RUN_ID)
F31_ANALYSIS_CACHE ?= $(F31_WORK)/analysis-cache
F31_ANALYSIS_TEST_FILTER ?=

analyze_f31_dce_alignment:
	@mkdir -p "$(abspath $(F31_ALIGNMENT_WORK))/tmp"
	@TMPDIR="$(abspath $(F31_ALIGNMENT_WORK))/tmp" SQLITE_TMPDIR="$(abspath $(F31_ALIGNMENT_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/analyze_f31_dce_alignment.py \
		--grh-bundle "$(abspath $(F31_GRH_BUNDLE))" --gsim-bundle "$(abspath $(F31_GSIM_BUNDLE))" \
		--gsim-preparation "$(abspath $(F31_GSIM_PREPARATION))" \
		$(if $(strip $(F31_GSIM_SPLIT_BUNDLE)),--gsim-split-bundle "$(abspath $(F31_GSIM_SPLIT_BUNDLE))",) \
		--cache-dir "$(abspath $(F31_ANALYSIS_CACHE))" \
		--output "$(abspath $(F31_ALIGNMENT_WORK))/report" > "$(abspath $(F31_ALIGNMENT_WORK))/run.log" 2>&1

.PHONY: analyze_f31_dce_alignment_fast
analyze_f31_dce_alignment_fast:
	@mkdir -p "$(abspath $(F31_FAST_ALIGNMENT_WORK))/tmp"
	@TMPDIR="$(abspath $(F31_FAST_ALIGNMENT_WORK))/tmp" SQLITE_TMPDIR="$(abspath $(F31_FAST_ALIGNMENT_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/analyze_f31_dce_alignment.py \
		--grh-bundle "$(abspath $(F31_GRH_BUNDLE))" --gsim-bundle "$(abspath $(F31_GSIM_BUNDLE))" \
		--gsim-preparation "$(abspath $(F31_GSIM_PREPARATION))" \
		$(if $(strip $(F31_GSIM_SPLIT_BUNDLE)),--gsim-split-bundle "$(abspath $(F31_GSIM_SPLIT_BUNDLE))",) \
		--summary-only --cache-dir "$(abspath $(F31_ANALYSIS_CACHE))" \
		--output "$(abspath $(F31_FAST_ALIGNMENT_WORK))/report" > "$(abspath $(F31_FAST_ALIGNMENT_WORK))/run.log" 2>&1

F31_EXCHANGE_BUNDLE ?=
F31_EXCHANGE_REPORT ?= $(F31_WORK)/reader-replay/verification.json
verify_f31_exchange:
	@if [ -z "$(strip $(F31_EXCHANGE_BUNDLE))" ]; then echo 'F31_EXCHANGE_BUNDLE must name a completed exchange bundle under ptmp/'; exit 2; fi
	@mkdir -p "$(abspath $(dir $(F31_EXCHANGE_REPORT)))" "$(F31_WORK)/tmp"
	@set -o pipefail; TMPDIR="$(abspath $(F31_WORK))/tmp" SQLITE_TMPDIR="$(abspath $(F31_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/semantic_node_exchange.py \
		--bundle "$(abspath $(F31_EXCHANGE_BUNDLE))" --report "$(abspath $(F31_EXCHANGE_REPORT))" \
		2>&1 | tee "$(abspath $(dir $(F31_EXCHANGE_REPORT)))/verification.log"

benchmark_f31_dce:
	@mkdir -p "$(abspath $(F31_BENCH_WORK))/tmp"
	@TMPDIR="$(abspath $(F31_BENCH_WORK))/tmp" SQLITE_TMPDIR="$(abspath $(F31_BENCH_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/benchmark_f31_dce.py \
		--engine "$(F31_BENCH_ENGINE)" --mode "$(F31_BENCH_MODE)" \
		--resource-guard-rss-gib "$(F31_RESOURCE_RSS_GIB)" --resource-guard-psi-percent "$(F31_RESOURCE_PSI_PERCENT)" \
		--resource-guard-psi-seconds "$(F31_RESOURCE_PSI_SECONDS)" --resource-guard-interval-s "$(F31_RESOURCE_INTERVAL_S)" \
		--firrtl "$(abspath $(F29_FULL_INPUT))" --manifest "$(abspath $(F29_FULL_MANIFEST))" \
		--package "$(abspath $(F31_PACKAGE))" --binary "$(abspath $(F31_GSIM_BINARY))" \
		--output "$(abspath $(F31_BENCH_WORK))" \
		$(if $(strip $(F31_GSIM_REFERENCE)),--gsim-reference $(foreach f31_reference,$(F31_GSIM_REFERENCE),"$(abspath $(f31_reference))"),) \
		$(F31_BENCH_ARGS) > "$(abspath $(F31_BENCH_WORK))/run.log" 2>&1

test_f31_gsim:
	@mkdir -p "$(F31_WORK)/gsim-dev"
	@set -o pipefail; CXXFLAGS="-I$(F29_GMP_ROOT)/usr/include/x86_64-linux-gnu" LIBRARY_PATH="$(F29_GMP_ROOT)/usr/lib/x86_64-linux-gnu" $(MAKE) -C reference/gsim test-dce-semantic-node-exchange BUILD_DIR="$(F31_WORK)/gsim-dev/build" DCE_EXCHANGE_TEST_OUTPUT="$(abspath $(F31_WORK))/gsim-dev/tests" PYTHON="$(if $(findstring /,$(PYTHON)),$(abspath $(PYTHON)),$(PYTHON))" -j4 2>&1 | tee "$(F31_WORK)/gsim-dev/test.log"

test_f31_dce:
	@mkdir -p "$(F31_WORK)/tests" $(WOLVRIX_TEST_TMP) $(WOLVRIX_TEST_CCACHE)
	@TMPDIR=$(WOLVRIX_TEST_TMP) CCACHE_DIR=$(WOLVRIX_TEST_CCACHE) $(CMAKE) -S $(WOLVRIX_DIR) -B $(WOLVRIX_BUILD_DIR) > "$(F31_WORK)/tests/configure.log" 2>&1
	@TMPDIR=$(WOLVRIX_TEST_TMP) CCACHE_DIR=$(WOLVRIX_TEST_CCACHE) $(CMAKE) --build $(WOLVRIX_BUILD_DIR) --target $(F31_TEST_TARGETS) -j 4 > "$(F31_WORK)/tests/build.log" 2>&1
	@set -o pipefail; TMPDIR=$(WOLVRIX_TEST_TMP) CCACHE_DIR=$(WOLVRIX_TEST_CCACHE) ctest --test-dir $(WOLVRIX_BUILD_DIR) -R '$(F31_TEST_REGEX)' --output-on-failure --timeout 120 2>&1 | tee "$(F31_WORK)/tests/test.log"

.PHONY: test_f31_analysis_fast_contract
test_f31_analysis:
	@mkdir -p "$(F31_WORK)/analysis-dev" "$(F31_WORK)/tmp"
	@set -o pipefail; TMPDIR="$(abspath $(F31_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover -s scripts -p 'test_analyze_f31_dce_alignment.py' -v 2>&1 | tee "$(F31_WORK)/analysis-dev/test.log"

test_f31_analysis_fast_contract:
	@mkdir -p "$(F31_WORK)/analysis-fast-tests" "$(F31_WORK)/tmp"
	@set -o pipefail; TMPDIR="$(abspath $(F31_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover -s scripts -p 'test_analyze_f31_dce_alignment.py' -v -k summary_only 2>&1 | tee "$(F31_WORK)/analysis-fast-tests/test.log"
	@set -o pipefail; TMPDIR="$(abspath $(F31_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover -s scripts -p 'test_analyze_f31_dce_alignment.py' -v -k verified_database_cache 2>&1 | tee -a "$(F31_WORK)/analysis-fast-tests/test.log"
	@set -o pipefail; TMPDIR="$(abspath $(F31_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover -s scripts -p 'test_analyze_f31_dce_alignment.py' -v -k missing_owner_provenance 2>&1 | tee -a "$(F31_WORK)/analysis-fast-tests/test.log"

.PHONY: test_f31_analysis_legacy_clock_fixtures
test_f31_analysis_legacy_clock_fixtures:
	@mkdir -p "$(F31_WORK)/analysis-legacy-clock-tests" "$(F31_WORK)/tmp"
	@set -o pipefail; TMPDIR="$(abspath $(F31_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover -s scripts -p 'test_analyze_f31_dce_alignment.py' -v -k legacy_system_task_clock_reason 2>&1 | tee "$(F31_WORK)/analysis-legacy-clock-tests/test.log"
	@set -o pipefail; TMPDIR="$(abspath $(F31_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover -s scripts -p 'test_analyze_f31_dce_alignment.py' -v -k legacy_state_clock_reason 2>&1 | tee -a "$(F31_WORK)/analysis-legacy-clock-tests/test.log"

test_f31_benchmark_guard:
	@mkdir -p "$(F31_WORK)/benchmark-guard-tests" "$(F31_WORK)/tmp"
	@set -o pipefail; TMPDIR="$(abspath $(F31_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover -s scripts -p 'test_benchmark_f31_guard.py' -v 2>&1 | tee "$(F31_WORK)/benchmark-guard-tests/test.log"

.PHONY: benchmark_f30_pipeline
.PHONY: benchmark_f30_pairs
F30_PAIR_WORK ?= $(F30_WORK)/paired-runs
F30_PAIR_MODES ?= no-trace trace
F30_PAIR_COUNT ?= 3
F30_BASELINE_PACKAGE ?= $(F30_WORK)/baseline/package
F30_CANDIDATE_PACKAGE ?= $(F30_WORK)/candidate/package
benchmark_f30_pairs:
	@mkdir -p "$(F30_PAIR_WORK)"
	@for f30_mode in $(F30_PAIR_MODES); do \
		for f30_pair in $$(seq 1 $(F30_PAIR_COUNT)); do \
			$(MAKE) --no-print-directory benchmark_f30_pipeline F30_BENCH_PACKAGE="$(abspath $(F30_BASELINE_PACKAGE))" F30_BENCH_MODE="$$f30_mode" F30_BENCH_VERIFY=0 F30_BENCH_WORK="$(abspath $(F30_PAIR_WORK))/$$f30_mode/before-$$f30_pair" || exit $$?; \
			$(MAKE) --no-print-directory benchmark_f30_pipeline F30_BENCH_PACKAGE="$(abspath $(F30_CANDIDATE_PACKAGE))" F30_BENCH_MODE="$$f30_mode" F30_BENCH_VERIFY=0 F30_BENCH_WORK="$(abspath $(F30_PAIR_WORK))/$$f30_mode/after-$$f30_pair" || exit $$?; \
		done; \
	done

benchmark_f30_pipeline:
	@mkdir -p "$(abspath $(F30_BENCH_WORK))/tmp"
	@set -o pipefail; TMPDIR="$(abspath $(F30_BENCH_WORK))/tmp" SQLITE_TMPDIR="$(abspath $(F30_BENCH_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/benchmark_f30_pipeline.py \
		--firrtl "$(abspath $(F29_FULL_INPUT))" --manifest "$(abspath $(F29_FULL_MANIFEST))" \
		--output "$(abspath $(F30_BENCH_WORK))" --mode "$(F30_BENCH_MODE)" \
		$(if $(strip $(F30_BENCH_GSIM_REFERENCE)),--gsim-reference $(foreach f30_reference,$(F30_BENCH_GSIM_REFERENCE),"$(abspath $(f30_reference))"),) \
		$(if $(strip $(F30_BENCH_PACKAGE)),--package "$(abspath $(F30_BENCH_PACKAGE))",) \
		$(if $(strip $(F30_BENCH_IDENTITY)),--identity "$(abspath $(F30_BENCH_IDENTITY))",) \
		$(if $(filter 1,$(F30_BENCH_VERIFY)),--verify,) \
		$(if $(filter 1,$(F30_BENCH_PROFILE_FLATTEN)),--profile-flatten,) \
		$(if $(filter 1,$(F30_BENCH_RESOURCE_GUARD)),--resource-guard --resource-guard-rss-gib "$(F30_BENCH_RESOURCE_RSS_GIB)" --resource-guard-psi-percent "$(F30_BENCH_RESOURCE_PSI_PERCENT)" --resource-guard-psi-seconds "$(F30_BENCH_RESOURCE_PSI_SECONDS)" --resource-guard-interval-s "$(F30_BENCH_RESOURCE_INTERVAL_S)",) \
		$(if $(filter 1,$(F30_BENCH_PROFILE_SPLIT)),--profile-split,) > "$(abspath $(F30_BENCH_WORK))/run.log" 2>&1

F29_SPLIT_PROFILE_DIR ?= $(abspath $(F29_PASS_TRACE_WORK))/no-trace/profile
F29_SPLIT_PROFILE_TIME ?=
F29_SPLIT_PROFILE_REPORT ?= report
F29_SPLIT_PROFILE_ARGS ?=
.PHONY: report_f29_split_profile
report_f29_split_profile:
	@PERF_CONFIG=/dev/null PERF_BUILDID_DIR="$(F29_SPLIT_PROFILE_DIR)/build-id" XDG_CACHE_HOME="$(F29_SPLIT_PROFILE_DIR)/cache" \
		perf report --stdio --no-children --no-inline --percent-limit 0.3 \
		--symfs "$(F29_SPLIT_PROFILE_DIR)/symfs" -i "$(F29_SPLIT_PROFILE_DIR)/perf.data" \
		$(if $(strip $(F29_SPLIT_PROFILE_TIME)),--time "$(F29_SPLIT_PROFILE_TIME)",) \
		$(F29_SPLIT_PROFILE_ARGS) \
		> "$(F29_SPLIT_PROFILE_DIR)/$(F29_SPLIT_PROFILE_REPORT).txt" 2> "$(F29_SPLIT_PROFILE_DIR)/$(F29_SPLIT_PROFILE_REPORT).log"

.PHONY: test_f29_semantic_nodes test_f29_node_replay test_f29_gsim test_f29_pipeline capture_f29_semantic_tree compare_f29_semantic_tree
test_f29_semantic_nodes:
	@$(MAKE) --no-print-directory test_f28_semantic_tree F28_WORK="$(abspath $(F29_WORK))/native" F28_TEST_ARGS="$(F29_TEST_ARGS)"
	@$(MAKE) --no-print-directory test_f29_node_replay F29_NATIVE_TRACE_ARTIFACTS="$(abspath $(WOLVRIX_BUILD_DIR))/artifacts"

test_f29_node_replay:
	@mkdir -p "$(F29_WORK)/tests"
	@set -o pipefail; F29_WORK="$(abspath $(F29_WORK))" F29_NATIVE_TRACE_ARTIFACTS="$(F29_NATIVE_TRACE_ARTIFACTS)" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover -s scripts -p 'test_f29_semantic_nodes.py' -v 2>&1 | tee "$(F29_WORK)/tests/node-replay.log"

test_f29_gsim:
	@mkdir -p "$(F29_WORK)/tests"
	@set -o pipefail; CXXFLAGS="-I$(F29_GMP_ROOT)/usr/include/x86_64-linux-gnu" LIBRARY_PATH="$(F29_GMP_ROOT)/usr/lib/x86_64-linux-gnu" $(MAKE) -C reference/gsim test-node-evolution test-source-aggregate-inventory test-semantic-lineage test-expression-inventory BUILD_DIR="$(F29_GSIM_BUILD)" FIR_TEST_OUTPUT_DIR="$(abspath $(F29_WORK))/gsim-tests" PYTHON="$(if $(findstring /,$(PYTHON)),$(abspath $(PYTHON)),$(PYTHON))" -j4 2>&1 | tee "$(F29_WORK)/tests/gsim.log"

test_f29_pipeline: $(if $(filter 1,$(SKIP_PY_INSTALL)),,py_install)
	@mkdir -p "$(F29_WORK)/tests"
	@set -o pipefail; F29_WORK="$(abspath $(F29_WORK))" F29_GSIM_BINARY="$(abspath $(F29_GSIM_BINARY))" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover -s scripts -p 'test_f29_semantic_nodes.py' -v 2>&1 | tee "$(F29_WORK)/tests/pipeline.log"

capture_f29_semantic_tree:
	@$(MAKE) --no-print-directory capture_f28_semantic_tree F28_WORK="$(abspath $(F29_WORK))" F28_INPUT="$(abspath $(F29_INPUT))" F28_MANIFEST="$(F29_MANIFEST)" F28_GSIM_BINARY="$(F29_GSIM_BINARY)" F28_CAPTURE_ARGS="--through-split --trace-semantic-nodes --assign-trees $(F29_CAPTURE_ARGS)"

compare_f29_semantic_tree:
	@mkdir -p "$(F29_WORK)/comparison"
	@set -o pipefail; PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/compare_f28_semantic_tree.py --grh "$(abspath $(F29_WORK))/split-static-array.json" --gsim-dir "$(abspath $(F29_WORK))/gsim" --gsim-stage SplitArray --output "$(abspath $(F29_WORK))/comparison" $(F28_COMPARE_ARGS) 2>&1 | tee "$(F29_WORK)/comparison/run.log"

F21_WORK ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F21/continuous
F21_MANIFEST ?= $(F15_FIRRTL_PROFILE_MANIFEST)
F21_DCE_WORK ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F21/benchmark
F21_DCE_INPUT ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F20/remove-memory-bounds-bare/post-elim.json
F21_DCE_RUNS ?= 3
F21_DCE_CPU ?=
F21_DCE_BENCH_ARGS ?=
F21_ASAN_BUILD_DIR ?= $(WOLVRIX_DIR)/build/asan-f21
F21_GSIM_WORK ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F21/gsim-run1
F21_GSIM_FIRRTL ?= $(REPO_ROOT)/ptmp/xs/rtl/rtl/SimTop.fir
F21_GSIM_NATIVE_DIR ?= $(F21_GSIM_WORK)/native
F21_GSIM_BIN ?= $(F21_GSIM_NATIVE_DIR)/gsim/gsim
F21_GMP_ROOT ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F20/gmp-dev/root
F21_GSIM_FLAGS_EXTRA ?= --dump-json --dump-stats-json --sep-aggr=__DOT__ \
	--dump-stages=TopoSort,InferAllWidth,RemoveDeadNodes --stop-after-stage=RemoveDeadNodes \
	--dump-split-array-map=$(abspath $(F21_GSIM_WORK))/split-array-map.json
F21_COMPARE_WORK ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F21/compare
F21_GRH_BEFORE ?= $(F21_DCE_INPUT)
F21_GRH_AFTER ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F21/full-run1/post-dce.json
F21_GSIM_BEFORE ?= $(F21_GSIM_WORK)/build/default-xiangshan/model/SimTop_0TopoSort.json
F21_GSIM_AFTER ?= $(F21_GSIM_WORK)/build/default-xiangshan/model/SimTop_2RemoveDeadNodes.json
F21_GSIM_INIT ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F20/state-analysis/gsim-build/default-xiangshan/model/SimTop_0Init.json
F21_GSIM_INIT_GRAPH ?= $(F21_GSIM_INIT)
F21_GSIM_SPLIT_MAP ?= $(F21_GSIM_WORK)/split-array-map.json
F21_CANDIDATES ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F20/post-elim-gsim/post-elim-candidates.txt
F21_UNMATCHED ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F20/post-elim-gsim/post-elim-unmatched.txt
.PHONY: f21_grh_dce benchmark_f21_dce f21_dce_no_declared f21_gsim_build f21_gsim_collect f21_dce_compare test_f21_dce test_f21_dce_asan
f21_dce_no_declared:
	@$(MAKE) --no-print-directory benchmark_f21_dce \
		F21_DCE_WORK="$(REPO_ROOT)/ptmp/firrtl-ingest/F21/no-declared" \
		F21_DCE_RUNS=1 F21_DCE_BENCH_ARGS="--no-keep-declared-symbols --store-post-dce"

f21_grh_dce:
	@$(MAKE) --no-print-directory benchmark_f16_firrtl_prefix \
		F16_FIRRTL_WORK="$(abspath $(F21_WORK))" \
		F16_FIRRTL_MANIFEST="$(abspath $(F21_MANIFEST))" \
		F16_FIRRTL_BENCH_ARGS="--prefix-identity --f21-dce"

F21_SPLIT_WORK ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F21/split-static-array
.PHONY: benchmark_f21_split_dce
benchmark_f21_split_dce:
	@$(MAKE) --no-print-directory benchmark_f21_dce \
		F21_DCE_WORK="$(abspath $(F21_SPLIT_WORK))" \
		F21_DCE_INPUT="$(REPO_ROOT)/ptmp/firrtl-ingest/F21/continuous/post-elim.json" \
		F21_DCE_RUNS=1 F21_DCE_BENCH_ARGS="--split-static-array --store-post-dce --validate-semantic --sample-rss"

benchmark_f21_dce: $(if $(filter 1,$(SKIP_PY_INSTALL)),,py_install)
	@mkdir -p "$(abspath $(F21_DCE_WORK))"
	@set -o pipefail; $(PYTHON) scripts/benchmark_f21_dce.py \
		--input "$(abspath $(F21_DCE_INPUT))" --output "$(abspath $(F21_DCE_WORK))" \
		--runs "$(F21_DCE_RUNS)" $(if $(strip $(F21_DCE_CPU)),--cpu "$(F21_DCE_CPU)") \
		$(F21_DCE_BENCH_ARGS) 2>&1 | tee "$(abspath $(F21_DCE_WORK))/benchmark.log"

# F22 is measured from the ordinary GRH checkpoint after the caller's first
# explicit DCE.  The benchmark itself runs only ExprOpt then UsedBits, so its
# report proves that neither pass hides DCE and that no simplify stage is mixed
# into the timing.
F22_XS_WORK ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F22/xiangshan
F22_XS_INPUT ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F21/current-lowering/post-dce.json
F22_XS_RUNS ?= 1
F22_XS_CPU ?=
F22_XS_BENCH_ARGS ?=
.PHONY: benchmark_f22_xiangshan
benchmark_f22_xiangshan: $(if $(filter 1,$(SKIP_PY_INSTALL)),,py_install)
	@mkdir -p "$(abspath $(F22_XS_WORK))"
	@set -o pipefail; $(PYTHON) scripts/benchmark_f22_xiangshan.py \
		--input "$(abspath $(F22_XS_INPUT))" --output "$(abspath $(F22_XS_WORK))" \
		--runs "$(F22_XS_RUNS)" $(if $(strip $(F22_XS_CPU)),--cpu "$(F22_XS_CPU)") \
		$(F22_XS_BENCH_ARGS) 2>&1 | tee "$(abspath $(F22_XS_WORK))/benchmark.log"

f21_gsim_build:
	@env CXXFLAGS="-I$(abspath $(F21_GMP_ROOT))/usr/include/x86_64-linux-gnu" \
		LIBRARY_PATH="$(abspath $(F21_GMP_ROOT))/usr/lib/x86_64-linux-gnu" \
		$(MAKE) --no-print-directory -C "$(REPO_ROOT)/reference/gsim" build-gsim \
		BUILD_DIR="$(abspath $(F21_GSIM_NATIVE_DIR))"

f21_gsim_collect: f21_gsim_build
	@mkdir -p "$(abspath $(F21_GSIM_WORK))/build/default-xiangshan/model"
	@set -o pipefail; /usr/bin/time -v $(MAKE) --no-print-directory -C "$(REPO_ROOT)/reference/gsim" compile \
		dutName=default-xiangshan NAME=SimTop FIRRTL_FILE="$(abspath $(F21_GSIM_FIRRTL))" \
		BUILD_DIR="$(abspath $(F21_GSIM_WORK))/build" \
		WORK_DIR="$(abspath $(F21_GSIM_WORK))/build/default-xiangshan" \
		GEN_CPP_DIR="$(abspath $(F21_GSIM_WORK))/build/default-xiangshan/model" \
		GSIM_BIN="$(abspath $(F21_GSIM_BIN))" GSIM_OBJS= \
		GSIM_FLAGS_EXTRA="$(F21_GSIM_FLAGS_EXTRA)" 2>&1 | tee "$(abspath $(F21_GSIM_WORK))/driver.log"

F21_CANDIDATE_WORK ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F21/candidates
.PHONY: f21_dce_candidates f21_dce_compare f21_dce_matrix
f21_dce_candidates:
	@mkdir -p "$(abspath $(F21_CANDIDATE_WORK))"
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/grhsim_f21_node_candidates.py gsim \
		--input "$(abspath $(F21_GSIM_INIT_GRAPH))" --output "$(abspath $(F21_CANDIDATE_WORK))/gsim-probe.json" \
		--candidates "$(abspath $(F21_CANDIDATE_WORK))/all-candidates.txt"
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/grhsim_f21_node_candidates.py grh \
		--input "$(abspath $(F21_GRH_BEFORE))" --output "$(abspath $(F21_CANDIDATE_WORK))/grh-probe.json" \
		--candidates "$(abspath $(F21_CANDIDATE_WORK))/all-candidates.txt" \
		--unmatched "$(abspath $(F21_CANDIDATE_WORK))/unmatched.txt"
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/grhsim_f21_split_map.py \
		--init "$(abspath $(F21_GSIM_INIT_GRAPH))" --topo "$(abspath $(F21_GSIM_BEFORE))" \
		--candidates "$(abspath $(F21_CANDIDATE_WORK))/all-candidates.txt" \
		--unmatched "$(abspath $(F21_CANDIDATE_WORK))/unmatched.txt" \
		--out-dir "$(abspath $(F21_CANDIDATE_WORK))"

F21_DAG_CANDIDATES ?= $(F21_COMPARE_WORK)/common-survivors.txt
F21_DAG_UNMATCHED ?= $(F21_COMPARE_WORK)/empty-unmatched.txt
F21_DAG_OUT ?= $(F21_COMPARE_WORK)/dag
.PHONY: f21_dce_dag
f21_dce_compare: f21_dce_matrix
	@$(MAKE) --no-print-directory f21_dce_dag

f21_dce_dag:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/grhsim_f21_dce_compare.py \
		--gsim "$(abspath $(F21_GSIM_AFTER))" --grh "$(abspath $(F21_GRH_AFTER))" \
		--candidates "$(abspath $(F21_DAG_CANDIDATES))" \
		--unmatched "$(abspath $(F21_DAG_UNMATCHED))" \
		--out-dir "$(abspath $(F21_DAG_OUT))" \
		--gsim-original-init "$(abspath $(F21_GSIM_INIT))" --gsim-split-map "$(abspath $(F21_GSIM_SPLIT_MAP))"

f21_dce_matrix:
	@mkdir -p "$(abspath $(F21_COMPARE_WORK))"
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/compare_f21_dce_nodes.py \
		--grh-before "$(abspath $(F21_GRH_BEFORE))" --grh-after "$(abspath $(F21_GRH_AFTER))" \
		--gsim-before "$(abspath $(F21_GSIM_BEFORE))" --gsim-after "$(abspath $(F21_GSIM_AFTER))" \
		--candidates "$(abspath $(F21_CANDIDATES))" --unmatched "$(abspath $(F21_UNMATCHED))" \
		--gsim-original-init "$(abspath $(F21_GSIM_INIT))" --gsim-split-map "$(abspath $(F21_GSIM_SPLIT_MAP))" \
		--out-dir "$(abspath $(F21_COMPARE_WORK))"

.PHONY: f21_retained_analysis f21_trace_retained
f21_retained_analysis:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/analyze_f21_retained.py \
		--grh "$(abspath $(F21_GRH_AFTER))" --candidates "$(abspath $(F21_CANDIDATES))" \
		--unmatched "$(abspath $(F21_UNMATCHED))" \
		--grh-survivors "$(abspath $(F21_COMPARE_WORK))/grh-survivors.txt" \
		--gsim-survivors "$(abspath $(F21_COMPARE_WORK))/gsim-survivors.txt" \
		--out "$(abspath $(F21_COMPARE_WORK))/retained-associations.json"

F21_STATE_ELEMENT_OUT ?= $(F21_COMPARE_WORK)/state-element-report.json
F21_STATE_ELEMENT_BEFORE ?=
.PHONY: f21_state_element_analysis
f21_state_element_analysis:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/analyze_f21_state_elements.py \
		--grh "$(abspath $(F21_GRH_AFTER))" $(if $(strip $(F21_STATE_ELEMENT_BEFORE)),--grh-before "$(abspath $(F21_STATE_ELEMENT_BEFORE))") \
		--gsim-init "$(abspath $(F21_GSIM_INIT))" \
		--gsim-split-map "$(abspath $(F21_GSIM_SPLIT_MAP))" --gsim-after "$(abspath $(F21_GSIM_AFTER))" \
		--out "$(abspath $(F21_STATE_ELEMENT_OUT))"

F21_ARRAY_VALUE_OUT ?= $(F21_COMPARE_WORK)/array-values.json
F21_ARRAY_VALUE_LABEL ?= comparison
F21_ARRAY_VALUE_SPLIT_MAP ?= $(F21_GSIM_SPLIT_MAP)
.PHONY: f21_array_value_analysis
f21_array_value_analysis:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/analyze_f21_array_values.py \
		--grh "$(abspath $(F21_GRH_AFTER))" --gsim "$(abspath $(F21_GSIM_AFTER))" \
		$(if $(strip $(F21_ARRAY_VALUE_SPLIT_MAP)),--gsim-split-map "$(abspath $(F21_ARRAY_VALUE_SPLIT_MAP))") \
		--out "$(abspath $(F21_ARRAY_VALUE_OUT))" --label "$(F21_ARRAY_VALUE_LABEL)"

F21_TRACE_WORK ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F21/no-declared-compare
F21_TRACE_GRH ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F21/no-declared/post-dce.json
F21_TRACE_NAMES ?= $(F21_TRACE_WORK)/trace-names.txt
F21_TRACE_MAX_PATH ?= 80
F21_TRACE_OUT ?= $(F21_TRACE_WORK)/root-traces.json
F21_TRACE_ARGS ?=
f21_trace_retained:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/trace_f21_retained.py \
		--grh "$(abspath $(F21_TRACE_GRH))" --candidates "$(abspath $(F21_CANDIDATES))" \
		--unmatched "$(abspath $(F21_UNMATCHED))" --names "$(abspath $(F21_TRACE_NAMES))" \
		--out "$(abspath $(F21_TRACE_OUT))" --max-path "$(F21_TRACE_MAX_PATH)" $(F21_TRACE_ARGS)

F21_ROB_PATH_WORK ?= $(F21_COMPARE_WORK)/rob-edge-paths
F21_ROB_DAG_DIR ?= $(F21_COMPARE_WORK)/dag-all-survivors
F21_ROB_NAMES ?= $(F21_COMPARE_WORK)/post-dce-survivor-union.txt
F21_ROB_GRH_EDGES ?= $(F21_ROB_DAG_DIR)/grh-contracted-edges.u64
F21_ROB_GSIM_EDGES ?= $(F21_ROB_DAG_DIR)/gsim-contracted-edges.u64
F21_ROB_TARGET_MODULE ?= cpu$$l_soc$$core_with_l2$$core$$backend$$inner$$ctrlBlock$$rob
F21_ROB_PATH_ARGS ?= --max-depth 2
.PHONY: f21_rob_edge_paths
f21_rob_edge_paths:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/analyze_f21_rob_dag_paths.py \
		--names "$(abspath $(F21_ROB_NAMES))" \
		--grh-edges "$(abspath $(F21_ROB_GRH_EDGES))" \
		--gsim-edges "$(abspath $(F21_ROB_GSIM_EDGES))" \
		--target-module '$(F21_ROB_TARGET_MODULE)' --out-dir "$(abspath $(F21_ROB_PATH_WORK))" \
		$(F21_ROB_PATH_ARGS)

F21_ANCHOR_DIR ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F21/anchor-alignment
F21_ANCHOR_GRH_BEFORE ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F21/state-split-v13/post-split.json
F21_ANCHOR_GRH_AFTER ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F21/state-split-v13/post-dce.json
F21_ANCHOR_GSIM_BEFORE ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F21/gsim-run9/build/default-xiangshan/model/SimTop_0TopoSort.json
F21_ANCHOR_GSIM_AFTER ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F21/gsim-run9/build/default-xiangshan/model/SimTop_2RemoveDeadNodes.json
F21_ANCHOR_GSIM_INIT ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F20/state-analysis/gsim-build/default-xiangshan/model/SimTop_0Init.json
F21_ANCHOR_SPLIT_MAP ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F21/gsim-run9/split-array-map.json
F21_ANCHOR_STATE_FAMILY_REPORT ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F21/state-split-v13/compare/state-element-post-split-pre-dce.json
F21_ANCHOR_F20_STATS ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F20/state-analysis
.PHONY: f21_anchor_alignment
f21_anchor_alignment:
	@mkdir -p "$(abspath $(F21_ANCHOR_DIR))"
	@set -o pipefail; /usr/bin/time -v env PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/analyze_f21_anchor_alignment.py \
		--grh-before "$(abspath $(F21_ANCHOR_GRH_BEFORE))" \
		--grh-after "$(abspath $(F21_ANCHOR_GRH_AFTER))" \
		--gsim-before "$(abspath $(F21_ANCHOR_GSIM_BEFORE))" \
		--gsim-after "$(abspath $(F21_ANCHOR_GSIM_AFTER))" \
		--gsim-init "$(abspath $(F21_ANCHOR_GSIM_INIT))" \
		--gsim-split-map "$(abspath $(F21_ANCHOR_SPLIT_MAP))" \
		--state-family-report "$(abspath $(F21_ANCHOR_STATE_FAMILY_REPORT))" \
		--f20-stats-dir "$(abspath $(F21_ANCHOR_F20_STATS))" \
		--out-dir "$(abspath $(F21_ANCHOR_DIR))" \
		2>&1 | tee "$(abspath $(F21_ANCHOR_DIR))/analysis.log"
	@jq -e '(.closure.grh_total_equals_bucket_sum == true) and (.closure.gsim_total_equals_bucket_sum == true) and (.closure.physical_grh_kregister_closed == true) and (.closure.physical_gsim_regsrc_closed == true) and (.closure.grh_extra_total_equals_verdict_sum == true) and (.closure.state_families == 4832) and (.closure.state_members == 58255) and (.inventory.grh.total == .inventory.grh.category_sum) and (.inventory.gsim.total == .inventory.gsim.category_sum) and (.inventory.physical.grh.kRegister == .inventory.physical.grh.category_sum) and (.inventory.physical.gsim.reg_src == .inventory.physical.gsim.reg_src_category_sum) and ((.mapping.bucket_counts | map(.grh) | add) == .inventory.grh.total) and ((.mapping.bucket_counts | map(.gsim) | add) == .inventory.gsim.total)' "$(abspath $(F21_ANCHOR_DIR))/summary.json" >/dev/null

F21_ANCHOR_REACHABILITY_VISIT_BUDGET ?= 2000000
.PHONY: f21_anchor_reachability
f21_anchor_reachability:
	@test -f "$(abspath $(F21_ANCHOR_DIR))/grh-extra-justification.tsv" -a -f "$(abspath $(F21_ANCHOR_DIR))/grh-extra-trace.json" -a -f "$(abspath $(F21_ANCHOR_DIR))/summary.json"
	@mkdir -p "$(abspath $(F21_ANCHOR_DIR))/scratch"
	@set -o pipefail; /usr/bin/time -v env PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/analyze_f21_gsim_reachability.py \
		--gsim-before "$(abspath $(F21_ANCHOR_GSIM_BEFORE))" \
		--ledger "$(abspath $(F21_ANCHOR_DIR))/grh-extra-justification.tsv" \
		--trace "$(abspath $(F21_ANCHOR_DIR))/grh-extra-trace.json" \
		--summary "$(abspath $(F21_ANCHOR_DIR))/summary.json" \
		--firrtl "$(abspath $(REPO_ROOT)/ptmp/xs/rtl/rtl/SimTop.fir)" \
		--out-dir "$(abspath $(F21_ANCHOR_DIR))" \
		--visit-budget "$(F21_ANCHOR_REACHABILITY_VISIT_BUDGET)" \
		2>&1 | tee "$(abspath $(F21_ANCHOR_DIR))/reachability.log"
	@jq -e '(.closure.grh_extra_total_equals_verdict_sum == true) and ((.closure.grh_extra_total) == (.closure.grh_extra_legitimate + .closure.grh_extra_optimization_gap + .closure.grh_extra_unresolved))' "$(abspath $(F21_ANCHOR_DIR))/summary.json" >/dev/null

.PHONY: test_f21_dce_tools
test_f21_dce_tools:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover -s scripts -p test_f21_dce_tools.py

test_f21_dce: test_transform_dead_code_elim test_transform_split_static_array test_grh_semantic_tree test_f19_semantic_json \
	test_transform_comb_loop_elim test_transform_simplify test_grhsim_flow test_xs_firrtl_workflow test_f21_dce_tools

test_f21_dce_asan:
	mkdir -p $(WOLVRIX_TEST_TMP) $(WOLVRIX_TEST_CCACHE)
	TMPDIR=$(WOLVRIX_TEST_TMP) CCACHE_DIR=$(WOLVRIX_TEST_CCACHE) $(CMAKE) -S $(WOLVRIX_DIR) -B $(F21_ASAN_BUILD_DIR) \
		-DCMAKE_BUILD_TYPE=Debug -DCMAKE_C_FLAGS="$(F19_ASAN_FLAGS)" -DCMAKE_CXX_FLAGS="$(F19_ASAN_FLAGS)" \
		-DCMAKE_EXE_LINKER_FLAGS="-fsanitize=address" -DCMAKE_SHARED_LINKER_FLAGS="-fsanitize=address"
	TMPDIR=$(WOLVRIX_TEST_TMP) CCACHE_DIR=$(WOLVRIX_TEST_CCACHE) $(CMAKE) --build $(F21_ASAN_BUILD_DIR) \
		--target transform-dead-code-elim transform-split-static-array store-semantic-tree-json grh-semantic-tree firrtl-semantic-tree -j 4
	ASAN_OPTIONS=detect_leaks=1 TMPDIR=$(WOLVRIX_TEST_TMP) CCACHE_DIR=$(WOLVRIX_TEST_CCACHE) \
		ctest --test-dir $(F21_ASAN_BUILD_DIR) \
		-R '^(transform-dead-code-elim|transform-split-static-array|store-semantic-tree-json|grh-semantic-tree|firrtl-semantic-tree)$$' --output-on-failure

.PHONY: test_ingest_driver
test_ingest_driver: build
	mkdir -p $(WOLVRIX_TEST_TMP) $(WOLVRIX_TEST_CCACHE)
	TMPDIR=$(WOLVRIX_TEST_TMP) CCACHE_DIR=$(WOLVRIX_TEST_CCACHE) $(CMAKE) --build $(WOLVRIX_BUILD_DIR) --target ingest-driver -j 4
	TMPDIR=$(WOLVRIX_TEST_TMP) CCACHE_DIR=$(WOLVRIX_TEST_CCACHE) ctest --test-dir $(WOLVRIX_BUILD_DIR) -R '^ingest-driver$$' --output-on-failure

.PHONY: test_ingest_session
INGEST_SESSION_TEST_WORK ?= $(CURDIR)/ptmp/firrtl-ingest/F01/session
test_ingest_session: $(if $(filter 1,$(SKIP_PY_INSTALL)),,py_install)
	PYTHONDONTWRITEBYTECODE=1 INGEST_SESSION_TEST_WORK="$(INGEST_SESSION_TEST_WORK)" $(PYTHON) -m unittest discover -s scripts -p test_ingest_session.py

INGEST_MIXED_TEST_WORK ?= $(CURDIR)/ptmp/firrtl-ingest/F07
.PHONY: generate_ingest_mixed test_ingest_mixed test_ingest_python
generate_ingest_mixed:
	mkdir -p "$(INGEST_MIXED_TEST_WORK)/tmp" "$(INGEST_MIXED_TEST_WORK)/ccache"
	TMPDIR="$(INGEST_MIXED_TEST_WORK)/tmp" CCACHE_DIR="$(INGEST_MIXED_TEST_WORK)/ccache" $(CMAKE) -S $(WOLVRIX_DIR) -B $(WOLVRIX_BUILD_DIR)
	TMPDIR="$(INGEST_MIXED_TEST_WORK)/tmp" CCACHE_DIR="$(INGEST_MIXED_TEST_WORK)/ccache" $(CMAKE) --build $(WOLVRIX_BUILD_DIR) --target ingest-mixed -j 4
	TMPDIR="$(INGEST_MIXED_TEST_WORK)/tmp" CCACHE_DIR="$(INGEST_MIXED_TEST_WORK)/ccache" ctest --test-dir $(WOLVRIX_BUILD_DIR) -R '^ingest-mixed$$' --output-on-failure
test_ingest_mixed: generate_ingest_mixed
	TMPDIR="$(INGEST_MIXED_TEST_WORK)/tmp" $(MAKE) -C $(WOLVRIX_BUILD_DIR)/artifacts/ingest-mixed -f run.mk run
test_ingest_python: $(if $(filter 1,$(SKIP_PY_INSTALL)),,py_install)
	PYTHONDONTWRITEBYTECODE=1 INGEST_MIXED_TEST_WORK="$(INGEST_MIXED_TEST_WORK)/python" $(PYTHON) -m unittest discover -s scripts -p 'test_ingest*.py'

INGEST_INDEX_TEST_WORK ?= $(CURDIR)/ptmp/firrtl-ingest/F10/ingest-indexes
.PHONY: build_ingest_indexes test_ingest_indexes benchmark_ingest_indexes
build_ingest_indexes:
	mkdir -p "$(INGEST_INDEX_TEST_WORK)/tmp" "$(INGEST_INDEX_TEST_WORK)/ccache"
	TMPDIR="$(INGEST_INDEX_TEST_WORK)/tmp" CCACHE_DIR="$(INGEST_INDEX_TEST_WORK)/ccache" $(CMAKE) -S $(WOLVRIX_DIR) -B $(WOLVRIX_BUILD_DIR)
	TMPDIR="$(INGEST_INDEX_TEST_WORK)/tmp" CCACHE_DIR="$(INGEST_INDEX_TEST_WORK)/ccache" $(CMAKE) --build $(WOLVRIX_BUILD_DIR) --target ingest-indexes -j 4
test_ingest_indexes: build_ingest_indexes
	TMPDIR="$(INGEST_INDEX_TEST_WORK)/tmp" ctest --test-dir $(WOLVRIX_BUILD_DIR) -R '^ingest-indexes$$' --output-on-failure
benchmark_ingest_indexes: build_ingest_indexes
	TMPDIR="$(INGEST_INDEX_TEST_WORK)/tmp" $(WOLVRIX_BUILD_DIR)/bin/ingest-indexes --benchmark

FIRRTL_NODE_TEST_WORK ?= $(CURDIR)/ptmp/firrtl-ingest/F02
.PHONY: test_firrtl_node_attributes test_firrtl_semantic_tree
test_firrtl_node_attributes test_firrtl_semantic_tree:
	mkdir -p "$(FIRRTL_NODE_TEST_WORK)/tmp" "$(FIRRTL_NODE_TEST_WORK)/ccache"
	TMPDIR="$(FIRRTL_NODE_TEST_WORK)/tmp" CCACHE_DIR="$(FIRRTL_NODE_TEST_WORK)/ccache" $(CMAKE) -S $(WOLVRIX_DIR) -B $(WOLVRIX_BUILD_DIR)
	TMPDIR="$(FIRRTL_NODE_TEST_WORK)/tmp" CCACHE_DIR="$(FIRRTL_NODE_TEST_WORK)/ccache" $(CMAKE) --build $(WOLVRIX_BUILD_DIR) --target $(subst _,-,$(patsubst test_%,%,$@)) -j 4
	TMPDIR="$(FIRRTL_NODE_TEST_WORK)/tmp" CCACHE_DIR="$(FIRRTL_NODE_TEST_WORK)/ccache" ctest --test-dir $(WOLVRIX_BUILD_DIR) -R '^$(subst _,-,$(patsubst test_%,%,$@))$$' --output-on-failure

FIRRTL_PARSER_TEST_WORK ?= $(CURDIR)/ptmp/firrtl-ingest/F03
FIRRTL_F09_TEST_WORK ?= $(CURDIR)/ptmp/firrtl-ingest/F09
.PHONY: test_grhsim_firrtl_nodes
test_grhsim_firrtl_nodes:
	mkdir -p "$(FIRRTL_F09_TEST_WORK)/tmp" "$(FIRRTL_F09_TEST_WORK)/ccache"
	TMPDIR="$(FIRRTL_F09_TEST_WORK)/tmp" CCACHE_DIR="$(FIRRTL_F09_TEST_WORK)/ccache" $(CMAKE) -S $(WOLVRIX_DIR) -B $(WOLVRIX_BUILD_DIR)
	TMPDIR="$(FIRRTL_F09_TEST_WORK)/tmp" CCACHE_DIR="$(FIRRTL_F09_TEST_WORK)/ccache" $(CMAKE) --build $(WOLVRIX_BUILD_DIR) --target grhsim-firrtl-nodes -j 4
	TMPDIR="$(FIRRTL_F09_TEST_WORK)/tmp" CCACHE_DIR="$(FIRRTL_F09_TEST_WORK)/ccache" ctest --test-dir $(WOLVRIX_BUILD_DIR) -R '^grhsim-firrtl-nodes$$' --output-on-failure
.PHONY: test_firrtl_parser
test_firrtl_parser:
	mkdir -p "$(FIRRTL_PARSER_TEST_WORK)/tmp" "$(FIRRTL_PARSER_TEST_WORK)/ccache"
	TMPDIR="$(FIRRTL_PARSER_TEST_WORK)/tmp" CCACHE_DIR="$(FIRRTL_PARSER_TEST_WORK)/ccache" $(CMAKE) -S $(WOLVRIX_DIR) -B $(WOLVRIX_BUILD_DIR)
	TMPDIR="$(FIRRTL_PARSER_TEST_WORK)/tmp" CCACHE_DIR="$(FIRRTL_PARSER_TEST_WORK)/ccache" $(CMAKE) --build $(WOLVRIX_BUILD_DIR) --target firrtl-parser -j 4
	TMPDIR="$(FIRRTL_PARSER_TEST_WORK)/tmp" CCACHE_DIR="$(FIRRTL_PARSER_TEST_WORK)/ccache" ctest --test-dir $(WOLVRIX_BUILD_DIR) -R '^firrtl-parser$$' --output-on-failure

FIRRTL_COMB_TEST_WORK ?= $(CURDIR)/ptmp/firrtl-ingest/F04
.PHONY: generate_firrtl_comb test_firrtl_comb test_firrtl_aggregate test_firrtl_widths
generate_firrtl_comb test_firrtl_aggregate test_firrtl_widths:
	mkdir -p "$(FIRRTL_COMB_TEST_WORK)/tmp" "$(FIRRTL_COMB_TEST_WORK)/ccache"
	TMPDIR="$(FIRRTL_COMB_TEST_WORK)/tmp" CCACHE_DIR="$(FIRRTL_COMB_TEST_WORK)/ccache" $(CMAKE) -S $(WOLVRIX_DIR) -B $(WOLVRIX_BUILD_DIR)
	TMPDIR="$(FIRRTL_COMB_TEST_WORK)/tmp" CCACHE_DIR="$(FIRRTL_COMB_TEST_WORK)/ccache" $(CMAKE) --build $(WOLVRIX_BUILD_DIR) --target $(if $(filter generate_firrtl_comb,$@),firrtl-comb,$(subst _,-,$(patsubst test_%,%,$@))) -j 4
	TMPDIR="$(FIRRTL_COMB_TEST_WORK)/tmp" CCACHE_DIR="$(FIRRTL_COMB_TEST_WORK)/ccache" ctest --test-dir $(WOLVRIX_BUILD_DIR) -R '^$(if $(filter generate_firrtl_comb,$@),firrtl-comb,$(subst _,-,$(patsubst test_%,%,$@)))$$' --output-on-failure
test_firrtl_comb: generate_firrtl_comb
	TMPDIR="$(FIRRTL_COMB_TEST_WORK)/tmp" $(MAKE) -C $(WOLVRIX_BUILD_DIR)/artifacts/firrtl-comb -f run.mk run

FIRRTL_STATE_TEST_WORK ?= $(CURDIR)/ptmp/firrtl-ingest/F05
.PHONY: generate_firrtl_state test_firrtl_state
generate_firrtl_state:
	mkdir -p "$(FIRRTL_STATE_TEST_WORK)/tmp" "$(FIRRTL_STATE_TEST_WORK)/ccache"
	TMPDIR="$(FIRRTL_STATE_TEST_WORK)/tmp" CCACHE_DIR="$(FIRRTL_STATE_TEST_WORK)/ccache" $(CMAKE) -S $(WOLVRIX_DIR) -B $(WOLVRIX_BUILD_DIR)
	TMPDIR="$(FIRRTL_STATE_TEST_WORK)/tmp" CCACHE_DIR="$(FIRRTL_STATE_TEST_WORK)/ccache" $(CMAKE) --build $(WOLVRIX_BUILD_DIR) --target firrtl-state -j 4
	TMPDIR="$(FIRRTL_STATE_TEST_WORK)/tmp" CCACHE_DIR="$(FIRRTL_STATE_TEST_WORK)/ccache" ctest --test-dir $(WOLVRIX_BUILD_DIR) -R '^firrtl-state$$' --output-on-failure
test_firrtl_state: generate_firrtl_state
	TMPDIR="$(FIRRTL_STATE_TEST_WORK)/tmp" $(MAKE) -C $(WOLVRIX_BUILD_DIR)/artifacts/firrtl-state -f run.mk run

FIRRTL_F06_TEST_WORK ?= $(CURDIR)/ptmp/firrtl-ingest/F06
.PHONY: generate_firrtl_memory test_firrtl_memory
generate_firrtl_memory:
	mkdir -p "$(FIRRTL_F06_TEST_WORK)/tmp" "$(FIRRTL_F06_TEST_WORK)/ccache"
	TMPDIR="$(FIRRTL_F06_TEST_WORK)/tmp" CCACHE_DIR="$(FIRRTL_F06_TEST_WORK)/ccache" $(CMAKE) -S $(WOLVRIX_DIR) -B $(WOLVRIX_BUILD_DIR)
	TMPDIR="$(FIRRTL_F06_TEST_WORK)/tmp" CCACHE_DIR="$(FIRRTL_F06_TEST_WORK)/ccache" $(CMAKE) --build $(WOLVRIX_BUILD_DIR) --target firrtl-memory -j 4
	TMPDIR="$(FIRRTL_F06_TEST_WORK)/tmp" CCACHE_DIR="$(FIRRTL_F06_TEST_WORK)/ccache" ctest --test-dir $(WOLVRIX_BUILD_DIR) -R '^firrtl-memory$$' --output-on-failure
test_firrtl_memory: generate_firrtl_memory
	TMPDIR="$(FIRRTL_F06_TEST_WORK)/tmp" $(MAKE) -C $(WOLVRIX_BUILD_DIR)/artifacts/firrtl-memory -f run.mk run

.PHONY: generate_firrtl_effects test_firrtl_effects
generate_firrtl_effects:
	mkdir -p "$(FIRRTL_F06_TEST_WORK)/tmp" "$(FIRRTL_F06_TEST_WORK)/ccache"
	TMPDIR="$(FIRRTL_F06_TEST_WORK)/tmp" CCACHE_DIR="$(FIRRTL_F06_TEST_WORK)/ccache" $(CMAKE) -S $(WOLVRIX_DIR) -B $(WOLVRIX_BUILD_DIR)
	TMPDIR="$(FIRRTL_F06_TEST_WORK)/tmp" CCACHE_DIR="$(FIRRTL_F06_TEST_WORK)/ccache" $(CMAKE) --build $(WOLVRIX_BUILD_DIR) --target firrtl-effects -j 4
	TMPDIR="$(FIRRTL_F06_TEST_WORK)/tmp" CCACHE_DIR="$(FIRRTL_F06_TEST_WORK)/ccache" ctest --test-dir $(WOLVRIX_BUILD_DIR) -R '^firrtl-effects$$' --output-on-failure
test_firrtl_effects: generate_firrtl_effects
	TMPDIR="$(FIRRTL_F06_TEST_WORK)/tmp" $(MAKE) -C $(WOLVRIX_BUILD_DIR)/artifacts/firrtl-effects -f run.mk run

FIRRTL_INPUT ?= $(CURDIR)/ptmp/xs/rtl/rtl/SimTop.fir
FIRRTL_NODE_MODULE ?= RenameTable
.PHONY: inspect_firrtl_node_retention
FIRRTL_PARTITION_MAX_NODES ?= 35
.PHONY: inspect_firrtl_partitions
inspect_firrtl_partitions:
	mkdir -p "$(FIRRTL_F09_TEST_WORK)/tmp" "$(FIRRTL_F09_TEST_WORK)/ccache"
	TMPDIR="$(FIRRTL_F09_TEST_WORK)/tmp" CCACHE_DIR="$(FIRRTL_F09_TEST_WORK)/ccache" $(CMAKE) -S $(WOLVRIX_DIR) -B $(WOLVRIX_BUILD_DIR)
	TMPDIR="$(FIRRTL_F09_TEST_WORK)/tmp" CCACHE_DIR="$(FIRRTL_F09_TEST_WORK)/ccache" $(CMAKE) --build $(WOLVRIX_BUILD_DIR) --target inspect-firrtl-nodes -j 4
	sha256sum "$(FIRRTL_INPUT)"
	TMPDIR="$(FIRRTL_F09_TEST_WORK)/tmp" /usr/bin/time -v $(WOLVRIX_BUILD_DIR)/bin/inspect-firrtl-nodes "$(FIRRTL_INPUT)" "$(FIRRTL_NODE_MODULE)" "$(FIRRTL_F09_TEST_WORK)/$(FIRRTL_NODE_MODULE)-n$(FIRRTL_PARTITION_MAX_NODES).txt" "$(FIRRTL_PARTITION_MAX_NODES)"
inspect_firrtl_node_retention:
	mkdir -p "$(FIRRTL_F09_TEST_WORK)/tmp" "$(FIRRTL_F09_TEST_WORK)/ccache"
	TMPDIR="$(FIRRTL_F09_TEST_WORK)/tmp" CCACHE_DIR="$(FIRRTL_F09_TEST_WORK)/ccache" $(CMAKE) -S $(WOLVRIX_DIR) -B $(WOLVRIX_BUILD_DIR)
	TMPDIR="$(FIRRTL_F09_TEST_WORK)/tmp" CCACHE_DIR="$(FIRRTL_F09_TEST_WORK)/ccache" $(CMAKE) --build $(WOLVRIX_BUILD_DIR) --target inspect-firrtl-nodes -j 4
	sha256sum "$(FIRRTL_INPUT)"
	TMPDIR="$(FIRRTL_F09_TEST_WORK)/tmp" /usr/bin/time -v $(WOLVRIX_BUILD_DIR)/bin/inspect-firrtl-nodes "$(FIRRTL_INPUT)" "$(FIRRTL_NODE_MODULE)" "$(FIRRTL_F09_TEST_WORK)/$(FIRRTL_NODE_MODULE)-retention.txt"
.PHONY: generate_firrtl_target test_firrtl_target
generate_firrtl_target:
	mkdir -p "$(FIRRTL_F06_TEST_WORK)/tmp" "$(FIRRTL_F06_TEST_WORK)/ccache"
	TMPDIR="$(FIRRTL_F06_TEST_WORK)/tmp" CCACHE_DIR="$(FIRRTL_F06_TEST_WORK)/ccache" $(CMAKE) -S $(WOLVRIX_DIR) -B $(WOLVRIX_BUILD_DIR)
	TMPDIR="$(FIRRTL_F06_TEST_WORK)/tmp" CCACHE_DIR="$(FIRRTL_F06_TEST_WORK)/ccache" $(CMAKE) --build $(WOLVRIX_BUILD_DIR) --target firrtl-target -j 4
	TMPDIR="$(FIRRTL_F06_TEST_WORK)/tmp" $(WOLVRIX_BUILD_DIR)/bin/firrtl-target "$(FIRRTL_INPUT)"
test_firrtl_target: generate_firrtl_target
	TMPDIR="$(FIRRTL_F06_TEST_WORK)/tmp" $(MAKE) -C $(WOLVRIX_BUILD_DIR)/artifacts/firrtl-target -f run.mk run
FIRRTL_INSPECT_FLAGS ?=
.PHONY: inspect_firrtl_inputs
inspect_firrtl_inputs:
	mkdir -p "$(FIRRTL_PARSER_TEST_WORK)/tmp" "$(FIRRTL_PARSER_TEST_WORK)/ccache"
	TMPDIR="$(FIRRTL_PARSER_TEST_WORK)/tmp" CCACHE_DIR="$(FIRRTL_PARSER_TEST_WORK)/ccache" $(CMAKE) -S $(WOLVRIX_DIR) -B $(WOLVRIX_BUILD_DIR)
	TMPDIR="$(FIRRTL_PARSER_TEST_WORK)/tmp" CCACHE_DIR="$(FIRRTL_PARSER_TEST_WORK)/ccache" $(CMAKE) --build $(WOLVRIX_BUILD_DIR) --target inspect-firrtl -j 4
	sha256sum "$(FIRRTL_INPUT)"
	/usr/bin/time -v $(WOLVRIX_BUILD_DIR)/bin/inspect-firrtl $(FIRRTL_INSPECT_FLAGS) "$(FIRRTL_INPUT)"

FIRRTL_INPUT_MANIFEST ?= $(CURDIR)/pdocs/firrtl-ingest/inputs.json
FIRRTL_INPUT_SV_FILELIST ?= $(dir $(FIRRTL_INPUT))filelist.f
FIRRTL_INPUT_GENERATION_LOG ?= $(CURDIR)/ptmp/xs/rtl/time.log
FIRRTL_INPUT_SPEC ?= $(FIRRTL_PARSER_TEST_WORK)/reference/spec-v6.md
.PHONY: build_firrtl_inspector freeze_firrtl_inputs verify_firrtl_inputs test_firrtl_parser_inputs
build_firrtl_inspector: test_firrtl_parser
	TMPDIR="$(FIRRTL_PARSER_TEST_WORK)/tmp" CCACHE_DIR="$(FIRRTL_PARSER_TEST_WORK)/ccache" $(CMAKE) --build $(WOLVRIX_BUILD_DIR) --target inspect-firrtl -j 4
freeze_firrtl_inputs verify_firrtl_inputs test_firrtl_parser_inputs: build_firrtl_inspector
freeze_firrtl_inputs verify_firrtl_inputs:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/firrtl_parser_inputs.py $(if $(filter freeze_firrtl_inputs,$@),capture,verify) \
		--root "$(CURDIR)" --firrtl "$(FIRRTL_INPUT)" --sv-filelist "$(FIRRTL_INPUT_SV_FILELIST)" \
		--generation-log "$(FIRRTL_INPUT_GENERATION_LOG)" --spec "$(FIRRTL_INPUT_SPEC)" \
		--inspector "$(WOLVRIX_BUILD_DIR)/bin/inspect-firrtl" --manifest "$(FIRRTL_INPUT_MANIFEST)" \
		--work-dir "$(FIRRTL_PARSER_TEST_WORK)/input-$(if $(filter freeze_firrtl_inputs,$@),capture,verify)"
test_firrtl_parser_inputs:
	PYTHONDONTWRITEBYTECODE=1 FIRRTL_INPUT_TEST_WORK="$(FIRRTL_PARSER_TEST_WORK)/input-gate-tests" FIRRTL_INSPECTOR="$(WOLVRIX_BUILD_DIR)/bin/inspect-firrtl" $(PYTHON) -m unittest discover -s scripts -p test_firrtl_parser_inputs.py

.PHONY: test_remove_grhsim_ir_foundation
test_remove_grhsim_ir_foundation:
	mkdir -p $(CURDIR)/ptmp/remove-grhsim-ir/build-tmp $(CURDIR)/ptmp/remove-grhsim-ir/ccache
	TMPDIR=$(CURDIR)/ptmp/remove-grhsim-ir/build-tmp CCACHE_DIR=$(CURDIR)/ptmp/remove-grhsim-ir/ccache $(CMAKE) -S $(WOLVRIX_DIR) -B $(WOLVRIX_BUILD_DIR)
	TMPDIR=$(CURDIR)/ptmp/remove-grhsim-ir/build-tmp CCACHE_DIR=$(CURDIR)/ptmp/remove-grhsim-ir/ccache $(CMAKE) --build $(WOLVRIX_BUILD_DIR) --target grh-sim-foundation-tests grhsim-dialect-tests -j 4
	TMPDIR=$(CURDIR)/ptmp/remove-grhsim-ir/build-tmp CCACHE_DIR=$(CURDIR)/ptmp/remove-grhsim-ir/ccache ctest --test-dir $(WOLVRIX_BUILD_DIR) -R '^(grh-sim-foundation-tests|grhsim-dialect-tests)$$' --output-on-failure

.PHONY: test_grh_to_grhsim
test_grh_to_grhsim:
	mkdir -p $(CURDIR)/ptmp/remove-grhsim-ir/build-tmp $(CURDIR)/ptmp/remove-grhsim-ir/ccache
	TMPDIR=$(CURDIR)/ptmp/remove-grhsim-ir/build-tmp CCACHE_DIR=$(CURDIR)/ptmp/remove-grhsim-ir/ccache $(CMAKE) -S $(WOLVRIX_DIR) -B $(WOLVRIX_BUILD_DIR)
	TMPDIR=$(CURDIR)/ptmp/remove-grhsim-ir/build-tmp CCACHE_DIR=$(CURDIR)/ptmp/remove-grhsim-ir/ccache $(CMAKE) --build $(WOLVRIX_BUILD_DIR) --target grh-to-grhsim-tests grh-sim-foundation-tests grhsim-dialect-tests -j 4
	TMPDIR=$(CURDIR)/ptmp/remove-grhsim-ir/build-tmp CCACHE_DIR=$(CURDIR)/ptmp/remove-grhsim-ir/ccache ctest --test-dir $(WOLVRIX_BUILD_DIR) -R '^(grh-to-grhsim-tests|grh-sim-foundation-tests|grhsim-dialect-tests)$$' --output-on-failure

.PHONY: test_grh_type_boundaries
test_grh_type_boundaries:
	mkdir -p $(CURDIR)/ptmp/remove-grhsim-ir/build-tmp $(CURDIR)/ptmp/remove-grhsim-ir/ccache
	TMPDIR=$(CURDIR)/ptmp/remove-grhsim-ir/build-tmp CCACHE_DIR=$(CURDIR)/ptmp/remove-grhsim-ir/ccache $(CMAKE) --build $(WOLVRIX_BUILD_DIR) --target grh-sim-foundation-tests transform-hier-flatten transform-instance-inline -j 4
	TMPDIR=$(CURDIR)/ptmp/remove-grhsim-ir/build-tmp CCACHE_DIR=$(CURDIR)/ptmp/remove-grhsim-ir/ccache ctest --test-dir $(WOLVRIX_BUILD_DIR) -R '^(grh-sim-foundation-tests|transform-hier-flatten|transform-instance-inline)$$' --output-on-failure

.PHONY: test_grhsim_transforms
test_grhsim_transforms:
	mkdir -p $(CURDIR)/ptmp/remove-grhsim-ir/build-tmp $(CURDIR)/ptmp/remove-grhsim-ir/ccache
	TMPDIR=$(CURDIR)/ptmp/remove-grhsim-ir/build-tmp CCACHE_DIR=$(CURDIR)/ptmp/remove-grhsim-ir/ccache $(CMAKE) -S $(WOLVRIX_DIR) -B $(WOLVRIX_BUILD_DIR)
	TMPDIR=$(CURDIR)/ptmp/remove-grhsim-ir/build-tmp CCACHE_DIR=$(CURDIR)/ptmp/remove-grhsim-ir/ccache $(CMAKE) --build $(WOLVRIX_BUILD_DIR) --target grhsim-transform-tests grh-to-grhsim-tests grh-sim-foundation-tests grhsim-dialect-tests -j 4
	TMPDIR=$(CURDIR)/ptmp/remove-grhsim-ir/build-tmp CCACHE_DIR=$(CURDIR)/ptmp/remove-grhsim-ir/ccache ctest --test-dir $(WOLVRIX_BUILD_DIR) -R '^(grhsim-transform-tests|grh-to-grhsim-tests|grh-sim-foundation-tests|grhsim-dialect-tests)$$' --output-on-failure

FIRRTL_INGEST_COMPARE_BASELINE ?= $(FIRRTL_INGEST_BENCH_WORK)
FIRRTL_INGEST_COMPARE_CANDIDATE ?= $(FIRRTL_INGEST_BENCH_WORK)
FIRRTL_INGEST_COMPARE_OUTPUT ?= $(FIRRTL_INGEST_BENCH_WORK)/comparison.json
FIRRTL_INGEST_COMPARE_ARGS ?=
.PHONY: compare_xs_firrtl_ingest
compare_xs_firrtl_ingest:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/compare_xs_firrtl_ingest.py \
		--baseline "$(FIRRTL_INGEST_COMPARE_BASELINE)" \
		--candidate "$(FIRRTL_INGEST_COMPARE_CANDIDATE)" \
		--output "$(FIRRTL_INGEST_COMPARE_OUTPUT)" $(FIRRTL_INGEST_COMPARE_ARGS)

.PHONY: benchmark_xs_firrtl_ingest
benchmark_xs_firrtl_ingest: xs_firrtl_inputs $(if $(filter 1,$(SKIP_PY_INSTALL)),,py_install)
	@mkdir -p "$(abspath $(FIRRTL_INGEST_BENCH_WORK))"
	@set -o pipefail; $(PYTHON) scripts/benchmark_xs_firrtl_ingest.py \
		--manifest "$(abspath $(XS_FIRRTL_MANIFEST))" \
		--output "$(abspath $(FIRRTL_INGEST_BENCH_WORK))" \
		$(FIRRTL_INGEST_BENCH_ARGS) 2>&1 | tee "$(abspath $(FIRRTL_INGEST_BENCH_WORK))/benchmark.log"

# F15 uses already-frozen manifests so the benchmark cannot regenerate or
# overwrite the input description between thread-count runs.
F15_FIRRTL_MANIFEST ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F15/manifests/threads-1.json
F15_FIRRTL_BENCH_WORK ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F15/threads-1
F15_FIRRTL_BENCH_ARGS ?= --store-identity
.PHONY: prepare_f15_firrtl_manifests
F15_FIRRTL_MANIFEST_DIR ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F15/manifests
F15_FIRRTL_INPUT ?= $(REPO_ROOT)/ptmp/xs/rtl/rtl/SimTop.fir
F15_FIRRTL_HARNESS_INCLUDE ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F13/full40m/harness-inputs/generated-src
F15_FIRRTL_INCLUDE_DIRS ?= $(F15_FIRRTL_HARNESS_INCLUDE) $(REPO_ROOT)/testcase/xiangshan/difftest/src/test/vsrc/common $(REPO_ROOT)/testcase/xiangshan/build/generated-src
prepare_f15_firrtl_manifests:
	@mkdir -p "$(abspath $(F15_FIRRTL_MANIFEST_DIR))"
	@$(MAKE) --no-print-directory xs_firrtl_inputs XS_FIRRTL_INPUT="$(abspath $(F15_FIRRTL_INPUT))" XS_FIRRTL_BUILD="$(abspath $(F15_FIRRTL_MANIFEST_DIR))/build-1" XS_FIRRTL_MANIFEST="$(abspath $(F15_FIRRTL_MANIFEST_DIR))/threads-1.json" XS_FIRRTL_INCLUDE_DIRS="$(F15_FIRRTL_INCLUDE_DIRS)" XS_FIRRTL_LOWER_THREADS=1
	@$(MAKE) --no-print-directory xs_firrtl_inputs XS_FIRRTL_INPUT="$(abspath $(F15_FIRRTL_INPUT))" XS_FIRRTL_BUILD="$(abspath $(F15_FIRRTL_MANIFEST_DIR))/build-2" XS_FIRRTL_MANIFEST="$(abspath $(F15_FIRRTL_MANIFEST_DIR))/threads-2.json" XS_FIRRTL_INCLUDE_DIRS="$(F15_FIRRTL_INCLUDE_DIRS)" XS_FIRRTL_LOWER_THREADS=2
	@$(MAKE) --no-print-directory xs_firrtl_inputs XS_FIRRTL_INPUT="$(abspath $(F15_FIRRTL_INPUT))" XS_FIRRTL_BUILD="$(abspath $(F15_FIRRTL_MANIFEST_DIR))/build-4" XS_FIRRTL_MANIFEST="$(abspath $(F15_FIRRTL_MANIFEST_DIR))/threads-4.json" XS_FIRRTL_INCLUDE_DIRS="$(F15_FIRRTL_INCLUDE_DIRS)" XS_FIRRTL_LOWER_THREADS=4
	@$(MAKE) --no-print-directory xs_firrtl_inputs XS_FIRRTL_INPUT="$(abspath $(F15_FIRRTL_INPUT))" XS_FIRRTL_BUILD="$(abspath $(F15_FIRRTL_MANIFEST_DIR))/build-8" XS_FIRRTL_MANIFEST="$(abspath $(F15_FIRRTL_MANIFEST_DIR))/threads-8.json" XS_FIRRTL_INCLUDE_DIRS="$(F15_FIRRTL_INCLUDE_DIRS)" XS_FIRRTL_LOWER_THREADS=8
	@$(MAKE) --no-print-directory xs_firrtl_inputs XS_FIRRTL_INPUT="$(abspath $(F15_FIRRTL_INPUT))" XS_FIRRTL_BUILD="$(abspath $(F15_FIRRTL_MANIFEST_DIR))/build-10" XS_FIRRTL_MANIFEST="$(abspath $(F15_FIRRTL_MANIFEST_DIR))/threads-10.json" XS_FIRRTL_INCLUDE_DIRS="$(F15_FIRRTL_INCLUDE_DIRS)" XS_FIRRTL_LOWER_THREADS=10
.PHONY: benchmark_f15_firrtl_ingest
benchmark_f15_firrtl_ingest: $(if $(filter 1,$(SKIP_PY_INSTALL)),,py_install)
	@mkdir -p "$(abspath $(F15_FIRRTL_BENCH_WORK))"
	@set -o pipefail; $(PYTHON) scripts/benchmark_xs_firrtl_ingest.py \
		--manifest "$(abspath $(F15_FIRRTL_MANIFEST))" \
		--output "$(abspath $(F15_FIRRTL_BENCH_WORK))" \
		$(F15_FIRRTL_BENCH_ARGS) 2>&1 | tee "$(abspath $(F15_FIRRTL_BENCH_WORK))/benchmark.log"

F15_FIRRTL_PROFILE_WORK ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F15/perf-10t-20261103
F15_FIRRTL_PROFILE_MANIFEST ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F15/manifests/threads-10.json
F15_FIRRTL_PROFILE_REPORT_ARGS ?=
.PHONY: profile_f15_firrtl_ingest report_f15_firrtl_profile
profile_f15_firrtl_ingest:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/profile_xs_firrtl_ingest.py record \
		--work "$(abspath $(F15_FIRRTL_PROFILE_WORK))" --manifest "$(abspath $(F15_FIRRTL_PROFILE_MANIFEST))"
report_f15_firrtl_profile:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/profile_xs_firrtl_ingest.py report \
		--work "$(abspath $(F15_FIRRTL_PROFILE_WORK))" $(F15_FIRRTL_PROFILE_REPORT_ARGS)

F16_FIRRTL_WORK ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F16/baseline
F16_FIRRTL_MANIFEST ?= $(F15_FIRRTL_PROFILE_MANIFEST)
F16_NATIVE_DIR ?=
F16_FIRRTL_BENCH_ARGS ?= --through-flatten
F16_GENERIC_COLLECT ?=
F16_COMPARE_BASELINE ?=
F16_COMPARE_CANDIDATE ?=
F16_EVIDENCE_OUTPUT ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F16/comparison.json
F16_COMPARE_ARGS ?=
F16_TIMING_RUNS ?=
F16_PYTHON_FLAGS = $(if $(strip $(F16_NATIVE_DIR)),-S)
F16_ENV = env -u MIMALLOC_GENERIC_COLLECT \
	$(if $(strip $(F16_GENERIC_COLLECT)),MIMALLOC_GENERIC_COLLECT=$(F16_GENERIC_COLLECT)) \
	$(if $(strip $(F16_NATIVE_DIR)),LD_LIBRARY_PATH="$(abspath $(F16_NATIVE_DIR))") \
	$(if $(strip $(F16_NATIVE_DIR)),PYTHONPATH="$(abspath $(F16_NATIVE_DIR))/python") \
	PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
.PHONY: benchmark_f16_firrtl_prefix verify_f16_firrtl_prefix snapshot_f16_native package_f16_native compare_f16_firrtl_prefix summarize_f16_firrtl_prefix check_f16_allocator check_f16_native
check_f16_allocator:
	@$(F16_ENV) $(PYTHON) $(F16_PYTHON_FLAGS) -c 'import json, wolvrix; print(json.dumps(wolvrix._native.allocator_configuration(), sort_keys=True))'

check_f16_native:
	@$(F16_ENV) $(PYTHON) $(F16_PYTHON_FLAGS) -c 'import sys, json; sys.path.insert(0, "scripts"); from benchmark_xs_firrtl_ingest import native_identity; print(json.dumps(native_identity(), indent=2))'

benchmark_f16_firrtl_prefix:
	@mkdir -p "$(abspath $(F16_FIRRTL_WORK))"
	@set -o pipefail; $(F16_ENV) $(PYTHON) $(F16_PYTHON_FLAGS) scripts/benchmark_xs_firrtl_ingest.py \
		--manifest "$(abspath $(F16_FIRRTL_MANIFEST))" \
		--output "$(abspath $(F16_FIRRTL_WORK))" \
		$(F16_FIRRTL_BENCH_ARGS) 2>&1 | tee "$(abspath $(F16_FIRRTL_WORK))/benchmark.log"

verify_f16_firrtl_prefix:
	@$(MAKE) --no-print-directory benchmark_f16_firrtl_prefix F16_FIRRTL_BENCH_ARGS="--prefix-identity --discard-identity-json"

compare_f16_firrtl_prefix:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/f16_firrtl_evidence.py compare \
		--baseline "$(abspath $(F16_COMPARE_BASELINE))" --candidate "$(abspath $(F16_COMPARE_CANDIDATE))" \
		--output "$(abspath $(F16_EVIDENCE_OUTPUT))" $(F16_COMPARE_ARGS)

summarize_f16_firrtl_prefix:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/f16_firrtl_evidence.py summarize \
		--runs $(F16_TIMING_RUNS) --output "$(abspath $(F16_EVIDENCE_OUTPUT))"

F17_FIRRTL_WORK ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F17/prefix
F17_FIRRTL_ALLOCATIONS_WORK ?= $(F17_FIRRTL_WORK)-allocations
F17_FIRRTL_MANIFEST ?= $(F16_FIRRTL_MANIFEST)
F17_FIRRTL_CPUS ?= 0-31
F17_NATIVE_DIR ?=
F17_PERF_BASELINE ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F16/perf-final
F17_PERF_CANDIDATE ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F17/soa-hash/perf
F17_PERF_OUTPUT ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F17/soa-hash/self-hotspot-comparison
F17_PERF_TIMING ?=
F17_FIRRTL_BENCH_ARGS ?= --through-flatten --fused-prefix
F17_FIRRTL_ALLOCATIONS_ARGS ?= --through-flatten --fused-prefix --allocator-stats
F17_FIRRTL_IDENTITY_ARGS ?= --prefix-identity --fused-prefix --discard-identity-json
F17_PERF_RECORD_ARGS ?=
F17_PERF_REPORT_ARGS ?=
.PHONY: profile_f17_firrtl_prefix report_f17_firrtl_profile verify_f17_firrtl_prefix
profile_f17_firrtl_prefix: F16_NATIVE_DIR = $(F17_NATIVE_DIR)
profile_f17_firrtl_prefix:
	@test -n "$(F17_NATIVE_DIR)" || { echo "Set F17_NATIVE_DIR to a packaged normal native snapshot"; exit 1; }
	taskset -c "$(F17_FIRRTL_CPUS)" $(F16_ENV) $(PYTHON) $(F16_PYTHON_FLAGS) scripts/profile_xs_firrtl_ingest.py record \
		--work "$(abspath $(F17_PERF_CANDIDATE))" --manifest "$(abspath $(F17_FIRRTL_MANIFEST))" \
		--native-dir "$(abspath $(F17_NATIVE_DIR))" --fused-prefix $(F17_PERF_RECORD_ARGS)

report_f17_firrtl_profile:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/profile_xs_firrtl_ingest.py report \
		--work "$(abspath $(F17_PERF_CANDIDATE))" $(F17_PERF_REPORT_ARGS)

verify_f17_firrtl_prefix:
	taskset -c "$(F17_FIRRTL_CPUS)" $(MAKE) --no-print-directory benchmark_f16_firrtl_prefix \
		F16_FIRRTL_WORK="$(abspath $(F17_FIRRTL_WORK))" \
		F16_FIRRTL_MANIFEST="$(abspath $(F17_FIRRTL_MANIFEST))" F16_NATIVE_DIR="$(F17_NATIVE_DIR)" \
		F16_FIRRTL_BENCH_ARGS="$(F17_FIRRTL_IDENTITY_ARGS)"

# F18 keeps the F15 ten-worker frozen manifest so timing changes are
# attributable to the runtime temporary-object and flatten work.  The native
# stage timer is only enabled for the diagnostic target; formal repeats disable
# it and still record the normal ingest/flatten timing.
F18_FIRRTL_WORK ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F18/benchmark
F18_FIRRTL_MANIFEST ?= $(F15_FIRRTL_PROFILE_MANIFEST)
F18_FIRRTL_CPUS ?= 0-31
F18_FIRRTL_BENCH_ARGS ?= --through-flatten --profile-timestamps
F18_FIRRTL_INGEST_PROFILE ?= 1
# WOLVRIX_MIMALLOC_STATS already defaults to OFF; leave pip config empty unless
# a diagnostic run explicitly overrides it.
F18_FIRRTL_PY_INSTALL_ARGS ?=
.PHONY: benchmark_f18_firrtl_ingest
benchmark_f18_firrtl_ingest: PY_INSTALL_CONFIG_SETTINGS = $(F18_FIRRTL_PY_INSTALL_ARGS)
benchmark_f18_firrtl_ingest: $(if $(filter 1,$(SKIP_PY_INSTALL)),,py_install)
	@mkdir -p "$(abspath $(F18_FIRRTL_WORK))"
	@set -o pipefail; taskset -c "$(F18_FIRRTL_CPUS)" env \
		WOLVRIX_FIRRTL_INGEST_PROFILE="$(F18_FIRRTL_INGEST_PROFILE)" \
		$(PYTHON) scripts/benchmark_xs_firrtl_ingest.py \
			--manifest "$(abspath $(F18_FIRRTL_MANIFEST))" \
			--output "$(abspath $(F18_FIRRTL_WORK))" \
			$(F18_FIRRTL_BENCH_ARGS) 2>&1 | tee "$(abspath $(F18_FIRRTL_WORK))/benchmark.log"

F18_FIRRTL_FORMAL_ROOT ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F18/formal
# Keep the formal comparison on the same fused ingest/prefix endpoint used by
# the F17 final-r2 baseline.  A non-fused run is useful as a diagnostic, but
# cannot serve as the F17 A/B timing evidence.
F18_FIRRTL_FORMAL_ARGS ?= --through-flatten --fused-prefix
F18_FIRRTL_FORMAL_SUMMARY ?= $(F18_FIRRTL_FORMAL_ROOT)/summary.json
.PHONY: benchmark_f18_firrtl_formal_repeats summarize_f18_firrtl_formal
benchmark_f18_firrtl_formal_repeats:
	@$(MAKE) --no-print-directory benchmark_f18_firrtl_ingest \
		F18_FIRRTL_WORK="$(abspath $(F18_FIRRTL_FORMAL_ROOT))/run1" \
		F18_FIRRTL_BENCH_ARGS="$(F18_FIRRTL_FORMAL_ARGS)" F18_FIRRTL_INGEST_PROFILE=0
	@$(MAKE) --no-print-directory benchmark_f18_firrtl_ingest \
		F18_FIRRTL_WORK="$(abspath $(F18_FIRRTL_FORMAL_ROOT))/run2" \
		F18_FIRRTL_BENCH_ARGS="$(F18_FIRRTL_FORMAL_ARGS)" F18_FIRRTL_INGEST_PROFILE=0
	@$(MAKE) --no-print-directory benchmark_f18_firrtl_ingest \
		F18_FIRRTL_WORK="$(abspath $(F18_FIRRTL_FORMAL_ROOT))/run3" \
		F18_FIRRTL_BENCH_ARGS="$(F18_FIRRTL_FORMAL_ARGS)" F18_FIRRTL_INGEST_PROFILE=0

summarize_f18_firrtl_formal:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/f16_firrtl_evidence.py summarize \
		--runs "$(abspath $(F18_FIRRTL_FORMAL_ROOT))/run1" \
		       "$(abspath $(F18_FIRRTL_FORMAL_ROOT))/run2" \
		       "$(abspath $(F18_FIRRTL_FORMAL_ROOT))/run3" \
		--output "$(abspath $(F18_FIRRTL_FORMAL_SUMMARY))"

F19_FIRRTL_WORK ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F19/benchmark
F19_FIRRTL_BENCH_ARGS ?= --through-flatten --fused-prefix
F19_FIRRTL_FORMAL_ROOT ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F19/formal
.PHONY: benchmark_f19_firrtl_ingest benchmark_f19_firrtl_formal_repeats summarize_f19_firrtl_formal
benchmark_f19_firrtl_ingest:
	@$(MAKE) --no-print-directory benchmark_f18_firrtl_ingest \
		F18_FIRRTL_WORK="$(abspath $(F19_FIRRTL_WORK))" \
		F18_FIRRTL_BENCH_ARGS="$(F19_FIRRTL_BENCH_ARGS)" F18_FIRRTL_INGEST_PROFILE=0

benchmark_f19_firrtl_formal_repeats:
	@$(MAKE) --no-print-directory benchmark_f18_firrtl_formal_repeats \
		F18_FIRRTL_FORMAL_ROOT="$(abspath $(F19_FIRRTL_FORMAL_ROOT))"

summarize_f19_firrtl_formal:
	@$(MAKE) --no-print-directory summarize_f18_firrtl_formal \
		F18_FIRRTL_FORMAL_ROOT="$(abspath $(F19_FIRRTL_FORMAL_ROOT))" \
		F18_FIRRTL_FORMAL_SUMMARY="$(abspath $(F19_FIRRTL_FORMAL_ROOT))/summary.json"

F18_FIRRTL_FP_NATIVE_DIR ?=
F18_FIRRTL_PERF_WORK ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F18/perf-fp
F18_FIRRTL_PERF_RECORD_ARGS ?= --call-graph fp
F18_FIRRTL_PERF_REPORT_ARGS ?=
.PHONY: prepare_f18_firrtl_fp_native profile_f18_firrtl_ingest report_f18_firrtl_profile
prepare_f18_firrtl_fp_native:
	@test -n "$(F18_FIRRTL_FP_NATIVE_DIR)" || { echo "Set F18_FIRRTL_FP_NATIVE_DIR to a new packaged snapshot directory"; exit 1; }
	@env CXXFLAGS=-fno-omit-frame-pointer $(MAKE) --no-print-directory py_install
	@$(MAKE) --no-print-directory snapshot_f16_native F16_NATIVE_DIR="$(abspath $(F18_FIRRTL_FP_NATIVE_DIR))"

profile_f18_firrtl_ingest: prepare_f18_firrtl_fp_native
	@$(MAKE) --no-print-directory profile_f17_firrtl_prefix \
		F17_NATIVE_DIR="$(abspath $(F18_FIRRTL_FP_NATIVE_DIR))" \
		F17_PERF_CANDIDATE="$(abspath $(F18_FIRRTL_PERF_WORK))" \
		F17_PERF_RECORD_ARGS="$(F18_FIRRTL_PERF_RECORD_ARGS)"

report_f18_firrtl_profile:
	@$(MAKE) --no-print-directory report_f17_firrtl_profile \
		F17_PERF_CANDIDATE="$(abspath $(F18_FIRRTL_PERF_WORK))" \
		F17_PERF_REPORT_ARGS="$(F18_FIRRTL_PERF_REPORT_ARGS)"

.PHONY: compare_f17_storage_perf test_f17_storage_perf
test_f17_storage_perf:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover -s scripts -p test_f17_storage_perf.py

compare_f17_storage_perf:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/compare_f17_storage_perf.py \
		--baseline "$(abspath $(F17_PERF_BASELINE))" --candidate "$(abspath $(F17_PERF_CANDIDATE))" \
		--output "$(abspath $(F17_PERF_OUTPUT))" $(if $(strip $(F17_PERF_TIMING)),--timing "$(abspath $(F17_PERF_TIMING))")

.PHONY: benchmark_f17_firrtl_prefix benchmark_f17_firrtl_allocations
benchmark_f17_firrtl_prefix:
	taskset -c "$(F17_FIRRTL_CPUS)" $(MAKE) --no-print-directory benchmark_f16_firrtl_prefix \
		F16_FIRRTL_WORK="$(abspath $(F17_FIRRTL_WORK))" \
		F16_FIRRTL_MANIFEST="$(abspath $(F17_FIRRTL_MANIFEST))" F16_NATIVE_DIR="$(F17_NATIVE_DIR)" \
		F16_FIRRTL_BENCH_ARGS="$(F17_FIRRTL_BENCH_ARGS)"

# Use a separately snapshotted WOLVRIX_MIMALLOC_STATS=ON native variant.
# The benchmark rejects an instrumented library for the formal timing target.
benchmark_f17_firrtl_allocations:
	taskset -c "$(F17_FIRRTL_CPUS)" $(MAKE) --no-print-directory benchmark_f16_firrtl_prefix \
		F16_FIRRTL_WORK="$(abspath $(F17_FIRRTL_ALLOCATIONS_WORK))" \
		F16_FIRRTL_MANIFEST="$(abspath $(F17_FIRRTL_MANIFEST))" F16_NATIVE_DIR="$(F17_NATIVE_DIR)" \
		F16_FIRRTL_BENCH_ARGS="$(F17_FIRRTL_ALLOCATIONS_ARGS)"

# Reuse the installed-package build cache and never create another dependency
# tree for this native-only diagnostic. This deliberately enables MI_STAT=1.
F17_GRH_ALLOC_BUILD_DIR ?= $(WOLVRIX_DIR)/build/skbuild
F17_GRH_ALLOC_WORK ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F17/soa-hash/alloc-bench
F17_GRH_ALLOC_JOBS ?= 4
F17_GRH_ALLOC_ARGS ?=
F17_GRH_ALLOC_SKIP_BUILD ?= 0
.PHONY: build_grh_allocation_bench benchmark_grh_allocations
build_grh_allocation_bench:
	@test -f "$(abspath $(F17_GRH_ALLOC_BUILD_DIR))/CMakeCache.txt" || { echo "An existing F17_GRH_ALLOC_BUILD_DIR cache is required"; exit 1; }
	mkdir -p "$(abspath $(F17_GRH_ALLOC_WORK))/tmp"
	TMPDIR="$(abspath $(F17_GRH_ALLOC_WORK))/tmp" $(CMAKE) -S "$(WOLVRIX_DIR)" \
		-B "$(abspath $(F17_GRH_ALLOC_BUILD_DIR))" -DWOLVRIX_MIMALLOC_STATS=ON \
		> "$(abspath $(F17_GRH_ALLOC_WORK))/configure.log" 2>&1
	TMPDIR="$(abspath $(F17_GRH_ALLOC_WORK))/tmp" $(CMAKE) --build "$(abspath $(F17_GRH_ALLOC_BUILD_DIR))" \
		--target grh-allocation-bench -j "$(F17_GRH_ALLOC_JOBS)" \
		> "$(abspath $(F17_GRH_ALLOC_WORK))/build.log" 2>&1

benchmark_grh_allocations: $(if $(filter 1,$(F17_GRH_ALLOC_SKIP_BUILD)),,build_grh_allocation_bench)
	mkdir -p "$(abspath $(F17_GRH_ALLOC_WORK))/tmp"
	cp "$(abspath $(F17_GRH_ALLOC_BUILD_DIR))/CMakeCache.txt" "$(abspath $(F17_GRH_ALLOC_WORK))/CMakeCache.txt"
	cp "$(WOLVRIX_DIR)/tests/grh/bench_grh_allocations.cpp" "$(abspath $(F17_GRH_ALLOC_WORK))/bench_grh_allocations.cpp"
	git -C "$(WOLVRIX_DIR)" rev-parse HEAD > "$(abspath $(F17_GRH_ALLOC_WORK))/source-revision.txt"
	git -C "$(WOLVRIX_DIR)" diff --binary > "$(abspath $(F17_GRH_ALLOC_WORK))/source.diff"
	sha256sum "$(abspath $(F17_GRH_ALLOC_BUILD_DIR))/bin/grh-allocation-bench" \
		"$(abspath $(F17_GRH_ALLOC_BUILD_DIR))/libwolvrix-lib.so" \
		"$(WOLVRIX_DIR)/tests/grh/bench_grh_allocations.cpp" \
		> "$(abspath $(F17_GRH_ALLOC_WORK))/sha256.txt"
	@set -o pipefail; env -u LD_PRELOAD LD_LIBRARY_PATH="$(abspath $(F17_GRH_ALLOC_BUILD_DIR))" \
		TMPDIR="$(abspath $(F17_GRH_ALLOC_WORK))/tmp" \
		"$(abspath $(F17_GRH_ALLOC_BUILD_DIR))/bin/grh-allocation-bench" \
		--output "$(abspath $(F17_GRH_ALLOC_WORK))/results.json" $(F17_GRH_ALLOC_ARGS) \
		2>&1 | tee "$(abspath $(F17_GRH_ALLOC_WORK))/run.log"

# One translation unit, separate executables and separately pinned runtime DSOs.
# Reuse the existing cache; this target does not change allocator build options.
F17_GRH_ORACLE_BUILD_DIR ?= $(WOLVRIX_DIR)/build/skbuild
F17_GRH_ORACLE_WORK ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F17/oracle
F17_GRH_ORACLE_JOBS ?= 4
F17_GRH_ORACLE_SKIP_BUILD ?= 0
F17_GRH_ORACLE_LEGACY_SOURCE ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F17/baseline-source
F17_GRH_ORACLE_LEGACY_NATIVE ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F17/native/baseline-allocations
.PHONY: build_f17_grh_oracle verify_f17_grh_storage_oracle
build_f17_grh_oracle:
	@test -f "$(abspath $(F17_GRH_ORACLE_BUILD_DIR))/CMakeCache.txt" || { echo "An existing F17_GRH_ORACLE_BUILD_DIR cache is required"; exit 1; }
	mkdir -p "$(abspath $(F17_GRH_ORACLE_WORK))/tmp" "$(abspath $(F17_GRH_ORACLE_WORK))/provenance"
	@set -euo pipefail; cd "$(WOLVRIX_DIR)"; \
		rg --files include lib app tests external/slang CMakeLists.txt | LC_ALL=C sort | \
		xargs -d '\n' sha256sum > "$(abspath $(F17_GRH_ORACLE_WORK))/provenance/candidate-source.sha256"
	TMPDIR="$(abspath $(F17_GRH_ORACLE_WORK))/tmp" $(CMAKE) -S "$(WOLVRIX_DIR)" \
		-B "$(abspath $(F17_GRH_ORACLE_BUILD_DIR))" \
		-DWOLVRIX_GRH_ORACLE_LEGACY_SOURCE="$(abspath $(F17_GRH_ORACLE_LEGACY_SOURCE))" \
		-DWOLVRIX_GRH_ORACLE_LEGACY_NATIVE="$(abspath $(F17_GRH_ORACLE_LEGACY_NATIVE))" \
		> "$(abspath $(F17_GRH_ORACLE_WORK))/configure.log" 2>&1
	TMPDIR="$(abspath $(F17_GRH_ORACLE_WORK))/tmp" $(CMAKE) --build "$(abspath $(F17_GRH_ORACLE_BUILD_DIR))" \
		--target grh-storage-oracle grh-storage-oracle-legacy -j "$(F17_GRH_ORACLE_JOBS)" \
		> "$(abspath $(F17_GRH_ORACLE_WORK))/build.log" 2>&1
	@set -euo pipefail; cd "$(WOLVRIX_DIR)"; \
		sha256sum --check --strict "$(abspath $(F17_GRH_ORACLE_WORK))/provenance/candidate-source.sha256" \
		> "$(abspath $(F17_GRH_ORACLE_WORK))/provenance/source-build-check.log"

verify_f17_grh_storage_oracle: $(if $(filter 1,$(F17_GRH_ORACLE_SKIP_BUILD)),,build_f17_grh_oracle)
	@set -euo pipefail; \
		work="$(abspath $(F17_GRH_ORACLE_WORK))"; \
		build="$(abspath $(F17_GRH_ORACLE_BUILD_DIR))"; \
		legacy="$(abspath $(F17_GRH_ORACLE_LEGACY_NATIVE))"; \
		mkdir -p "$$work/tmp" "$$work/provenance"; \
		test ! -e "$$work/baseline" -a ! -e "$$work/candidate" || { echo "Oracle output already exists; select a fresh F17_GRH_ORACLE_WORK"; exit 1; }; \
		mkdir -p "$$work/baseline/runtime" "$$work/candidate/runtime"; \
		cp "$$build/CMakeCache.txt" "$$work/provenance/CMakeCache.txt"; \
		cp "$(WOLVRIX_DIR)/tests/grh/grh_storage_oracle.cpp" "$$work/provenance/grh_storage_oracle.cpp"; \
		cp "$(WOLVRIX_DIR)/CMakeLists.txt" "$$work/provenance/CMakeLists.txt"; \
		cp "$(REPO_ROOT)/Makefile" "$$work/provenance/Makefile"; \
		git -C "$(WOLVRIX_DIR)" rev-parse HEAD > "$$work/provenance/candidate-revision.txt"; \
		git -C "$(WOLVRIX_DIR)" diff --binary > "$$work/provenance/candidate-source.diff"; \
		git -C "$(WOLVRIX_DIR)" submodule status --recursive > "$$work/provenance/candidate-submodules.txt"; \
		git -C "$(WOLVRIX_DIR)/external/slang" diff --binary > "$$work/provenance/candidate-slang.diff"; \
		cp "$$legacy/source-manifest.json" "$$work/provenance/baseline-source-manifest.json"; \
		cp "$$legacy/source.diff" "$$work/provenance/baseline-source.diff"; \
		cp "$$legacy/CMakeCache.txt" "$$work/provenance/baseline-CMakeCache.txt"; \
		(cd "$(abspath $(F17_GRH_ORACLE_LEGACY_SOURCE))"; \
			rg --files include lib app tests CMakeLists.txt | LC_ALL=C sort | xargs -d '\n' sha256sum) \
			> "$$work/provenance/baseline-source.sha256"; \
		if test -f "$$work/provenance/candidate-source.sha256"; then \
			(cd "$(WOLVRIX_DIR)"; sha256sum --check --strict "$$work/provenance/candidate-source.sha256") \
				> "$$work/provenance/source-run-check.log"; \
		else \
			echo "Missing build-time source manifest; run build_f17_grh_oracle with this work directory first"; exit 1; \
		fi; \
		cp "$$legacy/libwolvrix-lib.so" "$$legacy/libtbb.so.12" "$$legacy/libtbbmalloc.so.2" "$$work/baseline/runtime/"; \
		cp "$$build/libwolvrix-lib.so" "$$work/candidate/runtime/"; \
		env -u LD_PRELOAD LD_LIBRARY_PATH="$$build" ldd "$$build/libwolvrix-lib.so" > "$$work/provenance/candidate-library-ldd.txt"; \
		while read -r dependency; do cp "$$dependency" "$$work/candidate/runtime/"; done < <( \
			awk '/libtbb(malloc)?\.so/ && $$2 == "=>" { print $$3 }' "$$work/provenance/candidate-library-ldd.txt"); \
		cp "$$build/bin/grh-storage-oracle-legacy" "$$work/baseline/oracle"; \
		cp "$$build/bin/grh-storage-oracle" "$$work/candidate/oracle"; \
		for side in baseline candidate; do \
			sha256sum "$$work/$$side/oracle" "$$work/$$side/runtime/"* > "$$work/$$side/binaries.sha256"; \
			env -u LD_PRELOAD LD_LIBRARY_PATH="$$work/$$side/runtime" ldd "$$work/$$side/oracle" > "$$work/$$side/ldd.txt"; \
			env -u LD_PRELOAD LD_LIBRARY_PATH="$$work/$$side/runtime" TMPDIR="$$work/tmp" \
				"$$work/$$side/oracle" "$$work/$$side/checkpoints" \
				> "$$work/$$side/trace.txt" 2> "$$work/$$side/stderr.txt"; \
			test "$$(cat "$$work/$$side/checkpoints/runtime-library.txt")" = "$$(readlink -f "$$work/$$side/runtime/libwolvrix-lib.so")" || \
				{ echo "$$side loaded an unexpected GRH library"; exit 1; }; \
			(cd "$$work/$$side/checkpoints"; rg --files -g '*.json' | LC_ALL=C sort) > "$$work/$$side/checkpoints.list"; \
		done; \
		cmp "$$work/baseline/trace.txt" "$$work/candidate/trace.txt"; \
		cmp "$$work/baseline/stderr.txt" "$$work/candidate/stderr.txt"; \
		cmp "$$work/baseline/checkpoints.list" "$$work/candidate/checkpoints.list"; \
		while IFS= read -r checkpoint; do \
			cmp "$$work/baseline/checkpoints/$$checkpoint" "$$work/candidate/checkpoints/$$checkpoint"; \
		done < "$$work/baseline/checkpoints.list"; \
		sha256sum "$$work/provenance/"* > "$$work/provenance.sha256"; \
		echo "PASS: identical public API trace and $$(wc -l < "$$work/baseline/checkpoints.list") complete checkpoint JSON files" | tee "$$work/result.txt"

F17_ROUNDTRIP_INPUT ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F17/identity-final/ingest.json
F17_ROUNDTRIP_OUTPUT ?= $(dir $(abspath $(F17_ROUNDTRIP_INPUT)))
F17_ROUNDTRIP_NATIVE_DIR ?= $(F17_NATIVE_DIR)
.PHONY: verify_f17_grh_roundtrip
verify_f17_grh_roundtrip: F16_NATIVE_DIR = $(F17_ROUNDTRIP_NATIVE_DIR)
verify_f17_grh_roundtrip:
	@test -n "$(F17_ROUNDTRIP_NATIVE_DIR)" || { echo "Set F17_NATIVE_DIR or F17_ROUNDTRIP_NATIVE_DIR to a packaged snapshot"; exit 1; }
	taskset -c "$(F17_FIRRTL_CPUS)" $(F16_ENV) $(PYTHON) $(F16_PYTHON_FLAGS) scripts/verify_grh_json_roundtrip.py \
		--input "$(abspath $(F17_ROUNDTRIP_INPUT))" --output "$(abspath $(F17_ROUNDTRIP_OUTPUT))" \
		--native-dir "$(abspath $(F17_ROUNDTRIP_NATIVE_DIR))"

F19_ROUNDTRIP_INPUT ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F19/identity/flatten.json
F19_ROUNDTRIP_OUTPUT ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F19/roundtrip
F19_ROUNDTRIP_NATIVE_DIR ?=
F19_FIRRTL_CPUS ?= 0-31
F19_VERIFY_ARGS ?=
.PHONY: verify_f19_semantic_json_roundtrip
verify_f19_semantic_json_roundtrip: F16_NATIVE_DIR = $(F19_ROUNDTRIP_NATIVE_DIR)
verify_f19_semantic_json_roundtrip:
	@test -n "$(F19_ROUNDTRIP_NATIVE_DIR)" || { echo "Set F19_ROUNDTRIP_NATIVE_DIR to a packaged v4 native snapshot"; exit 1; }
	taskset -c "$(F19_FIRRTL_CPUS)" $(F16_ENV) $(PYTHON) $(F16_PYTHON_FLAGS) scripts/verify_grh_json_roundtrip.py \
		--input "$(abspath $(F19_ROUNDTRIP_INPUT))" --output "$(abspath $(F19_ROUNDTRIP_OUTPUT))" \
		--native-dir "$(abspath $(F19_ROUNDTRIP_NATIVE_DIR))" --semantic $(F19_VERIFY_ARGS)

F19_SIZE_INPUT ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F19/identity/flatten.json
F19_SIZE_OUTPUT ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F19/size-experiment
.PHONY: experiment_f19_json_size
experiment_f19_json_size: F16_NATIVE_DIR = $(F19_ROUNDTRIP_NATIVE_DIR)
experiment_f19_json_size:
	@test -n "$(F19_ROUNDTRIP_NATIVE_DIR)" || { echo "Set F19_ROUNDTRIP_NATIVE_DIR to a packaged v4 native snapshot"; exit 1; }
	taskset -c "$(F19_FIRRTL_CPUS)" $(F16_ENV) $(PYTHON) $(F16_PYTHON_FLAGS) scripts/experiment_f19_json_size.py \
		--input "$(abspath $(F19_SIZE_INPUT))" --output "$(abspath $(F19_SIZE_OUTPUT))" \
		--native-dir "$(abspath $(F19_ROUNDTRIP_NATIVE_DIR))"

F19_PYTHON_INPUT ?= $(WOLVRIX_BUILD_DIR)/artifacts/emit/semantic-tree-v4-1.json
F19_PYTHON_WORK ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F19/python-small
.PHONY: test_f19_python_json
test_f19_python_json: F16_NATIVE_DIR = $(F19_ROUNDTRIP_NATIVE_DIR)
test_f19_python_json: test_f19_semantic_json
	@test -n "$(F19_ROUNDTRIP_NATIVE_DIR)" || { echo "Set F19_ROUNDTRIP_NATIVE_DIR to a packaged v4 native snapshot"; exit 1; }
	@$(MAKE) --no-print-directory verify_f19_semantic_json_roundtrip \
		F19_ROUNDTRIP_INPUT="$(abspath $(F19_PYTHON_INPUT))" F19_ROUNDTRIP_OUTPUT="$(abspath $(F19_PYTHON_WORK))/file" \
		F19_ROUNDTRIP_NATIVE_DIR="$(F19_ROUNDTRIP_NATIVE_DIR)"
	$(F16_ENV) $(PYTHON) $(F16_PYTHON_FLAGS) -c 'import sys; sys.path.insert(0,"scripts"); from pathlib import Path; import wolvrix; from benchmark_xs_firrtl_ingest import checked; source=Path("$(abspath $(F19_PYTHON_INPUT))"); output=Path("$(abspath $(F19_PYTHON_WORK))/text"); output.mkdir(parents=True,exist_ok=True); text=source.read_text(encoding="utf-8"); restored=output/"roundtrip.json"; session=wolvrix.Session(); session.__enter__(); checked(session.load_json_text(text,out_design="design.main"),"load_json_text"); checked(session.store_json(design="design.main",output=str(restored)),"store_json after load_json_text"); stats=session.semantic_stats(design="design.main"); expected={"trees":1,"nodes":11,"name_bytes":30,"value_rows":1,"operation_rows":2,"semantic_ids":192,"semantic_pool_ids":128,"semantic_lists":2}; assert stats == expected, stats; session.__exit__(None,None,None); assert restored.read_bytes() == source.read_bytes(); print("PASS: Python load_json_text/store_json SemanticTree roundtrip")'

F17_INSTALLED_PACKAGE := $(REPO_ROOT)/.venv/lib/python3.12/site-packages/wolvrix
F17_NATIVE_BINARIES := libwolvrix-lib.so _wolvrix.so libtbb.so.12 libtbbmalloc.so.2
.PHONY: check_f17_native_snapshot restore_f17_native check_f17_restored_native
check_f17_native_snapshot:
	@test -n "$(F17_NATIVE_DIR)" || { echo "Set F17_NATIVE_DIR to the measured normal snapshot"; exit 1; }
	@rg -q '^WOLVRIX_MIMALLOC_STATS:BOOL=OFF$$' "$(abspath $(F17_NATIVE_DIR))/CMakeCache.txt" || { echo "Refusing a snapshot without WOLVRIX_MIMALLOC_STATS=OFF"; exit 1; }
	@for binary in $(F17_NATIVE_BINARIES); do \
		test -f "$(abspath $(F17_NATIVE_DIR))/$$binary" || { echo "Missing snapshot binary: $$binary"; exit 1; }; \
	done
	@set -o pipefail; cd "$(abspath $(F17_NATIVE_DIR))" && \
		awk '{ print $$1 "  libwolvrix-lib.so" }' sha256.txt | sha256sum --check --strict -

# Restore only installed binaries; keep source and build outputs untouched.
restore_f17_native: check_f17_native_snapshot
	@test -d "$(F17_INSTALLED_PACKAGE)" || { echo "Installed wolvrix package not found"; exit 1; }
	cp $(foreach binary,$(F17_NATIVE_BINARIES),"$(abspath $(F17_NATIVE_DIR))/$(binary)") "$(F17_INSTALLED_PACKAGE)/"
	@$(MAKE) --no-print-directory check_f17_restored_native F17_NATIVE_DIR="$(abspath $(F17_NATIVE_DIR))"

check_f17_restored_native: check_f17_native_snapshot
	@for binary in $(F17_NATIVE_BINARIES); do \
		cmp --quiet "$(abspath $(F17_NATIVE_DIR))/$$binary" "$(F17_INSTALLED_PACKAGE)/$$binary" || { echo "Installed binary differs from snapshot: $$binary"; exit 1; }; \
	done
	sha256sum $(foreach binary,$(F17_NATIVE_BINARIES),"$(F17_INSTALLED_PACKAGE)/$(binary)")

F17_BASELINE_SOURCE ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F17/baseline-source
F17_BASELINE_NATIVE ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F17/native/baseline-allocations
F17_BASELINE_PATCH ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F17/baseline-allocator-only.diff
F17_BASELINE_MANIFEST ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F17/baseline-source-manifest.json
.PHONY: snapshot_f17_allocator_baseline
snapshot_f17_allocator_baseline:
	@test -f "$(F17_BASELINE_PATCH)" -a -f "$(F17_BASELINE_MANIFEST)" || { echo "Prepare the archived allocator baseline and provenance first"; exit 1; }
	@mkdir -p "$(abspath $(F17_BASELINE_NATIVE))"
	cp $(REPO_ROOT)/.venv/lib/python3.12/site-packages/wolvrix/libwolvrix-lib.so \
		$(REPO_ROOT)/.venv/lib/python3.12/site-packages/wolvrix/libtbb.so.12 \
		$(REPO_ROOT)/.venv/lib/python3.12/site-packages/wolvrix/libtbbmalloc.so.2 \
		"$(abspath $(F17_BASELINE_NATIVE))/"
	cp "$(F17_BASELINE_SOURCE)/build/skbuild/libwolvrix-lib.so" "$(abspath $(F17_BASELINE_NATIVE))/libwolvrix-lib.unstripped.so"
	cp $(REPO_ROOT)/.venv/lib/python3.12/site-packages/wolvrix/_wolvrix.so "$(abspath $(F17_BASELINE_NATIVE))/_wolvrix.so"
	cp "$(F17_BASELINE_SOURCE)/build/skbuild/python/wolvrix/_wolvrix.so" "$(abspath $(F17_BASELINE_NATIVE))/_wolvrix.unstripped.so"
	@$(MAKE) --no-print-directory package_f16_native F16_NATIVE_DIR="$(abspath $(F17_BASELINE_NATIVE))"
	cp "$(F17_BASELINE_SOURCE)/build/skbuild/CMakeCache.txt" "$(abspath $(F17_BASELINE_NATIVE))/CMakeCache.txt"
	cp "$(F17_BASELINE_PATCH)" "$(abspath $(F17_BASELINE_NATIVE))/source.diff"
	cp "$(F17_BASELINE_MANIFEST)" "$(abspath $(F17_BASELINE_NATIVE))/source-manifest.json"
	sha256sum "$(abspath $(F17_BASELINE_NATIVE))/libwolvrix-lib.so" > "$(abspath $(F17_BASELINE_NATIVE))/sha256.txt"

# Snapshot a fully installed variant, including its private runtime dependencies.
snapshot_f16_native:
	@test -n "$(F16_NATIVE_DIR)" || { echo "Set F16_NATIVE_DIR"; exit 1; }
	@mkdir -p "$(abspath $(F16_NATIVE_DIR))"
	cp $(REPO_ROOT)/.venv/lib/python3.12/site-packages/wolvrix/libwolvrix-lib.so \
		$(REPO_ROOT)/.venv/lib/python3.12/site-packages/wolvrix/libtbb.so.12 \
		$(REPO_ROOT)/.venv/lib/python3.12/site-packages/wolvrix/libtbbmalloc.so.2 \
		"$(abspath $(F16_NATIVE_DIR))/"
	cp "$(WOLVRIX_DIR)/build/skbuild/libwolvrix-lib.so" "$(abspath $(F16_NATIVE_DIR))/libwolvrix-lib.unstripped.so"
	cp "$(REPO_ROOT)/.venv/lib/python3.12/site-packages/wolvrix/_wolvrix.so" "$(abspath $(F16_NATIVE_DIR))/_wolvrix.so"
	cp "$(WOLVRIX_DIR)/build/skbuild/python/wolvrix/_wolvrix.so" "$(abspath $(F16_NATIVE_DIR))/_wolvrix.unstripped.so"
	@$(MAKE) --no-print-directory package_f16_native
	cp "$(WOLVRIX_DIR)/build/skbuild/CMakeCache.txt" "$(abspath $(F16_NATIVE_DIR))/CMakeCache.txt"
	git -C "$(WOLVRIX_DIR)" diff --binary > "$(abspath $(F16_NATIVE_DIR))/source.diff"
	git -C "$(WOLVRIX_DIR)" ls-files --others --exclude-standard -z | \
		tar -C "$(WOLVRIX_DIR)" --null -T - -czf "$(abspath $(F16_NATIVE_DIR))/untracked-source.tar.gz"
	sha256sum "$(abspath $(F16_NATIVE_DIR))/libwolvrix-lib.so" > "$(abspath $(F16_NATIVE_DIR))/sha256.txt"

package_f16_native:
	@test -f "$(abspath $(F16_NATIVE_DIR))/_wolvrix.so" || { echo "Snapshot the native binding first"; exit 1; }
	mkdir -p "$(abspath $(F16_NATIVE_DIR))/python/wolvrix"
	cp "$(REPO_ROOT)/.venv/lib/python3.12/site-packages/wolvrix/__init__.py" "$(abspath $(F16_NATIVE_DIR))/python/wolvrix/"
	cp -R "$(REPO_ROOT)/.venv/lib/python3.12/site-packages/wolvrix/adapters" "$(abspath $(F16_NATIVE_DIR))/python/wolvrix/"
	ln -sf ../../_wolvrix.so "$(abspath $(F16_NATIVE_DIR))/python/wolvrix/_wolvrix.so"

SV_INGEST_BENCH_FILELIST ?= $(XS_GRHSIM_FILELIST_ABS)
SV_INGEST_BENCH_READ_ARGS ?= $(XS_GRHSIM_BUILD_ABS)/wolvrix_read_args.txt
.PHONY: benchmark_xs_sv_ingest
benchmark_xs_sv_ingest: $(if $(filter 1,$(SKIP_PY_INSTALL)),,py_install)
	@mkdir -p "$(abspath $(FIRRTL_INGEST_BENCH_WORK))"
	@set -o pipefail; $(PYTHON) scripts/benchmark_xs_firrtl_ingest.py \
		--sv-filelist "$(abspath $(SV_INGEST_BENCH_FILELIST))" \
		--sv-read-args "$(abspath $(SV_INGEST_BENCH_READ_ARGS))" --top "$(XS_SIM_TOP)" \
		--output "$(abspath $(FIRRTL_INGEST_BENCH_WORK))" \
		$(FIRRTL_INGEST_BENCH_ARGS) 2>&1 | tee "$(abspath $(FIRRTL_INGEST_BENCH_WORK))/benchmark.log"
.PHONY: debug_grhsim_transforms
debug_grhsim_transforms:
	TMPDIR=$(CURDIR)/ptmp/remove-grhsim-ir/build-tmp gdb -q -batch -ex 'catch throw' -ex run -ex bt --args $(WOLVRIX_BUILD_DIR)/bin/grhsim-transform-tests

.PHONY: test_grhsim_virtual_partitions test_grhsim_nba_schedule
test_grhsim_virtual_partitions test_grhsim_nba_schedule:
	mkdir -p $(CURDIR)/ptmp/remove-grhsim-ir/build-tmp $(CURDIR)/ptmp/remove-grhsim-ir/ccache
	TMPDIR=$(CURDIR)/ptmp/remove-grhsim-ir/build-tmp CCACHE_DIR=$(CURDIR)/ptmp/remove-grhsim-ir/ccache $(CMAKE) -S $(WOLVRIX_DIR) -B $(WOLVRIX_BUILD_DIR)
	TMPDIR=$(CURDIR)/ptmp/remove-grhsim-ir/build-tmp CCACHE_DIR=$(CURDIR)/ptmp/remove-grhsim-ir/ccache $(CMAKE) --build $(WOLVRIX_BUILD_DIR) --target grhsim-virtual-partition-tests grhsim-nba-schedule-tests grhsim-transform-tests -j 4
	TMPDIR=$(CURDIR)/ptmp/remove-grhsim-ir/build-tmp CCACHE_DIR=$(CURDIR)/ptmp/remove-grhsim-ir/ccache ctest --test-dir $(WOLVRIX_BUILD_DIR) -R '^(grhsim-virtual-partition-tests|grhsim-nba-schedule-tests|grhsim-transform-tests)$$' --output-on-failure

.PHONY: test_ingest_expression_width
GRHSIM_CPU_ST_CPP_JOBS ?= 4
GRHSIM_CPU_ST_CPP_CASES ?= run
.PHONY: generate_grhsim_cpu_st_cpp test_grhsim_cpu_st_cpp test_grhsim_cpu_st_cpp_single_clock run_grhsim_cpu_st_cpp
.PHONY: test_grhsim_readable_store
test_grhsim_readable_store:
	mkdir -p $(CURDIR)/ptmp/grhsim-readable/build-tmp $(CURDIR)/ptmp/grhsim-readable/ccache
	TMPDIR=$(CURDIR)/ptmp/grhsim-readable/build-tmp CCACHE_DIR=$(CURDIR)/ptmp/grhsim-readable/ccache $(CMAKE) -S $(WOLVRIX_DIR) -B $(WOLVRIX_BUILD_DIR)
	TMPDIR=$(CURDIR)/ptmp/grhsim-readable/build-tmp CCACHE_DIR=$(CURDIR)/ptmp/grhsim-readable/ccache $(CMAKE) --build $(WOLVRIX_BUILD_DIR) --target grhsim-readable-store store-json store-load-origin-attrs load-json-file -j 4
	TMPDIR=$(CURDIR)/ptmp/grhsim-readable/build-tmp CCACHE_DIR=$(CURDIR)/ptmp/grhsim-readable/ccache ctest --test-dir $(WOLVRIX_BUILD_DIR) -R '^(grhsim-readable-store|store-json|store-load-origin-attrs|load-json-file)$$' --output-on-failure

.PHONY: test_grhsim_readable_python
test_grhsim_readable_python:
	mkdir -p $(CURDIR)/ptmp/grhsim-readable/build-tmp $(CURDIR)/ptmp/grhsim-readable/ccache $(CURDIR)/ptmp/grhsim-readable/pip-cache
	@if [ "$(SKIP_PY_INSTALL)" != "1" ]; then \
		TMPDIR=$(CURDIR)/ptmp/grhsim-readable/build-tmp CCACHE_DIR=$(CURDIR)/ptmp/grhsim-readable/ccache PIP_CACHE_DIR=$(CURDIR)/ptmp/grhsim-readable/pip-cache $(MAKE) --no-print-directory py_install; \
	fi
	PYTHONDONTWRITEBYTECODE=1 GRHSIM_READABLE_TEST_WORK=$(CURDIR)/ptmp/grhsim-readable/python $(PYTHON) -m unittest discover -s scripts -p test_grhsim_readable.py
	TMPDIR=$(CURDIR)/ptmp/grhsim-readable/build-tmp $(MAKE) -C $(CURDIR)/ptmp/grhsim-readable/python -j 4 run

.PHONY: test_grhsim_readable_cpp
test_grhsim_readable_cpp: generate_grhsim_cpu_st_cpp
	mkdir -p $(CURDIR)/ptmp/grhsim-readable/build-tmp
	TMPDIR=$(CURDIR)/ptmp/grhsim-readable/build-tmp $(MAKE) -C $(WOLVRIX_BUILD_DIR)/artifacts/grhsim-cpu-st-cpp -j 4 \
		readable-emission-b16 readable-emission-b16-repeat \
		readable-emission-b1024 readable-emission-b1024-repeat \
		phases-b16-tu4096 phases-b1024-tu1048576 chunk-control-b16 chunk-control-b1024 \
		effects-b16 effects-b1024 init-b16 init-b1024 waveform-b16 waveform-b1024 \
		snapshot-identity-b16 snapshot-identity-b1024 large-store-construction

.PHONY: inspect_grhsim_readable_model
GRHSIM_READABLE_MODEL ?= $(CURDIR)/ptmp/grhsim-readable/xiangshan/model
inspect_grhsim_readable_model:
	@test -s "$(GRHSIM_READABLE_MODEL)/grhsim.txt"
	jq -e '{top, readable_names, source_comments, readable_frames, function_count: (.functions | length), source_count: (.sources | length), largest_function: ([.functions[].lines] | max)}' "$(GRHSIM_READABLE_MODEL)/manifest.json"
	jq --stream empty "$(GRHSIM_READABLE_MODEL)/code-map.json"
	@echo "Readable model JSON validated with bounded memory."

generate_grhsim_cpu_st_cpp:
	mkdir -p $(CURDIR)/ptmp/remove-grhsim-ir/build-tmp $(CURDIR)/ptmp/remove-grhsim-ir/ccache
	TMPDIR=$(CURDIR)/ptmp/remove-grhsim-ir/build-tmp CCACHE_DIR=$(CURDIR)/ptmp/remove-grhsim-ir/ccache $(CMAKE) -S $(WOLVRIX_DIR) -B $(WOLVRIX_BUILD_DIR)
	TMPDIR=$(CURDIR)/ptmp/remove-grhsim-ir/build-tmp CCACHE_DIR=$(CURDIR)/ptmp/remove-grhsim-ir/ccache $(CMAKE) --build $(WOLVRIX_BUILD_DIR) --target grhsim-cpu-st-cpp-tests -j 4
	TMPDIR=$(CURDIR)/ptmp/remove-grhsim-ir/build-tmp CCACHE_DIR=$(CURDIR)/ptmp/remove-grhsim-ir/ccache ctest --test-dir $(WOLVRIX_BUILD_DIR) -R '^grhsim-cpu-st-cpp-tests$$' --output-on-failure
test_grhsim_cpu_st_cpp: generate_grhsim_cpu_st_cpp
	$(MAKE) --no-print-directory run_grhsim_cpu_st_cpp
test_grhsim_cpu_st_cpp_single_clock: generate_grhsim_cpu_st_cpp
	$(MAKE) --no-print-directory run_grhsim_cpu_st_cpp GRHSIM_CPU_ST_CPP_CASES="single-clock-next single-clock-next-no-inline single-clock-next-grouped \
		single-clock-grouped-next-fanout single-clock-change-driven-tasks single-clock-next-after-dpi-exception \
		single-clock-compact-next-arrays single-clock-grouped-next-after-dpi-exception single-clock-bitmap-next-after-dpi-exception \
		single-clock-array-group-after-dpi-exception single-clock-reset-divider single-clock-mixed-writer \
		single-clock-compact-compute-dispatch single-clock-array-write-activation single-clock-small-array-commit"
run_grhsim_cpu_st_cpp:
	TMPDIR=$(CURDIR)/ptmp/remove-grhsim-ir/build-tmp $(MAKE) -C $(WOLVRIX_BUILD_DIR)/artifacts/grhsim-cpu-st-cpp -j $(GRHSIM_CPU_ST_CPP_JOBS) $(GRHSIM_CPU_ST_CPP_CASES)

.PHONY: test_grhsim_flow
GRHSIM_FLOW_TEST_WORK ?= $(CURDIR)/ptmp/remove-grhsim-ir/r6-flow-tests
GRHSIM_FLOW_TEST_TMP ?= $(CURDIR)/ptmp/remove-grhsim-ir/build-tmp
test_grhsim_flow: $(if $(filter 1,$(SKIP_PY_INSTALL)),,py_install)
	@mkdir -p "$(GRHSIM_FLOW_TEST_TMP)"
	PYTHONDONTWRITEBYTECODE=1 GRHSIM_FLOW_TEST_WORK="$(GRHSIM_FLOW_TEST_WORK)" $(PYTHON) -m unittest discover -s scripts -p test_grhsim_flow.py
	TMPDIR="$(abspath $(GRHSIM_FLOW_TEST_TMP))" $(MAKE) -C "$(GRHSIM_FLOW_TEST_WORK)" -j 4 run

.PHONY: check_remove_grhsim_ir test_remove_grhsim_ir_tooling
REMOVE_GRHSIM_IR_AUDIT_REPORT ?= $(CURDIR)/ptmp/remove-grhsim-ir/production-audit.json
check_remove_grhsim_ir:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/check_remove_grhsim_ir.py --build "$(WOLVRIX_BUILD_DIR)" \
		--report "$(REMOVE_GRHSIM_IR_AUDIT_REPORT)" $(if $(strip $(REMOVE_GRHSIM_IR_AUDIT_MODEL)),--model-dir "$(REMOVE_GRHSIM_IR_AUDIT_MODEL)",)

test_remove_grhsim_ir_tooling:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover -s scripts -p test_remove_grhsim_ir_tooling.py

.PHONY: test_grhsim_provenance
test_grhsim_provenance:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover -s scripts -p test_grhsim_provenance.py

.PHONY: test_grhsim_grh_reader
test_grhsim_grh_reader:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover -s scripts -p test_grhsim_grh_reader.py

.PHONY: test_grhsim_execution_counts inspect_remove_grhsim_ir_execution
test_grhsim_execution_counts: generate_grhsim_cpu_st_cpp
	TMPDIR=$(CURDIR)/ptmp/remove-grhsim-ir/build-tmp $(MAKE) -C $(WOLVRIX_BUILD_DIR)/artifacts/grhsim-cpu-st-cpp -j 2 execution-counts-b16 execution-counts-b1024
	PYTHONDONTWRITEBYTECODE=1 WOLVRIX_TEST_BUILD_DIR="$(WOLVRIX_BUILD_DIR)" $(PYTHON) -m unittest discover -s scripts -p test_grhsim_execution_counts.py

REMOVE_GRHSIM_IR_EXECUTION_REPORT ?= $(CURDIR)/ptmp/remove-grhsim-ir/native-execution.json
inspect_remove_grhsim_ir_execution:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/grhsim_execution_counts.py \
		--model-dir "$(REMOVE_GRHSIM_IR_EXECUTION_MODEL)" --run1 "$(REMOVE_GRHSIM_IR_EXECUTION_RUN1)" \
		--run2 "$(REMOVE_GRHSIM_IR_EXECUTION_RUN2)" --report "$(REMOVE_GRHSIM_IR_EXECUTION_REPORT)" \
		$(if $(strip $(REMOVE_GRHSIM_IR_GRAPH)),--graph "$(REMOVE_GRHSIM_IR_GRAPH)",)

.PHONY: inspect_remove_grhsim_ir_graph
REMOVE_GRHSIM_IR_GRAPH_REPORT ?= $(CURDIR)/ptmp/remove-grhsim-ir/graph-census.json
inspect_remove_grhsim_ir_graph:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/grhsim_grh_reader.py --model "$(REMOVE_GRHSIM_IR_GRAPH)" \
		--report "$(REMOVE_GRHSIM_IR_GRAPH_REPORT)" $(if $(strip $(REMOVE_GRHSIM_IR_GRAPH_TOP)),--top "$(REMOVE_GRHSIM_IR_GRAPH_TOP)",)

.PHONY: inspect_remove_grhsim_ir_families
REMOVE_GRHSIM_IR_FAMILY_REPORT ?= $(CURDIR)/ptmp/remove-grhsim-ir/native-families
inspect_remove_grhsim_ir_families:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/grhsim_declared_pack_census.py \
		--post-conversion-json "$(REMOVE_GRHSIM_IR_GRAPH)" --out-dir "$(REMOVE_GRHSIM_IR_FAMILY_REPORT)" \
		$(if $(strip $(REMOVE_GRHSIM_IR_FAMILY_FINAL)),--final-json "$(REMOVE_GRHSIM_IR_FAMILY_FINAL)",) \
		$(if $(strip $(REMOVE_GRHSIM_IR_EXECUTION_MODEL)),--native-model-dir "$(REMOVE_GRHSIM_IR_EXECUTION_MODEL)" --run1 "$(REMOVE_GRHSIM_IR_EXECUTION_RUN1)" --run2 "$(REMOVE_GRHSIM_IR_EXECUTION_RUN2)",) \
		$(if $(strip $(REMOVE_GRHSIM_IR_PACK_REPORT)),--pack-members "$(REMOVE_GRHSIM_IR_PACK_REPORT)",)

.PHONY: inspect_remove_grhsim_ir_pairs
REMOVE_GRHSIM_IR_PAIR_REPORT ?= $(CURDIR)/ptmp/remove-grhsim-ir/native-pairs
inspect_remove_grhsim_ir_pairs:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/grhsim_paired_cone_diff.py \
		--grhsim-final "$(REMOVE_GRHSIM_IR_GRAPH)" --gsim-json "$(REMOVE_GRHSIM_IR_GSIM)" \
		--gsim-sha256 "$(REMOVE_GRHSIM_IR_GSIM_SHA256)" --out-dir "$(REMOVE_GRHSIM_IR_PAIR_REPORT)" \
		$(if $(strip $(REMOVE_GRHSIM_IR_EXECUTION_MODEL)),--model-dir "$(REMOVE_GRHSIM_IR_EXECUTION_MODEL)" --run1 "$(REMOVE_GRHSIM_IR_EXECUTION_RUN1)" --run2 "$(REMOVE_GRHSIM_IR_EXECUTION_RUN2)",)

test_ingest_expression_width:
	mkdir -p $(CURDIR)/ptmp/ingest_width_tmp $(CURDIR)/ptmp/ingest_width_ccache
	TMPDIR=$(CURDIR)/ptmp/ingest_width_tmp CCACHE_DIR=$(CURDIR)/ptmp/ingest_width_ccache $(CMAKE) -S $(WOLVRIX_DIR) -B $(WOLVRIX_BUILD_DIR)
	TMPDIR=$(CURDIR)/ptmp/ingest_width_tmp CCACHE_DIR=$(CURDIR)/ptmp/ingest_width_ccache $(CMAKE) --build $(WOLVRIX_BUILD_DIR) --target ingest-expression-width -j 2
	TMPDIR=$(CURDIR)/ptmp/ingest_width_tmp CCACHE_DIR=$(CURDIR)/ptmp/ingest_width_ccache ctest --test-dir $(WOLVRIX_BUILD_DIR) -R '^ingest-expression-width$$' --output-on-failure

.PHONY: test_ingest_struct_array_write
test_ingest_struct_array_write:
	mkdir -p $(CURDIR)/ptmp/ingest_struct_tmp $(CURDIR)/ptmp/ingest_struct_ccache
	TMPDIR=$(CURDIR)/ptmp/ingest_struct_tmp CCACHE_DIR=$(CURDIR)/ptmp/ingest_struct_ccache $(CMAKE) --build $(WOLVRIX_BUILD_DIR) --target ingest-struct-array-fieldwise -j 2
	TMPDIR=$(CURDIR)/ptmp/ingest_struct_tmp CCACHE_DIR=$(CURDIR)/ptmp/ingest_struct_ccache ctest --test-dir $(WOLVRIX_BUILD_DIR) -R '^ingest-struct-array-fieldwise$$' --output-on-failure

.PHONY: test_grh_register_write
test_grh_register_write:
	mkdir -p $(WOLVRIX_TEST_TMP) $(WOLVRIX_TEST_CCACHE)
	TMPDIR=$(WOLVRIX_TEST_TMP) CCACHE_DIR=$(WOLVRIX_TEST_CCACHE) $(CMAKE) -S $(WOLVRIX_DIR) -B $(WOLVRIX_BUILD_DIR)
	TMPDIR=$(WOLVRIX_TEST_TMP) CCACHE_DIR=$(WOLVRIX_TEST_CCACHE) $(CMAKE) --build $(WOLVRIX_BUILD_DIR) --target transform-mux-tree-fold -j 2
	TMPDIR=$(WOLVRIX_TEST_TMP) CCACHE_DIR=$(WOLVRIX_TEST_CCACHE) ctest --test-dir $(WOLVRIX_BUILD_DIR) -R '^transform-mux-tree-fold$$' --output-on-failure

.PHONY: probe_rob_register_write
probe_rob_register_write:
	mkdir -p $(CURDIR)/ptmp/register_write_tmp $(CURDIR)/ptmp/register_write_ccache
	@if [ "$(SKIP_PY_INSTALL)" != "1" ]; then \
		TMPDIR=$(CURDIR)/ptmp/register_write_tmp PIP_CACHE_DIR=$(CURDIR)/ptmp/register_write_tmp/pip-cache \
		CCACHE_DIR=$(CURDIR)/ptmp/register_write_ccache CMAKE_BUILD_PARALLEL_LEVEL=2 $(MAKE) --no-print-directory py_install; \
	fi
	TMPDIR=$(CURDIR)/ptmp/register_write_tmp PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/probe_rob_register_write.py $(ROB_REGISTER_WRITE_ARGS)

.PHONY: test_array_create
test_array_create:
	mkdir -p $(CURDIR)/ptmp/array-create-tests/tmp $(CURDIR)/ptmp/array-create-tests/ccache
	TMPDIR=$(CURDIR)/ptmp/array-create-tests/tmp CCACHE_DIR=$(CURDIR)/ptmp/array-create-tests/ccache $(CMAKE) -S $(WOLVRIX_DIR) -B $(WOLVRIX_BUILD_DIR)
	TMPDIR=$(CURDIR)/ptmp/array-create-tests/tmp CCACHE_DIR=$(CURDIR)/ptmp/array-create-tests/ccache $(CMAKE) --build $(WOLVRIX_BUILD_DIR) --target array-create-tests transform-verify -j 2
	TMPDIR=$(CURDIR)/ptmp/array-create-tests/tmp CCACHE_DIR=$(CURDIR)/ptmp/array-create-tests/ccache ctest --test-dir $(WOLVRIX_BUILD_DIR) -R '^(array-create-tests|transform-verify)$$' --output-on-failure

.PHONY: test_grhsim_whole_opt
test_grhsim_whole_opt: test_grhsim_transforms

.PHONY: test_grhsim_select_state_stores
test_grhsim_select_state_stores: test_grhsim_nba_schedule

.PHONY: test_grhsim_split_phases
test_grhsim_split_phases: test_grhsim_virtual_partitions

.PHONY: test_transform_simplify
test_transform_simplify:
	mkdir -p $(WOLVRIX_TEST_TMP) $(WOLVRIX_TEST_CCACHE)
	TMPDIR=$(WOLVRIX_TEST_TMP) CCACHE_DIR=$(WOLVRIX_TEST_CCACHE) $(CMAKE) --build $(WOLVRIX_BUILD_DIR) --target transform-simplify -j 2
	TMPDIR=$(WOLVRIX_TEST_TMP) CCACHE_DIR=$(WOLVRIX_TEST_CCACHE) ctest --test-dir $(WOLVRIX_BUILD_DIR) -R '^transform-simplify$$' --output-on-failure

.PHONY: test_transform_dead_code_elim
test_transform_dead_code_elim:
	mkdir -p $(WOLVRIX_TEST_TMP) $(WOLVRIX_TEST_CCACHE)
	TMPDIR=$(WOLVRIX_TEST_TMP) CCACHE_DIR=$(WOLVRIX_TEST_CCACHE) $(CMAKE) --build $(WOLVRIX_BUILD_DIR) --target transform-dead-code-elim -j 2
	TMPDIR=$(WOLVRIX_TEST_TMP) CCACHE_DIR=$(WOLVRIX_TEST_CCACHE) ctest --test-dir $(WOLVRIX_BUILD_DIR) -R '^transform-dead-code-elim$$' --output-on-failure

.PHONY: test_transform_split_static_array
test_transform_split_static_array:
	mkdir -p $(WOLVRIX_TEST_TMP) $(WOLVRIX_TEST_CCACHE)
	TMPDIR=$(WOLVRIX_TEST_TMP) CCACHE_DIR=$(WOLVRIX_TEST_CCACHE) $(CMAKE) -S $(WOLVRIX_DIR) -B $(WOLVRIX_BUILD_DIR)
	TMPDIR=$(WOLVRIX_TEST_TMP) CCACHE_DIR=$(WOLVRIX_TEST_CCACHE) $(CMAKE) --build $(WOLVRIX_BUILD_DIR) --target transform-split-static-array -j 2
	TMPDIR=$(WOLVRIX_TEST_TMP) CCACHE_DIR=$(WOLVRIX_TEST_CCACHE) ctest --test-dir $(WOLVRIX_BUILD_DIR) -R '^transform-split-static-array$$' --output-on-failure

.PHONY: test_transform_remove_singleton_state_axis
test_transform_remove_singleton_state_axis:
	mkdir -p $(WOLVRIX_TEST_TMP) $(WOLVRIX_TEST_CCACHE)
	TMPDIR=$(WOLVRIX_TEST_TMP) CCACHE_DIR=$(WOLVRIX_TEST_CCACHE) $(CMAKE) -S $(WOLVRIX_DIR) -B $(WOLVRIX_BUILD_DIR)
	TMPDIR=$(WOLVRIX_TEST_TMP) CCACHE_DIR=$(WOLVRIX_TEST_CCACHE) $(CMAKE) --build $(WOLVRIX_BUILD_DIR) --target transform-remove-singleton-state-axis -j 2
	TMPDIR=$(WOLVRIX_TEST_TMP) CCACHE_DIR=$(WOLVRIX_TEST_CCACHE) ctest --test-dir $(WOLVRIX_BUILD_DIR) -R '^transform-remove-singleton-state-axis$$' --output-on-failure

.PHONY: test_transform_shape_mapping
test_transform_shape_mapping:
	mkdir -p $(CURDIR)/ptmp/ctest_tmp $(CURDIR)/ptmp/ctest_ccache
	TMPDIR=$(CURDIR)/ptmp/ctest_tmp CCACHE_DIR=$(CURDIR)/ptmp/ctest_ccache $(CMAKE) --build $(WOLVRIX_BUILD_DIR) --target transform-hier-flatten transform-instance-inline transform-redundant-elim -j 2
	TMPDIR=$(CURDIR)/ptmp/ctest_tmp CCACHE_DIR=$(CURDIR)/ptmp/ctest_ccache ctest --test-dir $(WOLVRIX_BUILD_DIR) -R '^transform-(hier-flatten|instance-inline|redundant-elim)$$' --output-on-failure

.PHONY: test_transform_comb_loop_elim
test_transform_comb_loop_elim:
	mkdir -p $(CURDIR)/ptmp/ctest_tmp $(CURDIR)/ptmp/ctest_ccache
	TMPDIR=$(CURDIR)/ptmp/ctest_tmp CCACHE_DIR=$(CURDIR)/ptmp/ctest_ccache $(CMAKE) --build $(WOLVRIX_BUILD_DIR) --target transform-comb-loop-elim -j 2
	TMPDIR=$(CURDIR)/ptmp/ctest_tmp CCACHE_DIR=$(CURDIR)/ptmp/ctest_ccache ctest --test-dir $(WOLVRIX_BUILD_DIR) -R '^transform-comb-loop-elim$$' --output-on-failure

.PHONY: test_transform_memory_read_retime
test_transform_memory_read_retime:
	mkdir -p $(WOLVRIX_TEST_TMP) $(WOLVRIX_TEST_CCACHE)
	TMPDIR=$(WOLVRIX_TEST_TMP) CCACHE_DIR=$(WOLVRIX_TEST_CCACHE) $(CMAKE) --build $(WOLVRIX_BUILD_DIR) --target transform-memory-read-retime -j 2
	TMPDIR=$(WOLVRIX_TEST_TMP) CCACHE_DIR=$(WOLVRIX_TEST_CCACHE) ctest --test-dir $(WOLVRIX_BUILD_DIR) -R '^transform-memory-read-retime$$' --output-on-failure

.PHONY: test_grhsim_event_lowering
test_grhsim_event_lowering: test_grh_to_grhsim test_grhsim_virtual_partitions

.PHONY: test_grhsim_cpu_phases
test_grhsim_cpu_phases: test_grhsim_nba_schedule test_grhsim_cpu_st_cpp

F42_WORK ?= $(CURDIR)/ptmp/firrtl-ingest/F42
F42_TEST_TARGETS := grh-to-grhsim-tests grhsim-virtual-partition-tests grhsim-cpu-st-cpp-tests firrtl-state firrtl-memory
F42_TEST_REGEX := ^(grh-to-grhsim-tests|grhsim-virtual-partition-tests|grhsim-cpu-st-cpp-tests|firrtl-state|firrtl-memory)$$
.PHONY: test_f42_native
test_f42_native:
	@mkdir -p "$(F42_WORK)/tmp" "$(F42_WORK)/ccache"
	@set -o pipefail; TMPDIR="$(F42_WORK)/tmp" CCACHE_DIR="$(F42_WORK)/ccache" $(CMAKE) -S "$(WOLVRIX_DIR)" -B "$(WOLVRIX_BUILD_DIR)" 2>&1 | tee "$(F42_WORK)/configure.log"
	@set -o pipefail; ulimit -v 12582912; TMPDIR="$(F42_WORK)/tmp" CCACHE_DIR="$(F42_WORK)/ccache" $(CMAKE) --build "$(WOLVRIX_BUILD_DIR)" --target $(F42_TEST_TARGETS) -j 2 2>&1 | tee "$(F42_WORK)/native-build.log"
	@set -o pipefail; TMPDIR="$(F42_WORK)/tmp" ctest --test-dir "$(WOLVRIX_BUILD_DIR)" -R '$(F42_TEST_REGEX)' --output-on-failure 2>&1 | tee "$(F42_WORK)/native-test.log"

.PHONY: test_grhsim_cpu_stores
test_grhsim_cpu_stores: test_grhsim_nba_schedule test_grhsim_cpu_st_cpp

.PHONY: test_grhsim_cpu_phase_emit
.PHONY: test_array_create_cpu
test_array_create_cpu: test_grhsim_cpu_st_cpp

test_grhsim_cpu_phase_emit: test_grhsim_cpu_st_cpp

.PHONY: analyze_grhsim_cpu_profile
analyze_grhsim_cpu_profile:
	$(PYTHON) $(CURDIR)/scripts/grhsim_cpu_profile.py --profile "$(GRHSIM_CPU_PROFILE)" --binary "$(GRHSIM_CPU_PROFILE_BINARY)" --model "$(GRHSIM_CPU_PROFILE_MODEL)" --expected-samples "$(GRHSIM_CPU_PROFILE_SAMPLES)" $(if $(GRHSIM_CPU_PROFILE_TOP),--top "$(GRHSIM_CPU_PROFILE_TOP)",) $(if $(GRHSIM_CPU_PROFILE_JSON),--output-json "$(GRHSIM_CPU_PROFILE_JSON)",)

.PHONY: test_grhsim_cpu_profile
test_grhsim_cpu_profile:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover -s scripts -p test_grhsim_cpu_profile.py

.PHONY: analyze_grhsim_pc_costs
analyze_grhsim_pc_costs:
	@test -n "$(GRHSIM_PC_SUMMARY)" -a -n "$(GRHSIM_PC_BINARY)" -a -n "$(GRHSIM_PC_OUTPUT)" || { echo "Set GRHSIM_PC_SUMMARY, GRHSIM_PC_BINARY and GRHSIM_PC_OUTPUT"; exit 1; }
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/grhsim_pc_costs.py \
		--summary "$(GRHSIM_PC_SUMMARY)" --binary "$(GRHSIM_PC_BINARY)" \
		--output "$(GRHSIM_PC_OUTPUT)" $(if $(GRHSIM_PC_PROFILE),--profile "$(GRHSIM_PC_PROFILE)",) \
		$(if $(GRHSIM_PC_TOP),--top "$(GRHSIM_PC_TOP)",) \
		$(if $(GRHSIM_PC_FOCUS_SYMBOL),--focus-symbol '$(GRHSIM_PC_FOCUS_SYMBOL)',) \
		$(if $(GRHSIM_PC_CONSTANT_REPORT),--constant-report "$(GRHSIM_PC_CONSTANT_REPORT)",) \
		$(if $(filter 1,$(GRHSIM_PC_SKIP_DISASSEMBLY)),--skip-disassembly,) \
		$(if $(filter 1,$(GRHSIM_PC_CONSTANT_CONTROL_SCAN)),--constant-control-scan,)

.PHONY: test_grhsim_module_attribution
test_grhsim_module_attribution:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover -s scripts -p test_grhsim_module_attribution.py
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/grhsim_module_attribution.py --selftest

.PHONY: profile_grhsim_ir
profile_grhsim_ir:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/profile_grhsim_ir.py --flow "$(GRHSIM_IR_PROFILE_FLOW)" --output "$(GRHSIM_IR_PROFILE_OUTPUT)" --baseline-seconds "$(GRHSIM_IR_PROFILE_BASELINE_SECONDS)" --expected-endpoint "$(GRHSIM_BENCH_EXPECTED_ENDPOINT)"

.PHONY: reemit_grhsim
GRHSIM_REEMIT_MAX_FUNCTION_LINES ?=
GRHSIM_REEMIT_MAX_TU_BYTES ?= 1048576
GRHSIM_REEMIT_MAX_OUTPUT_FILE_BYTES ?= 4294967296
GRHSIM_REEMIT_INSPECTION_ARTIFACTS ?= 1
reemit_grhsim: $(if $(filter 1,$(SKIP_PY_INSTALL)),,py_install)
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/reemit_grhsim.py \
		--model "$(GRHSIM_REEMIT_MODEL)" --flow "$(GRHSIM_REEMIT_FLOW)" \
		$(if $(strip $(GRHSIM_REEMIT_MAX_FUNCTION_LINES)),--max-function-lines "$(GRHSIM_REEMIT_MAX_FUNCTION_LINES)",) \
		--max-tu-bytes "$(GRHSIM_REEMIT_MAX_TU_BYTES)" \
		--max-output-file-bytes "$(GRHSIM_REEMIT_MAX_OUTPUT_FILE_BYTES)" \
		$(grhsim_cpp_switches) \
		$(if $(filter 0,$(GRHSIM_REEMIT_INSPECTION_ARTIFACTS)),--no-inspection-artifacts,) \
		$(if $(filter 1,$(GRHSIM_REEMIT_EXECUTION_COUNTERS)),--execution-counters,) \
		$(if $(filter 1,$(GRHSIM_REEMIT_OVERWRITE)),--overwrite,) \
		$(if $(filter 1,$(GRHSIM_REEMIT_CHECKPOINT_ONLY)),--checkpoint-only,) \
		$(if $(strip $(GRHSIM_REEMIT_MAX_SUPERNODE_NODES)),--max-supernode-nodes $(GRHSIM_REEMIT_MAX_SUPERNODE_NODES),) \
		$(if $(filter 1,$(GRHSIM_REEMIT_ISOLATE_RISING_CALLS)),--isolate-rising-calls,) \
		$(if $(filter 1,$(GRHSIM_REEMIT_GROUP_NEXT_STATE)),--group-next-state,$(if $(filter 0,$(GRHSIM_REEMIT_GROUP_NEXT_STATE)),--no-group-next-state,)) \
		$(if $(filter 1,$(GRHSIM_REEMIT_CHANGE_DRIVEN_SYSTEM_TASKS)),--change-driven-system-tasks,$(if $(filter 0,$(GRHSIM_REEMIT_CHANGE_DRIVEN_SYSTEM_TASKS)),--no-change-driven-system-tasks,)) \
		$(if $(strip $(GRHSIM_REEMIT_MERGE_WHEN_SIZE)),--merge-when-size $(GRHSIM_REEMIT_MERGE_WHEN_SIZE),) \
		$(if $(strip $(GRHSIM_REEMIT_MERGE_TRACE)),--merge-trace "$(abspath $(GRHSIM_REEMIT_MERGE_TRACE))",)

.PHONY: grhsim_tu_trace
# Diagnostic: compile ONE generated model TU with -ftime-trace to locate the
# -O3 hot pass. GRHSIM_TRACE_TU = path to grhsim_SimTop_tuN.cpp; artifacts
# (object + trace json) land in ptmp/grhsim-tu-trace/.
grhsim_tu_trace:
	@test -n "$(GRHSIM_TRACE_TU)" && test -f "$(GRHSIM_TRACE_TU)" || { echo "[FAIL] set GRHSIM_TRACE_TU=<model dir>/grhsim_SimTop_tuN.cpp"; exit 1; }
	@mkdir -p ptmp/grhsim-tu-trace
	cd "$(dir $(GRHSIM_TRACE_TU))" && $${CXX:-clang++} -std=c++20 -O3 $(GRHSIM_TRACE_FLAGS) -ftime-trace -c "$(notdir $(GRHSIM_TRACE_TU))" -o "$(CURDIR)/ptmp/grhsim-tu-trace/$(notdir $(GRHSIM_TRACE_TU)).o"
	@mv "$(CURDIR)/ptmp/grhsim-tu-trace/$(notdir $(GRHSIM_TRACE_TU)).json" "$(CURDIR)/ptmp/grhsim-tu-trace/$(notdir $(GRHSIM_TRACE_TU) .cpp).json" 2>/dev/null || true
	@ls -la ptmp/grhsim-tu-trace/

GRHSIM_BENCH_CPU ?= 2
GRHSIM_BENCH_PAIRS ?= 3
GRHSIM_BENCH_MAKE_TARGET ?= run_xs_grhsim_emu
GRHSIM_BENCH_BUILD_VAR ?= XS_GRHSIM_BUILD
GRHSIM_BENCH_EMU_RELPATH ?= emu/emu
GRHSIM_BENCH_EXPECTED_ENDPOINT ?= 238535,99996,100001,0x80000cde
GRHSIM_BENCH_PERF_STAT ?= 0
.PHONY: benchmark_grhsim_ir
benchmark_grhsim_ir:
	$(PYTHON) scripts/benchmark_grhsim_ir.py --old "$(GRHSIM_BENCH_OLD)" --new "$(GRHSIM_BENCH_NEW)" \
		--output "$(GRHSIM_BENCH_OUTPUT)" --cpu "$(GRHSIM_BENCH_CPU)" \
		--pairs "$(GRHSIM_BENCH_PAIRS)" --baseline-seconds "$(GRHSIM_BENCH_BASELINE_SECONDS)" \
		--make-target "$(GRHSIM_BENCH_MAKE_TARGET)" --build-var "$(GRHSIM_BENCH_BUILD_VAR)" \
		--emu-relpath "$(GRHSIM_BENCH_EMU_RELPATH)" --expected-endpoint "$(GRHSIM_BENCH_EXPECTED_ENDPOINT)" \
		$(if $(filter 1,$(GRHSIM_BENCH_PERF_STAT)),--perf-stat,)

.PHONY: test_benchmark_grhsim_ir
test_benchmark_grhsim_ir:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover -s scripts -p test_benchmark_grhsim_ir.py

.PHONY: test_xs_workflow
test_xs_workflow:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover -s scripts -p test_xs_workflow.py

.PHONY: test_xs_firrtl_workflow test_xs_grhsim_reset
test_xs_grhsim_reset:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover -s scripts -p 'test_xs_grhsim_reset.py'

test_xs_firrtl_workflow: $(if $(filter 1,$(SKIP_PY_INSTALL)),,py_install)
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover -s scripts -p 'test_xs_firrtl*.py'

F24_ACTIVATION_GSIM_MODEL ?= $(CURDIR)/ptmp/firrtl-ingest/F24/gsim-current-full/build/default-xiangshan/model
F24_ACTIVATION_NATIVE_STATS ?=
F24_ACTIVATION_EVIDENCE ?=
F24_ACTIVATION_OUTPUT ?= $(CURDIR)/ptmp/firrtl-ingest/F24/activation-audit/gsim-scalar-edges.json
.PHONY: analyze_f24_activation_edges test_f24_activation_edges
analyze_f24_activation_edges:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/analyze_f24_activation_edges.py \
		--gsim-model "$(abspath $(F24_ACTIVATION_GSIM_MODEL))" --graph "$(XS_SIM_TOP)" \
		$(if $(strip $(F24_ACTIVATION_NATIVE_STATS)),--native-activation-stats "$(abspath $(F24_ACTIVATION_NATIVE_STATS))",) \
		$(if $(strip $(F24_ACTIVATION_EVIDENCE)),--same-input-evidence "$(abspath $(F24_ACTIVATION_EVIDENCE))",) \
		--output "$(abspath $(F24_ACTIVATION_OUTPUT))"

test_f24_activation_edges:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover -s scripts -p 'test_analyze_f24_activation_edges.py'

XS_FIRRTL_COMPARE_WORK ?= $(CURDIR)/ptmp/firrtl-ingest/F10/components
XS_FIRRTL_COMPARE_SV_DIR ?= $(abspath $(XS_RTL_BUILD))/rtl
XS_FIRRTL_COMPARE_TOPS ?= RenameTable sram_array_1p128x138m69s1h0l1b_icache_meta Rob
XS_FIRRTL_COMPARE_CYCLES ?= 10000
XS_FIRRTL_COMPARE_EXTRA_ARGS ?=
XS_FIRRTL_COMPARE_ARGS = --firrtl "$(abspath $(XS_FIRRTL_INPUT))" \
	--sv-dir "$(XS_FIRRTL_COMPARE_SV_DIR)" --output "$(XS_FIRRTL_COMPARE_WORK)" \
	--cycles "$(XS_FIRRTL_COMPARE_CYCLES)" \
	$(foreach top,$(XS_FIRRTL_COMPARE_TOPS),--top "$(top)") \
	$(foreach dir,$(XS_FIRRTL_INCLUDE_DIRS),--include-dir "$(dir)") \
	$(XS_FIRRTL_COMPARE_EXTRA_ARGS)
.PHONY: generate_xs_firrtl_compare xs_firrtl_compare_drivers xs_firrtl_compare_trace test_xs_firrtl_components run_xs_firrtl_components
generate_xs_firrtl_compare: $(if $(filter 1,$(SKIP_PY_INSTALL)),,py_install)
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/xs_firrtl_compare.py generate $(XS_FIRRTL_COMPARE_ARGS)
xs_firrtl_compare_drivers:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/xs_firrtl_compare.py drivers $(XS_FIRRTL_COMPARE_ARGS)
xs_firrtl_compare_trace:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/xs_firrtl_compare.py trace-activity $(XS_FIRRTL_COMPARE_ARGS)
.PHONY: xs_firrtl_compare_observe
xs_firrtl_compare_observe:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/xs_firrtl_compare.py observe-sv $(XS_FIRRTL_COMPARE_ARGS)
.PHONY: xs_firrtl_compare_observe_audit
xs_firrtl_compare_observe_audit:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/xs_firrtl_compare.py audit-sv-observation $(XS_FIRRTL_COMPARE_ARGS)
.PHONY: xs_firrtl_compare_prefix
xs_firrtl_compare_prefix:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/xs_firrtl_compare.py compare-prefix $(XS_FIRRTL_COMPARE_ARGS)
.PHONY: xs_firrtl_compare_inputs_audit
xs_firrtl_compare_inputs_audit:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/xs_firrtl_compare.py audit-inputs $(XS_FIRRTL_COMPARE_ARGS)
.PHONY: xs_firrtl_compare_rob_oob_audit
xs_firrtl_compare_rob_oob_audit:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/xs_firrtl_rob_oob_audit.py --work "$(XS_FIRRTL_COMPARE_WORK)/Rob" --firrtl "$(XS_FIRRTL_INPUT)" --sv-dir "$(XS_FIRRTL_COMPARE_SV_DIR)"
.PHONY: xs_firrtl_compare_defined
xs_firrtl_compare_defined:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/xs_firrtl_rob_oob_audit.py --defined-comparison --work "$(XS_FIRRTL_COMPARE_WORK)/Rob" --firrtl "$(XS_FIRRTL_INPUT)" --sv-dir "$(XS_FIRRTL_COMPARE_SV_DIR)"
test_xs_firrtl_components: generate_xs_firrtl_compare
	$(MAKE) --no-print-directory run_xs_firrtl_components
run_xs_firrtl_components:
	$(MAKE) --no-print-directory -C "$(XS_FIRRTL_COMPARE_WORK)" -f run.mk run

XS_FIRRTL_REPLACER_WORK ?= $(CURDIR)/ptmp/firrtl-ingest/F10/replacer
XS_FIRRTL_REPLACER_ARGS = --firrtl "$(abspath $(XS_FIRRTL_INPUT))" \
	--sv-dir "$(XS_FIRRTL_COMPARE_SV_DIR)" --output "$(XS_FIRRTL_REPLACER_WORK)" \
	$(foreach dir,$(XS_FIRRTL_INCLUDE_DIRS),--include-dir "$(dir)")
.PHONY: test_xs_firrtl_replacer_oracle generate_xs_firrtl_replacer xs_firrtl_replacer_drivers test_xs_firrtl_replacer run_xs_firrtl_replacer analyze_xs_firrtl_replacer monitor_xs_firrtl_replacer
test_xs_firrtl_replacer_oracle:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover -s scripts -p test_xs_firrtl_replacer.py
generate_xs_firrtl_replacer:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/xs_firrtl_replacer.py generate $(XS_FIRRTL_REPLACER_ARGS)
xs_firrtl_replacer_drivers:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/xs_firrtl_replacer.py drivers $(XS_FIRRTL_REPLACER_ARGS)
test_xs_firrtl_replacer: generate_xs_firrtl_replacer
	$(MAKE) --no-print-directory run_xs_firrtl_replacer
run_xs_firrtl_replacer:
	$(MAKE) --no-print-directory -C "$(XS_FIRRTL_REPLACER_WORK)" -f run.mk run
analyze_xs_firrtl_replacer:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/xs_firrtl_replacer.py diagnose --output "$(XS_FIRRTL_REPLACER_WORK)"
monitor_xs_firrtl_replacer:
	$(MAKE) --no-print-directory -C "$(XS_FIRRTL_REPLACER_WORK)/verilator" -f run.mk monitor
.PHONY: test_xs_firrtl_replacer_noopt
test_xs_firrtl_replacer_noopt:
	$(MAKE) --no-print-directory -C "$(XS_FIRRTL_REPLACER_WORK)/verilator" -f run.mk run-noopt
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/xs_firrtl_replacer.py compare-noopt --output "$(XS_FIRRTL_REPLACER_WORK)"
	$(MAKE) --no-print-directory analyze_xs_firrtl_replacer
.PHONY: xs_firrtl_replacer_minimal_inputs test_xs_firrtl_replacer_minimal
xs_firrtl_replacer_minimal_inputs:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/xs_firrtl_replacer.py minimal --output "$(XS_FIRRTL_REPLACER_WORK)"
test_xs_firrtl_replacer_minimal: xs_firrtl_replacer_minimal_inputs
	$(MAKE) --no-print-directory -C "$(XS_FIRRTL_REPLACER_WORK)/minimal" -f run.mk run
XS_FIRRTL_REFERENCE_WORK ?= $(CURDIR)/ptmp/firrtl-ingest/F10/reference-noopt
XS_FIRRTL_REFERENCE_LANGUAGE ?=
.PHONY: capture_xs_firrtl_reference_identity capture_xs_firrtl_reference_result
capture_xs_firrtl_reference_identity:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/xs_firrtl_replacer.py reference-identity \
		--firrtl "$(abspath $(XS_FIRRTL_INPUT))" --sv-dir "$(XS_FIRRTL_COMPARE_SV_DIR)" \
		--output "$(XS_FIRRTL_REFERENCE_WORK)" --reference-vflags "$(XS_SIM_VFLAGS)" \
		$(foreach dir,$(XS_FIRRTL_INCLUDE_DIRS),--include-dir "$(dir)") \
		$(if $(strip $(XS_FIRRTL_REFERENCE_LANGUAGE)),--reference-language "$(XS_FIRRTL_REFERENCE_LANGUAGE)",)
capture_xs_firrtl_reference_result:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/xs_firrtl_replacer.py reference-result --output "$(XS_FIRRTL_REFERENCE_WORK)"

# ---------------------------------------------------------------------------
# Native work/cost comparison between the GrhSIM-IR emu and the gsim emu on the
# 100k CoreMark caliber (perf stat 3+3, icache/TLB group, no-difftest net work,
# perf record symbol attribution). All runs are perf-instrumented diagnostics;
# their Host times are recorded but never mixed into performance baselines.
GRHSIM_NATIVE_IR_FLOW ?=
GRHSIM_NATIVE_GSIM_BUILD ?= $(XS_GSIM_PGO_BUILD)
GRHSIM_NATIVE_OUTPUT ?=
GRHSIM_NATIVE_PAIRS ?= 3
GRHSIM_NATIVE_IR_BASELINE_SECONDS ?= 55.864333
GRHSIM_NATIVE_GSIM_BASELINE_SECONDS ?= 27.376
.PHONY: analyze_grhsim_native_work
analyze_grhsim_native_work:
	@test -n "$(GRHSIM_NATIVE_IR_FLOW)" || { echo "[FAIL] set GRHSIM_NATIVE_IR_FLOW=<grhsim-ir flow dir>"; exit 1; }
	@test -n "$(GRHSIM_NATIVE_OUTPUT)" || { echo "[FAIL] set GRHSIM_NATIVE_OUTPUT=<new dir under ptmp>"; exit 1; }
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/grhsim_native_work_compare.py \
		--ir-flow "$(GRHSIM_NATIVE_IR_FLOW)" --gsim-build "$(GRHSIM_NATIVE_GSIM_BUILD)" \
		--output "$(GRHSIM_NATIVE_OUTPUT)" --pairs "$(GRHSIM_NATIVE_PAIRS)" \
		--ir-baseline-seconds "$(GRHSIM_NATIVE_IR_BASELINE_SECONDS)" \
		--gsim-baseline-seconds "$(GRHSIM_NATIVE_GSIM_BASELINE_SECONDS)" \
		$(if $(GRHSIM_NATIVE_PASSES),--passes "$(GRHSIM_NATIVE_PASSES)",)

.PHONY: test_grhsim_native_work_compare
test_grhsim_native_work_compare:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover -s scripts -p test_grhsim_native_work_compare.py

# gsim native runtime-profile calibers + two-sided dynOps factor decomposition
# (NO00008). Requires a gsim-rtprof build (make xs_gsim_emu_rtprof). Runs the
# diagnostic emu twice through run_xs_gsim_emu with EMU_RUNTIME_PROFILE injected
# via XS_EMU_PREFIX; counts are deterministic and must be bit-identical.
GSIM_RTPROF_IR_DYN_LOG ?=
GSIM_RTPROF_OUTPUT ?=
GSIM_RTPROF_RUNS ?= 2
GSIM_RTPROF_CUTOFF ?= 300
.PHONY: analyze_gsim_runtime_profile
analyze_gsim_runtime_profile:
	@test -n "$(GSIM_RTPROF_IR_DYN_LOG)" || { echo "[FAIL] set GSIM_RTPROF_IR_DYN_LOG=<archived grhsim-dyn emu log>"; exit 1; }
	@test -n "$(GSIM_RTPROF_OUTPUT)" || { echo "[FAIL] set GSIM_RTPROF_OUTPUT=<new dir under ptmp>"; exit 1; }
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/gsim_runtime_profile_compare.py \
		--gsim-build "$(XS_GSIM_RTPROF_BUILD)" \
		--anchor-model "$(XS_GSIM_PGO_BUILD)/gsim-compile/model" \
		--ir-dyn-log "$(GSIM_RTPROF_IR_DYN_LOG)" \
		--output "$(GSIM_RTPROF_OUTPUT)" \
		--runs "$(GSIM_RTPROF_RUNS)" --cutoff "$(GSIM_RTPROF_CUTOFF)"

.PHONY: test_gsim_runtime_profile_compare
test_gsim_runtime_profile_compare:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover -s scripts -p test_gsim_runtime_profile_compare.py

# NO00012 per-value change-rate profile + monitored-set activation economics +
# wide-value cost baseline (diagnostic). Consumes the two diagnostic run logs
# from the dyn+vchg build (ptmp/no00012_vchg_profile_20260925/dyn_flow.sh),
# the mapped checkpoint, and the generated model dir of the diagnostic build.
GRHSIM_VCHG_MODEL ?=
GRHSIM_VCHG_RUN1 ?=
GRHSIM_VCHG_RUN2 ?=
GRHSIM_VCHG_GEN_MODEL ?=
GRHSIM_VCHG_OUTPUT ?=
.PHONY: analyze_grhsim_vchg_profile
analyze_grhsim_vchg_profile:
	@test -n "$(GRHSIM_VCHG_MODEL)" || { echo "[FAIL] set GRHSIM_VCHG_MODEL=<mapped checkpoint json>"; exit 1; }
	@test -n "$(GRHSIM_VCHG_RUN1)" || { echo "[FAIL] set GRHSIM_VCHG_RUN1=<run1 emu log>"; exit 1; }
	@test -n "$(GRHSIM_VCHG_RUN2)" || { echo "[FAIL] set GRHSIM_VCHG_RUN2=<run2 emu log>"; exit 1; }
	@test -n "$(GRHSIM_VCHG_GEN_MODEL)" || { echo "[FAIL] set GRHSIM_VCHG_GEN_MODEL=<generated model dir>"; exit 1; }
	@test -n "$(GRHSIM_VCHG_OUTPUT)" || { echo "[FAIL] set GRHSIM_VCHG_OUTPUT=<new dir under ptmp>"; exit 1; }
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/grhsim_vchg_profile.py \
		--model "$(GRHSIM_VCHG_MODEL)" \
		--run1 "$(GRHSIM_VCHG_RUN1)" --run2 "$(GRHSIM_VCHG_RUN2)" \
		--gen-model "$(GRHSIM_VCHG_GEN_MODEL)" \
		--output "$(GRHSIM_VCHG_OUTPUT)"

.PHONY: test_grhsim_vchg_profile
test_grhsim_vchg_profile:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover -s scripts -p test_grhsim_vchg_profile.py

.PHONY: analyze_grhsim_localization
analyze_grhsim_localization:
	@$(PYTHON) scripts/grhsim_localization_stats.py --flow "$(GRHSIM_LOCALIZATION_FLOW)" \
		--state-suffix '$(GRHSIM_LOCALIZATION_STATE_SUFFIX)' $(if $(filter 1,$(GRHSIM_LOCALIZATION_DEAD_CONES)),--dead-cones-only,)

# Codegen probe: compile one emitted model translation unit into an analysis
# directory. Pass the retained model PCH to match its production header setup.
GRHSIM_PROBE_MODEL ?= $(XS_GRHSIM_BUILD_ABS)/model
GRHSIM_PROBE_MODE ?= asm
GRHSIM_PROBE_CXXFLAGS ?= -std=c++20 -O3 -march=native -fno-strict-aliasing -DWOLVRIX_GRHSIM_PERF=0 -DWOLVRIX_GRHSIM_SN_TIMING=0
GRHSIM_PROBE_PCH ?=
.PHONY: probe_grhsim_ir_codegen
probe_grhsim_ir_codegen:
	@test -n "$(GRHSIM_PROBE_SRC)" || { echo "[FAIL] set GRHSIM_PROBE_SRC=<model cpp>"; exit 1; }
	@test -n "$(GRHSIM_PROBE_OUT)" || { echo "[FAIL] set GRHSIM_PROBE_OUT=<output dir>"; exit 1; }
	@mkdir -p "$(GRHSIM_PROBE_OUT)"
	@out="$(GRHSIM_PROBE_OUT)/$$(basename "$(GRHSIM_PROBE_SRC)" .cpp).$(if $(filter asm,$(GRHSIM_PROBE_MODE)),s,o)"; \
	echo "[PROBE] $(CXX) $(GRHSIM_PROBE_CXXFLAGS) $(if $(GRHSIM_PROBE_PCH),-include-pch $(GRHSIM_PROBE_PCH),) -I$(GRHSIM_PROBE_MODEL) $(GRHSIM_PROBE_SRC) -> $$out"; \
	if [ "$(GRHSIM_PROBE_MODE)" = "asm" ]; then \
		$(CXX) $(GRHSIM_PROBE_CXXFLAGS) $(if $(GRHSIM_PROBE_PCH),-include-pch "$(GRHSIM_PROBE_PCH)",) -I"$(GRHSIM_PROBE_MODEL)" -S "$(GRHSIM_PROBE_SRC)" -o "$$out"; \
	else \
		$(CXX) $(GRHSIM_PROBE_CXXFLAGS) $(if $(GRHSIM_PROBE_PCH),-include-pch "$(GRHSIM_PROBE_PCH)",) -I"$(GRHSIM_PROBE_MODEL)" -c "$(GRHSIM_PROBE_SRC)" -o "$$out"; \
	fi

.PHONY: analyze_grhsim_predicates
analyze_grhsim_predicates:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/grhsim_predicate_stats.py --model "$(GRHSIM_PREDICATE_MODEL)" $(if $(GRHSIM_PREDICATE_REFERENCE),--reference "$(GRHSIM_PREDICATE_REFERENCE)",)

.PHONY: analyze_grhsim_state_reads
analyze_grhsim_state_reads:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/grhsim_state_read_stats.py --model "$(GRHSIM_STATE_READ_MODEL)" $(if $(GRHSIM_STATE_READ_REFERENCE),--reference "$(GRHSIM_STATE_READ_REFERENCE)",) $(if $(filter 1,$(GRHSIM_STATE_READ_NOTIFY)),--notify,) $(if $(filter 1,$(GRHSIM_STATE_READ_PROJECTED_ONLY)),--projected-only,) $(if $(filter 1,$(GRHSIM_STATE_READ_FEEDBACK)),--feedback,) $(if $(filter 1,$(GRHSIM_STATE_READ_PACK)),--pack-states,) $(if $(filter 1,$(GRHSIM_STATE_READ_SUMMARY)),--summary-only,)

.PHONY: analyze_grhsim_compute_storage
analyze_grhsim_compute_storage:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/grhsim_compute_storage_stats.py --model "$(GRHSIM_COMPUTE_STORAGE_MODEL)" $(if $(GRHSIM_COMPUTE_STORAGE_REFERENCE),--reference "$(GRHSIM_COMPUTE_STORAGE_REFERENCE)",)

.PHONY: analyze_grhsim_mux_fusion
analyze_grhsim_mux_fusion:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/grhsim_mux_fusion_stats.py --model "$(GRHSIM_MUX_FUSION_MODEL)" $(if $(GRHSIM_MUX_FUSION_REFERENCE),--reference "$(GRHSIM_MUX_FUSION_REFERENCE)",)

.PHONY: analyze_grhsim_op_mix
analyze_grhsim_op_mix:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/grhsim_op_mix_stats.py --model "$(GRHSIM_OP_MIX_MODEL)" $(if $(GRHSIM_OP_MIX_TOP),--top "$(GRHSIM_OP_MIX_TOP)",)

.PHONY: analyze_grhsim_dynamic
analyze_grhsim_dynamic:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/grhsim_dynamic_stats.py --log "$(GRHSIM_DYNAMIC_LOG)" --model "$(GRHSIM_DYNAMIC_MODEL)"

.PHONY: analyze_grhsim_cone_guard
analyze_grhsim_cone_guard:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/grhsim_cone_guard_census.py --model "$(GRHSIM_CONE_MODEL)" $(if $(GRHSIM_CONE_DYNLOG),--dynlog "$(GRHSIM_CONE_DYNLOG)",) $(if $(GRHSIM_CONE_SAMPLES),--samples "$(GRHSIM_CONE_SAMPLES)",) $(if $(GRHSIM_CONE_OUT),--out "$(GRHSIM_CONE_OUT)",)

.PHONY: analyze_grhsim_migration_census
analyze_grhsim_migration_census:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/grhsim_migration_census.py --model "$(GRHSIM_MIGRATION_MODEL)" $(if $(GRHSIM_MIGRATION_RUN),--run "$(GRHSIM_MIGRATION_RUN)",) --output "$(GRHSIM_MIGRATION_OUTPUT)" $(if $(GRHSIM_MIGRATION_CYCLES),--cycles "$(GRHSIM_MIGRATION_CYCLES)",)

.PHONY: test_grhsim_migration_census
test_grhsim_migration_census:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover -s scripts -p test_grhsim_migration_census.py

.PHONY: analyze_grhsim_migration
analyze_grhsim_migration:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/grhsim_migration_gates.py \
		--old-model "$(GRHSIM_MIGRATION_OLD_MODEL)" --new-model "$(GRHSIM_MIGRATION_NEW_MODEL)" \
		$(if $(GRHSIM_MIGRATION_BASELINE_RUN),--baseline-run "$(GRHSIM_MIGRATION_BASELINE_RUN)",) \
		$(if $(GRHSIM_MIGRATION_RUN1),--run1 "$(GRHSIM_MIGRATION_RUN1)",) \
		$(if $(GRHSIM_MIGRATION_RUN2),--run2 "$(GRHSIM_MIGRATION_RUN2)",) \
		$(if $(GRHSIM_MIGRATION_SHRINK_MIN),--shrink-min "$(GRHSIM_MIGRATION_SHRINK_MIN)",) \
		--output "$(GRHSIM_MIGRATION_OUTPUT)"

.PHONY: test_grhsim_migration_gates
test_grhsim_migration_gates:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover -s scripts -p test_grhsim_migration_gates.py

.PHONY: analyze_grhsim_demonitor_census
analyze_grhsim_demonitor_census:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/grhsim_demonitor_census.py --model "$(GRHSIM_DEMONITOR_MODEL)" $(if $(GRHSIM_DEMONITOR_RUN),--run "$(GRHSIM_DEMONITOR_RUN)",) --output "$(GRHSIM_DEMONITOR_OUTPUT)" $(if $(GRHSIM_DEMONITOR_CYCLES),--cycles "$(GRHSIM_DEMONITOR_CYCLES)",)

.PHONY: test_grhsim_demonitor_census
test_grhsim_demonitor_census:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover -s scripts -p test_grhsim_demonitor_census.py

.PHONY: analyze_grhsim_demonitor
analyze_grhsim_demonitor:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/grhsim_demonitor_gates.py \
		--old-model "$(GRHSIM_DEMONITOR_OLD_MODEL)" --new-model "$(GRHSIM_DEMONITOR_NEW_MODEL)" \
		$(if $(GRHSIM_DEMONITOR_BASELINE_RUN),--baseline-run "$(GRHSIM_DEMONITOR_BASELINE_RUN)",) \
		$(if $(GRHSIM_DEMONITOR_RUN1),--run1 "$(GRHSIM_DEMONITOR_RUN1)",) \
		$(if $(GRHSIM_DEMONITOR_RUN2),--run2 "$(GRHSIM_DEMONITOR_RUN2)",) \
		$(if $(GRHSIM_DEMONITOR_SHRINK_FRAC),--shrink-frac "$(GRHSIM_DEMONITOR_SHRINK_FRAC)",) \
		--output "$(GRHSIM_DEMONITOR_OUTPUT)"

.PHONY: test_grhsim_demonitor_gates
test_grhsim_demonitor_gates:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover -s scripts -p test_grhsim_demonitor_gates.py

.PHONY: analyze_grhsim_edgecomplete_census
analyze_grhsim_edgecomplete_census:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/grhsim_edgecomplete_census.py --model "$(GRHSIM_EDGECOMPLETE_MODEL)" $(if $(GRHSIM_EDGECOMPLETE_RUN),--run "$(GRHSIM_EDGECOMPLETE_RUN)",) --output "$(GRHSIM_EDGECOMPLETE_OUTPUT)" $(if $(GRHSIM_EDGECOMPLETE_PROFILE),--profile-output "$(GRHSIM_EDGECOMPLETE_PROFILE)",) $(if $(GRHSIM_EDGECOMPLETE_CYCLES),--cycles "$(GRHSIM_EDGECOMPLETE_CYCLES)",)

.PHONY: test_grhsim_edgecomplete_census
test_grhsim_edgecomplete_census:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover -s scripts -p test_grhsim_edgecomplete_census.py

.PHONY: analyze_grhsim_edgecomplete
analyze_grhsim_edgecomplete:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/grhsim_edgecomplete_gates.py \
		$(if $(filter 1,$(GRHSIM_CHECKPOINT_ALLOW_SOURCE_RENUMBER)),--allow-grh-source-renumber,) \
		--old-model "$(GRHSIM_EDGECOMPLETE_OLD_MODEL)" --new-model "$(GRHSIM_EDGECOMPLETE_NEW_MODEL)" \
		--baseline-run "$(GRHSIM_EDGECOMPLETE_BASELINE_RUN)" \
		$(if $(GRHSIM_EDGECOMPLETE_RUN1),--run1 "$(GRHSIM_EDGECOMPLETE_RUN1)",) \
		$(if $(GRHSIM_EDGECOMPLETE_RUN2),--run2 "$(GRHSIM_EDGECOMPLETE_RUN2)",) \
		--output "$(GRHSIM_EDGECOMPLETE_OUTPUT)"

.PHONY: test_grhsim_edgecomplete_gates
test_grhsim_edgecomplete_gates:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover -s scripts -p test_grhsim_edgecomplete_gates.py

.PHONY: analyze_grhsim_migrate_ec_census
analyze_grhsim_migrate_ec_census:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/grhsim_migrate_ec_census.py --model "$(GRHSIM_MIGRATE_EC_MODEL)" $(if $(GRHSIM_MIGRATE_EC_RUN),--run "$(GRHSIM_MIGRATE_EC_RUN)",) --output "$(GRHSIM_MIGRATE_EC_OUTPUT)" $(if $(GRHSIM_MIGRATE_EC_PROFILE),--profile-output "$(GRHSIM_MIGRATE_EC_PROFILE)",) $(if $(GRHSIM_MIGRATE_EC_CYCLES),--cycles "$(GRHSIM_MIGRATE_EC_CYCLES)",)

.PHONY: test_grhsim_migrate_ec_census
test_grhsim_migrate_ec_census:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover -s scripts -p test_grhsim_migrate_ec_census.py

.PHONY: analyze_grhsim_migrate_ec
analyze_grhsim_migrate_ec:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/grhsim_migrate_ec_gates.py \
		$(if $(filter 1,$(GRHSIM_CHECKPOINT_ALLOW_SOURCE_RENUMBER)),--allow-grh-source-renumber,) \
		--old-model "$(GRHSIM_MIGRATE_EC_OLD_MODEL)" --new-model "$(GRHSIM_MIGRATE_EC_NEW_MODEL)" \
		--baseline-run "$(GRHSIM_MIGRATE_EC_BASELINE_RUN)" \
		$(if $(GRHSIM_MIGRATE_EC_RUN1),--run1 "$(GRHSIM_MIGRATE_EC_RUN1)",) \
		$(if $(GRHSIM_MIGRATE_EC_RUN2),--run2 "$(GRHSIM_MIGRATE_EC_RUN2)",) \
		$(if $(GRHSIM_MIGRATE_EC_CENSUS),--census "$(GRHSIM_MIGRATE_EC_CENSUS)",) \
		--output "$(GRHSIM_MIGRATE_EC_OUTPUT)"

.PHONY: test_grhsim_migrate_ec_gates
test_grhsim_migrate_ec_gates:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover -s scripts -p test_grhsim_migrate_ec_gates.py

.PHONY: test_grhsim_checkpoint_identity
test_grhsim_checkpoint_identity:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover -s scripts -p test_grhsim_checkpoint_identity.py

.PHONY: analyze_grhsim_residue_fold_census
analyze_grhsim_residue_fold_census:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/grhsim_residue_fold_census.py --model "$(GRHSIM_RESIDUE_MODEL)" $(if $(GRHSIM_RESIDUE_RUN),--run "$(GRHSIM_RESIDUE_RUN)",) --output "$(GRHSIM_RESIDUE_OUTPUT)" $(if $(GRHSIM_RESIDUE_CYCLES),--cycles "$(GRHSIM_RESIDUE_CYCLES)",)

.PHONY: test_grhsim_residue_fold_census
test_grhsim_residue_fold_census:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover -s scripts -p test_grhsim_residue_fold_census.py

.PHONY: analyze_grhsim_residue_fold
analyze_grhsim_residue_fold:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/grhsim_residue_fold_gates.py \
		--old-model "$(GRHSIM_RESIDUE_OLD_MODEL)" --new-model "$(GRHSIM_RESIDUE_NEW_MODEL)" \
		$(if $(GRHSIM_RESIDUE_BASELINE_RUN),--baseline-run "$(GRHSIM_RESIDUE_BASELINE_RUN)",) \
		$(if $(GRHSIM_RESIDUE_RUN1),--run1 "$(GRHSIM_RESIDUE_RUN1)",) \
		$(if $(GRHSIM_RESIDUE_RUN2),--run2 "$(GRHSIM_RESIDUE_RUN2)",) \
		$(if $(GRHSIM_RESIDUE_CENSUS_SELECTED),--census-selected "$(GRHSIM_RESIDUE_CENSUS_SELECTED)",) \
		$(if $(GRHSIM_RESIDUE_NEUTRAL_DIR),--neutral-dir "$(GRHSIM_RESIDUE_NEUTRAL_DIR)",) \
		$(if $(GRHSIM_RESIDUE_NEUTRAL_REF),--neutral-ref "$(GRHSIM_RESIDUE_NEUTRAL_REF)",) \
		$(foreach log,$(GRHSIM_RESIDUE_HDLBITS_LOGS),--hdlbits-log "$(log)") \
		$(if $(GRHSIM_RESIDUE_EXPECTED_DYNAMIC),--expected-dynamic "$(GRHSIM_RESIDUE_EXPECTED_DYNAMIC)",) \
		--output "$(GRHSIM_RESIDUE_OUTPUT)"

.PHONY: test_grhsim_residue_fold_gates
test_grhsim_residue_fold_gates:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover -s scripts -p test_grhsim_residue_fold_gates.py

.PHONY: analyze_grhsim_kind_cost_census
analyze_grhsim_kind_cost_census:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/grhsim_kind_cost_census.py --model "$(GRHSIM_KINDCOST_MODEL)" --run "$(GRHSIM_KINDCOST_RUN)" --emu "$(GRHSIM_KINDCOST_EMU)" --output "$(GRHSIM_KINDCOST_OUTPUT)" $(if $(GRHSIM_KINDCOST_CYCLES),--cycles "$(GRHSIM_KINDCOST_CYCLES)",)

.PHONY: test_grhsim_kind_cost_census
test_grhsim_kind_cost_census:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover -s scripts -p test_grhsim_kind_cost_census.py

GRHSIM_MODCMP_ROOT ?= ptmp/no00020_gsim_module_compare_20260926
GRHSIM_MODCMP_GSIM ?= $(GRHSIM_MODCMP_ROOT)/gsim-export/SimTop_PreCoarsen.json
GRHSIM_MODCMP_GRHSIM_PRE ?= $(GRHSIM_MODCMP_ROOT)/flow/grhsim_pre_partition.json
GRHSIM_MODCMP_GRHSIM_FINAL ?= $(GRHSIM_MODCMP_ROOT)/flow/xiangshan_grhsim_ir.json
GRHSIM_MODCMP_GRHSIM_FULL ?= $(GRHSIM_MODCMP_ROOT)/flow/xiangshan_grhsim_ir_full.json
GRHSIM_MODCMP_GRHSIM_ARCHIVE ?= ptmp/no00015_edge_complete_20260925/flow/xiangshan_grhsim_ir.json
GRHSIM_MODCMP_OUTPUT ?= $(GRHSIM_MODCMP_ROOT)/analysis

.PHONY: analyze_grhsim_gsim_module_compare
analyze_grhsim_gsim_module_compare:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/grhsim_gsim_module_compare.py \
		--gsim-json "$(GRHSIM_MODCMP_GSIM)" \
		--grhsim-pre "$(GRHSIM_MODCMP_GRHSIM_PRE)" \
		--grhsim-final "$(GRHSIM_MODCMP_GRHSIM_FINAL)" \
		--grhsim-full "$(GRHSIM_MODCMP_GRHSIM_FULL)" \
		--grhsim-archive "$(GRHSIM_MODCMP_GRHSIM_ARCHIVE)" \
		--out-dir "$(GRHSIM_MODCMP_OUTPUT)" $(if $(GRHSIM_MODCMP_TOP_N),--top-n "$(GRHSIM_MODCMP_TOP_N)",) $(if $(GRHSIM_MODCMP_G2REF),--g2-reference "$(GRHSIM_MODCMP_G2REF)",)

.PHONY: test_grhsim_gsim_module_compare
test_grhsim_gsim_module_compare:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover -s scripts -p test_grhsim_gsim_module_compare.py

GRHSIM_BUCKET_ROOT ?= ptmp/no00021_bucket_dyn_price_20260927
GRHSIM_BUCKET_MODEL ?= ptmp/no00019_migrate_ec_20260926/flow/xiangshan_grhsim_ir.json
GRHSIM_BUCKET_RUN ?= ptmp/no00019_migrate_ec_20260926/run1/logs/xs_grhsim_no00019_migrateec_run1_20260926.log
GRHSIM_BUCKET_OUTPUT ?= $(GRHSIM_BUCKET_ROOT)/analysis
GRHSIM_BUCKET_EXPECT_OPS ?= {"(reg-to-mem)": 409314, "(packed)": 271174, "(events)": 63336}
GRHSIM_BUCKET_EXPECT_WR ?= 20799649516

.PHONY: analyze_grhsim_bucket_dyn_price
analyze_grhsim_bucket_dyn_price:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/grhsim_bucket_dyn_price.py \
		--model "$(GRHSIM_BUCKET_MODEL)" \
		--run "$(GRHSIM_BUCKET_RUN)" \
		--output "$(GRHSIM_BUCKET_OUTPUT)" \
		--expect-ops '$(GRHSIM_BUCKET_EXPECT_OPS)' \
		--expect-vchg-wr "$(GRHSIM_BUCKET_EXPECT_WR)" $(if $(GRHSIM_BUCKET_CYCLES),--cycles "$(GRHSIM_BUCKET_CYCLES)",)

.PHONY: test_grhsim_bucket_dyn_price
test_grhsim_bucket_dyn_price:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover -s scripts -p test_grhsim_bucket_dyn_price.py

GRHSIM_GCONE_ROOT ?= ptmp/no00022_writenet_factor_20260927
GRHSIM_GCONE_MODEL ?= ptmp/no00019_migrate_ec_20260926/flow/xiangshan_grhsim_ir.json
GRHSIM_GCONE_RUN ?= ptmp/no00019_migrate_ec_20260926/run1/logs/xs_grhsim_no00019_migrateec_run1_20260926.log
GRHSIM_GCONE_OUTPUT ?= $(GRHSIM_GCONE_ROOT)/gcone
GRHSIM_GCONE_EXPECT_FAMILIES ?= {"fpRat/arch_table": 34, "fpRat/difftest_table": 32, "vecRat/arch_table": 47, "vecRat/difftest_table": 31}

.PHONY: analyze_grhsim_rat_gcone
analyze_grhsim_rat_gcone:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/grhsim_rat_gcone_census.py \
		--model "$(GRHSIM_GCONE_MODEL)" \
		--run "$(GRHSIM_GCONE_RUN)" \
		--output "$(GRHSIM_GCONE_OUTPUT)/run1" \
		--expect-families '$(GRHSIM_GCONE_EXPECT_FAMILIES)' $(if $(GRHSIM_GCONE_CYCLES),--cycles "$(GRHSIM_GCONE_CYCLES)",) \
		$(if $(GRHSIM_GCONE_EXPECT_MEMORIES),--expect-memories '$(GRHSIM_GCONE_EXPECT_MEMORIES)',)
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/grhsim_rat_gcone_census.py \
		--model "$(GRHSIM_GCONE_MODEL)" \
		--run "$(GRHSIM_GCONE_RUN)" \
		--output "$(GRHSIM_GCONE_OUTPUT)/run2" \
		--expect-families '$(GRHSIM_GCONE_EXPECT_FAMILIES)' $(if $(GRHSIM_GCONE_CYCLES),--cycles "$(GRHSIM_GCONE_CYCLES)",) \
		$(if $(GRHSIM_GCONE_EXPECT_MEMORIES),--expect-memories '$(GRHSIM_GCONE_EXPECT_MEMORIES)',)
	diff "$(GRHSIM_GCONE_OUTPUT)/run1/summary.json" "$(GRHSIM_GCONE_OUTPUT)/run2/summary.json"
	diff "$(GRHSIM_GCONE_OUTPUT)/run1/summary.md" "$(GRHSIM_GCONE_OUTPUT)/run2/summary.md"

.PHONY: test_grhsim_rat_gcone
test_grhsim_rat_gcone:
	@mkdir -p "$(REPO_ROOT)/ptmp/grhsim-rat-gcone-tests"
	TMPDIR="$(REPO_ROOT)/ptmp/grhsim-rat-gcone-tests" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover -s scripts -p test_grhsim_rat_gcone_census.py

GRHSIM_RESIDUAL_ROOT ?= ptmp/no00023_residual_write_cones_20260927
GRHSIM_RESIDUAL_PARENT ?= ptmp/no00022_writenet_factor_20260927
GRHSIM_RESIDUAL_RUN ?= $(GRHSIM_RESIDUAL_PARENT)/run1/run.log
GRHSIM_RESIDUAL_OUTPUT ?= $(GRHSIM_RESIDUAL_ROOT)/analysis/run1

.PHONY: analyze_grhsim_residual_write_cones test_grhsim_residual_write_cones
analyze_grhsim_residual_write_cones:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/grhsim_residual_write_cones.py \
		--pre "$(GRHSIM_RESIDUAL_ROOT)/flow/pre_partition.json" \
		--final "$(GRHSIM_RESIDUAL_ROOT)/flow/xiangshan_grhsim_ir.json" \
		--archive "$(GRHSIM_RESIDUAL_PARENT)/flow/xiangshan_grhsim_ir.json" \
		--dynamic-model "$(GRHSIM_RESIDUAL_PARENT)/flow-dyn2/xiangshan_grhsim_ir.json" \
		--gsim "$(GRHSIM_MODCMP_GSIM)" --run "$(GRHSIM_RESIDUAL_RUN)" \
		--output "$(GRHSIM_RESIDUAL_OUTPUT)"

test_grhsim_residual_write_cones:
	@mkdir -p "$(REPO_ROOT)/ptmp/grhsim-residual-write-tests"
	TMPDIR="$(REPO_ROOT)/ptmp/grhsim-residual-write-tests" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover -s scripts -p test_grhsim_residual_write_cones.py

.PHONY: inspect_grhsim_residual_write_cones
inspect_grhsim_residual_write_cones:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/grhsim_residual_write_cones.py \
		--gsim "$(GRHSIM_MODCMP_GSIM)" --inspect-report "$(GRHSIM_RESIDUAL_OUTPUT)/summary.json" \
		--output "$(GRHSIM_RESIDUAL_ROOT)/details"

GRHSIM_ICLASS_DISASM ?= ptmp/no00018_iclass_20260926/disasm_full.txt

GRHSIM_BIT_UPDATE_ROOT ?= ptmp/no00025_bit_update_census_20260927
GRHSIM_BIT_UPDATE_PARENT ?= ptmp/no00024_or_write_recovery_20260927/flow
GRHSIM_BIT_UPDATE_OUTPUT ?= $(GRHSIM_BIT_UPDATE_ROOT)/analysis/run1
.PHONY: analyze_grhsim_bit_updates test_grhsim_bit_updates
analyze_grhsim_bit_updates:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/grhsim_bit_update_census.py \
		--pre "$(GRHSIM_BIT_UPDATE_ROOT)/flow/pre_partition.json" \
		--final "$(GRHSIM_BIT_UPDATE_ROOT)/flow/xiangshan_grhsim_ir.json" \
		--parent "$(GRHSIM_BIT_UPDATE_PARENT)/xiangshan_grhsim_ir.json" \
		--dynamic "$(GRHSIM_BIT_UPDATE_ROOT)/dynamic/xiangshan_grhsim_ir.json" \
		--run1 "$(GRHSIM_BIT_UPDATE_ROOT)/dynamic-run1.log" \
		--run2 "$(GRHSIM_BIT_UPDATE_ROOT)/dynamic-run2.log" \
		--gsim "$(GRHSIM_MODCMP_GSIM)" --output "$(GRHSIM_BIT_UPDATE_OUTPUT)"

test_grhsim_bit_updates:
	@mkdir -p "$(REPO_ROOT)/ptmp/grhsim-bit-update-tests"
	TMPDIR="$(REPO_ROOT)/ptmp/grhsim-bit-update-tests" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover -s scripts -p test_grhsim_bit_update_census.py

.PHONY: test_grhsim_paired_cone_diff
test_grhsim_paired_cone_diff:
	@mkdir -p "$(REPO_ROOT)/ptmp/grhsim-paired-cone-tests"
	TMPDIR="$(REPO_ROOT)/ptmp/grhsim-paired-cone-tests" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover -s scripts -p test_grhsim_paired_cone_diff.py

GRHSIM_GUARDED_BASE ?= ptmp/declsym_baseline_20260928/flow
GRHSIM_GUARDED_DYNAMIC ?= ptmp/no00026_declared_pack_census_20260928
GRHSIM_GUARDED_OUTPUT ?= ptmp/no00028_guarded_write_census_20260928/analysis/run1
GRHSIM_GUARDED_REFERENCE ?=
GRHSIM_GUARDED_PRODUCTION ?= ptmp/no00028_guarded_write_census_20260928/flow

.PHONY: analyze_grhsim_guarded_writes test_grhsim_guarded_writes verify_grhsim_guarded_production
analyze_grhsim_guarded_writes:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/grhsim_guarded_write_census.py \
		--pre "$(GRHSIM_GUARDED_BASE)/pre_partition.json" \
		--final "$(GRHSIM_GUARDED_BASE)/xiangshan_grhsim_ir.json" \
		--dynamic "$(GRHSIM_GUARDED_DYNAMIC)/dynamic/xiangshan_grhsim_ir.json" \
		--model-dir "$(GRHSIM_GUARDED_DYNAMIC)/dynamic/model" \
		--run1 "$(GRHSIM_GUARDED_DYNAMIC)/dynamic-run1.log" \
		--run2 "$(GRHSIM_GUARDED_DYNAMIC)/dynamic-run2.log" \
		--output "$(GRHSIM_GUARDED_OUTPUT)" \
		$(if $(GRHSIM_GUARDED_REFERENCE),--reference "$(GRHSIM_GUARDED_REFERENCE)",)

test_grhsim_guarded_writes:
	@mkdir -p "$(REPO_ROOT)/ptmp/grhsim-guarded-write-tests"
	TMPDIR="$(REPO_ROOT)/ptmp/grhsim-guarded-write-tests" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover -s scripts -p test_grhsim_guarded_write_census.py

verify_grhsim_guarded_production:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/grhsim_guarded_write_census.py \
		--verify-production "$(GRHSIM_GUARDED_PRODUCTION)" --baseline "$(GRHSIM_GUARDED_BASE)"

GRHSIM_ICLASS_EMU ?= ptmp/no00015_edge_complete_20260925/flow/emu/emu
GRHSIM_ICLASS_PERF_ROOT ?= ptmp/no00018_iclass_20260926
GRHSIM_ICLASS_MODEL ?= ptmp/no00015_edge_complete_20260925/flow/xiangshan_grhsim_ir.json
GRHSIM_ICLASS_RUN ?= ptmp/no00015_edge_complete_20260925/run1/logs/xs_grhsim_no00015_edgecomplete_run1_20260926.log
GRHSIM_ICLASS_PHASE ?= ptmp/no00018_iclass_20260926/phase_ref.csv
GRHSIM_ICLASS_OUTPUT ?= ptmp/no00018_iclass_20260926/analysis

.PHONY: analyze_grhsim_dyn_iclass
analyze_grhsim_dyn_iclass:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/grhsim_dyn_iclass_profile.py --disasm "$(GRHSIM_ICLASS_DISASM)" --emu "$(GRHSIM_ICLASS_EMU)" \
		--perf "$(GRHSIM_ICLASS_PERF_ROOT)/perf1/perf.data" \
		--perf "$(GRHSIM_ICLASS_PERF_ROOT)/perf2/perf.data" \
		--perf "$(GRHSIM_ICLASS_PERF_ROOT)/perf3/perf.data" \
		--perf "$(GRHSIM_ICLASS_PERF_ROOT)/perf4/perf.data" \
		--perf "$(GRHSIM_ICLASS_PERF_ROOT)/perf5/perf.data" \
		$(if $(GRHSIM_ICLASS_MODEL),--model "$(GRHSIM_ICLASS_MODEL)",) \
		$(if $(GRHSIM_ICLASS_RUN),--run "$(GRHSIM_ICLASS_RUN)",) \
		$(if $(GRHSIM_ICLASS_PHASE),--phase-csv "$(GRHSIM_ICLASS_PHASE)",) \
		--output "$(GRHSIM_ICLASS_OUTPUT)" $(if $(GRHSIM_ICLASS_CYCLES),--cycles "$(GRHSIM_ICLASS_CYCLES)",)

.PHONY: test_grhsim_dyn_iclass
test_grhsim_dyn_iclass:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover -s scripts -p test_grhsim_dyn_iclass_profile.py

.PHONY: analyze_grhsim_topocut
analyze_grhsim_topocut:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/grhsim_topocut_stats.py --model "$(GRHSIM_TOPOCUT_MODEL)"

.PHONY: analyze_grhsim_boundary_layout
analyze_grhsim_boundary_layout:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/grhsim_boundary_layout_stats.py --model "$(GRHSIM_BOUNDARY_LAYOUT_MODEL)"

.PHONY: analyze_grhsim_change_implication
analyze_grhsim_change_implication:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/grhsim_change_implication_stats.py --model "$(GRHSIM_CHANGE_IMPLICATION_MODEL)"

.PHONY: analyze_grhsim_slice_chains
analyze_grhsim_slice_chains:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/grhsim_slice_chain_stats.py --model "$(GRHSIM_SLICE_CHAIN_MODEL)"

.PHONY: analyze_grhsim_algebra_residue
analyze_grhsim_algebra_residue:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/grhsim_algebra_residue_stats.py --model "$(GRHSIM_ALGEBRA_MODEL)"

# Module-level simulation-time attribution (pdocs/grhsim.md section 6):
# supernode origin manifest + purity stats, then NNLS-calibrated module attribution.
GRHSIM_ORIGIN_MODEL ?= $(XS_GRHSIM_JSON_ABS)
GRHSIM_ORIGIN_EMIT_MANIFEST ?= $(XS_GRHSIM_EMIT_CPP_DIR)/manifest.json
GRHSIM_ORIGIN_MANIFEST ?= ptmp/grhsim-attribution/supernode_origin_manifest.json
GRHSIM_ORIGIN_REPORT ?= ptmp/grhsim-attribution/supernode_origin_report.md
GRHSIM_SN_TIMING_TSV ?= ptmp/grhsim-attribution/sn_timing.tsv
GRHSIM_ATTRIBUTION_TSV ?= ptmp/grhsim-attribution/module_attribution.tsv
GRHSIM_ATTRIBUTION_REPORT ?= ptmp/grhsim-attribution/module_attribution.md
.PHONY: analyze_grhsim_supernode_origins analyze_grhsim_module_attribution
analyze_grhsim_supernode_origins:
	@mkdir -p $(dir $(GRHSIM_ORIGIN_MANIFEST))
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/grhsim_supernode_origin_stats.py --model "$(GRHSIM_ORIGIN_MODEL)" \
		--emit-manifest "$(GRHSIM_ORIGIN_EMIT_MANIFEST)" \
		--manifest "$(GRHSIM_ORIGIN_MANIFEST)" --report "$(GRHSIM_ORIGIN_REPORT)"
analyze_grhsim_module_attribution:
	@mkdir -p $(dir $(GRHSIM_ATTRIBUTION_TSV))
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/grhsim_module_attribution.py \
		--manifest "$(GRHSIM_ORIGIN_MANIFEST)" --timing "$(GRHSIM_SN_TIMING_TSV)" \
		--out-tsv "$(GRHSIM_ATTRIBUTION_TSV)" --report "$(GRHSIM_ATTRIBUTION_REPORT)"

# End-to-end module-level attribution pipeline (pdocs/grhsim.md section 6):
#   model+emu (SN_TIMING=1) -> instrumented difftest run (sn_timing TSV)
#   -> origin manifest + purity report -> NNLS module attribution.
# Heavy stages are skippable when their artifacts already exist:
#   make run_grhsim_module_attribution                # full pipeline from current model
#   make run_grhsim_module_attribution SKIP_EMU_BUILD=1 SKIP_EMU_RUN=1  # re-join only
#   make run_grhsim_module_attribution GRHSIM_ORIGIN_MODEL=<other.json> # analyze a checkpoint
GRHSIM_ATTRIBUTION_EMU_PREFIX ?= EMU_RUNTIME_PROFILE=1 WOLVRIX_GRHSIM_SN_PROFILE=$(CURDIR)/$(GRHSIM_SN_TIMING_TSV) taskset -c $(if $(GRHSIM_BENCH_CPU),$(GRHSIM_BENCH_CPU),2)
.PHONY: run_grhsim_module_attribution grhsim_attribution_emu grhsim_attribution_run
run_grhsim_module_attribution:
	@$(MAKE) --no-print-directory grhsim_attribution_emu
	@$(MAKE) --no-print-directory grhsim_attribution_run
	@$(MAKE) --no-print-directory analyze_grhsim_supernode_origins
	@$(MAKE) --no-print-directory analyze_grhsim_module_attribution
	@echo "[DONE] module attribution: $(GRHSIM_ATTRIBUTION_REPORT)"

# Build the instrumented emu (per-supernode rdtscp probes). Skip with SKIP_EMU_BUILD=1.
grhsim_attribution_emu:
ifneq ($(SKIP_EMU_BUILD),1)
	@$(MAKE) --no-print-directory xs_grhsim_build_emu WOLVRIX_GRHSIM_SN_TIMING=1
else
	@echo "[SKIP] emu build (SKIP_EMU_BUILD=1)"
endif

# Run the instrumented emu under difftest, dumping the per-supernode timing TSV.
# Skip with SKIP_EMU_RUN=1 (reuse an existing $(GRHSIM_SN_TIMING_TSV)).
grhsim_attribution_run:
ifneq ($(SKIP_EMU_RUN),1)
	@mkdir -p $(dir $(GRHSIM_SN_TIMING_TSV))
	@$(MAKE) --no-print-directory run_xs_grhsim_emu XS_EMU_PREFIX="$(GRHSIM_ATTRIBUTION_EMU_PREFIX)"
	@test -s "$(GRHSIM_SN_TIMING_TSV)" || { echo "[FAIL] timing TSV not produced: $(GRHSIM_SN_TIMING_TSV) (model built with WOLVRIX_GRHSIM_SN_TIMING=1?)"; exit 1; }
else
	@echo "[SKIP] emu run (SKIP_EMU_RUN=1)"
endif

XS_MUX1H_CENSUS_OUTPUT ?= ptmp/mux1h-census
XS_MUX1H_CENSUS_FIR ?= $(XS_SIM_TOP_FIR)
.PHONY: analyze_xs_mux1h test_xs_mux1h_census
analyze_xs_mux1h:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/xiangshan_mux1h_census.py --fir "$(XS_MUX1H_CENSUS_FIR)" --output "$(XS_MUX1H_CENSUS_OUTPUT)"

test_xs_mux1h_census:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover -s scripts -p test_xiangshan_mux1h_census.py

.PHONY: analyze_grhsim_used_bits
analyze_grhsim_used_bits:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/grhsim_used_bits_stats.py --model "$(GRHSIM_USED_BITS_MODEL)"

.PHONY: analyze_grhsim_priority_cond
analyze_grhsim_priority_cond:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/grhsim_guard_absorb_stats.py --model "$(GRHSIM_GUARD_ABSORB_MODEL)"

.PHONY: analyze_grhsim_cone_replicate
analyze_grhsim_cone_replicate:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/grhsim_cone_replicate_stats.py --model "$(GRHSIM_CONE_REPLICATE_MODEL)"

.PHONY: analyze_grhsim_task_read_cache
analyze_grhsim_task_read_cache:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/grhsim_task_read_cache_stats.py --model "$(GRHSIM_TASK_CACHE_MODEL)" $(if $(GRHSIM_TASK_CACHE_LOG),--log "$(GRHSIM_TASK_CACHE_LOG)",)

.PHONY: analyze_grhsim_lane_fusion
analyze_grhsim_lane_fusion:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/grhsim_lane_fusion_stats.py --model "$(GRHSIM_LANE_FUSION_MODEL)"

.PHONY: analyze_grhsim_lut_cones
analyze_grhsim_lut_cones:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/grhsim_lut_cone_stats.py --model "$(GRHSIM_LUT_CONE_MODEL)" $(if $(GRHSIM_LUT_CONE_MAX_INPUTS),--max-inputs "$(GRHSIM_LUT_CONE_MAX_INPUTS)",) $(if $(GRHSIM_LUT_CONE_MIN_OPS),--min-ops "$(GRHSIM_LUT_CONE_MIN_OPS)",) $(if $(GRHSIM_LUT_CONE_RATIO),--ratio "$(GRHSIM_LUT_CONE_RATIO)",) $(if $(GRHSIM_LUT_CONE_MIN_CROSSING),--min-crossing "$(GRHSIM_LUT_CONE_MIN_CROSSING)",) $(if $(filter 1,$(GRHSIM_LUT_CONE_SELECT)),--select,) $(if $(filter 1,$(GRHSIM_LUT_CONE_CROSS)),--cross,) $(if $(filter 1,$(GRHSIM_LUT_CONE_TABLES)),--tables,) $(if $(filter 1,$(GRHSIM_LUT_CONE_GROUP)),--group,) $(if $(filter 1,$(GRHSIM_LUT_CONE_CONCAT_SINKS)),--concat-sinks,) $(if $(filter 1,$(GRHSIM_LUT_CONE_PROFIT_GATE)),--profit-gate,) $(if $(filter 1,$(GRHSIM_LUT_CONE_WIDE_CONES)),--wide-cones,)

.PHONY: analyze_grhsim_commit_history
analyze_grhsim_commit_history:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/grhsim_commit_history_stats.py --model "$(GRHSIM_COMMIT_HISTORY_MODEL)"

.PHONY: analyze_grhsim_commit_cluster
analyze_grhsim_commit_cluster:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/grhsim_commit_cluster_stats.py --model "$(GRHSIM_COMMIT_CLUSTER_MODEL)" $(if $(GRHSIM_COMMIT_CLUSTER_TOP),--top "$(GRHSIM_COMMIT_CLUSTER_TOP)",)

.PHONY: analyze_grhsim_replicate
analyze_grhsim_replicate:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/grhsim_replicate_stats.py --model "$(GRHSIM_REPLICATE_MODEL)"

.PHONY: analyze_grhsim_history_sharing
analyze_grhsim_history_sharing:
	$(PYTHON) $(CURDIR)/scripts/grhsim_history_sharing_stats.py "$(GRHSIM_HISTORY_BASELINE)" "$(GRHSIM_HISTORY_CANDIDATE)"

# Stage-07 7c: the reg-to-mem pass, its test/analysis targets
# (test_grhsim_reg_to_mem*, inspect/analyze/rewrite/summarize_grhsim_reg_to_mem,
# measure_grhsim_reg_to_mem_build, benchmark_grhsim_reg_to_mem) and the
# companion scripts (scripts/benchmark_grhsim_reg_to_mem.py,
# scripts/test_grhsim_reg_to_mem_rtl.py) are retired — preserve-aggregate RTL
# carries the array structure the pass used to recover. The rationale and the
# negative-result knowledge stay in wolvrix/docs/history/grhsim-ir/passes/reg-to-mem.md
# and git history. Current state splitting is described in pdocs/grhsim.md.

.PHONY: py_install
PY_INSTALL_WORK ?= $(REPO_ROOT)/ptmp/py-install
# Keep project CLI flags separate from pip's PIP_CONFIG_SETTINGS environment
# variable, whose value is parsed as settings rather than command arguments.
PY_INSTALL_CONFIG_SETTINGS ?=
py_install:
	@echo "[PY] Installing wolvrix into the current Python environment via scikit-build-core"
	@mkdir -p "$(PY_INSTALL_WORK)/tmp" "$(PY_INSTALL_WORK)/pip-cache"
	@TMPDIR="$(PY_INSTALL_WORK)/tmp" PIP_CACHE_DIR="$(PY_INSTALL_WORK)/pip-cache" PIP_DISABLE_PIP_VERSION_CHECK=1 $(PIP) install --no-build-isolation $(PY_INSTALL_CONFIG_SETTINGS) -e $(WOLVRIX_DIR)

.PHONY: run_xs_bugcase_grhsim
XS_BUGCASE_GRHSIM_WORK ?= $(REPO_ROOT)/ptmp/xs-bugcase-grhsim
run_xs_bugcase_grhsim: $(if $(filter 1,$(SKIP_PY_INSTALL)),,py_install)
	@mkdir -p "$(XS_BUGCASE_GRHSIM_WORK)/ccache"
	@set +e; passed=0; failed=0; \
	  export CCACHE_DIR="$(XS_BUGCASE_GRHSIM_WORK)/ccache"; \
	  summary="$(XS_BUGCASE_GRHSIM_WORK)/summary.txt"; \
	  : > "$$summary"; \
	  for index in $$(seq 1 27); do \
	    case_tag=$$(printf 'CASE_%03d' "$$index"); \
	    target=run; if [ "$$index" -le 5 ]; then target=run_grhsim; fi; \
	    log="$(XS_BUGCASE_GRHSIM_WORK)/$${case_tag}.log"; \
	    echo "[RUN] $$case_tag $$target"; \
	    if $(MAKE) --no-print-directory -C "$(REPO_ROOT)/testcase/xs-bugcase/$$case_tag" "$$target" OUT_DIR_BASE="$(XS_BUGCASE_GRHSIM_WORK)/$$case_tag" OUT="$(XS_BUGCASE_GRHSIM_WORK)/$$case_tag" >"$$log" 2>&1; then \
	      echo "PASS $$case_tag" | tee -a "$$summary"; passed=$$((passed + 1)); \
	    else \
	      echo "FAIL $$case_tag ($$log)" | tee -a "$$summary"; failed=$$((failed + 1)); \
	    fi; \
	  done; \
	  echo "Result: $$passed/27 passed, $$failed failed" | tee -a "$$summary"; \
	  test "$$failed" -eq 0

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
		WOLVRIX_GRHSIM_PERF=$(WOLVRIX_GRHSIM_PERF) \
		WOLVRIX_GRHSIM_SN_TIMING=$(WOLVRIX_GRHSIM_SN_TIMING)
  else
	$(error DUT=$(DUT) not found in grhtb; available: $(HDLBITS_GRHSIM_DUTS))
  endif
else
	@echo "DUT not set; running all available GrhSIM DUTs: $(HDLBITS_GRHSIM_DUTS)"
	@$(MAKE) --no-print-directory run_all_hdlbits_grhsim_tests
endif

run_all_hdlbits_grhsim_tests:
	@if [ "$(SKIP_PY_INSTALL)" != "1" ]; then $(MAKE) --no-print-directory py_install; fi
	@for dut in $(HDLBITS_GRHSIM_DUTS); do \
		echo "==== Running GrhSIM DUT=$$dut ===="; \
		$(MAKE) --no-print-directory run_hdlbits_grhsim DUT=$$dut SKIP_PY_INSTALL=1 || exit $$?; \
	done

HDLBITS_GRHSIM_REPORT_DIR ?= $(CURDIR)/ptmp/hdlbits-grhsim-full/$(RUN_ID)
.PHONY: run_all_hdlbits_grhsim_tests_report
run_all_hdlbits_grhsim_tests_report:
	@if [ "$(SKIP_PY_INSTALL)" != "1" ]; then $(MAKE) --no-print-directory py_install; fi
	@mkdir -p "$(HDLBITS_GRHSIM_REPORT_DIR)"
	@passed=0; failed=0; failed_duts=""; \
	for dut in $(HDLBITS_GRHSIM_DUTS); do \
		printf '[HDLBITS] DUT=%s ' "$$dut"; \
		if $(MAKE) --no-print-directory run_hdlbits_grhsim DUT="$$dut" SKIP_PY_INSTALL=1 \
			> "$(HDLBITS_GRHSIM_REPORT_DIR)/dut_$$dut.log" 2>&1; then \
			passed=$$((passed + 1)); echo PASS; \
		else \
			failed=$$((failed + 1)); failed_duts="$$failed_duts $$dut"; echo FAIL; \
		fi; \
	done; \
	printf 'passed=%s failed=%s total=%s\nfailed_duts=%s\n' \
		"$$passed" "$$failed" "$$((passed + failed))" "$${failed_duts# }" \
		| tee "$(HDLBITS_GRHSIM_REPORT_DIR)/summary.txt"; \
	echo "[HDLBITS] Logs: $(HDLBITS_GRHSIM_REPORT_DIR)"; \
	test "$$failed" -eq 0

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
.PHONY: xs_firrtl_rtl xs_firrtl_inputs xs_firrtl_pipeline_manifest xs_firrtl_harness_inputs xs_firrtl_grhsim xs-firrtl-grhsim xs_firrtl_grhsim_emu check_xs_firrtl_compile_budget xs_firrtl_grhsim_build_emu run_xs_firrtl_grhsim_emu
xs_firrtl_rtl:
	@mkdir -p "$(abspath $(XS_FIRRTL_RTL_BUILD))" "$(XS_LOG_DIR_ABS)"
	@set -o pipefail; $(XS_MILL_ENV) NOOP_HOME=$(XS_NOOP_HOME) $(MAKE) -C $(XS_ROOT) sim-verilog \
		BUILD_DIR="$(abspath $(XS_FIRRTL_RTL_BUILD))" NUM_CORES=$(XS_NUM_CORES) \
		CHISEL_TARGET=chirrtl RTL_SUFFIX=fir FIRTOOL= PRESERVE_AGGREGATE= \
		2>&1 | tee "$(XS_LOG_DIR_ABS)/xs_firrtl_generation_$(RUN_ID).log"
	@test -f "$(abspath $(XS_FIRRTL_RTL_BUILD))/rtl/$(XS_SIM_TOP).fir" || { echo "[FAIL] Chisel did not produce $(XS_SIM_TOP).fir"; exit 1; }

# Default generation delegates freshness checks to XiangShan's Makefile.
# Explicit inputs are frozen artifacts and are never regenerated implicitly.
$(abspath $(XS_FIRRTL_INPUT)): $(if $(filter 1,$(XS_FIRRTL_GENERATE_DEFAULT)),xs_firrtl_rtl,)
	@test -f "$@" || { echo "[FAIL] FIRRTL input not found: $@"; exit 1; }

ifneq ($(strip $(XS_FIRRTL_SOURCES_MANIFEST)),)
xs_firrtl_inputs: $(abspath $(XS_FIRRTL_SOURCES_MANIFEST))
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/xs_firrtl_inputs.py \
		--sources-manifest "$(abspath $(XS_FIRRTL_SOURCES_MANIFEST))" \
		$(if $(filter 1,$(XS_FIRRTL_INPUT_EXPLICIT)),--firrtl "$(abspath $(XS_FIRRTL_INPUT))",) \
		$(XS_FIRRTL_SINGLE_CLOCK_MODELS) \
		--top "$(XS_SIM_TOP)" --output "$(abspath $(XS_FIRRTL_MANIFEST))"
else
xs_firrtl_inputs: $(abspath $(XS_FIRRTL_INPUT))
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/xs_firrtl_inputs.py \
		--firrtl "$(abspath $(XS_FIRRTL_INPUT))" --top "$(XS_SIM_TOP)" --output "$(abspath $(XS_FIRRTL_MANIFEST))" \
		$(XS_FIRRTL_SINGLE_CLOCK_MODELS) \
		$(foreach s,$(XS_FIRRTL_SV_SOURCES),--sv-source "$(s)") \
		$(foreach d,$(XS_FIRRTL_INCLUDE_DIRS),--include-dir "$(d)") \
		$(foreach d,$(XS_SIM_DEFINES),--define "$(d)") \
		$(foreach d,$(XS_FIRRTL_RESOURCE_ROOTS),--resource-root "$(d)") \
		$(foreach a,$(XS_FIRRTL_ANNOTATION_FILES),--annotation-file "$(a)") \
		$(foreach l,$(XS_FIRRTL_ENABLED_LAYERS),--enabled-layer "$(l)") \
		--node-annotations "$(XS_FIRRTL_NODE_ANNOTATIONS)" \
		--lower-threads "$(XS_FIRRTL_LOWER_THREADS)" \
		--init-policy "$(XS_FIRRTL_INIT_POLICY)" --invalid-policy "$(XS_FIRRTL_INVALID_POLICY)"
endif

# Keep the requested F24 order reviewable next to the run artifacts.  The
# actual execution emits the same names into XS_FIRRTL_STAGE_LOG; this manifest
# is intentionally static so a failed or timed-out run still records the plan.
xs_firrtl_pipeline_manifest: xs_firrtl_inputs
	@mkdir -p "$(abspath $(XS_FIRRTL_BUILD))"
	@{ \
		echo '{'; \
		echo '  "schema": "wolvrix.xs.firrtl-pipeline.v1",'; \
		echo '  "top": "$(XS_SIM_TOP)",'; \
		echo '  "generation_timeout": "$(XS_FIRRTL_GENERATION_TIMEOUT)",'; \
		echo '  "stages": ['; \
		echo '    "ingest-firrtl", "xmr-resolve", "hier-flatten",'; \
		if [[ "$(XS_FIRRTL_SIMULATION_MODEL)" == single-clock ]]; then \
			echo '    "event-exemption",'; \
		fi; \
		echo '    "remove-singleton-state-axis", "comb-loop-elim",'; \
		echo '    "split-static-array", "dead-code-elim", "expr-opt", "used-bits",'; \
		echo '    "split-nodes", "dead-code-elim", "constant-analysis", "dead-code-elim",'; \
		echo '    "alias-analysis", "pattern-detect", "common-expr", "dead-code-elim",'; \
		echo '    "grh-to-grhsim",'; \
		if [[ "$(XS_FIRRTL_SIMULATION_MODEL)" == single-clock ]]; then \
			echo '    "event-free-activity-partition",'; \
		else \
			echo '    "split-event-output", "activity-partition", "split-compute-nba",'; \
		fi; \
		echo '    "emit-grhsim-cpp"'; \
		echo '  ]'; \
	echo '}'; \
	} > "$(abspath $(XS_FIRRTL_PIPELINE_MANIFEST))"

xs_firrtl_harness_inputs: $(if $(strip $(XS_FIRRTL_SOURCES_MANIFEST)),xs_firrtl_inputs,$(abspath $(XS_FIRRTL_INPUT)))
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/xs_firrtl_harness.py \
		--firrtl $(if $(strip $(XS_FIRRTL_SOURCES_MANIFEST)),"$$(jq -er '.sources[] | select(.language == "firrtl") | .path' "$(abspath $(XS_FIRRTL_MANIFEST))")","$(abspath $(XS_FIRRTL_INPUT))") --generated-dir "$(abspath $(XS_FIRRTL_HARNESS_SOURCE))" \
		--xs-root "$(XS_ROOT_ABS)" --output-dir "$(abspath $(XS_FIRRTL_HARNESS_INPUTS))" \
		$(if $(filter single-clock,$(XS_FIRRTL_SIMULATION_MODEL)),--extra-source "$(CURDIR)/testcase/xs-components/src/f42/sim_jtag_model.cpp" --extra-source "$(CURDIR)/testcase/xs-components/src/f42/sd_card_model.cpp" --extra-source "$(XS_ROOT_ABS)/difftest/src/test/csrc/gsim/unimpl-blackbox.cpp",) \
		--configuration "NUM_CORES=$(XS_NUM_CORES)" --configuration "WITH_CHISELDB=$(XS_WITH_CHISELDB)" \
		--configuration "WITH_CONSTANTIN=$(XS_WITH_CONSTANTIN)" --configuration "GRHSIM=1" \
		--configuration "SIM_TOP=$(XS_SIM_TOP)" --configuration "CC=$(CC)" --configuration "CXX=$(CXX)" \
		--configuration "AR=$(AR)" --configuration "MAKE=$(MAKE)" --configuration "PYTHON=$(PYTHON)" \
		--configuration "MODEL_CXXFLAGS=-std=c++20 -O3 -march=native -fno-strict-aliasing -DWOLVRIX_GRHSIM_PERF=$(WOLVRIX_GRHSIM_PERF) -DWOLVRIX_GRHSIM_SN_TIMING=$(WOLVRIX_GRHSIM_SN_TIMING)" \
		--configuration "WOLVRIX_GRHSIM_WAVEFORM=$(WOLVRIX_GRHSIM_WAVEFORM)" \
		$(if $(filter 1,$(XS_FIRRTL_HARNESS_REFRESH)),--refresh,)

$(XS_SIM_TOP_V):
	@echo "[RUN] Generating XiangShan sim-verilog into $(XS_RTL_BUILD_ABS)..."
	@mkdir -p "$(XS_LOG_DIR_ABS)"
	@mkdir -p "$(XS_ROOT)/build"
	@$(eval LOG_FILE := $(XS_LOG_DIR_ABS)/xs_simverilog_$(RUN_ID).log)
	@echo "[LOG] Recording sim-verilog command to: $(LOG_FILE)"
	@printf '' > "$(LOG_FILE)"
	@echo "[CMD] $(XS_MILL_ENV) $(MAKE) -C $(XS_ROOT) sim-verilog BUILD_DIR=$(XS_RTL_BUILD_ABS) NUM_CORES=$(XS_NUM_CORES) RTL_SUFFIX=$(XS_RTL_SUFFIX) PRESERVE_AGGREGATE=all" | tee -a "$(LOG_FILE)"
	$(XS_MILL_ENV) NOOP_HOME=$(XS_NOOP_HOME) $(MAKE) -C $(XS_ROOT) sim-verilog \
		BUILD_DIR=$(XS_RTL_BUILD_ABS) \
		NUM_CORES=$(XS_NUM_CORES) \
		RTL_SUFFIX=$(XS_RTL_SUFFIX) \
		PRESERVE_AGGREGATE=all

.PHONY: check_xs_aggregate_rtl
check_xs_aggregate_rtl: $(XS_SIM_TOP_V)
	@rg -q -- '--preserve-aggregate=all([[:space:]"]|$$)' "$(XS_RTL_BUILD_ABS)/time.log" && \
		rg -q 'Exit status: 0' "$(XS_RTL_BUILD_ABS)/time.log" || { \
			echo "[FAIL] RTL lacks a successful preserve-aggregate=all generation record; run make clean_xs_rtl xs_rtl"; exit 1; }
	@echo "[CONFIG] XiangShan RTL: preserve-aggregate=all ($(XS_RTL_DIR_ABS))"

xs_rtl: check_xs_aggregate_rtl

.PHONY: xs_ref_rtl check_xs_ref_rtl
$(XS_REF_SIM_TOP_V):
	@echo "[RUN] Generating XiangShan reference SV with upstream defaults into $(XS_REF_RTL_BUILD_ABS)..."
	@mkdir -p "$(XS_LOG_DIR_ABS)" "$(XS_ROOT)/build"
	$(XS_MILL_ENV) NOOP_HOME=$(XS_NOOP_HOME) $(MAKE) -C "$(XS_ROOT)" sim-verilog \
		BUILD_DIR="$(XS_REF_RTL_BUILD_ABS)" NUM_CORES=$(XS_NUM_CORES) \
		RTL_SUFFIX=$(XS_RTL_SUFFIX) PRESERVE_AGGREGATE=

check_xs_ref_rtl: $(XS_REF_SIM_TOP_V)
	@rg -q 'Exit status: 0' "$(XS_REF_RTL_BUILD_ABS)/time.log" && \
		! rg -q -- '--preserve-aggregate([=[:space:]]|$$)' "$(XS_REF_RTL_BUILD_ABS)/time.log" || { \
			echo "[FAIL] Verilator reference requires successful default SV generation without preserve-aggregate; use a fresh XS_REF_RTL_BUILD"; exit 1; }
	@echo "[CONFIG] XiangShan reference SV: upstream defaults ($(XS_REF_RTL_DIR_ABS))"

xs_ref_rtl: check_xs_ref_rtl

xs_gsim_rtl:
	@echo "[RUN] Generating XiangShan GSIM sim-verilog into $(XS_RTL_BUILD_ABS)..."
	@mkdir -p "$(XS_LOG_DIR_ABS)"
	@mkdir -p "$(XS_ROOT)/build"
	@$(eval LOG_FILE := $(XS_LOG_DIR_ABS)/xs_gsim_simverilog_$(RUN_ID).log)
	@echo "[LOG] Recording GSIM sim-verilog command to: $(LOG_FILE)"
	@printf '' > "$(LOG_FILE)"
	@FORCE_FLAG="$(if $(wildcard $(XS_DIFFTEST_GSIM_EXTMODULE)),,-B)"; \
		echo "[CMD] $(XS_MILL_ENV) $(MAKE) $$FORCE_FLAG -C $(XS_ROOT) sim-verilog BUILD_DIR=$(XS_RTL_BUILD_ABS) NUM_CORES=$(XS_NUM_CORES) RTL_SUFFIX=$(XS_RTL_SUFFIX) PRESERVE_AGGREGATE=all GSIM=1" | tee -a "$(LOG_FILE)"; \
		$(XS_MILL_ENV) NOOP_HOME=$(XS_NOOP_HOME) $(MAKE) $$FORCE_FLAG -C "$(XS_ROOT)" sim-verilog \
			BUILD_DIR="$(XS_RTL_BUILD_ABS)" \
			NUM_CORES="$(XS_NUM_CORES)" \
			RTL_SUFFIX="$(XS_RTL_SUFFIX)" \
			PRESERVE_AGGREGATE=all \
			GSIM=1
	@if [ ! -f "$(XS_DIFFTEST_GSIM_EXTMODULE)" ]; then \
		echo "[FAIL] xs gsim sim-verilog: missing generated extmodule $(XS_DIFFTEST_GSIM_EXTMODULE)"; \
		exit 1; \
	fi

$(XS_GRHSIM_FILELIST_ABS): $(XS_SIM_TOP_V) | check_xs_aggregate_rtl
	@mkdir -p "$(dir $@)"
	@{ \
		find "$(XS_RTL_DIR_ABS)" -type f -name "*.sv" -o -type f -name "*.v"; \
		find "$(XS_VSRC_DIR_ABS)" -type f -name "*.sv" -o -type f -name "*.v"; \
	} | LC_ALL=C sort > "$@"

xs_grhsim_filelist: $(XS_GRHSIM_FILELIST_ABS)

XS_GRHSIM_DEPS := $(if $(filter 1,$(SKIP_PY_INSTALL)),,py_install)

xs_grhsim_hier_json: $(XS_GRHSIM_FILELIST_ABS) $(XS_GRHSIM_DEPS)
	@if [ ! -f "$(XS_DIFFTEST_MACROS)" ]; then \
		$(MAKE) --no-print-directory -B xs_rtl; \
	fi
	@mkdir -p "$(XS_GRHSIM_BUILD_ABS)"
	@mkdir -p "$(XS_LOG_DIR_ABS)"
	@$(eval RUN_ID := $(RUN_ID))
	@$(eval XS_BUILD_LOG_FILE := $(XS_LOG_DIR_ABS)/xs_grhsim_hier_json_$(RUN_ID).log)
	@$(eval XS_READ_ARGS_FILE := $(XS_GRHSIM_BUILD_ABS)/wolvrix_read_args.txt)
	@echo "[LOG] Capturing hierarchical GrhSIM JSON output to: $(XS_BUILD_LOG_FILE)"
	@printf '' > "$(XS_BUILD_LOG_FILE)"
	@printf '' > "$(XS_READ_ARGS_FILE)"
	@printf "%s\n" $(XS_GRHSIM_INCLUDE_FLAGS) $(XS_GRHSIM_DEFINE_FLAGS) >> "$(XS_READ_ARGS_FILE)"
	@{ \
		echo "[CMD] $(PYTHON) $(XS_HIER_JSON_SCRIPT) $(XS_GRHSIM_FILELIST_ABS) $(XS_SIM_TOP) $(XS_GRHSIM_HIER_JSON_ABS) $(XS_READ_ARGS_FILE) $(if $(filter 1,$(XS_GRHSIM_HIER_JSON_ROUNDTRIP)),--roundtrip,) $(if $(filter 1,$(XS_GRHSIM_HIER_JSON_SKIP_SAFE_PASSES)),--skip-safe-passes,) --log-level $(WOLF_LOG)"; \
		$(PYTHON) $(XS_HIER_JSON_SCRIPT) \
			$(XS_GRHSIM_FILELIST_ABS) \
			$(XS_SIM_TOP) \
			$(XS_GRHSIM_HIER_JSON_ABS) \
			$(XS_READ_ARGS_FILE) \
			$(if $(filter 1,$(XS_GRHSIM_HIER_JSON_ROUNDTRIP)),--roundtrip,) \
			$(if $(filter 1,$(XS_GRHSIM_HIER_JSON_SKIP_SAFE_PASSES)),--skip-safe-passes,) \
			--log-level $(WOLF_LOG); \
	} 2>&1 | tee -a "$(XS_BUILD_LOG_FILE)"

# Pass only deviations from the Python flow's production defaults.
XS_GRHSIM_FLAGS = \
	$(if $(filter 1,$(XS_GRHSIM_RESUME_FROM_FLAT_GRH_JSON)),--resume-from-flat-grh,) \
	$(if $(filter 1,$(XS_GRHSIM_ROUNDTRIP_VERIFY)),,--no-roundtrip-verify) \
	$(if $(filter 0,$(XS_GRHSIM_STORE_GRH_CHECKPOINTS)),--no-store-grh-checkpoints,) \
	$(if $(filter 0,$(XS_GRHSIM_INSPECTION_ARTIFACTS)),--no-inspection-artifacts,) \
	--max-supernode-nodes $(or $(XS_GRHSIM_PARTITION_CAPACITY),$(XS_GRHSIM_MAX_SUPERNODE_NODES)) \
	--merge-when-size $(XS_GRHSIM_MERGE_WHEN_SIZE) \
	$(if $(strip $(XS_GRHSIM_MERGE_TRACE)),--merge-trace "$(abspath $(XS_GRHSIM_MERGE_TRACE))",) \
	$(if $(strip $(XS_GRHSIM_MAX_FUNCTION_LINES)),--max-function-lines "$(XS_GRHSIM_MAX_FUNCTION_LINES)",) \
	--max-tu-bytes $(XS_GRHSIM_MAX_TU_BYTES) \
	$(grhsim_cpp_switches) \
	$(if $(filter-out 4294967296,$(XS_GRHSIM_MAX_OUTPUT_FILE_BYTES)),--max-output-file-bytes $(XS_GRHSIM_MAX_OUTPUT_FILE_BYTES),) \
	$(if $(strip $(XS_GRHSIM_MODEL_OUTPUT)),--emit-cpp-dir "$(abspath $(XS_GRHSIM_MODEL_OUTPUT))",) \
	$(if $(filter 0,$(XS_GRHSIM_OVERWRITE_CPP)),--no-overwrite-emit-cpp,) \
	$(if $(filter 1,$(WOLVRIX_GRHSIM_WAVEFORM)),--emit-waveform,) \
	$(if $(strip $(XS_GRHSIM_DUMP_POST_CONVERSION_JSON)),--dump-post-conversion-json "$(abspath $(XS_GRHSIM_DUMP_POST_CONVERSION_JSON))",) \
	$(if $(strip $(XS_GRHSIM_DUMP_PRE_PARTITION_JSON)),--dump-pre-partition-json "$(abspath $(XS_GRHSIM_DUMP_PRE_PARTITION_JSON))",)

xs_grhsim: $(XS_GRHSIM_FILELIST_ABS) $(XS_GRHSIM_DEPS)
	@if [ ! -f "$(XS_DIFFTEST_MACROS)" ]; then \
		$(MAKE) --no-print-directory -B xs_rtl; \
	fi
	@mkdir -p "$(XS_GRHSIM_BUILD_ABS)" "$(XS_LOG_DIR_ABS)"
	@$(eval RUN_ID := $(RUN_ID))
	@$(eval XS_GRHSIM_LOG_FILE := $(XS_LOG_DIR_ABS)/xs_grhsim_$(RUN_ID).log)
	@$(eval XS_GRHSIM_READ_ARGS_FILE := $(XS_GRHSIM_BUILD_ABS)/wolvrix_read_args.txt)
	@printf '' > "$(XS_GRHSIM_LOG_FILE)"
	@printf '' > "$(XS_GRHSIM_READ_ARGS_FILE)"
	@printf "%s\n" $(XS_GRHSIM_INCLUDE_FLAGS) $(XS_GRHSIM_DEFINE_FLAGS) >> "$(XS_GRHSIM_READ_ARGS_FILE)"
	@echo "[LOG] Capturing GrhSIM checkpoint output to: $(XS_GRHSIM_LOG_FILE)"
	@set -o pipefail; { \
		set -- $(PYTHON) "$(XS_GRHSIM_SCRIPT)" \
			"$(XS_GRHSIM_FILELIST_ABS)" \
			"$(XS_SIM_TOP)" \
			"$(XS_GRHSIM_FLAT_GRH_JSON_ABS)" \
			"$(XS_GRHSIM_JSON_ABS)" \
			"$(XS_GRHSIM_ROUNDTRIP_JSON_ABS)" \
			"$(XS_GRHSIM_READ_ARGS_FILE)" \
			"$(WOLF_LOG)" \
			$(XS_GRHSIM_FLAGS); \
		printf '[CMD]'; printf ' %q' "$$@"; printf '\n'; \
		"$$@"; \
	} 2>&1 | tee -a "$(XS_GRHSIM_LOG_FILE)"; \
	status=$$?; \
	echo "[EXIT] xs_grhsim $$status" | tee -a "$(XS_GRHSIM_LOG_FILE)"; \
	exit $$status

xs_firrtl_grhsim: XS_GRHSIM_MODEL_OUTPUT = $(XS_FIRRTL_BUILD)/model
xs_firrtl_grhsim: private XS_GRHSIM_PARTITION_CAPACITY = $(if $(filter event-staged,$(XS_FIRRTL_SIMULATION_MODEL)),$(GRHSIM_EVENT_PARTITION_CAPACITY))
xs_firrtl_grhsim: private XS_GRHSIM_MAX_TU_BYTES := $(XS_FIRRTL_GRHSIM_MAX_TU_BYTES)
xs_firrtl_grhsim: private XS_GRHSIM_MAX_OUTPUT_FILE_BYTES := $(XS_FIRRTL_GRHSIM_MAX_OUTPUT_FILE_BYTES)
xs_firrtl_grhsim: xs_firrtl_inputs xs_firrtl_pipeline_manifest $(XS_GRHSIM_DEPS)
	@mkdir -p "$(abspath $(XS_FIRRTL_BUILD))" "$(XS_LOG_DIR_ABS)" "$(dir $(abspath $(XS_FIRRTL_STAGE_LOG)))"
	@set -o pipefail; stage_log="$(abspath $(XS_FIRRTL_STAGE_LOG))"; \
	read -r started_uptime unused_uptime < /proc/uptime; \
	printf '{"scope":"run","stage":"xs-firrtl-grhsim","event":"start","time":%(%s)T}\n' -1 >> "$$stage_log" || exit $$?; \
	XS_FIRRTL_STAGE_LOG="$$stage_log" timeout --signal=KILL "$(XS_FIRRTL_GENERATION_TIMEOUT)" $(PYTHON) "$(XS_GRHSIM_SCRIPT)" \
		"$(abspath $(XS_FIRRTL_MANIFEST))" "$(XS_SIM_TOP)" \
		"$(abspath $(XS_FIRRTL_BUILD))/xiangshan_flat_grh.json" \
		"$(abspath $(XS_FIRRTL_BUILD))/xiangshan_grhsim.json" \
		"$(abspath $(XS_FIRRTL_BUILD))/xiangshan_grhsim_roundtrip.json" \
		"$(abspath $(XS_FIRRTL_MANIFEST))" "$(WOLF_LOG)" \
		--sources-manifest "$(abspath $(XS_FIRRTL_MANIFEST))" \
		--simulation-model "$(XS_FIRRTL_SIMULATION_MODEL)" \
		$(if $(filter event-staged,$(XS_FIRRTL_SIMULATION_MODEL)),--event-staged-max-function-ops "$(GRHSIM_EMIT_MAX_FUNCTION_OPS)" --event-staged-max-tu-functions "$(GRHSIM_EMIT_MAX_TU_FUNCTIONS)" $(GRHSIM_EVENT_ENTRY_DISPATCH) $(call GRHSIM_PARTITION_SWITCHES,event-staged-) $(if $(strip $(GRHSIM_PARTITION_SEGMENT_LARGE_SUPERNODES)),--event-staged-segment-large-supernodes "$(GRHSIM_PARTITION_SEGMENT_LARGE_SUPERNODES)") $(if $(strip $(GRHSIM_PARTITION_SEGMENT_MAX_OPS)),--event-staged-segment-max-ops "$(GRHSIM_PARTITION_SEGMENT_MAX_OPS)"),) \
		--clock-port "$(XS_FIRRTL_CLOCK_PORT)" --reset-port "$(XS_FIRRTL_RESET_PORT)" \
		$(if $(strip $(XS_FIRRTL_FLATTEN_THREADS)),--flatten-threads "$(XS_FIRRTL_FLATTEN_THREADS)",) \
		$(XS_GRHSIM_FLAGS) \
		2>&1 | tee "$(XS_LOG_DIR_ABS)/xs_firrtl_grhsim_$(RUN_ID).log"; \
	pipeline_status=("$$?" "$${PIPESTATUS[@]}"); \
	status=$${pipeline_status[0]}; command_status=$${pipeline_status[1]}; tee_status=$${pipeline_status[2]}; \
	read -r ended_uptime unused_uptime < /proc/uptime; \
	elapsed_s=$$(awk -v start="$$started_uptime" -v end="$$ended_uptime" 'BEGIN {printf "%.2f", end-start}'); \
	termination_reason=exit; \
	if [ "$$command_status" -eq 137 ]; then termination_reason=timeout-or-sigkill; \
	elif [ "$$command_status" -eq 124 ]; then termination_reason=timeout; fi; \
	journal_status=0; \
	printf '{"scope":"run","stage":"xs-firrtl-grhsim","event":"exit","time":%(%s)T,"exit_status":%s,"command_exit_status":%s,"tee_exit_status":%s,"elapsed_s":%s,"termination_reason":"%s"}\n' \
		-1 "$$status" "$$command_status" "$$tee_status" "$$elapsed_s" "$$termination_reason" >> "$$stage_log" || journal_status=$$?; \
	if [ "$$status" -eq 0 ] && [ "$$journal_status" -ne 0 ]; then status=$$journal_status; fi; \
	exit "$$status"

# Canonical FIRRTL-to-GrhSIM entry point.  Keep the historical underscore
# target above as the implementation for scripts that still invoke it, while
# exposing the hyphenated name used by the documented F24 pipeline.
xs-firrtl-grhsim: xs_firrtl_grhsim

.PHONY: xs_firrtl_resource_capped test_resource_capped test_resource_capped_systemd
xs_firrtl_resource_capped:
	+$(if $(filter single-clock,$(XS_FIRRTL_SIMULATION_MODEL)),CMAKE_BUILD_PARALLEL_LEVEL="$(XS_VM_BUILD_JOBS)",) \
		$(PYTHON) scripts/run_resource_capped.py \
		--memory-max-bytes "$(XS_FIRRTL_MEMORY_MAX_BYTES)" \
		--managed-oom-preference "$(XS_FIRRTL_MANAGED_OOM_PREFERENCE)" \
		$(if $(strip $(XS_FIRRTL_MEMORY_PRESSURE_PERCENT)),--pressure-percent "$(XS_FIRRTL_MEMORY_PRESSURE_PERCENT)" --pressure-seconds "$(XS_FIRRTL_MEMORY_PRESSURE_SECONDS)",) \
		$(if $(strip $(XS_FIRRTL_RUNTIME_MAX_SECONDS)),--runtime-max-seconds "$(XS_FIRRTL_RUNTIME_MAX_SECONDS)",) \
		--output "$(abspath $(XS_FIRRTL_RESOURCE_REPORT))" \
		-- $(MAKE) --no-print-directory -j1 $(XS_FIRRTL_CAPPED_TARGET)

test_resource_capped:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover -s scripts -p test_resource_capped.py

# Small real-service preflight; never allocate toward the cap or invoke a build.
RESOURCE_CAPPED_SMOKE_DIR ?= ptmp/firrtl-ingest/F25/oom-audit/service-smoke
test_resource_capped_systemd:
	+PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/run_resource_capped.py \
		--memory-max-bytes 67108864 --runtime-max-seconds 10 \
		--managed-oom-preference omit \
		$(if $(strip $(XS_FIRRTL_MEMORY_PRESSURE_PERCENT)),--pressure-percent "$(XS_FIRRTL_MEMORY_PRESSURE_PERCENT)" --pressure-seconds "$(XS_FIRRTL_MEMORY_PRESSURE_SECONDS)",) \
		--output "$(abspath $(RESOURCE_CAPPED_SMOKE_DIR))/resources.json" -- /usr/bin/true

xs_firrtl_grhsim_emu: check_xs_firrtl_compile_budget xs_firrtl_harness_inputs
	@$(MAKE) --no-print-directory xs_firrtl_grhsim \
		XS_FIRRTL_INCLUDE_DIRS="$(abspath $(XS_FIRRTL_HARNESS_INPUTS))/generated-src $(XS_FIRRTL_INCLUDE_DIRS)"
	@$(MAKE) --no-print-directory xs_firrtl_grhsim_build_emu XS_FIRRTL_HARNESS_REFRESH=0

check_xs_firrtl_compile_budget:
	@budget="$(XS_FIRRTL_COMPILE_TIMEOUT)"; \
	if [[ ! "$$budget" =~ ^([0-9]+([.][0-9]*)?|[.][0-9]+)([smhd])?$$ ]] || \
		! awk -v budget="$$budget" 'BEGIN {exit !(budget+0 > 0)}'; then \
		echo "[FAIL] Set XS_FIRRTL_COMPILE_TIMEOUT to a positive duration from the same-input GSIM C++ compile baseline (maximum 1.1x); generation timing is not a compile budget"; \
		exit 2; \
	fi

# Model and harness compilers share the outer jobserver. An explicit nested
# model -j would otherwise create a second, independent pool of compile jobs.
xs_firrtl_grhsim_build_emu: check_xs_firrtl_compile_budget xs_firrtl_harness_inputs
	@mkdir -p "$(XS_LOG_DIR_ABS)" "$(dir $(abspath $(XS_FIRRTL_STAGE_LOG)))"
	@set -o pipefail; stage_log="$(abspath $(XS_FIRRTL_STAGE_LOG))"; \
	read -r started_uptime unused_uptime < /proc/uptime; \
	printf '{"scope":"run","stage":"compile-grhsim-cpp","event":"start","time":%(%s)T}\n' -1 >> "$$stage_log" || exit $$?; \
	timeout --signal=KILL "$(XS_FIRRTL_COMPILE_TIMEOUT)" $(MAKE) --no-print-directory \
		$(if $(strip $(XS_VM_BUILD_JOBS)),-j $(XS_VM_BUILD_JOBS),) _xs_grhsim_build_emu \
		XS_GRHSIM_BUILD="$(abspath $(XS_FIRRTL_BUILD))" XS_GRHSIM_EMIT_CPP_DIR="$(abspath $(XS_FIRRTL_BUILD))/model" \
		XS_DIFFTEST_GEN_DIR="$(abspath $(XS_FIRRTL_HARNESS_INPUTS))/generated-src" \
		THIS_MAKEFILE="$(abspath $(XS_FIRRTL_HARNESS_INPUTS))/build-identity.json" \
		GRHSIM_MODEL_MAKE_J= \
		EMU_THREADS=0 EMU_OPTIMIZE="-std=c++20 -O3 -march=native -fno-strict-aliasing" \
		2>&1 | tee "$(XS_LOG_DIR_ABS)/xs_firrtl_compile_$(RUN_ID).log"; \
	pipeline_status=("$$?" "$${PIPESTATUS[@]}"); \
	status=$${pipeline_status[0]}; command_status=$${pipeline_status[1]}; tee_status=$${pipeline_status[2]}; \
	read -r ended_uptime unused_uptime < /proc/uptime; \
	elapsed_s=$$(awk -v start="$$started_uptime" -v end="$$ended_uptime" 'BEGIN {printf "%.2f", end-start}'); \
	termination_reason=exit; \
	if [ "$$command_status" -eq 137 ]; then termination_reason=timeout-or-sigkill; \
	elif [ "$$command_status" -eq 124 ]; then termination_reason=timeout; fi; \
	journal_status=0; \
	printf '{"scope":"run","stage":"compile-grhsim-cpp","event":"exit","time":%(%s)T,"exit_status":%s,"command_exit_status":%s,"tee_exit_status":%s,"elapsed_s":%s,"termination_reason":"%s"}\n' \
		-1 "$$status" "$$command_status" "$$tee_status" "$$elapsed_s" "$$termination_reason" >> "$$stage_log" || journal_status=$$?; \
	if [ "$$status" -eq 0 ] && [ "$$journal_status" -ne 0 ]; then status=$$journal_status; fi; \
	exit "$$status"

run_xs_firrtl_grhsim_emu:
	@$(MAKE) --no-print-directory _run_xs_grhsim_emu XS_GRHSIM_BUILD="$(abspath $(XS_FIRRTL_BUILD))"


.PHONY: clean_xs_grhsim clean_xs_rtl clean_xs_retired xs_grhsim_reemit xs_grhsim_emu xs_grhsim_build_emu
clean_xs_retired:
	@echo "[CLEAN] Retired scalar XiangShan RTL/models and legacy wolf/repcut outputs"
	@rm -rf -- "$(REPO_ROOT)/build/xs/rtl" "$(REPO_ROOT)/build/xs/grhsim" \
		"$(REPO_ROOT)/build/xs/wolf" \
		"$(REPO_ROOT)/build/xs/repcut" "$(REPO_ROOT)/ptmp/grhsim-active8" \
		"$(REPO_ROOT)/ptmp/grhsim-active8-verify" "$(REPO_ROOT)/ptmp/xs/wolf"

clean_xs_grhsim:
	@case "$(XS_GRHSIM_BUILD_ABS)" in \
		"$(REPO_ROOT)/ptmp/"?*|"$(REPO_ROOT)/build/"?*) ;; \
		*) echo "[FAIL] Refusing to clean outside repository build/ptmp directories"; exit 1 ;; \
	esac
	@echo "[CLEAN] $(XS_GRHSIM_BUILD_ABS)"
	@rm -rf -- "$(XS_GRHSIM_BUILD_ABS)"

clean_xs_rtl:
	@case "$(XS_RTL_BUILD_ABS)" in \
		"$(REPO_ROOT)/ptmp/"?*|"$(REPO_ROOT)/build/"?*) ;; \
		*) echo "[FAIL] Refusing to clean outside repository build/ptmp directories"; exit 1 ;; \
	esac
	@echo "[CLEAN] $(XS_RTL_BUILD_ABS)"
	@rm -rf -- "$(XS_RTL_BUILD_ABS)"

xs_grhsim_reemit: check_xs_aggregate_rtl
	@$(PYTHON) scripts/reemit_grhsim.py \
		--model "$(XS_GRHSIM_JSON_ABS)" --flow "$(XS_GRHSIM_BUILD_ABS)" \
		--overwrite \
		$(if $(strip $(XS_GRHSIM_MAX_FUNCTION_LINES)),--max-function-lines "$(XS_GRHSIM_MAX_FUNCTION_LINES)",) \
		--max-tu-bytes "$(XS_GRHSIM_MAX_TU_BYTES)" \
		$(grhsim_cpp_switches) \
		$(if $(filter 1,$(WOLVRIX_GRHSIM_WAVEFORM)),--emit-waveform,)

xs_grhsim_emu: xs_grhsim
	@$(MAKE) --no-print-directory xs_grhsim_build_emu

# Match the accepted aggregate benchmarks on the build host without extra flags.
xs_grhsim_build_emu: check_xs_aggregate_rtl
	@$(MAKE) --no-print-directory _xs_grhsim_build_emu

.PHONY: _xs_grhsim_build_emu _run_xs_grhsim_emu
_xs_grhsim_build_emu:
	@test -n "$(XS_GRHSIM_EMIT_CPP_DIR)" && test -f "$(XS_GRHSIM_EMIT_CPP_DIR)/Makefile" || { echo "[FAIL] Generate the GrhSIM C++ model before build-only emu"; exit 1; }
	@echo "[RUN] Building XiangShan emu with the GrhSIM generated model..."
	@NOOP_HOME=$(XS_NOOP_HOME) $(MAKE) -C $(XS_ROOT)/difftest emu \
		BUILD_DIR=$(XS_GRHSIM_BUILD_ABS)/emu \
		GEN_CSRC_DIR=$(XS_DIFFTEST_GEN_DIR_ABS) \
		NUM_CORES=$(XS_NUM_CORES) \
		WITH_CHISELDB=$(XS_WITH_CHISELDB) \
		WITH_CONSTANTIN=$(XS_WITH_CONSTANTIN) \
		VM_BUILD_JOBS=$(if $(VM_BUILD_JOBS),$(VM_BUILD_JOBS),$(XS_VM_BUILD_JOBS)) \
		GRHSIM=1 \
		GRHSIM_MODEL_DIR=$(abspath $(XS_GRHSIM_EMIT_CPP_DIR)) \
		GRHSIM_MODEL_CXXFLAGS="-std=c++20 -O3 -march=native -fno-strict-aliasing -DWOLVRIX_GRHSIM_PERF=$(WOLVRIX_GRHSIM_PERF) -DWOLVRIX_GRHSIM_SN_TIMING=$(WOLVRIX_GRHSIM_SN_TIMING)" \
		WOLVRIX_GRHSIM_WAVEFORM=$(WOLVRIX_GRHSIM_WAVEFORM)

# Compiler PGO for the GrhSIM emu: three-phase build (instrument, train on the
# production workload with difftest on, profile-use rebuild). Emitted sources are
# untouched; only compile/link flags change. The emu toolchain is clang (difftest
# default), so the flags use LLVM IR PGO: phase 2 writes raw profiles under
# XS_GRHSIM_PGO_DIR, llvm-profdata merges them, phase 3 consumes the
# merged .profdata. The PGO dir is wiped on every build, keeping the flow
# self-contained.
XS_GRHSIM_PGO_JOBS ?= $(if $(VM_BUILD_JOBS),$(VM_BUILD_JOBS),$(XS_VM_BUILD_JOBS))
XS_GRHSIM_PGO_DIR ?= $(XS_GRHSIM_BUILD_ABS)/pgo
LLVM_PROFDATA ?= llvm-profdata

.PHONY: xs_grhsim_emu_pgo xs_grhsim_build_emu_pgo
xs_grhsim_emu_pgo: xs_grhsim
	@$(MAKE) --no-print-directory xs_grhsim_build_emu_pgo

xs_grhsim_build_emu_pgo: check_xs_aggregate_rtl
	@test -n "$(XS_GRHSIM_EMIT_CPP_DIR)" && test -f "$(XS_GRHSIM_EMIT_CPP_DIR)/Makefile" || { echo "[FAIL] Generate the GrhSIM C++ model before PGO emu build"; exit 1; }
	@command -v "$(LLVM_PROFDATA)" >/dev/null || { echo "[FAIL] llvm-profdata not found (set LLVM_PROFDATA)"; exit 1; }
	@echo "[RUN] PGO phase 1/3: instrumented emu build (model + harness)"
	@rm -rf "$(XS_GRHSIM_PGO_DIR)" && mkdir -p "$(XS_GRHSIM_PGO_DIR)"
	@rm -f "$(XS_GRHSIM_EMIT_CPP_DIR)"/*.o "$(XS_GRHSIM_EMIT_CPP_DIR)"/libgrhsim_*.a
	@if [ -d "$(XS_GRHSIM_BUILD_ABS)/emu/grhsim-compile" ]; then \
		find "$(XS_GRHSIM_BUILD_ABS)/emu/grhsim-compile" -name '*.o' -delete; \
		rm -f "$(XS_GRHSIM_BUILD_ABS)/emu/grhsim-compile/emu"; \
	fi
	@NOOP_HOME=$(XS_NOOP_HOME) $(MAKE) -C $(XS_ROOT)/difftest emu \
		BUILD_DIR=$(XS_GRHSIM_BUILD_ABS)/emu \
		GEN_CSRC_DIR=$(XS_DIFFTEST_GEN_DIR_ABS) \
		NUM_CORES=$(XS_NUM_CORES) \
		WITH_CHISELDB=$(XS_WITH_CHISELDB) \
		WITH_CONSTANTIN=$(XS_WITH_CONSTANTIN) \
		VM_BUILD_JOBS=$(XS_GRHSIM_PGO_JOBS) \
		GRHSIM=1 \
		GRHSIM_MODEL_DIR=$(abspath $(XS_GRHSIM_EMIT_CPP_DIR)) \
		GRHSIM_MODEL_CXXFLAGS="-std=c++20 -O3 -fprofile-generate" \
		PGO_CFLAGS="-fprofile-generate" \
		PGO_LDFLAGS="-fprofile-generate" \
		WOLVRIX_GRHSIM_WAVEFORM=$(WOLVRIX_GRHSIM_WAVEFORM)
	@echo "[RUN] PGO phase 2/3: training run (difftest on, production run flags)"
	@cd "$(XS_GRHSIM_BUILD_ABS)/emu" && LLVM_PROFILE_FILE="$(XS_GRHSIM_PGO_DIR)/train-%p.profraw" \
		EMU_PROGRESS_EVERY_CYCLES="$(XS_PROGRESS_EVERY_CYCLES)" $(XS_EMU_PREFIX) ./emu \
		-i $(XS_ROOT_ABS)/ready-to-run/coremark-2-iteration.bin \
		--diff $(XS_ROOT_ABS)/ready-to-run/riscv64-nemu-interpreter-so \
		-b $(XS_LOG_BEGIN) -e $(XS_LOG_END) \
		$(if $(filter-out 0,$(XS_SIM_MAX_CYCLE)),-C $(XS_SIM_MAX_CYCLE),)
	@echo "[RUN] PGO phase 2/3: merge profiles with $(LLVM_PROFDATA)"
	@"$(LLVM_PROFDATA)" merge -output="$(XS_GRHSIM_PGO_DIR)/code.profdata" "$(XS_GRHSIM_PGO_DIR)"/*.profraw
	@echo "[RUN] PGO phase 3/3: profile-use rebuild"
	@rm -f "$(XS_GRHSIM_EMIT_CPP_DIR)"/*.o "$(XS_GRHSIM_EMIT_CPP_DIR)"/libgrhsim_*.a
	@find "$(XS_GRHSIM_BUILD_ABS)/emu/grhsim-compile" -name '*.o' -delete
	@rm -f "$(XS_GRHSIM_BUILD_ABS)/emu/grhsim-compile/emu"
	@NOOP_HOME=$(XS_NOOP_HOME) $(MAKE) -C $(XS_ROOT)/difftest emu \
		BUILD_DIR=$(XS_GRHSIM_BUILD_ABS)/emu \
		GEN_CSRC_DIR=$(XS_DIFFTEST_GEN_DIR_ABS) \
		NUM_CORES=$(XS_NUM_CORES) \
		WITH_CHISELDB=$(XS_WITH_CHISELDB) \
		WITH_CONSTANTIN=$(XS_WITH_CONSTANTIN) \
		VM_BUILD_JOBS=$(XS_GRHSIM_PGO_JOBS) \
		GRHSIM=1 \
		GRHSIM_MODEL_DIR=$(abspath $(XS_GRHSIM_EMIT_CPP_DIR)) \
		GRHSIM_MODEL_CXXFLAGS="-std=c++20 -O3 -fprofile-use=$(XS_GRHSIM_PGO_DIR)/code.profdata" \
		PGO_CFLAGS="-fprofile-use=$(XS_GRHSIM_PGO_DIR)/code.profdata" \
		PGO_LDFLAGS="-fprofile-use=$(XS_GRHSIM_PGO_DIR)/code.profdata" \
		WOLVRIX_GRHSIM_WAVEFORM=$(WOLVRIX_GRHSIM_WAVEFORM)

xs_ref_emu: check_xs_ref_rtl
	@if [ ! -f "$(XS_DIFFTEST_MACROS)" ]; then \
		$(MAKE) --no-print-directory -B xs_ref_rtl; \
	fi
	@echo "[RUN] Building XiangShan ref emu..."
	@mkdir -p "$(XS_LOG_DIR_ABS)"
	@$(eval RUN_ID := $(if $(RUN_ID),$(RUN_ID),$(shell date +%Y%m%d_%H%M%S)))
	@$(eval XS_BUILD_LOG_FILE := $(XS_LOG_DIR_ABS)/xs_ref_build_$(RUN_ID).log)
	@echo "[LOG] Capturing build output to: $(XS_BUILD_LOG_FILE)"
	@printf '' > "$(XS_BUILD_LOG_FILE)"
	@echo "[CMD] NOOP_HOME=$(XS_NOOP_HOME) $(MAKE) -C $(XS_ROOT)/difftest emu BUILD_DIR=$(XS_REF_BUILD_ABS) GEN_CSRC_DIR=$(XS_DIFFTEST_GEN_DIR_ABS) GEN_VSRC_DIR=$(XS_DIFFTEST_GEN_DIR_ABS) RTL_DIR=$(XS_REF_RTL_DIR_ABS) SIM_TOP_V=$(XS_REF_SIM_TOP_V) NUM_CORES=$(XS_NUM_CORES) RTL_SUFFIX=$(XS_RTL_SUFFIX) VM_BUILD_JOBS=$(XS_VM_BUILD_JOBS) WITH_CHISELDB=$(XS_WITH_CHISELDB) WITH_CONSTANTIN=$(XS_WITH_CONSTANTIN) $(if $(filter 1,$(XS_WAVEFORM)),EMU_TRACE=fst,)" | tee -a "$(XS_BUILD_LOG_FILE)"
	@set -o pipefail; NOOP_HOME=$(XS_NOOP_HOME) $(MAKE) -C $(XS_ROOT)/difftest emu \
		BUILD_DIR=$(XS_REF_BUILD_ABS) \
		GEN_CSRC_DIR=$(XS_DIFFTEST_GEN_DIR_ABS) \
		GEN_VSRC_DIR=$(XS_DIFFTEST_GEN_DIR_ABS) \
		RTL_DIR=$(XS_REF_RTL_DIR_ABS) \
		SIM_TOP_V=$(XS_REF_SIM_TOP_V) \
		NUM_CORES=$(XS_NUM_CORES) \
		RTL_SUFFIX=$(XS_RTL_SUFFIX) \
		VM_BUILD_JOBS=$(XS_VM_BUILD_JOBS) \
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

# Compiler PGO for the gsim emu, through the difftest gsim.mk three-phase flow
# (instrumented build -> training run on the production workload with difftest
# on -> profile-use rebuild). The toolchain is clang (gsim.mk GSIM_CXX), so the
# flow is LLVM IR PGO; PGO_BOLT=0 keeps the technique matched with the GrhSIM
# emu PGO build (llvm-bolt stays an orthogonal lever on both sides). The build
# goes to XS_GSIM_PGO_BUILD so the archived non-PGO emu under XS_GSIM_BUILD
# stays intact for A/B. Run it with: run_xs_gsim_emu XS_GSIM_BUILD=build/xs/gsim-pgo
xs_gsim_emu_pgo: xs_gsim_rtl
	@if [ ! -x "$(XS_GSIM_BIN)" ] && [ -f "$(REF_GSIM_ROOT)/Makefile" ]; then \
		echo "[RUN] Building reference gsim..."; \
		$(MAKE) --no-print-directory -C "$(REF_GSIM_ROOT)" build-gsim; \
	fi
	@echo "[RUN] Building XiangShan gsim emu with compiler PGO (instrument, train, profile-use)..."
	@mkdir -p "$(XS_LOG_DIR_ABS)"
	@$(eval RUN_ID := $(if $(RUN_ID),$(RUN_ID),$(shell date +%Y%m%d_%H%M%S)))
	@$(eval XS_BUILD_LOG_FILE := $(XS_LOG_DIR_ABS)/xs_gsim_pgo_build_$(RUN_ID).log)
	@echo "[LOG] Capturing build output to: $(XS_BUILD_LOG_FILE)"
	@printf '' > "$(XS_BUILD_LOG_FILE)"
	@echo "[CMD] NOOP_HOME=$(XS_NOOP_HOME) $(MAKE) $(if $(strip $(XS_VM_BUILD_JOBS)),-j $(XS_VM_BUILD_JOBS),) -C $(XS_ROOT)/difftest emu BUILD_DIR=$(XS_GSIM_PGO_BUILD_ABS) GEN_CSRC_DIR=$(XS_DIFFTEST_GEN_DIR_ABS) GEN_VSRC_DIR=$(XS_DIFFTEST_GEN_DIR_ABS) RTL_DIR=$(XS_RTL_DIR_ABS) SIM_TOP_V=$(XS_SIM_TOP_V) NUM_CORES=$(XS_NUM_CORES) RTL_SUFFIX=$(XS_RTL_SUFFIX) EMU_THREADS=$(XS_EMU_THREADS) VM_BUILD_JOBS=$(XS_VM_BUILD_JOBS) EMU_RANDOMIZE=0 WITH_CHISELDB=$(XS_WITH_CHISELDB) WITH_CONSTANTIN=$(XS_WITH_CONSTANTIN) GSIM=1 GSIM_BIN=$(XS_GSIM_BIN) PGO_WORKLOAD=$(XS_ROOT_ABS)/ready-to-run/coremark-2-iteration.bin PGO_MAX_CYCLE=$(if $(filter-out 0,$(XS_SIM_MAX_CYCLE)),$(XS_SIM_MAX_CYCLE),100000) PGO_EMU_ARGS=\"--diff $(XS_ROOT_ABS)/ready-to-run/riscv64-nemu-interpreter-so -b $(XS_LOG_BEGIN) -e $(XS_LOG_END) $(XS_RAM_TRACE_ARGS)\" PGO_BOLT=0 LLVM_PROFDATA=$(LLVM_PROFDATA)" | tee -a "$(XS_BUILD_LOG_FILE)"
	NOOP_HOME=$(XS_NOOP_HOME) $(MAKE) $(if $(strip $(XS_VM_BUILD_JOBS)),-j $(XS_VM_BUILD_JOBS),) -C $(XS_ROOT)/difftest emu \
		BUILD_DIR=$(XS_GSIM_PGO_BUILD_ABS) \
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
		PGO_WORKLOAD="$(XS_ROOT_ABS)/ready-to-run/coremark-2-iteration.bin" \
		PGO_MAX_CYCLE=$(if $(filter-out 0,$(XS_SIM_MAX_CYCLE)),$(XS_SIM_MAX_CYCLE),100000) \
		PGO_EMU_ARGS="--diff $(XS_ROOT_ABS)/ready-to-run/riscv64-nemu-interpreter-so -b $(XS_LOG_BEGIN) -e $(XS_LOG_END) $(XS_RAM_TRACE_ARGS)" \
		PGO_BOLT=0 \
		LLVM_PROFDATA="$(LLVM_PROFDATA)" \
		2>&1 | tee -a "$(XS_BUILD_LOG_FILE)"
	@if [ ! -x "$(XS_GSIM_PGO_BUILD_ABS)/emu" ]; then \
		echo "[FAIL] xs gsim pgo: emu build did not produce executable $(XS_GSIM_PGO_BUILD_ABS)/emu"; \
		exit 1; \
	fi

# Diagnostic gsim emu with the in-tree runtime profile feature enabled
# (GSIM_EMIT_RUNTIME_PROFILE=1: supernode activation / node / enode counters and
# the per-supernode fire-count TSV). Pure command-line variable injection into
# the difftest gsim.mk flow; the anchored gsim/gsim-pgo builds stay untouched.
# Run it with: run_xs_gsim_emu XS_GSIM_BUILD=build/xs/gsim-rtprof \
#   XS_EMU_PREFIX="EMU_RUNTIME_PROFILE=1 GSIM_SUPERNODE_TSV=<fire.tsv> taskset -c 2 ..."
xs_gsim_emu_rtprof: xs_gsim_rtl
	@if [ ! -x "$(XS_GSIM_BIN)" ] && [ -f "$(REF_GSIM_ROOT)/Makefile" ]; then \
		echo "[RUN] Building reference gsim..."; \
		$(MAKE) --no-print-directory -C "$(REF_GSIM_ROOT)" build-gsim; \
	fi
	@echo "[RUN] Building XiangShan gsim emu with runtime profile counters..."
	@mkdir -p "$(XS_LOG_DIR_ABS)"
	@$(eval RUN_ID := $(if $(RUN_ID),$(RUN_ID),$(shell date +%Y%m%d_%H%M%S)))
	@$(eval XS_BUILD_LOG_FILE := $(XS_LOG_DIR_ABS)/xs_gsim_rtprof_build_$(RUN_ID).log)
	@echo "[LOG] Capturing build output to: $(XS_BUILD_LOG_FILE)"
	@printf '' > "$(XS_BUILD_LOG_FILE)"
	@echo "[CMD] NOOP_HOME=$(XS_NOOP_HOME) $(MAKE) $(if $(strip $(XS_VM_BUILD_JOBS)),-j $(XS_VM_BUILD_JOBS),) -C $(XS_ROOT)/difftest emu BUILD_DIR=$(XS_GSIM_RTPROF_BUILD_ABS) GEN_CSRC_DIR=$(XS_DIFFTEST_GEN_DIR_ABS) GEN_VSRC_DIR=$(XS_DIFFTEST_GEN_DIR_ABS) RTL_DIR=$(XS_RTL_DIR_ABS) SIM_TOP_V=$(XS_SIM_TOP_V) NUM_CORES=$(XS_NUM_CORES) RTL_SUFFIX=$(XS_RTL_SUFFIX) EMU_THREADS=$(XS_EMU_THREADS) VM_BUILD_JOBS=$(XS_VM_BUILD_JOBS) EMU_RANDOMIZE=0 WITH_CHISELDB=$(XS_WITH_CHISELDB) WITH_CONSTANTIN=$(XS_WITH_CONSTANTIN) GSIM=1 GSIM_BIN=$(XS_GSIM_BIN) GSIM_EMIT_RUNTIME_PROFILE=1" | tee -a "$(XS_BUILD_LOG_FILE)"
	NOOP_HOME=$(XS_NOOP_HOME) $(MAKE) $(if $(strip $(XS_VM_BUILD_JOBS)),-j $(XS_VM_BUILD_JOBS),) -C $(XS_ROOT)/difftest emu \
		BUILD_DIR=$(XS_GSIM_RTPROF_BUILD_ABS) \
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
		GSIM_EMIT_RUNTIME_PROFILE=1 \
		2>&1 | tee "$(XS_BUILD_LOG_FILE)"
	@if [ ! -x "$(XS_GSIM_RTPROF_BUILD_ABS)/emu" ]; then \
		echo "[FAIL] xs gsim rtprof: emu build did not produce executable $(XS_GSIM_RTPROF_BUILD_ABS)/emu"; \
		exit 1; \
	fi

# Export the XiangShan graph and assignment trees after GSIM's fourth DCE.
XS_GSIM_EXPORT_DIR ?= $(CURDIR)/ptmp/gsim_precoarsen_export
.PHONY: xs_gsim_export_precoarsen
xs_gsim_export_precoarsen:
	@if [ ! -x "$(XS_GSIM_BIN)" ] && [ -f "$(REF_GSIM_ROOT)/Makefile" ]; then \
		echo "[RUN] Building reference gsim..."; \
		$(MAKE) --no-print-directory -C "$(REF_GSIM_ROOT)" build-gsim; \
	fi
	@test -f "$(XS_SIM_TOP_FIR)" || { echo "[FAIL] missing $(XS_SIM_TOP_FIR); run make xs_gsim_rtl first"; exit 1; }
	@mkdir -p "$(XS_GSIM_EXPORT_DIR)" "$(XS_LOG_DIR_ABS)"
	@$(eval RUN_ID := $(if $(RUN_ID),$(RUN_ID),$(shell date +%Y%m%d_%H%M%S)))
	@$(eval XS_GSIM_EXPORT_LOG := $(XS_LOG_DIR_ABS)/xs_gsim_export_precoarsen_$(RUN_ID).log)
	@echo "[LOG] Capturing gsim RemoveDeadNodes3 export to: $(XS_GSIM_EXPORT_LOG)"
	@set -o pipefail; { \
		$(XS_GSIM_BIN) \
			--supernode-max-size=$(XS_GSIM_SUPERNODE_MAX_SIZE) \
			--cpp-max-size-KB=8192 \
			--sep-mod=__DOT__ \
			--sep-aggr=__DOT__ \
			--dump-json --dump-assign-tree \
			--dump-stages=RemoveDeadNodes3 \
			--stop-after-stage=RemoveDeadNodes3 \
			--dir "$(XS_GSIM_EXPORT_DIR)" \
			"$(XS_SIM_TOP_FIR)"; \
	} 2>&1 | tee "$(XS_GSIM_EXPORT_LOG)"

run_xs_ref_emu:
	@test -x "$(XS_REF_BUILD_ABS)/emu" || { echo "[FAIL] Build the Verilator reference emu before running"; exit 1; }
	@set -o pipefail; \
	RUN_ID="$(if $(RUN_ID),$(RUN_ID),$$(date +%Y%m%d_%H%M%S))"; \
	LOG_DIR="$(XS_LOG_DIR_ABS)"; \
	mkdir -p "$$LOG_DIR"; \
	REF_LOG="$$LOG_DIR/xs_ref_$${RUN_ID}.log"; \
	REF_WAVEFORM="$(XS_WAVEFORM_DIR_ABS)/xs_ref_$${RUN_ID}.fst"; \
	printf '' > "$$REF_LOG"; \
	echo "[RUN] xs ref emu"; \
		echo "[CONFIG] Prebuilt Verilator reference: $(XS_REF_BUILD_ABS)/emu (uses its compiled RTL)"; \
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

run_xs_gsim_emu: check_xs_aggregate_rtl
	@if [ "$(XS_WAVEFORM)" != "0" ] || [ -n "$(XS_WAVEFORM_PATH)" ]; then \
		echo "[FAIL] xs gsim: waveform is unsupported in the current gsim simulator path"; \
		exit 1; \
	fi
	@set -o pipefail; \
	RUN_ID="$(if $(RUN_ID),$(RUN_ID),$$(date +%Y%m%d_%H%M%S))"; \
	LOG_DIR="$(XS_LOG_DIR_ABS)"; \
	mkdir -p "$$LOG_DIR"; \
	GSIM_LOG="$$LOG_DIR/xs_gsim_$${RUN_ID}.log"; \
	printf '' > "$$GSIM_LOG"; \
	echo "[RUN] xs gsim emu"; \
		echo "[RUN] XS_SIM_MAX_CYCLE=$(XS_SIM_MAX_CYCLE) XS_COMMIT_TRACE=$(XS_COMMIT_TRACE) XS_PROGRESS_EVERY_CYCLES=$(XS_PROGRESS_EVERY_CYCLES) XS_LOG_BEGIN=$(XS_LOG_BEGIN) XS_LOG_END=$(XS_LOG_END)"; \
		echo "[LOG] gsim: $$GSIM_LOG"; \
		echo "[CMD] cd $(XS_GSIM_BUILD_ABS) && EMU_PROGRESS_EVERY_CYCLES=$(XS_PROGRESS_EVERY_CYCLES) $(XS_EMU_PREFIX) ./emu -i $(XS_ROOT_ABS)/ready-to-run/coremark-2-iteration.bin $(XS_EMU_DIFF_ARGS) -b $(XS_LOG_BEGIN) -e $(XS_LOG_END) $(if $(filter-out 0,$(XS_SIM_MAX_CYCLE)),-C $(XS_SIM_MAX_CYCLE),) $(XS_RAM_TRACE_ARGS) $(if $(filter 1,$(XS_COMMIT_TRACE)),--dump-commit-trace,)"; \
		cd $(XS_GSIM_BUILD_ABS) && EMU_PROGRESS_EVERY_CYCLES="$(XS_PROGRESS_EVERY_CYCLES)" $(XS_EMU_PREFIX) ./emu \
			-i $(XS_ROOT_ABS)/ready-to-run/coremark-2-iteration.bin \
			$(XS_EMU_DIFF_ARGS) \
			-b $(XS_LOG_BEGIN) -e $(XS_LOG_END) \
			$(if $(filter-out 0,$(XS_SIM_MAX_CYCLE)),-C $(XS_SIM_MAX_CYCLE),) \
			$(XS_RAM_TRACE_ARGS) \
			$(if $(filter 1,$(XS_COMMIT_TRACE)),--dump-commit-trace,) \
			2>&1 | tee "$$GSIM_LOG"

.PHONY: run_xs_grhsim_emu
run_xs_grhsim_emu: check_xs_aggregate_rtl
	@$(MAKE) --no-print-directory _run_xs_grhsim_emu

_run_xs_grhsim_emu:
	@test -x "$(XS_GRHSIM_BUILD_ABS)/emu/emu" || { echo "[FAIL] Build the GrhSIM emu before running"; exit 1; }
	@if { [ "$(XS_WAVEFORM)" != "0" ] || [ -n "$(XS_WAVEFORM_PATH)" ]; } && [ "$(WOLVRIX_GRHSIM_WAVEFORM)" != "1" ]; then \
		echo "[FAIL] xs grhsim: runtime waveform requested, but model was emitted without waveform support; rebuild with WOLVRIX_GRHSIM_WAVEFORM=1"; \
		exit 1; \
	fi
	@set -o pipefail; \
	RUN_ID="$(if $(RUN_ID),$(RUN_ID),$$(date +%Y%m%d_%H%M%S))"; \
	LOG_DIR="$(XS_LOG_DIR_ABS)"; \
	GRHSIM_LOG="$$LOG_DIR/xs_grhsim_$${RUN_ID}.log"; \
	GRHSIM_WAVEFORM="$(if $(XS_WAVEFORM_PATH_ABS),$(XS_WAVEFORM_PATH_ABS),$(XS_WAVEFORM_DIR_ABS)/xs_grhsim_$${RUN_ID}.fst)"; \
	mkdir -p "$$LOG_DIR" "$$(dirname "$$GRHSIM_WAVEFORM")"; \
	printf '' > "$$GRHSIM_LOG"; \
		echo "[RUN] xs grhsim emu"; \
		echo "[RUN] XS_SIM_MAX_CYCLE=$(XS_SIM_MAX_CYCLE) XS_WAVEFORM=$(XS_WAVEFORM) XS_WAVEFORM_FULL=$(XS_WAVEFORM_FULL) XS_COMMIT_TRACE=$(XS_COMMIT_TRACE) XS_PROGRESS_EVERY_CYCLES=$(XS_PROGRESS_EVERY_CYCLES) XS_LOG_BEGIN=$(XS_LOG_BEGIN) XS_LOG_END=$(XS_LOG_END) XS_WAVEFORM_PATH=$(if $(XS_WAVEFORM_PATH_ABS),$(XS_WAVEFORM_PATH_ABS),)"; \
		echo "[LOG] grhsim: $$GRHSIM_LOG"; \
		if [ "$(XS_WAVEFORM)" = "1" ] || [ -n "$(XS_WAVEFORM_PATH)" ]; then \
			echo "[WAVEFORM] grhsim: $$GRHSIM_WAVEFORM"; \
		fi; \
		echo "[CMD] cd $(XS_GRHSIM_BUILD_ABS)/emu && EMU_PROGRESS_EVERY_CYCLES=$(XS_PROGRESS_EVERY_CYCLES) $(XS_EMU_PREFIX) ./emu -i $(XS_ROOT_ABS)/ready-to-run/coremark-2-iteration.bin $(XS_EMU_DIFF_ARGS) -b $(XS_LOG_BEGIN) -e $(XS_LOG_END) $(if $(filter-out 0,$(XS_SIM_MAX_CYCLE)),-C $(XS_SIM_MAX_CYCLE),) $(XS_RAM_TRACE_ARGS) $(if $(filter 1,$(XS_COMMIT_TRACE)),--dump-commit-trace,) $(if $(filter 1,$(XS_WAVEFORM))$(XS_WAVEFORM_PATH),$(if $(filter 1,$(XS_WAVEFORM_FULL)),--dump-wave-full,--dump-wave),) $(if $(filter 1,$(XS_WAVEFORM))$(XS_WAVEFORM_PATH),--wave-path $$GRHSIM_WAVEFORM,)"; \
		cd $(XS_GRHSIM_BUILD_ABS)/emu && EMU_PROGRESS_EVERY_CYCLES="$(XS_PROGRESS_EVERY_CYCLES)" $(XS_EMU_PREFIX) ./emu \
			-i $(XS_ROOT_ABS)/ready-to-run/coremark-2-iteration.bin \
			$(XS_EMU_DIFF_ARGS) \
			-b $(XS_LOG_BEGIN) -e $(XS_LOG_END) \
			$(if $(filter-out 0,$(XS_SIM_MAX_CYCLE)),-C $(XS_SIM_MAX_CYCLE),) \
			$(XS_RAM_TRACE_ARGS) \
			$(if $(filter 1,$(XS_COMMIT_TRACE)),--dump-commit-trace,) \
			$(if $(filter 1,$(XS_WAVEFORM))$(XS_WAVEFORM_PATH),$(if $(filter 1,$(XS_WAVEFORM_FULL)),--dump-wave-full,--dump-wave),) \
			$(if $(filter 1,$(XS_WAVEFORM))$(XS_WAVEFORM_PATH),--wave-path $$GRHSIM_WAVEFORM,) \
		2>&1 | tee "$$GRHSIM_LOG"

clean:
	@rm -rf build
	@rm -rf $(C910_WORK_DIR)
	@rm -rf $(XS_ROOT)/build


# ---- grhsim-perf-opt goal protocol (separate from legacy benchmark gates) ----
GRHSIM_SEARCH_BUILD ?=
GRHSIM_SEARCH_OLD ?=
GRHSIM_SEARCH_NEW ?=
GRHSIM_SEARCH_OUTPUT ?=
GRHSIM_SEARCH_THRESHOLD ?= 10
GRHSIM_SEARCH_MAX_NEW_HOST_MS ?=
GRHSIM_SEARCH_JOBS ?= 32
GRHSIM_SEARCH_CPU ?= 2
GRHSIM_SEARCH_MAKE_ARGS ?=

.PHONY: grhsim_perf_search_build grhsim_perf_search_bench test_grhsim_perf_search
grhsim_perf_search_build:
	@PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/grhsim_perf_search.py build \
		--output "$(GRHSIM_SEARCH_BUILD)" --jobs "$(GRHSIM_SEARCH_JOBS)" \
		--rtl "$(XS_RTL_DIR_ABS)" $(GRHSIM_SEARCH_MAKE_ARGS)

grhsim_perf_search_bench:
	@PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/grhsim_perf_search.py benchmark \
		--old "$(GRHSIM_SEARCH_OLD)" --new "$(GRHSIM_SEARCH_NEW)" \
		--output "$(GRHSIM_SEARCH_OUTPUT)" --threshold "$(GRHSIM_SEARCH_THRESHOLD)" \
		--cpu "$(GRHSIM_SEARCH_CPU)" --rtl "$(XS_RTL_DIR_ABS)" \
		$(if $(strip $(GRHSIM_SEARCH_MAX_NEW_HOST_MS)),--max-new-host-ms "$(GRHSIM_SEARCH_MAX_NEW_HOST_MS)")

test_grhsim_perf_search:
	@mkdir -p ptmp/grhsim-perf-search-tests
	@set -o pipefail; PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest discover \
		-s scripts -p test_grhsim_perf_search.py -v \
		2>&1 | tee ptmp/grhsim-perf-search-tests/unittest.log

GRHSIM_NONSINK_MODEL ?=
GRHSIM_NONSINK_OUTPUT ?=
.PHONY: analyze_grhsim_nonsink_publications
analyze_grhsim_nonsink_publications:
	@test -n "$(GRHSIM_NONSINK_MODEL)" -a -n "$(GRHSIM_NONSINK_OUTPUT)" || { echo "Set GRHSIM_NONSINK_MODEL and GRHSIM_NONSINK_OUTPUT"; exit 1; }
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/grhsim_nonsink_publication_stats.py \
		--model "$(GRHSIM_NONSINK_MODEL)" --output "$(GRHSIM_NONSINK_OUTPUT)"

GRHSIM_LAZY_SELECT_MODEL ?= ptmp/grhsim-perf-opt/NO00002-v1/model
GRHSIM_LAZY_SELECT_PROFILE ?= ptmp/grhsim-perf-opt/NO00003-baseline-profile/summary.json
GRHSIM_LAZY_SELECT_OUTPUT ?= ptmp/grhsim-perf-opt/NO00004-lazy-analysis/summary.json
GRHSIM_LAZY_SELECT_ARGS ?=
.PHONY: analyze_grhsim_lazy_select
analyze_grhsim_lazy_select:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/grhsim_lazy_select_stats.py \
		--model "$(GRHSIM_LAZY_SELECT_MODEL)" --profile "$(GRHSIM_LAZY_SELECT_PROFILE)" \
		--output "$(GRHSIM_LAZY_SELECT_OUTPUT)" $(GRHSIM_LAZY_SELECT_ARGS)

# Lossless storage for IR snapshots of failed, retired performance candidates.
# Keep the active NO00002 baseline and every binary/source/log unchanged.
GRHSIM_FAILED_IR_NODE ?=
.PHONY: archive_grhsim_perf_failed_ir restore_grhsim_perf_failed_ir
archive_grhsim_perf_failed_ir:
	@case "$(GRHSIM_FAILED_IR_NODE)" in NO00003|NO00004) ;; *) echo "Select a retired NO00003 or NO00004 node"; exit 1;; esac
	@rg -q '^\| 当前阶段 \| 失败' "pdocs/grhsim-perf-opt/$(GRHSIM_FAILED_IR_NODE).md"
	@set -euo pipefail; task_dir="$(CURDIR)/ptmp/grhsim-perf-opt/$(GRHSIM_FAILED_IR_NODE)-v1"; \
	for snapshot in xiangshan_flat_grh.json xiangshan_grhsim.json; do \
		task_file="$$task_dir/$$snapshot"; \
		if [ -f "$$task_file" ]; then sha256sum "$$task_file" > "$$task_file.archive.sha256"; fi; \
		test -s "$$task_file.archive.sha256"; \
		if [ ! -f "$$task_file.zst" ]; then zstd -q -T4 -3 --check --keep "$$task_file"; fi; \
		task_expected=$$(cut -d ' ' -f 1 "$$task_file.archive.sha256"); \
		task_actual=$$(zstd -q -d -c "$$task_file.zst" | sha256sum | cut -d ' ' -f 1); \
		test "$$task_actual" = "$$task_expected"; \
		if [ -f "$$task_file" ]; then rm -- "$$task_file"; fi; \
		printf 'Archived and verified %s\n' "$$snapshot"; \
	done

restore_grhsim_perf_failed_ir:
	@case "$(GRHSIM_FAILED_IR_NODE)" in NO00003|NO00004) ;; *) echo "Select a retired NO00003 or NO00004 node"; exit 1;; esac
	@set -euo pipefail; task_dir="$(CURDIR)/ptmp/grhsim-perf-opt/$(GRHSIM_FAILED_IR_NODE)-v1"; \
	for snapshot in xiangshan_flat_grh.json xiangshan_grhsim.json; do \
		task_file="$$task_dir/$$snapshot"; \
		if [ ! -f "$$task_file" ]; then zstd -q -d --keep "$$task_file.zst"; fi; \
		sha256sum --check "$$task_file.archive.sha256"; \
	done

F29_COLLISION_NAMES ?= $(F29_FULL_WORK)/node-names-v2
F29_COLLISION_EVIDENCE ?= $(F29_FULL_WORK)/unmatched-analysis/evidence.sqlite
F29_COLLISION_CLASSIFICATION ?= $(F29_COLLISION_NAMES)/grh-name-pattern-classification-v2.txt
F29_COLLISION_REASONS ?= $(F29_FULL_WORK)/unmatched-analysis/unmatched-reasons.tsv
F29_COLLISION_WORK ?= $(F29_FULL_WORK)/collision-analysis
.PHONY: analyze_f29_name_collisions
analyze_f29_name_collisions:
	@mkdir -p "$(abspath $(F29_COLLISION_WORK))"
	@set -o pipefail; PYTHONDONTWRITEBYTECODE=1 $(PYTHON) scripts/analyze_f29_name_collisions.py \
		--names "$(abspath $(F29_COLLISION_NAMES))" \
		--evidence "$(abspath $(F29_COLLISION_EVIDENCE))" \
		--classification "$(abspath $(F29_COLLISION_CLASSIFICATION))" \
		--unmatched-reasons "$(abspath $(F29_COLLISION_REASONS))" \
		--output "$(abspath $(F29_COLLISION_WORK))" 2>&1 | tee "$(abspath $(F29_COLLISION_WORK))/analysis.log"

include $(REPO_ROOT)/scripts/grhsim/simplify.mk
include $(REPO_ROOT)/scripts/grhsim/partition.mk
include $(REPO_ROOT)/scripts/grhsim/emit.mk
include $(REPO_ROOT)/scripts/grhsim/runtime.mk
include $(REPO_ROOT)/scripts/grhsim/replay.mk
include $(REPO_ROOT)/scripts/grhsim/reference.mk
include $(REPO_ROOT)/scripts/grhsim/difftest.mk
include $(REPO_ROOT)/scripts/grhsim/xiangshan.mk
include $(REPO_ROOT)/scripts/grhsim/xiangshan-build.mk
include $(REPO_ROOT)/scripts/grhsim/rob.mk
include $(REPO_ROOT)/scripts/grhsim/rtl-attribution.mk
include $(REPO_ROOT)/scripts/grhsim/logperf.mk
include $(REPO_ROOT)/scripts/grhsim/provenance.mk
include $(REPO_ROOT)/scripts/f56/gsim-structure.mk
include $(REPO_ROOT)/scripts/f56/compare-structure.mk
include $(REPO_ROOT)/scripts/f56/grhsim-structure.mk
include $(REPO_ROOT)/scripts/f56/micro.mk
include $(REPO_ROOT)/scripts/f58/event-census.mk
include $(REPO_ROOT)/scripts/f62/root.mk

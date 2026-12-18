SHELL := /bin/bash
.SHELLFLAGS := -eu -o pipefail -c
ROOT := $(abspath $(dir $(lastword $(MAKEFILE_LIST)))/../..)
SIDE ?= grhsim
# Only archived GRHSIM models can contain the old multiprecision header.
ifndef F62_NATIVE_ROOT
ifeq ($(SIDE),grhsim)
include $(ROOT)/scripts/f62/boost.mk
endif
endif
WORK ?= $(ROOT)/ptmp/firrtl-ingest/F62
export DRAMSIM3_HOME ?= $(WORK)/DRAMsim3
ROUND ?= R00
RUN := $(WORK)/rounds/$(ROUND)
ifdef F62_NATIVE_ROOT
F62_NATIVE_REV ?= $(shell git -C $(ROOT) rev-parse HEAD:testcase/xiangshan)
XS := $(F62_NATIVE_ROOT)/XiangShan-$(SIDE)
READY := $(F62_NATIVE_ROOT)/XiangShan-grhsim/ready-to-run
EMU_SUBDIR := $(SIDE)-compile
else
XS ?= $(WORK)/XiangShan
READY := $(XS)/ready-to-run
EMU_SUBDIR := gsim-compile
endif
RTL := $(XS)/build/rtl
FIR := $(RTL)/SimTop.fir
SOURCES := $(WORK)/sources.json
LOWER_THREADS ?= 1
GEN_SOURCES := $(RUN)/sources.json
GEN_ALLOCATOR ?=
GEN_MALLOC_CONF ?= narenas:4,background_thread:true,dirty_decay_ms:1000,muzzy_decay_ms:0
GEN_ENV = $(if $(GEN_ALLOCATOR),LD_PRELOAD="$(GEN_ALLOCATOR)" MALLOC_CONF="$(GEN_MALLOC_CONF)")
GSIM_HOME ?= $(WORK)/gsim
GSIM_BIN ?= $(GSIM_HOME)/build/gsim/gsim
GSIM_DIR := $(WORK)/rounds/R00/gsim
# The frozen reference is independent of the writable GSIM build directories.
FROZEN_GSIM := $(WORK)/deps/rounds/R00S/gsim
X3D_GSIM_DIR ?= $(if $(wildcard $(FROZEN_GSIM)/use/binary.sha256),$(FROZEN_GSIM),$(WORK)/rounds/R00S/gsim)
X3D_CONTROL ?= R12-x3d
X3D_CONTROL_DIR ?= $(WORK)/rounds/$(X3D_CONTROL)/grhsim
GRH_DIR := $(RUN)/grhsim
GRH_SOURCE ?= $(GRH_DIR)/model
TRAIN_SLP ?= 1
ifeq ($(filter 0 1,$(TRAIN_SLP)),)
$(error TRAIN_SLP must be 0 or 1)
endif
TOOLS ?= $(WORK)/build
JOBS ?= 28
CPU ?= 2
BUILD_CPUS ?= 0-1,3-12,14-17,19-28,30-31
LLVM ?= $(dir $(shell command -v clang++))
CLANG := $(abspath $(LLVM)/clang++)
PYTHON ?= $(ROOT)/.venv/bin/python
export NOOP_HOME := $(XS)
export TMPDIR := $(WORK)/tmp
export CCACHE_DIR := $(WORK)/ccache
export CCACHE_DISABLE := 1
export PYTHONDONTWRITEBYTECODE := 1
export PERF_BUILDID_DIR := $(WORK)/perf-cache
export LC_ALL := C
unexport GRHSIM_EVENT_CONTRACT GRHSIM_GUIDE_SOURCE GRHSIM_GUIDE_SAMPLE_PREFIX
unexport GRHSIM_SIMPLIFY_SPLIT_ARRAYS GRHSIM_PARTITION_SCALAR_STATE_READ_LOCALIZATION
unexport GRHSIM_PARTITION_MAX_GUARD_GROUP_STATES GRHSIM_TRACK_PROVENANCE
LOCAL_MAKE = $(MAKE) --no-print-directory -C $(ROOT) PYTHON=$(PYTHON) WOLVRIX_BUILD_DIR=$(TOOLS)
COMMON_GEN_OPTS = GRHSIM_PARTITION_MODE=event-two-layer \
	GRHSIM_PARTITION_EXACT_WAKE_SOURCES=1 GRHSIM_PARTITION_DUPLICATE_EPSILON=0.01 \
	GRHSIM_PARTITION_REQUIRE_PUBLICATION_SAVING=0 \
	GRHSIM_EMIT_MAX_TU_FUNCTIONS=32 GRHSIM_PARTITION_DISPATCH=gsim-byte \
	GRHSIM_EVENT_DYNAMIC_COUNTS=0 GRHSIM_PIPELINE_THREADS=16
GEN_OPTS = $(COMMON_GEN_OPTS) GRHSIM_EVENT_PARTITION_CAPACITY=15 \
	GRHSIM_EMIT_MAX_FUNCTION_OPS=64 GRHSIM_XS_GENERATION_TIMEOUT=1800s
SIMPLIFY_CHECKPOINT ?= $(WORK)/rounds/V131-x3d/grhsim/simplify/simplify.json
FAST_GEN_OPTS = $(COMMON_GEN_OPTS) GRHSIM_EVENT_PARTITION_CAPACITY=16 \
	GRHSIM_PARTITION_SEGMENT_MAX_OPS=3840 GRHSIM_EMIT_GSIM_BYTE_NODE_BUDGET=65536 \
	GRHSIM_EMIT_GSIM_BYTE_BATCH_BUDGET=262144 GRHSIM_EMIT_MAX_FUNCTION_OPS=128
F62_DIFFTEST_DIR ?= $(XS)/difftest
F62_MODEL_FLAGS ?= -DWOLVRIX_GRHSIM_WAVEFORM=0
DIFFTEST = $(MAKE) --no-print-directory -C $(F62_DIFFTEST_DIR) GSIM=1 WITH_DRAMSIM3=1 NUM_CORES=1 WITH_CHISELDB=0 WITH_CONSTANTIN=0 \
	EMU_THREADS=0 RTL_DIR=$(RTL) GEN_CSRC_DIR=$(XS)/build/generated-src GEN_VSRC_DIR=$(XS)/build/generated-src \
	GSIM_CXX=$(CLANG) EMU_OPTIMIZE='$(OPT)' GSIM_BIN=$(GSIM_BIN)

.PHONY: check
check:
	@mkdir -p $(TMPDIR)
	@$(PYTHON) -S $(ROOT)/scripts/f62/test_reporting.py
	@$(PYTHON) -S $(ROOT)/scripts/f62/test_x3d.py

.PHONY: prepare rtl inputs tools grh-gen gsim-gen
prepare:
	@mkdir -p $(RUN) $(TMPDIR) $(CCACHE_DIR) $(PERF_BUILDID_DIR)
	@test -s "$(DRAMSIM3_HOME)/build/libdramsim3.a" && test -s "$(DRAMSIM3_HOME)/configs/XiangShan.ini"
ifdef F62_NATIVE_ROOT
	@test "$$(git -C $(XS) rev-parse HEAD)" = "$(F62_NATIVE_REV)"
	@test "$$(git -C $(XS)/difftest rev-parse HEAD)" = "$$(git -C $(XS) rev-parse HEAD:difftest)"
else
	@test "$$(git -C $(XS) rev-parse HEAD)" = b0ff794eeb27bc6131fef1f634cc60a9c36cc0f2
endif

rtl: prepare
	+PATH="$(ROOT):$$PATH" $(MAKE) -C $(XS) sim-chirrtl GSIM=1 WITH_DRAMSIM3=1 NUM_CORES=1 CONFIG=DefaultConfig

inputs: prepare
	@test -s $(FIR) && test -s $(XS)/build/generated-src/difftest-extmodule.cpp
	@rg -q 'extmodule MemoryRequestHelper' $(FIR) && rg -q 'extmodule MemoryResponseHelper' $(FIR)
	+$(LOCAL_MAKE) xs_firrtl_inputs XS_ROOT=$(XS) XS_FIRRTL_INPUT=$(FIR) XS_FIRRTL_MANIFEST=$(SOURCES) XS_FIRRTL_ENABLED_LAYERS=
	@sha256sum $(FIR) $(SOURCES) $(XS)/build/generated-src/*.* $(XS)/ready-to-run/coremark-2-iteration.bin \
		$(XS)/ready-to-run/riscv64-nemu-interpreter-so $(DRAMSIM3_HOME)/configs/XiangShan.ini \
		$(DRAMSIM3_HOME)/build/libdramsim3.a $(GSIM_BIN) > $(WORK)/inputs.sha256
	@git -C $(XS) submodule status > $(WORK)/submodules.txt

tools: prepare
	+$(MAKE) -C $(GSIM_HOME) build-gsim -j$(JOBS) CXX=$(CLANG)
	+CMAKE_BUILD_PARALLEL_LEVEL=$(JOBS) $(LOCAL_MAKE) build CC=$(abspath $(LLVM)/clang) CXX=$(CLANG) \
		WOLVRIX_CMAKE_ARGS='-DSKBUILD_PLATLIB_DIR=. $(EXTRA_CMAKE_ARGS)' WOLVRIX_BUILD_TARGETS=wolvrix_python

.PHONY: gen-prepare verify-gen fast-gen fast-compile fast-run fast-screen
gen-prepare: prepare
	@sha256sum --quiet -c $(WORK)/inputs.sha256
	@test ! -e $(GRH_DIR)/model
	@mkdir -p $(GRH_DIR)
	@sha256sum $(TOOLS)/libwolvrix-lib.so $(TOOLS)/python/wolvrix/_wolvrix.so > $(RUN)/tools.sha256

grh-gen: gen-prepare
	@jq --argjson jobs $(LOWER_THREADS) '.firrtl_options.lower_threads = $$jobs' $(SOURCES) > $(GEN_SOURCES)
	+$(GEN_ENV) taskset -c $(BUILD_CPUS) $(LOCAL_MAKE) -j1 generate_grhsim_xiangshan_bench \
		GRHSIM_XIANGSHAN_BENCH_WORK=$(RUN) GRHSIM_XIANGSHAN_BENCH_GENERATION_DIR=$(GRH_DIR) \
		GRHSIM_XIANGSHAN_BENCH_SOURCES_MANIFEST=$(GEN_SOURCES) $(GEN_OPTS) $(GEN_EXTRA)
	+@$(SELF) verify-gen

fast-gen: gen-prepare
	@test -s "$(SIMPLIFY_CHECKPOINT)"
	+$(GEN_ENV) taskset -c $(BUILD_CPUS) $(LOCAL_MAKE) -j1 run_grhsim_emit GRHSIM_EMIT_SKIP_BUILD=1 \
		GRHSIM_EMIT_WORK=$(RUN) GRHSIM_EMIT_OUTPUT=$(GRH_DIR) GRHSIM_PIPELINE_INPUT="$(SIMPLIFY_CHECKPOINT)" \
		GRHSIM_PIPELINE_TOP=SimTop GRHSIM_EMIT_FROM_SIMPLIFY=1 GRHSIM_EMIT_COMPILE=0 GRHSIM_PIPELINE_STORE_CHECKPOINTS=0 \
		$(FAST_GEN_OPTS) $(GEN_EXTRA)
	+@$(SELF) verify-gen

verify-gen:
	@jq -e 'select(.success and .threads == 16) | {generation, generated}' $(GRH_DIR)/timing.json
	@test "$$(rg -c 'event verification summary: ownership=0 rule1=0 rule2=0 rule3=0 activation=0 two_layer=0 ' $(GRH_DIR)/run.log)" = 2
	@rg 'event local verification: violations=0 ' $(GRH_DIR)/run.log
	@rg 'event shape verification: violations=0 ' $(GRH_DIR)/run.log
	+@$(SELF) fingerprint

.PHONY: fingerprint
fingerprint:
	@cd $(GRH_DIR)/model && sha256sum *.cpp *.hpp Makefile > ../model.sha256
	@sha256sum $(GRH_DIR)/model.sha256

gsim-gen: prepare
	@sha256sum --quiet -c $(WORK)/inputs.sha256
	@mkdir -p $(GSIM_DIR)
	+/usr/bin/time -v -o $(GSIM_DIR)/time.txt $(DIFFTEST) gsim-gen-cpp BUILD_DIR=$(GSIM_DIR) > $(GSIM_DIR)/gen.log 2>&1
	@test -s $(GSIM_DIR)/gsim-compile/model/SimTop0.cpp

ifeq ($(SIDE),grhsim)
OUT := $(GRH_DIR)
else ifeq ($(SIDE),gsim)
ifdef F62_NATIVE_ROOT
OUT := $(RUN)/gsim
else
OUT := $(if $(filter 0,$(TRAIN_SLP)),$(WORK)/rounds/R00S/gsim,$(GSIM_DIR))
endif
else ifeq ($(SIDE),verilator)
# F64 supplies the prebuilt single-threaded SystemVerilog reference.
ifneq ($(filter-out prepare train trace run analyze x3d-verilator x3d-report,$(MAKECMDGOALS)),)
$(error SIDE=verilator only supports prebuilt models)
endif
OUT := $(RUN)/verilator
else
$(error SIDE must be grhsim, gsim or verilator)
endif
OPT := -O3 -march=native -fno-strict-aliasing -gline-tables-only -std=c++20 -Wno-psabi
PROFILE := $(OUT)/pgo
REFERENCE := $(WORK)/rounds/R00/$(SIDE)/pgo
ifeq ($(wildcard $(REFERENCE)/train.log),)
REFERENCE := $(if $(filter gsim,$(SIDE)),$(X3D_GSIM_DIR),$(WORK)/rounds/R12-x3d/grhsim)/pgo
endif
IMAGE := $(READY)/coremark-2-iteration.bin
REF := $(READY)/riscv64-nemu-interpreter-so
COMMON_ARGS := -i $(IMAGE) --diff $(REF) --dramsim3-ini $(DRAMSIM3_HOME)/configs/XiangShan.ini
EMU_ARGS := $(COMMON_ARGS) -b 0 -e 0
PHASE ?= use
STAGE := $(OUT)/$(PHASE)
MODEL := $(STAGE)/model
EXE := $(STAGE)/$(EMU_SUBDIR)/emu
RUN_EXE ?= $(OUT)/use/$(EMU_SUBDIR)/emu
ifeq ($(PHASE),train)
ifeq ($(TRAIN_SLP),0)
OPT += -fno-slp-vectorize
endif
PGO := -fprofile-generate=$(PROFILE)
else ifeq ($(PHASE),use)
PGO := -fprofile-use=$(PROFILE)/default.profdata -Werror=profile-instr-out-of-date
else ifeq ($(PHASE),fast)
PGO :=
else
$(error PHASE must be train, use or fast)
endif
ifeq ($(SIDE),grhsim)
HARNESS := $(ROOT)/scripts/f62
EXTRA_FLAGS := -I$(MODEL)
ARCHIVE := $(MODEL)/libgrhsim_SimTop.a
else
HARNESS := $(GSIM_DIR)/gsim-compile/model
endif
SELF = $(MAKE) --no-print-directory -f $(ROOT)/scripts/f62/Makefile

.PHONY: compile train pgo run analyze preflight
compile: prepare
	@sha256sum --quiet -c $(WORK)/inputs.sha256
	@mkdir -p $(STAGE)
ifneq ($(PHASE),fast)
	@mkdir -p $(PROFILE)
	@test "$(PHASE)" = train || test -s $(PROFILE)/default.profdata
	@test ! -e $(STAGE)/slp || grep -qx $(TRAIN_SLP) $(STAGE)/slp
	@echo $(TRAIN_SLP) > $(STAGE)/slp
endif
	@echo '$(strip $(OPT) $(PGO))' > $(STAGE)/options
ifdef F62_NATIVE_ROOT
	@cd $(OUT)/gen/$(EMU_SUBDIR)/model && sha256sum --quiet -c $(OUT)/model.sha256
ifeq ($(SIDE),grhsim)
	@mkdir $(MODEL)
	@cp -p $(OUT)/gen/grhsim-compile/model/* $(MODEL)/
	@sha256sum --quiet -c $(WORK)/tools.sha256
# The native backend owns the feature defines and resolves libfst via the release CLI.
	+$(F62_BUILD_SCOPE) /usr/bin/time -v -o $(STAGE)/build.time \
		taskset -c $(BUILD_CPUS) $(MAKE) --no-print-directory -C $(F62_DIFFTEST_DIR) -j$(JOBS) emu \
		GRHSIM=1 DESIGN_DIR=$(XS) SIM_TOP=SimTop WITH_DRAMSIM3=1 NUM_CORES=1 WITH_CHISELDB=0 WITH_CONSTANTIN=0 \
		EMU_THREADS=0 BUILD_DIR=$(STAGE) RTL_DIR=$(RTL) GEN_CSRC_DIR=$(XS)/build/generated-src \
		GEN_VSRC_DIR=$(XS)/build/generated-src GRHSIM_MODEL_DIR=$(MODEL) GRHSIM_CXX=$(CLANG) \
		GRHSIM_CXXFLAGS='$(OPT)' PGO_CFLAGS='$(PGO)' PGO_LDFLAGS='$(PGO)' > $(STAGE)/build.log 2>&1
	@grep -q -- '-DGRHSIM ' $(STAGE)/grhsim-compile/host.args
	@grep -Fq -- '$(PGO) -DWOLVRIX_GRHSIM_WAVEFORM=1 -DWOLVRIX_GRHSIM_SNAPSHOT=1' $(STAGE)/grhsim-compile/host.args
	@grep -Fq -- 'libwolvrix-libfst.a' $(STAGE)/grhsim-compile/host.args
	@nm -C $(EXE) | grep -E ' T GrhSIM_SimTop::(dump_waveform|save_snapshot|load_snapshot)\(' > $(STAGE)/symbols.txt
	@test "$$(wc -l < $(STAGE)/symbols.txt)" -eq 3
else
	+$(F62_BUILD_SCOPE) /usr/bin/time -v -o $(STAGE)/build.time taskset -c $(BUILD_CPUS) $(DIFFTEST) -j$(JOBS) gsim-build-emu \
		BUILD_DIR=$(STAGE) GSIM_GEN_CSRC_DIR=$(OUT)/gen/gsim-compile/model \
		PGO_CFLAGS='$(PGO)' PGO_LDFLAGS='$(PGO)' > $(STAGE)/build.log 2>&1
endif
else
ifeq ($(SIDE),grhsim)
	@mkdir -p $(MODEL)
	@cp -p $(GRH_SOURCE)/*.{hpp,cpp} $(GRH_SOURCE)/Makefile $(MODEL)/
	+/usr/bin/time -v -o $(STAGE)/model.time taskset -c $(BUILD_CPUS) $(MAKE) -C $(MODEL) -j$(JOBS) \
		GRHSIM_MODEL_PCH=1 CXX=$(CLANG) CXXFLAGS='$(OPT) $(PGO) -DWOLVRIX_GRHSIM_PERF=0 $(F62_MODEL_FLAGS) -DWOLVRIX_GRHSIM_SN_TIMING=0' \
		> $(STAGE)/model.log 2>&1
endif
	+/usr/bin/time -v -o $(STAGE)/build.time taskset -c $(BUILD_CPUS) $(DIFFTEST) -j$(JOBS) gsim-build-emu \
		BUILD_DIR=$(STAGE) GSIM_GEN_CSRC_DIR=$(HARNESS) PGO_CFLAGS='$(PGO) $(EXTRA_FLAGS) $(F62_DRIVER_FLAGS)' \
		PGO_LDFLAGS='$(PGO) $(ARCHIVE) $(F62_DRIVER_LIBS)' > $(STAGE)/build.log 2>&1
endif
	@test -x $(EXE)
	@sha256sum $(EXE) > $(STAGE)/binary.sha256
	@size -A $(EXE) > $(STAGE)/size.txt

train: prepare
	@sha256sum --quiet -c $(OUT)/train/binary.sha256
	@if test -e $(OUT)/train/slp; then grep -qx $(TRAIN_SLP) $(OUT)/train/slp; else test "$(TRAIN_SLP)" = 1; fi
	@mkdir -p $(PROFILE)
	@test ! -e $(PROFILE)/train.profraw
	@cd $(PROFILE) && LLVM_PROFILE_FILE=$(PROFILE)/train.profraw /usr/bin/time -v -o train.time \
		taskset -c $(CPU) $(OUT)/train/$(EMU_SUBDIR)/emu $(EMU_ARGS) --dramsim3-outdir $(PROFILE) > train.log 2>&1
	@rg 'HIT GOOD TRAP' $(PROFILE)/train.log
	@$(PYTHON) -S $(ROOT)/scripts/f62/measure.py $(PROFILE) $(REFERENCE)
	@$(LLVM)/llvm-profdata merge $(PROFILE)/train.profraw -o $(PROFILE)/default.profdata
	@$(LLVM)/llvm-profdata show --topn=20 $(PROFILE)/default.profdata > $(PROFILE)/summary.txt
	@sha256sum $(PROFILE)/default.profdata > $(PROFILE)/profile.sha256

pgo:
	+$(SELF) compile PHASE=train
	+$(SELF) train
	+$(SELF) compile PHASE=use

fast-compile:
	+$(SELF) compile SIDE=grhsim PHASE=fast PGO=
	+$(SELF) static SIDE=grhsim PHASE=fast

fast-screen:
	+$(SELF) fast-gen
	+$(SELF) fast-compile
	+$(SELF) fast-run

LABEL ?= sample
MEASURE := $(RUN)/measure/$(LABEL)-$(SIDE)
EVENTS ?= cycles:u,instructions:u,branches:u,branch-misses:u,task-clock,duration_time
X3D_EVENTS := cycles:u,instructions:u,branches:u,branch-misses:u,ic_cache_fill_sys:u,task-clock,duration_time

fast-run: EVENTS := $(X3D_EVENTS)
fast-run: MEASURE := $(RUN)/measure/$(LABEL)-fast-grhsim
fast-run: prepare
	@sha256sum --quiet -c $(WORK)/inputs.sha256 $(GRH_DIR)/fast/binary.sha256
	@mkdir -p $(RUN)/measure
	@mkdir $(MEASURE)
	@cp $(GRH_DIR)/fast/{binary.sha256,options} $(WORK)/inputs.sha256 $(MEASURE)
	@echo $(CPU) > $(MEASURE)/cpu
	@cd $(MEASURE) && exec 9>$(WORK)/cpu$(CPU).lock && flock 9 && cp /proc/stat before && \
		taskset -c $(CPU) numactl --membind=0 setarch x86_64 -R perf stat -x, -o stat.csv \
		-e $(EVENTS) /usr/bin/time -v -o time.txt $(GRH_DIR)/fast/$(EMU_SUBDIR)/emu $(EMU_ARGS) \
		--dramsim3-outdir $(MEASURE) > emu.log 2>&1 && cp /proc/stat after
	@$(PYTHON) -S $(ROOT)/scripts/f62/measure.py --fast $(MEASURE)

preflight: prepare
	@taskset -c $(CPU) perf stat -x, -o $(RUN)/preflight.csv -e $(EVENTS) sha256sum $(IMAGE) > /dev/null
	@cat $(RUN)/preflight.csv

# An X3D worker must fail immediately on contention: two batches could
# otherwise each hold half the cores while waiting for the other half.
ifneq ($(X3D_BARRIER),)
CPU_LOCK := flock -n 9
WAIT_FOR_BATCH := touch ready && flock -s $(X3D_BARRIER) true && test -e $(X3D_BARRIER).go &&
else
CPU_LOCK := flock 9
endif
run: prepare
	@test "$(RUN_EXE)" = "$$(cut -d' ' -f3- $(OUT)/use/binary.sha256)"
	@sha256sum --quiet -c $(WORK)/inputs.sha256 $(OUT)/use/binary.sha256 $(PROFILE)/profile.sha256
	@for stage in train use; do if test -e $(OUT)/$$stage/slp; then grep -qx $(TRAIN_SLP) $(OUT)/$$stage/slp; else test "$(TRAIN_SLP)" = 1; fi; done
	@mkdir -p $(RUN)/measure
	@mkdir $(MEASURE)
	@cp $(OUT)/use/binary.sha256 $(PROFILE)/profile.sha256 $(WORK)/inputs.sha256 $(MEASURE)
	@echo $(CPU) > $(MEASURE)/cpu
	@echo $(TRAIN_SLP) > $(MEASURE)/train-slp
	@for stage in train use; do if test -s $(OUT)/$$stage/options; then \
		cp $(OUT)/$$stage/options $(MEASURE)/$$stage-options; \
	else test "$(TRAIN_SLP)" = 1; fi; done
	@cd $(MEASURE) && exec 9>$(WORK)/cpu$(CPU).lock && $(CPU_LOCK) && $(WAIT_FOR_BATCH) cp /proc/stat before && \
		taskset -c $(CPU) perf stat -x, -o stat.csv \
		-e $(EVENTS) /usr/bin/time -v -o time.txt $(RUN_EXE) $(EMU_ARGS) \
		--dramsim3-outdir $(MEASURE) > emu.log 2>&1 && cp /proc/stat after
	+@$(SELF) analyze

analyze:
	@$(PYTHON) -S $(ROOT)/scripts/f62/measure.py $(PROFILE) $(REFERENCE) $(MEASURE)

# F62 R11 and later use independent TRAIN_SLP=0 profiles on the local 7950X3D.
X3D_ROOT := $(RUN)/x3d/$(LABEL)
X3D_VERILATOR_DIR ?= $(RUN)/verilator
X3D_TARGETS := x3d-run x3d-pairs x3d-screen x3d-dev x3d-verilator
.PHONY: $(X3D_TARGETS) x3d-report
$(X3D_TARGETS): TRAIN_SLP := 0
$(X3D_TARGETS): EVENTS := $(X3D_EVENTS)
$(X3D_TARGETS): prepare
	@test "$(TRAIN_SLP)" = 0
	@taskset -c 2 numactl --membind=0 setarch x86_64 -R $(PYTHON) -S -u $(ROOT)/scripts/f62/x3d.py \
		$@ $(X3D_ROOT) $(SIDE) $(if $(filter x3d-verilator,$@),$(X3D_VERILATOR_DIR),$(GRH_DIR) $(X3D_GSIM_DIR)) \
		$(if $(filter x3d-dev,$@),$(X3D_CONTROL_DIR)) \
		$(SELF) run TRAIN_SLP=0 EVENTS=$(EVENTS)

x3d-report:
	@$(PYTHON) -S $(ROOT)/scripts/f62/x3d.py $@ $(X3D_ROOT)

.PHONY: pair reverse report trace record static
pair:
	+$(SELF) run SIDE=gsim
	+$(SELF) run SIDE=grhsim
reverse:
	+$(SELF) run SIDE=grhsim
	+$(SELF) run SIDE=gsim

LABELS ?= $(LABEL)
report:
	@$(PYTHON) -S $(ROOT)/scripts/f62/report.py $(RUN) $(LABELS)

TRACE := $(RUN)/$(if $(filter fast,$(PHASE)),plain-trace,trace)/$(SIDE)
TRACE_REFERENCE ?= $(if $(wildcard $(WORK)/rounds/R12-x3d/trace/grhsim/trace.json),$(WORK)/rounds/R12-x3d,$(WORK)/rounds/R00)/trace
trace: prepare
	@test "$(PHASE)" = use || test "$(PHASE)" = fast
	@sha256sum --quiet -c $(WORK)/inputs.sha256 $(STAGE)/binary.sha256 $(if $(filter use,$(PHASE)),$(PROFILE)/profile.sha256)
	@mkdir -p $(dir $(TRACE))
	@mkdir $(TRACE)
	@cd $(TRACE) && flock $(WORK)/cpu$(CPU).lock taskset -c $(CPU) $(EXE) \
		$(COMMON_ARGS) -b 0 -e 1000000000 --dump-commit-trace --dramsim3-outdir $(TRACE) > emu.log 2>&1
	@rg 'HIT GOOD TRAP' $(TRACE)/emu.log
	@$(PYTHON) -S $(ROOT)/scripts/f62/trace.py $(TRACE) $(TRACE_REFERENCE)/$(SIDE)

RECORD := $(RUN)/record/$(LABEL)-$(SIDE)
record: prepare
	@sha256sum --quiet -c $(WORK)/inputs.sha256 $(OUT)/use/binary.sha256 $(PROFILE)/profile.sha256
	@mkdir -p $(RUN)/record
	@mkdir $(RECORD)
	@cd $(RECORD) && flock $(WORK)/cpu$(CPU).lock taskset -c $(CPU) perf record -o perf.data \
		-e cycles:u -e instructions:u -e branch-misses:u -F 2500 $(OUT)/use/$(EMU_SUBDIR)/emu \
		$(EMU_ARGS) --dramsim3-outdir $(RECORD) > emu.log 2>&1
	@rg 'HIT GOOD TRAP' $(RECORD)/emu.log
	@cd $(RECORD) && perf report --stdio --no-children -n --percent-limit 0.03 --sort symbol -i perf.data > report.txt

static: prepare
	@sha256sum --quiet -c $(STAGE)/binary.sha256
	@objdump -d -j .text --no-show-raw-insn $(EXE) | \
		awk '/^[[:space:]]*[[:xdigit:]]+:/ {count++; branches+=($$2 ~ /^j/); calls+=($$2 ~ /^call/)} \
		END {print "instructions", count; print "jumps", branches; print "calls", calls}' | tee $(STAGE)/instructions.txt

GOLDEN := $(WORK)/golden
FIRTOOL ?= $(GOLDEN)/firtool
FIRTOOL_REPO ?= https://repo.maven.apache.org/maven2
FIRTOOL_URL := $(FIRTOOL_REPO)/org/chipsalliance/llvm-firtool/1.62.1/llvm-firtool-1.62.1-linux-x64.jar
VERILATOR ?= verilator

.PHONY: golden-tool golden-rtl golden-build golden-trace
golden-tool: prepare
	@mkdir -p $(GOLDEN)
	@cd $(GOLDEN) && curl -fsSL --retry 2 $(FIRTOOL_URL) -o firtool.jar && \
		echo "63acdcb58ed12d4c1aa0ecdedc6e2425a252e94eefb75df9253c118d7d222039  firtool.jar" | sha256sum -c - && \
		unzip -p firtool.jar '*/linux-x64/bin/firtool' > firtool && chmod +x firtool && ./firtool --version

golden-rtl: prepare
	@sha256sum --quiet -c $(WORK)/inputs.sha256
	@mkdir -p $(GOLDEN)/rtl
	@cd $(GOLDEN) && taskset -c $(BUILD_CPUS) $(FIRTOOL) -O=release --disable-annotation-unknown \
		--lowering-options=explicitBitcast,disallowLocalVariables,disallowPortDeclSharing,locationInfoStyle=none \
		--split-verilog -o $(GOLDEN)/rtl $(FIR) > firtool.log 2>&1
	@test -s $(GOLDEN)/rtl/SimTop.sv

golden-build: prepare
	@sha256sum --quiet -c $(WORK)/inputs.sha256
	@mkdir -p $(GOLDEN)/build
	+taskset -c $(BUILD_CPUS) $(MAKE) -j$(JOBS) -C $(XS)/difftest emu BUILD_DIR=$(GOLDEN)/build \
		GEN_CSRC_DIR=$(XS)/build/generated-src GEN_VSRC_DIR=$(XS)/build/generated-src \
		RTL_DIR=$(GOLDEN)/rtl SIM_TOP_V=$(GOLDEN)/rtl/SimTop.sv NUM_CORES=1 WITH_CHISELDB=0 \
		WITH_CONSTANTIN=0 EMU_THREADS=0 WITH_DRAMSIM3=1 VERILATOR=$(VERILATOR) \
		VM_BUILD_JOBS=$(JOBS) > $(GOLDEN)/build.log 2>&1
	@sha256sum $(GOLDEN)/build/emu > $(GOLDEN)/binary.sha256

golden-trace: prepare
	@sha256sum --quiet -c $(WORK)/inputs.sha256 $(GOLDEN)/binary.sha256
	@mkdir $(GOLDEN)/trace
	@cd $(GOLDEN)/trace && flock $(WORK)/cpu$(CPU).lock taskset -c $(CPU) $(GOLDEN)/build/emu \
		$(COMMON_ARGS) -b 0 -e 1000000000 --dump-commit-trace --dramsim3-outdir $(GOLDEN)/trace > emu.log 2>&1
	@rg 'HIT GOOD TRAP' $(GOLDEN)/trace/emu.log
	@$(PYTHON) -S $(ROOT)/scripts/f62/trace.py $(GOLDEN)/trace $(TRACE_REFERENCE)/grhsim

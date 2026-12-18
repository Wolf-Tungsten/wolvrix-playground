# Reuse the F63 isolated release launcher and the F62 CoreMark harness.
NATIVE ?= $(F64)
N_RUN = $(F64)/$(LABEL)
F64 = $(ROOT)/ptmp/firrtl-ingest/F64
include scripts/f63/Makefile
export TMPDIR := $(F64)/tmp
export CCACHE_DISABLE := 1
TESTS := ingest-stmt-lowerer ingest-stmt-lowerer-errors ingest-graph-assembly-instance ingest-graph-assembly-instance-dedup ingest-mixed
empty :=
space := $(empty) $(empty)

.PHONY: rebuild
rebuild:
	+$(D26_ENV) && CMAKE_BUILD_PARALLEL_LEVEL=$(N_JOBS) $(MAKE) --no-print-directory test_wolvrix \
		CC=$(LLVM)/clang CXX=$(LLVM)/clang++ WOLVRIX_BUILD_DIR=$(N_TOOLS) WOLVRIX_DIR=$(ROOT)/wolvrix \
		WOLVRIX_BUILD_TARGETS='wolvrix_python wolvrix-libfst grhsim-emit-reference $(TESTS)' \
		WOLVRIX_TEST_REGEX='^($(subst $(space),|,$(TESTS)))$$' WOLVRIX_CMAKE_ARGS='$(PR_BUILD_FLAGS)' \
		WOLVRIX_TEST_TMP=$(TMPDIR) WOLVRIX_TEST_CCACHE=$(F64)/ccache
	@mkdir -p $(N_RUN)
	@cmp $(N_CLI) $(N_RELEASE)
	@sha256sum $(N_CLI) $(N_RELEASE) $(N_TOOLS)/{libwolvrix-lib.so,libwolvrix-libfst.a,python/wolvrix/_wolvrix.so} > $(N_RUN)/tools.sha256

INPUT ?= sv
SV_RUN ?= $(F63)/sv-solo/R00
COST ?= $(F63)/build-cost/R01
CONTROL := $(COST)/release
ifeq ($(INPUT),sv)
DESIGN := $(SV_RUN)/XiangShan-verilator
MODE := CHISEL_TARGET=systemverilog
TOP := SimTop.sv
else ifeq ($(INPUT),fir)
DESIGN := $(COST)/XiangShan-grhsim
TOP := SimTop.fir
else
$(error INPUT must be sv or fir)
endif
RTL := $(DESIGN)/build/rtl
GENERATED := $(DESIGN)/build/generated-src
WORKDIR := $(N_RUN)/$(INPUT)
GRH := $(WORKDIR)/grhsim
OUT := $(GRH)/gen
CPP := $(OUT)/grhsim-compile/model
.PHONY: generate
generate:
	@test ! -e $(OUT) || { echo "Choose a fresh LABEL for model generation"; exit 1; }
	@mkdir -p $(TMPDIR) $(OUT)
	@sha256sum --quiet -c $(N_RUN)/tools.sha256
	@cp $(N_RUN)/tools.sha256 $(WORKDIR)/
	@for f in difftest-state.h difftest-dpic.cpp difftest-dpic.h DifftestMacros.svh; do \
		cmp $(GENERATED)/$$f $(COST)/XiangShan-grhsim/build/generated-src/$$f; done
ifeq ($(INPUT),sv)
	@grep -vE '/(compat/|rtl\.f$$)' $(SV_RUN)/sv/inputs.sha256 > $(WORKDIR)/inputs.sha256
else
	@grep -F -e '/XiangShan-grhsim/' -e '/DRAMsim3/' $(CONTROL)/inputs.sha256 > $(WORKDIR)/inputs.sha256
	@sha256sum $(N_DT)/src/test/vsrc/common/*.v >> $(WORKDIR)/inputs.sha256
endif
	@sha256sum --quiet --strict -c $(WORKDIR)/inputs.sha256
	+@ulimit -c 0; ulimit -s 65536; NOOP_HOME=$(N_SRC) $(N_GEN_SCOPE) env LD_PRELOAD=/lib/x86_64-linux-gnu/libjemalloc.so.2 \
		MALLOC_CONF=narenas:4,background_thread:true,dirty_decay_ms:1000,muzzy_decay_ms:0 \
		/usr/bin/time -v -o $(GRH)/gen.time taskset -c $(N_CPUS) $(MAKE) -C $(N_SRC) -o $(RTL)/$(TOP) \
		emu-mk GRHSIM=1 $(MODE) $(N_CONFIG) EMU_THREADS=0 GRHSIM_BIN=$(N_CLI) BUILD_DIR=$(OUT) \
		RTL_DIR=$(RTL) GEN_CSRC_DIR=$(GENERATED) GEN_VSRC_DIR=$(GENERATED) > $(GRH)/gen.log 2>&1
	@cd $(CPP) && sha256sum * > $(GRH)/model.sha256
	+@$(MAKE) --no-print-directory -f scripts/f64/Makefile verify-model
	@grep -E 'Elapsed|Maximum resident' $(GRH)/gen.time

.PHONY: verify-model
verify-model:
	+@$(COREMARK) prepare
	@sha256sum --quiet --strict -c $(WORKDIR)/{inputs,tools}.sha256
	@cd $(CPP) && sha256sum --quiet --strict -c $(GRH)/model.sha256
	@for api in dump_waveform save_snapshot load_snapshot; do grep -q "$$api" $(CPP)/grhsim_SimTop.hpp; done
ifeq ($(INPUT),sv)
	@cmp <(awk '/\/build\/rtl\/.*\.(sv|v)$$/{print $$2}' $(WORKDIR)/inputs.sha256) $(OUT)/grhsim-compile/rtl.f
	@test "$$(grep -hF 'Assertion failed at' $(CPP)/*.cpp | wc -l)" = 47
else
	@cmp $(GRH)/model.sha256 $(CONTROL)/grhsim/model.sha256
endif

# The F63 RTL checkouts predate the GRHSIM adapter used to compile the models.
F64_RTL_REV := 684c8f07ad1e077b0ce3061d74a0497a83b80edc
COREMARK = $(BASE) F62_NATIVE_ROOT=$(F64) F62_NATIVE_REV=$(F64_RTL_REV) \
	XS=$(DESIGN) READY=$(DESIGN)/ready-to-run \
	WORK=$(WORKDIR) RUN=$(WORKDIR) SIDE=grhsim GRHSIM_BIN=$(N_CLI) F62_DIFFTEST_DIR=$(N_DT) \
	TRAIN_SLP=0 JOBS=$(N_JOBS) CPU=2 REFERENCE=$(CONTROL)/grhsim/pgo TRACE_REFERENCE=$(CONTROL)/trace

.PHONY: train-build fast train use pgo trace reference runtime
train-build:
	+$(COREMARK) compile PHASE=train
fast:
	+$(COREMARK) compile PHASE=fast
train:
	+$(COREMARK) train
use:
	+$(COREMARK) compile PHASE=use
pgo:
	+$(COREMARK) pgo
trace:
	+$(COREMARK) trace
reference:
	+$(D26_ENV) && $(MAKE) --no-print-directory test_grhsim_emit_reference \
		GRHSIM_EMIT_SKIP_BUILD=1 WOLVRIX_BUILD_DIR=$(N_TOOLS) GRHSIM_EMIT_WORK=$(N_RUN)/reference \
		GRHSIM_TEST_CXX=$(LLVM)/clang++ GRHSIM_TEST_COMPILE_JOBS=4
runtime:
	+$(D26_ENV) && $(MAKE) --no-print-directory test_grhsim_emit_runtime \
		GRHSIM_EMIT_SKIP_BUILD=1 WOLVRIX_BUILD_DIR=$(N_TOOLS) GRHSIM_EMIT_WORK=$(N_RUN)/runtime \
		GRHSIM_TEST_CXX=$(LLVM)/clang++

# The MicroBench and Linux checks use CCD1.
SMOKE_PHASE ?= use
DBG_CMD = $(MAKE) --no-print-directory -f scripts/f63/Makefile DBG=$(WORKDIR) \
	DBG_PHASE=$(SMOKE_PHASE) N_READY=$(DESIGN)/ready-to-run TMPDIR=$(TMPDIR)
.PHONY: smoke verify-smoke combined verify-trace
smoke:
	@sha256sum --quiet -c $(GRH)/$(SMOKE_PHASE)/binary.sha256
	+$(DBG_CMD) debug-micro
	+$(DBG_CMD) debug-linux SECONDS_RUN=300
	+$(DBG_CMD) debug-linux SECONDS_RUN=600
	+@$(MAKE) --no-print-directory -f scripts/f64/Makefile verify-smoke

verify-smoke:
	@cd $(WORKDIR)/functional && rg -q 'MicroBench PASS' micro/emu.log && rg -q 'HIT GOOD TRAP' micro/emu.log
	@cd $(WORKDIR)/functional && for test in micro linux-300 linux-600; do \
		rg -q 'Difftest enabled' $$test/emu.log; \
		if rg -i '\[error\]|assertion failed|\bmismatch\b|abort|bad trap' $$test/emu.log; then exit 1; fi; \
		if test "$$test" != micro; then rg -q 'Exit status: 124' $$test/run.time; fi; done

combined:
	$(call freeze_native,$(WORKDIR)/host.sha256,sha256sum $(DBG_HOST))
	+$(DBG_CMD) debug-combined DEBUG_ROOT=$(F64) N_TOOLS=$(N_TOOLS)

VERILATOR := $(F63)/alignment/rounds/R00/verilator/trace
verify-trace:
	@mkdir -p $(WORKDIR)/verilator
	@ln -sfn $(VERILATOR)/emu.log $(WORKDIR)/verilator/emu.log
	@$(PY) -S $(ROOT)/scripts/f62/trace.py $(WORKDIR)/verilator $(CONTROL)/trace/grhsim
	@for trace in $(WORKDIR)/{trace,plain-trace}/grhsim; do \
		$(PY) -S $(ROOT)/scripts/f62/trace.py $$trace $(WORKDIR)/verilator; \
		if rg -i '\[error\]|assertion failed' $$trace/emu.log; then exit 1; fi; done

ROUNDS ?= 3
PHASES ?= use fast
export PERF_BUILDID_DIR := $(F64)/perf-cache
.PHONY: solo
solo:
	@mkdir -p $(PERF_BUILDID_DIR)
	@ulimit -c 0; ulimit -s 65536; flock $(N_RUN)/cpu2.lock taskset -c 10 numactl --membind=0 \
		setarch x86_64 -R env PYTHONPATH=$(ROOT)/scripts/f62 NOOP_HOME=$(COST)/XiangShan-grhsim \
		$(PY) -S -u $(ROOT)/scripts/f64/solo.py $(N_RUN) $(SV_RUN)/sv $(COST) $(ROUNDS) $(PHASES)

# F62 brackets each SV (candidate) and FIRRTL (control) batch with GSIM.
EIGHT_LABEL ?= official
EIGHT_ROOT := $(N_RUN)/eight/$(EIGHT_LABEL)
.PHONY: eight-check eight eight-report
eight-check:
	@sha256sum --quiet --strict -c $(COST)/gsim/verified.sha256 $(COST)/inputs.sha256 \
		$(COST)/gsim/{train/binary,use/binary,pgo/profile}.sha256 \
		$(N_RUN)/{sv,fir}/{inputs,tools}.sha256 \
		$(N_RUN)/{sv,fir}/grhsim/{train/binary,use/binary,pgo/profile}.sha256

eight eight-report: eight-check
	+@ulimit -c 0; ulimit -s 65536; F62_X3D_GSIM_BINARY=$$(cut -d' ' -f1 $(COST)/gsim/use/binary.sha256) \
		F62_X3D_GSIM_PROFILE=$$(cut -d' ' -f1 $(COST)/gsim/pgo/profile.sha256) \
		flock $(N_RUN)/cpu2.lock $(BASE) $(if $(filter eight,$@),x3d-dev,x3d-report) \
		F62_NATIVE_ROOT=$(COST) F62_NATIVE_REV=$(F64_RTL_REV) WORK=$(COST) RUN=$(N_RUN)/sv \
		X3D_GSIM_DIR=$(COST)/gsim X3D_CONTROL_DIR=$(N_RUN)/fir/grhsim TRAIN_SLP=0 X3D_ROOT=$(EIGHT_ROOT)

include scripts/f64/sv-cost.mk

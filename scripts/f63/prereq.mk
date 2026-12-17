# The timed and debugging runs share a single profile-use executable.
PR := $(F63)/prereq
RUN_PR ?= $(PR)/pgo
GEN_PR := $(RUN_PR)/grhsim
FST_DIR := $(ROOT)/wolvrix/external/libfst/src
FST_LIB := $(PR)/build/libwolvrix-libfst.a
FEATURES := WOLVRIX_GRHSIM_WAVEFORM=1 WOLVRIX_GRHSIM_SNAPSHOT=1
PR_BUILD_FLAGS := -DSKBUILD_PLATLIB_DIR=. -DFETCHCONTENT_FULLY_DISCONNECTED=ON \
	-DFETCHCONTENT_SOURCE_DIR_CLI11=$(DEPS)/cli11-src -DFETCHCONTENT_SOURCE_DIR_FMT=$(DEPS)/fmt-src \
	-DFETCHCONTENT_SOURCE_DIR_MIMALLOC=$(DEPS)/mimalloc-src -DFETCHCONTENT_SOURCE_DIR_TBB=$(DEPS)/tbb-src

.PHONY: prereq-tools prereq-gen
prereq-tools: inputs
	+$(D26_ENV) && CMAKE_BUILD_PARALLEL_LEVEL=28 $(MAKE) --no-print-directory build \
		CC=$(LLVM)/clang CXX=$(LLVM)/clang++ WOLVRIX_BUILD_DIR=$(PR)/build \
		WOLVRIX_BUILD_TARGETS='wolvrix_python wolvrix-libfst' \
		WOLVRIX_CMAKE_ARGS='$(PR_BUILD_FLAGS) -DGRHSIM_SNAPSHOT_FIXTURE_DIR='

prereq-gen: inputs
	+$(D26_ENV) && $(FEATURES) $(BASE) grh-gen RUN=$(RUN_PR) TOOLS=$(PR)/build \
		LOWER_THREADS=4 GEN_ALLOCATOR=/lib/x86_64-linux-gnu/libjemalloc.so.2 \
		GEN_EXTRA='GRHSIM_EMIT_GSIM_BYTE_NODE_BUDGET=65536 GRHSIM_EMIT_GSIM_BYTE_BATCH_BUDGET=262144 GRHSIM_EMIT_MAX_FUNCTION_OPS=128 GRHSIM_PARTITION_SEGMENT_MAX_OPS=3840 GRHSIM_EVENT_PARTITION_CAPACITY=16'
	@cmp $(RUN_PR)/sources.json $(V)/sources.json
	@for api in dump_waveform save_snapshot load_snapshot; do rg -q "$$api" $(GEN_PR)/model/grhsim_SimTop.hpp; done

SMALL := $(PR)/small
SMALL_MODEL := $(SMALL)/out/model
PR_CFLAGS := $(addprefix -D,$(FEATURES)) -I$(FST_DIR)
PR_LIBS := $(FST_LIB) -lz
TEST_CXX := $(LLVM)/clang++ -std=c++20 -Wno-psabi -O1
TEST_SRC := $(ROOT)/wolvrix/tests/transform
ADAPTER := $(HERE)/difftest
PR_DT := $(RUN_PR)/difftest
PR_CSRC := $(PR_DT)/src/test/csrc
PR_FLAGS = RUN=$(RUN_PR) SIDE=grhsim TRAIN_SLP=0 F62_DIFFTEST_DIR=$(PR_DT) \
	HARNESS=$(ADAPTER)/model F62_MODEL_FLAGS='$(PR_CFLAGS)' \
	F62_DRIVER_FLAGS='$(PR_CFLAGS)' F62_DRIVER_LIBS='$(PR_LIBS)'

.PHONY: prereq-small prereq-fst prereq-smoke prereq-overlay prereq-pgo prereq-verify
prereq-small:
	+$(D26_ENV) && $(FEATURES) $(MAKE) --no-print-directory run_grhsim_emit GRHSIM_EMIT_SKIP_BUILD=1 \
		WOLVRIX_BUILD_DIR=$(PR)/build PYTHON=$(PY) GRHSIM_EMIT_WORK=$(SMALL) GRHSIM_EMIT_OUTPUT=$(SMALL)/out \
		GRHSIM_PIPELINE_INPUT=$(TEST_SRC)/data/grhsim-snapshot.sv GRHSIM_PIPELINE_TOP=SnapshotTop \
		GRHSIM_EMIT_COMPILE=0 GRHSIM_PARTITION_MODE=event-two-layer GRHSIM_PARTITION_DISPATCH=gsim-byte \
		GRHSIM_EVENT_PARTITION_CAPACITY=16
	+$(MAKE) -C $(SMALL_MODEL) -j3 CXX=$(LLVM)/clang++ CXXFLAGS='-std=c++20 -Wno-psabi -O1 $(PR_CFLAGS)'
	@mkdir -p $(PR)/build/artifacts
	+$(D26_ENV) && CMAKE_BUILD_PARALLEL_LEVEL=6 $(MAKE) --no-print-directory test_wolvrix \
		CC=$(LLVM)/clang CXX=$(LLVM)/clang++ WOLVRIX_BUILD_DIR=$(PR)/build \
		WOLVRIX_CMAKE_ARGS='$(PR_BUILD_FLAGS) -DGRHSIM_SNAPSHOT_FIXTURE_DIR=$(SMALL_MODEL)' \
		WOLVRIX_BUILD_TARGETS='grhsim-model-snapshot-test grhsim-state-dump-test grhsim-partition-pass-tests grhsim-partition-verify-events-test' \
		WOLVRIX_TEST_REGEX='^grhsim-(model-snapshot-test|state-dump-test|partition-pass(-provenance)?-tests|partition-verify-events-test)$$'

prereq-fst:
	@$(TEST_CXX) -I$(FST_DIR) $(HERE)/fst_check.cpp $(PR_LIBS) -o $(PR)/fst_check

prereq-smoke: prereq-small prereq-fst
	@timeout 10s $(PR)/fst_check SnapshotTop $(PR)/build/artifacts/SnapshotTop.fst

# Only the private copy gets the GRHSIM adapter. Keep the GSIM harness frozen.
prereq-overlay: inputs
	@test ! -e $(GEN_PR)/train && test ! -e $(GEN_PR)/use
	@mkdir -p $(RUN_PR) && mkdir $(PR_DT)
	@git -C $(XS)/difftest archive HEAD | tar -xf - -C $(PR_DT)
	@cd $(PR_DT) && patch --batch -p1 < $(ADAPTER)/emu.patch && patch --batch -p1 < $(ADAPTER)/ram.patch
	@cp $(ADAPTER)/gsim.{h,cpp} $(PR_CSRC)/gsim/
	@cp $(ADAPTER)/grh_dram.hpp $(PR_CSRC)/common/
	@sha256sum $(ADAPTER)/*.{h,cpp,hpp,patch} $(ADAPTER)/model/*.h $(FST_LIB) > $(RUN_PR)/adapter.sha256
	@cd $(PR_DT) && find . -type f -print0 | sort -z | xargs -0 sha256sum > $(RUN_PR)/overlay.sha256

prereq-pgo: inputs
	@sha256sum --quiet -c $(RUN_PR)/adapter.sha256 $(RUN_PR)/tools.sha256
	@cd $(PR_DT) && sha256sum --quiet -c ../overlay.sha256
	@cd $(GEN_PR)/model && sha256sum --quiet -c ../model.sha256
	@test ! -e $(GEN_PR)/train && test ! -e $(GEN_PR)/use
	@echo "$(PR_FLAGS)" > $(RUN_PR)/features.txt
	+$(BASE) pgo $(PR_FLAGS)
	+$(BASE) static $(PR_FLAGS)
	+$(D26_MAKE) prereq-verify

prereq-verify: inputs
	@sha256sum --quiet -c $(RUN_PR)/{adapter,tools}.sha256 $(GEN_PR)/{train/binary,use/binary,pgo/profile}.sha256
	@cd $(PR_DT) && sha256sum --quiet -c ../overlay.sha256
	@for dir in $(GEN_PR)/{train,use}/model; do (cd $$dir && sha256sum --quiet -c $(GEN_PR)/model.sha256); done
	@nm -C $(GEN_PR)/use/gsim-compile/emu | grep -E ' T GrhSIM_SimTop::(dump_waveform|save_snapshot|load_snapshot)\(' > $(RUN_PR)/symbols.txt
	@test "$$(wc -l < $(RUN_PR)/symbols.txt)" -eq 3

PR_TEST ?= $(RUN_PR)/functional
PR_EMU := $(GEN_PR)/use/gsim-compile/emu
PR_ARGS := -i $(XS)/ready-to-run/coremark-2-iteration.bin --diff $(XS)/ready-to-run/riscv64-nemu-interpreter-so \
	--dramsim3-ini $(DRAMSIM3_HOME)/configs/XiangShan.ini
PR_TRACE := -b 0 -e 1000000000 --dump-commit-trace
PR_SNAP := $(PR_TEST)/save/guest.snapshot
define prereq_run
	@mkdir -p $(PR_TEST) && mkdir $(PR_TEST)/$(1)
	@cd $(PR_TEST)/$(1) && ulimit -c 0 && $(3) flock $(F62)/cpu2.lock taskset -c 2 numactl --membind=0 \
		setarch x86_64 -R $(PR_EMU) $(PR_ARGS) --dramsim3-outdir $(PR_TEST)/$(1) $(2) > emu.log 2>&1
	@rg 'HIT GOOD TRAP|instrCnt = |Guest cycle spent|Restored DRAMsim3|GRHSIM snapshot' $(PR_TEST)/$(1)/emu.log
	@rg -q 'HIT GOOD TRAP at pc = 0x80001ca0' $(PR_TEST)/$(1)/emu.log
endef
.PHONY: prereq-trace prereq-save prereq-load prereq-wave prereq-full prereq-read
prereq-trace: prereq-verify
	+$(BASE) trace $(PR_FLAGS) TRACE_REFERENCE=$(V)/trace

prereq-save: prereq-verify
	$(call prereq_run,save,$(PR_TRACE) --enable-snapshot,GRHSIM_SNAPSHOT_CYCLE=150000 GRHSIM_SNAPSHOT_PATH=$(PR_SNAP))
	@test -s $(PR_SNAP)
	@$(PY) -S $(ROOT)/scripts/f62/trace.py $(PR_TEST)/save $(V)/trace/grhsim

prereq-load: prereq-verify
	$(call prereq_run,load,$(PR_TRACE) --load-snapshot=$(PR_SNAP))

prereq-wave: prereq-verify
	$(call prereq_run,wave,-b 10000 -e 10003 --dump-wave --wave-path=$(PR_TEST)/wave/trace.fst)

prereq-full: prereq-verify
	$(call prereq_run,full,-b 160000 -e 160003 --dump-wave-full --wave-path=$(PR_TEST)/full/trace.fst --load-snapshot=$(PR_SNAP))

prereq-read: prereq-fst
	@timeout 90s $(PR)/fst_check SimTop $(PR_TEST)/wave/trace.fst 10000 10003
	@timeout 90s $(PR)/fst_check SimTop $(PR_TEST)/full/trace.fst 160000 160003 --full

.PHONY: prereq-check prereq-bad prereq-dev prereq-pairs prereq-report
prereq-bad: prereq-verify
	@mkdir $(PR_TEST)/bad
	@cd $(PR_TEST)/bad && ulimit -c 0 && head -c -1 $(PR_SNAP) > truncated.snapshot && \
		! timeout 20s taskset -c 2 $(PR_EMU) $(PR_ARGS) --dramsim3-outdir "$$PWD" \
		--load-snapshot="$$PWD/truncated.snapshot" > emu.log 2>&1
	@rg 'GRHSIM snapshot checksum mismatch' $(PR_TEST)/bad/emu.log

prereq-check: prereq-verify prereq-read
	@rg -q 'GRHSIM snapshot checksum mismatch' $(PR_TEST)/bad/emu.log
	@PYTHONPATH=$(ROOT)/scripts/f62 $(PY) -S $(HERE)/check_debug.py $(RUN_PR) $(PR_TEST) $(V)/trace/grhsim
	@jq -e '.generation.wall_s <= 457.725 and .generation.peak_rss_kib <= 73306544' $(GEN_PR)/timing.json

PR_DEV ?= $(RUN_PR)/vsV146
PR_PAIRS ?= $(RUN_PR)/official
prereq-dev: prereq-verify
	+$(BASE) x3d-dev RUN=$(RUN_PR) X3D_CONTROL=V146src-pgo X3D_ROOT=$(PR_DEV)
prereq-pairs: prereq-verify
	+$(BASE) x3d-pairs RUN=$(RUN_PR) X3D_ROOT=$(PR_PAIRS)
prereq-report: prereq-verify
	+$(BASE) x3d-report RUN=$(RUN_PR) X3D_ROOT=$(PR_DEV)
	+$(BASE) x3d-report RUN=$(RUN_PR) X3D_ROOT=$(PR_PAIRS)

# A second checkpoint after restore exercises the DRAM event recording path.
PR_CHAIN := $(PR_TEST)/again/guest.snapshot
.PHONY: prereq-chain prereq-identity
prereq-chain: prereq-verify
	$(call prereq_run,again,$(PR_TRACE) --load-snapshot=$(PR_SNAP) --enable-snapshot,GRHSIM_SNAPSHOT_CYCLE=220000 GRHSIM_SNAPSHOT_PATH=$(PR_CHAIN))
	$(call prereq_run,reload,$(PR_TRACE) --load-snapshot=$(PR_CHAIN))
	@PYTHONPATH=$(ROOT)/scripts/f62 $(PY) -S $(HERE)/check_debug.py $(RUN_PR) $(PR_TEST) $(V)/trace/grhsim --chain

prereq-identity: prereq-verify
	@mkdir $(PR_TEST)/wrong-ini
	@cd $(PR_TEST)/wrong-ini && ulimit -c 0 && cp $(DRAMSIM3_HOME)/configs/XiangShan.ini other.ini && \
		printf '\n; different snapshot config\n' >>other.ini && \
		! timeout 20s taskset -c 2 $(PR_EMU) $(filter-out --dramsim3-ini %/XiangShan.ini,$(PR_ARGS)) \
		--dramsim3-ini "$$PWD/other.ini" --dramsim3-outdir "$$PWD" --load-snapshot=$(PR_SNAP) > emu.log 2>&1
	@rg 'Incompatible DRAMsim3 snapshot' $(PR_TEST)/wrong-ini/emu.log

# A historical report can be replayed offline. Check upstream separately
# before accepting this frozen executable for new measurements.
.PHONY: prereq-mainline prereq-audit
prereq-mainline: inputs
	@mkdir -p $(PR)
	@git -C $(ROOT)/reference/gsim ls-remote --symref origin HEAD refs/heads/master > $(PR)/upstream.txt
	@cd $(ROOT)/reference/gsim && test "$$(git branch --show-current)" = master && \
		test -z "$$(git status --porcelain)" && test "$$(git rev-parse HEAD)" = "$$(git -C $(F62)/gsim rev-parse HEAD)" && \
		test "$$(git rev-parse HEAD)" = "$$(git rev-parse origin/master)" && \
		printf 'ref: refs/heads/master\tHEAD\n%s\tHEAD\n%s\trefs/heads/master\n' "$$(git rev-parse HEAD)" "$$(git rev-parse HEAD)" | cmp - $(PR)/upstream.txt
	@cat $(PR)/upstream.txt

prereq-audit: prereq-check prereq-report
	@rg -q 'Incompatible DRAMsim3 snapshot' $(PR_TEST)/wrong-ini/emu.log
	@PYTHONPATH=$(ROOT)/scripts/f62 $(PY) -S $(HERE)/check_debug.py $(RUN_PR) $(PR_TEST) $(V)/trace/grhsim --chain

# Interactive full-CoreMark runs are outside the scored batch directories.
PR_DEBUG_ARGS ?= -b 0 -e 0
.PHONY: prereq-run
prereq-run: prereq-verify
	$(call prereq_run,debug,$(PR_DEBUG_ARGS))

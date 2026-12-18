# Repeat the native run after a DiffTest or release launcher change. Preserve
# the previous elaboration, toolchain, GSIM reference and performance evidence.
DEBUG_ROOT ?= $(F63)/native-debug
DBG ?= $(DEBUG_ROOT)/rounds/R01
DBG_TOOLS := $(DEBUG_ROOT)/tools
DBG_CONTROL ?= $(N_RUN)/grhsim
DBG_RUN = $(N_MAKE) N_RUN=$(DBG) N_TOOLS=$(DBG_TOOLS) N_ENGINES=grhsim SIDE=grhsim
DBG_PHASE ?= use
DBG_EMU := $(DBG)/grhsim/$(DBG_PHASE)/grhsim-compile/emu
DBG_REF := --diff $(N_READY)/riscv64-nemu-interpreter-so --dramsim3-ini $(DRAMSIM3_HOME)/configs/XiangShan.ini
DBG_TEST := $(DBG)/functional
DBG_ARGS := -i $(N_READY)/coremark-2-iteration.bin $(DBG_REF)
DBG_HOST = $(N_DT)/{Makefile,*.mk} $$(find $(N_DT)/{config,src/test/csrc,src/test/vsrc/common} \
	-type f \( -name '*.cpp' -o -name '*.h' -o -name '*.hpp' -o -name '*.v' -o -name '*.sv' \) | sort)

.PHONY: debug-gen debug-gen-local debug-build debug-trace debug-verify debug-micro debug-linux
# Build a new binding for changes to the emitter. Keep the original GSIM,
# elaborated RTL and baseline executables frozen.
debug-gen-local: native-verify
	+$(DBG_RUN) native-tools
	@cp $(N_RUN)/inputs.sha256 $(DBG)/
	+$(DBG_RUN) native-gen

debug-gen: native-verify
	@mkdir -p $(DBG)/grhsim $(DBG_TOOLS)/{bin,build/wolvrix}
	@ln -s $(N_VENV) $(DBG_TOOLS)/build/venv
	@ln -s $(ROOT)/wolvrix $(DBG_TOOLS)/wolvrix
	@ln -s $(N_TOOLS)/libwolvrix-libfst.a $(DBG_TOOLS)/build/wolvrix/libwolvrix-libfst.a
	@cp $(N_RELEASE) $(DBG_TOOLS)/bin/grhsim
	@cp $(N_RUN)/inputs.sha256 $(DBG)/
	@sha256sum $(DBG_TOOLS)/bin/grhsim $(N_RELEASE) \
		$(N_TOOLS)/{libwolvrix-lib.so,libwolvrix-libfst.a,python/wolvrix/_wolvrix.so} > $(DBG)/tools.sha256
	+$(DBG_RUN) native-gen

debug-build:
	@sha256sum --quiet --strict -c $(DBG)/{tools,inputs}.sha256
	$(call freeze_native,$(DBG)/host.sha256,sha256sum $(DBG_HOST))
	+$(DBG_RUN) native-pgo
	@sha256sum --quiet --strict -c $(DBG)/host.sha256

debug-trace:
	+$(DBG_RUN) native-trace

debug-verify: native-verify
	@cmp $(DBG)/inputs.sha256 $(N_RUN)/inputs.sha256
	@sha256sum --quiet --strict -c $(DBG)/host.sha256
	@cd $(DBG)/grhsim/gen/grhsim-compile/model && sha256sum --quiet --strict -c $(DBG)/grhsim/model.sha256
	+$(DBG_RUN) native-verify

SECONDS_RUN ?= 300
debug-micro:
	@sha256sum --quiet --strict -c $(DBG)/grhsim/$(DBG_PHASE)/binary.sha256
	@mkdir -p $(DBG_TEST) && mkdir $(DBG_TEST)/micro
	@cd $(DBG_TEST)/micro && ulimit -c 0 && taskset -c 10 $(DBG_EMU) -i $(N_READY)/microbench.bin \
		$(DBG_REF) --dramsim3-outdir "$$PWD" > emu.log 2>&1
	@rg 'HIT GOOD TRAP|instrCnt = |Guest cycle spent' $(DBG_TEST)/micro/emu.log
	@rg -q 'HIT GOOD TRAP' $(DBG_TEST)/micro/emu.log
	@test -z "$$(find $(DBG_TEST)/micro -name '*.fst' -o -name '*.snapshot')"

debug-linux:
	@sha256sum --quiet --strict -c $(DBG)/grhsim/$(DBG_PHASE)/binary.sha256
	@mkdir -p $(DBG_TEST) && mkdir $(DBG_TEST)/linux-$(SECONDS_RUN)
	@cd $(DBG_TEST)/linux-$(SECONDS_RUN) && ulimit -c 0 && \
		{ rc=0; /usr/bin/time -v -o run.time timeout $(SECONDS_RUN) taskset -c 10 stdbuf -oL -eL \
		$(DBG_EMU) -i $(N_READY)/linux.bin $(DBG_REF) --dramsim3-outdir "$$PWD" > emu.log 2>&1 || rc=$$?; \
		test "$$rc" = 124 && test -s emu.log && ! rg -i 'ABORT|mismatch|BAD TRAP|assertion failed|GRHSIM Difftest:' emu.log; }
	@rg 'Elapsed|Exit status' $(DBG_TEST)/linux-$(SECONDS_RUN)/run.time

DBG_SNAP := $(DBG_TEST)/save/guest.snapshot
DBG_NEXT := $(DBG_TEST)/again/guest.snapshot
DBG_CASES := debug-save debug-load debug-wave debug-full debug-chain
.PHONY: $(DBG_CASES) debug-negative debug-check debug-functional debug-rolling debug-binary
$(DBG_CASES): PR_TEST := $(DBG_TEST)
$(DBG_CASES): PR_EMU := $(DBG_EMU)
$(DBG_CASES): PR_ARGS := $(DBG_ARGS)
$(DBG_CASES) debug-negative debug-rolling: debug-binary
debug-binary:
	@sha256sum --quiet --strict -c $(DBG)/grhsim/$(DBG_PHASE)/binary.sha256 $(DBG)/host.sha256

debug-save:
	$(call prereq_run,save,$(PR_TRACE) --enable-snapshot,GRHSIM_SNAPSHOT_CYCLE=150000 GRHSIM_SNAPSHOT_PATH=$(DBG_SNAP))
	@test -s $(DBG_SNAP)
debug-load:
	$(call prereq_run,load,$(PR_TRACE) --load-snapshot=$(DBG_SNAP))
debug-wave:
	$(call prereq_run,wave,-b 10000 -e 10003 --dump-wave --wave-path=$(DBG_TEST)/wave/trace.fst)
debug-full:
	$(call prereq_run,full,-b 160000 -e 160003 --dump-wave-full --wave-path=$(DBG_TEST)/full/trace.fst --load-snapshot=$(DBG_SNAP))
debug-chain:
	$(call prereq_run,again,$(PR_TRACE) --load-snapshot=$(DBG_SNAP) --enable-snapshot,GRHSIM_SNAPSHOT_CYCLE=220000 GRHSIM_SNAPSHOT_PATH=$(DBG_NEXT))
	$(call prereq_run,reload,$(PR_TRACE) --load-snapshot=$(DBG_NEXT))

define reject_debug
	@cd $(DBG_TEST)/negative; if [[ "$@" = debug-negative ]]; then \
		ulimit -c 0; rc=0; \
		$(4) timeout 20s taskset -c 2 $(DBG_EMU) $(DBG_ARGS) --dramsim3-outdir "$$PWD" $(2) > $(1).log 2>&1 || rc=$$?; \
		test "$$rc" = 1; \
	fi; rg -F '$(3)' $(1).log
endef
.PHONY: debug-negative-inputs debug-check-negative
debug-negative-inputs:
	@mkdir $(DBG_TEST)/negative
	@head -c -1 $(DBG_SNAP) > $(DBG_TEST)/negative/truncated.snapshot
	@{ cat $(DRAMSIM3_HOME)/configs/XiangShan.ini; echo '; mismatched snapshot config'; } > $(DBG_TEST)/negative/other.ini
	@cd $(DBG_TEST)/negative && cp $(DBG_SNAP) input.snapshot && ln input.snapshot alias.fst
debug-negative: debug-negative-inputs
debug-negative debug-check-negative:
	$(call reject_debug,bad,--load-snapshot=truncated.snapshot,GRHSIM snapshot checksum mismatch)
	$(call reject_debug,config,--dramsim3-ini other.ini --load-snapshot=$(DBG_SNAP),Incompatible DRAMsim3 snapshot)
	$(call reject_debug,past,--load-snapshot=$(DBG_SNAP) --enable-snapshot,future guest cycle,GRHSIM_SNAPSHOT_CYCLE=140000)
	$(call reject_debug,miss,-C 2000 --enable-snapshot,without capturing GRHSIM snapshot,GRHSIM_SNAPSHOT_CYCLE=9000)
	$(call reject_debug,wave,--dump-wave --wave-path=missing/out.fst,Cannot open GRHSIM FST waveform)
	$(call reject_debug,reference,--no-diff --load-snapshot=$(DBG_SNAP),Incompatible GRHSIM snapshot)
	$(call reject_debug,collision,--dump-wave --wave-path=./shared --enable-snapshot,paths must be different,GRHSIM_SNAPSHOT_PATH=shared)
	$(call reject_debug,alias,--dump-wave --wave-path=alias.fst --load-snapshot=input.snapshot,paths must be different)
	@cmp $(DBG_SNAP) $(DBG_TEST)/negative/input.snapshot

# Verify the latest checkpoint, final PC, counters and DRAM independently of
# the process exit status. Keep these checks usable on archived runs.
define check_segment
	@cd $(DBG_TEST)/$(1); test -s build/*.snapshot; \
		last=$$(awk '/Capturing GRHSIM snapshot/{tick=$$NF; n++} END{if(n<$(if $(filter periodic,$(1)),2,1)) exit 1; print tick}' save/emu.log); \
		rg "Restored DRAMsim3 at tick $$last " load/emu.log; \
		rg 'Core-0 instrCnt = ' load/emu.log; \
		rg -q 'EXCEEDING CYCLE/INSTR LIMIT at pc' load/emu.log; \
		fields='EXCEEDING CYCLE/INSTR LIMIT at pc|Core-0 instrCnt = |Guest cycle spent'; \
		cmp <(rg "$$fields" save/emu.log) <(rg "$$fields" load/emu.log); \
		cmp save/dramsim3.json load/dramsim3.json
endef

# Run a continuous segment with a checkpoint, then replay to the same limit.
define debug_segment
	@mkdir -p $(DBG_TEST)/$(1)/{save,load}
	@cd $(DBG_TEST)/$(1) && ulimit -c 0 && NOOP_HOME="$$PWD" $(4) taskset -c 11 $(DBG_EMU) $(2) \
		--dramsim3-outdir "$$PWD/save" -C $(3) --enable-snapshot > save/emu.log 2>&1
	@cd $(DBG_TEST)/$(1) && test -s build/*.snapshot && taskset -c 11 $(DBG_EMU) $(2) \
		--dramsim3-outdir "$$PWD/load" -C $(3) --load-snapshot "$$(echo build/*.snapshot)" > load/emu.log 2>&1
	$(call check_segment,$(1))
endef
debug-rolling:
	$(call debug_segment,rolling,$(DBG_ARGS),10000)
	$(call debug_segment,nodiff,$(DBG_ARGS) --no-diff,10000)

.PHONY: debug-periodic
debug-periodic: debug-binary
	@mkdir -p $(DBG_TEST)/periodic/build
	$(call debug_segment,periodic,-i $(N_READY)/linux.bin $(DBG_REF) -b 0 -e 0,1100000,GRHSIM_SNAPSHOT_PATH=build/latest.snapshot)

.PHONY: debug-linux-resume debug-check-boot
debug-linux-resume: debug-binary
	$(call debug_segment,boot,-i $(N_READY)/linux.bin $(DBG_REF) $(PR_TRACE),350000,GRHSIM_SNAPSHOT_CYCLE=250000)
	+$(N_MAKE) debug-check-boot
debug-check-boot:
	@cd $(DBG_TEST)/boot && PYTHONPATH=$(ROOT)/scripts/f62:$(HERE) $(PY) -S -c \
		'from pathlib import Path; from check_debug import suffix, require; a=suffix(Path("save/emu.log"),250000); require(a==suffix(Path("load/emu.log")), "Linux commit suffix differs"); print(a)'

.PHONY: debug-combined debug-check-combined
debug-combined: debug-binary $(DEBUG_ROOT)/fst_check
	@mkdir -p $(DBG_TEST)/combined/{save,load}
	@cd $(DBG_TEST)/combined && ulimit -c 0 && NOOP_HOME="$$PWD" GRHSIM_SNAPSHOT_CYCLE=15000 \
		taskset -c 2 $(DBG_EMU) $(DBG_ARGS) -C 20000 --dramsim3-outdir "$$PWD/save" \
		--enable-snapshot --dump-wave-full -b 14992 -e 14998 > save/emu.log 2>&1
	@cd $(DBG_TEST)/combined && taskset -c 2 $(DBG_EMU) $(DBG_ARGS) -C 20000 \
		--dramsim3-outdir "$$PWD/load" --load-snapshot "$$(echo build/*.snapshot)" \
		--dump-wave --wave-path=load/window.fst -b 15002 -e 15005 > load/emu.log 2>&1
	+$(N_MAKE) debug-check-combined
debug-check-combined: $(DEBUG_ROOT)/fst_check
	$(call check_segment,combined)
	@cd $(DBG_TEST)/combined && rg 'Restored DRAMsim3 at tick 15000 ' load/emu.log && \
		$(DEBUG_ROOT)/fst_check SimTop build/*.fst 14992 14998 --full && \
		$(DEBUG_ROOT)/fst_check SimTop load/window.fst 15002 15005

$(DEBUG_ROOT)/fst_check: $(HERE)/fst_check.cpp $(N_TOOLS)/libwolvrix-libfst.a
	@$(TEST_CXX) -I$(FST_DIR) $^ -lz -o $@
debug-check: debug-verify debug-check-negative debug-check-boot debug-check-combined
	$(call check_segment,rolling)
	$(call check_segment,nodiff)
	$(call check_segment,boot)
	$(if $(wildcard $(DBG_TEST)/periodic),$(call check_segment,periodic))
	@timeout 90s $(DEBUG_ROOT)/fst_check SimTop $(DBG_TEST)/wave/trace.fst 10000 10003
	@timeout 90s $(DEBUG_ROOT)/fst_check SimTop $(DBG_TEST)/full/trace.fst 160000 160003 --full
	@PYTHONPATH=$(ROOT)/scripts/f62 $(PY) -S $(HERE)/check_debug.py $(DBG) $(DBG_TEST) $(V)/eight-core/trace/grhsim --chain
debug-functional:
	+@for step in save load wave full chain negative rolling linux-resume combined check; do $(N_MAKE) debug-$$step; done

.PHONY: debug-pairs debug-report debug-dev
debug-pairs debug-report debug-dev: N_WORK := $(DBG)
debug-pairs debug-report debug-dev: debug-verify
	+$(N_BENCH) $(subst debug-,x3d-,$@) X3D_ROOT=$(DBG)/x3d/$(LABEL) \
		X3D_CONTROL_DIR=$(DBG_CONTROL)

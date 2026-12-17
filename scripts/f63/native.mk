# XiangShan's native GRHSIM and GSIM elaborations have different DPI
# interfaces and cannot share build/rtl or generated-src.
NATIVE ?= $(F63)/native
N_RUN ?= $(NATIVE)/rounds/R00
N_SRC := $(ROOT)/testcase/xiangshan
N_DT := $(N_SRC)/difftest
F62_NATIVE_REV ?= $(shell git -C $(ROOT) rev-parse HEAD:testcase/xiangshan)
N_SUBS = . $$(git -C $(N_SRC) ls-tree HEAD | awk '$$1=="160000"{print $$4}') \
	rocket-chip/cde rocket-chip/hardfloat openLLC/openNCB
N_XS = $(NATIVE)/XiangShan-$(SIDE)
N_RTL = $(N_XS)/build/rtl
N_GEN = $(N_XS)/build/generated-src
N_CONFIG = WITH_DRAMSIM3=1 NUM_CORES=1 CONFIG=DefaultConfig WITH_CHISELDB=0 WITH_CONSTANTIN=0
N_MODE = $(if $(filter grhsim,$(SIDE)),GRHSIM,GSIM)=1
N_MAKE = $(MAKE) --no-print-directory -f $(HERE)/Makefile
N_JAVA_HOME ?= /usr/lib/jvm/java-17-openjdk-amd64
N_ENV = NOOP_HOME=$(N_XS) JAVA_HOME=$(N_JAVA_HOME) PATH="$(ROOT):$(N_JAVA_HOME)/bin:$$PATH" \
	MILL_FINAL_DOWNLOAD_FOLDER=$(F62)/mill JAVA_TOOL_OPTIONS="-Djava.io.tmpdir=$(TMPDIR)"

# Serialize generation, builds, training and full traces before timing.
.PHONY: native-coremark
native-coremark:
	+$(N_MAKE) native-tools
	+$(N_MAKE) native-rtl SIDE=gsim
	+$(N_MAKE) native-rtl SIDE=grhsim
	+$(N_MAKE) native-inputs
	+@for step in gen pgo trace; do for engine in gsim grhsim; do \
		$(N_MAKE) native-$$step SIDE=$$engine; \
	done; done
	+$(N_MAKE) native-pairs

# A completed stage can be checked again, but cannot change a frozen input.
define freeze_native
	@file="$(1)"; tmp="$$file.tmp"; trap 'rm -f "$$tmp"' EXIT; \
		{ $(2); } > "$$tmp"; \
		if test -e "$$file"; then cmp "$$file" "$$tmp"; else mv "$$tmp" "$$file"; fi
endef

.PHONY: native-prepare native-checkout native-rtl
native-prepare:
	@test "$(SIDE)" = grhsim || test "$(SIDE)" = gsim || test "$(SIDE)" = verilator
	@test "$$(git -C $(N_SRC) rev-parse HEAD)" = "$(F62_NATIVE_REV)"
	@test "$$(git -C $(N_SRC)/difftest rev-parse HEAD)" = "$$(git -C $(N_SRC) rev-parse HEAD:difftest)"
	@mkdir -p $(TMPDIR) $(NATIVE) $(N_RUN)/$(SIDE)
	@test -s $(DRAMSIM3_HOME)/build/libdramsim3.a

# Mill uses Git metadata and tracked DiffTest resources. Clone local objects
# without checking out or writing build products in the pinned submodules.
$(N_XS)/.prepared: | native-prepare
	@test ! -e $(N_XS)
	@for sub in $(N_SUBS); do \
		src="$(N_SRC)/$$sub"; dest="$(N_XS)/$$sub"; \
		if [[ $$sub == . ]]; then dest="$(N_XS)"; rev=$$(git -C "$$src" rev-parse HEAD); \
		else rev=$$(git -C "$$(dirname "$$dest")" rev-parse "HEAD:$${sub##*/}"); fi; \
		git clone -q --local --no-checkout "$$src" "$$dest"; \
		git -C "$$dest" checkout -q --detach "$$rev"; \
	done
	@touch $@

native-checkout: $(N_XS)/.prepared
	$(call freeze_native,$(N_DIR)/revisions.txt,for sub in $(N_SUBS); do \
		dest="$(N_XS)/$$sub"; rev=$$(git -C "$$dest" rev-parse HEAD); \
		if [[ $$sub == . ]]; then expected=$$(git -C $(N_SRC) rev-parse HEAD); \
		else expected=$$(git -C "$$(dirname "$$dest")" rev-parse "HEAD:$${sub##*/}"); fi; \
		test "$$rev" = "$$expected"; git -C "$$dest" diff --quiet HEAD --; \
		echo "$$rev $$sub"; done)

native-rtl: native-checkout
	@test "$(SIDE)" != verilator
	+$(N_ENV) $(MAKE) --no-print-directory -C $(N_XS) sim-chirrtl $(N_MODE) $(N_CONFIG)
	@test -s $(N_RTL)/SimTop.fir && test -s $(N_GEN)/DifftestMacros.svh
	$(call freeze_native,$(N_DIR)/rtl.sha256,sha256sum $(N_RTL)/SimTop.fir $(N_GEN)/*.*)

N_TOOLS ?= $(NATIVE)/tools
N_CLI := $(N_TOOLS)/bin/grhsim
N_VENV := $(N_TOOLS)/build/venv
N_RELEASE := $(ROOT)/grhsim-release/bin/grhsim
N_JOBS ?= 28

# Run the release launcher unchanged against the local development binding.
# Its isolated Python ignores PYTHONPATH, so stage a private environment.
.PHONY: native-tools
native-tools: native-prepare
	@test ! -e $(N_RUN)/tools.sha256 && test ! -e $(N_CLI) || \
		{ echo "Use a fresh NATIVE or specify new N_RUN and N_TOOLS paths"; exit 1; }
	+$(D26_ENV) && CMAKE_BUILD_PARALLEL_LEVEL=$(N_JOBS) $(MAKE) --no-print-directory build \
		CC=$(LLVM)/clang CXX=$(LLVM)/clang++ WOLVRIX_BUILD_DIR=$(N_TOOLS) \
		WOLVRIX_DIR=$(ROOT)/wolvrix WOLVRIX_BUILD_TARGETS='wolvrix_python wolvrix-libfst' \
		WOLVRIX_CMAKE_ARGS='$(PR_BUILD_FLAGS)'
	@mkdir -p $(dir $(N_CLI)) $(N_TOOLS)/build/wolvrix
	@ln -s $(ROOT)/wolvrix $(N_TOOLS)/wolvrix
	@ln -s $(N_TOOLS)/libwolvrix-libfst.a $(N_TOOLS)/build/wolvrix/libwolvrix-libfst.a
	@cp $(N_RELEASE) $(N_CLI)
	@$(PY) -m venv --without-pip $(N_VENV)
	@site=$$($(N_VENV)/bin/python -I -c 'import site; print(site.getsitepackages()[0])'); \
		printf '%s\n' '$(N_TOOLS)/python' "$$($(PY) -I -c 'import site; print(site.getsitepackages()[0])')" > "$$site/local-model.pth"
	@$(N_VENV)/bin/python -I -c 'import wolvrix; from pathlib import Path; p = Path(wolvrix._native.__file__).resolve(); print(p); assert p == Path("$(N_TOOLS)/python/wolvrix/_wolvrix.so").resolve()'
	@$(N_CLI) --version
	@sha256sum $(N_CLI) $(N_RELEASE) $(N_TOOLS)/{libwolvrix-lib.so,libwolvrix-libfst.a,python/wolvrix/_wolvrix.so} > $(N_RUN)/tools.sha256

N_GSIM := $(F62)/gsim/build/gsim/gsim
N_READY := $(NATIVE)/XiangShan-grhsim/ready-to-run
N_DIR = $(N_RUN)/$(SIDE)
N_MODEL = $(N_DIR)/gen/$(SIDE)-compile/model
N_CPUS ?= 0-1,3-12,14-17,19-28,30-31
N_GEN_FLAGS = $(N_CONFIG) $(N_MODE) BUILD_DIR=$(N_DIR)/gen RTL_DIR=$(N_RTL) \
	GEN_CSRC_DIR=$(N_GEN) GEN_VSRC_DIR=$(N_GEN)

.PHONY: native-inputs native-gen
native-inputs: native-prepare
	@cmp $(N_RUN)/{grhsim,gsim}/revisions.txt
	@test ! -e $(NATIVE)/XiangShan-grhsim/build/generated-src/difftest-extmodule.cpp
	@test -s $(NATIVE)/XiangShan-gsim/build/generated-src/difftest-extmodule.cpp
	@for file in difftest-dpic.cpp difftest-dpic.h difftest-state.h; do \
		cmp $(NATIVE)/XiangShan-{grhsim,gsim}/build/generated-src/$$file; done
	@test "$$(git -C $(F62)/gsim rev-parse HEAD)" = "$$(git -C $(ROOT) rev-parse HEAD:reference/gsim)"
	@sha256sum --quiet -c $(N_RUN)/{grhsim,gsim}/rtl.sha256 $(N_RUN)/tools.sha256
	@grep -E '/(gsim|libdramsim3.a|XiangShan.ini)$$' $(F62)/inputs.sha256 | sha256sum --quiet --strict -c -
	@for input in coremark-2-iteration.bin riscv64-nemu-interpreter-so; do \
		cmp $(N_READY)/$$input $(NATIVE)/XiangShan-gsim/ready-to-run/$$input; \
		test "$$(sha256sum $(N_READY)/$$input | cut -d' ' -f1)" = \
			"$$(awk -v name="$$input" -F'  |/' '$$NF==name{print $$1}' $(F62)/inputs.sha256)"; done
	$(call freeze_native,$(N_RUN)/inputs.sha256,cat $(N_RUN)/grhsim/rtl.sha256 $(N_RUN)/gsim/rtl.sha256; \
		sha256sum $(N_READY)/coremark-2-iteration.bin $(N_READY)/riscv64-nemu-interpreter-so \
			$(DRAMSIM3_HOME)/configs/XiangShan.ini $(DRAMSIM3_HOME)/build/libdramsim3.a $(N_GSIM))

native-gen: native-checkout
	@test "$(SIDE)" != verilator
	@sha256sum --quiet -c $(N_RUN)/{inputs,tools}.sha256
	@mkdir $(N_DIR)/gen
ifeq ($(SIDE),grhsim)
	+$(N_ENV) $(N_GEN_SCOPE) env LD_PRELOAD=/lib/x86_64-linux-gnu/libjemalloc.so.2 \
		MALLOC_CONF=narenas:4,background_thread:true,dirty_decay_ms:1000,muzzy_decay_ms:0 \
		/usr/bin/time -v -o $(N_DIR)/gen.time taskset -c $(N_CPUS) $(MAKE) -C $(N_DT) \
		emu-mk $(N_GEN_FLAGS) DESIGN_DIR=$(N_XS) GRHSIM_BIN=$(N_CLI) > $(N_DIR)/gen.log 2>&1
	@for api in dump_waveform save_snapshot load_snapshot; do rg -q "$$api" $(N_MODEL)/grhsim_SimTop.hpp; done
	@if grep -nE 'boost/|boost::|LargeBits|_large_bits\.hpp' $(N_MODEL)/*.{hpp,cpp}; then exit 1; else test $$? = 1; fi
else
	+$(N_ENV) $(N_GEN_SCOPE) /usr/bin/time -v -o $(N_DIR)/gen.time taskset -c $(N_CPUS) $(MAKE) -C $(N_XS)/difftest \
		gsim-gen-cpp $(N_GEN_FLAGS) GSIM_BIN=$(N_GSIM) > $(N_DIR)/gen.log 2>&1
	@test -s $(N_MODEL)/SimTop0.cpp
endif
	@cd $(N_MODEL) && sha256sum * > $(N_DIR)/model.sha256
	@rg 'Elapsed|Maximum resident' $(N_DIR)/gen.time

# Use the original F62 training, trace and placement checks for both backends.
N_WORK ?= $(N_RUN)
N_BASE = $(BASE) F62_NATIVE_ROOT=$(NATIVE) WORK=$(N_WORK) RUN=$(N_WORK) \
	X3D_GSIM_DIR=$(N_RUN)/gsim GSIM_BIN=$(N_GSIM) TRAIN_SLP=0 \
	BUILD_CPUS=$(N_CPUS) JOBS=$(N_JOBS) GRHSIM_BIN=$(N_CLI) \
	$(if $(filter grhsim,$(SIDE)),F62_DIFFTEST_DIR=$(N_DT)) \
	REFERENCE=$(if $(filter grhsim,$(SIDE)),$(V)/grhsim,$(G))/pgo \
	TRACE_REFERENCE=$(V)/eight-core/trace

.PHONY: native-pgo native-trace native-verify native-pairs native-report
native-pgo: native-checkout
	@test ! -e $(N_DIR)/train && test ! -e $(N_DIR)/use
	+$(N_BASE) pgo

native-trace: native-prepare
	+$(N_BASE) trace
	@sha256sum $(N_DIR)/{train/binary,use/binary,pgo/profile}.sha256 $(N_RUN)/trace/$(SIDE)/trace.json \
		$(N_RUN)/{inputs,tools}.sha256 > $(N_DIR)/verified.sha256

N_ENGINES ?= grhsim gsim
native-verify:
	@sha256sum --quiet --strict -c $(foreach engine,$(N_ENGINES),$(N_RUN)/$(engine)/verified.sha256)
ifeq ($(N_CLI),$(N_RELEASE))
	@grep -Fqx "$$(sha256sum $(N_RELEASE))" $(N_RUN)/tools.sha256
	@sha256sum --quiet --strict -c $(N_RUN)/tools.sha256
else
# Historical runs use the staged launcher. Require the original manifest
# to bind both paths to the same digest even after a release update.
	@awk -v live="$(N_RELEASE)" -v staged="$(N_CLI)" \
		'$$2==live {a=$$1; next} $$2==staged {b=$$1} {print} END{exit !(a && a==b)}' \
		$(N_RUN)/tools.sha256 | sha256sum --quiet --strict -c -
endif
	@sha256sum --quiet --strict -c $(N_RUN)/inputs.sha256
	@for engine in $(N_ENGINES); do \
		sha256sum --quiet --strict -c $(N_RUN)/$$engine/{train/binary,use/binary,pgo/profile}.sha256; \
		cmp $(N_RUN)/trace/$$engine/trace.json $(V)/eight-core/trace/$$engine/trace.json; \
		PYTHONPATH=$(ROOT)/scripts/f62 $(PY) -S $(HERE)/native_check.py $(N_RUN) $$engine; \
	done

N_BENCH = F62_X3D_GSIM_BINARY=$$(cut -d' ' -f1 $(N_RUN)/gsim/use/binary.sha256) \
	F62_X3D_GSIM_PROFILE=$$(cut -d' ' -f1 $(N_RUN)/gsim/pgo/profile.sha256) $(N_BASE)

native-pairs native-report: native-verify
	+$(N_BENCH) $(subst native-,x3d-,$@) X3D_ROOT=$(N_RUN)/x3d/$(LABEL)

# Each timed make gets an independent process-tree memory high water mark.
native_scope = systemd-run --user --quiet --scope -p MemoryMax=140G -p MemorySwapMax=0 \
	-p OOMPolicy=continue bash $(ROOT)/scripts/f56/$(SIDE)-scope.sh $(N_DIR)/$(1)

.PHONY: native-cost-gen native-cost-emu native-plain-trace
native-cost-gen:
	+$(N_MAKE) native-gen N_GEN_SCOPE="$(call native_scope,gen)"

native-cost-emu: native-checkout
	@for phase in fast train pgo use; do test ! -e $(N_DIR)/$$phase; done
	+$(N_BASE) compile PHASE=fast F62_BUILD_SCOPE="$(call native_scope,fast)"
	+$(N_BASE) compile PHASE=train F62_BUILD_SCOPE="$(call native_scope,train)"
	+$(N_BASE) train
	+$(N_BASE) compile PHASE=use F62_BUILD_SCOPE="$(call native_scope,use)"

native-plain-trace: native-prepare
	+$(N_BASE) trace PHASE=fast

# The two backends can be rebuilt separately against the same frozen inputs.
N_COST_G ?= $(N_RUN)
N_COST_G_TOOLS ?= $(N_TOOLS)
.PHONY: native-cost-report native-cost-check
native-cost-check: native-verify
	@sha256sum --quiet --strict -c $(N_DIR)/fast/binary.sha256
	@cd $(N_MODEL) && sha256sum --quiet --strict -c $(N_DIR)/model.sha256
	@cmp $(N_RUN)/{plain-trace,trace}/$(SIDE)/trace.json

native-cost-report:
	@cmp $(N_RUN)/inputs.sha256 $(N_COST_G)/inputs.sha256
	@cmp $(N_RUN)/grhsim/revisions.txt $(N_COST_G)/gsim/revisions.txt
	+@$(N_MAKE) native-cost-check SIDE=grhsim N_ENGINES=grhsim >&2
	+@$(N_MAKE) native-cost-check SIDE=gsim N_ENGINES=gsim N_RUN=$(N_COST_G) N_TOOLS=$(N_COST_G_TOOLS) >&2
	@PYTHONPATH=$(ROOT)/scripts/f62 $(PY) -S $(HERE)/build_cost.py $(N_RUN) $(N_COST_G) $(N_CPUS) $(N_JOBS)

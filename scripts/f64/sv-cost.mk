# Compare both backends on the same frozen split SystemVerilog and DPI sources.
COST_LABEL ?= official
SV_COST := $(N_RUN)/sv-cost/$(COST_LABEL)
V_DIR := $(SV_COST)/sv/verilator
H_DIR := $(SV_COST)/sv/grhsim
V_MODEL := $(V_DIR)/gen/verilator-compile
V_PGO := $(V_DIR)/pgo
V_EIGHT_ROOT := $(V_DIR)/eight/$(EIGHT_LABEL)
F64_MAKE = $(MAKE) --no-print-directory -f scripts/f64/Makefile
sv_scope = systemd-run --user --quiet --scope -p MemoryMax=140G -p MemorySwapMax=0 \
	-p OOMPolicy=continue bash $(ROOT)/scripts/f56/grhsim-scope.sh $(1)
V_MAKE = $(MAKE) --no-print-directory -C $(N_DT) $(N_CONFIG) EMU_THREADS=0 \
	NOOP_HOME=$(DESIGN) DESIGN_DIR=$(DESIGN) RTL_DIR=$(RTL) GEN_CSRC_DIR=$(GENERATED) GEN_VSRC_DIR=$(GENERATED)

.PHONY: sv-inputs verilator-gen verilator-compile verilator-train verilator-build
sv-inputs:
	@test "$(INPUT)" = sv && test "$$(git -C $(DESIGN) rev-parse HEAD)" = "$(F64_RTL_REV)"
	@sha256sum --quiet --strict -c $(WORKDIR)/inputs.sha256 $(COST)/inputs.sha256
	@for f in coremark-2-iteration.bin riscv64-nemu-interpreter-so; do \
		cmp $(DESIGN)/ready-to-run/$$f $(COST)/XiangShan-grhsim/ready-to-run/$$f; done
	@mkdir -p $(TMPDIR)

verilator-gen: sv-inputs
	@mkdir -p $(V_DIR)
	@mkdir $(V_DIR)/gen
	@verilator --version | tee $(V_DIR)/version.txt
	+@ulimit -c 0; ulimit -s 65536; $(call sv_scope,$(V_DIR)/gen) \
		/usr/bin/time -v -o $(V_DIR)/gen.time taskset -c $(N_CPUS) $(V_MAKE) emu-mk \
		BUILD_DIR=$(V_DIR)/gen > $(V_DIR)/gen.log 2>&1
	@grep -F 'VSimTop::threads() const { return 1; }' $(V_MODEL)/VSimTop.cpp
	@cd $(V_MODEL) && sha256sum *.cpp *.h *.mk > $(V_DIR)/model.sha256
	@grep -E 'Elapsed|Maximum resident' $(V_DIR)/gen.time && grep memory.peak $(V_DIR)/gen/cgroup.after.tsv

PHASE ?= use
V_STAGE := $(V_DIR)/$(PHASE)
# Match DiffTest's Verilator OPT_FAST policy. With SLP enabled the Clang 22
# profile-use model faults in the decode array lookup before CoreMark starts.
V_OPT := -O3 -march=native -fno-strict-aliasing -gline-tables-only -Wno-psabi -fno-slp-vectorize
ifeq ($(PHASE),train)
V_FLAGS := -fprofile-generate=$(V_PGO)
else ifeq ($(PHASE),use)
V_FLAGS := -fprofile-use=$(V_PGO)/default.profdata -Werror=profile-instr-out-of-date
endif

# Verilator records the absolute output location. Each clean build uses a
# sibling directory so that relative paths to the DiffTest sources stay valid.
verilator-compile: sv-inputs
	@test "$(PHASE)" = fast || test "$(PHASE)" = train || test "$(PHASE)" = use
	@cd $(V_MODEL) && sha256sum --quiet --strict -c $(V_DIR)/model.sha256
	@if test "$(PHASE)" = use; then sha256sum --quiet --strict -c $(V_PGO)/profile.sha256; fi
	@mkdir $(V_STAGE)
	@cp -a $(V_MODEL) $(V_STAGE)/
	@sed -i 's|$(V_DIR)/gen/|$(V_STAGE)/|g' $(V_STAGE)/verilator-compile/VSimTop.mk
	@echo '$(strip $(V_OPT) $(V_FLAGS))' > $(V_STAGE)/options
	@echo 0 > $(V_STAGE)/slp
	+@$(call sv_scope,$(V_STAGE)) /usr/bin/time -v -o $(V_STAGE)/build.time \
		taskset -c $(N_CPUS) $(V_MAKE) -j$(N_JOBS) verilator-build-emu BUILD_DIR=$(V_STAGE) \
		CXX=$(LLVM)/clang++ LINK=$(LLVM)/clang++ OBJCACHE= OPT_FAST='$(V_OPT)' \
		PGO_CFLAGS='$(V_FLAGS)' PGO_LDFLAGS='$(V_FLAGS)' > $(V_STAGE)/build.log 2>&1
	@test -x $(V_STAGE)/verilator-compile/emu
	@sha256sum $(V_STAGE)/verilator-compile/emu > $(V_STAGE)/binary.sha256
	@grep -E 'Elapsed|Maximum resident' $(V_STAGE)/build.time && grep memory.peak $(V_STAGE)/cgroup.after.tsv

# Use the same runtime paths as the interleaved F64 batches.
V_COREMARK = $(BASE) SIDE=verilator F62_NATIVE_ROOT=$(COST) F62_NATIVE_REV=$(F64_RTL_REV) \
	XS=$(DESIGN) WORK=$(COST) RUN=$(SV_COST)/sv TRAIN_SLP=0 CPU=2 \
	REFERENCE=$(CONTROL)/grhsim/pgo TRACE_REFERENCE=$(WORKDIR)
verilator-train:
	+$(V_COREMARK) train

verilator-build:
	+$(F64_MAKE) verilator-gen
	+$(F64_MAKE) verilator-compile PHASE=fast
	+$(F64_MAKE) verilator-compile PHASE=train
	+$(F64_MAKE) verilator-train
	+$(F64_MAKE) verilator-compile PHASE=use

.PHONY: verilator-trace verilator-eight verilator-report
verilator-trace:
	+$(V_COREMARK) trace

verilator-eight verilator-report: sv-inputs
	@sha256sum --quiet --strict -c $(V_DIR)/{use/binary,train/binary,pgo/profile}.sha256
	+@ulimit -c 0; ulimit -s 65536; flock $(N_RUN)/cpu2.lock $(V_COREMARK) \
		$(if $(filter verilator-eight,$@),x3d-verilator,x3d-report) X3D_ROOT=$(V_EIGHT_ROOT)

# Rebuild GRHSIM in an isolated tree. Record cgroup peaks for the same four
# stages, using the exact generator whose sources were pinned for release.
H_CHECK ?= $(F64)/R01
H_TOOLS ?= $(F64)/check/tools
H_CONFIG = N_RUN=$(SV_COST) N_TOOLS=$(H_TOOLS)
.PHONY: sv-grhsim-gen sv-grhsim-compile sv-grhsim-build sv-grhsim-trace sv-cost-report
sv-grhsim-gen: sv-inputs
	@mkdir -p $(SV_COST)
	$(call freeze_native,$(SV_COST)/tools.sha256,cat $(H_CHECK)/tools.sha256)
	+$(F64_MAKE) $(H_CONFIG) generate N_GEN_SCOPE="$(call sv_scope,$(H_DIR)/gen)"
	@cmp $(GRH)/model.sha256 $(H_DIR)/model.sha256
	@cmp $(WORKDIR)/inputs.sha256 $(SV_COST)/sv/inputs.sha256
	@grep memory.peak $(H_DIR)/gen/cgroup.after.tsv

sv-grhsim-compile:
	@test "$(PHASE)" = fast || test "$(PHASE)" = train || test "$(PHASE)" = use
	@test ! -e $(H_DIR)/$(PHASE)
	+$(F64_MAKE) $(H_CONFIG) $(if $(filter train,$(PHASE)),train-build,$(PHASE)) \
		F62_BUILD_SCOPE="$(call sv_scope,$(H_DIR)/$(PHASE))"
	@grep -E 'Elapsed|Maximum resident' $(H_DIR)/$(PHASE)/build.time && grep memory.peak $(H_DIR)/$(PHASE)/cgroup.after.tsv

sv-grhsim-build:
	+$(F64_MAKE) sv-grhsim-gen
	+$(F64_MAKE) sv-grhsim-compile PHASE=fast
	+$(F64_MAKE) sv-grhsim-compile PHASE=train
	+$(F64_MAKE) $(H_CONFIG) train
	+$(F64_MAKE) sv-grhsim-compile PHASE=use

sv-grhsim-trace:
	+$(F64_MAKE) $(H_CONFIG) trace

sv-cost-report: sv-inputs
	@sha256sum --quiet --strict -c $(SV_COST)/sv/{grhsim,verilator}/{fast/binary,train/binary,use/binary,pgo/profile}.sha256
	@cd $(V_MODEL) && sha256sum --quiet --strict -c $(V_DIR)/model.sha256
	@cd $(H_DIR)/gen/grhsim-compile/model && sha256sum --quiet --strict -c $(H_DIR)/model.sha256
	@cmp $(GRH)/model.sha256 $(H_DIR)/model.sha256
	@cmp $(GRH)/pgo/default.profdata $(H_DIR)/pgo/default.profdata
	@for trace in $(SV_COST)/sv/{plain-trace,trace}/{grhsim,verilator}; do \
		cmp $$trace/trace.json $(WORKDIR)/verilator/trace.json; done
	@PYTHONPATH=$(ROOT)/scripts/f62 $(PY) -S $(ROOT)/scripts/f63/build_cost.py \
		--sv $(SV_COST)/sv $(N_CPUS) $(N_JOBS) | tee $(SV_COST)/cost.json

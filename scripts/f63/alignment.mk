# Run the SystemVerilog reference in its own pinned XiangShan checkout.
ALIGN_ROOT ?= $(F63)/alignment
ALIGN_THREADS ?= 4
ALIGN_ENV = $(N_ENV) $(MAKE) --no-print-directory -C $(N_XS)
ALIGN_G ?= $(F63)/native/rounds/R00
ALIGN_H ?= $(F63)/native-bitint/rounds/R01
ALIGN_V := $(ALIGN_ROOT)/rounds/R00/verilator
ALIGN_XS := $(ALIGN_ROOT)/XiangShan-verilator
ALIGN_EXE := $(ALIGN_XS)/build/verilator-compile/emu
ALIGN_TRACE := $(ALIGN_V)/trace
ALIGN_READY := $(ALIGN_XS)/ready-to-run

.PHONY: alignment-build alignment-rtl alignment-emu
alignment-build:
	+$(N_MAKE) alignment-emu SIDE=verilator NATIVE=$(ALIGN_ROOT)

alignment-rtl: native-checkout
	@test "$(SIDE)" = verilator
	+$(ALIGN_ENV) sim-verilog $(N_CONFIG) > $(N_DIR)/rtl.log 2>&1
	@test -s $(N_RTL)/SimTop.sv

alignment-emu: alignment-rtl
	+$(ALIGN_ENV) -j$(N_JOBS) emu $(N_CONFIG) EMU_THREADS=$(ALIGN_THREADS) > $(N_DIR)/build.log 2>&1
	@test -x $(N_XS)/build/verilator-compile/emu

.PHONY: alignment-inputs alignment-trace alignment-report
alignment-inputs:
	@cmp $(ALIGN_H)/inputs.sha256 $(ALIGN_G)/inputs.sha256
	@sha256sum --quiet --strict -c $(ALIGN_H)/inputs.sha256 $(ALIGN_H)/grhsim/use/binary.sha256 $(ALIGN_G)/gsim/use/binary.sha256
	@cmp $(ALIGN_V)/revisions.txt $(ALIGN_H)/grhsim/revisions.txt
	@cmp $(ALIGN_V)/revisions.txt $(ALIGN_G)/gsim/revisions.txt
	@for f in difftest-state.h difftest-dpic.cpp difftest-dpic.h DifftestMacros.svh; do \
		cmp $(ALIGN_XS)/build/generated-src/$$f $(F63)/native/XiangShan-grhsim/build/generated-src/$$f; done
	@for f in coremark-2-iteration.bin riscv64-nemu-interpreter-so; do \
		cmp $(ALIGN_READY)/$$f $(F63)/native/XiangShan-grhsim/ready-to-run/$$f; done

alignment-trace: alignment-inputs
	@test -x $(ALIGN_EXE)
	@mkdir $(ALIGN_TRACE)
	@sha256sum $(ALIGN_EXE) $(ALIGN_XS)/build/rtl/SimTop.fir $(ALIGN_XS)/build/rtl/SimTop.sv > $(ALIGN_TRACE)/inputs.sha256
	@cd $(ALIGN_TRACE) && taskset -c 0-3 $(ALIGN_EXE) -i $(ALIGN_READY)/coremark-2-iteration.bin \
		--diff $(ALIGN_READY)/riscv64-nemu-interpreter-so --dramsim3-ini $(DRAMSIM3_HOME)/configs/XiangShan.ini \
		--dramsim3-outdir $(ALIGN_TRACE) -b 0 -e 1000000000 --dump-commit-trace > emu.log 2>&1
	@rg 'HIT GOOD TRAP' $(ALIGN_TRACE)/emu.log

alignment-report: alignment-inputs
	@sha256sum --quiet --strict -c $(ALIGN_TRACE)/inputs.sha256
	@PYTHONPATH=$(ROOT)/scripts/f62 $(PY) -S $(HERE)/alignment.py \
		$(ALIGN_TRACE) $(ALIGN_H)/trace/grhsim $(ALIGN_G)/trace/gsim

R09B_SCRIPTS := $(abspath $(dir $(lastword $(MAKEFILE_LIST))))
R09B_ROOT := $(abspath $(R09B_SCRIPTS)/../..)
R09B_PYTHON ?= python3
R09B_RUN = PYTHONDONTWRITEBYTECODE=1 taskset -c 16-23 "$(R09B_PYTHON)"
.DEFAULT_GOAL := r09b-static
R09B_F49 := $(R09B_ROOT)/ptmp/firrtl-ingest/F49
R09B_F51 := $(R09B_ROOT)/ptmp/firrtl-ingest/F51
R09B_CAL_DIR := $(R09B_F51)/rounds/R09b/calibration
R09B_DIFFTEST := $(R09B_ROOT)/testcase/xiangshan/difftest

ifeq ($(R09B_GSIM_CALIBRATION),1)
$(R09B_CAL_DIR)/gsim-tu%.o: $(GSIM_GEN_CSRC_DIR)/SimTop%.cpp $(GSIM_GEN_CSRC_DIR)/SimTop.h
	@mkdir -p "$(@D)"
	@TMPDIR="$(R09B_CAL_DIR)" flock "$(R09B_F51)/locks/build.lock" taskset -c 16-23 \
		$(GSIM_CXX) "$<" $(GSIM_CXXFLAGS) -gline-tables-only -c -o "$@.partial"
	@mv "$@.partial" "$@"
else
.PHONY: r09b-static r09b-inventory r09b-complete r09b-scale r09b-gsim r09b-reconcile r09b-event r09b-storage
r09b-static: r09b-reconcile
r09b-reconcile: r09b-complete r09b-scale r09b-gsim r09b-event r09b-storage
r09b-complete: r09b-inventory

r09b-inventory r09b-complete r09b-scale r09b-gsim r09b-reconcile r09b-event r09b-storage: r09b-%:
	@cd "$(R09B_ROOT)" && $(R09B_RUN) "$(R09B_SCRIPTS)/measure_r09b_$*.py"

.PHONY: r09b-calibrate-gsim-tu10 r09b-calibrate-gsim-tu327
r09b-calibrate-gsim-tu10 r09b-calibrate-gsim-tu327: r09b-calibrate-gsim-tu%:
	@$(MAKE) -C "$(R09B_DIFFTEST)" -f Makefile -f "$(R09B_SCRIPTS)/measure_r09b.mk" \
		R09B_GSIM_CALIBRATION=1 "$(R09B_CAL_DIR)/gsim-tu$*.o" \
		NOOP_HOME="$(R09B_ROOT)/testcase/xiangshan" BUILD_DIR="$(R09B_F49)/gsim" \
		GEN_CSRC_DIR="$(R09B_F49)/inputs/generated-src/gsim" \
		GEN_VSRC_DIR="$(R09B_F49)/inputs/generated-src/gsim" \
		RTL_DIR="$(R09B_F49)/inputs/rtl-build/rtl" NUM_CORES=1 RTL_SUFFIX=sv \
		EMU_THREADS=2 EMU_RANDOMIZE=0 WITH_CHISELDB=0 WITH_CONSTANTIN=0 GSIM=1
endif

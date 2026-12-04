R09_SCRIPTS := $(abspath $(dir $(lastword $(MAKEFILE_LIST))))
R09_ROOT := $(abspath $(R09_SCRIPTS)/../..)
R09_PYTHON ?= python3
R09_CPUS ?= 16-23
R09_RUN = PYTHONDONTWRITEBYTECODE=1 taskset -c "$(R09_CPUS)" "$(R09_PYTHON)"
.DEFAULT_GOAL := r09-static

.PHONY: r09-static r09-attribution r09-matched r09-decomposition r09-activation
r09-static: r09-attribution r09-matched r09-decomposition r09-activation

r09-attribution r09-matched r09-decomposition r09-activation: r09-%:
	@cd "$(R09_ROOT)" && $(R09_RUN) "$(R09_SCRIPTS)/measure_r09_$*.py" $(R09_ARGS)

R09_F51 := $(R09_ROOT)/ptmp/firrtl-ingest/F51
R09_CAL_DIR := $(R09_F51)/rounds/R09/calibration
R09_COMPLETE_MODEL := $(R09_F51)/frontier/complete/model
R09_CLANGXX ?= clang++
R09_COMPLETE_FLAGS := -std=c++20 -O3 -march=native -fno-strict-aliasing \
	-DWOLVRIX_GRHSIM_PERF=0 -DWOLVRIX_GRHSIM_SN_TIMING=0

r09-calibrate-complete-tu%: $(R09_CAL_DIR)/complete-tu%.o ;

.PRECIOUS: $(R09_CAL_DIR)/complete-tu%.o
$(R09_CAL_DIR)/complete-tu%.o: $(R09_COMPLETE_MODEL)/grhsim_SimTop_tu%.cpp $(R09_COMPLETE_MODEL)/grhsim_SimTop.hpp
	@mkdir -p "$(R09_CAL_DIR)"
	@cd "$(R09_COMPLETE_MODEL)" && TMPDIR="$(R09_CAL_DIR)" flock "$(R09_F51)/locks/build.lock" \
		taskset -c "$(R09_CPUS)" "$(R09_CLANGXX)" $(R09_COMPLETE_FLAGS) -gline-tables-only \
		-c "grhsim_SimTop_tu$*.cpp" -o "$@.partial"
	@mv "$@.partial" "$@"

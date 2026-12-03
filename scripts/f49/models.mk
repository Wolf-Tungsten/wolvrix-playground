F49_CANDIDATE ?= $(F49_WORK)/candidate
F49_CANDIDATE_COMPILER_DIR := $(F49_CANDIDATE)/tmp/compiler
F49_CANDIDATE_PACKAGE := $(F49_CANDIDATE_COMPILER_DIR)/compiler-package
F49_SINGLE_CLOCK_BUILD := $(F49_CANDIDATE)/single-clock
F49_SINGLE_CLOCK_MAKE = $(MAKE) --no-print-directory -f "$(SCRIPTS)/Makefile" \
    CANDIDATE="$(F49_SINGLE_CLOCK_BUILD)" FROZEN="$(F49_SINGLE_CLOCK_FROZEN)" \
    PARTITION_REFERENCE="$(F49_SINGLE_CLOCK_FROZEN)" COMPILER_PACKAGE="$(F49_CANDIDATE_PACKAGE)" \
    PYTHON="$(PYTHON)" BUILD_CPUS="$(BUILD_CPUS)" JOBS="$(JOBS)" CPU="$(CPU)" RTL_BUILD="$(RTL_BUILD)" LOCK="$(LOCK)" \
    TUNING_HARNESS="$(F49_SINGLE_CLOCK_HARNESS)" \
    TUNING_ENABLE= TUNING_DISABLE= TUNING_SMALL_NEXT_ARRAY_BYTES= TUNING_COMPUTE_INLINE_MAX_LINES= \
    TUNING_PERF=0 TUNING_SN_TIMING=0 WOLVRIX_GRHSIM_WAVEFORM=0

.PHONY: _f49-candidate-compiler _f49-single-clock-emit _f49-single-clock-compile _f49-single-clock-verify

_f49-candidate-compiler:
	+@$(MAKE) --no-print-directory -f "$(SCRIPTS)/Makefile" tuning-compiler \
	    TUNING="$(F49_CANDIDATE_COMPILER_DIR)" COMPILER_PACKAGE="$(F49_CANDIDATE_PACKAGE)" \
	    COMPILER_BUILD="$(COMPILER_BUILD)" PYTHON="$(PYTHON)" BUILD_CPUS="$(BUILD_CPUS)" JOBS="$(JOBS)"

_f49-single-clock-emit:
	+@$(F49_SINGLE_CLOCK_MAKE) tuning-emit

_f49-single-clock-compile:
	+@$(F49_SINGLE_CLOCK_MAKE) tuning-compile CC="$(F49_CC)" CXX="$(F49_CXX)"

_f49-single-clock-verify:
	@mkdir -p "$(F49_SINGLE_CLOCK_BUILD)/correctness" "$(dir $(LOCK))"
	+@flock "$(LOCK)" $(F49_RUN) $(F49_COMMON_RUN) \
	    XS_FIRRTL_BUILD="$(F49_SINGLE_CLOCK_BUILD)" XS_LOG_DIR="$(F49_SINGLE_CLOCK_BUILD)/correctness" \
	    RUN_ID=f47-grh XS_COMMIT_TRACE=1 \
	    XS_EMU_PREFIX="timeout --signal=KILL 300s taskset -c $(CPU) stdbuf -oL -eL" \
	    > "$(F49_SINGLE_CLOCK_BUILD)/correctness/grh.make.log" 2>&1
	@$(F49_PYTHON) "$(F49_SCRIPTS)/models.py" verify-single-clock \
	    "$(F49_SINGLE_CLOCK_BUILD)/correctness/xs_grhsim_f47-grh.log" "$(F49_SINGLE_CLOCK_REFERENCE)" \
	    "$(F49_SINGLE_CLOCK_BUILD)/correctness/comparison.json"

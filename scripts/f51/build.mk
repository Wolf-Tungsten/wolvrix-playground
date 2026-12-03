# Invoked together with scripts/f49/Makefile by builds.py.
.PHONY: _f51-compiler _f51-emit _f51-regen _f51-compile

F51_DEPS := $(ROOT)/wolvrix/build/skbuild/_deps
F51_COMPILER_ARGS := $(foreach dep,cli11 fmt mimalloc tbb,\
    $(if $(wildcard $(F51_DEPS)/$(dep)-src/CMakeLists.txt),\
         -Ccmake.define.FETCHCONTENT_SOURCE_DIR_$(shell tr a-z A-Z <<< $(dep))=$(F51_DEPS)/$(dep)-src,))
F51_CCACHE := $(shell command -v ccache)
ifneq ($(F51_CCACHE),)
F51_COMPILER_ARGS += -Ccmake.define.CMAKE_C_COMPILER_LAUNCHER=$(F51_CCACHE) \
                     -Ccmake.define.CMAKE_CXX_COMPILER_LAUNCHER=$(F51_CCACHE)
endif

_f51-compiler:
	@test -x "$(F49_CC)" && test -x "$(F49_CXX)"
	@mkdir -p "$(F49_COMPLETE_PACKAGE)" "$(F51_COMPILER_BUILD)" "$(F51_BUILD_CACHE)"
	+@env CC="$(F49_CC)" CXX="$(F49_CXX)" CMAKE_BUILD_PARALLEL_LEVEL="$(JOBS)" taskset -c "$(BUILD_CPUS)" \
	    $(MAKE) --no-print-directory -C "$(ROOT)" py_install PYTHON="$(PYTHON)" \
	    PY_INSTALL_WORK="$(F51_COMPILER)/install" \
	    PY_INSTALL_CONFIG_SETTINGS="-Cbuild-dir=$(F51_COMPILER_BUILD) $(F51_COMPILER_ARGS) --no-deps --no-index --target=$(F49_COMPLETE_PACKAGE) --upgrade"

_f51-emit:
	+@taskset -c "$(BUILD_CPUS)" $(MAKE) --no-print-directory -f "$(F49_SCRIPTS)/Makefile" complete-emit

_f51-regen:
	@test -s "$(F49_COMPLETE_PACKAGE)/wolvrix/_wolvrix.so"
	+@env PYTHONPATH="$(F49_COMPLETE_PACKAGE)" taskset -c "$(BUILD_CPUS)" \
	    $(MAKE) --no-print-directory -C "$(ROOT)" xs_firrtl_grhsim \
	    PYTHON="$(PYTHON)" SKIP_PY_INSTALL=1 XS_GRHSIM_SCRIPT="$(ROOT)/scripts/f51/regen.py" \
	    XS_FIRRTL_BUILD="$(F49_COMPLETE_BUILD)" XS_LOG_DIR="$(F49_COMPLETE_LOG)" RUN_ID=f51-regen \
	    XS_FIRRTL_STAGE_LOG="$(F49_COMPLETE_LOG)/stages.jsonl" \
	    XS_FIRRTL_SOURCES_MANIFEST="$(F49_COMPLETE_SOURCES)" XS_FIRRTL_SIMULATION_MODEL=event \
	    XS_FIRRTL_FLATTEN_THREADS="$(JOBS)" XS_FIRRTL_GENERATION_TIMEOUT=30m \
	    XS_GRHSIM_MAX_SUPERNODE_NODES=64 XS_GRHSIM_MERGE_WHEN_SIZE=5 \
	    XS_GRHSIM_ROUNDTRIP_VERIFY=0 XS_GRHSIM_INSPECTION_ARTIFACTS=0 XS_GRHSIM_STORE_GRH_CHECKPOINTS=1

# The F49 compile target hard-codes the model and harness optimization flags.
# Pass the same experiment flags to both components here.
_f51-compile:
	@test -x "$(F49_CC)" && test -x "$(F49_CXX)"
	+@$(MAKE) --no-print-directory -C "$(ROOT)" xs_firrtl_harness_inputs \
	    PYTHON="$(PYTHON)" XS_FIRRTL_BUILD="$(F49_COMPLETE_BUILD)" \
	    XS_FIRRTL_SOURCES_MANIFEST="$(F49_COMPLETE_SOURCES)" XS_FIRRTL_SIMULATION_MODEL=event \
	    XS_FIRRTL_HARNESS_SOURCE="$(F49_GENERATED_SRC)" CC="$(F49_CC)" CXX="$(F49_CXX)" \
	    > "$(F49_COMPLETE_LOG)/harness.make.log" 2>&1
	+@env NOOP_HOME="$(ROOT)/testcase/xiangshan" \
	    /usr/bin/time -v -o "$(F49_COMPLETE_LOG)/compile.time" taskset -c "$(BUILD_CPUS)" \
	    $(MAKE) --no-print-directory -C "$(ROOT)/testcase/xiangshan/difftest" -j$(JOBS) emu \
	    BUILD_DIR="$(F49_COMPLETE_BUILD)/emu" GEN_CSRC_DIR="$(F49_COMPLETE_BUILD)/harness-inputs/generated-src" \
	    THIS_MAKEFILE="$(F49_COMPLETE_BUILD)/harness-inputs/build-identity.json" \
	    NUM_CORES=1 WITH_CHISELDB=0 WITH_CONSTANTIN=0 VM_BUILD_JOBS="$(JOBS)" GRHSIM_MODEL_MAKE_J= \
	    GRHSIM=1 GRHSIM_MODEL_DIR="$(F49_COMPLETE_BUILD)/model" EMU_THREADS=0 \
	    EMU_OPTIMIZE="-std=c++20 -O3 -march=native -fno-strict-aliasing $(F51_EMU_OPTIMIZE)" \
	    GRHSIM_MODEL_CXXFLAGS="-std=c++20 -O3 -march=native -fno-strict-aliasing $(F51_EMU_OPTIMIZE) -DWOLVRIX_GRHSIM_PERF=0 -DWOLVRIX_GRHSIM_SN_TIMING=0" \
	    WOLVRIX_GRHSIM_PERF=0 WOLVRIX_GRHSIM_SN_TIMING=0 WOLVRIX_GRHSIM_WAVEFORM=0 \
	    CC="$(F49_CC)" CXX="$(F49_CXX)" $(TUNING_NO_PGO)

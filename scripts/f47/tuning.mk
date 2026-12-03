TUNING := $(WORK)/tuning
R13 := $(GRH_BUILD)
FROZEN ?= $(TUNING)/frozen
CHECKPOINT = $(FROZEN)/xiangshan_grhsim.json
PARTITION_REFERENCE ?= $(R13)
FREEZE_COMPILER_PACKAGE ?= $(R13)/compiler-package
FREEZE_MAX_SUPERNODE_NODES ?= 15
CANDIDATE ?= $(TUNING)/stage1
PREVIOUS ?= $(R13)
COMPILER_PACKAGE ?= $(TUNING)/compiler-package
COMPILER_BUILD ?= $(ROOT)/wolvrix/build/skbuild
BUILD_CPUS ?= 3-17,19-31
JOBS ?= 12
THREADS ?= 24
TUNING_ENABLE ?=
TUNING_DISABLE ?=
TUNING_PERF ?= 0
TUNING_SN_TIMING ?= 0
TUNING_SMALL_NEXT_ARRAY_BYTES ?=
TUNING_COMPUTE_INLINE_MAX_LINES ?=
TUNING_PAIR_OUTPUT ?= $(CANDIDATE)/paired
TUNING_PERF_BASELINE ?= $(R13)
TUNING_PERF_BASELINE_CORRECTNESS ?= $(WORK)/results/correctness/comparison.json
TUNING_HARNESS ?= $(R13)/harness-inputs
TUNING_NO_PGO := PGO_WORKLOAD= PGO_CFLAGS= PGO_LDFLAGS= PGO_BOLT=0
TUNING_LIMITS := GRHSIM_REEMIT_MAX_TU_BYTES=16777216 GRHSIM_REEMIT_MAX_OUTPUT_FILE_BYTES=34359738368 \
    GRHSIM_REEMIT_INSPECTION_ARTIFACTS=0

.PHONY: freeze-partition tuning-check-partition tuning-compiler tuning-emit tuning-compile tuning-verify tuning-perf tuning-summarize-profile

freeze-partition:
	@test ! -e "$(CHECKPOINT)" || { echo "Frozen checkpoint already exists"; exit 1; }
	@mkdir -p "$(FROZEN)/tmp" "$(FROZEN)/logs"
	@cp "$(R13)/frozen-sources.json" "$(FROZEN)/frozen-sources.json"
	+@env TMPDIR="$(FROZEN)/tmp" PYTHONPATH="$(FREEZE_COMPILER_PACKAGE)" \
	    /usr/bin/time -v -o "$(FROZEN)/generation-resources.log" \
	    $(MAKE) --no-print-directory -C "$(ROOT)" xs_firrtl_grhsim PYTHON="$(PYTHON)" SKIP_PY_INSTALL=1 \
	    XS_FIRRTL_BUILD="$(FROZEN)" XS_LOG_DIR="$(FROZEN)/logs" \
	    XS_FIRRTL_SOURCES_MANIFEST="$(FROZEN)/frozen-sources.json" XS_FIRRTL_SIMULATION_MODEL=single-clock \
	    XS_FIRRTL_FLATTEN_THREADS="$(THREADS)" XS_FIRRTL_GENERATION_TIMEOUT=45m \
	    XS_GRHSIM_MAX_SUPERNODE_NODES="$(FREEZE_MAX_SUPERNODE_NODES)" XS_GRHSIM_MERGE_WHEN_SIZE=5 XS_GRHSIM_ROUNDTRIP_VERIFY=0 \
	    XS_GRHSIM_INSPECTION_ARTIFACTS=0 GRHSIM_CPP_DISABLE=inline-supernodes > "$(FROZEN)/generate.log" 2>&1
	+@$(MAKE) --no-print-directory -f "$(SCRIPTS)/Makefile" tuning-check-partition

tuning-check-partition:
	@PYTHONPATH="$(ROOT)/scripts" "$(PYTHON)" "$(SCRIPTS)/tuning.py" partition "$(PARTITION_REFERENCE)" "$(FROZEN)" "$(CHECKPOINT)" \
	    --source-reference "$(R13)"

tuning-compiler:
	@mkdir -p "$(TUNING)" "$(COMPILER_PACKAGE)"
	+@env CMAKE_BUILD_PARALLEL_LEVEL="$(JOBS)" CCACHE_DIR="$(ROOT)/ptmp/ctest_ccache" \
	    taskset -c "$(BUILD_CPUS)" $(MAKE) --no-print-directory -C "$(ROOT)" py_install PYTHON="$(PYTHON)" \
	    PY_INSTALL_WORK="$(TUNING)/install" \
	    PY_INSTALL_CONFIG_SETTINGS="-Cbuild-dir=$(COMPILER_BUILD) --no-deps --no-index --target=$(COMPILER_PACKAGE) --upgrade" \
	    > "$(TUNING)/install.log" 2>&1

tuning-emit:
	@test -s "$(FROZEN)/partition.json"
	@mkdir -p "$(CANDIDATE)/tmp"
	+@env PYTHONPATH="$(COMPILER_PACKAGE)" TMPDIR="$(CANDIDATE)/tmp" \
	    /usr/bin/time -v -o "$(CANDIDATE)/generation-resources.log" \
	    $(MAKE) --no-print-directory -C "$(ROOT)" reemit_grhsim PYTHON="$(PYTHON)" SKIP_PY_INSTALL=1 \
	    GRHSIM_REEMIT_MODEL="$(CHECKPOINT)" GRHSIM_REEMIT_FLOW="$(CANDIDATE)" $(TUNING_LIMITS) \
	    GRHSIM_CPP_DISABLE="$(TUNING_DISABLE)" GRHSIM_CPP_ENABLE="$(TUNING_ENABLE)" \
	    GRHSIM_CPP_SMALL_NEXT_ARRAY_BYTES="$(TUNING_SMALL_NEXT_ARRAY_BYTES)" \
	    GRHSIM_CPP_COMPUTE_INLINE_MAX_LINES="$(TUNING_COMPUTE_INLINE_MAX_LINES)" \
	    > "$(CANDIDATE)/generate.log" 2>&1
	@PYTHONPATH="$(ROOT)/scripts" "$(PYTHON)" "$(SCRIPTS)/tuning.py" partition "$(PARTITION_REFERENCE)" "$(CANDIDATE)" "$(CHECKPOINT)"

tuning-compile:
	@test -s "$(CANDIDATE)/partition.json"
	@mkdir -p "$(CANDIDATE)/tmp"
	+@env TMPDIR="$(CANDIDATE)/tmp" \
	    /usr/bin/time -v -o "$(CANDIDATE)/compile-resources.log" taskset -c "$(BUILD_CPUS)" \
	    $(MAKE) --no-print-directory -C "$(ROOT)" -j$(JOBS) _xs_grhsim_build_emu \
	    XS_GRHSIM_BUILD="$(CANDIDATE)" XS_GRHSIM_EMIT_CPP_DIR="$(CANDIDATE)/model" \
	    XS_DIFFTEST_GEN_DIR="$(TUNING_HARNESS)/generated-src" \
	    THIS_MAKEFILE="$(TUNING_HARNESS)/build-identity.json" \
	    XS_VM_BUILD_JOBS="$(JOBS)" GRHSIM_MODEL_MAKE_J= EMU_THREADS=0 \
	    EMU_OPTIMIZE="-std=c++20 -O3 -march=native -fno-strict-aliasing" \
	    WOLVRIX_GRHSIM_PERF="$(TUNING_PERF)" WOLVRIX_GRHSIM_SN_TIMING="$(TUNING_SN_TIMING)" $(TUNING_NO_PGO) \
	    > "$(CANDIDATE)/compile.log" 2>&1

tuning-verify:
	@mkdir -p "$(CANDIDATE)/correctness" "$(dir $(LOCK))"
	+@flock "$(LOCK)" $(MAKE) --no-print-directory -C "$(ROOT)" run_xs_firrtl_grhsim_emu \
	    $(TRACE_ARGS) XS_FIRRTL_BUILD="$(CANDIDATE)" XS_LOG_DIR="$(CANDIDATE)/correctness" RUN_ID=f47-grh \
	    > "$(CANDIDATE)/correctness/grh.make.log" 2>&1
	@"$(PYTHON)" "$(SCRIPTS)/validate.py" "$(WORK)/results/correctness/xs_gsim_f47-gsim.log" \
	    "$(CANDIDATE)/correctness/xs_grhsim_f47-grh.log" "$(CANDIDATE)/correctness/comparison.json"

tuning-perf:
	@PYTHONPATH="$(ROOT)/scripts" flock "$(LOCK)" "$(PYTHON)" "$(SCRIPTS)/tuning.py" perf \
	    --root "$(ROOT)" --cpu "$(CPU)" --rtl "$(RTL_BUILD)" \
	    --baseline "$(TUNING_PERF_BASELINE)" --previous "$(PREVIOUS)" --candidate "$(CANDIDATE)" \
	    --output "$(TUNING_PAIR_OUTPUT)" \
	    --baseline-correctness "$(TUNING_PERF_BASELINE_CORRECTNESS)"

TUNING_GSIM_OUTPUT ?= $(CANDIDATE)/gsim-pair
.PHONY: tuning-gsim-pair
tuning-gsim-pair:
	@PYTHONPATH="$(ROOT)/scripts" flock "$(LOCK)" "$(PYTHON)" "$(SCRIPTS)/tuning.py" gsim-pair \
	    --root "$(ROOT)" --cpu "$(CPU)" --rtl "$(RTL_BUILD)" --candidate "$(CANDIDATE)" \
	    --gsim "$(GSIM_BUILD)/gsim-compile/emu" --output "$(TUNING_GSIM_OUTPUT)"

tuning-summarize-profile:
	@PYTHONPATH="$(ROOT)/scripts" "$(PYTHON)" "$(SCRIPTS)/tuning.py" summarize-profile "$(TUNING_PAIR_OUTPUT)"

TUNING_COMMIT_OUTPUT ?= $(CANDIDATE)/commit-profile
.PHONY: tuning-commit-profile
tuning-commit-profile:
	@mkdir -p "$(dir $(LOCK))" "$(dir $(TUNING_COMMIT_OUTPUT))"
	@PYTHONPATH="$(ROOT)/scripts" flock "$(LOCK)" "$(PYTHON)" "$(SCRIPTS)/tuning.py" commit-profile \
	    --root "$(ROOT)" --cpu "$(CPU)" --rtl "$(RTL_BUILD)" \
	    --candidate "$(CANDIDATE)" --output "$(TUNING_COMMIT_OUTPUT)"

TUNING_ACTIVITY_OUTPUT ?= $(CANDIDATE)/activity
TUNING_COMPUTE_PROFILE ?=
.PHONY: tuning-activity
tuning-activity:
	@mkdir -p "$(TUNING_ACTIVITY_OUTPUT)" "$(dir $(LOCK))"
	+@env EMU_RUNTIME_PROFILE=1 EMU_PHASE_TIMING=1 WOLVRIX_GRHSIM_SN_PROFILE="$(TUNING_ACTIVITY_OUTPUT)/supernode.tsv" \
	    $(if $(filter 1,$(TUNING_COMPUTE_PROFILE)),WOLVRIX_GRHSIM_COMPUTE_PROFILE="$(TUNING_ACTIVITY_OUTPUT)/compute.tsv") \
	    flock "$(LOCK)" $(MAKE) --no-print-directory -C "$(ROOT)" run_xs_firrtl_grhsim_emu \
	    $(TRACE_ARGS) XS_FIRRTL_BUILD="$(CANDIDATE)" XS_LOG_DIR="$(TUNING_ACTIVITY_OUTPUT)" RUN_ID=f47-grh \
	    > "$(TUNING_ACTIVITY_OUTPUT)/grh.make.log" 2>&1
	@test -s "$(TUNING_ACTIVITY_OUTPUT)/supernode.tsv"
	$(if $(filter 1,$(TUNING_COMPUTE_PROFILE)),@test -s "$(TUNING_ACTIVITY_OUTPUT)/compute.tsv")
	@"$(PYTHON)" "$(SCRIPTS)/validate.py" "$(WORK)/results/correctness/xs_gsim_f47-gsim.log" \
	    "$(TUNING_ACTIVITY_OUTPUT)/xs_grhsim_f47-grh.log" "$(TUNING_ACTIVITY_OUTPUT)/comparison.json"

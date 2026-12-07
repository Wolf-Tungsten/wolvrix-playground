F54_R02_WORK ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F54/rounds/R02
F54_STAGE2_OUTPUT ?= $(F54_R02_WORK)/stage2
F54_CAPACITY ?= 64
F54_UNBOUNDED_SAME_SOURCE ?= 0
F54_UNBOUNDED_WRITES ?= 0
F54_PARTITION_MODE ?=
F54_PARTITION_PROFILE ?=
F54_BOUNDARY_COST ?=
F54_PARTITION_SWITCHES = \
	$(if $(filter 1,$(F54_UNBOUNDED_SAME_SOURCE)),--$(1)unbounded-same-source) \
	$(if $(filter 1,$(F54_UNBOUNDED_WRITES)),--$(1)unbounded-writes) \
	$(if $(strip $(F54_BOUNDARY_COST)),--$(1)boundary-cost "$(F54_BOUNDARY_COST)") \
	$(if $(strip $(F54_PARTITION_MODE)),--$(1)partition-mode "$(F54_PARTITION_MODE)") \
	$(if $(strip $(F54_PARTITION_PROFILE)),--$(1)partition-profile "$(F54_PARTITION_PROFILE)")
F54_STAGE2_TEST_TARGETS := grhsim-guide-model-test grhsim-partition-pass-tests grhsim-partition-order-test grhsim-partition-verify-test grhsim-partition-interpreter-test
F54_STAGE2_ORACLE := $(abspath $(WOLVRIX_BUILD_DIR))/bin/grhsim-partition-interpreter-test
F54_RUN_STAGE2 = TMPDIR="$(abspath $(F54_R02_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1 \
	PYTHONPATH="$(abspath $(WOLVRIX_BUILD_DIR))/python" $(PYTHON) -S "$(REPO_ROOT)/scripts/f54/partition.py" \
	--threads "$(F54_THREADS)" --capacity "$(F54_CAPACITY)" $(call F54_PARTITION_SWITCHES)

.PHONY: build_f54_stage2 run_f54_stage2 test_f54_stage2 test_f54_stage2_passes test_f54_stage2_determinism
.PHONY: test_f54_stage2_hdlbits test_f54_stage2_firrtl

build_f54_stage2:
	@mkdir -p "$(F54_R02_WORK)/tmp" "$(F54_R02_WORK)/ccache"
	@set -o pipefail; TMPDIR="$(abspath $(F54_R02_WORK))/tmp" CCACHE_DIR="$(abspath $(F54_R02_WORK))/ccache" \
		CMAKE_BUILD_PARALLEL_LEVEL="$(F54_BUILD_JOBS)" $(MAKE) --no-print-directory build \
		WOLVRIX_CMAKE_ARGS='$(WOLVRIX_CMAKE_ARGS) -DSKBUILD_PLATLIB_DIR=.' \
		WOLVRIX_BUILD_TARGETS='wolvrix_python $(F54_STAGE2_TEST_TARGETS)' 2>&1 | tee "$(F54_R02_WORK)/build-f54-stage2.log"

run_f54_stage2: build_f54_stage2
	@test -n "$(F54_INPUT)" || { echo 'Set F54_INPUT to a stage-one checkpoint.'; exit 2; }
	@mkdir -p "$(F54_STAGE2_OUTPUT)"
	@set -o pipefail; $(F54_RUN_STAGE2) run --input "$(F54_INPUT)" --output "$(F54_STAGE2_OUTPUT)" \
		$(if $(F54_TOP),--top "$(F54_TOP)") 2>&1 | tee "$(F54_STAGE2_OUTPUT)/run.log"

test_f54_stage2: test_f54_stage2_passes test_f54_stage2_determinism test_f54_stage2_hdlbits test_f54_stage2_firrtl

test_f54_stage2_passes: build_f54_stage2
	@set -o pipefail; TMPDIR="$(abspath $(F54_R02_WORK))/tmp" CCACHE_DIR="$(abspath $(F54_R02_WORK))/ccache" \
		ctest --test-dir "$(WOLVRIX_BUILD_DIR)" --output-on-failure --no-tests=error -R '^grhsim-(guide|partition)-' \
		2>&1 | tee "$(F54_R02_WORK)/test-f54-stage2-passes.log"

test_f54_stage2_determinism: build_f54_stage2
	@set -o pipefail; $(F54_RUN_STAGE2) determinism --output "$(F54_R02_WORK)/stage2-determinism" --top top_module \
		--inputs "$(F54_HDLBITS_DUTS)/dut_118.v" "$(F54_HDLBITS_DUTS)/dut_026.v" "$(F54_FEEDBACK_FIXTURE)" \
		2>&1 | tee "$(F54_R02_WORK)/test-f54-stage2-determinism.log"

test_f54_stage2_hdlbits: build_f54_stage2
	@set -o pipefail; $(F54_RUN_STAGE2) suite --dut-dir "$(F54_HDLBITS_DUTS)" --top top_module \
		--oracle "$(F54_STAGE2_ORACLE)" --output "$(F54_R02_WORK)/stage2-hdlbits" \
		2>&1 | tee "$(F54_R02_WORK)/test-f54-stage2-hdlbits.log"

test_f54_stage2_firrtl: build_f54_stage2
	@set -o pipefail; $(F54_RUN_STAGE2) suite --inputs $(foreach file,$(F54_FIRRTL_FIXTURES),"$(file)") \
		--oracle "$(F54_STAGE2_ORACLE)" --output "$(F54_R02_WORK)/stage2-firrtl" \
		2>&1 | tee "$(F54_R02_WORK)/test-f54-stage2-firrtl.log"

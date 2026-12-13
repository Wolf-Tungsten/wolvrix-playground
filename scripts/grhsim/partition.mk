GRHSIM_PARTITION_WORK ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F54/rounds/R02
GRHSIM_PARTITION_OUTPUT ?= $(GRHSIM_PARTITION_WORK)/partition
GRHSIM_EVENT_PARTITION_CAPACITY ?= $(if $(filter event-two-layer,$(GRHSIM_PARTITION_MODE)),1,12288)
GRHSIM_PARTITION_UNBOUNDED_SAME_SOURCE ?= 0
GRHSIM_PARTITION_EXACT_WAKE_SOURCES ?= 0
GRHSIM_PARTITION_SAME_SOURCE_ADJACENT ?= 0
export GRHSIM_PARTITION_SAME_SOURCE_ADJACENT
GRHSIM_PARTITION_TOPO_MINCUT ?= 1
export GRHSIM_PARTITION_TOPO_MINCUT
GRHSIM_PARTITION_INLINE_CAPACITY ?= 0
export GRHSIM_PARTITION_INLINE_CAPACITY
GRHSIM_PARTITION_EXPRESSION_CAPACITY ?= 0
export GRHSIM_PARTITION_EXPRESSION_CAPACITY
GRHSIM_PARTITION_SPLIT_SHARED ?= 1
GRHSIM_PARTITION_SPLIT_SHARED_BUDGET ?= 0.10
GRHSIM_PARTITION_SPLIT_SHARED_CENSUS ?= 0
export GRHSIM_PARTITION_SPLIT_SHARED GRHSIM_PARTITION_SPLIT_SHARED_BUDGET GRHSIM_PARTITION_SPLIT_SHARED_CENSUS
GRHSIM_PARTITION_UNBOUNDED_WRITES ?= 0
GRHSIM_PARTITION_SAME_ACTIVITY ?= 1
GRHSIM_PARTITION_ACTIVITY_RESERVE_PRIVATE ?= 0
export GRHSIM_PARTITION_ACTIVITY_RESERVE_PRIVATE
GRHSIM_PARTITION_SPLIT_ACTIVITY ?= 0
GRHSIM_PARTITION_SPLIT_ACTIVITY_MIN_MEMBERS ?=
GRHSIM_PARTITION_MODE ?=
GRHSIM_EVENT_CONTRACT ?=
GRHSIM_PARTITION_REQUIRE_PUBLICATION_SAVING ?= 0
export GRHSIM_PARTITION_REQUIRE_PUBLICATION_SAVING
GRHSIM_SEMANTIC_DEGREE_ONE ?= off
GRHSIM_SEMANTIC_DEGREE_ONE_RAW_MAX ?=
export GRHSIM_SEMANTIC_DEGREE_ONE
ifneq ($(strip $(GRHSIM_SEMANTIC_DEGREE_ONE_RAW_MAX)),)
export GRHSIM_SEMANTIC_DEGREE_ONE_RAW_MAX
endif
GRHSIM_PARTITION_FREQUENCY_PROFILE ?=
GRHSIM_PARTITION_BOUNDARY_COST ?=
GRHSIM_PARTITION_EXACT_WAKE_SWITCH = $(if $(filter 1,$(GRHSIM_PARTITION_EXACT_WAKE_SOURCES)),--$(1)exact-wake-sources)
GRHSIM_PARTITION_SWITCHES = \
	$(if $(filter 1,$(GRHSIM_PARTITION_UNBOUNDED_SAME_SOURCE)),--$(1)unbounded-same-source) \
	$(call GRHSIM_PARTITION_EXACT_WAKE_SWITCH,$(1)) \
	$(if $(filter 1,$(GRHSIM_PARTITION_UNBOUNDED_WRITES)),--$(1)unbounded-writes) \
	$(if $(filter 1,$(GRHSIM_PARTITION_SAME_ACTIVITY)),--$(1)same-activity,--no-$(1)same-activity) \
	$(if $(filter 1,$(GRHSIM_PARTITION_SPLIT_ACTIVITY)),--$(1)split-activity) \
	$(if $(strip $(GRHSIM_PARTITION_SPLIT_ACTIVITY_MIN_MEMBERS)),--$(1)split-activity-min-members "$(GRHSIM_PARTITION_SPLIT_ACTIVITY_MIN_MEMBERS)") \
	$(if $(strip $(GRHSIM_PARTITION_BOUNDARY_COST)),--$(1)boundary-cost "$(GRHSIM_PARTITION_BOUNDARY_COST)") \
	$(if $(strip $(GRHSIM_PARTITION_MODE)),--$(1)partition-mode "$(GRHSIM_PARTITION_MODE)") \
	$(if $(strip $(GRHSIM_EVENT_CONTRACT)),--$(1)event-contract "$(GRHSIM_EVENT_CONTRACT)") \
	$(if $(strip $(GRHSIM_PARTITION_FREQUENCY_PROFILE)),--$(1)partition-profile "$(GRHSIM_PARTITION_FREQUENCY_PROFILE)")
GRHSIM_PARTITION_TEST_TARGETS := grhsim-guide-model-test grhsim-partition-pass-tests grhsim-partition-order-test grhsim-partition-verify-test grhsim-partition-verify-events-test grhsim-partition-interpreter-test
GRHSIM_PARTITION_ORACLE := $(abspath $(WOLVRIX_BUILD_DIR))/bin/grhsim-partition-interpreter-test
GRHSIM_RUN_PARTITION = TMPDIR="$(abspath $(GRHSIM_PARTITION_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1 \
	PYTHONPATH="$(abspath $(WOLVRIX_BUILD_DIR))/python" $(PYTHON) -S "$(REPO_ROOT)/scripts/grhsim/partition.py" \
	--threads "$(GRHSIM_PIPELINE_THREADS)" --capacity "$(GRHSIM_EVENT_PARTITION_CAPACITY)" $(call GRHSIM_PARTITION_SWITCHES)

.PHONY: build_grhsim_partition run_grhsim_partition test_grhsim_partition test_grhsim_partition_passes test_grhsim_partition_determinism
.PHONY: test_grhsim_partition_hdlbits test_grhsim_partition_firrtl

build_grhsim_partition:
	@mkdir -p "$(GRHSIM_PARTITION_WORK)/tmp" "$(GRHSIM_PARTITION_WORK)/ccache"
	@set -o pipefail; TMPDIR="$(abspath $(GRHSIM_PARTITION_WORK))/tmp" CCACHE_DIR="$(abspath $(GRHSIM_PARTITION_WORK))/ccache" \
		CMAKE_BUILD_PARALLEL_LEVEL="$(GRHSIM_BUILD_JOBS)" $(MAKE) --no-print-directory build \
		WOLVRIX_CMAKE_ARGS='$(WOLVRIX_CMAKE_ARGS) -DSKBUILD_PLATLIB_DIR=.' \
		WOLVRIX_BUILD_TARGETS='wolvrix_python $(GRHSIM_PARTITION_TEST_TARGETS)' 2>&1 | tee "$(GRHSIM_PARTITION_WORK)/build-grhsim-partition.log"

run_grhsim_partition: build_grhsim_partition
	@test -n "$(GRHSIM_PIPELINE_INPUT)" || { echo 'Set GRHSIM_PIPELINE_INPUT to a simplify checkpoint.'; exit 2; }
	@mkdir -p "$(GRHSIM_PARTITION_OUTPUT)"
	@set -o pipefail; $(GRHSIM_RUN_PARTITION) run --input "$(GRHSIM_PIPELINE_INPUT)" --output "$(GRHSIM_PARTITION_OUTPUT)" \
		$(if $(GRHSIM_PIPELINE_TOP),--top "$(GRHSIM_PIPELINE_TOP)") 2>&1 | tee "$(GRHSIM_PARTITION_OUTPUT)/run.log"

test_grhsim_partition: test_grhsim_partition_passes test_grhsim_partition_determinism test_grhsim_partition_hdlbits test_grhsim_partition_firrtl

test_grhsim_partition_passes: build_grhsim_partition
	@set -o pipefail; TMPDIR="$(abspath $(GRHSIM_PARTITION_WORK))/tmp" CCACHE_DIR="$(abspath $(GRHSIM_PARTITION_WORK))/ccache" \
		ctest --test-dir "$(WOLVRIX_BUILD_DIR)" --output-on-failure --no-tests=error -R '^grhsim-(guide|partition)-' \
		2>&1 | tee "$(GRHSIM_PARTITION_WORK)/test-grhsim-partition-passes.log"

test_grhsim_partition_determinism: build_grhsim_partition
	@set -o pipefail; $(GRHSIM_RUN_PARTITION) determinism --output "$(GRHSIM_PARTITION_WORK)/partition-determinism" --top top_module \
		--inputs "$(GRHSIM_HDLBITS_DUTS)/dut_118.v" "$(GRHSIM_HDLBITS_DUTS)/dut_026.v" "$(GRHSIM_FEEDBACK_FIXTURE)" \
		2>&1 | tee "$(GRHSIM_PARTITION_WORK)/test-grhsim-partition-determinism.log"

test_grhsim_partition_hdlbits: build_grhsim_partition
	@set -o pipefail; $(GRHSIM_RUN_PARTITION) suite --dut-dir "$(GRHSIM_HDLBITS_DUTS)" --top top_module \
		--oracle "$(GRHSIM_PARTITION_ORACLE)" --output "$(GRHSIM_PARTITION_WORK)/partition-hdlbits" \
		2>&1 | tee "$(GRHSIM_PARTITION_WORK)/test-grhsim-partition-hdlbits.log"

test_grhsim_partition_firrtl: build_grhsim_partition
	@set -o pipefail; $(GRHSIM_RUN_PARTITION) suite --inputs $(foreach file,$(GRHSIM_FIRRTL_FIXTURES),"$(file)") \
		--oracle "$(GRHSIM_PARTITION_ORACLE)" --output "$(GRHSIM_PARTITION_WORK)/partition-firrtl" \
		2>&1 | tee "$(GRHSIM_PARTITION_WORK)/test-grhsim-partition-firrtl.log"

GRHSIM_OWNERSHIP_LEFT ?=
GRHSIM_OWNERSHIP_RIGHT ?=
GRHSIM_OWNERSHIP_EXAMPLES ?= 5

.PHONY: compare_grhsim_semantic_ownership test_grhsim_semantic_ownership_compare
compare_grhsim_semantic_ownership:
	@test -n "$(GRHSIM_OWNERSHIP_LEFT)" && test -n "$(GRHSIM_OWNERSHIP_RIGHT)" \
		|| { printf '%s\n' 'Set GRHSIM_OWNERSHIP_LEFT and GRHSIM_OWNERSHIP_RIGHT to ownership sidecars.' >&2; exit 2; }
	@PYTHONDONTWRITEBYTECODE=1 $(PYTHON) "$(REPO_ROOT)/scripts/grhsim/compare_semantic_ownership.py" \
		--examples "$(GRHSIM_OWNERSHIP_EXAMPLES)" -- "$(GRHSIM_OWNERSHIP_LEFT)" "$(GRHSIM_OWNERSHIP_RIGHT)"

test_grhsim_semantic_ownership_compare:
	@mkdir -p "$(GRHSIM_PARTITION_WORK)/tmp"
	@set -o pipefail; TMPDIR="$(abspath $(GRHSIM_PARTITION_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1 \
		$(PYTHON) -m unittest discover -s "$(REPO_ROOT)/scripts/grhsim" -p 'test_compare_semantic_ownership.py' -v \
		2>&1 | tee "$(GRHSIM_PARTITION_WORK)/test-grhsim-semantic-ownership-compare.log"

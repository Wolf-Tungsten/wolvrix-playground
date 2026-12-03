F50_SCRIPTS := $(abspath $(dir $(lastword $(MAKEFILE_LIST))))
include $(F50_SCRIPTS)/../f49/Makefile
.DEFAULT_GOAL := census

F50_WORK ?= $(ROOT)/ptmp/firrtl-ingest/F50
F50_CENSUS := $(F50_WORK)/census
F50_BASELINE ?= $(F49_WORK)/builds/R00/complete
F50_GSIM_STATS ?= $(GSIM_BUILD)/gsim-compile/model/SimTop_supernode_stats.json
F50_PREPARTITION ?= $(F50_WORK)/reference/pre_partition.json
F50_CANDIDATE_PACKAGE ?= $(F50_WORK)/compiler/compiler-package
F50_ABSORB_STATE_READS ?= 1
F50_PARTITION_EMIT ?= 1
F50_PARTITION_WORK ?= $(F50_CENSUS)/absorb-state-reads-$(F50_ABSORB_STATE_READS)
F50_BLOCKED := $(F50_PARTITION_WORK)/blocked-entries
F50_INSTRUMENTED := $(F50_CENSUS)/instrumented
F50_CENSUS_TOOL := $(F49_PYTHON) "$(F50_SCRIPTS)/census.py"
F50_CALL_TOOL := $(F49_PYTHON) "$(F50_SCRIPTS)/call_census.py"

.PHONY: census census-static census-calls census-summarize-calls census-partition census-partition-stats census-blocked pre-partition
census: census-static census-calls

census-static:
	@mkdir -p "$(F50_CENSUS)"
	@$(F50_CENSUS_TOOL) --graph "$(F49_FROZEN)/xiangshan_grhsim.json" \
	    --model "$(F50_BASELINE)/model" --gsim "$(F50_GSIM_STATS)" \
	    --output "$(F50_CENSUS)"

# The frozen complete checkpoint is already Commit-partitioned. Regenerate
# the earlier boundary from the frozen FIRRTL inputs.
pre-partition:
	@test -s "$(F50_CANDIDATE_PACKAGE)/wolvrix/_wolvrix.so"
	@mkdir -p "$(F50_WORK)/reference/tmp"
	+@env TMPDIR="$(F50_WORK)/reference/tmp" PYTHONPATH="$(F50_CANDIDATE_PACKAGE)" \
	    $(MAKE) --no-print-directory -C "$(ROOT)" xs_firrtl_grhsim \
	    PYTHON="$(PYTHON)" SKIP_PY_INSTALL=1 \
	    XS_FIRRTL_BUILD="$(F50_WORK)/reference" XS_LOG_DIR="$(F50_WORK)/reference" RUN_ID=f50-pre-partition \
	    XS_FIRRTL_STAGE_LOG="$(F50_WORK)/reference/stages.jsonl" \
	    XS_FIRRTL_SOURCES_MANIFEST="$(F49_SOURCES)" XS_FIRRTL_SIMULATION_MODEL=event \
	    XS_FIRRTL_FLATTEN_THREADS="$(JOBS)" XS_FIRRTL_GENERATION_TIMEOUT=30m \
	    XS_GRHSIM_MAX_SUPERNODE_NODES=64 XS_GRHSIM_MERGE_WHEN_SIZE=5 \
	    XS_GRHSIM_ROUNDTRIP_VERIFY=0 XS_GRHSIM_INSPECTION_ARTIFACTS=0 \
	    XS_GRHSIM_STORE_GRH_CHECKPOINTS=0 XS_GRHSIM_DUMP_PRE_PARTITION_JSON="$(F50_PREPARTITION)" \
	    GRHSIM_CPP_DISABLE=inline-supernodes > "$(F50_WORK)/reference/generation.make.log" 2>&1

census-partition:
	@test -s "$(F50_PREPARTITION)"
	@test -s "$(F50_CANDIDATE_PACKAGE)/wolvrix/_wolvrix.so"
	@mkdir -p "$(F50_PARTITION_WORK)/tmp"
	@env TMPDIR="$(F50_PARTITION_WORK)/tmp" PYTHONPATH="$(F50_CANDIDATE_PACKAGE):$(ROOT)/scripts" \
	    "$(PYTHON)" "$(F50_SCRIPTS)/partition_census.py" --checkpoint "$(F50_PREPARTITION)" \
	    --output "$(F50_PARTITION_WORK)" --absorb-state-reads "$(F50_ABSORB_STATE_READS)" \
	    $(if $(filter 1,$(F50_PARTITION_EMIT)),--emit,) > "$(F50_PARTITION_WORK)/partition.log" 2>&1
	+@$(MAKE) --no-print-directory -f "$(F50_SCRIPTS)/Makefile" census-partition-stats

census-partition-stats:
	@$(F50_CENSUS_TOOL) --graph "$(F50_PARTITION_WORK)/nba-partitioned.json" \
	    --model "$(F50_PARTITION_WORK)/model" --gsim "$(F50_GSIM_STATS)" \
	    --output "$(F50_PARTITION_WORK)" --nba \
	    $(if $(wildcard $(F50_PARTITION_WORK)/activity-partitioned.json),--activity-graph "$(F50_PARTITION_WORK)/activity-partitioned.json",)

$(F50_INSTRUMENTED)/prepared: $(F50_SCRIPTS)/call_census.py $(F50_BASELINE)/model/generation-identity.json
	@mkdir -p "$(F50_INSTRUMENTED)/tmp"
	@$(F50_CALL_TOOL) prepare "$(F50_BASELINE)/model" "$(F50_INSTRUMENTED)/model" \
	    "$(F50_CENSUS)/call-sites.tsv" > "$(F50_CENSUS)/instrumentation.log" 2>&1
	@touch "$@"

$(F50_INSTRUMENTED)/emu/grhsim-compile/emu: $(F50_INSTRUMENTED)/prepared
	+@$(MAKE) --no-print-directory -f "$(F49_SCRIPTS)/Makefile" complete-compile \
	    F49_COMPLETE_BUILD="$(F50_INSTRUMENTED)" F49_COMPLETE_LOG="$(F50_CENSUS)"

census-calls: $(F50_INSTRUMENTED)/emu/grhsim-compile/emu
	+@env TMPDIR="$(F50_INSTRUMENTED)/tmp" flock "$(LOCK)" $(F49_RUN) $(F49_COMMON_RUN) \
	    XS_FIRRTL_BUILD="$(F50_INSTRUMENTED)" XS_LOG_DIR="$(F50_CENSUS)" RUN_ID=f50-census XS_COMMIT_TRACE=1 \
	    XS_EMU_PREFIX="timeout --signal=KILL 420s taskset -c $(CPU) env EMU_RUNTIME_PROFILE=1 F50_CENSUS_DIR=$(F50_CENSUS)" \
	    > "$(F50_CENSUS)/run.make.log" 2>&1
	@$(F49_PYTHON) "$(F49_SCRIPTS)/models.py" verify-complete \
	    "$(F50_CENSUS)/xs_grhsim_f50-census.log" "$(F49_REFERENCE)" "$(F50_CENSUS)/correctness.json"
	+@$(MAKE) --no-print-directory -f "$(F50_SCRIPTS)/Makefile" census-summarize-calls

census-summarize-calls:
	@test -s "$(F50_CENSUS)/legacy-supernode-operations.json" || \
	    $(MAKE) --no-print-directory -f "$(F50_SCRIPTS)/Makefile" census-static
	@$(F50_CALL_TOOL) summarize "$(F50_CENSUS)"

$(F50_BLOCKED)/prepared: $(F50_SCRIPTS)/call_census.py $(F50_PARTITION_WORK)/model/manifest.json
	@mkdir -p "$(F50_BLOCKED)/tmp"
	@$(F50_CALL_TOOL) prepare-blocked "$(F50_PARTITION_WORK)/model" "$(F50_BLOCKED)/model" \
	    > "$(F50_BLOCKED)/instrumentation.log" 2>&1
	@touch "$@"

$(F50_BLOCKED)/emu/grhsim-compile/emu: $(F50_BLOCKED)/prepared
	+@$(MAKE) --no-print-directory -f "$(F49_SCRIPTS)/Makefile" complete-compile \
	    F49_COMPLETE_BUILD="$(F50_BLOCKED)" F49_COMPLETE_LOG="$(F50_BLOCKED)"

census-blocked: $(F50_BLOCKED)/emu/grhsim-compile/emu
	+@env TMPDIR="$(F50_BLOCKED)/tmp" flock "$(LOCK)" $(F49_RUN) $(F49_COMMON_RUN) \
	    XS_FIRRTL_BUILD="$(F50_BLOCKED)" XS_LOG_DIR="$(F50_BLOCKED)" RUN_ID=f50-gates XS_COMMIT_TRACE=1 \
	    XS_EMU_PREFIX="timeout --signal=KILL 420s taskset -c $(CPU) env EMU_RUNTIME_PROFILE=1 F50_CENSUS_DIR=$(F50_BLOCKED)" \
	    > "$(F50_BLOCKED)/run.make.log" 2>&1
	@$(F49_PYTHON) "$(F49_SCRIPTS)/models.py" verify-complete \
	    "$(F50_BLOCKED)/xs_grhsim_f50-gates.log" "$(F49_REFERENCE)" "$(F50_BLOCKED)/correctness.json"
	@cat "$(F50_BLOCKED)/blocked-entries.tsv"

F50_SINGLE_CLOCK_BEFORE ?= $(F50_WORK)/single-clock-f49-baseline/single-clock/model
F50_SINGLE_CLOCK_AFTER ?= $(F50_WORK)/single-clock-candidate/single-clock/model
F50_SINGLE_CLOCK_COMPARISON ?= $(F50_WORK)/single-clock-sources.json

.PHONY: single-clock-sources
single-clock-sources:
	@$(F49_PYTHON) "$(F49_SCRIPTS)/models.py" compare-sources \
	    "$(F50_SINGLE_CLOCK_BEFORE)" "$(F50_SINGLE_CLOCK_AFTER)" "$(F50_SINGLE_CLOCK_COMPARISON)"
	@jq -e '.identical and .files_compared > 0' "$(F50_SINGLE_CLOCK_COMPARISON)"

F50_COMPLETE ?= $(F50_WORK)/complete
F50_ROUND ?= F50
F50_STAGE ?= A

.PHONY: f50-performance-gate
f50-performance-gate:
	@test -s "$(F50_COMPLETE)/model/manifest.json"
	@test -s "$(F50_SINGLE_CLOCK_BEFORE)/manifest.json"
	@test -s "$(F50_SINGLE_CLOCK_AFTER)/manifest.json"
	+@$(MAKE) --no-print-directory -f "$(F49_SCRIPTS)/Makefile" round \
	    ROUND="$(F50_ROUND)" STAGE="$(F50_STAGE)" DRIVER=complete \
	    F49_PREPARED_F50_COMPLETE="$(F50_COMPLETE)" \
	    F49_PREPARED_F50_SINGLE_CLOCK_BEFORE="$(dir $(F50_SINGLE_CLOCK_BEFORE))" \
	    F49_PREPARED_F50_SINGLE_CLOCK_AFTER="$(dir $(F50_SINGLE_CLOCK_AFTER))"

F50_CLEANUP_WORK ?= $(F50_WORK)/cleanup-sources
F50_CLEANUP_CHECKPOINT ?= $(F50_PARTITION_WORK)/nba-partitioned.json
F50_CLEANUP_BEFORE_PACKAGE ?= $(F50_CANDIDATE_PACKAGE)
F50_CLEANUP_AFTER_PACKAGE ?= $(F50_WORK)/cleanup-compiler/compiler-package

.PHONY: cleanup-before cleanup-after cleanup-sources
cleanup-before: F50_CLEANUP_PACKAGE = $(F50_CLEANUP_BEFORE_PACKAGE)
cleanup-after: F50_CLEANUP_PACKAGE = $(F50_CLEANUP_AFTER_PACKAGE)
cleanup-before cleanup-after:
	@test -s "$(F50_CLEANUP_CHECKPOINT)"
	@test -s "$(F50_CLEANUP_PACKAGE)/wolvrix/_wolvrix.so"
	@mkdir -p "$(F50_CLEANUP_WORK)/$@/tmp"
	+@env TMPDIR="$(F50_CLEANUP_WORK)/$@/tmp" PYTHONPATH="$(F50_CLEANUP_PACKAGE)" \
	    $(MAKE) --no-print-directory -C "$(ROOT)" reemit_grhsim PYTHON="$(PYTHON)" SKIP_PY_INSTALL=1 \
	    GRHSIM_REEMIT_MODEL="$(F50_CLEANUP_CHECKPOINT)" GRHSIM_REEMIT_FLOW="$(F50_CLEANUP_WORK)/$@" \
	    GRHSIM_CPP_DISABLE=inline-supernodes $(TUNING_LIMITS) \
	    > "$(F50_CLEANUP_WORK)/$@/reemit.log" 2>&1

cleanup-sources:
	@$(F49_PYTHON) "$(F49_SCRIPTS)/models.py" compare-sources \
	    "$(F50_CLEANUP_WORK)/cleanup-before/model" "$(F50_CLEANUP_WORK)/cleanup-after/model" \
	    "$(F50_CLEANUP_WORK)/comparison.json"
	@jq -e '.identical and .files_compared > 0' "$(F50_CLEANUP_WORK)/comparison.json"

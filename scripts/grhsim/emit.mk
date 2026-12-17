GRHSIM_EMIT_WORK ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F54/rounds/R03
GRHSIM_EMIT_OUTPUT ?= $(GRHSIM_EMIT_WORK)/design
GRHSIM_TEST_CXX ?= clang++
GRHSIM_TEST_CXXFLAGS ?= -std=c++20 -O2 -Wno-psabi
GRHSIM_TEST_CASE_JOBS ?= 8
GRHSIM_TEST_COMPILE_JOBS ?= 1
GRHSIM_EMIT_COMPILE ?= 1
GRHSIM_EMIT_FROM_SIMPLIFY ?= 0
GRHSIM_EMIT_FROM_PARTITION ?= 0
GRHSIM_PIPELINE_STORE_CHECKPOINTS ?= 1
GRHSIM_FLAT_PROBE ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F50/complete/xiangshan_flat_grh.json
GRHSIM_MEDIUM_CASE := XsReal044SramSramtemplateLarge
GRHSIM_MEDIUM_INPUT ?= $(REPO_ROOT)/testcase/xs-components/build/no0193_runtime_profile_real100_4m_20260613/$(GRHSIM_MEDIUM_CASE)/chisel-sv/$(GRHSIM_MEDIUM_CASE).sv
GRHSIM_MEDIUM_ROUTE ?= event-staged
GRHSIM_MEDIUM_BUILD ?= $(WOLVRIX_BUILD_DIR)
GRHSIM_EMIT_MAX_FUNCTION_OPS ?= 64
GRHSIM_PARTITION_SEGMENT_MAX_OPS ?=
GRHSIM_EMIT_MAX_TU_FUNCTIONS ?= 32
GRHSIM_EMIT_GSIM_BYTE_NODE_BUDGET ?= 32768
GRHSIM_EMIT_GSIM_BYTE_BATCH_BUDGET ?= 65536
GRHSIM_EVENT_MAX_EVAL_ROUNDS ?= 256
GRHSIM_PARTITION_DISPATCH ?=
GRHSIM_EVENT_DYNAMIC_COUNTS ?= 0
GRHSIM_EVENT_SAMPLE ?= 0
GRHSIM_ACTIVITY_WORD_DIRECT_DISPATCH ?= 0
export GRHSIM_EVENT_SAMPLE GRHSIM_ACTIVITY_WORD_DIRECT_DISPATCH
GRHSIM_PARTITION_ACTIVITY_DRIVEN_OUTPUTS ?=
GRHSIM_EVENT_ROUND_CONTINUATION ?=
GRHSIM_PARTITION_INLINE_LIMITS ?=
GRHSIM_PARTITION_ACTIVITY_WORD_REGISTERS ?=
GRHSIM_EVENT_ELIDE_PERF_COUNTERS ?=
GRHSIM_PARTITION_SEGMENT_LARGE_SUPERNODES ?=
GRHSIM_TRACE_CASES ?= event pending
GRHSIM_TRACE_CAPACITIES ?= 1 35
GRHSIM_FROZEN_EVENT_BASELINE ?=
GRHSIM_RULES_CHECK ?= 1
GRHSIM_EMIT_SKIP_BUILD ?= 0
GRHSIM_EMIT_BUILD_DEP = $(if $(filter 1,$(GRHSIM_EMIT_SKIP_BUILD)),,build_grhsim_emit_tools)
GRHSIM_EVENT_ENTRY_DISPATCH = $(if $(strip $(GRHSIM_PARTITION_DISPATCH)),--event-staged-dispatch "$(GRHSIM_PARTITION_DISPATCH)") \
	$(if $(filter gsim-byte,$(GRHSIM_PARTITION_DISPATCH)),--event-staged-gsim-byte-node-budget "$(GRHSIM_EMIT_GSIM_BYTE_NODE_BUDGET)" \
		--event-staged-gsim-byte-batch-budget "$(GRHSIM_EMIT_GSIM_BYTE_BATCH_BUDGET)")
GRHSIM_GENERATION_SWITCHES = \
	$(if $(strip $(GRHSIM_PARTITION_INLINE_LIMITS)),--$(1)inline-limits "$(GRHSIM_PARTITION_INLINE_LIMITS)") \
	$(if $(strip $(GRHSIM_PARTITION_ACTIVITY_WORD_REGISTERS)),--$(1)activity-word-registers "$(GRHSIM_PARTITION_ACTIVITY_WORD_REGISTERS)") \
	$(if $(strip $(GRHSIM_EVENT_ELIDE_PERF_COUNTERS)),--$(1)elide-perf-counters "$(GRHSIM_EVENT_ELIDE_PERF_COUNTERS)") \
	$(if $(strip $(GRHSIM_PARTITION_SEGMENT_LARGE_SUPERNODES)),--$(1)segment-large-supernodes "$(GRHSIM_PARTITION_SEGMENT_LARGE_SUPERNODES)") \
	$(if $(strip $(GRHSIM_PARTITION_SEGMENT_MAX_OPS)),--$(1)segment-max-ops "$(GRHSIM_PARTITION_SEGMENT_MAX_OPS)")

GRHSIM_RUN_EMIT = TMPDIR="$(abspath $(GRHSIM_EMIT_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1 \
	PYTHONPATH="$(abspath $(WOLVRIX_BUILD_DIR))/python:$(REPO_ROOT)/scripts" $(PYTHON) -S "$(REPO_ROOT)/scripts/grhsim/emit.py" \
	--threads "$(GRHSIM_PIPELINE_THREADS)" --capacity "$(GRHSIM_EVENT_PARTITION_CAPACITY)" \
	--max-function-ops "$(GRHSIM_EMIT_MAX_FUNCTION_OPS)" --max-tu-functions "$(GRHSIM_EMIT_MAX_TU_FUNCTIONS)" \
	--gsim-byte-node-budget "$(GRHSIM_EMIT_GSIM_BYTE_NODE_BUDGET)" \
	--gsim-byte-batch-budget "$(GRHSIM_EMIT_GSIM_BYTE_BATCH_BUDGET)" \
	$(if $(strip $(GRHSIM_PARTITION_DISPATCH)),--dispatch "$(GRHSIM_PARTITION_DISPATCH)") \
	$(if $(strip $(GRHSIM_EVENT_ROUND_CONTINUATION)),--round-continuation "$(GRHSIM_EVENT_ROUND_CONTINUATION)") \
	$(if $(filter 1,$(GRHSIM_EVENT_DYNAMIC_COUNTS)),--dynamic-counts) \
	$(if $(strip $(GRHSIM_PARTITION_ACTIVITY_DRIVEN_OUTPUTS)),--activity-driven-outputs "$(GRHSIM_PARTITION_ACTIVITY_DRIVEN_OUTPUTS)") \
	$(call GRHSIM_PARTITION_SWITCHES) \
	$(call GRHSIM_GENERATION_SWITCHES) \
	--max-eval-rounds "$(GRHSIM_EVENT_MAX_EVAL_ROUNDS)" --cxx "$(GRHSIM_TEST_CXX)" --cxxflags="$(GRHSIM_TEST_CXXFLAGS)" \
	--compile-jobs "$(GRHSIM_TEST_COMPILE_JOBS)"
GRHSIM_EVENT_ENTRY_PYTHON = TMPDIR="$(abspath $(GRHSIM_EMIT_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1 \
	PYTHONPATH="$(abspath $(WOLVRIX_BUILD_DIR))/python" $(PYTHON) -S
GRHSIM_EMIT_SEMANTIC_OWNERSHIP_OUTPUT ?=
GRHSIM_EVENT_ENTRY_FLAGS = --simulation-model event-staged --flatten-threads "$(GRHSIM_PIPELINE_THREADS)" \
	$(if $(strip $(GRHSIM_EVENT_PARTITION_CAPACITY)),--max-supernode-nodes "$(GRHSIM_EVENT_PARTITION_CAPACITY)") \
	--event-staged-max-function-ops "$(GRHSIM_EMIT_MAX_FUNCTION_OPS)" --event-staged-max-tu-functions "$(GRHSIM_EMIT_MAX_TU_FUNCTIONS)" \
	$(call GRHSIM_PARTITION_SWITCHES,event-staged-) \
	$(if $(strip $(GRHSIM_EMIT_SEMANTIC_OWNERSHIP_OUTPUT)),--event-staged-semantic-ownership-output "$(GRHSIM_EMIT_SEMANTIC_OWNERSHIP_OUTPUT)") \
	$(GRHSIM_EVENT_ENTRY_DISPATCH) \
	$(if $(strip $(GRHSIM_EVENT_ROUND_CONTINUATION)),--event-staged-round-continuation "$(GRHSIM_EVENT_ROUND_CONTINUATION)") \
	$(call GRHSIM_GENERATION_SWITCHES,event-staged-) \
	$(if $(strip $(GRHSIM_PARTITION_ACTIVITY_DRIVEN_OUTPUTS)),--event-staged-activity-driven-outputs "$(GRHSIM_PARTITION_ACTIVITY_DRIVEN_OUTPUTS)") \
	$(if $(filter 1,$(GRHSIM_EVENT_DYNAMIC_COUNTS)),--event-staged-dynamic-counts)

.PHONY: build_grhsim_emit_tools run_grhsim_emit run_grhsim_emit_hdlbits run_all_grhsim_emit_hdlbits
.PHONY: run_grhsim_legacy_event_hdlbits compare_grhsim_emit_hdlbits run_grhsim_emit_traces run_grhsim_legacy_event_traces test_grhsim_all
.PHONY: _grhsim_use_frozen_legacy_event_baseline check_grhsim_rules
.PHONY: test_grhsim_emit_entry
.PHONY: probe_grhsim_xiangshan_flat
.PHONY: run_grhsim_medium _grhsim_medium_driver
.PHONY: test_grhsim_termination _grhsim_termination_driver
.PHONY: test_grhsim_memory _grhsim_memory_driver
.PHONY: _grhsim_emit_hdlbits_driver _grhsim_emit_hdlbits_run _grhsim_emit_work
.PHONY: probe_grhsim_bitint

probe_grhsim_bitint:
	@$(GRHSIM_TEST_CXX) --version
	@$(GRHSIM_TEST_CXX) $(GRHSIM_TEST_CXXFLAGS) -dM -E -x c++ /dev/null | rg '__BITINT_MAXWIDTH__'

_grhsim_emit_work:
	@mkdir -p "$(GRHSIM_EMIT_WORK)/tmp" "$(GRHSIM_EMIT_WORK)/ccache"

build_grhsim_emit_tools: _grhsim_emit_work
	@set -o pipefail; TMPDIR="$(abspath $(GRHSIM_EMIT_WORK))/tmp" CCACHE_DIR="$(abspath $(GRHSIM_EMIT_WORK))/ccache" \
		CMAKE_BUILD_PARALLEL_LEVEL="$(GRHSIM_BUILD_JOBS)" $(MAKE) --no-print-directory build \
		WOLVRIX_CMAKE_ARGS='$(WOLVRIX_CMAKE_ARGS) -DSKBUILD_PLATLIB_DIR=.' \
		WOLVRIX_BUILD_TARGETS='wolvrix_python' 2>&1 | tee "$(GRHSIM_EMIT_WORK)/build-grhsim-emit.log"

run_grhsim_emit: _grhsim_emit_work $(GRHSIM_EMIT_BUILD_DEP)
	@test -n "$(GRHSIM_PIPELINE_INPUT)" || { echo 'Set GRHSIM_PIPELINE_INPUT to a SystemVerilog, FIRRTL, or flattened GRH JSON file.'; exit 2; }
	@mkdir -p "$(GRHSIM_EMIT_OUTPUT)"
	@set -o pipefail; $(GRHSIM_RUN_EMIT) run --input "$(GRHSIM_PIPELINE_INPUT)" --output "$(GRHSIM_EMIT_OUTPUT)" \
		$(if $(GRHSIM_PIPELINE_TOP),--top "$(GRHSIM_PIPELINE_TOP)") $(if $(filter 0,$(GRHSIM_EMIT_COMPILE)),--generate-only) \
		$(if $(filter 1,$(GRHSIM_EMIT_FROM_SIMPLIFY)),--from-simplify) \
		$(if $(filter 1,$(GRHSIM_EMIT_FROM_PARTITION)),--from-partition) \
		$(if $(strip $(GRHSIM_EMIT_SEMANTIC_OWNERSHIP_OUTPUT)),--semantic-ownership-output "$(GRHSIM_EMIT_SEMANTIC_OWNERSHIP_OUTPUT)") \
		$(if $(filter 0,$(GRHSIM_PIPELINE_STORE_CHECKPOINTS)),--no-checkpoints) \
		2>&1 | tee "$(GRHSIM_EMIT_OUTPUT)/run.log"

probe_grhsim_xiangshan_flat: _grhsim_emit_work $(GRHSIM_EMIT_BUILD_DEP)
	@mkdir -p "$(GRHSIM_EMIT_WORK)/xiangshan-scale"
	@set -o pipefail; deadline=$$(($$(cat "$(GRHSIM_EMIT_WORK)/start.epoch") + 6900)); \
		seconds=$$((deadline - $$(date +%s))); \
		if ((seconds <= 0)); then echo 'Scale probe deadline reached'; exit 124; fi; \
		ulimit -v 146800640; \
		/usr/bin/time -v timeout --kill-after=5s "$${seconds}s" env $(GRHSIM_RUN_EMIT) \
			run --input "$(GRHSIM_FLAT_PROBE)" --top SimTop --generate-only --no-checkpoints \
			--output "$(GRHSIM_EMIT_WORK)/xiangshan-scale" \
			2>&1 | tee "$(GRHSIM_EMIT_WORK)/xiangshan-scale/run.log"

run_grhsim_medium: _grhsim_emit_work $(GRHSIM_EMIT_BUILD_DEP)
	@test -f "$(GRHSIM_MEDIUM_INPUT)" || { echo 'Set GRHSIM_MEDIUM_INPUT to the generated SRAM component SystemVerilog.'; exit 2; }
	@mkdir -p "$(GRHSIM_EMIT_WORK)/medium"
	@set -o pipefail; TMPDIR="$(abspath $(GRHSIM_EMIT_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1 \
		PYTHONPATH="$(abspath $(GRHSIM_MEDIUM_BUILD))/python:$(REPO_ROOT)/scripts" \
		$(PYTHON) -S "$(REPO_ROOT)/scripts/grhsim/medium.py" --route "$(GRHSIM_MEDIUM_ROUTE)" \
		--source "$(GRHSIM_MEDIUM_INPUT)" --output "$(GRHSIM_EMIT_WORK)/medium/$(GRHSIM_MEDIUM_ROUTE)" \
		--threads "$(GRHSIM_PIPELINE_THREADS)" --capacity "$(GRHSIM_EVENT_PARTITION_CAPACITY)" --compile-jobs "$(GRHSIM_TEST_COMPILE_JOBS)" \
		--cxx "$(GRHSIM_TEST_CXX)" --cxxflags="$(GRHSIM_TEST_CXXFLAGS)" \
		2>&1 | tee "$(GRHSIM_EMIT_WORK)/medium/$(GRHSIM_MEDIUM_ROUTE).log"

_grhsim_medium_driver:
	$(GRHSIM_TEST_CXX) $(GRHSIM_TEST_CXXFLAGS) -I"$(GRHSIM_TEST_MODEL_DIR)" \
		"$(WOLVRIX_DIR)/tests/emit/data/grhsim-event/sram_component.cpp" "$(GRHSIM_TEST_MODEL_ARCHIVE)" -o "$(GRHSIM_TEST_DRIVER)"

GRHSIM_MEMORY_WORK ?= $(abspath $(GRHSIM_EMIT_WORK))/memory
GRHSIM_MEMORY_FIR := $(WOLVRIX_DIR)/tests/emit/data/grhsim-event/memory.fir

test_grhsim_memory: _grhsim_emit_work
	+$(if $(filter 1,$(GRHSIM_EMIT_SKIP_BUILD)),:,$(MAKE) --no-print-directory build_grhsim_emit_reference)
	@mkdir -p "$(GRHSIM_MEMORY_WORK)/event" "$(GRHSIM_MEMORY_WORK)/event-staged"
	@$(GRHSIM_EVENT_ENTRY_PYTHON) "$(REPO_ROOT)/scripts/xs_firrtl_inputs.py" --top top \
		--firrtl "$(GRHSIM_MEMORY_FIR)" --output "$(GRHSIM_MEMORY_WORK)/sources.json"
	@set -o pipefail; work="$(GRHSIM_MEMORY_WORK)/event"; input="$(GRHSIM_MEMORY_WORK)/sources.json"; \
		$(GRHSIM_EVENT_ENTRY_PYTHON) "$(REPO_ROOT)/scripts/wolvrix_xs_grhsim.py" \
		"$$input" top "$$work/flat.json" "$$work/final.json" "$$work/roundtrip.json" "$$input" \
		--sources-manifest "$$input" --simulation-model event --no-roundtrip-verify \
		--no-store-grh-checkpoints --no-inspection-artifacts --emit-cpp-dir "$$work/model" \
		2>&1 | tee "$$work/generation.log"
	+@set -o pipefail; $(MAKE) --no-print-directory -C "$(GRHSIM_MEMORY_WORK)/event/model" \
		CXX="$(GRHSIM_TEST_CXX)" CXXFLAGS="$(GRHSIM_TEST_CXXFLAGS)" \
		2>&1 | tee "$(GRHSIM_MEMORY_WORK)/event/compile.log"
	@set -o pipefail; $(GRHSIM_RUN_EMIT) run --input "$(GRHSIM_MEMORY_FIR)" --top top \
		--output "$(GRHSIM_MEMORY_WORK)/event-staged" 2>&1 | tee "$(GRHSIM_MEMORY_WORK)/event-staged/generation.log"
	@"$(GRHSIM_REFERENCE_EXECUTABLE)" compare "$(GRHSIM_MEMORY_WORK)/event-staged/partition/partition.json" \
		"$(GRHSIM_MEMORY_WORK)" r05-memory
	+$(MAKE) --no-print-directory _grhsim_memory_driver GRHSIM_CASE_DIR="$(GRHSIM_MEMORY_WORK)/event"
	+$(MAKE) --no-print-directory _grhsim_memory_driver GRHSIM_CASE_DIR="$(GRHSIM_MEMORY_WORK)/event-staged"
	@cd "$(GRHSIM_MEMORY_WORK)" && ./event/driver >event.trace && ./event-staged/driver >staged.trace
	@cd "$(GRHSIM_MEMORY_WORK)" && { status=0; diff -u expected.txt event.trace >partition-event.diff || status=1; \
		diff -u expected.txt staged.trace >partition-staged.diff || status=1; exit $$status; }

_grhsim_memory_driver:
	TMPDIR="$(abspath $(GRHSIM_EMIT_WORK))/tmp" $(GRHSIM_TEST_CXX) $(GRHSIM_TEST_CXXFLAGS) \
		-I"$(GRHSIM_CASE_DIR)/model" "$(WOLVRIX_DIR)/tests/emit/data/grhsim-event/memory_driver.cpp" \
		"$(GRHSIM_CASE_DIR)/model/libgrhsim_top.a" -o "$(GRHSIM_CASE_DIR)/driver"

GRHSIM_TERMINATION_WORK ?= $(abspath $(GRHSIM_EMIT_WORK))/termination
GRHSIM_TERMINATION_FIR := $(WOLVRIX_DIR)/tests/emit/data/grhsim-event/termination.fir

test_grhsim_termination: _grhsim_emit_work
	+$(if $(filter 1,$(GRHSIM_EMIT_SKIP_BUILD)),:,$(MAKE) --no-print-directory build_grhsim_emit_reference)
	@mkdir -p "$(GRHSIM_TERMINATION_WORK)/event" "$(GRHSIM_TERMINATION_WORK)/event-staged"
	@$(GRHSIM_EVENT_ENTRY_PYTHON) "$(REPO_ROOT)/scripts/xs_firrtl_inputs.py" --top top \
		--firrtl "$(GRHSIM_TERMINATION_FIR)" --output "$(GRHSIM_TERMINATION_WORK)/sources.json"
	@set -o pipefail; work="$(GRHSIM_TERMINATION_WORK)/event"; input="$(GRHSIM_TERMINATION_WORK)/sources.json"; \
		$(GRHSIM_EVENT_ENTRY_PYTHON) "$(REPO_ROOT)/scripts/wolvrix_xs_grhsim.py" \
		"$$input" top "$$work/flat.json" "$$work/final.json" "$$work/roundtrip.json" "$$input" \
		--sources-manifest "$$input" --simulation-model event --no-roundtrip-verify \
		--no-store-grh-checkpoints --no-inspection-artifacts --emit-cpp-dir "$$work/model" \
		2>&1 | tee "$$work/generation.log"
	+$(MAKE) --no-print-directory -C "$(GRHSIM_TERMINATION_WORK)/event/model" \
		CXX="$(GRHSIM_TEST_CXX)" CXXFLAGS="$(GRHSIM_TEST_CXXFLAGS)"
	@set -o pipefail; $(GRHSIM_RUN_EMIT) run --input "$(GRHSIM_TERMINATION_FIR)" --top top \
		--output "$(GRHSIM_TERMINATION_WORK)/event-staged" 2>&1 | tee "$(GRHSIM_TERMINATION_WORK)/event-staged/generation.log"
	@"$(GRHSIM_REFERENCE_EXECUTABLE)" compare "$(GRHSIM_TERMINATION_WORK)/event-staged/partition/partition.json" \
		"$(GRHSIM_TERMINATION_WORK)" r05-termination
	+$(MAKE) --no-print-directory _grhsim_termination_driver GRHSIM_CASE_DIR="$(GRHSIM_TERMINATION_WORK)/event"
	+$(MAKE) --no-print-directory _grhsim_termination_driver GRHSIM_CASE_DIR="$(GRHSIM_TERMINATION_WORK)/event-staged"
	@PYTHONPATH="$(abspath $(WOLVRIX_BUILD_DIR))/python:$(REPO_ROOT)/scripts" PYTHONDONTWRITEBYTECODE=1 \
		$(PYTHON) -S "$(REPO_ROOT)/scripts/grhsim/termination.py" "$(GRHSIM_TERMINATION_WORK)"

_grhsim_termination_driver:
	$(GRHSIM_TEST_CXX) $(GRHSIM_TEST_CXXFLAGS) -I"$(GRHSIM_CASE_DIR)/model" \
		"$(WOLVRIX_DIR)/tests/emit/data/grhsim-event/termination_driver.cpp" \
		"$(GRHSIM_CASE_DIR)/model/libgrhsim_top.a" -o "$(GRHSIM_CASE_DIR)/driver"

run_grhsim_emit_hdlbits: _grhsim_emit_work $(GRHSIM_EMIT_BUILD_DEP)
	@test -n "$(DUT)" || { echo 'Set DUT to the three-digit HDLBits test number.'; exit 2; }
	@$(GRHSIM_RUN_EMIT) hdlbits --model event-staged --output "$(GRHSIM_EMIT_WORK)/hdlbits-single" --duts "$(DUT)"

run_all_grhsim_emit_hdlbits: _grhsim_emit_work $(GRHSIM_EMIT_BUILD_DEP)
	@set -o pipefail; $(GRHSIM_RUN_EMIT) hdlbits --model event-staged --output "$(GRHSIM_EMIT_WORK)/hdlbits" \
		--duts $(HDLBITS_GRHSIM_DUTS) --case-jobs "$(GRHSIM_TEST_CASE_JOBS)" \
		2>&1 | tee "$(GRHSIM_EMIT_WORK)/hdlbits-event-staged.log"

run_grhsim_legacy_event_hdlbits: _grhsim_emit_work
	@set -o pipefail; $(GRHSIM_RUN_EMIT) hdlbits --model event --output "$(GRHSIM_EMIT_WORK)/hdlbits" \
		--duts $(HDLBITS_GRHSIM_DUTS) --case-jobs "$(GRHSIM_TEST_CASE_JOBS)" \
		2>&1 | tee "$(GRHSIM_EMIT_WORK)/hdlbits-event.log"

compare_grhsim_emit_hdlbits: _grhsim_emit_work
	@$(GRHSIM_RUN_EMIT) compare-hdlbits --output "$(GRHSIM_EMIT_WORK)/hdlbits"

run_grhsim_legacy_event_traces: _grhsim_emit_work
	@set -o pipefail; $(GRHSIM_RUN_EMIT) traces --model event --output "$(GRHSIM_EMIT_WORK)/traces" \
		--cases $(GRHSIM_TRACE_CASES) --capacities $(GRHSIM_TRACE_CAPACITIES) \
		2>&1 | tee "$(GRHSIM_EMIT_WORK)/traces-event.log"

_grhsim_use_frozen_legacy_event_baseline: _grhsim_emit_work
	@test -s "$(GRHSIM_FROZEN_EVENT_BASELINE)/hdlbits/event/summary.json"
	@test -s "$(GRHSIM_FROZEN_EVENT_BASELINE)/traces/event/summary.json"
	@mkdir -p "$(GRHSIM_EMIT_WORK)/hdlbits" "$(GRHSIM_EMIT_WORK)/traces"
	@for suite in hdlbits traces; do \
		source="$(abspath $(GRHSIM_FROZEN_EVENT_BASELINE))/$$suite/event"; \
		target="$(GRHSIM_EMIT_WORK)/$$suite/event"; \
		if [ -L "$$target" ] && [ "$$(readlink -- "$$target")" = "$$source" ]; then continue; fi; \
		ln -sT -- "$$source" "$$target" || exit; \
	done

run_grhsim_emit_traces: _grhsim_emit_work $(GRHSIM_EMIT_BUILD_DEP) $(if $(GRHSIM_FROZEN_EVENT_BASELINE),_grhsim_use_frozen_legacy_event_baseline,run_grhsim_legacy_event_traces)
	@set -o pipefail; $(GRHSIM_RUN_EMIT) traces --model event-staged --output "$(GRHSIM_EMIT_WORK)/traces" \
		--cases $(GRHSIM_TRACE_CASES) --capacities $(GRHSIM_TRACE_CAPACITIES) \
		2>&1 | tee "$(GRHSIM_EMIT_WORK)/traces-event-staged.log"

check_grhsim_rules:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -S "$(REPO_ROOT)/scripts/check_grhsim_rules.py"

test_grhsim_all: $(if $(filter 0,$(GRHSIM_RULES_CHECK)),,check_grhsim_rules)
	+@status=0; \
	$(MAKE) --no-print-directory test_grhsim_simplify GRHSIM_SIMPLIFY_WORK="$(GRHSIM_EMIT_WORK)/simplify-regression" || status=1; \
	$(MAKE) --no-print-directory test_grhsim_partition GRHSIM_PARTITION_WORK="$(GRHSIM_EMIT_WORK)/partition-regression" || status=1; \
	$(MAKE) --no-print-directory test_grhsim_emit_reference_suite || status=1; \
	$(MAKE) --no-print-directory test_grhsim_emit_entry || status=1; \
	$(MAKE) --no-print-directory test_grhsim_emit_runtime || status=1; \
	$(MAKE) --no-print-directory -k $(if $(GRHSIM_FROZEN_EVENT_BASELINE),_grhsim_use_frozen_legacy_event_baseline,run_grhsim_legacy_event_hdlbits) run_all_grhsim_emit_hdlbits || status=1; \
	$(MAKE) --no-print-directory compare_grhsim_emit_hdlbits || status=1; \
	$(MAKE) --no-print-directory run_grhsim_emit_traces || status=1; \
	exit $$status

test_grhsim_emit_entry: _grhsim_emit_work $(GRHSIM_EMIT_BUILD_DEP)
	@mkdir -p "$(GRHSIM_EMIT_WORK)/entry/firrtl" "$(GRHSIM_EMIT_WORK)/entry/resume" "$(GRHSIM_EMIT_WORK)/entry/no-checkpoints"
	@printf '%s\n' "$(GRHSIM_HDLBITS_DUTS)/dut_001.v" >"$(GRHSIM_EMIT_WORK)/entry/sources.f"
	@printf '' >"$(GRHSIM_EMIT_WORK)/entry/read-args.txt"
	@set -o pipefail; $(GRHSIM_EVENT_ENTRY_PYTHON) "$(REPO_ROOT)/scripts/wolvrix_xs_grhsim.py" \
		"$(GRHSIM_EMIT_WORK)/entry/sources.f" top_module "$(GRHSIM_EMIT_WORK)/entry/flat.json" \
		"$(GRHSIM_EMIT_WORK)/entry/final.json" "$(GRHSIM_EMIT_WORK)/entry/roundtrip.json" \
		"$(GRHSIM_EMIT_WORK)/entry/read-args.txt" $(GRHSIM_EVENT_ENTRY_FLAGS) --roundtrip-verify \
		--emit-cpp-dir "$(GRHSIM_EMIT_WORK)/entry/model" \
		2>&1 | tee "$(GRHSIM_EMIT_WORK)/entry/run.log"
	@$(GRHSIM_EVENT_ENTRY_PYTHON) "$(REPO_ROOT)/scripts/xs_firrtl_inputs.py" --top top \
		--firrtl "$(firstword $(GRHSIM_FIRRTL_FIXTURES))" --output "$(GRHSIM_EMIT_WORK)/entry/firrtl/sources.json"
	@set -o pipefail; work="$(GRHSIM_EMIT_WORK)/entry/firrtl"; \
		$(GRHSIM_EVENT_ENTRY_PYTHON) "$(REPO_ROOT)/scripts/wolvrix_xs_grhsim.py" "$$work/sources.json" top \
		"$$work/flat.json" "$$work/final.json" "$$work/roundtrip.json" "$$work/sources.json" \
		$(GRHSIM_EVENT_ENTRY_FLAGS) --sources-manifest "$$work/sources.json" --emit-cpp-dir "$$work/model" \
		2>&1 | tee "$$work/run.log"
	@set -o pipefail; work="$(GRHSIM_EMIT_WORK)/entry"; \
	$(GRHSIM_EVENT_ENTRY_PYTHON) "$(REPO_ROOT)/scripts/wolvrix_xs_grhsim.py" "$$work/sources.f" top_module \
		"$$work/flat.json" "$$work/resume/final.json" "$$work/resume/roundtrip.json" "$$work/read-args.txt" \
		$(GRHSIM_EVENT_ENTRY_FLAGS) --resume-from-flat-grh --emit-cpp-dir "$$work/resume/model" \
		2>&1 | tee "$$work/resume/run.log"
	@set -o pipefail; work="$(GRHSIM_EMIT_WORK)/entry"; out="$$work/no-checkpoints"; \
	$(GRHSIM_EVENT_ENTRY_PYTHON) "$(REPO_ROOT)/scripts/wolvrix_xs_grhsim.py" "$$work/sources.f" top_module \
		"$$out/flat.json" "$$out/final.json" "$$out/roundtrip.json" "$$work/read-args.txt" \
		$(GRHSIM_EVENT_ENTRY_FLAGS) --no-store-grh-checkpoints --emit-cpp-dir "$$out/model" \
		2>&1 | tee "$$out/run.log"
	@set -o pipefail; $(GRHSIM_RUN_EMIT) check-entry-frontend --output "$(GRHSIM_EMIT_WORK)/entry" \
		2>&1 | tee "$(GRHSIM_EMIT_WORK)/entry/frontend.log"

_grhsim_emit_hdlbits_driver:
	$(GRHSIM_TEST_CXX) $(GRHSIM_TEST_CXXFLAGS) -I"$(GRHSIM_TEST_MODEL_DIR)" -I"$(WOLVRIX_DIR)/external/libfst/src" \
		"$(HDLBITS_ROOT)/grhtb/grhtb_$(DUT).cpp" "$(GRHSIM_TEST_MODEL_ARCHIVE)" -lz -o "$(GRHSIM_TEST_DRIVER)"

_grhsim_emit_hdlbits_run:
	cd "$(dir $(GRHSIM_TEST_DRIVER))" && "$(GRHSIM_TEST_DRIVER)"

.PHONY: grhsim_read_sample
grhsim_read_sample:
	@test -n "$(GRHSIM_SAMPLE_OBJECTS)" && test -n "$(GRHSIM_SAMPLE_TRACE)" || \
	    { echo 'Set GRHSIM_SAMPLE_OBJECTS and GRHSIM_SAMPLE_TRACE.' >&2; exit 2; }
	@PYTHONDONTWRITEBYTECODE=1 "$(PYTHON)" -S "$(REPO_ROOT)/scripts/grhsim/read_sample.py" \
	    "$(GRHSIM_SAMPLE_OBJECTS)" "$(GRHSIM_SAMPLE_TRACE)" \
	    $(if $(strip $(GRHSIM_SAMPLE_READER_COUNTS)),--counts "$(GRHSIM_SAMPLE_READER_COUNTS)") \
	    $(if $(strip $(GRHSIM_SAMPLE_READER_SUMMARY)),--summary "$(GRHSIM_SAMPLE_READER_SUMMARY)")

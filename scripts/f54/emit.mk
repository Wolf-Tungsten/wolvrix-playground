F54_R03_WORK ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F54/rounds/R03
F54_STAGE3_OUTPUT ?= $(F54_R03_WORK)/design
F54_STAGE3_CXX ?= clang++
F54_STAGE3_CXXFLAGS ?= -std=c++20 -O2 -Wno-psabi
F54_STAGE3_CASE_JOBS ?= 8
F54_STAGE3_COMPILE_JOBS ?= 1
F54_STAGE3_COMPILE ?= 1
F54_STAGE3_FROM_STAGE2 ?= 0
F54_STAGE3_CHECKPOINTS ?= 1
F54_FLAT_PROBE ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F50/complete/xiangshan_flat_grh.json
F54_MEDIUM_CASE := XsReal044SramSramtemplateLarge
F54_MEDIUM_INPUT ?= $(REPO_ROOT)/testcase/xs-components/build/no0193_runtime_profile_real100_4m_20260613/$(F54_MEDIUM_CASE)/chisel-sv/$(F54_MEDIUM_CASE).sv
F54_MEDIUM_ROUTE ?= event-staged
F54_MEDIUM_BUILD ?= $(WOLVRIX_BUILD_DIR)
F54_MAX_FUNCTION_OPS ?= 64
F54_MAX_TU_FUNCTIONS ?= 32
F54_MAX_EVAL_ROUNDS ?= 256
F54_DISPATCH ?=
F54_DYNAMIC_COUNTS ?= 0
F54_ACTIVITY_DRIVEN_OUTPUTS ?=
F54_ROUND_CONTINUATION ?=
F54_INLINE_LIMITS ?=
F54_ACTIVITY_WORD_REGISTERS ?=
F54_ELIDE_PERF_COUNTERS ?=
F54_SEGMENT_LARGE_SUPERNODES ?=
F54_TRACE_CASES ?= event pending
F54_TRACE_CAPACITIES ?= 1 35
F54_FROZEN_EVENT_BASELINE ?=
GRHSIM_RULES_CHECK ?= 1
F54_STAGE3_SKIP_BUILD ?= 0
F54_STAGE3_BUILD_DEP = $(if $(filter 1,$(F54_STAGE3_SKIP_BUILD)),,build_f54_stage3)
F54_ENTRY_DISPATCH = $(if $(strip $(F54_DISPATCH)),--event-staged-dispatch "$(F54_DISPATCH)")
F54_GENERATION_SWITCHES = \
	$(if $(strip $(F54_INLINE_LIMITS)),--$(1)inline-limits "$(F54_INLINE_LIMITS)") \
	$(if $(strip $(F54_ACTIVITY_WORD_REGISTERS)),--$(1)activity-word-registers "$(F54_ACTIVITY_WORD_REGISTERS)") \
	$(if $(strip $(F54_ELIDE_PERF_COUNTERS)),--$(1)elide-perf-counters "$(F54_ELIDE_PERF_COUNTERS)") \
	$(if $(strip $(F54_SEGMENT_LARGE_SUPERNODES)),--$(1)segment-large-supernodes "$(F54_SEGMENT_LARGE_SUPERNODES)")

F54_RUN_STAGE3 = TMPDIR="$(abspath $(F54_R03_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1 \
	PYTHONPATH="$(abspath $(WOLVRIX_BUILD_DIR))/python:$(REPO_ROOT)/scripts" $(PYTHON) -S "$(REPO_ROOT)/scripts/f54/emit.py" \
	--threads "$(F54_THREADS)" --capacity "$(F54_CAPACITY)" \
	--max-function-ops "$(F54_MAX_FUNCTION_OPS)" --max-tu-functions "$(F54_MAX_TU_FUNCTIONS)" \
	$(if $(strip $(F54_DISPATCH)),--dispatch "$(F54_DISPATCH)") \
	$(if $(strip $(F54_ROUND_CONTINUATION)),--round-continuation "$(F54_ROUND_CONTINUATION)") \
	$(if $(filter 1,$(F54_DYNAMIC_COUNTS)),--dynamic-counts) \
	$(if $(strip $(F54_ACTIVITY_DRIVEN_OUTPUTS)),--activity-driven-outputs "$(F54_ACTIVITY_DRIVEN_OUTPUTS)") \
	$(call F54_PARTITION_SWITCHES) \
	$(call F54_GENERATION_SWITCHES) \
	--max-eval-rounds "$(F54_MAX_EVAL_ROUNDS)" --cxx "$(F54_STAGE3_CXX)" --cxxflags="$(F54_STAGE3_CXXFLAGS)" \
	--compile-jobs "$(F54_STAGE3_COMPILE_JOBS)"
F54_ENTRY_PYTHON = TMPDIR="$(abspath $(F54_R03_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1 \
	PYTHONPATH="$(abspath $(WOLVRIX_BUILD_DIR))/python" $(PYTHON) -S
F54_ENTRY_FLAGS = --simulation-model event-staged --flatten-threads "$(F54_THREADS)" \
	--event-staged-max-function-ops "$(F54_MAX_FUNCTION_OPS)" --event-staged-max-tu-functions "$(F54_MAX_TU_FUNCTIONS)" \
	$(call F54_PARTITION_SWITCHES,event-staged-) \
	$(F54_ENTRY_DISPATCH) \
	$(if $(strip $(F54_ROUND_CONTINUATION)),--event-staged-round-continuation "$(F54_ROUND_CONTINUATION)") \
	$(call F54_GENERATION_SWITCHES,event-staged-) \
	$(if $(strip $(F54_ACTIVITY_DRIVEN_OUTPUTS)),--event-staged-activity-driven-outputs "$(F54_ACTIVITY_DRIVEN_OUTPUTS)") \
	$(if $(filter 1,$(F54_DYNAMIC_COUNTS)),--event-staged-dynamic-counts)

.PHONY: build_f54_stage3 run_f54_stage3 run_f54_stage3_hdlbits run_all_f54_stage3_hdlbits
.PHONY: run_f54_event_hdlbits compare_f54_stage3_hdlbits run_f54_stage3_traces run_f54_event_traces test_f54_all
.PHONY: _f54_use_frozen_event_baseline check_grhsim_rules
.PHONY: test_f54_stage3_entry
.PHONY: probe_f54_xiangshan
.PHONY: run_f54_medium _f54_medium_driver
.PHONY: test_f54_termination _f54_termination_driver
.PHONY: test_f54_memory _f54_memory_driver
.PHONY: _f54_stage3_hdlbits_driver _f54_stage3_hdlbits_run _f54_stage3_work
.PHONY: probe_f54_bitint

probe_f54_bitint:
	@$(F54_STAGE3_CXX) --version
	@$(F54_STAGE3_CXX) $(F54_STAGE3_CXXFLAGS) -dM -E -x c++ /dev/null | rg '__BITINT_MAXWIDTH__'

_f54_stage3_work:
	@mkdir -p "$(F54_R03_WORK)/tmp" "$(F54_R03_WORK)/ccache"

build_f54_stage3: _f54_stage3_work
	@set -o pipefail; TMPDIR="$(abspath $(F54_R03_WORK))/tmp" CCACHE_DIR="$(abspath $(F54_R03_WORK))/ccache" \
		CMAKE_BUILD_PARALLEL_LEVEL="$(F54_BUILD_JOBS)" $(MAKE) --no-print-directory build \
		WOLVRIX_CMAKE_ARGS='$(WOLVRIX_CMAKE_ARGS) -DSKBUILD_PLATLIB_DIR=.' \
		WOLVRIX_BUILD_TARGETS='wolvrix_python' 2>&1 | tee "$(F54_R03_WORK)/build-f54-stage3.log"

run_f54_stage3: _f54_stage3_work $(F54_STAGE3_BUILD_DEP)
	@test -n "$(F54_INPUT)" || { echo 'Set F54_INPUT to a SystemVerilog, FIRRTL, or flattened GRH JSON file.'; exit 2; }
	@mkdir -p "$(F54_STAGE3_OUTPUT)"
	@set -o pipefail; $(F54_RUN_STAGE3) run --input "$(F54_INPUT)" --output "$(F54_STAGE3_OUTPUT)" \
		$(if $(F54_TOP),--top "$(F54_TOP)") $(if $(filter 0,$(F54_STAGE3_COMPILE)),--generate-only) \
		$(if $(filter 1,$(F54_STAGE3_FROM_STAGE2)),--from-stage2) \
		$(if $(filter 0,$(F54_STAGE3_CHECKPOINTS)),--no-checkpoints) \
		2>&1 | tee "$(F54_STAGE3_OUTPUT)/run.log"

probe_f54_xiangshan: _f54_stage3_work $(F54_STAGE3_BUILD_DEP)
	@mkdir -p "$(F54_R03_WORK)/xiangshan-scale"
	@set -o pipefail; deadline=$$(($$(cat "$(F54_R03_WORK)/start.epoch") + 6900)); \
		seconds=$$((deadline - $$(date +%s))); \
		if ((seconds <= 0)); then echo 'Scale probe deadline reached'; exit 124; fi; \
		ulimit -v 146800640; \
		/usr/bin/time -v timeout --kill-after=5s "$${seconds}s" env $(F54_RUN_STAGE3) \
			run --input "$(F54_FLAT_PROBE)" --top SimTop --generate-only --no-checkpoints \
			--output "$(F54_R03_WORK)/xiangshan-scale" \
			2>&1 | tee "$(F54_R03_WORK)/xiangshan-scale/run.log"

run_f54_medium: _f54_stage3_work $(F54_STAGE3_BUILD_DEP)
	@test -f "$(F54_MEDIUM_INPUT)" || { echo 'Set F54_MEDIUM_INPUT to the generated SRAM component SystemVerilog.'; exit 2; }
	@mkdir -p "$(F54_R03_WORK)/medium"
	@set -o pipefail; TMPDIR="$(abspath $(F54_R03_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1 \
		PYTHONPATH="$(abspath $(F54_MEDIUM_BUILD))/python:$(REPO_ROOT)/scripts" \
		$(PYTHON) -S "$(REPO_ROOT)/scripts/f54/medium.py" --route "$(F54_MEDIUM_ROUTE)" \
		--source "$(F54_MEDIUM_INPUT)" --output "$(F54_R03_WORK)/medium/$(F54_MEDIUM_ROUTE)" \
		--threads "$(F54_THREADS)" --capacity "$(F54_CAPACITY)" --compile-jobs "$(F54_STAGE3_COMPILE_JOBS)" \
		--cxx "$(F54_STAGE3_CXX)" --cxxflags="$(F54_STAGE3_CXXFLAGS)" \
		2>&1 | tee "$(F54_R03_WORK)/medium/$(F54_MEDIUM_ROUTE).log"

_f54_medium_driver:
	$(F54_STAGE3_CXX) $(F54_STAGE3_CXXFLAGS) -I"$(F54_MODEL_DIR)" \
		"$(WOLVRIX_DIR)/tests/emit/data/f54/sram_component.cpp" "$(F54_MODEL_ARCHIVE)" -o "$(F54_DRIVER)"

F54_MEMORY_WORK ?= $(abspath $(F54_R03_WORK))/memory
F54_MEMORY_FIR := $(WOLVRIX_DIR)/tests/emit/data/f54/memory.fir

test_f54_memory: _f54_stage3_work
	+$(if $(filter 1,$(F54_STAGE3_SKIP_BUILD)),:,$(MAKE) --no-print-directory build_f54_stage3_reference)
	@mkdir -p "$(F54_MEMORY_WORK)/event" "$(F54_MEMORY_WORK)/event-staged"
	@$(F54_ENTRY_PYTHON) "$(REPO_ROOT)/scripts/xs_firrtl_inputs.py" --top top \
		--firrtl "$(F54_MEMORY_FIR)" --output "$(F54_MEMORY_WORK)/sources.json"
	@set -o pipefail; work="$(F54_MEMORY_WORK)/event"; input="$(F54_MEMORY_WORK)/sources.json"; \
		$(F54_ENTRY_PYTHON) "$(REPO_ROOT)/scripts/wolvrix_xs_grhsim.py" \
		"$$input" top "$$work/flat.json" "$$work/final.json" "$$work/roundtrip.json" "$$input" \
		--sources-manifest "$$input" --simulation-model event --no-roundtrip-verify \
		--no-store-grh-checkpoints --no-inspection-artifacts --emit-cpp-dir "$$work/model" \
		2>&1 | tee "$$work/generation.log"
	+@set -o pipefail; $(MAKE) --no-print-directory -C "$(F54_MEMORY_WORK)/event/model" \
		CXX="$(F54_STAGE3_CXX)" CXXFLAGS="$(F54_STAGE3_CXXFLAGS)" \
		2>&1 | tee "$(F54_MEMORY_WORK)/event/compile.log"
	@set -o pipefail; $(F54_RUN_STAGE3) run --input "$(F54_MEMORY_FIR)" --top top \
		--output "$(F54_MEMORY_WORK)/event-staged" 2>&1 | tee "$(F54_MEMORY_WORK)/event-staged/generation.log"
	@"$(F54_REFERENCE_EXECUTABLE)" compare "$(F54_MEMORY_WORK)/event-staged/stage2/stage2.json" \
		"$(F54_MEMORY_WORK)" r05-memory
	+$(MAKE) --no-print-directory _f54_memory_driver F54_CASE_DIR="$(F54_MEMORY_WORK)/event"
	+$(MAKE) --no-print-directory _f54_memory_driver F54_CASE_DIR="$(F54_MEMORY_WORK)/event-staged"
	@cd "$(F54_MEMORY_WORK)" && ./event/driver >event.trace && ./event-staged/driver >staged.trace
	@cd "$(F54_MEMORY_WORK)" && { status=0; diff -u expected.txt event.trace >stage2-event.diff || status=1; \
		diff -u expected.txt staged.trace >stage2-staged.diff || status=1; exit $$status; }

_f54_memory_driver:
	TMPDIR="$(abspath $(F54_R03_WORK))/tmp" $(F54_STAGE3_CXX) $(F54_STAGE3_CXXFLAGS) \
		-I"$(F54_CASE_DIR)/model" "$(WOLVRIX_DIR)/tests/emit/data/f54/memory_driver.cpp" \
		"$(F54_CASE_DIR)/model/libgrhsim_top.a" -o "$(F54_CASE_DIR)/driver"

F54_TERMINATION_WORK ?= $(abspath $(F54_R03_WORK))/termination
F54_TERMINATION_FIR := $(WOLVRIX_DIR)/tests/emit/data/f54/termination.fir

test_f54_termination: _f54_stage3_work
	+$(if $(filter 1,$(F54_STAGE3_SKIP_BUILD)),:,$(MAKE) --no-print-directory build_f54_stage3_reference)
	@mkdir -p "$(F54_TERMINATION_WORK)/event" "$(F54_TERMINATION_WORK)/event-staged"
	@$(F54_ENTRY_PYTHON) "$(REPO_ROOT)/scripts/xs_firrtl_inputs.py" --top top \
		--firrtl "$(F54_TERMINATION_FIR)" --output "$(F54_TERMINATION_WORK)/sources.json"
	@set -o pipefail; work="$(F54_TERMINATION_WORK)/event"; input="$(F54_TERMINATION_WORK)/sources.json"; \
		$(F54_ENTRY_PYTHON) "$(REPO_ROOT)/scripts/wolvrix_xs_grhsim.py" \
		"$$input" top "$$work/flat.json" "$$work/final.json" "$$work/roundtrip.json" "$$input" \
		--sources-manifest "$$input" --simulation-model event --no-roundtrip-verify \
		--no-store-grh-checkpoints --no-inspection-artifacts --emit-cpp-dir "$$work/model" \
		2>&1 | tee "$$work/generation.log"
	+$(MAKE) --no-print-directory -C "$(F54_TERMINATION_WORK)/event/model" \
		CXX="$(F54_STAGE3_CXX)" CXXFLAGS="$(F54_STAGE3_CXXFLAGS)"
	@set -o pipefail; $(F54_RUN_STAGE3) run --input "$(F54_TERMINATION_FIR)" --top top \
		--output "$(F54_TERMINATION_WORK)/event-staged" 2>&1 | tee "$(F54_TERMINATION_WORK)/event-staged/generation.log"
	@"$(F54_REFERENCE_EXECUTABLE)" compare "$(F54_TERMINATION_WORK)/event-staged/stage2/stage2.json" \
		"$(F54_TERMINATION_WORK)" r05-termination
	+$(MAKE) --no-print-directory _f54_termination_driver F54_CASE_DIR="$(F54_TERMINATION_WORK)/event"
	+$(MAKE) --no-print-directory _f54_termination_driver F54_CASE_DIR="$(F54_TERMINATION_WORK)/event-staged"
	@PYTHONPATH="$(abspath $(WOLVRIX_BUILD_DIR))/python:$(REPO_ROOT)/scripts" PYTHONDONTWRITEBYTECODE=1 \
		$(PYTHON) -S "$(REPO_ROOT)/scripts/f54/termination.py" "$(F54_TERMINATION_WORK)"

_f54_termination_driver:
	$(F54_STAGE3_CXX) $(F54_STAGE3_CXXFLAGS) -I"$(F54_CASE_DIR)/model" \
		"$(WOLVRIX_DIR)/tests/emit/data/f54/termination_driver.cpp" \
		"$(F54_CASE_DIR)/model/libgrhsim_top.a" -o "$(F54_CASE_DIR)/driver"

run_f54_stage3_hdlbits: _f54_stage3_work $(F54_STAGE3_BUILD_DEP)
	@test -n "$(DUT)" || { echo 'Set DUT to the three-digit HDLBits test number.'; exit 2; }
	@$(F54_RUN_STAGE3) hdlbits --model event-staged --output "$(F54_R03_WORK)/hdlbits-single" --duts "$(DUT)"

run_all_f54_stage3_hdlbits: _f54_stage3_work $(F54_STAGE3_BUILD_DEP)
	@set -o pipefail; $(F54_RUN_STAGE3) hdlbits --model event-staged --output "$(F54_R03_WORK)/hdlbits" \
		--duts $(HDLBITS_GRHSIM_DUTS) --case-jobs "$(F54_STAGE3_CASE_JOBS)" \
		2>&1 | tee "$(F54_R03_WORK)/hdlbits-event-staged.log"

run_f54_event_hdlbits: _f54_stage3_work
	@set -o pipefail; $(F54_RUN_STAGE3) hdlbits --model event --output "$(F54_R03_WORK)/hdlbits" \
		--duts $(HDLBITS_GRHSIM_DUTS) --case-jobs "$(F54_STAGE3_CASE_JOBS)" \
		2>&1 | tee "$(F54_R03_WORK)/hdlbits-event.log"

compare_f54_stage3_hdlbits: _f54_stage3_work
	@$(F54_RUN_STAGE3) compare-hdlbits --output "$(F54_R03_WORK)/hdlbits"

run_f54_event_traces: _f54_stage3_work
	@set -o pipefail; $(F54_RUN_STAGE3) traces --model event --output "$(F54_R03_WORK)/traces" \
		--cases $(F54_TRACE_CASES) --capacities $(F54_TRACE_CAPACITIES) \
		2>&1 | tee "$(F54_R03_WORK)/traces-event.log"

_f54_use_frozen_event_baseline: _f54_stage3_work
	@test -s "$(F54_FROZEN_EVENT_BASELINE)/hdlbits/event/summary.json"
	@test -s "$(F54_FROZEN_EVENT_BASELINE)/traces/event/summary.json"
	@mkdir -p "$(F54_R03_WORK)/hdlbits" "$(F54_R03_WORK)/traces"
	@for suite in hdlbits traces; do \
		source="$(abspath $(F54_FROZEN_EVENT_BASELINE))/$$suite/event"; \
		target="$(F54_R03_WORK)/$$suite/event"; \
		if [ -L "$$target" ] && [ "$$(readlink -- "$$target")" = "$$source" ]; then continue; fi; \
		ln -sT -- "$$source" "$$target" || exit; \
	done

run_f54_stage3_traces: _f54_stage3_work $(F54_STAGE3_BUILD_DEP) $(if $(F54_FROZEN_EVENT_BASELINE),_f54_use_frozen_event_baseline,run_f54_event_traces)
	@set -o pipefail; $(F54_RUN_STAGE3) traces --model event-staged --output "$(F54_R03_WORK)/traces" \
		--cases $(F54_TRACE_CASES) --capacities $(F54_TRACE_CAPACITIES) \
		2>&1 | tee "$(F54_R03_WORK)/traces-event-staged.log"

check_grhsim_rules:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -S "$(REPO_ROOT)/scripts/check_grhsim_rules.py"

test_f54_all: $(if $(filter 0,$(GRHSIM_RULES_CHECK)),,check_grhsim_rules)
	+@status=0; \
	$(MAKE) --no-print-directory test_f54 F54_WORK="$(F54_R03_WORK)/stage1-regression" || status=1; \
	$(MAKE) --no-print-directory test_f54_stage2 F54_R02_WORK="$(F54_R03_WORK)/stage2-regression" || status=1; \
	$(MAKE) --no-print-directory test_f54_stage3 || status=1; \
	$(MAKE) --no-print-directory test_f54_stage3_entry || status=1; \
	$(MAKE) --no-print-directory test_f54_stage3_runtime || status=1; \
	$(MAKE) --no-print-directory -k $(if $(F54_FROZEN_EVENT_BASELINE),_f54_use_frozen_event_baseline,run_f54_event_hdlbits) run_all_f54_stage3_hdlbits || status=1; \
	$(MAKE) --no-print-directory compare_f54_stage3_hdlbits || status=1; \
	$(MAKE) --no-print-directory run_f54_stage3_traces || status=1; \
	exit $$status

test_f54_stage3_entry: _f54_stage3_work $(F54_STAGE3_BUILD_DEP)
	@mkdir -p "$(F54_R03_WORK)/entry/firrtl" "$(F54_R03_WORK)/entry/resume" "$(F54_R03_WORK)/entry/no-checkpoints"
	@printf '%s\n' "$(F54_HDLBITS_DUTS)/dut_001.v" >"$(F54_R03_WORK)/entry/sources.f"
	@printf '' >"$(F54_R03_WORK)/entry/read-args.txt"
	@set -o pipefail; $(F54_ENTRY_PYTHON) "$(REPO_ROOT)/scripts/wolvrix_xs_grhsim.py" \
		"$(F54_R03_WORK)/entry/sources.f" top_module "$(F54_R03_WORK)/entry/flat.json" \
		"$(F54_R03_WORK)/entry/final.json" "$(F54_R03_WORK)/entry/roundtrip.json" \
		"$(F54_R03_WORK)/entry/read-args.txt" $(F54_ENTRY_FLAGS) --roundtrip-verify \
		--emit-cpp-dir "$(F54_R03_WORK)/entry/model" \
		2>&1 | tee "$(F54_R03_WORK)/entry/run.log"
	@$(F54_ENTRY_PYTHON) "$(REPO_ROOT)/scripts/xs_firrtl_inputs.py" --top top \
		--firrtl "$(firstword $(F54_FIRRTL_FIXTURES))" --output "$(F54_R03_WORK)/entry/firrtl/sources.json"
	@set -o pipefail; work="$(F54_R03_WORK)/entry/firrtl"; \
		$(F54_ENTRY_PYTHON) "$(REPO_ROOT)/scripts/wolvrix_xs_grhsim.py" "$$work/sources.json" top \
		"$$work/flat.json" "$$work/final.json" "$$work/roundtrip.json" "$$work/sources.json" \
		$(F54_ENTRY_FLAGS) --sources-manifest "$$work/sources.json" --emit-cpp-dir "$$work/model" \
		2>&1 | tee "$$work/run.log"
	@set -o pipefail; work="$(F54_R03_WORK)/entry"; \
	$(F54_ENTRY_PYTHON) "$(REPO_ROOT)/scripts/wolvrix_xs_grhsim.py" "$$work/sources.f" top_module \
		"$$work/flat.json" "$$work/resume/final.json" "$$work/resume/roundtrip.json" "$$work/read-args.txt" \
		$(F54_ENTRY_FLAGS) --resume-from-flat-grh --emit-cpp-dir "$$work/resume/model" \
		2>&1 | tee "$$work/resume/run.log"
	@set -o pipefail; work="$(F54_R03_WORK)/entry"; out="$$work/no-checkpoints"; \
	$(F54_ENTRY_PYTHON) "$(REPO_ROOT)/scripts/wolvrix_xs_grhsim.py" "$$work/sources.f" top_module \
		"$$out/flat.json" "$$out/final.json" "$$out/roundtrip.json" "$$work/read-args.txt" \
		$(F54_ENTRY_FLAGS) --no-store-grh-checkpoints --emit-cpp-dir "$$out/model" \
		2>&1 | tee "$$out/run.log"
	@set -o pipefail; $(F54_RUN_STAGE3) check-entry-frontend --output "$(F54_R03_WORK)/entry" \
		2>&1 | tee "$(F54_R03_WORK)/entry/frontend.log"

_f54_stage3_hdlbits_driver:
	$(F54_STAGE3_CXX) $(F54_STAGE3_CXXFLAGS) -I"$(F54_MODEL_DIR)" -I"$(WOLVRIX_DIR)/external/libfst/src" \
		"$(HDLBITS_ROOT)/grhtb/grhtb_$(DUT).cpp" "$(F54_MODEL_ARCHIVE)" -lz -o "$(F54_DRIVER)"

_f54_stage3_hdlbits_run:
	cd "$(dir $(F54_DRIVER))" && "$(F54_DRIVER)"

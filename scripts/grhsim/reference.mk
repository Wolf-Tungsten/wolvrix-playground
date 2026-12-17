GRHSIM_REFERENCE_WORK ?= $(GRHSIM_EMIT_WORK)/reference
GRHSIM_REFERENCE_EXECUTABLE := $(abspath $(WOLVRIX_BUILD_DIR))/bin/grhsim-emit-reference
GRHSIM_REFERENCE_RUN = TMPDIR="$(abspath $(GRHSIM_EMIT_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1 \
	PYTHONPATH="$(abspath $(WOLVRIX_BUILD_DIR))/python:$(REPO_ROOT)/scripts" $(PYTHON) -S "$(REPO_ROOT)/scripts/grhsim/reference.py"

.PHONY: build_grhsim_emit_reference test_grhsim_emit_reference test_grhsim_emit_reference_suite test_grhsim_emit_determinism
.PHONY: _grhsim_reference_driver _grhsim_reference_eval _grhsim_reference_bitint_guard
.PHONY: test_grhsim_very_wide_legacy_event

build_grhsim_emit_reference: _grhsim_emit_work
	@set -o pipefail; TMPDIR="$(abspath $(GRHSIM_EMIT_WORK))/tmp" CCACHE_DIR="$(abspath $(GRHSIM_EMIT_WORK))/ccache" \
		CMAKE_BUILD_PARALLEL_LEVEL="$(GRHSIM_BUILD_JOBS)" $(MAKE) --no-print-directory build \
		WOLVRIX_CMAKE_ARGS='$(WOLVRIX_CMAKE_ARGS) -DSKBUILD_PLATLIB_DIR=.' \
		WOLVRIX_BUILD_TARGETS='wolvrix_python grhsim-emit-reference' 2>&1 | tee "$(GRHSIM_EMIT_WORK)/build-grhsim-emit-reference.log"

test_grhsim_emit_reference: _grhsim_emit_work $(if $(filter 1,$(GRHSIM_EMIT_SKIP_BUILD)),,build_grhsim_emit_reference)
	@set -o pipefail; $(GRHSIM_REFERENCE_RUN) compare --work "$(GRHSIM_REFERENCE_WORK)" \
		--oracle "$(GRHSIM_REFERENCE_EXECUTABLE)" --threads "$(GRHSIM_PIPELINE_THREADS)" --capacity "$(GRHSIM_EVENT_PARTITION_CAPACITY)" \
		--cxx "$(GRHSIM_TEST_CXX)" \
		--cxxflags="$(GRHSIM_TEST_CXXFLAGS)" --compile-jobs "$(GRHSIM_TEST_COMPILE_JOBS)" \
		$(call GRHSIM_PARTITION_SWITCHES) $(call GRHSIM_GENERATION_SWITCHES) $(GRHSIM_REFERENCE_ARGS) \
		2>&1 | tee "$(GRHSIM_EMIT_WORK)/test-grhsim-emit-reference.log"

test_grhsim_emit_determinism: _grhsim_emit_work $(GRHSIM_EMIT_BUILD_DEP)
	@set -o pipefail; $(GRHSIM_REFERENCE_RUN) determinism --work "$(GRHSIM_EMIT_WORK)/determinism" \
		--threads "$(GRHSIM_PIPELINE_THREADS)" --capacity "$(GRHSIM_EVENT_PARTITION_CAPACITY)" \
		--cxx "$(GRHSIM_TEST_CXX)" --cxxflags="$(GRHSIM_TEST_CXXFLAGS)" \
		$(call GRHSIM_PARTITION_SWITCHES) $(call GRHSIM_GENERATION_SWITCHES) \
		2>&1 | tee "$(GRHSIM_EMIT_WORK)/test-grhsim-emit-determinism.log"

test_grhsim_emit_reference_suite: test_grhsim_emit_reference test_grhsim_emit_determinism

_grhsim_reference_driver:
	$(GRHSIM_TEST_CXX) $(GRHSIM_TEST_CXXFLAGS) -I"$(GRHSIM_TEST_MODEL_DIR)" "$(GRHSIM_TEST_DRIVER).cpp" "$(GRHSIM_TEST_MODEL_ARCHIVE)" -o "$(GRHSIM_TEST_DRIVER)"

_grhsim_reference_eval:
	cd "$(dir $(GRHSIM_TEST_DRIVER))" && "$(GRHSIM_TEST_DRIVER)"

# Preprocess only. Model ports round the 8,388,609-bit graph width up to 8,388,672.
_grhsim_reference_bitint_guard:
	@log="$(GRHSIM_TEST_MODEL_DIR)/../bitint-limit.log"; status=0; \
		$(GRHSIM_TEST_CXX) $(GRHSIM_TEST_CXXFLAGS) -E -x c++ -fno-color-diagnostics \
			-U__BITINT_MAXWIDTH__ -D__BITINT_MAXWIDTH__=8388608 \
			-include "$(GRHSIM_TEST_MODEL_DIR)/grhsim_top.hpp" /dev/null -o /dev/null 2>"$$log" || status=$$?; \
		test "$$status" = 1 && test "$$(grep -c 'error:' "$$log")" = 1 && \
			grep -F 'error: "event-staged model requires _BitInt support up to 8388672 bits"' "$$log" || \
			{ cat "$$log"; exit 1; }

GRHSIM_VERY_WIDE_REFERENCE ?= $(GRHSIM_REFERENCE_WORK)/directed
GRHSIM_VERY_WIDE_WORK ?= $(GRHSIM_EMIT_WORK)/very-wide-event
GRHSIM_VERY_WIDE_WIDTH ?= 79263
GRHSIM_VERY_WIDE_CASE = $(if $(filter 79263,$(GRHSIM_VERY_WIDE_WIDTH)),very-wide,wide-shift)

test_grhsim_very_wide_legacy_event: _grhsim_emit_work $(GRHSIM_EMIT_BUILD_DEP)
	@mkdir -p "$(GRHSIM_VERY_WIDE_WORK)"
	@case "$(GRHSIM_VERY_WIDE_WIDTH)" in 79263|131073|8388609) ;; *) exit 1 ;; esac
	@sed 's/Width = 79263/Width = $(GRHSIM_VERY_WIDE_WIDTH)/' \
		"$(WOLVRIX_DIR)/tests/emit/data/grhsim-event/very_wide.sv" >"$(GRHSIM_VERY_WIDE_WORK)/top.sv"
	@set -o pipefail; ulimit -c 0; ulimit -v 8388608; timeout --kill-after=5s 120s env $(GRHSIM_RUN_EMIT) \
		run --input "$(GRHSIM_VERY_WIDE_WORK)/top.sv" --top top --kind fixture --generate-only \
		--model $(if $(filter 8388609,$(GRHSIM_VERY_WIDE_WIDTH)),event-staged,event) \
		--output "$(GRHSIM_VERY_WIDE_WORK)" 2>&1 | tee "$(GRHSIM_VERY_WIDE_WORK)/generation.log"
ifeq ($(GRHSIM_VERY_WIDE_WIDTH),8388609)
	+$(MAKE) --no-print-directory _grhsim_reference_bitint_guard GRHSIM_TEST_MODEL_DIR="$(GRHSIM_VERY_WIDE_WORK)/model"
else
# The legacy writer nests one expression per limb. Raise Clang's parser
# limits only for this fixture, keeping the generator's thread stacks small.
	+@ulimit -c 0; ulimit -v 8388608; ulimit -s 65536; timeout --kill-after=5s 120s \
		$(MAKE) --no-print-directory -C "$(GRHSIM_VERY_WIDE_WORK)/model" \
		CXX="$(GRHSIM_TEST_CXX)" CXXFLAGS="$(GRHSIM_TEST_CXXFLAGS) -fbracket-depth=8192"
	@cp "$(GRHSIM_VERY_WIDE_REFERENCE)/$(GRHSIM_VERY_WIDE_CASE)/inputs.txt" "$(GRHSIM_VERY_WIDE_WORK)/inputs.txt"
	@cp "$(WOLVRIX_DIR)/tests/emit/data/grhsim-event/very_wide_driver.cpp" "$(GRHSIM_VERY_WIDE_WORK)/driver.cpp"
	+$(MAKE) --no-print-directory _grhsim_reference_driver GRHSIM_TEST_MODEL_DIR="$(GRHSIM_VERY_WIDE_WORK)/model" \
		GRHSIM_TEST_MODEL_ARCHIVE="$(GRHSIM_VERY_WIDE_WORK)/model/libgrhsim_top.a" GRHSIM_TEST_DRIVER="$(GRHSIM_VERY_WIDE_WORK)/driver"
	@cd "$(GRHSIM_VERY_WIDE_WORK)" && ./driver > event.trace
	@rg '^@(eval |output (dynamic_slice|static_slice)=)' \
		"$(GRHSIM_VERY_WIDE_REFERENCE)/$(GRHSIM_VERY_WIDE_CASE)/expected.txt" > "$(GRHSIM_VERY_WIDE_WORK)/expected.txt"
	@diff -u "$(GRHSIM_VERY_WIDE_WORK)/expected.txt" "$(GRHSIM_VERY_WIDE_WORK)/event.trace" \
		>"$(GRHSIM_VERY_WIDE_WORK)/partition-event.diff"
endif

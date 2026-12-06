F54_REFERENCE_WORK ?= $(F54_R03_WORK)/reference
F54_REFERENCE_EXECUTABLE := $(abspath $(WOLVRIX_BUILD_DIR))/bin/grhsim-stage3-reference
F54_REFERENCE_RUN = TMPDIR="$(abspath $(F54_R03_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1 \
	PYTHONPATH="$(abspath $(WOLVRIX_BUILD_DIR))/python:$(REPO_ROOT)/scripts" $(PYTHON) -S "$(REPO_ROOT)/scripts/f54/reference.py"

.PHONY: build_f54_stage3_reference f54_stage3_reference test_f54_stage3 test_f54_stage3_determinism
.PHONY: _f54_reference_driver _f54_reference_eval
.PHONY: test_f54_very_wide_event

build_f54_stage3_reference: _f54_stage3_work
	@set -o pipefail; TMPDIR="$(abspath $(F54_R03_WORK))/tmp" CCACHE_DIR="$(abspath $(F54_R03_WORK))/ccache" \
		CMAKE_BUILD_PARALLEL_LEVEL="$(F54_BUILD_JOBS)" $(MAKE) --no-print-directory build \
		WOLVRIX_CMAKE_ARGS='$(WOLVRIX_CMAKE_ARGS) -DSKBUILD_PLATLIB_DIR=.' \
		WOLVRIX_BUILD_TARGETS='wolvrix_python grhsim-stage3-reference' 2>&1 | tee "$(F54_R03_WORK)/build-f54-stage3-reference.log"

f54_stage3_reference: _f54_stage3_work $(if $(filter 1,$(F54_STAGE3_SKIP_BUILD)),,build_f54_stage3_reference)
	@set -o pipefail; $(F54_REFERENCE_RUN) compare --work "$(F54_REFERENCE_WORK)" \
		--oracle "$(F54_REFERENCE_EXECUTABLE)" --threads "$(F54_THREADS)" --capacity "$(F54_CAPACITY)" \
		--cxx "$(F54_STAGE3_CXX)" \
		--cxxflags="$(F54_STAGE3_CXXFLAGS)" --compile-jobs "$(F54_STAGE3_COMPILE_JOBS)" \
		$(call F54_PARTITION_SWITCHES) $(call F54_GENERATION_SWITCHES) $(F54_REFERENCE_ARGS) \
		2>&1 | tee "$(F54_R03_WORK)/test-f54-stage3-reference.log"

test_f54_stage3_determinism: _f54_stage3_work $(F54_STAGE3_BUILD_DEP)
	@set -o pipefail; $(F54_REFERENCE_RUN) determinism --work "$(F54_R03_WORK)/determinism" \
		--threads "$(F54_THREADS)" --capacity "$(F54_CAPACITY)" \
		--cxx "$(F54_STAGE3_CXX)" --cxxflags="$(F54_STAGE3_CXXFLAGS)" \
		$(call F54_PARTITION_SWITCHES) $(call F54_GENERATION_SWITCHES) \
		2>&1 | tee "$(F54_R03_WORK)/test-f54-stage3-determinism.log"

test_f54_stage3: f54_stage3_reference test_f54_stage3_determinism

_f54_reference_driver:
	$(F54_STAGE3_CXX) $(F54_STAGE3_CXXFLAGS) -I"$(F54_MODEL_DIR)" "$(F54_DRIVER).cpp" "$(F54_MODEL_ARCHIVE)" -o "$(F54_DRIVER)"

_f54_reference_eval:
	cd "$(dir $(F54_DRIVER))" && "$(F54_DRIVER)"

F54_VERY_WIDE_REFERENCE ?= $(F54_REFERENCE_WORK)/directed
F54_VERY_WIDE_WORK ?= $(F54_R03_WORK)/very-wide-event
F54_VERY_WIDE_WIDTH ?= 79263
F54_VERY_WIDE_CASE = $(if $(filter 79263,$(F54_VERY_WIDE_WIDTH)),very-wide,over-bitint-limit)

test_f54_very_wide_event: _f54_stage3_work $(F54_STAGE3_BUILD_DEP)
	@mkdir -p "$(F54_VERY_WIDE_WORK)"
	@test "$(F54_VERY_WIDE_WIDTH)" = 79263 || test "$(F54_VERY_WIDE_WIDTH)" = 8388609
	@sed 's/Width = 79263/Width = $(F54_VERY_WIDE_WIDTH)/' \
		"$(WOLVRIX_DIR)/tests/emit/data/f54/very_wide.sv" >"$(F54_VERY_WIDE_WORK)/top.sv"
	@cp "$(F54_VERY_WIDE_REFERENCE)/$(F54_VERY_WIDE_CASE)/inputs.txt" "$(F54_VERY_WIDE_WORK)/inputs.txt"
	@cp "$(WOLVRIX_DIR)/tests/emit/data/f54/very_wide_driver.cpp" "$(F54_VERY_WIDE_WORK)/driver.cpp"
	@set -o pipefail; ulimit -c 0; ulimit -v 8388608; timeout --kill-after=5s 120s env $(F54_RUN_STAGE3) \
		run --input "$(F54_VERY_WIDE_WORK)/top.sv" --top top --model event --kind fixture \
		--output "$(F54_VERY_WIDE_WORK)" 2>&1 | tee "$(F54_VERY_WIDE_WORK)/generation.log"
	+$(MAKE) --no-print-directory _f54_reference_driver F54_MODEL_DIR="$(F54_VERY_WIDE_WORK)/model" \
		F54_MODEL_ARCHIVE="$(F54_VERY_WIDE_WORK)/model/libgrhsim_top.a" F54_DRIVER="$(F54_VERY_WIDE_WORK)/driver"
	@cd "$(F54_VERY_WIDE_WORK)" && ./driver > event.trace
	@rg '^@(eval |output (dynamic_slice|static_slice)=)' \
		"$(F54_VERY_WIDE_REFERENCE)/$(F54_VERY_WIDE_CASE)/expected.txt" > "$(F54_VERY_WIDE_WORK)/expected.txt"
	@diff -u "$(F54_VERY_WIDE_WORK)/expected.txt" "$(F54_VERY_WIDE_WORK)/event.trace" \
		>"$(F54_VERY_WIDE_WORK)/stage2-event.diff"

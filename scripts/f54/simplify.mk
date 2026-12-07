F54_WORK ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F54/rounds/R01
F54_INPUT ?=
F54_TOP ?=
F54_THREADS ?= 4
F54_OUTPUT ?= $(F54_WORK)/stage1
F54_HDLBITS_DUTS ?= $(REPO_ROOT)/testcase/hdlbits/dut
F54_BUILD_JOBS ?= 8
F54_TEST_TARGETS := grhsim-simplify-import-test grhsim-simplify-normalize-test grhsim-simplify-pass-tests
F54_FIRRTL_FIXTURES := $(addprefix $(WOLVRIX_DIR)/tests/ingest/data/firrtl/,comb/basic.fir state/priority.fir memory/multi-clock.fir effects/ordered.fir)
F54_FEEDBACK_FIXTURE := $(WOLVRIX_DIR)/tests/transform/data/grhsim-simplify-feedback.sv

F54_STAGE1_DRIVER := $(REPO_ROOT)/scripts/f54/simplify.py
F54_RUN_STAGE1 = TMPDIR="$(abspath $(F54_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1 \
	PYTHONPATH="$(abspath $(WOLVRIX_BUILD_DIR))/python" $(PYTHON) -S "$(F54_STAGE1_DRIVER)" \
	--simulation-model event-staged --threads "$(F54_THREADS)"

.PHONY: build_f54 test_f54 test_f54_passes test_f54_determinism test_f54_checkpoint test_f54_firrtl run_f54_stage1 run_f54_hdlbits

build_f54:
	@mkdir -p "$(F54_WORK)/tmp" "$(F54_WORK)/ccache"
	@set -o pipefail; TMPDIR="$(abspath $(F54_WORK))/tmp" CCACHE_DIR="$(abspath $(F54_WORK))/ccache" \
		CMAKE_BUILD_PARALLEL_LEVEL="$(F54_BUILD_JOBS)" $(MAKE) --no-print-directory build \
		WOLVRIX_CMAKE_ARGS='$(WOLVRIX_CMAKE_ARGS) -DSKBUILD_PLATLIB_DIR=.' \
		WOLVRIX_BUILD_TARGETS='wolvrix_python $(F54_TEST_TARGETS)' 2>&1 | tee "$(F54_WORK)/build-f54.log"

test_f54: test_f54_passes test_f54_determinism test_f54_checkpoint test_f54_firrtl run_f54_hdlbits

test_f54_passes: build_f54
	@set -o pipefail; TMPDIR="$(abspath $(F54_WORK))/tmp" CCACHE_DIR="$(abspath $(F54_WORK))/ccache" \
		ctest --test-dir "$(WOLVRIX_BUILD_DIR)" --output-on-failure --no-tests=error -R '^grhsim-simplify-' \
		2>&1 | tee "$(F54_WORK)/test-f54-passes.log"

run_f54_stage1: build_f54
	@test -n "$(F54_INPUT)" || { echo 'Set F54_INPUT to a SystemVerilog, FIRRTL, or flattened GRH JSON file.'; exit 2; }
	@mkdir -p "$(F54_OUTPUT)"
	@set -o pipefail; $(F54_RUN_STAGE1) run --input "$(F54_INPUT)" --output "$(F54_OUTPUT)" \
		$(if $(F54_TOP),--top "$(F54_TOP)") 2>&1 | tee "$(F54_OUTPUT)/run.log"

run_f54_hdlbits: build_f54
	@set -o pipefail; $(F54_RUN_STAGE1) hdlbits --dut-dir "$(F54_HDLBITS_DUTS)" --output "$(F54_WORK)/hdlbits" \
		2>&1 | tee "$(F54_WORK)/run-f54-hdlbits.log"

test_f54_determinism: build_f54
	@set -o pipefail; { status=0; \
		$(F54_RUN_STAGE1) determinism \
			--input "$(or $(F54_INPUT),$(F54_HDLBITS_DUTS)/dut_118.v)" --output "$(F54_WORK)/determinism" \
			$(if $(F54_TOP),--top "$(F54_TOP)",$(if $(F54_INPUT),,--top top_module)) || status=1; \
		$(F54_RUN_STAGE1) determinism --input "$(F54_HDLBITS_DUTS)/dut_026.v" --top top_module \
			--fixed-points 0 --output "$(F54_WORK)/determinism/false-cycle" || status=1; \
		$(F54_RUN_STAGE1) determinism --input "$(F54_FEEDBACK_FIXTURE)" --top top_module \
			--fixed-points 1 --output "$(F54_WORK)/determinism/fixed-point" || status=1; \
		exit $$status; \
	} 2>&1 | tee "$(F54_WORK)/test-f54-determinism.log"

test_f54_checkpoint: build_f54
	@set -o pipefail; $(F54_RUN_STAGE1) checkpoint-test --input "$(F54_FEEDBACK_FIXTURE)" \
		--top top_module --output "$(F54_WORK)/checkpoint-replay" 2>&1 | tee "$(F54_WORK)/test-f54-checkpoint.log"

test_f54_firrtl: build_f54
	@set -o pipefail; $(F54_RUN_STAGE1) firrtl --inputs $(foreach file,$(F54_FIRRTL_FIXTURES),"$(file)") \
		--output "$(F54_WORK)/firrtl" 2>&1 | tee "$(F54_WORK)/test-f54-firrtl.log"

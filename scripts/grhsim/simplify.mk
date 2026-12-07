GRHSIM_SIMPLIFY_WORK ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F54/rounds/R01
GRHSIM_PIPELINE_INPUT ?=
GRHSIM_PIPELINE_TOP ?=
GRHSIM_PIPELINE_THREADS ?= 4
GRHSIM_SIMPLIFY_OUTPUT ?= $(GRHSIM_SIMPLIFY_WORK)/simplify
GRHSIM_HDLBITS_DUTS ?= $(REPO_ROOT)/testcase/hdlbits/dut
GRHSIM_BUILD_JOBS ?= 8
GRHSIM_SIMPLIFY_TEST_TARGETS := grhsim-simplify-import-test grhsim-simplify-normalize-test grhsim-simplify-pass-tests
GRHSIM_FIRRTL_FIXTURES := $(addprefix $(WOLVRIX_DIR)/tests/ingest/data/firrtl/,comb/basic.fir state/priority.fir memory/multi-clock.fir effects/ordered.fir)
GRHSIM_FEEDBACK_FIXTURE := $(WOLVRIX_DIR)/tests/transform/data/grhsim-simplify-feedback.sv

GRHSIM_SIMPLIFY_DRIVER := $(REPO_ROOT)/scripts/grhsim/simplify.py
GRHSIM_RUN_SIMPLIFY = TMPDIR="$(abspath $(GRHSIM_SIMPLIFY_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1 \
	PYTHONPATH="$(abspath $(WOLVRIX_BUILD_DIR))/python" $(PYTHON) -S "$(GRHSIM_SIMPLIFY_DRIVER)" \
	--simulation-model event-staged --threads "$(GRHSIM_PIPELINE_THREADS)"

.PHONY: build_grhsim_simplify test_grhsim_simplify test_grhsim_simplify_passes test_grhsim_simplify_determinism test_grhsim_simplify_checkpoint test_grhsim_simplify_firrtl run_grhsim_simplify run_grhsim_simplify_hdlbits

build_grhsim_simplify:
	@mkdir -p "$(GRHSIM_SIMPLIFY_WORK)/tmp" "$(GRHSIM_SIMPLIFY_WORK)/ccache"
	@set -o pipefail; TMPDIR="$(abspath $(GRHSIM_SIMPLIFY_WORK))/tmp" CCACHE_DIR="$(abspath $(GRHSIM_SIMPLIFY_WORK))/ccache" \
		CMAKE_BUILD_PARALLEL_LEVEL="$(GRHSIM_BUILD_JOBS)" $(MAKE) --no-print-directory build \
		WOLVRIX_CMAKE_ARGS='$(WOLVRIX_CMAKE_ARGS) -DSKBUILD_PLATLIB_DIR=.' \
		WOLVRIX_BUILD_TARGETS='wolvrix_python $(GRHSIM_SIMPLIFY_TEST_TARGETS)' 2>&1 | tee "$(GRHSIM_SIMPLIFY_WORK)/build-grhsim-simplify.log"

test_grhsim_simplify: test_grhsim_simplify_passes test_grhsim_simplify_determinism test_grhsim_simplify_checkpoint test_grhsim_simplify_firrtl run_grhsim_simplify_hdlbits

test_grhsim_simplify_passes: build_grhsim_simplify
	@set -o pipefail; TMPDIR="$(abspath $(GRHSIM_SIMPLIFY_WORK))/tmp" CCACHE_DIR="$(abspath $(GRHSIM_SIMPLIFY_WORK))/ccache" \
		ctest --test-dir "$(WOLVRIX_BUILD_DIR)" --output-on-failure --no-tests=error -R '^grhsim-simplify-' \
		2>&1 | tee "$(GRHSIM_SIMPLIFY_WORK)/test-grhsim-simplify-passes.log"

run_grhsim_simplify: build_grhsim_simplify
	@test -n "$(GRHSIM_PIPELINE_INPUT)" || { echo 'Set GRHSIM_PIPELINE_INPUT to a SystemVerilog, FIRRTL, or flattened GRH JSON file.'; exit 2; }
	@mkdir -p "$(GRHSIM_SIMPLIFY_OUTPUT)"
	@set -o pipefail; $(GRHSIM_RUN_SIMPLIFY) run --input "$(GRHSIM_PIPELINE_INPUT)" --output "$(GRHSIM_SIMPLIFY_OUTPUT)" \
		$(if $(GRHSIM_PIPELINE_TOP),--top "$(GRHSIM_PIPELINE_TOP)") 2>&1 | tee "$(GRHSIM_SIMPLIFY_OUTPUT)/run.log"

run_grhsim_simplify_hdlbits: build_grhsim_simplify
	@set -o pipefail; $(GRHSIM_RUN_SIMPLIFY) hdlbits --dut-dir "$(GRHSIM_HDLBITS_DUTS)" --output "$(GRHSIM_SIMPLIFY_WORK)/hdlbits" \
		2>&1 | tee "$(GRHSIM_SIMPLIFY_WORK)/run-grhsim-simplify-hdlbits.log"

test_grhsim_simplify_determinism: build_grhsim_simplify
	@set -o pipefail; { status=0; \
		$(GRHSIM_RUN_SIMPLIFY) determinism \
			--input "$(or $(GRHSIM_PIPELINE_INPUT),$(GRHSIM_HDLBITS_DUTS)/dut_118.v)" --output "$(GRHSIM_SIMPLIFY_WORK)/determinism" \
			$(if $(GRHSIM_PIPELINE_TOP),--top "$(GRHSIM_PIPELINE_TOP)",$(if $(GRHSIM_PIPELINE_INPUT),,--top top_module)) || status=1; \
		$(GRHSIM_RUN_SIMPLIFY) determinism --input "$(GRHSIM_HDLBITS_DUTS)/dut_026.v" --top top_module \
			--fixed-points 0 --output "$(GRHSIM_SIMPLIFY_WORK)/determinism/false-cycle" || status=1; \
		$(GRHSIM_RUN_SIMPLIFY) determinism --input "$(GRHSIM_FEEDBACK_FIXTURE)" --top top_module \
			--fixed-points 1 --output "$(GRHSIM_SIMPLIFY_WORK)/determinism/fixed-point" || status=1; \
		exit $$status; \
	} 2>&1 | tee "$(GRHSIM_SIMPLIFY_WORK)/test-grhsim-simplify-determinism.log"

test_grhsim_simplify_checkpoint: build_grhsim_simplify
	@set -o pipefail; $(GRHSIM_RUN_SIMPLIFY) checkpoint-test --input "$(GRHSIM_FEEDBACK_FIXTURE)" \
		--top top_module --output "$(GRHSIM_SIMPLIFY_WORK)/checkpoint-replay" 2>&1 | tee "$(GRHSIM_SIMPLIFY_WORK)/test-grhsim-simplify-checkpoint.log"

test_grhsim_simplify_firrtl: build_grhsim_simplify
	@set -o pipefail; $(GRHSIM_RUN_SIMPLIFY) firrtl --inputs $(foreach file,$(GRHSIM_FIRRTL_FIXTURES),"$(file)") \
		--output "$(GRHSIM_SIMPLIFY_WORK)/firrtl" 2>&1 | tee "$(GRHSIM_SIMPLIFY_WORK)/test-grhsim-simplify-firrtl.log"

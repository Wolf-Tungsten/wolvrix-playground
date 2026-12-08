GRHSIM_SAMPLE_REPLAY_WORK ?= $(GRHSIM_EMIT_WORK)/sample-replay
GRHSIM_SAMPLE_REPLAY_EXE := $(abspath $(WOLVRIX_BUILD_DIR))/bin/grhsim-sample-replay
GRHSIM_SAMPLE_SIZE_EXE := $(abspath $(WOLVRIX_BUILD_DIR))/bin/grhsim-guide-size
GRHSIM_SAMPLE_REPLAY_GRAPH ?=
GRHSIM_SAMPLE_REPLAY_OUTPUT ?= $(GRHSIM_SAMPLE_REPLAY_WORK)/output
GRHSIM_SAMPLE_REPLAY_TOP ?=
GRHSIM_SAMPLE_REPLAY_FIXTURES := $(WOLVRIX_DIR)/tests/emit/data/grhsim-event
GRHSIM_SAMPLE_SIGNATURES ?=
GRHSIM_SAMPLE_SIGNATURE_GROUPS ?=
GRHSIM_SAMPLE_SIGNATURE_QUERY_WORK ?= $(GRHSIM_SAMPLE_REPLAY_WORK)/query-test
GRHSIM_SAMPLE_SIZE_OUTPUT ?= $(GRHSIM_SAMPLE_REPLAY_WORK)/output.size.tsv

.PHONY: build_grhsim_sample_replay run_grhsim_sample_replay test_grhsim_sample_replay \
	test_grhsim_sample_replay_parallel query_grhsim_sample_signatures test_grhsim_sample_signature_query

build_grhsim_sample_replay:
	@mkdir -p "$(GRHSIM_SAMPLE_REPLAY_WORK)/tmp" "$(GRHSIM_SAMPLE_REPLAY_WORK)/ccache"
	+@TMPDIR="$(abspath $(GRHSIM_SAMPLE_REPLAY_WORK))/tmp" CCACHE_DIR="$(abspath $(GRHSIM_SAMPLE_REPLAY_WORK))/ccache" \
		CMAKE_BUILD_PARALLEL_LEVEL="$(GRHSIM_BUILD_JOBS)" $(MAKE) --no-print-directory build \
		WOLVRIX_CMAKE_ARGS='$(WOLVRIX_CMAKE_ARGS) -DSKBUILD_PLATLIB_DIR=.' \
		WOLVRIX_BUILD_TARGETS='grhsim-sample-replay grhsim-guide-size'

run_grhsim_sample_replay:
	@test -n "$(GRHSIM_SAMPLE_REPLAY_GRAPH)" && test -n "$(GRHSIM_SAMPLE_OBJECTS)" && test -n "$(GRHSIM_SAMPLE_TRACE)" || \
		{ echo 'Set GRHSIM_SAMPLE_REPLAY_GRAPH, GRHSIM_SAMPLE_OBJECTS and GRHSIM_SAMPLE_TRACE.' >&2; exit 2; }
	@mkdir -p "$(dir $(GRHSIM_SAMPLE_REPLAY_OUTPUT))"
	@"$(GRHSIM_SAMPLE_REPLAY_EXE)" "$(GRHSIM_SAMPLE_REPLAY_GRAPH)" "$(GRHSIM_SAMPLE_OBJECTS)" \
		"$(GRHSIM_SAMPLE_TRACE)" "$(GRHSIM_SAMPLE_REPLAY_OUTPUT)" $(if $(strip $(GRHSIM_SAMPLE_REPLAY_TOP)),"$(GRHSIM_SAMPLE_REPLAY_TOP)")

query_grhsim_sample_signatures:
	@test -n "$(GRHSIM_SAMPLE_SIGNATURES)" && test -n "$(GRHSIM_SAMPLE_SIGNATURE_GROUPS)" || \
		{ echo 'Set GRHSIM_SAMPLE_SIGNATURES and GRHSIM_SAMPLE_SIGNATURE_GROUPS.' >&2; exit 2; }
	@PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -S "$(REPO_ROOT)/scripts/grhsim/query_sample_signatures.py" \
		"$(GRHSIM_SAMPLE_SIGNATURES)" "$(GRHSIM_SAMPLE_SIGNATURE_GROUPS)"

.PHONY: write_grhsim_sample_size
write_grhsim_sample_size:
	@test -n "$(GRHSIM_SAMPLE_REPLAY_GRAPH)" || \
		{ echo 'Set GRHSIM_SAMPLE_REPLAY_GRAPH.' >&2; exit 2; }
	@mkdir -p "$(dir $(GRHSIM_SAMPLE_SIZE_OUTPUT))"
	@"$(GRHSIM_SAMPLE_SIZE_EXE)" "$(GRHSIM_SAMPLE_REPLAY_GRAPH)" \
		"$(GRHSIM_SAMPLE_SIZE_OUTPUT)" $(if $(strip $(GRHSIM_SAMPLE_REPLAY_TOP)),"$(GRHSIM_SAMPLE_REPLAY_TOP)")

test_grhsim_sample_signature_query:
	@mkdir -p "$(GRHSIM_SAMPLE_SIGNATURE_QUERY_WORK)/tmp"
	@TMPDIR="$(abspath $(GRHSIM_SAMPLE_SIGNATURE_QUERY_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1 \
		$(PYTHON) -S "$(REPO_ROOT)/scripts/grhsim/test_sample_signature_query.py" \
		"$(GRHSIM_SAMPLE_SIGNATURE_QUERY_WORK)/tmp"

test_grhsim_sample_replay: build_grhsim_sample_replay _grhsim_emit_work $(GRHSIM_EMIT_BUILD_DEP)
	+$(MAKE) --no-print-directory run_grhsim_emit GRHSIM_EMIT_SKIP_BUILD=1 GRHSIM_EVENT_SAMPLE=1 \
		GRHSIM_PIPELINE_INPUT="$(GRHSIM_SAMPLE_REPLAY_FIXTURES)/sample_replay.sv" GRHSIM_PIPELINE_TOP=top \
		GRHSIM_EMIT_OUTPUT="$(GRHSIM_SAMPLE_REPLAY_WORK)"
	@TMPDIR="$(abspath $(GRHSIM_SAMPLE_REPLAY_WORK))/tmp" $(GRHSIM_TEST_CXX) $(GRHSIM_TEST_CXXFLAGS) \
		-I"$(GRHSIM_SAMPLE_REPLAY_WORK)/model" "$(GRHSIM_SAMPLE_REPLAY_FIXTURES)/sample_replay_driver.cpp" \
		"$(GRHSIM_SAMPLE_REPLAY_WORK)/model/libgrhsim_top.a" -o "$(GRHSIM_SAMPLE_REPLAY_WORK)/driver"
	@cd "$(GRHSIM_SAMPLE_REPLAY_WORK)" && GRHSIM_SAMPLE_PATH=sample.bin GRHSIM_SAMPLE_START=0 \
		GRHSIM_SAMPLE_LENGTH=3 GRHSIM_SAMPLE_INTERVAL=4 GRHSIM_SAMPLE_COUNT=2 \
		GRHSIM_SAMPLE_EVALS_PER_CYCLE=2 ./driver
	+$(MAKE) --no-print-directory run_grhsim_sample_replay \
		GRHSIM_SAMPLE_REPLAY_GRAPH="$(GRHSIM_SAMPLE_REPLAY_WORK)/simplify/simplify.json" \
		GRHSIM_SAMPLE_OBJECTS="$(GRHSIM_SAMPLE_REPLAY_WORK)/model/sample-objects.tsv" \
		GRHSIM_SAMPLE_TRACE="$(GRHSIM_SAMPLE_REPLAY_WORK)/sample.bin"
	@awk -F '\t' 'NR == 1 { next } { if ($$4 != 6 || $$5 != 6 || $$7 != 0 || $$13 != 24 || $$14 == 0) exit 1 } \
		END { if (NR != 3) exit 1 }' "$(GRHSIM_SAMPLE_REPLAY_OUTPUT).summary.tsv"
	@awk -F '\t' 'NR == FNR { if ($$2 == "input" && $$6 == "clk") clock = $$5; next } \
		$$2 == clock { if ($$3 != 6 || $$4 != 5 || $$5 != 5) exit 1; ++windows } \
		END { if (windows != 2) exit 1 }' \
		"$(GRHSIM_SAMPLE_REPLAY_WORK)/model/sample-objects.tsv" "$(GRHSIM_SAMPLE_REPLAY_OUTPUT).counts.tsv"

test_grhsim_sample_replay_parallel: test_grhsim_sample_replay
	+GRHSIM_SAMPLE_REPLAY_THREADS=1 $(MAKE) --no-print-directory run_grhsim_sample_replay \
		GRHSIM_SAMPLE_REPLAY_GRAPH="$(GRHSIM_SAMPLE_REPLAY_WORK)/simplify/simplify.json" \
		GRHSIM_SAMPLE_OBJECTS="$(GRHSIM_SAMPLE_REPLAY_WORK)/model/sample-objects.tsv" \
		GRHSIM_SAMPLE_TRACE="$(GRHSIM_SAMPLE_REPLAY_WORK)/sample.bin" \
		GRHSIM_SAMPLE_REPLAY_OUTPUT="$(GRHSIM_SAMPLE_REPLAY_WORK)/serial"
	+GRHSIM_SAMPLE_REPLAY_THREADS=2 $(MAKE) --no-print-directory run_grhsim_sample_replay \
		GRHSIM_SAMPLE_REPLAY_GRAPH="$(GRHSIM_SAMPLE_REPLAY_WORK)/simplify/simplify.json" \
		GRHSIM_SAMPLE_OBJECTS="$(GRHSIM_SAMPLE_REPLAY_WORK)/model/sample-objects.tsv" \
		GRHSIM_SAMPLE_TRACE="$(GRHSIM_SAMPLE_REPLAY_WORK)/sample.bin" \
		GRHSIM_SAMPLE_REPLAY_OUTPUT="$(GRHSIM_SAMPLE_REPLAY_WORK)/parallel"
	@$(PYTHON) -S "$(REPO_ROOT)/scripts/grhsim/test_sample_signature_output.py" \
		"$(GRHSIM_SAMPLE_REPLAY_WORK)/serial" "$(GRHSIM_SAMPLE_REPLAY_WORK)/parallel"

GRHSIM_RUNTIME_FIXTURES := $(WOLVRIX_DIR)/tests/emit/data/grhsim-event
GRHSIM_RUNTIME_WORK := $(GRHSIM_EMIT_WORK)/runtime

.PHONY: test_grhsim_emit_runtime test_grhsim_emit_sample_runtime _grhsim_emit_runtime_driver
test_grhsim_emit_runtime: _grhsim_emit_work $(GRHSIM_EMIT_BUILD_DEP)
	@mkdir -p "$(GRHSIM_RUNTIME_WORK)"
	@cp "$(GRHSIM_RUNTIME_FIXTURES)/runtime.hex" "$(GRHSIM_RUNTIME_FIXTURES)/runtime.bin" "$(GRHSIM_RUNTIME_WORK)"
	$(MAKE) --no-print-directory run_grhsim_emit GRHSIM_EMIT_SKIP_BUILD=1 \
		GRHSIM_PIPELINE_INPUT="$(GRHSIM_RUNTIME_FIXTURES)/runtime.sv" GRHSIM_PIPELINE_TOP=top \
		GRHSIM_EMIT_OUTPUT="$(GRHSIM_RUNTIME_WORK)"
	$(MAKE) --no-print-directory _grhsim_emit_runtime_driver
	@cd "$(GRHSIM_RUNTIME_WORK)" && : >written.log && ./driver >stdout.log 2>stderr.log
	@printf '%s\n' 'wide=deadbeef0123456789ab' 'byte=5a' 'format=top:  5a:005a:5a  :1011010:5A' \
		'readmem and file task passed' | \
		diff -u - "$(GRHSIM_RUNTIME_WORK)/stdout.log"
	@cd "$(GRHSIM_RUNTIME_WORK)" && ./driver finish >finish.log 2>&1
	@cd "$(GRHSIM_RUNTIME_WORK)" && { ./driver fatal >fatal.log 2>&1; status=$$?; test $$status -eq 1; }
	@printf '%s\n' '[fatal] requested failure' | diff -u - "$(GRHSIM_RUNTIME_WORK)/fatal.log"
	@cd "$(GRHSIM_RUNTIME_WORK)" && ./driver assert >assert.out 2>assert.err
	@cd "$(GRHSIM_RUNTIME_WORK)" && printf '%s\n' 'address passed' 'address passed' | diff -u - assert.out
	@cd "$(GRHSIM_RUNTIME_WORK)" && sed -E 's# at (.*/)?runtime.sv:[0-9]+:[0-9]+$$# at runtime.sv#' assert.err | \
		diff -u <(for n in 1 2; do printf '%s\n' '[error] Assertion failed at runtime.sv' '[warning] zero address'; done) -
	@echo "F54 staged runtime passed: $(GRHSIM_RUNTIME_WORK)"

test_grhsim_emit_sample_runtime: _grhsim_emit_work $(GRHSIM_EMIT_BUILD_DEP)
	@mkdir -p "$(GRHSIM_RUNTIME_WORK)"
	@cp "$(GRHSIM_RUNTIME_FIXTURES)/runtime.hex" "$(GRHSIM_RUNTIME_FIXTURES)/runtime.bin" "$(GRHSIM_RUNTIME_WORK)"
	+$(MAKE) --no-print-directory run_grhsim_emit GRHSIM_EMIT_SKIP_BUILD=1 GRHSIM_EVENT_SAMPLE=1 \
		GRHSIM_PIPELINE_INPUT="$(GRHSIM_RUNTIME_FIXTURES)/runtime.sv" GRHSIM_PIPELINE_TOP=top \
		GRHSIM_EMIT_OUTPUT="$(GRHSIM_RUNTIME_WORK)"
	+$(MAKE) --no-print-directory _grhsim_emit_runtime_driver
	@cd "$(GRHSIM_RUNTIME_WORK)" && : >written.log && \
		GRHSIM_SAMPLE_PATH=sample.bin GRHSIM_SAMPLE_START=0 GRHSIM_SAMPLE_LENGTH=2 \
		GRHSIM_SAMPLE_INTERVAL=2 GRHSIM_SAMPLE_COUNT=2 ./driver >stdout.log 2>stderr.log
	@rg -Fx 'readmem and file task passed' "$(GRHSIM_RUNTIME_WORK)/stdout.log"
	@cd "$(GRHSIM_RUNTIME_WORK)" && \
		GRHSIM_SAMPLE_PATH=sample-terminate.bin GRHSIM_SAMPLE_LENGTH=5 ./driver finish >finish.log 2>&1
	+$(MAKE) --no-print-directory grhsim_read_sample \
		GRHSIM_SAMPLE_OBJECTS="$(GRHSIM_RUNTIME_WORK)/model/sample-objects.tsv" \
		GRHSIM_SAMPLE_TRACE="$(GRHSIM_RUNTIME_WORK)/sample.bin" \
		GRHSIM_SAMPLE_READER_COUNTS="$(GRHSIM_RUNTIME_WORK)/sample-counts.tsv" \
		GRHSIM_SAMPLE_READER_SUMMARY="$(GRHSIM_RUNTIME_WORK)/sample-summary.json"
	+$(MAKE) --no-print-directory grhsim_read_sample \
		GRHSIM_SAMPLE_OBJECTS="$(GRHSIM_RUNTIME_WORK)/model/sample-objects.tsv" \
		GRHSIM_SAMPLE_TRACE="$(GRHSIM_RUNTIME_WORK)/sample-terminate.bin" \
		GRHSIM_SAMPLE_READER_COUNTS="$(GRHSIM_RUNTIME_WORK)/terminate-counts.tsv" \
		GRHSIM_SAMPLE_READER_SUMMARY="$(GRHSIM_RUNTIME_WORK)/terminate-summary.json"
	@jq -e '.coverage.memory.observed.objects == 2 and (.windows | length == 2 and all(.complete))' \
		"$(GRHSIM_RUNTIME_WORK)/sample-summary.json" >/dev/null
	@jq -e '.windows | length == 1 and .[0].terminal_evals == 1 and .[0].completed_cycles == 3' \
		"$(GRHSIM_RUNTIME_WORK)/terminate-summary.json" >/dev/null

_grhsim_emit_runtime_driver:
	$(GRHSIM_TEST_CXX) $(GRHSIM_TEST_CXXFLAGS) -I"$(GRHSIM_RUNTIME_WORK)/model" \
		"$(GRHSIM_RUNTIME_FIXTURES)/runtime_driver.cpp" "$(GRHSIM_RUNTIME_WORK)/model/libgrhsim_top.a" \
		-o "$(GRHSIM_RUNTIME_WORK)/driver"

GRHSIM_RUNTIME_FIXTURES := $(WOLVRIX_DIR)/tests/emit/data/grhsim-event
GRHSIM_RUNTIME_WORK := $(GRHSIM_EMIT_WORK)/runtime

.PHONY: test_grhsim_emit_runtime _grhsim_emit_runtime_driver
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
	@echo "F54 staged runtime passed: $(GRHSIM_RUNTIME_WORK)"

_grhsim_emit_runtime_driver:
	$(GRHSIM_TEST_CXX) $(GRHSIM_TEST_CXXFLAGS) -I"$(GRHSIM_RUNTIME_WORK)/model" \
		"$(GRHSIM_RUNTIME_FIXTURES)/runtime_driver.cpp" "$(GRHSIM_RUNTIME_WORK)/model/libgrhsim_top.a" \
		-o "$(GRHSIM_RUNTIME_WORK)/driver"

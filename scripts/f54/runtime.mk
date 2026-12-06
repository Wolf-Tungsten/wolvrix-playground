F54_RUNTIME_FIXTURES := $(WOLVRIX_DIR)/tests/emit/data/f54
F54_RUNTIME_WORK := $(F54_R03_WORK)/runtime

.PHONY: test_f54_stage3_runtime _f54_stage3_runtime_driver
test_f54_stage3_runtime: _f54_stage3_work $(F54_STAGE3_BUILD_DEP)
	@mkdir -p "$(F54_RUNTIME_WORK)"
	@cp "$(F54_RUNTIME_FIXTURES)/runtime.hex" "$(F54_RUNTIME_FIXTURES)/runtime.bin" "$(F54_RUNTIME_WORK)"
	$(MAKE) --no-print-directory run_f54_stage3 F54_STAGE3_SKIP_BUILD=1 \
		F54_INPUT="$(F54_RUNTIME_FIXTURES)/runtime.sv" F54_TOP=top \
		F54_STAGE3_OUTPUT="$(F54_RUNTIME_WORK)"
	$(MAKE) --no-print-directory _f54_stage3_runtime_driver
	@cd "$(F54_RUNTIME_WORK)" && : >written.log && ./driver >stdout.log 2>stderr.log
	@printf '%s\n' 'wide=deadbeef0123456789ab' 'byte=5a' 'format=top:  5a:005a:5a  :1011010:5A' \
		'readmem and file task passed' | \
		diff -u - "$(F54_RUNTIME_WORK)/stdout.log"
	@cd "$(F54_RUNTIME_WORK)" && ./driver finish >finish.log 2>&1
	@cd "$(F54_RUNTIME_WORK)" && { ./driver fatal >fatal.log 2>&1; status=$$?; test $$status -eq 1; }
	@printf '%s\n' '[fatal] requested failure' | diff -u - "$(F54_RUNTIME_WORK)/fatal.log"
	@echo "F54 staged runtime passed: $(F54_RUNTIME_WORK)"

_f54_stage3_runtime_driver:
	$(F54_STAGE3_CXX) $(F54_STAGE3_CXXFLAGS) -I"$(F54_RUNTIME_WORK)/model" \
		"$(F54_RUNTIME_FIXTURES)/runtime_driver.cpp" "$(F54_RUNTIME_WORK)/model/libgrhsim_top.a" \
		-o "$(F54_RUNTIME_WORK)/driver"

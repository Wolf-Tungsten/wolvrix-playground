F54_DIFFTEST_WORK ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F54/rounds/R05/difftest
F54_DIFFTEST_FROZEN ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F49/inputs
F54_DIFFTEST_XS := $(REPO_ROOT)/testcase/xiangshan/difftest
F54_DIFFTEST_HOST := $(F54_DIFFTEST_XS)/src/test/csrc
F54_DIFFTEST_COMMON := $(F54_DIFFTEST_HOST)/common
F54_DIFFTEST_GENERATED := $(F54_DIFFTEST_FROZEN)/harness-inputs/generated-src
F54_DIFFTEST_FIXTURES := $(WOLVRIX_DIR)/tests/emit/data/f54
F54_DIFFTEST_PYTHON = TMPDIR="$(F54_DIFFTEST_WORK)/tmp" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -S \
	"$(REPO_ROOT)/scripts/f54/difftest.py" --frozen "$(F54_DIFFTEST_FROZEN)" --difftest "$(F54_DIFFTEST_XS)" \
	--fixtures "$(F54_DIFFTEST_FIXTURES)" --output "$(F54_DIFFTEST_WORK)"

.PHONY: test_f54_difftest generate_f54_difftest _f54_difftest_link
generate_f54_difftest:
	@mkdir -p "$(F54_DIFFTEST_WORK)/tmp"
	@$(F54_DIFFTEST_PYTHON) generate

test_f54_difftest: generate_f54_difftest
	+$(if $(filter 1,$(F54_STAGE3_SKIP_BUILD)),:,$(MAKE) --no-print-directory build_f54_stage3 F54_R03_WORK="$(F54_DIFFTEST_WORK)")
	$(MAKE) --no-print-directory run_f54_stage3 F54_STAGE3_SKIP_BUILD=1 \
		F54_DYNAMIC_COUNTS=1 \
		F54_R03_WORK="$(F54_DIFFTEST_WORK)" F54_INPUT="$(F54_DIFFTEST_WORK)/SimTop.sv" F54_TOP=SimTop \
		F54_STAGE3_OUTPUT="$(F54_DIFFTEST_WORK)"
	@set -o pipefail; $(F54_DIFFTEST_PYTHON) audit 2>&1 | tee "$(F54_DIFFTEST_WORK)/audit.log"
	+@set -o pipefail; $(MAKE) --no-print-directory _f54_difftest_link 2>&1 | tee "$(F54_DIFFTEST_WORK)/link.log"
	@set -o pipefail; cd "$(F54_DIFFTEST_WORK)" && ./driver 2>&1 | tee driver.log

_f54_difftest_link:
	@printf '%s\n' '#pragma once' '#include "grhsim_SimTop.hpp"' 'using GrhSIMModel = GrhSIM_SimTop;' \
		>"$(F54_DIFFTEST_WORK)/grhsim_model_select.hpp"
	TMPDIR="$(F54_DIFFTEST_WORK)/tmp" $(F54_STAGE3_CXX) $(F54_STAGE3_CXXFLAGS) \
		-DGRHSIM -DNUM_CORES=1 -DWOLVRIX_GRHSIM_PERF=1 -DSDCARD_IMAGE='"sd.img"' \
		-ffunction-sections -fdata-sections -Wl,--gc-sections \
		-I"$(F54_DIFFTEST_WORK)" -I"$(F54_DIFFTEST_WORK)/model" -I"$(F54_DIFFTEST_FIXTURES)" \
		-I"$(F54_DIFFTEST_GENERATED)" -I"$(F54_DIFFTEST_XS)/config" -I"$(F54_DIFFTEST_COMMON)" \
		-I"$(F54_DIFFTEST_HOST)/difftest" -I"$(F54_DIFFTEST_HOST)/emu" -I"$(F54_DIFFTEST_HOST)/grhsim" \
		-I"$(WOLVRIX_DIR)/external/slang/external/ieee1800" \
		"$(F54_DIFFTEST_WORK)/abi_check.cpp" "$(F54_DIFFTEST_FIXTURES)/difftest_driver.cpp" \
		"$(F54_DIFFTEST_GENERATED)/difftest-dpic.cpp" "$(F54_DIFFTEST_HOST)/grhsim/grhsim.cpp" \
		$(foreach src,ram flash sdcard SimJTAG remote_bitbang common,"$(F54_DIFFTEST_COMMON)/$(src).cpp") \
		"$(F54_DIFFTEST_WORK)/model/libgrhsim_SimTop.a" -o "$(F54_DIFFTEST_WORK)/driver"

F54_CLOCKS_SD_WORK ?= $(abspath $(F54_DIFFTEST_WORK)/../clocks-sd)
F54_CLOCKS_SD_RTL := $(F54_DIFFTEST_FROZEN)/rtl-build/rtl
F54_CLOCKS_SD_FROZEN := ClockGate.sv AsyncResetSynchronizerPrimitiveShiftReg_d3_i0.sv AsyncResetSynchronizerShiftReg_w1_d3_i0.sv SDCardHelper.v

.PHONY: test_f54_clocks_sd _f54_clocks_sd_link
test_f54_clocks_sd: F54_R03_WORK = $(F54_CLOCKS_SD_WORK)
test_f54_clocks_sd:
	@mkdir -p "$(F54_CLOCKS_SD_WORK)" "$(abspath $(F54_R03_WORK))/tmp"
	+$(if $(filter 1,$(F54_STAGE3_SKIP_BUILD)),:,$(MAKE) --no-print-directory build_f54_stage3_reference F54_R03_WORK="$(F54_CLOCKS_SD_WORK)")
	@cat $(addprefix "$(F54_CLOCKS_SD_RTL)/",$(F54_CLOCKS_SD_FROZEN)) \
		"$(F54_DIFFTEST_FIXTURES)/clocks_sd.sv" >"$(F54_CLOCKS_SD_WORK)/top.sv"
	@set -o pipefail; $(F54_RUN_STAGE3) run --input "$(F54_CLOCKS_SD_WORK)/top.sv" \
		--top top --output "$(F54_CLOCKS_SD_WORK)/event-staged" 2>&1 | tee "$(F54_CLOCKS_SD_WORK)/staged.log"
	@set -o pipefail; $(F54_RUN_STAGE3) run --input "$(F54_CLOCKS_SD_WORK)/top.sv" \
		--top top --model event --kind fixture --output "$(F54_CLOCKS_SD_WORK)/event" 2>&1 | tee "$(F54_CLOCKS_SD_WORK)/event.log"
	@"$(F54_REFERENCE_EXECUTABLE)" compare "$(F54_CLOCKS_SD_WORK)/event-staged/stage2/stage2.json" \
		"$(F54_CLOCKS_SD_WORK)" r05-clocks-sd
	+@set -o pipefail; $(MAKE) --no-print-directory _f54_clocks_sd_link F54_CLOCKS_SD_MODEL=event-staged \
		2>&1 | tee "$(F54_CLOCKS_SD_WORK)/link-staged.log"
	+@set -o pipefail; $(MAKE) --no-print-directory _f54_clocks_sd_link F54_CLOCKS_SD_MODEL=event \
		2>&1 | tee "$(F54_CLOCKS_SD_WORK)/link-event.log"
	@cd "$(F54_CLOCKS_SD_WORK)" && ./event-staged/driver >staged.trace && ./event/driver >event.trace
	@cd "$(F54_CLOCKS_SD_WORK)" && { status=0; diff -u expected.txt staged.trace >stage2-staged.diff || status=1; \
		diff -u expected.txt event.trace >stage2-event.diff || status=1; exit $$status; }

_f54_clocks_sd_link:
	TMPDIR="$(F54_CLOCKS_SD_WORK)/tmp" $(F54_STAGE3_CXX) $(F54_STAGE3_CXXFLAGS) \
		$(if $(filter event,$(F54_CLOCKS_SD_MODEL)),-DF54_EXISTING_EVENT) \
		-I"$(F54_CLOCKS_SD_WORK)/$(F54_CLOCKS_SD_MODEL)/model" \
		"$(F54_DIFFTEST_FIXTURES)/clocks_sd_driver.cpp" \
		"$(F54_CLOCKS_SD_WORK)/$(F54_CLOCKS_SD_MODEL)/model/libgrhsim_top.a" \
		-o "$(F54_CLOCKS_SD_WORK)/$(F54_CLOCKS_SD_MODEL)/driver"

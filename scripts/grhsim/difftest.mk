GRHSIM_DIFFTEST_WORK ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F54/rounds/R05/difftest
GRHSIM_DIFFTEST_FROZEN ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F49/inputs
GRHSIM_DIFFTEST_XS := $(REPO_ROOT)/testcase/xiangshan/difftest
GRHSIM_DIFFTEST_HOST := $(GRHSIM_DIFFTEST_XS)/src/test/csrc
GRHSIM_DIFFTEST_COMMON := $(GRHSIM_DIFFTEST_HOST)/common
GRHSIM_DIFFTEST_GENERATED := $(GRHSIM_DIFFTEST_FROZEN)/harness-inputs/generated-src
GRHSIM_DIFFTEST_FIXTURES := $(WOLVRIX_DIR)/tests/emit/data/grhsim-event
GRHSIM_DIFFTEST_PYTHON = TMPDIR="$(GRHSIM_DIFFTEST_WORK)/tmp" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -S \
	"$(REPO_ROOT)/scripts/grhsim/difftest.py" --frozen "$(GRHSIM_DIFFTEST_FROZEN)" --difftest "$(GRHSIM_DIFFTEST_XS)" \
	--fixtures "$(GRHSIM_DIFFTEST_FIXTURES)" --output "$(GRHSIM_DIFFTEST_WORK)"

.PHONY: test_grhsim_difftest generate_grhsim_difftest _grhsim_difftest_link
generate_grhsim_difftest:
	@mkdir -p "$(GRHSIM_DIFFTEST_WORK)/tmp"
	@$(GRHSIM_DIFFTEST_PYTHON) generate

test_grhsim_difftest: generate_grhsim_difftest
	+$(if $(filter 1,$(GRHSIM_EMIT_SKIP_BUILD)),:,$(MAKE) --no-print-directory build_grhsim_emit_tools GRHSIM_EMIT_WORK="$(GRHSIM_DIFFTEST_WORK)")
	$(MAKE) --no-print-directory run_grhsim_emit GRHSIM_EMIT_SKIP_BUILD=1 \
		GRHSIM_EVENT_DYNAMIC_COUNTS=1 \
		GRHSIM_EMIT_WORK="$(GRHSIM_DIFFTEST_WORK)" GRHSIM_PIPELINE_INPUT="$(GRHSIM_DIFFTEST_WORK)/SimTop.sv" GRHSIM_PIPELINE_TOP=SimTop \
		GRHSIM_EMIT_OUTPUT="$(GRHSIM_DIFFTEST_WORK)"
	@set -o pipefail; $(GRHSIM_DIFFTEST_PYTHON) audit 2>&1 | tee "$(GRHSIM_DIFFTEST_WORK)/audit.log"
	+@set -o pipefail; $(MAKE) --no-print-directory _grhsim_difftest_link 2>&1 | tee "$(GRHSIM_DIFFTEST_WORK)/link.log"
	@set -o pipefail; cd "$(GRHSIM_DIFFTEST_WORK)" && ./driver 2>&1 | tee driver.log

_grhsim_difftest_link:
	@printf '%s\n' '#pragma once' '#include "grhsim_SimTop.hpp"' 'using GrhSIMModel = GrhSIM_SimTop;' \
		>"$(GRHSIM_DIFFTEST_WORK)/grhsim_model_select.hpp"
	TMPDIR="$(GRHSIM_DIFFTEST_WORK)/tmp" $(GRHSIM_TEST_CXX) $(GRHSIM_TEST_CXXFLAGS) \
		-DGRHSIM -DNUM_CORES=1 -DWOLVRIX_GRHSIM_PERF=1 -DSDCARD_IMAGE='"sd.img"' \
		-ffunction-sections -fdata-sections -Wl,--gc-sections \
		-I"$(GRHSIM_DIFFTEST_WORK)" -I"$(GRHSIM_DIFFTEST_WORK)/model" -I"$(GRHSIM_DIFFTEST_FIXTURES)" \
		-I"$(GRHSIM_DIFFTEST_GENERATED)" -I"$(GRHSIM_DIFFTEST_XS)/config" -I"$(GRHSIM_DIFFTEST_COMMON)" \
		-I"$(GRHSIM_DIFFTEST_HOST)/difftest" -I"$(GRHSIM_DIFFTEST_HOST)/emu" -I"$(GRHSIM_DIFFTEST_HOST)/grhsim" \
		-I"$(WOLVRIX_DIR)/external/slang/external/ieee1800" \
		"$(GRHSIM_DIFFTEST_WORK)/abi_check.cpp" "$(GRHSIM_DIFFTEST_FIXTURES)/difftest_driver.cpp" \
		"$(GRHSIM_DIFFTEST_GENERATED)/difftest-dpic.cpp" "$(GRHSIM_DIFFTEST_HOST)/grhsim/grhsim.cpp" \
		$(foreach src,ram flash sdcard SimJTAG remote_bitbang common,"$(GRHSIM_DIFFTEST_COMMON)/$(src).cpp") \
		"$(GRHSIM_DIFFTEST_WORK)/model/libgrhsim_SimTop.a" -o "$(GRHSIM_DIFFTEST_WORK)/driver"

GRHSIM_CLOCKS_SD_WORK ?= $(abspath $(GRHSIM_DIFFTEST_WORK)/../clocks-sd)
GRHSIM_CLOCKS_SD_RTL := $(GRHSIM_DIFFTEST_FROZEN)/rtl-build/rtl
GRHSIM_CLOCKS_SD_FROZEN := ClockGate.sv AsyncResetSynchronizerPrimitiveShiftReg_d3_i0.sv AsyncResetSynchronizerShiftReg_w1_d3_i0.sv SDCardHelper.v

.PHONY: test_grhsim_clocks_sd _grhsim_clocks_sd_link
test_grhsim_clocks_sd: GRHSIM_EMIT_WORK = $(GRHSIM_CLOCKS_SD_WORK)
test_grhsim_clocks_sd:
	@mkdir -p "$(GRHSIM_CLOCKS_SD_WORK)" "$(abspath $(GRHSIM_EMIT_WORK))/tmp"
	+$(if $(filter 1,$(GRHSIM_EMIT_SKIP_BUILD)),:,$(MAKE) --no-print-directory build_grhsim_emit_reference GRHSIM_EMIT_WORK="$(GRHSIM_CLOCKS_SD_WORK)")
	@cat $(addprefix "$(GRHSIM_CLOCKS_SD_RTL)/",$(GRHSIM_CLOCKS_SD_FROZEN)) \
		"$(GRHSIM_DIFFTEST_FIXTURES)/clocks_sd.sv" >"$(GRHSIM_CLOCKS_SD_WORK)/top.sv"
	@set -o pipefail; $(GRHSIM_RUN_EMIT) run --input "$(GRHSIM_CLOCKS_SD_WORK)/top.sv" \
		--top top --output "$(GRHSIM_CLOCKS_SD_WORK)/event-staged" 2>&1 | tee "$(GRHSIM_CLOCKS_SD_WORK)/staged.log"
	@set -o pipefail; $(GRHSIM_RUN_EMIT) run --input "$(GRHSIM_CLOCKS_SD_WORK)/top.sv" \
		--top top --model event --kind fixture --output "$(GRHSIM_CLOCKS_SD_WORK)/event" 2>&1 | tee "$(GRHSIM_CLOCKS_SD_WORK)/event.log"
	@"$(GRHSIM_REFERENCE_EXECUTABLE)" compare "$(GRHSIM_CLOCKS_SD_WORK)/event-staged/partition/partition.json" \
		"$(GRHSIM_CLOCKS_SD_WORK)" r05-clocks-sd
	+@set -o pipefail; $(MAKE) --no-print-directory _grhsim_clocks_sd_link GRHSIM_CLOCKS_SD_MODEL=event-staged \
		2>&1 | tee "$(GRHSIM_CLOCKS_SD_WORK)/link-staged.log"
	+@set -o pipefail; $(MAKE) --no-print-directory _grhsim_clocks_sd_link GRHSIM_CLOCKS_SD_MODEL=event \
		2>&1 | tee "$(GRHSIM_CLOCKS_SD_WORK)/link-event.log"
	@cd "$(GRHSIM_CLOCKS_SD_WORK)" && ./event-staged/driver >staged.trace && ./event/driver >event.trace
	@cd "$(GRHSIM_CLOCKS_SD_WORK)" && { status=0; diff -u expected.txt staged.trace >partition-staged.diff || status=1; \
		diff -u expected.txt event.trace >partition-event.diff || status=1; exit $$status; }

_grhsim_clocks_sd_link:
	TMPDIR="$(GRHSIM_CLOCKS_SD_WORK)/tmp" $(GRHSIM_TEST_CXX) $(GRHSIM_TEST_CXXFLAGS) \
		$(if $(filter event,$(GRHSIM_CLOCKS_SD_MODEL)),-DGRHSIM_TEST_LEGACY_EVENT) \
		-I"$(GRHSIM_CLOCKS_SD_WORK)/$(GRHSIM_CLOCKS_SD_MODEL)/model" \
		"$(GRHSIM_DIFFTEST_FIXTURES)/clocks_sd_driver.cpp" \
		"$(GRHSIM_CLOCKS_SD_WORK)/$(GRHSIM_CLOCKS_SD_MODEL)/model/libgrhsim_top.a" \
		-o "$(GRHSIM_CLOCKS_SD_WORK)/$(GRHSIM_CLOCKS_SD_MODEL)/driver"

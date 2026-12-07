# Rebuild the standalone ROB in a fresh directory with the shared GSIM rules.
LOGPERF_ROB_SOURCE_INPUT ?= $(ROB_ROOT)/input
LOGPERF_ROB_WORK := $(abspath $(LOGPERF_ROUND))/rob
LOGPERF_ROB_ARGS = ROB_WORK="$(LOGPERF_ROB_WORK)" ROB_INPUT_DIR="$(LOGPERF_ROB_WORK)/input" \
    ROB_GENERATE_TIMEOUT=$(LOGPERF_GENERATE_LIMIT)s ROB_COMPILE_TIMEOUT=$(LOGPERF_COMPILE_LIMIT)s \
    ROB_MODEL_JOBS="$(LOGPERF_JOBS)"

.PHONY: logperf_check_rob_gsim
logperf_check_rob_gsim:
	@test -s "$(LOGPERF_ROB_SOURCE_INPUT)/Rob_gsim.fir" && test -f "$(LOGPERF_ROB_SOURCE_INPUT)/.extracted"
	@mkdir -p "$(LOGPERF_ROB_WORK)/input" "$(LOGPERF_ROB_WORK)/tmp" "$(abspath $(LOGPERF_ROOT))/tmp"
	@ln -sfn "$(abspath $(LOGPERF_ROB_SOURCE_INPUT))/Rob_gsim.fir" "$(LOGPERF_ROB_WORK)/input/Rob_gsim.fir"
	@touch "$(LOGPERF_ROB_WORK)/input/.extracted"
	@$(call logperf_note,开始独立 ROB GSIM 生成)
	@$(call logperf_cap,rob-gsim-generate,$(LOGPERF_GENERATE_LIMIT),$(LOGPERF_GENERATE_MEMORY)) \
	    $(logperf_recursive) rob_model_generate-gsim $(LOGPERF_ROB_ARGS) >"$(LOGPERF_ROUND)/rob-gsim-generate.log" 2>&1
	@test -s "$(LOGPERF_ROB_WORK)/gsim/model/Rob.h"
	@$(call logperf_note,独立 ROB GSIM 生成完成，$(call logperf_result,rob-gsim-generate))
	@$(call logperf_note,开始独立 ROB GSIM 编译)
	@$(call logperf_cap,rob-gsim-compile,$(LOGPERF_COMPILE_LIMIT),$(LOGPERF_COMPILE_MEMORY)) \
	    $(logperf_recursive) rob_model_compile-gsim $(LOGPERF_ROB_ARGS) >"$(LOGPERF_ROUND)/rob-gsim-compile.log" 2>&1
	@test -s "$(LOGPERF_ROB_WORK)/gsim/objects.rsp"
	@$(call logperf_note,独立 ROB GSIM 编译完成，$(call logperf_result,rob-gsim-compile))


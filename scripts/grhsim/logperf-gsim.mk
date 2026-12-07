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

.PHONY: logperf_gsim_tu7 _logperf_gsim_tu7
LOGPERF_GSIM_R61 := $(REPO_ROOT)/ptmp/firrtl-ingest/F54/logperf/r61/gsim
LOGPERF_GSIM_R60 := $(REPO_ROOT)/ptmp/firrtl-ingest/F54/logperf/r60/gsim
LOGPERF_GSIM_R61_ROUND := $(REPO_ROOT)/ptmp/firrtl-ingest/F54/rounds/R61
LOGPERF_GSIM_TU7_CPU ?= 31

# Trace packing can run concurrently with the isolated translation unit.
logperf_gsim_tu7: private LOGPERF_ROOT = $(LOGPERF_GSIM_R61)/..
logperf_gsim_tu7: private LOGPERF_ROUND = $(LOGPERF_GSIM_R61_ROUND)
logperf_gsim_tu7:
	@mkdir -p "$(LOGPERF_GSIM_R61)/obj" "$(abspath $(LOGPERF_ROOT))/tmp"
	@test -s "$(LOGPERF_GSIM_R60)/model/LogPerfEndpoint7.cpp"
	@status=0; $(call logperf_note,开始 GSIM TU7 单核编译，硬限 2400 秒 / 48 GiB); \
	    $(LOGPERF_ENV) flock -n "$(LOGPERF_ROUND)/gsim-tu7.lock" \
	    "$(LOGPERF_PYTHON)" -S "$(REPO_ROOT)/scripts/run_resource_capped.py" \
	    --memory-max-bytes "$(LOGPERF_COMPILE_MEMORY)" --runtime-max-seconds 2400 \
	    --output "$(LOGPERF_ROUND)/gsim-tu7.resources.json" -- \
	    taskset -c "$(LOGPERF_GSIM_TU7_CPU)" $(logperf_recursive) _logperf_gsim_tu7 \
	    >"$(LOGPERF_ROUND)/gsim-tu7.log" 2>&1 || status=$$?; \
	    $(call logperf_note,GSIM TU7 编译退出 $$status，$(call logperf_result,gsim-tu7)); exit $$status

_logperf_gsim_tu7:
	@ln -sfnT "$(LOGPERF_GSIM_R60)/model" "$(LOGPERF_GSIM_R61)/model"
	+@$(MAKE) --no-print-directory -f "$(LOGPERF_SCRIPTS)/rob-gsim-build.mk" -j1 \
	    MODEL="$(LOGPERF_GSIM_R61)" TOP=LogPerfEndpoint CXX="$(LOGPERF_CXX)" CXXFLAGS="$(LOGPERF_GSIM_CXXFLAGS)" \
	    "$(LOGPERF_GSIM_R61)/obj/LogPerfEndpoint7.o"
	@test -s "$(LOGPERF_GSIM_R61)/obj/LogPerfEndpoint7.o"

.PHONY: logperf_gsim_link _logperf_gsim_link logperf_gsim_static logperf_gsim_ratios _logperf_gsim_ratios
logperf_gsim_link: private LOGPERF_ROOT = $(LOGPERF_GSIM_R61)/..
logperf_gsim_link: private LOGPERF_ROUND = $(LOGPERF_GSIM_R61_ROUND)
logperf_gsim_link:
	@test -s "$(LOGPERF_GSIM_R61)/obj/LogPerfEndpoint7.o"
	@status=0; $(call logperf_note,开始链接 GSIM); \
	    $(call logperf_cap,gsim-link,120,$(LOGPERF_COMPILE_MEMORY)) \
	    $(logperf_recursive) _logperf_gsim_link LOGPERF_ROOT="$(abspath $(LOGPERF_ROOT))" LOGPERF_ROUTE=gsim \
	    >"$(LOGPERF_ROUND)/gsim-link.log" 2>&1 || status=$$?; \
	    $(call logperf_note,GSIM 链接退出 $$status，$(call logperf_result,gsim-link)); exit $$status

_logperf_gsim_link:
	@set -eu; for unit in {0..8}; do \
	    source="$(LOGPERF_GSIM_R60)/obj/LogPerfEndpoint$$unit.o"; \
	    object="$(LOGPERF_GSIM_R61)/obj/LogPerfEndpoint$$unit.o"; \
	    if (( unit != 7 )); then test -s "$$source"; ln -sfnT "$$source" "$$object"; fi; \
	    test -s "$$object"; printf '%s\n' "$$object"; \
	done >"$(LOGPERF_GSIM_R61)/objects.rsp.partial"
	@mv "$(LOGPERF_GSIM_R61)/objects.rsp.partial" "$(LOGPERF_GSIM_R61)/objects.rsp"
	+@$(logperf_recursive) _logperf_link

logperf_gsim_static:
	@test -x "$(LOGPERF_GSIM_R61)/smoke"
	+@$(MAKE) --no-print-directory -f "$(LOGPERF_SCRIPTS)/logperf-statics.mk" logperf-static-gsim \
	    ROUND="$(LOGPERF_GSIM_R61_ROUND)" LOGPERF_GSIM_ROOT="$(LOGPERF_GSIM_R61)"
	+@$(logperf_recursive) logperf_gsim_ratios

logperf_gsim_ratios:
	+@$(call logperf_r61_cap,gsim-ratios,30,$(LOGPERF_TASK_MEMORY)) $(logperf_recursive) _logperf_gsim_ratios

_logperf_gsim_ratios:
	@jq -e -n --slurpfile staged "$(LOGPERF_GSIM_R61_ROUND)/../R60/statics/event-staged.json" \
	    --slurpfile gsim "$(LOGPERF_GSIM_R61_ROUND)/statics/gsim.json" \
	    'def ratios($$n; $$d): {static_instructions: ($$n.static_instructions / $$d.static_instructions), text_bytes: ($$n.text_bytes / $$d.text_bytes)}; if $$gsim[0].model_objects_complete and $$gsim[0].linked_elf.purposes then {event_staged_over_gsim: {model_objects: ratios($$staged[0].model_objects; $$gsim[0].model_objects), linked_elf: ratios($$staged[0].linked_elf; $$gsim[0].linked_elf)}} else error("GSIM stats or ELF attribution incomplete") end' \
	    >"$(LOGPERF_GSIM_R61_ROUND)/statics/ratios.json.partial"
	@mv "$(LOGPERF_GSIM_R61_ROUND)/statics/ratios.json.partial" "$(LOGPERF_GSIM_R61_ROUND)/statics/ratios.json"


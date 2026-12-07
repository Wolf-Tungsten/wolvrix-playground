# R62 windowed performance measurement using the frozen R60/R61 object files.
LOGPERF_R62_ROOT ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F54/logperf/r62
LOGPERF_R62_ROUND ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F54/rounds/R62
LOGPERF_R62_LOCK := $(LOGPERF_R62_ROUND)/heavy.lock
LOGPERF_R62_MEASURE := $(LOGPERF_R62_ROOT)/measure
LOGPERF_R62_BUILD := $(LOGPERF_R62_MEASURE)/build
LOGPERF_R62_BUILD_TAG ?= measure-build
LOGPERF_R62_RUN_ID ?= $(shell date +%Y%m%dT%H%M%S-%N)
LOGPERF_R62_RUN_ID := $(LOGPERF_R62_RUN_ID)
LOGPERF_R62_OUT ?= $(LOGPERF_R62_MEASURE)/samples-$(LOGPERF_R62_RUN_ID)
LOGPERF_R62_MODELS ?= event-staged gsim
LOGPERF_R62_ORDERS ?= original shuffle-43 shuffle-44
LOGPERF_R62_GROUPS ?= core l1 frontend outer itlb
LOGPERF_R62_REPETITIONS ?= 2
LOGPERF_R62_INPUT := $(LOGPERF_R61_TRACE_FILE)
LOGPERF_R62_EDGES := $(LOGPERF_REPLAY_DIR)/state-edges.tsv
LOGPERF_R62_RSP_staged := $(LOGPERF_REPLAY_R60)/event-staged/objects.rsp
LOGPERF_R62_RSP_gsim := $(LOGPERF_REPLAY_GSIM)/objects.rsp
LOGPERF_R62_HEADER_staged := $(LOGPERF_REPLAY_STAGED)/grhsim_LogPerfEndpoint.hpp
LOGPERF_R62_HEADER_gsim := $(LOGPERF_REPLAY_R60)/gsim/model/LogPerfEndpoint.h
logperf_r62_route = $(if $(filter gsim,$(1)),gsim,staged)
logperf_r62_header = $(LOGPERF_R62_HEADER_$(call logperf_r62_route,$(1)))
logperf_r62_objects = $(LOGPERF_R62_RSP_$(call logperf_r62_route,$(1)))
logperf_r62_flags = $(if $(filter gsim,$(1)),-DLOGPERF_GSIM=1)
logperf_r62_adapter = $(LOGPERF_R62_BUILD)/$(1)/logperf_adapter.inc
logperf_r62_elf = $(LOGPERF_R62_BUILD)/$(1)/$(2)/logperf_measure
LOGPERF_R62_ELFS = $(foreach model,$(LOGPERF_R62_MODELS),$(foreach order,$(LOGPERF_R62_ORDERS),$(call logperf_r62_elf,$(model),$(order))))
LOGPERF_R62_ELF_ARGS = $(foreach model,$(LOGPERF_R62_MODELS),$(foreach order,$(LOGPERF_R62_ORDERS),--elf "$(model)" "$(order)" "$(call logperf_r62_elf,$(model),$(order))"))
LOGPERF_R62_ENV = env TMPDIR="$(LOGPERF_R62_MEASURE)/tmp" LC_ALL=C PYTHONDONTWRITEBYTECODE=1 CCACHE_DISABLE=1 DEBUGINFOD_URLS=
LOGPERF_R62_CAPPER = "$(LOGPERF_PYTHON)" -S "$(REPO_ROOT)/scripts/run_resource_capped.py"

.PHONY: logperf_measure logperf_measure_build _logperf_measure_build
logperf_measure_build:
	@mkdir -p "$(LOGPERF_R62_MEASURE)/tmp" "$(LOGPERF_R62_ROUND)"
	+@flock -w 120 "$(LOGPERF_R62_LOCK)" $(LOGPERF_R62_ENV) $(LOGPERF_R62_CAPPER) \
	    --memory-max-bytes 17179869184 --runtime-max-seconds 120 \
	    --output "$(LOGPERF_R62_ROUND)/$(LOGPERF_R62_BUILD_TAG).resources.json" -- \
	    $(logperf_recursive) _logperf_measure_build >"$(LOGPERF_R62_ROUND)/$(LOGPERF_R62_BUILD_TAG).log" 2>&1

_logperf_measure_build: $(LOGPERF_R62_ELFS)

logperf_measure: logperf_measure_build
	@flock -w 120 "$(LOGPERF_R62_LOCK)" $(LOGPERF_R62_ENV) \
	    "$(LOGPERF_PYTHON)" -S "$(LOGPERF_SCRIPTS)/logperf_measure.py" run \
	    --trace "$(LOGPERF_R62_INPUT)" --edges "$(LOGPERF_R62_EDGES)" \
	    --output "$(LOGPERF_R62_OUT)" --progress "$(LOGPERF_R62_ROUND)/progress.md" \
	    --groups $(LOGPERF_R62_GROUPS) --repetitions "$(LOGPERF_R62_REPETITIONS)" \
	    $(LOGPERF_R62_ELF_ARGS)

define logperf_r62_adapter_rule
$(call logperf_r62_adapter,$(1)): $(LOGPERF_SCRIPTS)/logperf_replay_adapter.py $(call logperf_r62_header,$(1)) $(LOGPERF_REPLAY_R60)/input/LogPerfEndpoint.fir
	@mkdir -p "$$(dir $$@)"
	@printf 'name\toffset\thandle\twidth\tsample\n' > "$$(dir $$@)/empty-registers.tsv"
	@"$(LOGPERF_PYTHON)" -S "$$<" "$(LOGPERF_REPLAY_R60)/input/LogPerfEndpoint.fir" \
	    "$(call logperf_r62_header,$(1))" "$$(dir $$@)/empty-registers.tsv" "$$@.partial" \
	    $(if $(filter gsim,$(1)),--gsim)
	@mv "$$@.partial" "$$@"

$(LOGPERF_R62_BUILD)/$(1)/driver.o: $(LOGPERF_SCRIPTS)/logperf_measure.cpp $(call logperf_r62_adapter,$(1))
	@"$(LOGPERF_CXX)" -std=c++20 -O2 -gline-tables-only -fbracket-depth=2048 $(call logperf_r62_flags,$(1)) \
	    -I"$(dir $(call logperf_r62_header,$(1)))" -I"$$(dir $$@)" -c "$$<" -o "$$@.partial"
	@mv "$$@.partial" "$$@"
endef

define logperf_r62_link_rule
$(dir $(call logperf_r62_elf,$(1),$(2)))objects.rsp: $(call logperf_r62_objects,$(1)) $(LOGPERF_SCRIPTS)/logperf_measure.py
	@mkdir -p "$$(dir $$@)"
	@"$(LOGPERF_PYTHON)" -S "$(LOGPERF_SCRIPTS)/logperf_measure.py" link-order \
	    --objects "$$<" --order "$(2)" --output "$$@"

$(call logperf_r62_elf,$(1),$(2)): $(LOGPERF_R62_BUILD)/$(1)/driver.o $(dir $(call logperf_r62_elf,$(1),$(2)))objects.rsp
	@"$(LOGPERF_CXX)" "$$<" @"$$(word 2,$$^)" -o "$$@.partial"
	@mv "$$@.partial" "$$@"
endef

$(foreach model,event-staged gsim,$(eval $(call logperf_r62_adapter_rule,$(model))))
$(foreach model,event-staged gsim,$(foreach order,original shuffle-43 shuffle-44,$(eval $(call logperf_r62_link_rule,$(model),$(order)))))

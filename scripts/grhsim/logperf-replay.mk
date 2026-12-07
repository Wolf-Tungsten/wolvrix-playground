# Strict state replay for the R60 standalone model and R61 reference trace.
LOGPERF_REPLAY_R60 := $(REPO_ROOT)/ptmp/firrtl-ingest/F54/logperf/r60
LOGPERF_REPLAY_ROOT ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F54/logperf/r61
LOGPERF_REPLAY_ROUND := $(REPO_ROOT)/ptmp/firrtl-ingest/F54/rounds/R61
LOGPERF_REPLAY_DIR := $(LOGPERF_REPLAY_ROOT)/replay
LOGPERF_REPLAY_STAGED ?= $(LOGPERF_REPLAY_R60)/event-staged/model
LOGPERF_REPLAY_GSIM ?= $(LOGPERF_REPLAY_ROOT)/gsim
LOGPERF_REPLAY_INPUT ?= $(LOGPERF_R61_TRACE_FILE)
LOGPERF_REPLAY_ROUTE ?= event-staged
LOGPERF_REPLAY_UNTIMED ?= 0
LOGPERF_REPLAY_TAG = replay-$(LOGPERF_REPLAY_ROUTE)$(if $(filter 1,$(LOGPERF_REPLAY_UNTIMED)),-diagnostic)
LOGPERF_REPLAY_BINARY = $(LOGPERF_REPLAY_DIR)/$(LOGPERF_REPLAY_ROUTE)/verify
LOGPERF_REPLAY_MODEL_DIR = $(if $(filter gsim,$(LOGPERF_REPLAY_ROUTE)),$(LOGPERF_REPLAY_R60)/gsim/model,$(LOGPERF_REPLAY_STAGED))
LOGPERF_REPLAY_HEADER = $(LOGPERF_REPLAY_MODEL_DIR)/$(if $(filter gsim,$(LOGPERF_REPLAY_ROUTE)),LogPerfEndpoint.h,grhsim_LogPerfEndpoint.hpp)
LOGPERF_REPLAY_OBJECTS = $(if $(filter gsim,$(LOGPERF_REPLAY_ROUTE)),@"$(LOGPERF_REPLAY_GSIM)/objects.rsp","$(LOGPERF_REPLAY_STAGED)/libgrhsim_LogPerfEndpoint.a")
LOGPERF_REPLAY_LINK_DEP = $(if $(filter gsim,$(LOGPERF_REPLAY_ROUTE)),$(LOGPERF_REPLAY_GSIM)/objects.rsp,$(LOGPERF_REPLAY_STAGED)/libgrhsim_LogPerfEndpoint.a)
LOGPERF_REPLAY_FSTLIB := $(REPO_ROOT)/ptmp/firrtl-ingest/F54/rob/trace/fst-diff
LOGPERF_REPLAY_LIMIT := 300
logperf_replay_cap = env TMPDIR="$(LOGPERF_REPLAY_DIR)/tmp" LC_ALL=C PYTHONDONTWRITEBYTECODE=1 CCACHE_DISABLE=1 \
    "$(LOGPERF_PYTHON)" -S "$(REPO_ROOT)/scripts/run_resource_capped.py" \
    --memory-max-bytes "$(LOGPERF_TASK_MEMORY)" --runtime-max-seconds "$(LOGPERF_REPLAY_LIMIT)" \
    --output "$(LOGPERF_REPLAY_ROUND)/$(1).resources.json" --
logperf_replay_note = printf -- '- %s %s\n' "$$(date '+%F %T %Z')" "$(1)" >>"$(LOGPERF_REPLAY_ROUND)/progress.md"

.PHONY: logperf_state_map logperf_state_trace _logperf_state_trace logperf_replay_adapter logperf_replay_build logperf_replay
logperf_state_map:
	@mkdir -p "$(LOGPERF_REPLAY_DIR)/tmp"
	@$(call logperf_replay_cap,state-map) "$(LOGPERF_PYTHON)" -S \
	    "$(LOGPERF_SCRIPTS)/logperf_state.py" "$(LOGPERF_REPLAY_R60)/input/LogPerfEndpoint.fir" \
	    "$(LOGPERF_REPLAY_STAGED)" "$(LOGPERF_WIDTH_INVENTORY)" "$(LOGPERF_REPLAY_DIR)"
	@$(call logperf_replay_note,登记可比较的寄存器 $$(jq -r '.matched' "$(LOGPERF_REPLAY_DIR)/register-coverage.json") 个)

logperf_state_trace: logperf_state_map
	+@$(call logperf_replay_cap,state-pack) $(logperf_recursive) _logperf_state_trace \
	    >"$(LOGPERF_REPLAY_ROUND)/state-pack.log" 2>&1
	@$(call logperf_replay_note,寄存器参考 trace 完成 $$(jq -r '.elapsed_s' "$(LOGPERF_REPLAY_ROUND)/state-pack.resources.json") 秒)

_logperf_state_trace: $(LOGPERF_REPLAY_DIR)/pack-state
	@read -r clock timer reset <<< "$$(jq -r '[.clock_handle,.timer_handle,.reset_handle] | @tsv' "$(LOGPERF_REPLAY_DIR)/register-coverage.json")"; \
	    "$<" "$(LOGPERF_FST)" "$(LOGPERF_REPLAY_DIR)/registers.tsv" "$(LOGPERF_REPLAY_DIR)/state.bin" \
	    "$(LOGPERF_REPLAY_DIR)/state-edges.tsv" "$$clock" "$$timer" "$$reset"

$(LOGPERF_REPLAY_DIR)/pack-state: $(LOGPERF_SCRIPTS)/logperf_pack_state.cpp
	@"$(LOGPERF_CXX)" -std=c++20 -O2 -I"$(REPO_ROOT)/wolvrix/external/libfst/src" "$<" \
	    "$(LOGPERF_REPLAY_FSTLIB)/fstapi.o" "$(LOGPERF_REPLAY_FSTLIB)/fastlz.o" \
	    "$(LOGPERF_REPLAY_FSTLIB)/lz4.o" -lz -o "$@"

logperf_replay_build:
	@test "$(LOGPERF_REPLAY_ROUTE)" = event-staged -o "$(LOGPERF_REPLAY_ROUTE)" = gsim
	@mkdir -p "$(LOGPERF_REPLAY_DIR)/tmp" "$(dir $(LOGPERF_REPLAY_BINARY))"
	+@$(call logperf_replay_cap,replay-build-$(LOGPERF_REPLAY_ROUTE)) $(logperf_recursive) "$(LOGPERF_REPLAY_BINARY)" \
	    >"$(LOGPERF_REPLAY_ROUND)/replay-build-$(LOGPERF_REPLAY_ROUTE).log" 2>&1

logperf_replay_adapter:
	@test "$(LOGPERF_REPLAY_ROUTE)" = event-staged -o "$(LOGPERF_REPLAY_ROUTE)" = gsim
	@mkdir -p "$(LOGPERF_REPLAY_DIR)/tmp" "$(dir $(LOGPERF_REPLAY_BINARY))"
	+@$(call logperf_replay_cap,replay-adapter-$(LOGPERF_REPLAY_ROUTE)) $(logperf_recursive) \
	    "$(dir $(LOGPERF_REPLAY_BINARY))/logperf_adapter.inc"

$(LOGPERF_REPLAY_BINARY): $(LOGPERF_SCRIPTS)/logperf_verify.cpp $(dir $(LOGPERF_REPLAY_BINARY))/logperf_adapter.inc $(LOGPERF_REPLAY_LINK_DEP)
	@"$(LOGPERF_CXX)" -std=c++20 -O2 -fbracket-depth=2048 \
	    $(if $(filter gsim,$(LOGPERF_REPLAY_ROUTE)),-DLOGPERF_GSIM=1) \
	    -I"$(LOGPERF_REPLAY_MODEL_DIR)" -I"$(dir $@)" "$<" $(LOGPERF_REPLAY_OBJECTS) -o "$@.partial"
	@mv "$@.partial" "$@"

$(dir $(LOGPERF_REPLAY_BINARY))/logperf_adapter.inc: $(LOGPERF_SCRIPTS)/logperf_replay_adapter.py \
    $(LOGPERF_REPLAY_HEADER) $(LOGPERF_REPLAY_DIR)/registers.tsv
	@"$(LOGPERF_PYTHON)" -S "$<" "$(LOGPERF_REPLAY_R60)/input/LogPerfEndpoint.fir" \
	    "$(LOGPERF_REPLAY_HEADER)" "$(LOGPERF_REPLAY_DIR)/registers.tsv" "$@.partial" \
	    $(if $(filter gsim,$(LOGPERF_REPLAY_ROUTE)),--gsim)
	@mv "$@.partial" "$@"
	@if test -f "$(basename $@.partial).widths.tsv"; then \
	    mv "$(basename $@.partial).widths.tsv" "$(dir $@)/widths.tsv"; fi

logperf_replay: logperf_replay_build
	@test -s "$(LOGPERF_REPLAY_INPUT)" -a -s "$(LOGPERF_REPLAY_DIR)/state.bin"
	@status=0; $(if $(filter 1,$(LOGPERF_REPLAY_UNTIMED)),,flock -n "$(LOGPERF_REPLAY_ROUND)/gsim-tu7.lock") \
	    $(call logperf_replay_cap,$(LOGPERF_REPLAY_TAG)) \
	    bash -c 'out="$$1"; err="$$2"; shift 2; exec "$$@" >"$$out" 2>"$$err"' bash \
	    "$(LOGPERF_REPLAY_DIR)/$(LOGPERF_REPLAY_TAG).stdout" "$(LOGPERF_REPLAY_DIR)/$(LOGPERF_REPLAY_TAG).stderr" \
	    "$(LOGPERF_REPLAY_BINARY)" "$(LOGPERF_REPLAY_INPUT)" "$(LOGPERF_REPLAY_DIR)/state.bin" \
	    "$(LOGPERF_REPLAY_DIR)/registers.tsv" "$(LOGPERF_REPLAY_DIR)/state-edges.tsv" \
	    "$(LOGPERF_REPLAY_DIR)/$(LOGPERF_REPLAY_TAG).log" "$(LOGPERF_REPLAY_DIR)/$(LOGPERF_REPLAY_TAG)-checkpoints.tsv" \
	    $(if $(filter 1,$(LOGPERF_REPLAY_UNTIMED)),--diagnostic) || status=$$?; \
	    $(call logperf_replay_note,严格回放 $(LOGPERF_REPLAY_TAG) 退出 $$status); exit $$status

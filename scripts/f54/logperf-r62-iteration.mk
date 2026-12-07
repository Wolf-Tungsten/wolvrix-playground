# Time a fresh standalone event-staged build, strict replay, and measurement.
LOGPERF_ITERATION_F54 := $(REPO_ROOT)/ptmp/firrtl-ingest/F54
LOGPERF_ITERATION_ROOT ?= $(LOGPERF_ITERATION_F54)/logperf/r62/iteration
LOGPERF_ITERATION_ROUND ?= $(LOGPERF_ITERATION_F54)/rounds/R62/iteration
LOGPERF_ITERATION_FROZEN := $(LOGPERF_ITERATION_F54)/logperf/r61/replay
LOGPERF_ITERATION_MODEL := $(LOGPERF_ITERATION_ROOT)/event-staged/model
LOGPERF_ITERATION_LOCK := $(LOGPERF_ITERATION_F54)/rounds/R62/heavy.lock

.PHONY: logperf_iteration _logperf_iteration _logperf_iteration_replay
logperf_iteration:
	@mkdir -p "$(dir $(LOGPERF_ITERATION_ROUND))" "$(dir $(LOGPERF_ITERATION_ROOT))"
	@mkdir "$(LOGPERF_ITERATION_ROUND)" "$(LOGPERF_ITERATION_ROOT)"
	+@/usr/bin/time -f '%e' -o "$(LOGPERF_ITERATION_ROUND)/wall-seconds" \
	    $(logperf_recursive) _logperf_iteration >"$(LOGPERF_ITERATION_ROUND)/make.log" 2>&1

_logperf_iteration:
	+@flock -w 180 "$(LOGPERF_ITERATION_LOCK)" $(logperf_recursive) _logperf_iteration_replay
	+@$(logperf_recursive) logperf_measure \
	    LOGPERF_R62_ROOT="$(LOGPERF_ITERATION_ROOT)" \
	    LOGPERF_R62_ROUND="$(LOGPERF_ITERATION_ROUND)" \
	    LOGPERF_R62_LOCK="$(LOGPERF_ITERATION_LOCK)" \
	    LOGPERF_R62_MODELS=event-staged LOGPERF_R62_ORDERS=original \
	    LOGPERF_R62_HEADER_staged="$(LOGPERF_ITERATION_MODEL)/grhsim_LogPerfEndpoint.hpp" \
	    LOGPERF_R62_RSP_staged="$(LOGPERF_ITERATION_ROOT)/event-staged/objects.rsp"

_logperf_iteration_replay:
	@ln -s "$(LOGPERF_REPLAY_R60)/input" "$(LOGPERF_ITERATION_ROOT)/input"
	@mkdir -p "$(LOGPERF_ITERATION_ROOT)/replay"
	@for name in state.bin registers.tsv state-edges.tsv; do \
	    ln -s "$(LOGPERF_ITERATION_FROZEN)/$$name" "$(LOGPERF_ITERATION_ROOT)/replay/$$name" || exit; \
	done
	+@$(logperf_recursive) logperf_generate logperf_compile \
	    LOGPERF_ROOT="$(LOGPERF_ITERATION_ROOT)" LOGPERF_ROUND="$(LOGPERF_ITERATION_ROUND)" \
	    LOGPERF_STAGED_BUILD="$(LOGPERF_ITERATION_F54)/rounds/R56/build" \
	    LOGPERF_MODELS=event-staged LOGPERF_DYNAMIC=0 GRHSIM_EVENT_DYNAMIC_COUNTS=0 LOGPERF_PROVENANCE=1
	+@$(logperf_recursive) logperf_replay LOGPERF_REPLAY_ROUTE=event-staged \
	    LOGPERF_REPLAY_ROOT="$(LOGPERF_ITERATION_ROOT)" LOGPERF_REPLAY_ROUND="$(LOGPERF_ITERATION_ROUND)" \
	    LOGPERF_REPLAY_STAGED="$(LOGPERF_ITERATION_MODEL)" LOGPERF_REPLAY_LIMIT=120
	@rg -q '^LOGPERF_VERIFY status=pass mode=strict records=20049 .*mismatch_values=0 .*assertions=0 ' \
	    "$(LOGPERF_ITERATION_ROOT)/replay/replay-event-staged.log"

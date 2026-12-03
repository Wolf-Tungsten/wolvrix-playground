R02_SCRIPTS := $(abspath $(dir $(lastword $(MAKEFILE_LIST))))
include $(R02_SCRIPTS)/../f49/Makefile
.DEFAULT_GOAL := candidate

R02_F51 := $(ROOT)/ptmp/firrtl-ingest/F51
R02_ROUND := $(R02_F51)/rounds/R02
R02_PACKAGE ?= $(R02_ROUND)/build/python
R02_OUTPUT ?= $(R02_ROUND)/candidate
R02_BUILD := $(abspath $(R02_OUTPUT))
R02_CHECKPOINT := $(R02_F51)/frozen/complete/xiangshan_grhsim.json
R02_BASELINE := $(R02_F51)/rounds/R00b/codex/deconfound.json
R02_EMIT_SWITCHES := GRHSIM_CPP_DISABLE=inline-supernodes GRHSIM_CPP_ENABLE='guard-compute-batches guard-write-arguments'
R02_MAKE = env TMPDIR="$(R02_BUILD)/tmp" $(MAKE) --no-print-directory -j1 -f "$(F49_SCRIPTS)/Makefile" \
    F49_COMPLETE_BUILD="$(R02_BUILD)" F49_COMPLETE_LOG="$(R02_BUILD)" \
    F49_REFERENCE="$(R02_F51)/reference/complete"
R02_PROVENANCE = .kind == "checkpoint-reemit" and .emit.model == "event" and \
    .emit.options.inline_supernodes == false and .emit.options.guard_compute_batches and \
    .emit.options.guard_write_arguments and .inputs.checkpoint.sha256 == $$checkpoint and \
    any(.loaded_libraries[]; .path == $$package) and \
    any(.loaded_libraries[]; .path | startswith($$round) and endswith("/libwolvrix-lib.so"))

.PHONY: candidate count
candidate: $(R02_BUILD)/verified

$(R02_BUILD)/emitted:
	@mkdir -p "$(R02_BUILD)/tmp"
	+@taskset -c "$(BUILD_CPUS)" $(R02_MAKE) complete-emit \
	    F49_NBA_CHECKPOINT="$(R02_CHECKPOINT)" F49_COMPLETE_PACKAGE="$(abspath $(R02_PACKAGE))" \
	    F49_COMPLETE_EMIT_SWITCHES="$(R02_EMIT_SWITCHES)" PYTHON="$(PYTHON) -S" \
	    CPU="$(CPU)" BUILD_CPUS="$(BUILD_CPUS)"
	@test -s "$(R02_BUILD)/model/nba-stats.json"
	@test -s "$(R02_BUILD)/model/grhsim_SimTop_activity_gate_masks.cpp"
	@jq -e --arg package "$$(realpath "$(R02_PACKAGE)/wolvrix/_wolvrix.so")" --arg round "$(R02_ROUND)/" \
	    --arg checkpoint "$$(jq -er '.cases[] | select(.case == "inline-off-guards-on") | .checkpoint_sha256' "$(R02_BASELINE)")" \
	    '$(R02_PROVENANCE)' \
	    "$(R02_BUILD)/model/generation-identity.json" > "$(R02_BUILD)/provenance-check.log"
	@touch "$@"

$(R02_BUILD)/compiled: $(R02_BUILD)/emitted
	+@$(R02_MAKE) complete-compile
	@touch "$@"

$(R02_BUILD)/verified: $(R02_BUILD)/compiled
	+@$(R02_MAKE) complete-verify
	@touch "$@"

count:
	@test -f "$(R02_BUILD)/verified"
	@test "$(CPU)" = 2
	@$(F49_ENV) PYTHONPATH="$(F49_SCRIPTS):$(ROOT)/scripts:$(SCRIPTS)" \
	    "$(PYTHON)" "$(R02_SCRIPTS)/measure_deconfound.py" count --cpu "$(CPU)" --lock "$(LOCK)" \
	    --rtl "$(RTL_BUILD)" --round "$(R02_ROUND)" --evidence "$(R02_BUILD)" --build "$(R02_BUILD)"

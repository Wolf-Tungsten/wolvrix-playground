F51_MEASURE_SCRIPTS := $(abspath $(dir $(lastword $(MAKEFILE_LIST))))
include $(F51_MEASURE_SCRIPTS)/../f49/Makefile
.DEFAULT_GOAL := p1-summary

F51_MEASURE_ROUND ?= $(ROOT)/ptmp/firrtl-ingest/F51/rounds/R00b
F51_MEASURE_OUTPUT ?= $(F51_MEASURE_ROUND)/codex
F51_MEASURE_F50 ?= $(ROOT)/ptmp/firrtl-ingest/F50
F51_MEASURE_DEFAULT := $(F51_MEASURE_F50)/complete
F51_MEASURE_CHECKPOINT := $(F51_MEASURE_DEFAULT)/xiangshan_grhsim.json
F51_MEASURE_PACKAGE ?= $(F51_MEASURE_F50)/cleanup-compiler/compiler-package
F51_MEASURE_P1 := $(F51_MEASURE_ROUND)/p1
F51_MEASURE_VARIANTS := inline-on-guards-on inline-off-guards-off inline-off-guards-on
F51_MEASURE_BASE := inline-on-guards-off
F51_MEASURE_ALL := $(F51_MEASURE_BASE) $(F51_MEASURE_VARIANTS)
F51_MEASURE_EMITTED := $(F51_MEASURE_VARIANTS:%=$(F51_MEASURE_P1)/%/emitted)
F51_MEASURE_TOOL := $(F49_ENV) PYTHONPATH="$(F49_SCRIPTS):$(ROOT)/scripts:$(SCRIPTS)" \
    "$(PYTHON)" "$(F51_MEASURE_SCRIPTS)/measure_deconfound.py"

# Simulators and compilation artifacts live under this round. The default
# executable, compiler package and frozen inputs are read from their archives.
.PHONY: p1-emit p1-build p1-correctness p1-count p1-summary
p1-emit: $(F51_MEASURE_EMITTED)
p1-build: $(F51_MEASURE_VARIANTS:%=$(F51_MEASURE_P1)/%/compiled)
p1-correctness: $(F51_MEASURE_ALL:%=$(F51_MEASURE_P1)/%/verified)
p1-count: $(F51_MEASURE_ALL:%=$(F51_MEASURE_P1)/%/counted)

$(F51_MEASURE_EMITTED): $(F51_MEASURE_P1)/%/emitted:
	@mkdir -p "$(@D)/tmp"
	+@taskset -c "$(BUILD_CPUS)" $(MAKE) --no-print-directory -f "$(F49_SCRIPTS)/Makefile" complete-emit \
	    F49_COMPLETE_BUILD="$(@D)" F49_COMPLETE_LOG="$(@D)" F49_NBA_CHECKPOINT="$(F51_MEASURE_CHECKPOINT)" \
	    F49_COMPLETE_PACKAGE="$(F51_MEASURE_PACKAGE)" \
	    F49_COMPLETE_EMIT_SWITCHES="GRHSIM_CPP_$(if $(filter inline-on-%,$*),ENABLE,DISABLE)='inline-supernodes $(if $(filter inline-on-guards-on,$*),guard-compute-batches guard-write-arguments)' $(if $(filter inline-off-guards-on,$*),GRHSIM_CPP_ENABLE='guard-compute-batches guard-write-arguments',)"
	@touch "$@"

$(F51_MEASURE_P1)/%/compiled: $(F51_MEASURE_P1)/%/emitted
	+@$(MAKE) --no-print-directory -f "$(F49_SCRIPTS)/Makefile" complete-compile \
	    F49_COMPLETE_BUILD="$(@D)" F49_COMPLETE_LOG="$(@D)" BUILD_CPUS="$(BUILD_CPUS)" JOBS="$(JOBS)"
	@touch "$@"

$(F51_MEASURE_P1)/$(F51_MEASURE_BASE)/verified:
	@mkdir -p "$(@D)"
	@$(F49_PYTHON) "$(F49_SCRIPTS)/models.py" verify-complete \
	    "$(F51_MEASURE_DEFAULT)/correctness/xs_grhsim_f49-r00a.log" "$(F49_REFERENCE)" "$(@D)/correctness-comparison.json"
	@touch "$@"

$(F51_MEASURE_P1)/%/verified: $(F51_MEASURE_P1)/%/compiled
	+@flock "$(@D)/correctness.lock" sh -ec '\
	    test -f "$@" || { "$(MAKE)" --no-print-directory -f "$(F49_SCRIPTS)/Makefile" complete-verify \
	        F49_COMPLETE_BUILD="$(@D)" F49_COMPLETE_LOG="$(@D)" CPU="$(CPU)" LOCK="$(LOCK)" && touch "$@"; }'

$(F51_MEASURE_P1)/%/counted:
	@test -f "$(@D)/verified"
	@$(F51_MEASURE_TOOL) count --cpu "$(CPU)" --lock "$(LOCK)" --rtl "$(RTL_BUILD)" --round "$(F51_MEASURE_ROUND)" \
	    --evidence "$(@D)" --build "$(if $(filter $(F51_MEASURE_BASE),$*),$(F51_MEASURE_DEFAULT),$(@D))"
	@touch "$@"

p1-summary:
	@mkdir -p "$(F51_MEASURE_OUTPUT)"
	@$(F51_MEASURE_TOOL) summarize --round "$(F51_MEASURE_ROUND)" --default "$(F51_MEASURE_DEFAULT)" \
	    --package "$(F51_MEASURE_PACKAGE)" --output "$(F51_MEASURE_OUTPUT)"

F51_C_BUILD := $(F51_MEASURE_ROUND)/counting-sn
F51_C_BIN := $(F51_C_BUILD)/emu/grhsim-compile/emu
F51_C_RUN_ID := f51-r00b-counting
F51_C_RUN_LOG := $(F51_C_BUILD)/xs_grhsim_$(F51_C_RUN_ID).log

.PHONY: c-build c-run c-summary
c-build: $(F51_C_BIN)

$(F51_C_BUILD)/prepared: $(F51_MEASURE_DEFAULT)/model/generation-identity.json
	@mkdir -p "$(F51_C_BUILD)/model" "$(F51_C_BUILD)/tmp"
	@cd "$(F51_MEASURE_DEFAULT)/model" && ln -f *.cpp *.hpp Makefile "$(F51_C_BUILD)/model/"
	@touch "$@"

$(F51_C_BIN): $(F51_C_BUILD)/prepared
	+@$(MAKE) --no-print-directory -f "$(F49_SCRIPTS)/Makefile" complete-compile \
	    F49_COMPLETE_BUILD="$(F51_C_BUILD)" F49_COMPLETE_LOG="$(F51_C_BUILD)" \
	    F49_PERF=1 JOBS="$(JOBS)" \
	    BUILD_CPUS="$(BUILD_CPUS)" TUNING_NO_PGO="$(TUNING_NO_PGO) WOLVRIX_GRHSIM_SN_TIMING=1"

c-run:
	@test -x "$(F51_C_BIN)"
	@mkdir -p "$(dir $(LOCK))"
	+@env TMPDIR="$(F51_C_BUILD)/tmp" flock "$(LOCK)" $(F49_RUN) $(F49_COMMON_RUN) \
	    XS_FIRRTL_BUILD="$(F51_C_BUILD)" XS_LOG_DIR="$(F51_C_BUILD)" RUN_ID="$(F51_C_RUN_ID)" XS_COMMIT_TRACE=1 \
	    XS_EMU_PREFIX="timeout --signal=KILL 600s taskset -c $(CPU) env EMU_RUNTIME_PROFILE=1 EMU_PHASE_TIMING=1 WOLVRIX_GRHSIM_SN_PROFILE=$(F51_C_BUILD)/supernodes.tsv WOLVRIX_GRHSIM_COMPUTE_PROFILE=$(F51_C_BUILD)/compute.tsv $(F49_LAUNCH) stdbuf -oL -eL" \
	    > "$(F51_C_BUILD)/run.make.log" 2>&1
	@$(F49_PYTHON) "$(F49_SCRIPTS)/models.py" verify-complete \
	    "$(F51_C_RUN_LOG)" "$(F49_REFERENCE)" "$(F51_C_BUILD)/correctness.json"

c-summary:
	@mkdir -p "$(F51_MEASURE_OUTPUT)"
	@taskset -c "$(BUILD_CPUS)" env $(F49_PYTHON) "$(F51_MEASURE_SCRIPTS)/measure_schedule.py" \
	    --manifest "$(F51_MEASURE_DEFAULT)/model/manifest.json" --checkpoint "$(F51_MEASURE_CHECKPOINT)" \
	    --build "$(F51_C_BUILD)" --run-log "$(F51_C_RUN_LOG)" --output "$(F51_MEASURE_OUTPUT)"

.PHONY: measure-static
measure-static:
	@taskset -c "$(BUILD_CPUS)" "$(PYTHON)" "$(F51_MEASURE_SCRIPTS)/measure_static.py" \
	    --build "$(F51_MEASURE_DEFAULT)" --output "$(F51_MEASURE_OUTPUT)"

F51_PROFILE_SIDE ?= complete
F51_PROFILE_BUILD ?= $(if $(filter gsim,$(F51_PROFILE_SIDE)),$(GSIM_BUILD),$(if $(filter single-clock,$(F51_PROFILE_SIDE)),$(GRH_BUILD),$(F51_MEASURE_DEFAULT)))
F51_PROFILE_STAT ?=
F51_PROFILE_LABEL ?=

F51_PROFILE_LINE_BUILD := $(F51_MEASURE_ROUND)/line-table
F51_PROFILE_LINE_BIN := $(F51_PROFILE_LINE_BUILD)/emu/grhsim-compile/emu
F51_PROFILE_TOOL := $(F49_ENV) PYTHONPATH="$(F48_SCRIPTS):$(F49_SCRIPTS):$(SCRIPTS):$(ROOT)/scripts" \
    "$(PYTHON)" "$(F51_MEASURE_SCRIPTS)/measure_profile.py"

.PHONY: measure-profile measure-profile-line-build measure-profile-lines measure-profile-report
measure-profile:
	@$(F51_PROFILE_TOOL) "$(F51_PROFILE_SIDE)" \
	    --round "$(F51_MEASURE_ROUND)" --f49 "$(F49_WORK)" --cpu "$(CPU)" --lock "$(LOCK)" --rtl "$(RTL_BUILD)" \
	    --build "$(F51_PROFILE_BUILD)" $(if $(F51_PROFILE_STAT),--stat "$(F51_PROFILE_STAT)") \
	    $(if $(F51_PROFILE_LABEL),--label "$(F51_PROFILE_LABEL)")

measure-profile-line-build: $(F51_PROFILE_LINE_BIN)

$(F51_PROFILE_LINE_BUILD)/prepared:
	@mkdir -p "$(F51_PROFILE_LINE_BUILD)/model" "$(F51_PROFILE_LINE_BUILD)/tmp"
	@cd "$(F51_MEASURE_DEFAULT)/model" && ln -f *.cpp *.hpp Makefile "$(F51_PROFILE_LINE_BUILD)/model/"
	@touch "$@"

$(F51_PROFILE_LINE_BIN): $(F51_PROFILE_LINE_BUILD)/prepared
	+@env MAKEFILES="$(F48_SCRIPTS)/line-tables.mk" F48_LINE_TABLE_FLAGS=-gline-tables-only \
	    $(MAKE) --no-print-directory -f "$(F49_SCRIPTS)/Makefile" complete-compile \
	    F49_COMPLETE_BUILD="$(F51_PROFILE_LINE_BUILD)" F49_COMPLETE_LOG="$(F51_PROFILE_LINE_BUILD)" \
	    BUILD_CPUS="$(BUILD_CPUS)" JOBS="$(JOBS)"
	@readelf -SW "$@" | rg -q ' \.debug_line '

measure-profile-lines:
	@taskset -c "$(BUILD_CPUS)" env $(F51_PROFILE_TOOL) lines \
	    --round "$(F51_MEASURE_ROUND)" --f49 "$(F49_WORK)" --cpu "$(CPU)" --lock "$(LOCK)" --rtl "$(RTL_BUILD)" \
	    --build "$(F51_MEASURE_DEFAULT)" --line-build "$(F51_PROFILE_LINE_BUILD)"

measure-profile-report:
	@taskset -c "$(BUILD_CPUS)" env $(F51_PROFILE_TOOL) report \
	    --round "$(F51_MEASURE_ROUND)" --f49 "$(F49_WORK)" --cpu "$(CPU)" --lock "$(LOCK)" --rtl "$(RTL_BUILD)" \
	    --build "$(F51_MEASURE_DEFAULT)"

.PHONY: measure-static-lines
measure-static-lines:
	@test -x "$(F51_PROFILE_LINE_BIN)"
	@taskset -c "$(BUILD_CPUS)" env PYTHONDONTWRITEBYTECODE=1 "$(PYTHON)" \
	    "$(F51_MEASURE_SCRIPTS)/measure_static_lines.py" --build "$(F51_MEASURE_DEFAULT)" \
	    --line-build "$(F51_PROFILE_LINE_BUILD)" --output "$(F51_MEASURE_OUTPUT)"

.PHONY: measure-report
measure-report: measure-profile-report
	@"$(PYTHON)" "$(F51_MEASURE_SCRIPTS)/measure_report.py" "$(F51_MEASURE_OUTPUT)"

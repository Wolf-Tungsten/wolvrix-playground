# Capture and analyze independent ROB replay samples.
GRHSIM_ATTRIBUTION_ARGS ?= --help
GRHSIM_ATTRIBUTION_OUT ?=
GRHSIM_ATTRIBUTION_ELF ?=
GRHSIM_ATTRIBUTION_CPU ?= 2
GRHSIM_ATTRIBUTION_EVENT ?= ibs_op/cnt_ctl=1,swfilt/u
GRHSIM_ATTRIBUTION_PERIOD ?= 16381
GRHSIM_ATTRIBUTION_PERF ?= perf
GRHSIM_ATTRIBUTION_ENV = env PYTHONDONTWRITEBYTECODE=1 LC_ALL=C DEBUGINFOD_URLS=
GRHSIM_ATTRIBUTION_REPLAY = taskset -c "$(GRHSIM_ATTRIBUTION_CPU)" setarch -R "$(abspath $(GRHSIM_ATTRIBUTION_ELF))" \
    --verify --trace "$(abspath $(ROB_TRACE))" --trace-mask "$(abspath $(ROB_TRACE_MASK))"

.PHONY: grhsim_rtl_attribution grhsim_rob_capture
grhsim_rtl_attribution:
	@$(GRHSIM_ATTRIBUTION_ENV) "$(PYTHON)" -S "$(REPO_ROOT)/scripts/grhsim/rtl_attribution.py" $(GRHSIM_ATTRIBUTION_ARGS)

grhsim_rob_capture:
	@test -n "$(GRHSIM_ATTRIBUTION_OUT)" && test -x "$(GRHSIM_ATTRIBUTION_ELF)"
	@mkdir -p "$(GRHSIM_ATTRIBUTION_OUT)"
	@cd "$(GRHSIM_ATTRIBUTION_OUT)" && $(GRHSIM_ATTRIBUTION_ENV) TMPDIR="$(abspath $(GRHSIM_ATTRIBUTION_OUT))" \
	    timeout --kill-after=5s 120s "$(GRHSIM_ATTRIBUTION_PERF)" record --no-buildid-cache \
	    --clockid mono -R -P -T -e "$(GRHSIM_ATTRIBUTION_EVENT)" -c "$(GRHSIM_ATTRIBUTION_PERIOD)" \
	    -o perf.data -- $(GRHSIM_ATTRIBUTION_REPLAY) >replay.log 2>record.log
	@cd "$(GRHSIM_ATTRIBUTION_OUT)" && $(GRHSIM_ATTRIBUTION_ENV) TMPDIR="$(abspath $(GRHSIM_ATTRIBUTION_OUT))" \
	    "$(PYTHON)" -S "$(REPO_ROOT)/scripts/grhsim/rtl_attribution_capture.py" "$(GRHSIM_ATTRIBUTION_PERF)" "$(GRHSIM_ATTRIBUTION_EVENT)"

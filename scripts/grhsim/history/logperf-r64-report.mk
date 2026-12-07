# Read finished and partial R64 artifacts, leaving stdout for the report writer.
R64_REPORT_PYTHON ?= .venv/bin/python
R64_REPORT_VARIANTS ?= default cap16 cap32 cap128 cap256 cap1024 unbounded-same-source unbounded-writes \
    segment64 segment256 activity-word-registers equal adjacent graph precise inline-limits \
    elide-perf-counters activity-driven-outputs-off
R64_REPORT_PARTITION ?= cap16 cap32 cap128 cap256 cap1024 unbounded-same-source unbounded-writes equal adjacent graph
R64_REPORT_OPTIONS ?=

.PHONY: logperf_r64_report
logperf_r64_report:
	@env PYTHONDONTWRITEBYTECODE=1 "$(R64_REPORT_PYTHON)" -S scripts/grhsim/history/logperf_r64_report.py \
	    --variants $(R64_REPORT_VARIANTS) $(if $(strip $(R64_REPORT_PARTITION)),--partition $(R64_REPORT_PARTITION)) \
	    $(R64_REPORT_OPTIONS)

# D28. Observe the original schedule, replay alternative region boundaries offline.
R := $(F63)/D28
REGION_PLAN = $(PY) -u -S $(HERE)/regions.py $(Z)
.PHONY: d28-plan
d28-plan: d26-check-graph
	@test ! -e $(R)/probe/use/binary.sha256
	@mkdir -p $(R)
	@$(REGION_PLAN) $(R)

D28_FLAGS = PROBE=$(R)/probe OBS=$(R)/full MODEL=$(R)/instrumented
D28_FILES := census.tsv regions.json layouts.tsv checks.tsv
REGION_INSTRUMENT = $(PY) -u -S $(HERE)/region_instrument.py $(Z) $(MODEL)/model
.PHONY: d28-instrument d28-replay d28-build d28-run d28-trace d28-verify
d28-instrument: d26-check-graph
	@test ! -e $(R)/probe/use/binary.sha256
	@$(REGION_INSTRUMENT) $(R)
	@cd $(R)/instrumented/model && sha256sum *.cpp *.hpp Makefile > ../model.sha256
	@cd $(R) && sha256sum $(D28_FILES) instrumented/model.sha256 > plan.sha256

d28-replay: d26-check-graph
	@mkdir -p $(R)/replay
	@$(REGION_PLAN) $(R)/replay
	@$(REGION_INSTRUMENT) $(R)/replay
	@cd $(R) && for f in $(D28_FILES); do cmp replay/$$f $$f; done
	@cd $(R)/replay/instrumented/model && sha256sum --quiet -c $(R)/instrumented/model.sha256

d28-build:
	+$(D26_MAKE) d26-build Z=$(R)
d28-run: d26-check-graph
	@cd $(R) && sha256sum --quiet -c plan.sha256 probe/use/binary.sha256
	@cd $(R)/probe/use/model && sha256sum --quiet -c $(R)/instrumented/model.sha256
	+$(D26_MAKE) cover-run $(D28_FLAGS)
d28-trace:
	+$(D26_MAKE) cover-trace $(D28_FLAGS)
d28-verify: d26-check-graph
	@cd $(R) && sha256sum --quiet -c plan.sha256
	+$(D26_MAKE) cover-verify $(D28_FLAGS)

D28_RESULTS := dispatch.tsv ceiling.tsv cost.tsv density.tsv by-region.tsv exposure.tsv
.PHONY: d28-archive d28-summary d28-results d28-audit
d28-archive: d28-verify
	@test ! -e $(R)/full/observation.sha256
	@cd $(R)/full && sha256sum cpu2/measure/full-grhsim/d28-{bits.bin,*.tsv} trace/emu.log trace/trace.json > observation.sha256
d28-summary: d28-verify
	@cd $(R)/full && sha256sum --quiet -c observation.sha256
	@cmp $(R)/full/trace/trace.json $(V)/trace/grhsim/trace.json
	@PYTHONPATH=$(ROOT)/scripts/f62 $(PY) -S -c 'from pathlib import Path; import json, trace; d = Path("$(R)/full/trace"); assert trace.trace(d / "emu.log") == json.loads((d / "trace.json").read_text())'
	@cd $(Z)/full && sha256sum --quiet -c observation.sha256
	@cd $(F63)/D25/full && sha256sum --quiet -c counts.sha256
	+$(D26_MAKE) verify-record SIDE=grhsim
	@cd $(F63)/$(DIAG)/grhsim && sha256sum --quiet -c data.sha256
	@taskset -c 11 $(PY) -u -S $(HERE)/region_report.py $(R) $(Z) $(MODEL)/model $(F63)/D25/full $(F63)/$(DIAG)/grhsim
d28-results: d28-summary
	@test ! -e $(R)/results.sha256
	@cd $(R) && sha256sum $(D28_RESULTS) > results.sha256
d28-audit: inputs
	+$(D26_MAKE) d28-replay
	+$(D26_MAKE) d28-summary
	@cd $(R) && sha256sum -c results.sha256

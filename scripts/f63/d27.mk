# D27 observes V146src with its original event and write schedule.
Q := $(F63)/D27
.PHONY: d27-names d27-check-names
d27-names: d26-check-graph
	@test ! -e $(Q)/aliases/generated/grhsim/model.sha256
	+$(D26_MAKE) Z=$(Q)/aliases D27_NAMES=1 d26-tools
	+$(D26_MAKE) Z=$(Q)/aliases d26-gen
	@cd $(Q)/aliases && sha256sum graph.txt.locals > names.sha256
	+$(D26_MAKE) d27-check-names
d27-check-names:
	@cd $(Q)/aliases && sha256sum --quiet -c names.sha256 $(Z)/graph.sha256 generated/tools.sha256
	@cmp $(Q)/aliases/generated/grhsim/model.sha256 $(MODEL)/model.sha256
	@cd $(Q)/aliases/generated/grhsim/model && sha256sum --quiet -c ../model.sha256
.PHONY: d27-plan
d27-plan: d26-check-graph
	@test ! -e $(Q)/probe/use/binary.sha256
	@mkdir -p $(Q)
	@$(PY) -u -S $(HERE)/demand.py $(Z) $(Q)

D27_FLAGS = PROBE=$(Q)/probe OBS=$(Q)/full MODEL=$(Q)/instrumented
D27_FILES := census.tsv groups.tsv selects.tsv locals.tsv refs.tsv
D27_RESULTS := by-gate.tsv opportunities.tsv selection.tsv dispatch.tsv source.tsv impact.tsv
D27_INSTRUMENT = $(PY) -S $(HERE)/demand_instrument.py $(Z)
.PHONY: d27-instrument d27-replay d27-build d27-run d27-trace d27-verify
d27-instrument: d26-check-graph d27-check-names
	@test ! -e $(Q)/probe/use/binary.sha256
	@$(D27_INSTRUMENT) $(Q) $(MODEL)/model $(Q)/aliases/graph.txt.locals
	@cd $(Q)/instrumented/model && sha256sum *.cpp *.hpp Makefile > ../model.sha256
	@cd $(Q) && sha256sum $(D27_FILES) aliases/names.sha256 instrumented/model.sha256 > plan.sha256

d27-replay: d26-check-graph d27-check-names
	@mkdir -p $(Q)/replay
	@$(PY) -S $(HERE)/demand.py $(Z) $(Q)/replay
	@$(D27_INSTRUMENT) $(Q)/replay $(MODEL)/model $(Q)/aliases/graph.txt.locals
	@cd $(Q) && for f in $(D27_FILES); do cmp replay/$$f $$f; done
	@cd $(Q)/replay/instrumented/model && sha256sum --quiet -c $(Q)/instrumented/model.sha256

d27-build:
	+$(D26_MAKE) d26-build Z=$(Q)
d27-run: d26-check-graph
	@cd $(Q) && sha256sum --quiet -c plan.sha256 probe/use/binary.sha256
	@cd $(Q)/probe/use/model && sha256sum --quiet -c $(Q)/instrumented/model.sha256
	+$(D26_MAKE) cover-run $(D27_FLAGS)
d27-trace:
	+$(D26_MAKE) cover-trace $(D27_FLAGS)
d27-verify: d26-check-graph d27-check-names
	@cd $(Q) && sha256sum --quiet -c plan.sha256
	+$(D26_MAKE) cover-verify $(D27_FLAGS)

.PHONY: d27-archive d27-summary d27-audit
d27-archive: d27-verify
	@test ! -e $(Q)/full/observation.sha256
	@cd $(Q)/full && sha256sum cpu2/measure/full-grhsim/d27-*.tsv trace/emu.log trace/trace.json > observation.sha256
	+$(D26_MAKE) d27-summary
	@cd $(Q) && sha256sum $(D27_RESULTS) > results.sha256
d27-summary: d27-verify
	@cd $(Q)/full && sha256sum --quiet -c observation.sha256
	@cmp $(Q)/full/trace/trace.json $(V)/trace/grhsim/trace.json
	@PYTHONPATH=$(ROOT)/scripts/f62 $(PY) -S -c 'from pathlib import Path; import json, trace; d = Path("$(Q)/full/trace"); assert trace.trace(d / "emu.log") == json.loads((d / "trace.json").read_text())'
	@cd $(Z)/full && sha256sum --quiet -c observation.sha256
	@cd $(F63)/D25/full && sha256sum --quiet -c counts.sha256
	+$(D26_MAKE) verify-record SIDE=grhsim
	@cd $(F63)/$(DIAG)/grhsim && sha256sum --quiet -c data.sha256
	@taskset -c 11 $(PY) -u -S $(HERE)/demand_report.py $(Q) $(Z) $(MODEL)/model $(F63)/D25/full $(F63)/$(DIAG)/grhsim
d27-audit: inputs
	+$(D26_MAKE) d27-replay
	+$(D26_MAKE) d27-summary
	@cd $(Q) && sha256sum -c results.sha256

# Keep generator, observation build and original V146src model independent.
Z := $(F63)/D26
ROUND8 := $(F62)/iteration-8
DEPS := $(ROOT)/wolvrix/build/_deps
D26_MAKE = $(MAKE) --no-print-directory -f $(HERE)/Makefile
D26_ENV = cd $(ROOT) && source $(ROUND8)/tmp/project-env.sh && source .venv/bin/activate

.PHONY: d26-tools d26-gen d26-check-graph
d26-tools: inputs check-source
	@mkdir -p $(Z)
	@$(PY) -S $(HERE)/export_graph.py $(ROUND8) $(Z)
	+$(D26_ENV) && CMAKE_BUILD_PARALLEL_LEVEL=28 $(MAKE) --no-print-directory build \
		CC=$(LLVM)/clang CXX=$(LLVM)/clang++ WOLVRIX_DIR=$(Z)/probe-src \
		WOLVRIX_BUILD_DIR=$(Z)/build WOLVRIX_BUILD_TARGETS=wolvrix_python \
		WOLVRIX_CMAKE_ARGS='-DSKBUILD_PLATLIB_DIR=. -DFETCHCONTENT_FULLY_DISCONNECTED=ON -DFETCHCONTENT_SOURCE_DIR_CLI11=$(DEPS)/cli11-src -DFETCHCONTENT_SOURCE_DIR_FMT=$(DEPS)/fmt-src -DFETCHCONTENT_SOURCE_DIR_MIMALLOC=$(DEPS)/mimalloc-src -DFETCHCONTENT_SOURCE_DIR_TBB=$(DEPS)/tbb-src'

d26-gen: inputs check-source
	+$(D26_ENV) && F62_CENSUS_FILE=$(Z)/graph.txt $(BASE) grh-gen \
		RUN=$(Z)/generated TOOLS=$(Z)/build WOLVRIX_DIR=$(Z)/probe-src \
		LOWER_THREADS=4 GEN_ALLOCATOR=/lib/x86_64-linux-gnu/libjemalloc.so.2 \
		GEN_EXTRA='GRHSIM_EMIT_GSIM_BYTE_NODE_BUDGET=65536 GRHSIM_EMIT_GSIM_BYTE_BATCH_BUDGET=262144 GRHSIM_EMIT_MAX_FUNCTION_OPS=128 GRHSIM_PARTITION_SEGMENT_MAX_OPS=3840 GRHSIM_EVENT_PARTITION_CAPACITY=16'
	@cd $(Z) && sha256sum graph.txt graph.txt.calls > graph.sha256
	+$(D26_MAKE) d26-check-graph

d26-check-graph: check-source
	@cd $(Z) && sha256sum --quiet -c graph.sha256 generated/tools.sha256
	@cmp $(Z)/generated/sources.json $(V)/sources.json
	@cmp $(Z)/generated/grhsim/model.sha256 $(MODEL)/model.sha256
	@cd $(Z)/generated/grhsim/model && sha256sum --quiet -c ../model.sha256
	@wc -l $(Z)/graph.txt{,.calls}

.PHONY: d26-layout d26-replay
d26-layout: d26-check-graph
	@$(PY) -S $(HERE)/flow.py $(Z)
d26-replay: d26-check-graph
	@mkdir -p $(Z)/replay
	@$(PY) -S $(HERE)/flow.py $(Z) $(Z)/replay
	@cd $(Z) && cmp replay/values.tsv values.tsv && cmp replay/layout.json layout.json
	@cd $(Z) && cmp replay/chains.tsv chains.tsv && cp graph.txt.calls replay/
	@$(PY) -S $(HERE)/instrument.py $(Z)/replay $(MODEL)/model
	@cd $(Z) && cmp replay/columns.json columns.json
	@cd $(Z)/replay/instrumented/model && sha256sum --quiet -c $(Z)/instrumented/model.sha256

D26_FLAGS = PROBE=$(Z)/probe OBS=$(Z)/full MODEL=$(Z)/instrumented
.PHONY: d26-instrument d26-build d26-run d26-trace d26-verify
d26-instrument: d26-check-graph
	@test ! -e $(Z)/probe/use/binary.sha256
	@$(PY) -S $(HERE)/instrument.py $(Z) $(MODEL)/model
	@cd $(Z)/instrumented/model && sha256sum *.cpp *.hpp Makefile > ../model.sha256
	@cd $(Z) && sha256sum graph.sha256 values.tsv layout.json columns.json instrumented/model.sha256 > plan.sha256

d26-build: inputs check-source
	@cd $(Z) && sha256sum --quiet -c plan.sha256
	@test ! -e $(Z)/probe/use/binary.sha256
	+$(BASE) compile PHASE=fast SIDE=grhsim OUT=$(Z)/probe STAGE=$(Z)/probe/use \
		GRH_SOURCE=$(Z)/instrumented/model PGO='-fprofile-instr-generate -fcoverage-mapping -fno-slp-vectorize'
	@cd $(Z)/probe/use/model && sha256sum --quiet -c $(Z)/instrumented/model.sha256

d26-run: d26-check-graph
	@cd $(Z) && sha256sum --quiet -c plan.sha256 probe/use/binary.sha256
	@cd $(Z)/probe/use/model && sha256sum --quiet -c $(Z)/instrumented/model.sha256
	+$(D26_MAKE) cover-run $(D26_FLAGS)
d26-trace:
	+$(D26_MAKE) cover-trace $(D26_FLAGS)
d26-verify: d26-check-graph
	@cd $(Z) && sha256sum --quiet -c plan.sha256
	+$(D26_MAKE) cover-verify $(D26_FLAGS)

.PHONY: d26-sites
d26-sites: d26-check-graph
	+$(D26_MAKE) verify-record SIDE=grhsim
	@cd $(F63)/$(DIAG)/grhsim && sha256sum --quiet -c data.sha256
	@taskset -c 11 $(PY) -S $(HERE)/flow_sites.py $(Z) $(MODEL)/model $(F63)/$(DIAG)/grhsim
	@cat $(Z)/samples.tsv

.PHONY: d26-archive d26-summary d26-audit
d26-archive: d26-verify
	@test ! -e $(Z)/full/observation.sha256
	@cd $(Z)/full && sha256sum cpu2/measure/full-grhsim/d26-{bits.bin,*.tsv} \
		trace/emu.log trace/trace.json > observation.sha256
d26-summary: d26-verify
	@cd $(Z)/full && sha256sum --quiet -c observation.sha256
	@cmp $(Z)/full/trace/trace.json $(V)/trace/grhsim/trace.json
	@PYTHONPATH=$(ROOT)/scripts/f62 $(PY) -S -c 'from pathlib import Path; import json, trace; d = Path("$(Z)/full/trace"); assert trace.trace(d / "emu.log") == json.loads((d / "trace.json").read_text())'
	@$(PY) -S $(HERE)/flow_report.py $(Z) $(F63)/D25/full
d26-audit: inputs
	+$(D26_MAKE) d26-replay
	+$(D26_MAKE) d26-sites
	+$(D26_MAKE) d26-summary

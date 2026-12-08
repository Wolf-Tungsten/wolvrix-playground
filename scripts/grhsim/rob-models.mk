# Standalone ROB model generation and object compilation.
ROB_WORK ?= $(ROB_ROOT)
ROB_MODELS ?= gsim event-staged event
ROB_INPUT_DIR ?= $(abspath $(ROB_WORK))/input
ROB_CANDIDATE_DIR ?= $(abspath $(ROB_WORK))/event-staged
ROB_CANDIDATE_FLAGS ?=
ROB_MODEL_ROOT_gsim = $(abspath $(ROB_WORK))/gsim
ROB_MODEL_ROOT_event = $(abspath $(ROB_WORK))/event
ROB_MODEL_ROOT_event-staged = $(abspath $(ROB_CANDIDATE_DIR))
rob_model_root = $(ROB_MODEL_ROOT_$(1))

ROB_F49 ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F49
ROB_FROZEN_RTL ?= $(ROB_F49)/inputs/rtl-build/rtl
ROB_GSIM ?= $(ROB_F49)/gsim/tool/gsim/gsim
ROB_GSIM_SHA256 ?= $(shell jq -r '.tool.sha256' "$(ROB_F49)/gsim/build-identity.json")
ROB_GSIM_EMIT_RUNTIME_PROFILE ?= 0
ROB_GSIM_FLAGS := --supernode-max-size=15 --cpp-max-size-KB=8192 --sep-mod=__DOT__ --sep-aggr=__DOT__
ROB_MODEL_CXX ?= $(GRHSIM_XS_CXX)
ROB_MODEL_CXXFLAGS ?= $(GRHSIM_XS_OPTIMIZE)
ROB_EVENT_CXXFLAGS ?= $(ROB_MODEL_CXXFLAGS) -DWOLVRIX_GRHSIM_PERF=0 -DWOLVRIX_GRHSIM_SN_TIMING=0 -DWOLVRIX_GRHSIM_WAVEFORM=0
ROB_GSIM_CXXFLAGS ?= $(ROB_MODEL_CXXFLAGS) -DGSIM -fbracket-depth=2048 -Wno-parentheses-equality
ROB_MODEL_JOBS ?= 12
ROB_EXTRACT_TIMEOUT ?= 90s
ROB_GENERATE_TIMEOUT ?= 180s
ROB_COMPILE_TIMEOUT ?= 240s
ROB_MODEL_ENV = env TMPDIR="$(abspath $(ROB_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1 LC_ALL=C
ROB_COMPONENT_SCRIPTS := $(REPO_ROOT)/testcase/xs-components/scripts
ROB_FRONTIER_PACKAGE ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F53/rounds/R10/emitter/python
ROB_FRONTIER_COMPUTE ?= all
ROB_FRONTIER_PENDING ?= all
ROB_FRONTIER_WRITERS ?= all
ROB_FRONTIER_FLAGS ?= --max-tu-bytes 16777216 --max-output-file-bytes 34359738368

.PHONY: rob_generate rob_extract rob_model_stats
rob_generate:
	@mkdir -p "$(dir $(ROB_WORK_LOCK))"
	+@set -eu; for model in $(ROB_MODELS); do \
	    flock -n "$(ROB_WORK_LOCK)" $(MAKE) --no-print-directory "rob_model_generate-$$model"; \
	done
rob_extract: $(ROB_INPUT_DIR)/.extracted

rob_model_stats:
	@timeout --kill-after=5s 30s $(ROB_MODEL_ENV) LC_ALL=C $(PYTHON) -S \
	    "$(REPO_ROOT)/scripts/grhsim/rob_model_stats.py" --out "$(abspath $(ROB_WORK))/models.json" \
	    $(foreach model,$(ROB_MODELS),--model "$(model)" "$(call rob_model_root,$(model))")

$(ROB_INPUT_DIR)/.extracted: $(ROB_F49)/identity.json $(ROB_F49)/inputs/event-sources.json $(ROB_FROZEN_RTL)/SimTop.fir $(ROB_COMPONENT_SCRIPTS)/extract_rob.py $(REPO_ROOT)/scripts/grhsim/rob_firrtl_input.py
	@mkdir -p "$(ROB_INPUT_DIR)/fixture" "$(abspath $(ROB_WORK))/tmp"
	@timeout --kill-after=5s "$(ROB_EXTRACT_TIMEOUT)" $(ROB_MODEL_ENV) $(PYTHON) -S \
	    "$(ROB_COMPONENT_SCRIPTS)/extract_rob.py" --source "$(ROB_FROZEN_RTL)" \
	    --output "$(ROB_INPUT_DIR)/fixture" --work "$(ROB_INPUT_DIR)" \
	    >"$(ROB_INPUT_DIR)/extract.log" 2>&1
	@jq -e --slurpfile identity "$(ROB_F49)/identity.json" \
	    '.source_firrtl_sha256 == $$identity[0].simtop_fir.sha256' "$(ROB_INPUT_DIR)/fixture/manifest.json" >/dev/null
	@timeout --kill-after=5s "$(ROB_EXTRACT_TIMEOUT)" $(ROB_MODEL_ENV) $(PYTHON) -S \
	    "$(REPO_ROOT)/scripts/grhsim/rob_firrtl_input.py" "$(ROB_INPUT_DIR)" \
	    "$(ROB_FROZEN_RTL)/SimTop.fir" "$(ROB_F49)/inputs/event-sources.json"
	@touch "$@"

.PHONY: rob_model_generate-gsim rob_model_generate-event-staged rob_model_generate-event
rob_model_generate-gsim: | rob_extract
	@mkdir -p "$(ROB_MODEL_ROOT_gsim)"
	@touch "$(ROB_MODEL_ROOT_gsim)/.generation-incomplete"
	@rm -f "$(ROB_MODEL_ROOT_gsim)/bin/.ready"
	@printf '%s  %s\n' "$(ROB_GSIM_SHA256)" "$(ROB_GSIM)" | sha256sum -c -
	@set -eu; root="$(ROB_MODEL_ROOT_gsim)"; \
	    scratch="$$(mktemp -d "$$root/.generation.XXXXXXXX")"; \
	    trap 'rm -rf -- "$$scratch"' EXIT; \
	    mkdir "$$scratch/model"; \
	    LC_ALL=C /usr/bin/time -v -o "$$root/generation.time" \
	        timeout --kill-after=5s "$(ROB_GENERATE_TIMEOUT)" $(ROB_MODEL_ENV) GSIM_EMIT_RUNTIME_PROFILE="$(ROB_GSIM_EMIT_RUNTIME_PROFILE)" \
	        "$(ROB_GSIM)" $(ROB_GSIM_FLAGS) --dump-stats-json --dump-stages=Final \
	        --dir "$$scratch/model" "$(ROB_INPUT_DIR)/Rob_gsim.fir" >"$$root/generation.log" 2>&1; \
	    timeout --kill-after=5s "$(ROB_EXTRACT_TIMEOUT)" $(ROB_MODEL_ENV) $(PYTHON) -S \
	        "$(ROB_COMPONENT_SCRIPTS)/fix_gsim_array_ports.py" --top Rob --dir "$$scratch/model" \
	        >"$$root/array-ports.log" 2>&1; \
	    test -f "$$scratch/model/Rob.h"; \
	    if [[ -d "$$root/model" ]]; then mv "$$root/model" "$$scratch/previous"; fi; \
	    if ! mv "$$scratch/model" "$$root/model"; then \
	        if [[ -d "$$scratch/previous" ]]; then mv "$$scratch/previous" "$$root/model"; fi; \
	        exit 1; \
	    fi; \
	    rm -f "$$root/.generation-incomplete"

rob_model_generate-event-staged: private ROB_EVENT_ROOT = $(ROB_MODEL_ROOT_event-staged)
rob_model_generate-event-staged: private ROB_EVENT_PACKAGE = $(abspath $(WOLVRIX_BUILD_DIR))/python
rob_model_generate-event-staged: private ROB_EVENT_FLAGS = $(GRHSIM_EVENT_ENTRY_FLAGS) --checkpoint-dir "$(ROB_EVENT_ROOT)" \
	$(if $(filter-out 0,$(GRHSIM_PARTITION_FIXED_COST)),--event-staged-fixed-cost "$(GRHSIM_PARTITION_FIXED_COST)") \
	$(if $(GRHSIM_PARTITION_DUPLICATE_EPSILON),--event-staged-duplicate-epsilon "$(GRHSIM_PARTITION_DUPLICATE_EPSILON)") \
	$(if $(strip $(GRHSIM_EVENT_PARTITION_CAPACITY)),--max-supernode-nodes "$(GRHSIM_EVENT_PARTITION_CAPACITY)") --max-round "$(GRHSIM_EVENT_MAX_EVAL_ROUNDS)" $(ROB_CANDIDATE_FLAGS)
rob_model_generate-event: private ROB_EVENT_ROOT = $(ROB_MODEL_ROOT_event)
rob_model_generate-event: private ROB_EVENT_PACKAGE = $(abspath $(ROB_FRONTIER_PACKAGE))
rob_model_generate-event: private ROB_EVENT_FLAGS = --simulation-model event --flatten-threads "$(GRHSIM_PIPELINE_THREADS)" \
	$(ROB_FRONTIER_FLAGS)
rob_model_generate-event: private ROB_EVENT_ENV = WOLVRIX_GRHSIM_ELIDE_REDUNDANT_MASKS=1 \
	WOLVRIX_GRHSIM_STANDALONE_SUPERNODE_MAX_LINES=8192 \
	WOLVRIX_GRHSIM_SHARED_COMPUTE_BYTES="$(ROB_FRONTIER_COMPUTE)" \
	WOLVRIX_GRHSIM_SHARED_PENDING_COMPUTE_BYTES="$(ROB_FRONTIER_PENDING)" \
	WOLVRIX_GRHSIM_SHARED_SCALAR_WRITERS="$(ROB_FRONTIER_WRITERS)"
rob_model_generate-event-staged rob_model_generate-event: | rob_extract
	@mkdir -p "$(ROB_EVENT_ROOT)"
	@touch "$(ROB_EVENT_ROOT)/.generation-incomplete"
	@rm -f "$(ROB_EVENT_ROOT)/bin/.ready"
	@LC_ALL=C /usr/bin/time -v -o "$(ROB_EVENT_ROOT)/generation.time" \
	    timeout --kill-after=5s "$(ROB_GENERATE_TIMEOUT)" $(ROB_MODEL_ENV) $(ROB_EVENT_ENV) \
	    WOLVRIX_INGEST_TRANSACTION_DIR="$(ROB_EVENT_ROOT)/transactions" \
	    PYTHONPATH="$(ROB_EVENT_PACKAGE)" $(PYTHON) -S "$(REPO_ROOT)/scripts/wolvrix_xs_grhsim.py" \
	    "$(ROB_INPUT_DIR)/event-sources.json" Rob "$(ROB_EVENT_ROOT)/flat.json" \
	    "$(ROB_EVENT_ROOT)/final.json" "$(ROB_EVENT_ROOT)/roundtrip.json" "$(ROB_INPUT_DIR)/event-sources.json" info \
	    --sources-manifest "$(ROB_INPUT_DIR)/event-sources.json" --no-roundtrip-verify --no-store-grh-checkpoints \
	    --no-inspection-artifacts --emit-cpp-dir "$(ROB_EVENT_ROOT)/model" $(ROB_EVENT_FLAGS) \
	    >"$(ROB_EVENT_ROOT)/generation.log" 2>&1
	@test -f "$(ROB_EVENT_ROOT)/model/grhsim_Rob.hpp"
	@rm -f "$(ROB_EVENT_ROOT)/.generation-incomplete"

.PHONY: rob_model_compile-gsim rob_model_compile-event-staged rob_model_compile-event
rob_model_compile-gsim:
	@test ! -e "$(ROB_MODEL_ROOT_gsim)/.generation-incomplete"
	@test -f "$(ROB_MODEL_ROOT_gsim)/model/Rob.h"
	@mkdir -p "$(ROB_MODEL_ROOT_gsim)/obj"
	@rm -f "$(ROB_MODEL_ROOT_gsim)/bin/.ready"
	+@set -eu; root="$(ROB_MODEL_ROOT_gsim)"; \
	    printf '%s\n' "$(ROB_MODEL_CXX)" "$(ROB_GSIM_CXXFLAGS)" >"$$root/compile-config.partial"; \
	    rebuild=(); \
	    if ! cmp -s "$$root/compile-config.partial" "$$root/compile-config"; then \
	        rm -f "$$root/compile-config"; rebuild=(-B); \
	    fi; \
	    LC_ALL=C /usr/bin/time -v -o "$$root/compile-latest.time" \
	        timeout --kill-after=5s "$(ROB_COMPILE_TIMEOUT)" $(ROB_MODEL_ENV) \
	        $(MAKE) --no-print-directory -f "$(REPO_ROOT)/scripts/grhsim/rob-gsim-build.mk" \
	        -j"$(ROB_MODEL_JOBS)" "$${rebuild[@]}" MODEL="$$root" \
	        CXX="$(ROB_MODEL_CXX)" CXXFLAGS="$(ROB_GSIM_CXXFLAGS)" >"$$root/compile-latest.log" 2>&1; \
	    mv "$$root/compile-config.partial" "$$root/compile-config"
	@root="$(ROB_MODEL_ROOT_gsim)"; \
	    if [[ ! -f "$$root/compile.time" ]] || \
	        [[ -n "$$(find "$$root/obj" -maxdepth 1 -name '*.o' -newer "$$root/compile.time" -print -quit)" ]]; then \
	        cp "$$root/compile-latest.time" "$$root/compile.time"; \
	        cp "$$root/compile-latest.log" "$$root/compile.log"; \
	    fi

rob_model_compile-event-staged: private ROB_EVENT_ROOT = $(ROB_MODEL_ROOT_event-staged)
rob_model_compile-event: private ROB_EVENT_ROOT = $(ROB_MODEL_ROOT_event)
rob_model_compile-event-staged rob_model_compile-event:
	@test ! -e "$(ROB_EVENT_ROOT)/.generation-incomplete"
	@test -f "$(ROB_EVENT_ROOT)/model/Makefile"
	@rm -f "$(ROB_EVENT_ROOT)/bin/.ready"
	+@set -eu; root="$(ROB_EVENT_ROOT)"; \
	    printf '%s\n' "$(ROB_MODEL_CXX)" "$(ROB_EVENT_CXXFLAGS)" >"$$root/compile-config.partial"; \
	    rebuild=(); \
	    if ! cmp -s "$$root/compile-config.partial" "$$root/compile-config"; then \
	        rm -f "$$root/compile-config"; rebuild=(-B); \
	    fi; \
	    LC_ALL=C /usr/bin/time -v -o "$$root/compile-latest.time" \
	        timeout --kill-after=5s "$(ROB_COMPILE_TIMEOUT)" $(ROB_MODEL_ENV) \
	        $(MAKE) --no-print-directory -C "$$root/model" -j"$(ROB_MODEL_JOBS)" "$${rebuild[@]}" \
	        CXX="$(ROB_MODEL_CXX)" CXXFLAGS="$(ROB_EVENT_CXXFLAGS)" >"$$root/compile-latest.log" 2>&1; \
	    mv "$$root/compile-config.partial" "$$root/compile-config"
	@root="$(ROB_EVENT_ROOT)"; \
	    if [[ "$$root/model/libgrhsim_Rob.a" -nt "$$root/compile.time" ]]; then \
	        cp "$$root/compile-latest.time" "$$root/compile.time"; \
	        cp "$$root/compile-latest.log" "$$root/compile.log"; \
	    fi
	@set -o pipefail; ar t "$(ROB_EVENT_ROOT)/model/libgrhsim_Rob.a" | \
	    sed 's|^|$(ROB_EVENT_ROOT)/model/|' >"$(ROB_EVENT_ROOT)/objects.rsp"

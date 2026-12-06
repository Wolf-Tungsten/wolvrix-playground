F54_XS_WORK ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F54/rounds/R06
F54_XS_SOURCES ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F49/inputs/event-sources.json
F54_XS_GENERATION_TIMEOUT ?= 15m
F54_XS_GENERATION_TIMEOUT_FLAGS ?= --kill-after=5s
F54_XS_GENERATION ?= $(F54_XS_WORK)/generation
F54_FIXED_COST ?= 0

.PHONY: generate_f54_xiangshan
generate_f54_xiangshan:
	@mkdir -p "$(F54_XS_GENERATION)" "$(F54_XS_WORK)/tmp"
	@ulimit -v 146800640; \
	/usr/bin/time -v -o "$(F54_XS_GENERATION)/time.txt" \
		timeout $(F54_XS_GENERATION_TIMEOUT_FLAGS) "$(F54_XS_GENERATION_TIMEOUT)" \
	env TMPDIR="$(abspath $(F54_XS_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1 \
		WOLVRIX_INGEST_TRANSACTION_DIR="$(abspath $(F54_XS_GENERATION))/transactions" \
		PYTHONPATH="$(abspath $(WOLVRIX_BUILD_DIR))/python" $(PYTHON) -S \
		"$(REPO_ROOT)/scripts/wolvrix_xs_grhsim.py" \
		"$(F54_XS_SOURCES)" SimTop "$(F54_XS_GENERATION)/flat.json" \
		"$(F54_XS_GENERATION)/final.json" "$(F54_XS_GENERATION)/roundtrip.json" \
		"$(F54_XS_SOURCES)" info --sources-manifest "$(F54_XS_SOURCES)" $(F54_ENTRY_FLAGS) \
		$(if $(filter-out 0,$(F54_FIXED_COST)),--event-staged-fixed-cost "$(F54_FIXED_COST)") \
		$(if $(F54_DUPLICATE_EPSILON),--event-staged-duplicate-epsilon "$(F54_DUPLICATE_EPSILON)") \
		$(if $(strip $(F54_CAPACITY)),--max-supernode-nodes "$(F54_CAPACITY)") --max-round "$(F54_MAX_EVAL_ROUNDS)" \
		--no-store-grh-checkpoints --checkpoint-dir "$(F54_XS_GENERATION)" \
		--emit-cpp-dir "$(F54_XS_GENERATION)/model" >"$(F54_XS_GENERATION)/run.log" 2>&1

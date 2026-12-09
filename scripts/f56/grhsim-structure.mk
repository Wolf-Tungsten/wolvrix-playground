# Capture the event-staged pipeline through partition statistics.
F56_GRHSIM_CONFIG ?= noguide
F56_GRHSIM_CAPACITY ?= 192
F56_GRHSIM_THREADS ?= 16
F56_GRHSIM_ROUND ?= $(F56_ROOT)/rounds/R01
F56_GRHSIM_OUTPUT_DIR ?= $(F56_ROOT)/grhsim
F56_GRHSIM_SIMPLIFY_CHECKPOINT ?=
F56_GRHSIM_SAVE_SIMPLIFY ?= 0
F56_GRHSIM_SAVE_PARTITION ?= 0
F56_GRHSIM_STRUCTURE ?= 1
F56_GRHSIM_RUN_DIR ?= $(F56_GRHSIM_ROUND)/$(F56_TOP)-$(F56_GRHSIM_CONFIG)$(if $(strip $(F56_GRHSIM_SIMPLIFY_CHECKPOINT)),-replay)$(if $(filter 0,$(F56_GRHSIM_STRUCTURE)),-legacy)
F56_GRHSIM_MANIFEST ?= $(if $(F56_FROZEN_INPUT_MATCH),$(dir $(F56_FROZEN_INPUT))event-sources.json)
F56_GRHSIM_SIGNATURE_PREFIX ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F55/rounds/R42/signature/replay
F56_GRHSIM_EXPECTED_SHA256 ?= $(F56_EXPECTED_SHA256)
F56_GRHSIM_RETAINED_INSTANCE ?= $(F56_REQUIRED_INSTANCE)
F56_GRHSIM_PREFIX_DEPTH ?= 4
F56_GRHSIM_CGROUP ?= 1
F56_GRHSIM_SCOPE = $(if $(filter 1,$(F56_GRHSIM_CGROUP)),systemd-run --user --scope -p MemoryMax=96G -p MemorySwapMax=0 -p OOMPolicy=continue bash "$(REPO_ROOT)/scripts/f56/grhsim-scope.sh" "$$run")

F56_R03_WORK := $(F56_ROOT)/rounds/R03
F56_R03_ANALYSIS ?=

.PHONY: f56_r03_analyze
f56_r03_analyze:
	@test -n "$(F56_R03_ANALYSIS)" && test -f "$(F56_R03_WORK)/$(F56_R03_ANALYSIS)"
	@mkdir -p "$(F56_R03_WORK)/tmp"
	@TMPDIR="$(abspath $(F56_R03_WORK))/tmp" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -S "$(F56_R03_WORK)/$(F56_R03_ANALYSIS)"

.PHONY: f56_grhsim_structure
f56_grhsim_structure:
	@set -eu; run="$(abspath $(F56_GRHSIM_RUN_DIR))"; \
		mkdir -p "$$run/tmp" "$$run/raw" "$$run/transactions"; \
		exec 9>"$$run/capture.lock"; flock -n 9; \
		args=(--input "$(abspath $(F56_INPUT))" --top "$(F56_TOP)" --threads "$(F56_GRHSIM_THREADS)" \
			--capacity "$(F56_GRHSIM_CAPACITY)" --config "$(F56_GRHSIM_CONFIG)" --work-dir "$$run" \
			$(if $(strip $(GRHSIM_PARTITION_MODE)),--partition-mode "$(GRHSIM_PARTITION_MODE)") \
			--output-dir "$(abspath $(F56_GRHSIM_OUTPUT_DIR))" --prefix-depth "$(F56_GRHSIM_PREFIX_DEPTH)" \
			--retained-instance "$(F56_GRHSIM_RETAINED_INSTANCE)" \
			$(if $(strip $(F56_GRHSIM_MANIFEST)),--manifest "$(abspath $(F56_GRHSIM_MANIFEST))") \
			$(if $(strip $(F56_GRHSIM_SIMPLIFY_CHECKPOINT)),--simplify-checkpoint "$(abspath $(F56_GRHSIM_SIMPLIFY_CHECKPOINT))") \
			$(if $(strip $(F56_GRHSIM_EXPECTED_SHA256)),--expected-sha256 "$(F56_GRHSIM_EXPECTED_SHA256)") \
			$(if $(filter profile,$(F56_GRHSIM_CONFIG)),--signature-prefix "$(abspath $(F56_GRHSIM_SIGNATURE_PREFIX))") \
			$(if $(filter 1,$(F56_GRHSIM_SAVE_SIMPLIFY)),--save-simplify-checkpoint) \
			$(if $(filter 1,$(F56_GRHSIM_SAVE_PARTITION)),--save-partition-checkpoint) \
			$(call GRHSIM_PARTITION_EXACT_WAKE_SWITCH) \
			$(if $(filter 0,$(F56_GRHSIM_STRUCTURE)),--without-structure)); \
		command=($(F56_GRHSIM_SCOPE) env LC_ALL=C /usr/bin/time -q -f '%e\t%M' -o "$$run/time.tsv" \
			env TMPDIR="$$run/tmp" WOLVRIX_INGEST_TRANSACTION_DIR="$$run/transactions" PYTHONDONTWRITEBYTECODE=1 \
			PYTHONPATH="$(abspath $(WOLVRIX_BUILD_DIR))/python:$(REPO_ROOT)/scripts" $(PYTHON) -S \
			"$(REPO_ROOT)/scripts/f56/grhsim_structure.py" "$${args[@]}"); \
		ulimit -c 0; printf '%q ' "$${command[@]}" > "$$run/command.txt"; printf '\n' >> "$$run/command.txt"; \
		date -Is > "$$run/start.time"; \
		printf 'GRHSIM started %s. Log is %s/run.log\n' "$$(cat "$$run/start.time")" "$$run"; \
		status=0; "$${command[@]}" > "$$run/run.log" 2>&1 || status=$$?; \
		date -Is > "$$run/end.time"; printf '%s\n' "$$status" > "$$run/exit-status"; \
		if [[ "$$status" != 0 ]]; then tail -n 40 "$$run/run.log" >&2; exit "$$status"; fi; \
		if [[ "$(F56_GRHSIM_STRUCTURE)" != 0 ]]; then \
			PYTHONDONTWRITEBYTECODE=1 TMPDIR="$$run/tmp" PYTHONPATH="$(abspath $(WOLVRIX_BUILD_DIR))/python:$(REPO_ROOT)/scripts" \
				$(PYTHON) -S "$(REPO_ROOT)/scripts/f56/grhsim_structure.py" "$${args[@]}" --publish \
				> "$$run/publish.log" 2>&1 || { cat "$$run/publish.log" >&2; exit 1; }; \
		fi

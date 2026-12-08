# GSIM graph structure without compiling or running the generated model.
F56_ROOT ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F56
F56_ROUND ?= $(F56_ROOT)/rounds/R00
F56_FROZEN_INPUT := $(REPO_ROOT)/ptmp/firrtl-ingest/F49/inputs/SimTop.fir
F56_FROZEN_INPUT_SHA256 := 37a9e55c19dff73ec753b6cc148aad9534b2ea046cc202a9a3a82d20a3bc3299
F56_FROZEN_INPUT_MATCH = $(filter $(F56_FROZEN_INPUT),$(abspath $(F56_INPUT)))
F56_INPUT ?= $(F56_FROZEN_INPUT)
F56_TOP ?= SimTop
F56_CAPACITY ?= 15
F56_OUTPUT_DIR ?= $(if $(F56_FROZEN_INPUT_MATCH),$(F56_ROOT)/gsim,$(F56_ROUND)/$(F56_TOP)/result)
F56_RUN_DIR ?= $(if $(F56_FROZEN_INPUT_MATCH),$(F56_ROUND)/cap$(F56_CAPACITY),$(F56_OUTPUT_DIR)/capture-cap$(F56_CAPACITY))
F56_CGROUP ?= 1
# GSIM alone peaks near 102 GiB on the whole design (F14), so the whole-design capture needs 128G.
F56_MEMORY_MAX ?= 96G
F56_MINIMAL ?= 0
F56_SNAPSHOT_STAGE ?=
F56_EXPECTED_SHA256 ?= $(if $(F56_FROZEN_INPUT_MATCH),$(F56_FROZEN_INPUT_SHA256))
F56_REQUIRED_INSTANCE ?= $(if $(F56_FROZEN_INPUT_MATCH),cpu.l_soc.core_with_l2.core.backend.inner.ctrlBlock.rob)

F56_GSIM_SOURCE := $(REPO_ROOT)/reference/gsim
F56_GSIM_BUILD ?= $(F56_ROUND)/gsim-build
F56_GSIM := $(F56_GSIM_BUILD)/gsim/gsim
F56_GSIM_REUSE_BUILD ?= 0
F56_GSIM_ORIGINAL ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F49/gsim/tool/gsim/gsim
F56_GSIM_PRELOAD ?=
F56_GSIM_MALLOC_CONF ?=
F56_GSIM_ALLOC_ENV = $(if $(strip $(F56_GSIM_PRELOAD)),LD_PRELOAD="$(F56_GSIM_PRELOAD)") $(if $(strip $(F56_GSIM_MALLOC_CONF)),MALLOC_CONF="$(F56_GSIM_MALLOC_CONF)")
F56_GSIM_FLAGS = --supernode-max-size=$(F56_CAPACITY) --cpp-max-size-KB=8192 --sep-mod=__DOT__ --sep-aggr=__DOT__
F56_SCOPE = $(if $(filter 1,$(F56_CGROUP)),systemd-run --user --scope -p MemoryMax=$(F56_MEMORY_MAX) -p MemorySwapMax=0 -p OOMPolicy=continue bash "$(REPO_ROOT)/scripts/f56/gsim-scope.sh" "$$run")

.PHONY: f56_gsim_structure f56_gsim_build f56_gsim_capture f56_gsim_aggregate f56_gsim_baseline
f56_gsim_structure: f56_gsim_capture
	@$(MAKE) --no-print-directory f56_gsim_aggregate

f56_gsim_build:
	@mkdir -p "$(F56_GSIM_BUILD)/tmp"
	@TMPDIR="$(abspath $(F56_GSIM_BUILD))/tmp" \
		$(MAKE) --no-print-directory -C "$(F56_GSIM_SOURCE)" build-gsim \
		BUILD_DIR="$(abspath $(F56_GSIM_BUILD))" > "$(F56_GSIM_BUILD)/build.log" 2>&1 \
		|| { tail -n 60 "$(F56_GSIM_BUILD)/build.log"; exit 1; }

f56_gsim_capture: $(if $(filter 1,$(F56_GSIM_REUSE_BUILD)),,f56_gsim_build)
	@set -eu; \
		input="$(abspath $(F56_INPUT))"; run="$(abspath $(F56_RUN_DIR))"; \
		test -x "$(abspath $(F56_GSIM))" || { printf 'Missing GSIM binary: %s\n' "$(abspath $(F56_GSIM))" >&2; exit 1; }; \
		mkdir -p "$$run/model" "$$run/raw" "$$run/tmp"; \
		exec 9>"$$run/capture.lock"; flock -n 9; \
		$(f56_verify_input); \
		git -C "$(F56_GSIM_SOURCE)" rev-parse HEAD > "$$run/gsim-revision.txt"; \
		"$(abspath $(F56_GSIM))" --version > "$$run/gsim-version.txt"; \
		command=($(F56_SCOPE) env LC_ALL=C /usr/bin/time -q -f '%e\t%M' -o "$$run/time.tsv" \
			env TMPDIR="$$run/tmp" GSIM_EMIT_RUNTIME_PROFILE=0 $(F56_GSIM_ALLOC_ENV) stdbuf -oL \
			"$(abspath $(F56_GSIM))" $(F56_GSIM_FLAGS) \
			--structure-stats="$$run/raw" --dir "$$run/model" "$$input"); \
		$(f56_run_command)

f56_gsim_aggregate:
	@set -eu; run="$(abspath $(F56_RUN_DIR))"; raw="$$run/raw"; \
		mkdir -p "$(abspath $(F56_OUTPUT_DIR))"; \
		args=(); \
		if [[ -s "$$run/baseline/phases.tsv" ]]; then \
			cmp "$$run/input.sha256" "$$run/baseline/input.sha256"; \
			args+=(--native-phase-counts "$$run/baseline/phases.tsv"); \
		fi; \
		if [[ "$(F56_SNAPSHOT_STAGE)" = graphInitPartition ]]; then \
			raw="$$raw/partition"; args+=(--snapshot-stage "$(F56_SNAPSHOT_STAGE)"); \
		fi; \
		if [[ "$(F56_MINIMAL)" = 1 ]]; then args+=(--minimal); \
		elif [[ -n "$(F56_REQUIRED_INSTANCE)" ]]; then args+=(--required-instance "$(F56_REQUIRED_INSTANCE)"); fi; \
		if ! TMPDIR="$$run/tmp" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) "$(REPO_ROOT)/scripts/f56/aggregate_gsim_structure.py" \
			--raw-dir "$$raw" --output-dir "$(abspath $(F56_OUTPUT_DIR))" --capacity "$(F56_CAPACITY)" \
			--input "$(abspath $(F56_INPUT))" --input-sha256 "$$(cat "$$run/input.sha256")" \
			--gsim-revision "$$(cat "$$run/gsim-revision.txt")" --command-line "$$(cat "$$run/command.txt")" \
			--timing "$$run/time.tsv" --top "$(F56_TOP)" "$${args[@]}" > "$$run/aggregate.log" 2>&1; then \
			cat "$$run/aggregate.log"; exit 1; \
		fi

f56_gsim_baseline:
	@set -eu; \
		input="$(abspath $(F56_INPUT))"; run="$(abspath $(F56_RUN_DIR))/baseline"; \
		mkdir -p "$$run/model" "$$run/tmp"; \
		exec 9>"$$run/capture.lock"; flock -n 9; \
		$(f56_verify_input); \
		"$(abspath $(F56_GSIM_ORIGINAL))" --version > "$$run/gsim-version.txt"; \
		trace_dir=$$(mktemp -d "$$run/tmp/trace.XXXXXXXX"); \
		trace_fifo="$$trace_dir/partition.fifo"; mkfifo "$$trace_fifo"; \
		LC_ALL=C grep -a -E $$'^(super|graph|revision)\t' "$$trace_fifo" > "$$run/partition.tsv" & \
		trace_filter=$$!; trap 'kill "$$trace_filter" 2>/dev/null || true' EXIT; \
		command=($(F56_SCOPE) env LC_ALL=C /usr/bin/time -q -f '%e\t%M' -o "$$run/time.tsv" \
			env TMPDIR="$$run/tmp" GSIM_EMIT_RUNTIME_PROFILE=0 $(F56_GSIM_ALLOC_ENV) stdbuf -oL \
			"$(abspath $(F56_GSIM_ORIGINAL))" $(F56_GSIM_FLAGS) \
			--trace-partition="$$trace_fifo" --trace-input-sha256="$$input_sha" \
			--dir "$$run/model" "$$input"); \
		$(f56_run_command); \
		wait "$$trace_filter"; trap - EXIT; \
		TMPDIR="$$run/tmp" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) "$(REPO_ROOT)/scripts/f56/gsim_baseline_phases.py" \
			--run-dir "$$run" --top "$(F56_TOP)"

define f56_verify_input
input_sha=$$(sha256sum -- "$$input"); input_sha=$${input_sha%% *}; \
expected_sha="$(F56_EXPECTED_SHA256)"; \
if [[ -n "$$expected_sha" ]] && [[ "$$input_sha" != "$$expected_sha" ]]; then \
	printf 'Unexpected SHA-256 for %s\nExpected %s\nActual   %s\n' "$$input" "$$expected_sha" "$$input_sha" >&2; exit 1; \
fi; \
printf '%s\n' "$$input_sha" > "$$run/input.sha256"; \
input_top=$$(awk '$$1 == "circuit" { sub(/:$$/, "", $$2); print $$2; exit }' "$$input"); \
if [[ "$$input_top" != "$(F56_TOP)" ]]; then \
	printf 'Input circuit is %s, expected %s\n' "$$input_top" "$(F56_TOP)" >&2; exit 1; \
fi
endef

define f56_run_command
ulimit -c 0; \
printf '%q ' "$${command[@]}" > "$$run/command.txt"; \
printf '\n' >> "$$run/command.txt"; \
date -Is > "$$run/start.time"; \
printf 'GSIM started %s. Log is %s/gsim.log\n' "$$(cat "$$run/start.time")" "$$run"; \
status=0; "$${command[@]}" > "$$run/gsim.log" 2>&1 || status=$$?; \
date -Is > "$$run/end.time"; \
if [[ "$$status" != 0 ]]; then tail -n 40 "$$run/gsim.log" >&2; exit "$$status"; fi
endef

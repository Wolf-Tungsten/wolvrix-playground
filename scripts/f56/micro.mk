# Extract and partition standalone F56 instances with the existing captures.
F56_MICRO ?=
F56_MICRO_SOURCE ?= $(F56_FROZEN_INPUT)
F56_MICRO_SOURCE_MANIFEST ?= $(if $(filter $(F56_FROZEN_INPUT),$(abspath $(F56_MICRO_SOURCE))),$(dir $(F56_FROZEN_INPUT))event-sources.json)
F56_MICRO_SOURCE_SHA256 ?= $(if $(filter $(F56_FROZEN_INPUT),$(abspath $(F56_MICRO_SOURCE))),$(F56_FROZEN_INPUT_SHA256))
F56_MICRO_ROOT := $(F56_ROOT)/micro
F56_MICRO_WORK := $(F56_ROOT)/rounds/R02
F56_MICRO_MODULES := $(REPO_ROOT)/scripts/f56/micro-modules.json
F56_MICRO_DIR = $(abspath $(F56_MICRO_ROOT)/$(F56_MICRO))
F56_MICRO_GSIM_BUILD ?= $(F56_ROOT)/rounds/R00/gsim-build
F56_MICRO_WOLVRIX_BUILD ?= $(if $(filter file,$(origin WOLVRIX_BUILD_DIR)),$(F56_ROOT)/rounds/R01/build,$(WOLVRIX_BUILD_DIR))
# Keep replay outputs separate from the frozen inputs during a scan.
F56_MICRO_REPLAY_ROOT ?=
F56_MICRO_REPLAY_CONFIG ?= noguide
F56_MICRO_REPLAY_DIR = $(if $(strip $(F56_MICRO_REPLAY_ROOT)),$(abspath $(F56_MICRO_REPLAY_ROOT))/$(F56_MICRO),$(F56_MICRO_DIR))/grhsim/replay
F56_MICRO_REPLAY_WORK = $(or $(strip $(F56_MICRO_REPLAY_ROOT)),$(F56_MICRO_WORK))
F56_MICRO_REPLAY_MEMORY_MAX ?= 32G
F56_MICRO_WHOLE_GRHSIM_CAPTURE ?=
F56_MICRO_CAPACITY ?= 192

.PHONY: f56_micro_extract f56_micro_structure f56_micro_all f56_micro_summary f56_micro_replay
.PHONY: _f56_micro_gsim _f56_micro_grhsim _f56_micro_replay_one _f56_micro_replay_serial

define f56_micro_capture_status
status=0; "$$@" > "$$log" 2>&1 || status=$$?; \
printf '%s\n' "$$status" > "$$marker"; \
if [[ "$$status" != 0 ]]; then tail -n 35 "$$log" >&2; exit "$$status"; fi
endef

f56_micro_extract:
	@set -eu; \
		jq -e --arg name "$(F56_MICRO)" 'has($$name)' "$(F56_MICRO_MODULES)" >/dev/null \
			|| { printf 'Unknown F56_MICRO: %s\n' "$(F56_MICRO)" >&2; exit 2; }; \
		dir="$(F56_MICRO_DIR)"; mkdir -p "$$dir/tmp"; \
		marker="$$dir/extract.status"; log="$$dir/extract.log"; printf 'pending\n' > "$$marker"; \
		set -- env TMPDIR="$$dir/tmp" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) "$(REPO_ROOT)/scripts/f56/micro_extract.py" \
			--input "$(abspath $(F56_MICRO_SOURCE))" --modules "$(F56_MICRO_MODULES)" \
			--micro "$(F56_MICRO)" --output-dir "$$dir" \
			$(if $(strip $(F56_MICRO_SOURCE_SHA256)),--expected-sha256 "$(F56_MICRO_SOURCE_SHA256)") \
			$(if $(strip $(F56_MICRO_SOURCE_MANIFEST)),--frozen-manifest "$(abspath $(F56_MICRO_SOURCE_MANIFEST))"); \
		$(f56_micro_capture_status)

f56_micro_structure:
	@set -eu; dir="$(F56_MICRO_DIR)"; \
		$(MAKE) --no-print-directory f56_micro_extract; \
		mkdir -p "$$dir/gsim" "$$dir/grhsim"; \
		printf 'pending\n' > "$$dir/gsim/structure.status"; \
		printf 'pending\n' > "$$dir/grhsim/structure.status"; \
		status=0; \
		$(MAKE) --no-print-directory _f56_micro_gsim || status=$$?; \
		$(MAKE) --no-print-directory _f56_micro_grhsim || status=$$?; \
		exit "$$status"

_f56_micro_gsim:
	@set -eu; dir="$(F56_MICRO_DIR)"; manifest="$$dir/manifest.json"; \
		mkdir -p "$$dir/gsim"; marker="$$dir/gsim/structure.status"; log="$$dir/gsim/structure.log"; \
		printf 'pending\n' > "$$marker"; \
		top=$$(jq -er '.top' "$$manifest"); \
		input=$$(jq -er '.artifacts.gsim.path' "$$manifest"); \
		sha=$$(jq -er '.artifacts.gsim.sha256' "$$manifest"); \
		set -- $(MAKE) --no-print-directory f56_gsim_structure F56_GSIM_REUSE_BUILD=1 \
			F56_GSIM_BUILD="$(abspath $(F56_MICRO_GSIM_BUILD))" F56_CGROUP=0 F56_CAPACITY=15 \
			F56_TOP="$$top" F56_INPUT="$$input" F56_EXPECTED_SHA256="$$sha" F56_REQUIRED_INSTANCE= \
			F56_OUTPUT_DIR="$$dir/gsim" F56_RUN_DIR="$$dir/gsim/capture"; \
		$(f56_micro_capture_status)

_f56_micro_replay_one: private micro_grhsim_dir = $(F56_MICRO_REPLAY_DIR)
_f56_micro_replay_one: private micro_grhsim_config = $(F56_MICRO_REPLAY_CONFIG)
_f56_micro_grhsim: private micro_grhsim_dir = $(F56_MICRO_DIR)/grhsim
_f56_micro_grhsim: private micro_grhsim_config = noguide
_f56_micro_replay_one _f56_micro_grhsim:
	@set -eu; dir="$(F56_MICRO_DIR)"; out="$(micro_grhsim_dir)"; manifest="$$dir/manifest.json"; \
		mkdir -p "$$out"; marker="$$out/structure.status"; log="$$out/structure.log"; \
		printf 'pending\n' > "$$marker"; \
		if [[ ! -s "$$manifest" || ! -s "$$dir/extract.status" || "$$(cat "$$dir/extract.status")" != 0 ]]; then \
			printf 'No successful extraction for %s\n' "$(F56_MICRO)" > "$$log"; \
			printf '1\n' > "$$marker"; cat "$$log" >&2; exit 1; \
		fi; \
		top=$$(jq -er '.top' "$$manifest"); \
		input=$$(jq -er '.artifacts.grhsim.path' "$$manifest"); \
		sha=$$(jq -er '.artifacts.grhsim.sha256' "$$manifest"); \
		event_manifest=; if [[ -f "$$dir/event-sources.json" ]]; then event_manifest="$$dir/event-sources.json"; fi; \
		checkpoint=; save=1; \
		if [[ "$@" = _f56_micro_replay_one ]]; then \
			checkpoint="$$dir/grhsim/capture/simplify/simplify.json"; save=0; \
			if [[ ! -s "$$checkpoint" || ! -s "$$dir/grhsim/capture/input.sha256" \
				|| "$$(cat "$$dir/grhsim/capture/input.sha256")" != "$$sha" ]]; then \
				printf 'No simplify checkpoint matching %s\n' "$$sha" > "$$log"; \
				printf '1\n' > "$$marker"; cat "$$log" >&2; exit 1; \
			fi; \
		fi; \
		set -- env GRHSIM_TRACK_PROVENANCE=1 $(MAKE) --no-print-directory f56_grhsim_structure \
			WOLVRIX_BUILD_DIR="$(abspath $(F56_MICRO_WOLVRIX_BUILD))" F56_GRHSIM_CGROUP=0 \
			F56_TOP="$$top" F56_INPUT="$$input" F56_EXPECTED_SHA256="$$sha" F56_REQUIRED_INSTANCE= \
			F56_GRHSIM_CONFIG="$(micro_grhsim_config)" F56_GRHSIM_CAPACITY="$(F56_MICRO_CAPACITY)" F56_GRHSIM_THREADS=16 F56_GRHSIM_STRUCTURE=1 \
			F56_GRHSIM_RUN_DIR="$$out/capture" F56_GRHSIM_OUTPUT_DIR="$$out" F56_GRHSIM_MANIFEST="$$event_manifest" \
			F56_GRHSIM_SIMPLIFY_CHECKPOINT="$$checkpoint" F56_GRHSIM_SAVE_SIMPLIFY="$$save" F56_GRHSIM_SAVE_PARTITION=0; \
		$(f56_micro_capture_status)

f56_micro_all:
	@set -eu; \
		modules=$$(jq -er 'keys_unsorted | .[]' "$(F56_MICRO_MODULES)"); \
		run() { \
			if ! $(MAKE) --no-print-directory f56_micro_structure F56_MICRO="$$1"; then \
				printf 'F56 capture incomplete for %s\n' "$$1" >&2; \
			fi; \
		}; \
		run loadUnit0; \
		for name in $$modules; do if [[ "$$name" != loadUnit0 ]]; then run "$$name"; fi; done
	@$(MAKE) --no-print-directory f56_micro_summary

f56_micro_summary: private micro_summary_work = $(if $(filter 1,$(F56_MICRO_REPLAY_SUMMARY)),$(F56_MICRO_REPLAY_WORK),$(F56_MICRO_WORK))
f56_micro_summary:
	@mkdir -p "$(micro_summary_work)/tmp"
	@TMPDIR="$(abspath $(micro_summary_work))/tmp" PYTHONDONTWRITEBYTECODE=1 $(PYTHON) "$(REPO_ROOT)/scripts/f56/micro_summary.py" \
		--root "$(abspath $(F56_ROOT))" --modules "$(F56_MICRO_MODULES)" --capacity "$(F56_MICRO_CAPACITY)" \
		$(if $(filter 1,$(F56_MICRO_REPLAY_SUMMARY)),--replay --replay-config "$(F56_MICRO_REPLAY_CONFIG)" $(if $(strip $(F56_MICRO_REPLAY_ROOT)),--replay-root "$(abspath $(F56_MICRO_REPLAY_ROOT))")) \
		$(if $(strip $(F56_MICRO_WHOLE_GRHSIM_CAPTURE)),--whole-grhsim-capture "$(abspath $(F56_MICRO_WHOLE_GRHSIM_CAPTURE))")

f56_micro_replay:
	@set -eu; work="$(abspath $(F56_MICRO_REPLAY_WORK))"; mkdir -p "$$work"; \
		command=(env LC_ALL=C /usr/bin/time -q -f '%e\t%M' -o "$$work/replay-time.tsv" \
			$(MAKE) --no-print-directory _f56_micro_replay_serial); \
		if [[ "$(F56_MICRO_REPLAY_MEMORY_MAX)" != 0 ]]; then \
			command=(systemd-run --user --scope -p MemoryMax="$(F56_MICRO_REPLAY_MEMORY_MAX)" \
				-p MemorySwapMax=0 -p OOMPolicy=continue bash "$(REPO_ROOT)/scripts/f56/grhsim-scope.sh" "$$work" "$${command[@]}"); \
		fi; \
		"$${command[@]}" > "$$work/replay.log" 2>&1 || { tail -n 35 "$$work/replay.log"; exit 1; }; \
		cat "$$work/replay-time.tsv"

_f56_micro_replay_serial:
	@set -eu; modules=$$(jq -er 'keys_unsorted | .[]' "$(F56_MICRO_MODULES)"); \
		for name in $$modules; do \
			if ! $(MAKE) --no-print-directory _f56_micro_replay_one F56_MICRO="$$name"; then \
				printf 'F56 replay incomplete for %s\n' "$$name" >&2; \
			fi; \
		done
	@$(MAKE) --no-print-directory f56_micro_summary F56_MICRO_REPLAY_SUMMARY=1

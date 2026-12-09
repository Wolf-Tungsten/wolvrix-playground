# Replay the standard partition pipeline from a simplify checkpoint.
F58_EVENT_INPUT ?=
F58_EVENT_TOP ?=
F58_EVENT_OUTPUT ?= $(REPO_ROOT)/ptmp/firrtl-ingest/F58/rounds/R00/census
F58_EVENT_CENSUS ?= 1
F58_EVENT_CANONICAL_ROOTS ?= 0
F58_EVENT_BASELINE ?=
F58_EFFECT_CENSUS ?= 0
F58_SEMANTIC_OWNERSHIP ?= 0
F58_VERIFY_EVENTS ?= 0
F58_VERIFY_EVENTS_DIAGNOSTIC_LIMIT ?= 2
F58_LEGACY_VERIFIER_REPORT ?= 0

.PHONY: f58_event_census f58_compare_event_census f58_effect_census_micros f58_verify_events_micros
f58_event_census: private GRHSIM_PARTITION_WORK = $(abspath $(F58_EVENT_OUTPUT))
f58_event_census: private f58_event_structure = $(if $(filter event-two-layer,$(GRHSIM_PARTITION_MODE)),,1)
f58_event_census:
	@test -n "$(F58_EVENT_INPUT)" && test -s "$(F58_EVENT_INPUT)" && test -n "$(F58_EVENT_TOP)" \
		|| { printf '%s\n' 'Set F58_EVENT_INPUT to a simplify checkpoint and F58_EVENT_TOP to its top.' >&2; exit 2; }
	@set -eu; out="$(abspath $(F58_EVENT_OUTPUT))"; \
		case "$(F58_EVENT_CENSUS)" in 0|1) ;; *) printf '%s\n' 'F58_EVENT_CENSUS must be 0 or 1.' >&2; exit 2 ;; esac; \
		case "$(F58_EFFECT_CENSUS)" in 0|1) ;; *) printf '%s\n' 'F58_EFFECT_CENSUS must be 0 or 1.' >&2; exit 2 ;; esac; \
		case "$(F58_SEMANTIC_OWNERSHIP)" in 0|1) ;; *) printf '%s\n' 'F58_SEMANTIC_OWNERSHIP must be 0 or 1.' >&2; exit 2 ;; esac; \
		case "$(F58_VERIFY_EVENTS)" in 0|1) ;; *) printf '%s\n' 'F58_VERIFY_EVENTS must be 0 or 1.' >&2; exit 2 ;; esac; \
		case "$(F58_LEGACY_VERIFIER_REPORT)" in 0|1) ;; *) printf '%s\n' 'F58_LEGACY_VERIFIER_REPORT must be 0 or 1.' >&2; exit 2 ;; esac; \
		case "$(F58_EVENT_CANONICAL_ROOTS):$(F58_EVENT_CENSUS)" in 0:0|0:1|1:1) ;; \
			*) printf '%s\n' 'F58_EVENT_CANONICAL_ROOTS must be 0 or 1 and requires F58_EVENT_CENSUS=1 when enabled.' >&2; exit 2 ;; esac; \
		mkdir -p "$$out/tmp"; \
		exec 9>"$$out/replay.lock"; flock -n 9; \
		printf 'pending\n' > "$$out/exit-status"; \
		if [[ "$(f58_event_structure)" == 1 ]]; then \
			mkdir -p "$$out/structure"; : > "$$out/structure/phases.tsv"; \
		fi; \
		command=(systemd-run --user --scope -p MemoryMax=96G -p MemorySwapMax=0 -p OOMPolicy=continue \
			bash "$(REPO_ROOT)/scripts/f56/grhsim-scope.sh" "$$out" env LC_ALL=C \
			$(if $(filter 1,$(F58_EVENT_CANONICAL_ROOTS) $(F58_EFFECT_CENSUS)),GRHSIM_TRACK_PROVENANCE=1) \
			$(if $(f58_event_structure),WOLVRIX_GRHSIM_STRUCTURE_PHASES="$$out/structure/phases.tsv") \
			$(GRHSIM_RUN_PARTITION) run \
			--input "$(abspath $(F58_EVENT_INPUT))" --top "$(F58_EVENT_TOP)" --output "$$out" \
			$(if $(f58_event_structure),--structure-output "$$out/structure") \
			$(if $(filter 1,$(F58_EVENT_CENSUS)),--event-census-output "$$out/event-census.json") \
			$(if $(filter 1,$(F58_EVENT_CANONICAL_ROOTS)),--event-census-canonical-roots) \
			$(if $(filter 1,$(F58_EFFECT_CENSUS)),--effect-census-output "$$out/effect-census.json") \
			$(if $(filter 1,$(F58_SEMANTIC_OWNERSHIP)),--semantic-ownership-output "$$out/semantic-ownership.tsv") \
			$(if $(filter 1,$(F58_LEGACY_VERIFIER_REPORT)),--legacy-verifier-report "$$out/legacy-verifier.json") \
			$(if $(filter 1,$(F58_VERIFY_EVENTS)),--verify-events \
				$(if $(strip $(F58_VERIFY_EVENTS_DIAGNOSTIC_LIMIT)),--verify-events-diagnostic-limit "$(F58_VERIFY_EVENTS_DIAGNOSTIC_LIMIT)"))); \
		ulimit -c 0; printf '%q ' "$${command[@]}" > "$$out/command.txt"; printf '\n' >> "$$out/command.txt"; \
		date -Is > "$$out/start.time"; \
		printf 'GRHSIM partition replay started. Log is %s/run.log\n' "$$out"; \
		status=0; "$${command[@]}" > "$$out/run.log" 2>&1 || status=$$?; \
		date -Is > "$$out/end.time"; printf '%s\n' "$$status" > "$$out/exit-status"; \
		if [[ "$$status" != 0 ]]; then tail -n 40 "$$out/run.log" >&2; exit "$$status"; fi

f58_effect_census_micros: private f58_micro_option := F58_EFFECT_CENSUS=1
f58_verify_events_micros: private f58_micro_option := F58_VERIFY_EVENTS=1
f58_effect_census_micros f58_verify_events_micros:
	@set -eu; out="$(abspath $(F58_EVENT_OUTPUT))"; mkdir -p "$$out"; status=0; \
		modules=$$(jq -er 'keys_unsorted | .[]' "$(F56_MICRO_MODULES)"); \
		for module in $$modules; do \
			source="$(abspath $(F56_MICRO_ROOT))/$$module"; \
			if [[ "$$(cat "$$source/extract.status")" != 0 ]]; then status=1; continue; fi; \
			top=$$(jq -er '.top' "$$source/manifest.json"); \
			input="$$source/grhsim/capture/simplify/simplify.json"; \
			$(MAKE) --no-print-directory f58_event_census F58_EVENT_INPUT="$$input" F58_EVENT_TOP="$$top" \
				F58_EVENT_OUTPUT="$$out/$$module" F58_EVENT_CENSUS=0 $(f58_micro_option) || status=1; \
		done; exit "$$status"

f58_compare_event_census:
	@test -n "$(F58_EVENT_BASELINE)" || { printf '%s\n' 'Set F58_EVENT_BASELINE to the census-disabled output directory.' >&2; exit 2; }
	@set -euo pipefail; out="$(abspath $(F58_EVENT_OUTPUT))"; base="$(abspath $(F58_EVENT_BASELINE))"; \
		test "$$out" != "$$base"; exec 8<"$$base/replay.lock" 9<>"$$out/replay.lock"; flock -sn 8; flock -n 9; \
		test "$$(cat "$$out/exit-status")" = 0; test "$$(cat "$$base/exit-status")" = 0; \
		case "$(F58_EVENT_CENSUS)" in \
			0) test ! -e "$$out/event-census.json" ;; \
			1) test -s "$$out/event-census.json" ;; \
			*) printf '%s\n' 'F58_EVENT_CENSUS must be 0 or 1.' >&2; exit 2 ;; \
		esac; test ! -e "$$base/event-census.json"; \
		case "$(F58_EFFECT_CENSUS)" in \
			0) test ! -e "$$out/effect-census.json" && test ! -e "$$out/effect-census.baseline.json" ;; \
			1) test -s "$$out/effect-census.json" && test -s "$$out/effect-census.baseline.json" ;; \
			*) exit 2 ;; \
		esac; test ! -e "$$base/effect-census.json"; \
		{ \
			printf 'file\tcomparison\tsha256\n'; status=0; \
			files=(partition.json model.json structure/structure.json structure/members.tsv structure/modules.tsv structure/phases.tsv); \
			for name in initial-singletons.tsv cross-values.tsv single-reader-operations.tsv; do \
				if [[ -e "$$out/structure/$$name" || -e "$$base/structure/$$name" ]]; then files+=("structure/$$name"); fi; \
			done; \
			for file in "$${files[@]}"; do \
				if cmp -s "$$out/$$file" "$$base/$$file"; then \
					sha=$$(sha256sum "$$out/$$file"); printf '%s\tidentical\t%s\n' "$$file" "$${sha%% *}"; \
				else \
					printf '%s\tdifferent or missing\t-\n' "$$file"; status=1; \
				fi; \
			done; \
			exit "$$status"; \
		} | tee "$$out/comparison.tsv"

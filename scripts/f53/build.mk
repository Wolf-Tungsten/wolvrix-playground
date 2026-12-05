# F53 trial builds, included by scripts/f53/Makefile.
JOBS ?= 12
FRAME_LINES ?= 4096
SHARED_COMPUTE_BYTES ?=
SHARED_PENDING_COMPUTE_BYTES ?=
SHARED_SCALAR_WRITERS ?=
VARIANT ?=
F53_REPLAY_INPUT := $(ARCHIVE)/F51/frontier-gen/checkpoints/activity-partition.json
F53_R18_PACKAGE := $(ARCHIVE)/F51/rounds/R18/build-wolvrix/python
EMITTER_PACKAGE ?= $(F53_R18_PACKAGE)
F53_LOCAL_EMITTER := $(ROUND_DIR)/emitter/python
F53_FLOW := $(ROUND_DIR)/candidate/$(VARIANT)
F53_BUILD_LOG := $(F53_FLOW)/logs
F53_TRIAL_ELF := $(F53_FLOW)/emu/grhsim-compile/emu
F53_REFERENCE := $(ARCHIVE)/F49/reference/complete
F53_F49_MAKE = $(MAKE) --no-print-directory -f "$(ROOT)/scripts/f49/Makefile" \
    F49_COMPLETE_BUILD="$(F53_FLOW)" F49_COMPLETE_LOG="$(F53_BUILD_LOG)" \
    F49_REFERENCE="$(F53_REFERENCE)" PYTHON="$(PYTHON)" JOBS="$(JOBS)"
F53_BUILD_LOCKS := flock "$(ARCHIVE)/F51/locks/build.lock" flock "$(ARCHIVE)/F51/locks/bigmem.lock"
F53_BUILD_TARGETS := emitter replay control-compare compile qualify semantics

.PHONY: $(F53_BUILD_TARGETS) $(addprefix _f53-,$(F53_BUILD_TARGETS)) build-check _f53-variant
$(F53_BUILD_TARGETS):
	+$(CLOCK) run --round-dir "$(ROUND_DIR)" --phase $@ -- $(F53_BUILD_LOCKS) $(RECURSE) _f53-$@

_f53-variant:
	@[[ "$(VARIANT)" =~ ^[a-zA-Z0-9][a-zA-Z0-9_.-]*$$ ]] || { echo 'Set VARIANT to a trial name' >&2; exit 2; }

_f53-emitter:
	@mkdir -p "$(F53_LOCAL_EMITTER)" "$(ROUND_DIR)/tmp"
	+@env TMPDIR="$(ROUND_DIR)/tmp" CMAKE_BUILD_PARALLEL_LEVEL="$(JOBS)" \
	    $(MAKE) --no-print-directory -C "$(ROOT)" build WOLVRIX_BUILD_TARGETS=wolvrix_python
	@cp -a "$(ROOT)/wolvrix/build/python/wolvrix" "$(F53_LOCAL_EMITTER)/"
	@cp "$(ROOT)/wolvrix/build/libwolvrix-lib.so" "$(F53_LOCAL_EMITTER)/wolvrix/"
	@sha256sum "$(F53_LOCAL_EMITTER)/wolvrix/"{_wolvrix.so,libwolvrix-lib.so} > "$(ROUND_DIR)/emitter.sha256"

build-check:
	@test -s "$(F53_REPLAY_INPUT)" && test -s "$(F51_FRONTIER)/model/generation-identity.json"
	@test -s "$(F53_REFERENCE)/coremark-50k.json" && test -x "$(PYTHON)"
	@test -s "$(EMITTER_PACKAGE)/wolvrix/_wolvrix.so"
	@test -f "$(ARCHIVE)/F51/locks/build.lock" && test -f "$(ARCHIVE)/F51/locks/bigmem.lock"
	@for program in clang-22 jq flock; do command -v "$$program" >/dev/null || exit; done
	@env PYTHONPATH="$(EMITTER_PACKAGE)" "$(PYTHON)" -S "$(ROOT)/scripts/f51/r17_replay.py" --help >/dev/null

_f53-replay: _f53-variant build-check
	@[[ "$(FRAME_LINES)" =~ ^([89]|[1-9][0-9]+)$$ ]] || { echo 'FRAME_LINES must be at least 8' >&2; exit 2; }
	@test ! -e "$(F53_FLOW)" || { echo 'Choose a fresh VARIANT for replay' >&2; exit 2; }
	@mkdir -p "$(F53_BUILD_LOG)" "$(F53_FLOW)/tmp"
	@printf '%s\n' "$(ROUND)" > "$(F53_FLOW)/round-id"
	@printf '%s\n' "$(FRAME_LINES)" > "$(F53_BUILD_LOG)/frame-lines.txt"
	@printf '%s\n' "$(SHARED_COMPUTE_BYTES)" > "$(F53_BUILD_LOG)/shared-compute-bytes.txt"
	@printf '%s\n' "$(SHARED_PENDING_COMPUTE_BYTES)" > "$(F53_BUILD_LOG)/shared-pending-compute-bytes.txt"
	@printf '%s\n' "$(SHARED_SCALAR_WRITERS)" > "$(F53_BUILD_LOG)/shared-scalar-writers.txt"
	@env -u WOLVRIX_GRHSIM_EMIT_PREFETCH -u WOLVRIX_GRHSIM_COMPUTE_PROFILE \
	    -u WOLVRIX_GRHSIM_EMIT_SCHEDULE_COUNTS -u WOLVRIX_GRHSIM_SCHEDULE_PREFIX \
	    TMPDIR="$(F53_FLOW)/tmp" PYTHONPATH="$(EMITTER_PACKAGE)" \
	    WOLVRIX_GRHSIM_PERF=0 WOLVRIX_GRHSIM_SN_TIMING=0 WOLVRIX_GRHSIM_WAVEFORM=0 \
	    WOLVRIX_GRHSIM_ELIDE_REDUNDANT_MASKS=1 WOLVRIX_GRHSIM_STANDALONE_SUPERNODE_MAX_LINES="$(FRAME_LINES)" \
	    WOLVRIX_GRHSIM_SHARED_COMPUTE_BYTES="$(SHARED_COMPUTE_BYTES)" \
	    WOLVRIX_GRHSIM_SHARED_PENDING_COMPUTE_BYTES="$(SHARED_PENDING_COMPUTE_BYTES)" \
	    WOLVRIX_GRHSIM_SHARED_SCALAR_WRITERS="$(SHARED_SCALAR_WRITERS)" \
	    /usr/bin/time -v -o "$(F53_BUILD_LOG)/generation.time" "$(PYTHON)" -S "$(ROOT)/scripts/f51/r17_replay.py" \
	    --model "$(F53_REPLAY_INPUT)" --flow "$(F53_FLOW)" --no-inspection-artifacts \
	    --max-tu-bytes 16777216 --max-output-file-bytes 34359738368 > "$(F53_BUILD_LOG)/generation.log" 2>&1
	@cmp "$(F53_FLOW)/xiangshan_grhsim.json" "$(F51_FRONTIER)/xiangshan_grhsim.json"
	@set -eu; \
	    reference="$(F51_FRONTIER)/model/generation-identity.json"; \
	    generated="$(F53_FLOW)/model/generation-identity.json"; \
	    checkpoint=$$(jq -er '.inputs.checkpoint.sha256' "$$reference"); \
	    extension=$$(realpath "$(EMITTER_PACKAGE)/wolvrix/_wolvrix.so"); \
	    jq -e --arg checkpoint "$$checkpoint" \
	        --arg extension "$$extension" \
	        '.inputs.checkpoint.sha256 == $$checkpoint and .emit.model == "event" and any(.loaded_libraries[]; .path == $$extension)' \
	        "$$generated" >/dev/null; \
	    if [[ "$(EMITTER_PACKAGE)" == "$(F53_R18_PACKAGE)" ]]; then \
	        jq -s -e 'map([.loaded_libraries[].sha256] | sort) | .[0] == .[1]' \
	            "$$reference" "$$generated" >/dev/null; \
	    fi; \
	    sha256sum "$$generated" > "$(F53_BUILD_LOG)/replay.sha256"
	@if [[ -n "$(SHARED_COMPUTE_BYTES)" ]]; then \
	    jq -e '.shared_compute_bytes > 0' "$(F53_FLOW)/model/manifest.json" >/dev/null; \
	fi
	@if [[ -n "$(SHARED_PENDING_COMPUTE_BYTES)" ]]; then \
	    jq -e '.shared_pending_compute_bytes > 0' "$(F53_FLOW)/model/manifest.json" >/dev/null; \
	fi
	@if [[ -n "$(SHARED_SCALAR_WRITERS)" ]]; then \
	    jq -e '(.shared_scalar_writer_runs // 0) > 0' "$(F53_FLOW)/model/manifest.json" >/dev/null; \
	fi

F53_SEMANTICS_MAKE = $(MAKE) --no-print-directory -f "$(ROOT)/scripts/f50/semantics.mk" \
    WORK="$(ROUND_DIR)/semantics" PYTHON="$(PYTHON) -S" PYTHON_PACKAGE="$(EMITTER_PACKAGE)"

_f53-semantics: build-check
	+env WOLVRIX_GRHSIM_SHARED_COMPUTE_BYTES= WOLVRIX_GRHSIM_SHARED_PENDING_COMPUTE_BYTES= WOLVRIX_GRHSIM_SHARED_SCALAR_WRITERS= \
	    $(F53_SEMANTICS_MAKE) run RUN=direct
	+env WOLVRIX_GRHSIM_SHARED_COMPUTE_BYTES=all \
	    WOLVRIX_GRHSIM_SHARED_PENDING_COMPUTE_BYTES="$(if $(SHARED_PENDING_COMPUTE_BYTES),all)" \
	    WOLVRIX_GRHSIM_SHARED_SCALAR_WRITERS="$(if $(SHARED_SCALAR_WRITERS),all)" \
	    $(F53_SEMANTICS_MAKE) compare RUN=shared REFERENCE=direct

_f53-control-compare: _f53-variant
	@sha256sum -c "$(F53_BUILD_LOG)/replay.sha256"
	@"$(PYTHON)" "$(ROOT)/scripts/f49/models.py" compare-sources "$(F51_FRONTIER)/model" "$(F53_FLOW)/model" \
	    "$(F53_BUILD_LOG)/control-sources.json"
	@jq -e '.identical' "$(F53_BUILD_LOG)/control-sources.json"

_f53-compile: _f53-variant
	@sha256sum -c "$(F53_BUILD_LOG)/replay.sha256"
	@test ! -e "$(F53_FLOW)/qualification.json"
	+@$(F53_F49_MAKE) complete-compile > "$(F53_BUILD_LOG)/compile.log" 2>&1

_f53-qualify: _f53-variant
	@sha256sum -c "$(F53_BUILD_LOG)/replay.sha256" "$(F53_BUILD_LOG)/binary.sha256"
	@test ! -e "$(F53_FLOW)/qualification.json"
	+@$(F53_F49_MAKE) -j1 complete-verify > "$(F53_BUILD_LOG)/qualification.log" 2>&1
	@sha256sum -c "$(F53_BUILD_LOG)/binary.sha256"
	@set -eu; \
	    comparison="$(F53_BUILD_LOG)/correctness-comparison.json"; \
	    jq -e '.correctness_ok and .difftest' "$$comparison" >/dev/null; \
	    checkpoint=$$(sha256sum "$(F53_FLOW)/xiangshan_grhsim.json"); \
	    emulator=$$(sha256sum "$(F53_TRIAL_ELF)"); \
	    correctness=$$(sha256sum "$$comparison"); \
	    jq -n --arg checkpoint "$${checkpoint%% *}" --arg emulator "$${emulator%% *}" \
	        --arg comparison "$$comparison" --arg correctness "$${correctness%% *}" \
	        '{kind: "candidate", sha256: {checkpoint: $$checkpoint, emulator: $$emulator, correctness: $$correctness}, correctness: $$comparison}' \
	        > "$(F53_FLOW)/qualification.pending"; \
	    mv "$(F53_FLOW)/qualification.pending" "$(F53_FLOW)/qualification.json"

# Supplemental R18-style frame attribution for an already linked F53 trial.
F53_R18_REPORT := $(ARCHIVE)/F51/rounds/R18/codex/r18-frame4096-static
F53_R18_TIMES := $(ARCHIVE)/F51/rounds/R18/build/r18-frame4096
F53_R18_SUMMARY := $(ARCHIVE)/F51/rounds/R18/codex/static-summary.py
F53_R18_ANALYSIS := $(ARCHIVE)/F51/rounds/R18-aborted/codex
F53_FRAME_DIR := $(F53_FLOW)/frame-stats

.PHONY: frame-stats _f53-frame-stats
frame-stats:
	+$(CLOCK) run --round-dir "$(ROUND_DIR)" --phase frame-stats -- $(F53_BUILD_LOCKS) $(RECURSE) _f53-frame-stats

_f53-frame-stats: _f53-variant
	@sha256sum -c "$(F53_BUILD_LOG)/binary.sha256"
	@mkdir -p "$(F53_FRAME_DIR)"
	@"$(PYTHON)" "$(F53_R18_SUMMARY)" --reuse "$(F53_R18_ANALYSIS)" \
	    --candidate "$(F53_FLOW)" --output "$(F53_FRAME_DIR)" --frames-only
	@"$(PYTHON)" "$(F53_R18_ANALYSIS)/graph-layout.py" "$(F53_FLOW)/model/grhsim_SimTop.hpp" \
	    "$(F53_FRAME_DIR)/layout.tsv" > "$(F53_FRAME_DIR)/layout.json"
	@"$(PYTHON)" "$(F53_R18_ANALYSIS)/linked-reasons.py" --side complete --elf "$(F53_TRIAL_ELF)" \
	    --model "$(F53_FLOW)/model" --layout "$(F53_FRAME_DIR)/layout.tsv" --output "$(F53_FRAME_DIR)/linked.json"
	@sha256sum -c "$(F53_BUILD_LOG)/binary.sha256"
	@"$(PYTHON)" "$(F53_SCRIPTS)/frame_stats.py" --r18 "$(F53_R18_REPORT)" --r18-times "$(F53_R18_TIMES)" \
	    --trial "$(F53_FRAME_DIR)" --trial-times "$(F53_BUILD_LOG)" --static "$(ROUND_DIR)/static.json"

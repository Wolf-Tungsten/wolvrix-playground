SHELL := /bin/bash
.DEFAULT_GOAL := stage-replay

REPLAY_ROOT := $(abspath $(dir $(lastword $(MAKEFILE_LIST)))/../..)
REPLAY_F51 := $(REPLAY_ROOT)/ptmp/firrtl-ingest/F51
FRONTIER ?= $(REPLAY_F51)/frontier-gen
FRONTIER_PACKAGE ?= $(REPLAY_ROOT)/wolvrix/build/python
REPLAY_CACHE ?= $(REPLAY_F51)/rounds/G01/prep/reference-cache
PYTHON ?= $(REPLAY_ROOT)/.venv/bin/python3

REPLAY_DRIVER := PYTHONDONTWRITEBYTECODE=1 "$(PYTHON)" -S "$(REPLAY_ROOT)/scripts/f51/gen_prep_replay_compare.py"
REPLAY_ARGS := --frontier-dir "$(FRONTIER)" --frontier-package "$(FRONTIER_PACKAGE)" \
    --python "$(PYTHON)" --lock "$(REPLAY_F51)/locks/bigmem.lock" --cache-dir "$(REPLAY_CACHE)"

.PHONY: stage-replay ingest-replay emit-replay gen-bisect
stage-replay ingest-replay emit-replay:
	@test -n "$(PACKAGE)" && test -n "$(OUT)" || { echo 'Set PACKAGE and OUT' >&2; exit 2; }
	@$(REPLAY_DRIVER) $@ $(REPLAY_ARGS) --stage "$(STAGE)" --package "$(PACKAGE)" --out "$(OUT)"

gen-bisect:
	@[[ "$(ROUND)" =~ ^G[0-9]{2,}$$ && "$(VARIANT)" =~ ^[[:alnum:]][[:alnum:]_.-]*$$ ]] || \
	    { echo 'Set ROUND (e.g. G01) and VARIANT (e.g. candidate)' >&2; exit 2; }
	@$(REPLAY_DRIVER) $@ $(REPLAY_ARGS) --candidate-dir "$(REPLAY_F51)/rounds/$(ROUND)/gen$(if $(and $(filter G00,$(ROUND)),$(filter baseline,$(VARIANT))),,/$(VARIANT))"

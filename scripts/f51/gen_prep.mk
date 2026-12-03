SHELL := /bin/bash
PREP_ROOT := $(abspath $(dir $(lastword $(MAKEFILE_LIST)))/../..)
PREP_F51 := $(PREP_ROOT)/ptmp/firrtl-ingest/F51
PREP_DIR := $(PREP_F51)/rounds/G01/prep
PREP_FRONTIER := $(PREP_F51)/frontier-gen
PREP_BASELINE := $(PREP_F51)/rounds/G00/gen
# The physical ingest scratch directory must match the depth of G00's.
PREP_GEN ?= $(PREP_F51)/rounds/G01/prep/generation
PACKAGE ?= $(PREP_ROOT)/wolvrix/build/python
PYTHON ?= $(PREP_ROOT)/.venv/bin/python3
PREP_SCRIPT := $(PREP_ROOT)/scripts/f51/gen_prep_frontier.py
PREP_ENV := PYTHONDONTWRITEBYTECODE=1
PREP_DRIVER := $(PREP_ENV) "$(PYTHON)" -S "$(PREP_SCRIPT)"

.PHONY: frontier-gen frontier-publish frontier-verify candidate-checkpoint-gen
frontier-gen:
	+@$(PREP_DRIVER) generate --base "$(PREP_BASELINE)" --out "$(PREP_GEN)" \
	    --package "$(PACKAGE)" --python "$(PYTHON)" --make "$(MAKE_COMMAND)" \
	    --lock "$(PREP_F51)/locks/bigmem.lock"

candidate-checkpoint-gen:
	@[[ "$(ROUND)" =~ ^G[0-9]{2,}$$ && "$(VARIANT)" =~ ^[[:alnum:]][[:alnum:]_.-]*$$ ]] || \
	    { echo 'Set ROUND (e.g. G01) and VARIANT (e.g. candidate)' >&2; exit 2; }
	@test "$(ROUND)/$(VARIANT)" != G00/baseline || \
	    { echo 'Use a new candidate ROUND/VARIANT' >&2; exit 2; }
	+@$(PREP_DRIVER) generate --base "$(PREP_BASELINE)" \
	    --out "$(PREP_F51)/rounds/$(ROUND)/gen/$(VARIANT)" --package "$(PACKAGE)" \
	    --python "$(PYTHON)" --make "$(MAKE_COMMAND)" --lock "$(PREP_F51)/locks/bigmem.lock" \
	    --scratch "$(PREP_F51)/rounds/$(ROUND)/gen/.scratch"

frontier-publish:
	@$(PREP_DRIVER) publish --base "$(PREP_BASELINE)" --out "$(PREP_GEN)" --frontier "$(PREP_FRONTIER)"

frontier-verify:
	@$(PREP_DRIVER) verify --base "$(PREP_BASELINE)" --out "$(PREP_GEN)" \
	    --report "$(PREP_DIR)/codex/frontier-verdict.json"

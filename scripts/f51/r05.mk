F51_SCRIPTS := $(abspath $(dir $(lastword $(MAKEFILE_LIST))))
ROOT := $(abspath $(F51_SCRIPTS)/../..)
F51_WORK ?= $(ROOT)/ptmp/firrtl-ingest/F51
PYTHON ?= $(ROOT)/.venv/bin/python
JOBS ?= 12

export PYTHONDONTWRITEBYTECODE := 1
export F51_ROUND := $(ROUND)
export F51_VARIANT := $(VARIANT)
export F51_EMU_OPTIMIZE := $(EMU_OPTIMIZE)

.PHONY: candidate
candidate:
	@PYTHONPATH="$(ROOT)/scripts:$(ROOT)/scripts/f49:$(ROOT)/scripts/f47" \
	    "$(PYTHON)" "$(F51_SCRIPTS)/r05_build.py" --work "$(F51_WORK)" \
	    --make "$(MAKE_COMMAND)" --python "$(PYTHON)" --jobs "$(JOBS)"

SHELL := /bin/bash
F51_SCRIPTS := $(abspath $(dir $(lastword $(MAKEFILE_LIST))))
ROOT := $(abspath $(F51_SCRIPTS)/../..)
F51_WORK ?= $(ROOT)/ptmp/firrtl-ingest/F51
PYTHON ?= $(ROOT)/.venv/bin/python
JOBS ?= 12

.DEFAULT_GOAL := check
include $(F51_SCRIPTS)/gate.mk

# The standalone measurement makefile imports the F49 gate and its goal names.
ifeq ($(filter $(F51_GATE_GOALS),$(or $(MAKECMDGOALS),$(.DEFAULT_GOAL))),)
-include $(F51_SCRIPTS)/measure.mk
endif

SHELL := /bin/bash
ROOT := $(abspath $(dir $(lastword $(MAKEFILE_LIST)))/../..)
F51 := $(ROOT)/ptmp/firrtl-ingest/F51
OUT ?= $(F51)/rounds/R17
CHECKPOINTS ?= $(F51)/frontier-gen/checkpoints
MODEL ?= $(F51)/frontier/complete
PYTHON ?= $(ROOT)/.venv/bin/python3

.PHONY: r17-graph r17-bit-provenance r17-frontier-graph
r17-graph r17-bit-provenance r17-frontier-graph:
	PYTHONDONTWRITEBYTECODE=1 "$(PYTHON)" "$(ROOT)/scripts/f51/measure_r17_graph.py" \
	    --checkpoints "$(CHECKPOINTS)" --model "$(MODEL)" --out "$(OUT)" \
	    $(if $(filter-out r17-graph,$@),--only $(patsubst r17-%,%,$@))

ROOT := $(abspath $(dir $(lastword $(MAKEFILE_LIST)))/../../..)
ROUND := $(ROOT)/ptmp/firrtl-ingest/F54/rounds/R28
PYTHON ?= $(ROOT)/.venv/bin/python

.PHONY: r28-population r28-attribution
r28-population:
	cd "$(ROOT)" && PYTHONDONTWRITEBYTECODE=1 /usr/bin/time -v -o "$(ROUND)/population.time" "$(PYTHON)" "$(ROUND)/new_population.py" > "$(ROUND)/population.json"

r28-attribution:
	cd "$(ROOT)" && PYTHONDONTWRITEBYTECODE=1 OPENBLAS_NUM_THREADS=1 /usr/bin/time -v -o "$(ROUND)/attribution.time" "$(PYTHON)" "$(ROUND)/new_attribution.py" > "$(ROUND)/new-attribution.json"

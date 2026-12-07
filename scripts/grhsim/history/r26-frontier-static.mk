SHELL := /bin/bash
.SHELLFLAGS := -eu -o pipefail -c

ROOT := $(abspath $(dir $(lastword $(MAKEFILE_LIST)))/../../..)
ARCHIVE := $(ROOT)/ptmp/firrtl-ingest
ROUND := $(ARCHIVE)/F54/rounds/R26
FRONTIER := $(ARCHIVE)/F53/rounds/R10/candidate/pending-dispatch-5k
FRONTIER_ELF := $(FRONTIER)/emu/grhsim-compile/emu
PYTHON ?= $(ROOT)/.venv/bin/python
export LC_ALL := C
export PYTHONDONTWRITEBYTECODE := 1
export TMPDIR := $(ROUND)

.PHONY: frontier-static
frontier-static:
	@readelf -WSl "$(FRONTIER_ELF)" > "$(ROUND)/frontier-elf.txt"
	@nm -SC --defined-only "$(FRONTIER_ELF)" > "$(ROUND)/frontier-symbols.txt"
	@objdump -dC --disassemble='GrhSIMDiffTestSim::GrhSIMDiffTestSim()' "$(FRONTIER_ELF)" > "$(ROUND)/frontier-constructor.asm"
	@for sn in 23593 23594 23595; do \
	    objdump -dC -M intel --disassemble="GrhSIM_SimTop::sn_$${sn}(bool*)" "$(FRONTIER_ELF)"; \
	done > "$(ROUND)/frontier-hot-nodes.asm"
	@taskset -c 3 prlimit --as=17179869184 -- "$(PYTHON)" "$(ROUND)/frontier-static.py" > "$(ROUND)/frontier-static.json"

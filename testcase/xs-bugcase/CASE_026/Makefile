CASE_DIR := $(abspath $(dir $(lastword $(MAKEFILE_LIST))))
ROOT := $(abspath $(CASE_DIR)/../../..)
OUT := $(ROOT)/ptmp/xs-bugcase/CASE_026
REF_DIR := $(OUT)/ref
VERILATOR ?= verilator
RTL := $(CASE_DIR)/rtl/AheadBtbTargetCorrect.sv
TB := $(CASE_DIR)/tb.v
REF_LIB := $(REF_DIR)/VRef__ALL.a

export CCACHE_DIR := $(OUT)/ccache

.PHONY: build verify-extraction
build: $(REF_LIB)

verify-extraction: | $(OUT)
	sed -n '/^  wire        t1_positionEqualMask_0 =/,/^  wire        _GEN_21 =/{ /^  wire        _GEN_21 =/!p; }' \
		$(ROOT)/ptmp/xs/rtl/rtl/AheadBtb.sv > $(OUT)/original-cone.sv
	sed -n '/^  wire        t1_positionEqualMask_0 =/,/^  wire        _GEN_23 =/{ /^  wire        _GEN_23 =/!p; }' \
		$(RTL) > $(OUT)/extracted-cone.sv
	test -s $(OUT)/original-cone.sv
	diff -u $(OUT)/original-cone.sv $(OUT)/extracted-cone.sv

$(OUT):
	mkdir -p $(OUT) $(CCACHE_DIR)

$(REF_LIB): $(RTL) $(TB) | $(OUT)
	mkdir -p $(REF_DIR)
	$(VERILATOR) --build -j 2 --cc --no-timing --threads 1 -Wall -Wno-fatal -Wno-DECLFILENAME \
		-Wno-UNUSEDSIGNAL $(RTL) $(TB) --top-module xs_bugcase_tb --prefix VRef -Mdir $(REF_DIR)

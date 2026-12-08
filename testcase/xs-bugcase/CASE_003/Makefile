ROOT := $(abspath ../../..)

CASE_ID := 003
CASE_TAG := CASE_$(CASE_ID)

DUT_TOP := VSegmentUnit
TB_TOP := xs_bugcase_tb

CASE_DIR := $(CURDIR)
FILELIST := $(CASE_DIR)/filelist.f
TB_V := $(CASE_DIR)/tb.v
TB_CPP := $(CASE_DIR)/tb.cpp

OUT_DIR_BASE := $(ROOT)/build/xs_bugcase/$(CASE_TAG)
REF_DIR := $(OUT_DIR_BASE)/ref
WOLF_DIR := $(OUT_DIR_BASE)/wolf

export CCACHE_DIR := $(OUT_DIR_BASE)/ccache

PYTHON ?= python3
WOLVRIX_PY ?= $(PYTHON)
WOLVRIX_XS_SCRIPT := $(ROOT)/scripts/wolvrix_xs_emit.py
WOLF_SV := $(WOLF_DIR)/wolf_emit.sv
WOLF_JSON := $(WOLF_DIR)/grh.json
WOLF_READ_ARGS := $(WOLF_DIR)/wolvrix_read_args.txt
WOLF_LOG ?= info

VERILATOR ?= $(or $(shell echo $$VERILATOR),verilator)
VERILATOR_COVERAGE ?= verilator_coverage
VERILATOR_ROOT := $(or $(shell echo $$VERILATOR_ROOT),$(shell $(VERILATOR) -V 2>/dev/null | awk -F'= *' '/VERILATOR_ROOT/ {gsub(/^ +| +$$/, "", $$2); value=$$2} END {print value}'))
VERILATOR_COV_SRC = $(if $(filter 1,$(COVERAGE)),$(VERILATOR_ROOT)/include/verilated_cov.cpp,)

COVERAGE ?= 1
COV_MIN ?= 90
COV_DATA := $(OUT_DIR_BASE)/coverage.dat
COV_INFO := $(OUT_DIR_BASE)/coverage.info
COV_CHECK := $(CASE_DIR)/coverage_check.py

BASE_FLAGS := --no-timing -Wall -Wno-fatal -Wno-DECLFILENAME -Wno-UNUSEDSIGNAL \
	-Wno-UNDRIVEN -Wno-SYNCASYNCNET -Wno-PINCONNECTEMPTY -Wno-ASSIGNDLY -Wno-MULTIDRIVEN
REF_FLAGS := $(BASE_FLAGS) $(if $(filter 1,$(COVERAGE)),--coverage,)
REF_PREFIX := VRef
WOLF_PREFIX := VWolf
REF_LIB := $(REF_DIR)/$(REF_PREFIX)__ALL.a
WOLF_LIB := $(WOLF_DIR)/$(WOLF_PREFIX)__ALL.a

SV_BIN := $(OUT_DIR_BASE)/sim_$(CASE_TAG)

CXX ?= g++
CXXFLAGS ?= -O2 -std=c++17 -Wall
SAN ?= 0
SAN_FLAGS :=
ifeq ($(SAN),1)
SAN_FLAGS := -fsanitize=address -fno-omit-frame-pointer -g
endif
CXXFLAGS += $(SAN_FLAGS)
LDLIBS ?= -pthread
LDLIBS += $(SAN_FLAGS)

.PHONY: run build_ref build_wolf clean install_wolvrix

install_wolvrix:
	@$(MAKE) -C $(ROOT) py_install PYTHON="$(WOLVRIX_PY)"

build_ref: $(REF_LIB)

run: $(SV_BIN)
	@if ! command -v $(VERILATOR_COVERAGE) >/dev/null 2>&1; then \
		echo "[$(CASE_TAG)] verilator_coverage not found in PATH"; exit 1; \
	fi
	@echo "[RUN] ./$(SV_BIN)"
	@rm -f $(COV_DATA) $(COV_INFO)
	@cd $(OUT_DIR_BASE) && VERILATOR_COV_FILE=$(COV_DATA) ./$(notdir $(SV_BIN))
	@$(VERILATOR_COVERAGE) --write-info $(COV_INFO) $(COV_DATA)
	@python3 $(COV_CHECK) $(COV_INFO) $(COV_MIN)

build_wolf: $(WOLF_LIB)

$(WOLF_SV): $(FILELIST)
	@mkdir -p $(WOLF_DIR)
	@printf "" > $(WOLF_READ_ARGS)
	@$(WOLVRIX_PY) $(WOLVRIX_XS_SCRIPT) $(FILELIST) $(DUT_TOP) $(WOLF_SV) $(WOLF_JSON) $(WOLF_READ_ARGS) $(WOLF_LOG)

$(REF_LIB): $(TB_V) $(FILELIST)
	@if ! command -v $(VERILATOR) >/dev/null 2>&1; then \
		echo "[$(CASE_TAG)] verilator not found in PATH"; \
		exit 1; \
	fi
	@mkdir -p $(REF_DIR)
	@ln -sf $(CASE_DIR)/rtl $(REF_DIR)/rtl
	@$(VERILATOR) $(REF_FLAGS) --build --cc $(TB_V) -f $(FILELIST) \
		--top-module $(TB_TOP) --prefix $(REF_PREFIX) -Mdir $(REF_DIR) -CFLAGS "$(CXXFLAGS)"

$(WOLF_LIB): $(TB_V) $(WOLF_SV)
	@mkdir -p $(WOLF_DIR)
	@$(VERILATOR) $(BASE_FLAGS) --build --cc $(TB_V) $(WOLF_SV) \
		--top-module $(TB_TOP) --prefix $(WOLF_PREFIX) -Mdir $(WOLF_DIR) -CFLAGS "$(CXXFLAGS)"

$(SV_BIN): $(REF_LIB) $(WOLF_LIB) $(TB_CPP)
	@$(CXX) $(CXXFLAGS) -I$(REF_DIR) -I$(WOLF_DIR) \
		-I$(VERILATOR_ROOT)/include -I$(VERILATOR_ROOT)/include/vltstd \
		$(TB_CPP) $(REF_LIB) $(WOLF_LIB) \
		$(VERILATOR_ROOT)/include/verilated.cpp \
		$(VERILATOR_ROOT)/include/verilated_threads.cpp \
		$(VERILATOR_COV_SRC) \
		-o $(SV_BIN) $(LDLIBS)

clean:
	@rm -rf $(OUT_DIR_BASE)

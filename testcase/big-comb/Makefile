SHELL := /bin/bash

PYTHON ?= python3
CXX = clang++
MILL ?= mill
GSIM_BIN ?= ../../reference/gsim/build/gsim/gsim
CACHE_DIR ?= ../../ptmp/big-comb/.sandbox-cache
MILL_ENV := COURSIER_CACHE=$(abspath $(CACHE_DIR)/coursier) XDG_CACHE_HOME=$(abspath $(CACHE_DIR)/xdg) IVY_HOME=$(abspath $(CACHE_DIR)/ivy2) MILL_COURSIER_CACHE=$(abspath $(CACHE_DIR)/mill-coursier)

TOP := BigComb
BUILD_DIR ?= ../../ptmp/big-comb
CHISEL_FIR_DIR := $(BUILD_DIR)/chisel-fir
CHISEL_SV_DIR := $(BUILD_DIR)/chisel-sv
GSIM_DIR := $(BUILD_DIR)/gsim
GSIM_MODEL_DIR := $(GSIM_DIR)/model

CHISEL_SRC := src/main/scala/$(TOP).scala
FIR := $(CHISEL_FIR_DIR)/$(TOP).fir
SV := $(CHISEL_SV_DIR)/$(TOP).sv
GSIM_GRAPH_STATS := $(GSIM_MODEL_DIR)/$(TOP)_0Final_Stats.json
GSIM_BUILD_STAMP := $(GSIM_DIR)/obj/.stamp

GSIM_FLAGS ?= --supernode-max-size=8 --cpp-max-size-KB=512
GSIM_CXXFLAGS ?= -O3 -std=c++17 -fbracket-depth=2048 -Wno-parentheses-equality -I$(abspath $(GSIM_MODEL_DIR))

.PHONY: all generate chisel-fir chisel-sv gsim clean

all: gsim

generate: $(FIR) $(SV)

$(FIR): $(CHISEL_SRC) build.mill
	@mkdir -p $(CHISEL_FIR_DIR)
	@mkdir -p $(CACHE_DIR)/coursier $(CACHE_DIR)/xdg $(CACHE_DIR)/ivy2 $(CACHE_DIR)/mill-coursier
	$(MILL_ENV) $(MILL) --no-daemon bigcomb.runMain bigcomb.BigCombMain --target chirrtl --target-dir $(CHISEL_FIR_DIR)
	test -f $@

$(SV): $(CHISEL_SRC) build.mill
	@mkdir -p $(CHISEL_SV_DIR)
	@mkdir -p $(CACHE_DIR)/coursier $(CACHE_DIR)/xdg $(CACHE_DIR)/ivy2 $(CACHE_DIR)/mill-coursier
	$(MILL_ENV) $(MILL) --no-daemon bigcomb.runMain bigcomb.BigCombMain --target systemverilog --target-dir $(CHISEL_SV_DIR) --split-verilog
	test -f $@

chisel-fir: $(FIR)

chisel-sv: $(SV)

$(GSIM_MODEL_DIR)/$(TOP)0.cpp $(GSIM_GRAPH_STATS) &: $(FIR) $(GSIM_BIN)
	@mkdir -p $(GSIM_MODEL_DIR)
	set -o pipefail; $(GSIM_BIN) $(GSIM_FLAGS) --dump-stats-json --dump-stages=Final --dir $(GSIM_MODEL_DIR) $(FIR) | tee $(GSIM_DIR)/gsim.log
	test -f $(GSIM_MODEL_DIR)/$(TOP)0.cpp
	test -f $(GSIM_GRAPH_STATS)

$(GSIM_BUILD_STAMP): $(GSIM_MODEL_DIR)/$(TOP)0.cpp
	@mkdir -p $(GSIM_DIR)/obj
	@for src in $(GSIM_MODEL_DIR)/*.cpp; do \
		obj="$(GSIM_DIR)/obj/$$(basename "$${src%.cpp}").o"; \
		echo "+ CXX $$src"; \
		$(CXX) $(GSIM_CXXFLAGS) -c "$$src" -o "$$obj" || exit $$?; \
	done
	@touch $@

gsim: $(GSIM_BUILD_STAMP)

clean:
	rm -rf $(BUILD_DIR) out

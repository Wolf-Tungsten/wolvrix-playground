SHELL := /bin/bash
R05_SAMPLE_SCRIPTS := $(abspath $(dir $(lastword $(MAKEFILE_LIST))))
ROOT := $(abspath $(R05_SAMPLE_SCRIPTS)/../..)
F51_WORK ?= $(ROOT)/ptmp/firrtl-ingest/F51
MODEL ?= $(F51_WORK)/frontier/complete/model
OUT ?= $(F51_WORK)/rounds/R05/codex/sample
CLANG_BIN ?= $(dir $(shell command -v clang-22))
HEADER := grhsim_SimTop.hpp
# Spread the sample across compute batches and include startup and state dump code.
UNITS := 0 1 4 25 50 75 100 120 150 175 200 225 250 275 300 320 325 335 340 350
SOURCES := $(addsuffix .cpp,$(addprefix grhsim_SimTop_tu,$(UNITS)))
OBJECTS := $(SOURCES:.cpp=.o)
COMMON := -std=c++20 -O3 -march=native -fno-strict-aliasing
DEFINES := -DWOLVRIX_GRHSIM_PERF=0 -DWOLVRIX_GRHSIM_SN_TIMING=0
CONFIGS := o3 o2 os oz o3-noslp o2-noslp os-native o2-v128 o2-noinline o2-alignfunc o2-alignloop
o2_FLAGS := -O2
os_FLAGS := -Os
oz_FLAGS := -Oz
NO_VECTOR := -fno-unroll-loops -fno-vectorize -fno-slp-vectorize
o3-noslp_FLAGS := -O3 $(NO_VECTOR)
o2-noslp_FLAGS := -O2 $(NO_VECTOR)
os-native_FLAGS := -Os -march=native
o2-v128_FLAGS := -O2 -mprefer-vector-width=128
o2-noinline_FLAGS := -O2 -fno-inline-functions
o2-alignfunc_FLAGS := -O2 -falign-functions=1
o2-alignloop_FLAGS := -O2 -falign-loops=1

.DEFAULT_GOAL := sample
.PHONY: sample $(CONFIGS)
sample: $(CONFIGS)
	@{ printf 'config\ttext_bytes\tratio_pct\tcompile_wall_s\tcompile_user_s\tcompile_sys_s\n'; \
	    for config in $(CONFIGS); do \
	        printf '%s\t%s\t%s\n' "$$config" "$$(cat "$(OUT)/$$config/text.bytes")" \
	            "$$(cat "$(OUT)/$$config/compile.time")"; \
	    done | awk -F '\t' 'BEGIN { OFS="\t" } NR==1 { base=$$2 } { print $$1,$$2,sprintf("%.3f",$$2*100/base),$$3,$$4,$$5 }'; \
	  } > "$(OUT)/summary.tsv"
	@cat "$(OUT)/summary.tsv"

$(CONFIGS):
	@mkdir -p "$(OUT)/$@" "$(OUT)/tmp"
	@ln -sf -t "$(OUT)/$@" "$(MODEL)/Makefile" "$(MODEL)/$(HEADER)" $(addprefix $(MODEL)/,$(SOURCES))
	@printf '%s\n' '$(COMMON) $($@_FLAGS) $(DEFINES)' > "$(OUT)/$@/flags.txt"
	+@env TMPDIR="$(OUT)/tmp" /usr/bin/time -f '%e\t%U\t%S' -o "$(OUT)/$@/compile.time" \
	    $(MAKE) --always-make --no-print-directory -C "$(OUT)/$@" $(OBJECTS) \
	    CXX="$(CLANG_BIN)clang++" CXXFLAGS="$(COMMON) $($@_FLAGS) $(DEFINES)" > "$(OUT)/$@/compile.log" 2>&1
	@cd "$(OUT)/$@" && size -A $(OBJECTS) | awk '$$1==".text" { total+=$$2 } END { print total }' > text.bytes

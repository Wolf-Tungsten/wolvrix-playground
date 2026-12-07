SHELL := /bin/bash
.SHELLFLAGS := -eu -o pipefail -c

ROOT := $(abspath $(dir $(lastword $(MAKEFILE_LIST)))/../../..)
ROUNDS := $(ROOT)/ptmp/firrtl-ingest/F54/rounds
MODEL := $(ROUNDS)/R25/attempt-1/model
ROUND := $(ROUNDS)/R28
SAMPLES := $(ROUND)/line-samples
CLANGXX ?= $(HOME)/wksp/LLVM-22.1.2-Linux-X64/bin/clang++
LLVM_OBJDUMP ?= $(dir $(CLANGXX))llvm-objdump
LLVM_DWARFDUMP ?= $(dir $(CLANGXX))llvm-dwarfdump
PYTHON ?= $(ROOT)/.venv/bin/python
FLAGS := -std=c++20 -O3 -march=native -fno-strict-aliasing \
	-DWOLVRIX_GRHSIM_PERF=0 -DWOLVRIX_GRHSIM_SN_TIMING=0
STRATIFIED_TUS := 117 130 140 201 310 408 500 601 750 871 1000 1100 1291 1454 1600 1787 1858 1904 2233 2474 2665 2790 2890 2901
HOT_TUS := 958 2498 1119 2730 2448 2518 2165 2896 2904 2517 2895 2589
SAMPLE_TUS ?= $(STRATIFIED_TUS) $(HOT_TUS)
OBJECTS := $(addprefix $(SAMPLES)/tu,$(addsuffix .o,$(SAMPLE_TUS)))

.PHONY: samples attribute choose-hot
samples: $(OBJECTS)

$(SAMPLES)/tu%.o: $(MODEL)/grhsim_SimTop_tu%.cpp $(MODEL)/grhsim_SimTop_internal.hpp.pch | $(SAMPLES)
	@ulimit -v 16777216; export TMPDIR="$(SAMPLES)" LC_ALL=C; cd "$(MODEL)"; \
	/usr/bin/time -f '%e %U %S %M' -o "$@.time" \
	"$(CLANGXX)" $(FLAGS) -include-pch grhsim_SimTop_internal.hpp.pch -gline-tables-only \
	-c "$(notdir $<)" -o "$@.partial"; mv "$@.partial" "$@"

$(SAMPLES):
	@mkdir -p "$@"

attribute: samples
	@ulimit -v 16777216; export TMPDIR="$(SAMPLES)" LC_ALL=C PYTHONDONTWRITEBYTECODE=1; \
	"$(PYTHON)" "$(ROUND)/sample_lines.py" --model "$(MODEL)" --out "$(SAMPLES)" \
	--objdump "$(LLVM_OBJDUMP)" --dwarfdump "$(LLVM_DWARFDUMP)" $(SAMPLE_TUS)

choose-hot:
	@ulimit -v 16777216; export TMPDIR="$(ROUND)" LC_ALL=C PYTHONDONTWRITEBYTECODE=1; \
	"$(PYTHON)" "$(ROUND)/sample_select.py" $(STRATIFIED_TUS)

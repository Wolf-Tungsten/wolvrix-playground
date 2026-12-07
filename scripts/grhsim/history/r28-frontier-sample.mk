R28_ROOT := $(abspath $(dir $(lastword $(MAKEFILE_LIST)))/../../..)
R28_ROUND := $(R28_ROOT)/ptmp/firrtl-ingest/F54/rounds/R28
R28_FRONTIER := $(R28_ROOT)/ptmp/firrtl-ingest/F53/rounds/R10/candidate/pending-dispatch-5k/model
R28_FRONTIER_TMP := $(R28_ROUND)/frontier-objects
R28_FRONTIER_CXX ?= $(R28_ROOT)/../LLVM-22.1.2-Linux-X64/bin/clang++
R28_FRONTIER_FLAGS := -std=c++20 -O3 -march=native -fno-strict-aliasing \
	-DWOLVRIX_GRHSIM_PERF=0 -DWOLVRIX_GRHSIM_SN_TIMING=0
R28_FRONTIER_TUS ?= 15 32 96 129 160 220 270 295 310 318 319 320

.PHONY: frontier-sample frontier-attributes frontier-cold-calls
frontier-sample: $(addprefix $(R28_FRONTIER_TMP)/tu,$(addsuffix .o,$(R28_FRONTIER_TUS)))

$(R28_FRONTIER_TMP)/tu%.o: $(R28_FRONTIER)/grhsim_SimTop_tu%.cpp $(R28_FRONTIER)/grhsim_SimTop.hpp.pch
	@mkdir -p "$(R28_FRONTIER_TMP)"
	@cd "$(R28_FRONTIER)" && ulimit -v 16777216 && TMPDIR="$(R28_FRONTIER_TMP)" \
		"$(R28_FRONTIER_CXX)" $(R28_FRONTIER_FLAGS) -include-pch grhsim_SimTop.hpp.pch \
		-gline-tables-only -c "grhsim_SimTop_tu$*.cpp" -o "$@.partial"
	@mv "$@.partial" "$@"

frontier-attributes:
	@cd "$(R28_ROOT)" && ulimit -v 16777216 && PYTHONDONTWRITEBYTECODE=1 \
		python3 "$(R28_ROUND)/frontier-attributes.py" $(R28_FRONTIER_TUS)

frontier-cold-calls:
	@cd "$(R28_ROOT)" && ulimit -v 16777216 && PYTHONDONTWRITEBYTECODE=1 \
		python3 "$(R28_ROUND)/frontier-attributes.py" --cold-calls

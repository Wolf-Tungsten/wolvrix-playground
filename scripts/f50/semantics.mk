SEMANTICS_MAKEFILE := $(abspath $(lastword $(MAKEFILE_LIST)))
ROOT := $(abspath $(dir $(SEMANTICS_MAKEFILE))/../..)
WORK ?= $(ROOT)/ptmp/firrtl-ingest/F50/semantics
PYTHON ?= python3
PYTHON_PACKAGE ?= $(ROOT)/wolvrix/build/python
PARTITION_PASS ?=
RUN ?= current
CAPACITIES ?= 1 35
CASES ?= event pending
REFERENCE ?= legacy
FIXTURES := $(ROOT)/wolvrix/tests/emit/data/f50
DRIVER_CXX ?= clang++
DRIVER_FLAGS ?= -std=c++20 -O1 -DWOLVRIX_GRHSIM_PERF=1 -Wno-psabi
RUNS := $(foreach case,$(CASES),$(addprefix $(case)/,$(CAPACITIES)))

.PHONY: run generate compare $(RUNS)
run: $(RUNS)

generate:
	mkdir -p "$(WORK)/$(RUN)" "$(WORK)/build-tmp"
	TMPDIR="$(WORK)/build-tmp" PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$(PYTHON_PACKAGE):$(ROOT)/scripts" \
		$(PYTHON) -X faulthandler "$(ROOT)/scripts/f50/emit_semantics.py" "$(WORK)/$(RUN)" \
		--fixtures "$(FIXTURES)" $(if $(PARTITION_PASS),--partition-pass "$(PARTITION_PASS)") \
		--cases $(CASES) --capacities $(CAPACITIES)

$(RUNS): generate
	TMPDIR="$(WORK)/build-tmp" $(MAKE) -C "$(WORK)/$(RUN)/$@" -f "$(SEMANTICS_MAKEFILE)" \
		run-model MODEL="$(patsubst %/,%,$(dir $@))" DRIVER_CXX="$(DRIVER_CXX)" DRIVER_FLAGS="$(DRIVER_FLAGS)"

compare:
	@test "$(RUN)" != "$(REFERENCE)" || { echo "RUN and REFERENCE must be distinct" >&2; exit 1; }
	$(MAKE) -f "$(SEMANTICS_MAKEFILE)" run
	@set -e; for case in $(RUNS); do \
		diff -u "$(WORK)/$(REFERENCE)/$$case/trace.txt" "$(WORK)/$(RUN)/$$case/trace.txt"; \
	done

.PHONY: run-model model/libgrhsim_top.a
run-model: driver
	./driver > trace.txt.tmp
	mv trace.txt.tmp trace.txt

model/libgrhsim_top.a:
	$(MAKE) -C model CXX="$(DRIVER_CXX)" CXXFLAGS="$(DRIVER_FLAGS)"

driver: $(FIXTURES)/$(MODEL)_driver.cpp model/libgrhsim_top.a
	$(DRIVER_CXX) $(DRIVER_FLAGS) -I model "$<" model/libgrhsim_top.a -o $@

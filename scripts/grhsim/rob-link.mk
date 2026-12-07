# Shared trace layout, per-model adapters, and replay ELF link order.
ROB_ADAPTER_SCRIPT := $(REPO_ROOT)/scripts/grhsim/rob_adapter.py
ROB_DRIVER_SOURCE := $(REPO_ROOT)/scripts/grhsim/rob_replay.cpp
ROB_DRIVER_HEADER := $(REPO_ROOT)/scripts/grhsim/rob_replay.hpp
ROB_DRIVER_DIR := $(abspath $(ROB_WORK))/driver
ROB_GSIM_HEADER := $(ROB_MODEL_ROOT_gsim)/model/Rob.h
ROB_INPUT_SV := $(ROB_INPUT_DIR)/fixture/rtl/Rob.sv
ROB_INPUT_FIR := $(ROB_INPUT_DIR)/Rob.fir
ROB_LINK_MODEL ?=
ROB_LINK_ROOT = $(or $(call rob_model_root,$(ROB_LINK_MODEL)),$(abspath $(ROB_WORK))/$(ROB_LINK_MODEL))
ROB_LINK_ORDERS = $(if $(filter empty,$(ROB_LINK_MODEL)),original,$(ROB_ORDERS))
ROB_LINK_HEADER = $(if $(filter gsim,$(ROB_LINK_MODEL)),$(ROB_GSIM_HEADER),$(if $(filter-out empty,$(ROB_LINK_MODEL)),$(ROB_LINK_ROOT)/model/grhsim_Rob.hpp))
ROB_ADAPTER_ARGS = $(if $(ROB_LINK_HEADER),--header "$(ROB_LINK_HEADER)") \
    $(if $(filter gsim,$(ROB_LINK_MODEL)),--sv "$(ROB_INPUT_SV)") \
    $(if $(filter event event-staged,$(ROB_LINK_MODEL)),--fir "$(ROB_INPUT_FIR)")
ROB_DRIVER_FLAGS = $(ROB_MODEL_CXXFLAGS) -Wno-bit-int-extension
ROB_READY_MODELS ?= $(ROB_COMPARE_MODELS)

.PHONY: rob_layout rob_compile rob_compile_empty rob_check_replay _rob_compile_pair _rob_compile_serial _rob_link _rob_link_binaries _rob_driver_config
rob_layout:
	@test -f "$(ROB_GSIM_HEADER)" && test -f "$(ROB_INPUT_SV)"
	@mkdir -p "$(dir $(ROB_TRACE_LAYOUT))" "$(dir $(ROB_TRACE_PAIRING))"
	@timeout --kill-after=5s 30s $(ROB_MODEL_ENV) "$(PYTHON)" -S "$(ROB_ADAPTER_SCRIPT)" layout \
	    --gsim-header "$(ROB_GSIM_HEADER)" --sv "$(ROB_INPUT_SV)" \
	    --layout "$(ROB_TRACE_LAYOUT)" --pairing "$(ROB_TRACE_PAIRING)"

rob_compile:
	@test -f "$(ROB_TRACE_LAYOUT)" || $(MAKE) --no-print-directory rob_layout
	@mkdir -p "$(dir $(ROB_WORK_LOCK))" "$(abspath $(ROB_WORK))/tmp"
	+@set -eu; for model in $(ROB_MODELS); do \
	    flock -n "$(ROB_WORK_LOCK)" $(MAKE) --no-print-directory _rob_compile_pair ROB_LINK_MODEL="$$model"; \
	done
	+@flock -n "$(ROB_WORK_LOCK)" $(MAKE) --no-print-directory _rob_link ROB_LINK_MODEL=empty

rob_compile_empty:
	@mkdir -p "$(dir $(ROB_WORK_LOCK))" "$(abspath $(ROB_WORK))/tmp"
	+@flock -n "$(ROB_WORK_LOCK)" $(MAKE) --no-print-directory _rob_link ROB_LINK_MODEL=empty

rob_check_replay:
	@set -eu; $(foreach model,$(ROB_READY_MODELS), \
	    test -f "$(abspath $(dir $(call ROB_ELF,$(model),original))/..)/.ready" || \
	        { echo 'ROB $(model) needs a successful rob_compile before replay' >&2; exit 1; };) :

_rob_compile_pair:
	@test -n "$(call rob_model_root,$(ROB_LINK_MODEL))"
	+@LC_ALL=C /usr/bin/time -v -o "$(ROB_LINK_ROOT)/compile-total-latest.time" \
	    timeout --kill-after=5s "$(ROB_COMPILE_TIMEOUT)" $(MAKE) --no-print-directory \
	    _rob_compile_serial
	@root="$(ROB_LINK_ROOT)"; \
	    if [[ "$$root/compile.time" -nt "$$root/compile-total.time" ]]; then \
	        cp "$$root/compile-total-latest.time" "$$root/compile-total.time"; \
	    fi

_rob_compile_serial:
	+@$(MAKE) --no-print-directory rob_model_compile-$(ROB_LINK_MODEL)
	+@$(MAKE) --no-print-directory _rob_link

_rob_link:
	@test -n "$(ROB_LINK_MODEL)" && test -f "$(ROB_TRACE_LAYOUT)"
	@test ! -e "$(ROB_LINK_ROOT)/.generation-incomplete"
	@mkdir -p "$(ROB_LINK_ROOT)"
	@rm -f "$(ROB_LINK_ROOT)/bin/.ready"
	+@LC_ALL=C /usr/bin/time -v -o "$(ROB_LINK_ROOT)/link.time" \
	    timeout --kill-after=5s 90s $(MAKE) --no-print-directory _rob_link_binaries \
	    >"$(ROB_LINK_ROOT)/link.log" 2>&1
	@touch "$(ROB_LINK_ROOT)/bin/.ready"

$(ROB_DRIVER_DIR)/compile-config: _rob_driver_config
	@mkdir -p "$(dir $@)"
	@printf '%s\n' "$(ROB_MODEL_CXX)" "$(ROB_DRIVER_FLAGS)" >"$@.partial"
	@if cmp -s "$@.partial" "$@"; then rm -f "$@.partial"; else mv "$@.partial" "$@"; fi

$(ROB_DRIVER_DIR)/replay.o: $(ROB_DRIVER_SOURCE) $(ROB_DRIVER_HEADER) $(ROB_DRIVER_DIR)/compile-config
	@mkdir -p "$(dir $@)"
	@timeout --kill-after=5s 45s $(ROB_MODEL_ENV) "$(ROB_MODEL_CXX)" $(ROB_DRIVER_FLAGS) \
	    -c "$<" -o "$@.partial"
	@mv "$@.partial" "$@"

_rob_link_binaries: $(ROB_DRIVER_DIR)/replay.o
	@$(ROB_MODEL_ENV) "$(PYTHON)" -S "$(ROB_ADAPTER_SCRIPT)" adapter \
	    --route "$(ROB_LINK_MODEL)" --layout "$(ROB_TRACE_LAYOUT)" $(ROB_ADAPTER_ARGS) \
	    --output "$(ROB_LINK_ROOT)/adapter.cpp"
	@timeout --kill-after=5s 45s $(ROB_MODEL_ENV) "$(ROB_MODEL_CXX)" $(ROB_DRIVER_FLAGS) \
	    -I"$(dir $(ROB_DRIVER_HEADER))" -I"$(ROB_LINK_ROOT)/model" \
	    -c "$(ROB_LINK_ROOT)/adapter.cpp" -o "$(ROB_LINK_ROOT)/adapter.o"
	@$(ROB_MODEL_ENV) "$(PYTHON)" -S "$(REPO_ROOT)/scripts/grhsim/rob_link_order.py" \
	    "$(ROB_LINK_ROOT)" $(ROB_LINK_ORDERS)
	@set -eu; for order in $(ROB_LINK_ORDERS); do \
	    output="$(ROB_LINK_ROOT)/bin/$$order"; \
	    timeout --kill-after=5s 30s $(ROB_MODEL_ENV) "$(ROB_MODEL_CXX)" $(ROB_DRIVER_FLAGS) \
	        "$(ROB_DRIVER_DIR)/replay.o" "$(ROB_LINK_ROOT)/adapter.o" "@$$output/objects.rsp" \
	        -o "$$output/rob_replay.partial"; \
	    mv "$$output/rob_replay.partial" "$$output/rob_replay"; \
	    size -A "$$output/rob_replay" > "$$output/sections.txt"; \
	done

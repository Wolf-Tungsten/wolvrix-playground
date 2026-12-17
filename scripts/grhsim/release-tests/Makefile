RELEASE := $(abspath ../../../grhsim-release)
TEST_DIR ?= $(abspath ../../../ptmp/grhsim-release/tests)
export GRHSIM_HOME := $(RELEASE)
export PATH := $(RELEASE)/bin:$(PATH)
export TMPDIR := $(TEST_DIR)/tmp
ifeq ($(origin CXX),default)
CXX := clang++
endif
export CXX

SNAPSHOT_MODEL := $(TEST_DIR)/debug
WIDE_WIDTH ?= 19200
WIDE_MODEL := $(TEST_DIR)/wide
EXTRA_WIDE_MODEL := $(TEST_DIR)/wide-boundary

# Catch accidental dependencies even when Boost is installed on the host.
check_no_boost = if grep -nE 'boost/|boost::|LargeBits|_large_bits\.hpp' "$(1)"/*.hpp "$(1)"/*.cpp; \
	then exit 1; else test $$? -eq 1; fi

.PHONY: test test-debug test-wide
test: test-debug test-wide
	@mkdir -p "$(TEST_DIR)/tmp"
	bash cli.sh "$(TEST_DIR)"
	@$(call check_no_boost,$(TEST_DIR)/model)
	$(MAKE) -C "$(TEST_DIR)/model"
	$(CXX) -std=c++20 -I"$(TEST_DIR)/model" mixed.cpp \
		"$(TEST_DIR)/model/libgrhsim_top.a" -o "$(TEST_DIR)/check"
	"$(TEST_DIR)/check"

test-debug:
	@mkdir -p "$(TEST_DIR)/tmp"
	@bash debug.sh "$(TEST_DIR)"
	@$(call check_no_boost,$(SNAPSHOT_MODEL))
	$(MAKE) -C "$(SNAPSHOT_MODEL)" CPPFLAGS="-I$$(grhsim --fst-include)"
	$(CXX) -std=c++20 -Wno-psabi -I"$(SNAPSHOT_MODEL)" \
		"$(RELEASE)"/wolvrix/tests/transform/test_grhsim_model_snapshot.cpp \
		"$(SNAPSHOT_MODEL)/libgrhsim_SnapshotTop.a" "$$(grhsim --fst-library)" -lz \
		-o "$(TEST_DIR)/check-debug"
	"$(TEST_DIR)/check-debug" "$(TEST_DIR)/trace.fst"
	$(CXX) -std=c++20 -I"$$(grhsim --fst-include)" fst.cpp \
		"$$(grhsim --fst-library)" -lz -o "$(TEST_DIR)/check-fst"
	"$(TEST_DIR)/check-fst" "$(TEST_DIR)/trace.fst"

test-wide:
	@mkdir -p "$(TEST_DIR)/tmp"
	grhsim --top-module WideTop --Mdir "$(WIDE_MODEL)" --trace-fst --snapshot \
		+define+TEST_WIDTH=$(WIDE_WIDTH) wide.sv
	@$(call check_no_boost,$(WIDE_MODEL))
	$(MAKE) -C "$(WIDE_MODEL)" CPPFLAGS="-I$$(grhsim --fst-include)"
	$(CXX) -std=c++20 -DTEST_WIDTH=$(WIDE_WIDTH) \
		-I"$(WIDE_MODEL)" -I"$$(grhsim --fst-include)" \
		wide.cpp "$(WIDE_MODEL)/libgrhsim_WideTop.a" "$$(grhsim --fst-library)" -lz \
		-o "$(TEST_DIR)/check-wide"
	"$(TEST_DIR)/check-wide" "$(TEST_DIR)/wide.fst"
	# Exercise the former fallback without requiring this width from the host compiler.
	grhsim --top-module WideTop --Mdir "$(EXTRA_WIDE_MODEL)" --trace-fst --snapshot \
		+define+TEST_WIDTH=131073 wide.sv
	@$(call check_no_boost,$(EXTRA_WIDE_MODEL))
	@grep -Fq 'unsigned _BitInt(131136) din' "$(EXTRA_WIDE_MODEL)/grhsim_WideTop.hpp"
	@grep -Fq 'unsigned _BitInt(131073)' "$(EXTRA_WIDE_MODEL)/grhsim_WideTop_internal.hpp"

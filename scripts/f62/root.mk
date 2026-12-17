include $(REPO_ROOT)/scripts/f62/boost.mk

F62_TARGETS := f62_check f62_tools f62_grh_gen f62_fast_gen f62_fast_compile \
	f62_fast_run f62_fast_screen f62_pgo f62_x3d_screen f62_x3d_dev \
	f62_x3d_pairs f62_x3d_report f62_trace

.PHONY: $(F62_TARGETS)
$(F62_TARGETS):
	+$(MAKE) --no-print-directory -f $(REPO_ROOT)/scripts/f62/Makefile $(subst _,-,$(patsubst f62_%,%,$@))

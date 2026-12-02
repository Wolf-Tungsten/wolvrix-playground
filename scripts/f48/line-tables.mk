# The root build supplies this variable on the difftest submake command line.
ifneq ($(filter %/difftest,$(CURDIR)),)
ifneq ($(strip $(GRHSIM_MODEL_CXXFLAGS)),)
override GRHSIM_MODEL_CXXFLAGS += $(F48_LINE_TABLE_FLAGS)
override EMU_OPTIMIZE += $(F48_LINE_TABLE_FLAGS)
endif
endif

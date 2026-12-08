# Compare previously captured F56 graph structure reports.
F56_COMPARE_GSIM ?= $(F56_ROOT)/gsim/structure-cap15.json
F56_COMPARE_GRHSIM ?= $(F56_ROOT)/grhsim/structure-noguide.json
F56_COMPARE_GSIM_MODULES ?=
F56_COMPARE_GRHSIM_MODULES ?=
F56_COMPARE_OUTPUT ?= $(F56_ROOT)/rounds/R01/compare-structure.md
F56_COMPARE_LIMIT ?=

.PHONY: f56_compare_structure
f56_compare_structure:
	@PYTHONDONTWRITEBYTECODE=1 $(PYTHON) "$(REPO_ROOT)/scripts/f56/compare_structure.py" \
		--gsim "$(abspath $(F56_COMPARE_GSIM))" --grhsim "$(abspath $(F56_COMPARE_GRHSIM))" \
		$(if $(strip $(F56_COMPARE_GSIM_MODULES)),--gsim-modules "$(abspath $(F56_COMPARE_GSIM_MODULES))") \
		$(if $(strip $(F56_COMPARE_GRHSIM_MODULES)),--grhsim-modules "$(abspath $(F56_COMPARE_GRHSIM_MODULES))") \
		$(if $(strip $(F56_COMPARE_OUTPUT)),--output "$(abspath $(F56_COMPARE_OUTPUT))") \
		$(if $(strip $(F56_COMPARE_LIMIT)),--limit "$(F56_COMPARE_LIMIT)")

GRHSIM_PROVENANCE_ARGS ?= --help

.PHONY: grhsim_provenance
grhsim_provenance:
	@PYTHONDONTWRITEBYTECODE=1 LC_ALL=C "$(PYTHON)" "$(REPO_ROOT)/scripts/grhsim/provenance.py" $(GRHSIM_PROVENANCE_ARGS)

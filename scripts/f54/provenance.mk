F54_PROVENANCE_ARGS ?= --help

.PHONY: f54_provenance
f54_provenance:
	@PYTHONDONTWRITEBYTECODE=1 LC_ALL=C "$(PYTHON)" "$(REPO_ROOT)/scripts/f54/provenance.py" $(F54_PROVENANCE_ARGS)

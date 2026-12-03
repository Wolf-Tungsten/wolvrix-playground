F49_GATE_GOALS := check baseline round extend promote discard gc
DRIVER ?= complete

.PHONY: $(F49_GATE_GOALS)

check:
	@$(MAKE) --no-print-directory -f "$(F48_SCRIPTS)/Makefile" check PYTHON="$(PYTHON)"
	@PYTHONPYCACHEPREFIX="$(F49_WORK)/pycache" "$(PYTHON)" -m py_compile \
	    "$(F49_SCRIPTS)/run_gate.py" "$(F49_SCRIPTS)/models.py" "$(F49_SCRIPTS)/metrics.py" \
	    "$(F49_SCRIPTS)/lifecycle_check.py"
	@$(F49_GATE) check

baseline:
	@$(F49_GATE) baseline "$(ROUND)" $(F49_GATE_SAMPLING) --runs "$(RUNS)"

round:
	+@$(F49_GATE) round "$(ROUND)" $(F49_GATE_SAMPLING) --stage "$(STAGE)" \
	    --driver "$(DRIVER)" --make "$(MAKE_COMMAND)" --python "$(PYTHON)" --jobs "$(JOBS)" \
	    --build-cpus "$(BUILD_CPUS)" --compiler-build "$(COMPILER_BUILD)"

extend:
	@$(F49_GATE) extend "$(ROUND)" $(F49_GATE_SAMPLING)

promote discard:
	@$(F49_GATE) $@ "$(ROUND)"

gc:
	@$(F49_GATE) gc

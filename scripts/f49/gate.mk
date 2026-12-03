F49_GATE_GOALS := check inputs-check baseline round extend aa promote discard gc
COPY ?= fresh

.PHONY: $(F49_GATE_GOALS)

check:
	@$(MAKE) --no-print-directory -f "$(F48_SCRIPTS)/Makefile" check PYTHON="$(PYTHON)"
	@PYTHONPYCACHEPREFIX="$(F49_WORK)/pycache" "$(PYTHON)" -m py_compile \
	    "$(F49_SCRIPTS)/run_gate.py" "$(F49_SCRIPTS)/models.py" "$(F49_SCRIPTS)/metrics.py" \
	    "$(F49_SCRIPTS)/lifecycle_check.py" "$(F49_SCRIPTS)/inputs_check.py" "$(F49_SCRIPTS)/machine.py" \
	    "$(F49_SCRIPTS)/gate_check.py" "$(F49_SCRIPTS)/sampling.py"
	@$(F49_GATE) check

inputs-check:
	@$(F49_PYTHON) "$(F49_SCRIPTS)/inputs_check.py" "$(F49_IDENTITY)"

baseline:
	@mkdir -p "$(dir $(LOCK))" && touch "$(LOCK)"
	@$(F49_GATE) baseline "$(ROUND)" $(F49_GATE_SAMPLING) --runs "$(RUNS)" \
	    $(if $(F49_BASELINE_P0),--complete-p0 "$(F49_BASELINE_P0)") \
	    $(if $(F49_BASELINE_P7),--complete-p7 "$(F49_BASELINE_P7)")

aa:
	@mkdir -p "$(dir $(LOCK))" && touch "$(LOCK)"
	@$(F49_GATE) aa "$(ROUND)" $(F49_GATE_SAMPLING) --side "$(SIDE)" --copy "$(COPY)" --runs "$(RUNS)"

round:
	@mkdir -p "$(dir $(LOCK))" && touch "$(LOCK)"
	+@$(F49_GATE) round "$(ROUND)" $(F49_GATE_SAMPLING) --stage "$(STAGE)" \
	    $(if $(DRIVER),--driver "$(DRIVER)") $(if $(EXPECT),--expect "$(EXPECT)") \
	    $(if $(F49_PREPARED_F50_COMPLETE),--prepared-f50 "$(F49_PREPARED_F50_COMPLETE)" \
	        "$(F49_PREPARED_F50_SINGLE_CLOCK_BEFORE)" "$(F49_PREPARED_F50_SINGLE_CLOCK_AFTER)") \
	    --make "$(MAKE_COMMAND)" --python "$(PYTHON)" --jobs "$(JOBS)" \
	    --build-cpus "$(BUILD_CPUS)" --compiler-build "$(COMPILER_BUILD)"

extend:
	@$(F49_GATE) extend "$(ROUND)" $(F49_GATE_SAMPLING) --stage "$(STAGE)"

promote discard:
	@$(F49_GATE) $@ "$(ROUND)"

gc:
	@$(F49_GATE) gc

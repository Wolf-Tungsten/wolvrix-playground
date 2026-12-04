"""Recreate the R14 event model schedule from its frozen Activity checkpoint."""

from pathlib import Path
import runpy
import sys

root = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(root / "scripts"))

import grhsim_flow

run_pass = grhsim_flow.run_pass
cpp_emit_switches = grhsim_flow.cpp_emit_switches


def run_partition(session, name, **options):
    if name == "split-compute-nba":
        session.log_level = "info"
        options["args"] = ["-fold-scalar-writes=1"]
    return run_pass(session, name, **options)


def emit_switches(config, *, when_size, single_clock):
    return cpp_emit_switches(config, when_size=5, single_clock=single_clock)


grhsim_flow.run_pass = run_partition
grhsim_flow.cpp_emit_switches = emit_switches
runpy.run_path(str(root / "scripts/reemit_grhsim.py"), run_name="__main__")

"""Emit the same F50 fixture with two independently built Wolvrix versions."""

import argparse
from pathlib import Path

import wolvrix

from grhsim_flow import checked, emit_cpp, run_pass
from grhsim.profile import profile_session


def emit_fixture(source, output, capacity, partition_pass):
    design = "design.main"
    with wolvrix.Session() as session:
        session = profile_session(session)
        session.diagnostics_raise_min_level = "none"
        checked(session.read_sv(str(source), slang_args=["--top", "top"]), "read F50 fixture")
        for name, options in [
            ("hier-flatten", {}),
            ("grh-to-grhsim", {"top": "top"}),
            ("split-event-output", {"top": "top"}),
            ("activity-partition", {"top": "top", "max_supernode_nodes": capacity}),
            (partition_pass, {"top": "top"}),
        ]:
            run_pass(session, name, design=design, **options)
        emit_cpp(session, design=design, top="top", output=output, overwrite=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--fixtures", type=Path, required=True)
    parser.add_argument("--cases", nargs="+", required=True)
    parser.add_argument("--capacities", type=int, nargs="+", required=True)
    parser.add_argument("--partition-pass")
    args = parser.parse_args()
    passes = wolvrix.list_passes()
    partition_pass = args.partition_pass
    if partition_pass is None:
        # The frozen Python package can be used after the current pass is renamed.
        partition_pass = next((name for name in ("split-compute-nba", "split-compute-commit")
                               if name in passes), None)
    if partition_pass not in passes:
        parser.error(f"Compute partition pass {partition_pass!r} is unavailable")
    for case in args.cases:
        for capacity in args.capacities:
            emit_fixture(args.fixtures / f"{case}.sv",
                         args.output / case / str(capacity) / "model", capacity, partition_pass)


if __name__ == "__main__":
    main()

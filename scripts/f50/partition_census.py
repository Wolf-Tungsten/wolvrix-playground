"""Repartition the frozen pre-partition graph and record F50 memberships."""

import argparse
from pathlib import Path
import time

import wolvrix

from grhsim_flow import checked, emit_cpp, run_pass, store_checkpoint


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkpoint", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--absorb-state-reads", type=int, choices=(0, 1), required=True)
    parser.add_argument("--emit", action="store_true")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    design = "design.main"
    started = time.monotonic()
    with wolvrix.Session() as session:
        session.diagnostics_raise_min_level = "none"
        checked(session.read_json_file(str(args.checkpoint), out_design=design), "load pre-partition checkpoint")
        info = session.graph_metadata(design=design)
        if not info["metadata"].get("grhsim.eventOutputSplit") or info["metadata"].get("grhsim.activityPartitioned"):
            raise ValueError("Expected the checkpoint immediately after split-event-output")
        top = info["symbol"]
        print(f"Loaded {top} after {time.monotonic() - started:.1f}s", flush=True)
        run_pass(session, "activity-partition", design=design, top=top, max_supernode_nodes=64, merge_when_size=5,
                 args=[f"-absorb-state-reads={args.absorb_state_reads}"])
        store_checkpoint(session, args.output / "activity-partitioned.json", design=design, top=top)
        run_pass(session, "split-compute-nba", design=design, args=[f"-top={top}"])
        store_checkpoint(session, args.output / "nba-partitioned.json", design=design, top=top)
        if args.emit:
            emit_cpp(session, design=design, top=top, output=args.output / "model", overwrite=True,
                     max_tu_bytes=16777216, inspection_artifacts=False, inline_supernodes=False)


if __name__ == "__main__":
    main()

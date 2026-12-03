"""Replay consecutive F51 partition passes in the same session."""

import argparse
import json
import os
from pathlib import Path
import resource
import time

from gen_prep_replay_worker import (DESIGN, FlowOptions, checked, configured_stages, measure,
                                    run_pass, store_checkpoint, wolvrix)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--identity", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("stages", nargs="+")
    args = parser.parse_args()

    package = Path(os.environ["PYTHONPATH"]).resolve()
    if not Path(wolvrix.__file__).resolve().is_relative_to(package):
        raise RuntimeError(f"Expected wolvrix from {package}, imported {wolvrix.__file__}")
    identity = json.loads(args.identity.read_text())["configuration"]
    config = argparse.Namespace(**identity["arguments"])
    flow = FlowOptions(**identity["flow"])
    stages = {label: (name, options) for label, name, options in configured_stages(config, flow)}
    metrics = {"package": str(package), "input": str(args.input.resolve()),
               "success": False, "stages": []}
    started = time.perf_counter()
    try:
        with wolvrix.Session() as session:
            session.log_level = config.log_level
            session.diagnostics_raise_min_level = "none"
            with measure(metrics, "load_s"):
                checked(session.read_json_file(str(args.input), out_design=DESIGN), "load GRH checkpoint")
            for label in args.stages:
                name, options = stages[label]
                timing = {"stage": label}
                metrics["stages"].append(timing)
                with measure(timing, "stage_s"):
                    run_pass(session, name, design=DESIGN, **options)
                with measure(timing, "store_s"):
                    store_checkpoint(session, args.out / f"{label}.json", design=DESIGN, top=config.top)
        metrics["success"] = True
    finally:
        metrics["wall_s"] = time.perf_counter() - started
        metrics["peak_rss_kib"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        (args.out / "worker.json").write_text(json.dumps(metrics, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()

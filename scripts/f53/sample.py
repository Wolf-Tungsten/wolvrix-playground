"""Measure F53 candidates with the frozen F49 workload and F51 sampling."""

import argparse
from contextlib import ExitStack
import json
from pathlib import Path
import subprocess

import metrics
import run_gate
import sampling
import verdict


def measurements(args, output, paths, designs):
    registered = run_gate.registration(paths, designs)
    batches = []
    with ExitStack() as locks:
        for name in ("build.lock", "bigmem.lock"):
            lock = locks.enter_context((args.archive.parent / "F51/locks" / name).open("rb"))
            run_gate.shared.lock_fd(lock.fileno())
        for index in range(args.batches):
            order = sampling.run_order(paths, args.runs, index)
            try:
                run_gate.measure(args, output, paths, designs, order, registered, batches, args.mode)
            except (OSError, ValueError, subprocess.SubprocessError) as error:
                report = {"verdict": "error", "error": str(error),
                          "registration": registered, "batches": batches}
                run_gate.shared.publish(output / f"{args.mode}.error.json", report, workspace=args.work)
                raise
    return {"registration": registered, "batches": batches}


def symmetric_change(before, after):
    return 200 * (after - before) / (before + after)


def metric_deltas(summary, first, second):
    changes = {}
    for metric in (metrics.WALL, *verdict.EVENTS):
        before, after = (summary[side][metric]["median"] for side in (first, second))
        changes[metric] = symmetric_change(before, after) if before + after else None
    return changes


def compare(wall_delta, cycles_delta, wall_noise, cycles_noise):
    if wall_delta > wall_noise and cycles_delta > cycles_noise:
        return "regression"
    if wall_delta > wall_noise or cycles_delta > cycles_noise:
        return "inconclusive"
    if wall_delta < -wall_noise:
        return "improved"
    return "within-noise"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("baseline", "calibrate", "sample"))
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--round-dir", type=Path, required=True)
    parser.add_argument("--frontier", type=Path, required=True)
    parser.add_argument("--event", type=Path, required=True)
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--batches", type=int, default=1)
    parser.add_argument("--calibration", type=Path)
    args = parser.parse_args()
    if args.runs < 3:
        parser.error("At least three independent load positions are required")
    if args.batches < 1:
        parser.error("At least one batch is required")
    if args.mode == "baseline" and args.batches != 1:
        parser.error("Use one batch per baseline attempt to retain its sentinel verdict")
    args.work = args.work.resolve(strict=True)
    output = run_gate.shared.inside(args.round_dir.absolute(), args.work)
    run_gate.configure(args)
    sampling.REFERENCES["complete"] = args.archive / "reference/complete/coremark-50k.json"
    paths = {
        "baseline": {"frontier": args.frontier, "gsim": args.gsim},
        "calibrate": dict.fromkeys(verdict.AA_SIDES, args.frontier),
        "sample": {"frontier": args.frontier, "candidate": args.event},
    }[args.mode]
    designs = {side: "gsim" if side == "gsim" else "complete" for side in paths}
    calibration = None
    if args.mode == "sample":
        calibration_path = args.calibration or args.work / "rounds/R00/calibrate.json"
        calibration = json.loads(calibration_path.read_text())
        if calibration["verdict"] != "calibrated":
            parser.error("A completed F53 A/A calibration is required")
    result = measurements(args, output, paths, designs)
    first, second = paths
    summary = verdict.summarize(result["batches"], paths)
    result["position_wall_s"] = {side: summary[side][metrics.WALL]["values"] for side in paths}
    result["median_wall_s"] = medians = {side: summary[side][metrics.WALL]["median"] for side in paths}
    if args.mode == "baseline":
        result.update(verdict.baseline_results(
            result["batches"][-1], run_gate.MACHINE, args.runs, args.runs))
        result["position_median_ratio"] = medians[first] / medians[second]
    elif args.mode == "calibrate":
        result.update(verdict.noise_calibration(result["batches"], args.runs))
        calibrated = [metric_deltas(row["summary"], first, second) for row in result["readings"]]
        result["position_median_noise_pct"] = max(abs(row[metrics.WALL]) for row in calibrated)
        result["cycles_noise_floor_pct"] = max(abs(row[metrics.CYCLES]) for row in calibrated)
        result["verdict"] = "calibrated"
    else:
        result["summary"] = summary
        result["symmetric_change_pct"] = change = metric_deltas(summary, first, second)
        result["wall_change_pct"] = 100 * (medians[second] / medians[first] - 1)
        result["noise_floor_pct"] = calibration["noise_floor_pct"]
        result["cycles_noise_floor_pct"] = calibration["cycles_noise_floor_pct"]
        result["verdict"] = compare(change[metrics.WALL], change[metrics.CYCLES],
                                    result["noise_floor_pct"], result["cycles_noise_floor_pct"])
    run_gate.shared.publish(output / f"{args.mode}.json", result, workspace=args.work)
    print(json.dumps(result["median_wall_s"], sort_keys=True), flush=True)
    if result.get("verdict") == "void":
        raise SystemExit("GSIM load-position sentinel exceeded its spread limit")


if __name__ == "__main__":
    main()

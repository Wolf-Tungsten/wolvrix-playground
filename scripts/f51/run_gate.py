"""Run the F51 complete-model gate."""

import argparse
from collections import Counter
from contextlib import ExitStack, nullcontext
import os
from pathlib import Path
import subprocess

from f48 import gate as shared
import sampling
from tuning import binary, read

import builds
import timing
import verdict


MACHINE = read(Path(__file__).with_name("machine.json"))
ACTIONS = ("clock-start", "candidate", "regen", "screen", "round", "extend",
           "calibrate", "baseline", "quiet-baseline", "promote", "discard", "check")


def publish(output, name, report):
    path = output / name
    shared.publish(path, report, workspace=sampling.WORK)
    print(f"{report.get('verdict', 'complete')} {path}", flush=True)


def registration(paths, designs):
    return {
        "binaries": {side: str(path.resolve(strict=True)) for side, path in paths.items()},
        "sha256": sampling.hashes(paths, models=designs),
    }


def measure(args, output, paths, designs, order, registration, batches, area, *,
            all_host_cpus=False, screen=False):
    policy = MACHINE["load_policy"]
    seen = Counter()
    repeats = []
    for side in order:
        index = seen[side]
        repeated = not screen and index < policy["repeated_positions"]
        repeats.append(policy["runs_per_repeated_position"] if repeated else 1)
        seen[side] += 1
    with ExitStack() as locks:
        if all_host_cpus:
            for name in ("build.lock", "bigmem.lock"):
                lock = locks.enter_context((args.work / "locks" / name).open("rb"))
                shared.lock_fd(lock.fileno())
        sampling.measure(args, output, paths, order, registration["sha256"], batches,
                         models=designs, events=verdict.EVENTS, area=area, all_host_cpus=all_host_cpus,
                         position_repeats=repeats, load_policy=policy, warmup=not screen)


def parse_expect(text, variants):
    expectations = {}
    for entry in text.split(",") if text.strip() else ():
        fields = entry.strip().rsplit(":", 2)
        if len(fields) != 3:
            raise ValueError(f"Invalid EXPECT entry {entry!r}. Use [VARIANT:]EVENT:up or :down.")
        scope, event_suffix, direction = fields
        variant, separator, event_start = scope.partition(":")
        event = f"{event_start if separator else scope}:{event_suffix}"
        if (event not in verdict.EVENTS or direction not in ("up", "down")
                or (separator and variant not in variants) or not variants):
            raise ValueError(f"Invalid EXPECT entry {entry!r}. Use [VARIANT:]EVENT:up or :down.")
        key = (variant if separator else None, event)
        if key in expectations:
            raise ValueError(f"Duplicate EXPECT entry {entry!r}")
        expectations[key] = direction
    return expectations


def screening_results(batch, variants, expectations):
    if not batch["complete"]:
        raise ValueError("Screening batch is incomplete")
    counts = {row["side"]: row["counts"] for row in batch["runs"]}
    frontier = counts["frontier"]
    results = {}
    for variant in variants:
        trial = counts[f"variant-{variant}"]
        comparisons = {}
        for event in verdict.EVENTS:
            before, after = frontier[event], trial[event]
            expected = expectations.get((variant, event), expectations.get((None, event)))
            observed = "down" if after < before else "up" if after > before else "same"
            comparisons[event] = {
                "change_pct": 100 * (after - before) / before if before else None,
                "expected": expected, "observed": observed,
                "reject": expected is not None and observed != expected,
            }
        results[variant] = {
            "counts": trial, "events": comparisons,
            "reject": any(comparison["reject"] for comparison in comparisons.values()),
        }
    return {"frontier": frontier, "variants": results}


def screen(args, output, frontier):
    variants = os.environ.get("F51_VARIANTS", "").split()
    if len(set(variants)) != len(variants) or len(variants) > 3:
        raise ValueError("VARIANTS must contain up to three distinct names")
    expectations = parse_expect(os.environ.get("F51_EXPECT", ""), variants)
    paths = {"frontier": binary(frontier)}
    for variant in variants:
        paths[f"variant-{variant}"] = binary(builds.candidate_for(args.work, output, variant))
    designs = dict.fromkeys(paths, "complete")
    registered = registration(paths, designs)
    batches = []
    try:
        measure(args, output, paths, designs, list(paths), registered, batches, "screening", screen=True)
        report = screening_results(batches[-1], variants, expectations)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        publish(output, "screening.json", {**registered, "verdict": "error",
                                           "error": str(error), "batches": batches})
        raise
    publish(output, "screening.json", {**registered, **report, "batch": batches[-1]})


def baseline(args, output, frontier):
    paths = {"frontier": binary(frontier), "gsim": args.gsim}
    designs = {"frontier": "complete", "gsim": "gsim"}
    registered = registration(paths, designs)
    runs = int(os.environ.get("F51_RUNS") or "3")
    gsim_runs = int(os.environ.get("F51_GSIM_RUNS") or "2")
    order = verdict.baseline_order(runs, gsim_runs)
    batches = []
    try:
        measure(args, output, paths, designs, order, registered, batches, "baseline")
        report = verdict.baseline_results(batches[-1], MACHINE, runs, gsim_runs)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        publish(output, "baseline.json", {**registered, "verdict": "error",
                                          "error": str(error), "batches": batches})
        raise
    publish(output, "baseline.json", {**registered, **report})


def calibrate(args, output, frontier):
    paths = dict.fromkeys(verdict.AA_SIDES, binary(frontier))
    designs = dict.fromkeys(paths, "complete")
    registered = registration(paths, designs)
    runs = verdict.TIERS["light"][0]
    count = int(os.environ.get("F51_CALIBRATION_BATCHES") or "3")
    if count < 1:
        raise ValueError("CALIBRATION_BATCHES must be positive")
    report_path = output / "calibration.json"
    previous = read(report_path) if report_path.is_file() else {}
    policy = MACHINE["load_policy"]
    batches = [batch for batch in previous.get("batches", [])
               if previous.get("sha256") == registered["sha256"] and batch["complete"]
               and batch.get("load_policy") == policy]
    while len(batches) < count:
        order = sampling.run_order(paths, runs, len(batches))
        added = []
        try:
            measure(args, output, paths, designs, order, registered, added, "calibration")
            report = verdict.noise_calibration([*batches, *added], runs)
        except (KeyError, OSError, ValueError, subprocess.SubprocessError) as error:
            publish(output, "calibration.json", {**registered, "verdict": "error", "error": str(error),
                                                 "batches": batches, "failed_batches": added})
            raise
        batches.extend(added)
        publish(output, "calibration.json", {**registered, **report, "batches": batches,
                                             "verdict": "calibrated" if len(batches) == count else "sampling"})


def quiet_baseline(args, output, frontier):
    paths = {"frontier": binary(frontier), "gsim": args.gsim}
    designs = {"frontier": "complete", "gsim": "gsim"}
    runs = int(os.environ["F51_RUNS"])
    order = verdict.baseline_order(runs, runs)
    batches = []
    registered = registration(paths, designs)
    try:
        measure(args, output, paths, designs, order, registered, batches, "quiet", all_host_cpus=True)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        publish(output, "quiet.json", {**registered, "verdict": "error",
                                        "error": str(error), "batches": batches})
        raise
    batch = batches[-1]
    report = verdict.baseline_results(batch, MACHINE, runs, runs)
    other_cpus = [(pct, int(cpu), ordinal) for ordinal, row in enumerate(batch["runs"], 1)
                  for cpu, pct in row["host"]["cpu_utilization_pct"].items()
                  if int(cpu) != args.cpu and pct is not None]
    peak = dict(zip(("pct", "cpu", "run"), max(other_cpus))) if other_cpus else None
    publish(output, "quiet.json", {**registered, **report, "cpu": args.cpu, "other_cpu_peak": peak})


def latest_c(work, registered):
    # When a trial becomes the frontier, its accepted C can select the next tier.
    paths = [path for name in ("baseline.json", "verdict.json")
             for path in (work / "rounds").glob(f"*/{name}")]
    for path in sorted(paths, key=lambda item: item.stat().st_mtime_ns, reverse=True):
        report = read(path)
        checksums = report.get("sha256", {})
        if checksums.get("gsim") != registered["sha256"]["gsim"]:
            continue
        frontier_hash = registered["sha256"]["frontier"]
        if report.get("verdict") == "valid" and checksums.get("frontier") == frontier_hash:
            return report["C"]
        if report.get("verdict") in ("accept", "reject", "ambiguous", "discard"):
            if checksums.get("frontier") == frontier_hash and report["C"]["frontier"]:
                return report["C"]["frontier"]
            if report["verdict"] == "accept" and checksums.get("candidate") == frontier_hash:
                return report["C"]["candidate"]
    return None


def checked_screen(output, variant, registered):
    path = output / "screening.json"
    report = read(path) if path.is_file() else {}
    trial = report.get("variants", {}).get(variant)
    if trial is None or report.get("verdict") == "error":
        raise ValueError(f"Run screen with VARIANTS including {variant} before round")
    for side, screened_side in (("frontier", "frontier"), ("candidate", f"variant-{variant}")):
        if report["sha256"].get(screened_side) != registered["sha256"][side]:
            raise ValueError(f"{side} binary changed since screening. Run screen again.")
    return trial


def sample_round(args, output, frontier):
    extending = args.action == "extend"
    path = output / "verdict.json"
    old = read(path) if path.is_file() else {}
    if extending:
        verdict.validate_extend(old, MACHINE["load_policy"])
        variant = old["variant"]
    else:
        variant = required_variant()
        if old and (old["variant"] != variant or old["verdict"] not in ("void", "error")
                    or old.get("extend_used")):
            raise ValueError("This round already has a verdict")
    candidate = builds.candidate_for(args.work, output, variant)
    paths = {"frontier": binary(frontier), "candidate": binary(candidate), "gsim": args.gsim}
    designs = {"frontier": "complete", "candidate": "complete", "gsim": "gsim"}
    registered = registration(paths, designs)
    if old and any(old[key] != value for key, value in registered.items()):
        raise ValueError("Retry or extend requires the original simulator binaries")
    trial = checked_screen(output, variant, registered)
    explicit = os.environ.get("F51_TIER")
    tier = old.get("tier") or explicit
    c_ratio = None if tier else latest_c(args.work, registered)
    tier = verdict.choose_tier(tier, c_ratio, MACHINE)
    if explicit and explicit != tier:
        raise ValueError(f"Retry or extend requires TIER={tier}")
    report = {**registered, "variant": variant, "tier": tier, "cpu": args.cpu,
              "screening": trial, "batches": old.get("batches", []),
              "extend_used": extending}
    if trial["reject"]:
        publish(output, "verdict.json", {**report, "verdict": "reject", "reason": "screening_direction",
                                         "C": {"frontier": None, "candidate": None}, "summary": {}})
        return

    batches = report["batches"]
    batch_count = len(batches)
    order = verdict.round_order(tier, batch_count, extending=extending)
    try:
        measure(args, output, paths, designs, order, registered, batches,
                "extend" if extending else "perf")
        report.update(verdict.results(batches, tier, MACHINE, extending=extending))
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        if len(batches) > batch_count:
            batches[-1]["complete"] = False
        publish(output, "verdict.json", {**report, "verdict": "error", "error": str(error)})
        raise
    publish(output, "verdict.json", report)


def required_variant():
    variant = os.environ.get("F51_VARIANT", "")
    if not builds.NAME.fullmatch(variant):
        raise ValueError("Set VARIANT to a valid name")
    return variant


def configure(args):
    # F49 sampling uses this module-level workspace for raw logs and fresh copies.
    archive = builds.ROOT / "ptmp/firrtl-ingest/F49"
    sampling.WORK = args.work
    sampling.IDENTITY = archive / "identity.json"
    sampling.REFERENCES["complete"] = args.work / builds.REFERENCE / "coremark-50k.json"
    sampling.REFERENCES["gsim"] = archive / "gsim/coremark-50k.json"
    args.cpu = MACHINE["measurement_cpu"]
    args.lock = archive / f"locks/cpu{args.cpu}.lock"
    args.rtl = archive / "inputs/rtl-build"
    args.gsim = archive / "gsim/gsim-compile/emu"
    args.archive = archive


def check(work):
    import timing_check
    import verdict_check

    verdict_check.check(MACHINE)
    counts = dict.fromkeys(verdict.EVENTS, 100)
    batch = {"complete": True, "runs": [
        {"side": "frontier", "counts": counts},
        {"side": "variant-a", "counts": {**counts, "cycles:u": 90}},
        {"side": "variant-b", "counts": {**counts, "cycles:u": 110}},
    ]}
    expectations = parse_expect("cycles:u:down,b:instructions:u:down", ["a", "b"])
    screened = screening_results(batch, ["a", "b"], expectations)["variants"]
    assert screened["a"]["events"]["cycles:u"]["change_pct"] == -10
    assert not screened["a"]["reject"]
    assert screened["b"]["events"]["cycles:u"]["change_pct"] == 10
    assert screened["b"]["events"]["instructions:u"]["observed"] == "same"
    assert screened["b"]["reject"]
    print("PASS: F51 counter changes, global and per-variant screening expectations")
    timing_check.check_timing(work, MACHINE)
    builds.check_lifecycle(work)


def run(args, output):
    if args.action == "check":
        check(args.work)
        return

    frontier = builds.install_initial(args.work, args.archive.parent / "F50/complete",
                                      args.archive / "reference/complete")
    if args.action == "clock-start":
        print(f"Frontier {frontier}", flush=True)
    elif args.action in ("candidate", "regen"):
        cpus = sorted(os.sched_getaffinity(0) - {args.cpu})
        if not cpus:
            raise ValueError("No CPUs available for builds outside the measurement CPU")
        builds.build_candidate(
            args.work, output, required_variant(), regen=args.action == "regen", make=[args.make],
            emit_switches=os.environ.get("F51_EMIT_SWITCHES", ""),
            emu_optimize=os.environ.get("F51_EMU_OPTIMIZE", ""),
            make_vars={"PYTHON": args.python, "JOBS": args.jobs, "CPU": args.cpu,
                       "LOCK": args.lock, "BUILD_CPUS": ",".join(map(str, cpus))},
        )
    elif args.action == "screen":
        screen(args, output, frontier)
    elif args.action == "calibrate":
        calibrate(args, output, frontier)
    elif args.action == "baseline":
        baseline(args, output, frontier)
    elif args.action == "quiet-baseline":
        quiet_baseline(args, output, frontier)
    elif args.action in ("round", "extend"):
        sample_round(args, output, frontier)
    elif args.action == "promote":
        builds.promote(args.work, output, required_variant())
    elif args.action == "discard":
        builds.discard(args.work, output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=ACTIONS)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--make", required=True)
    parser.add_argument("--python", required=True)
    parser.add_argument("--jobs", type=int, required=True)
    args = parser.parse_args()
    round_id = os.environ.get("F51_ROUND") or ("check" if args.action == "check" else "")
    if not builds.NAME.fullmatch(round_id):
        parser.error("Set ROUND to a valid round name")
    args.work = args.work.resolve()
    output = shared.inside(args.work / "rounds" / round_id, args.work)
    configure(args)
    try:
        with timing.round_timing(output, args.action, MACHINE):
            with (nullcontext() if args.action == "check" else builds.lifecycle_lock(args.work)):
                run(args, output)
    except (KeyError, OSError, ValueError, subprocess.SubprocessError) as error:
        parser.exit(1, f"F51 {args.action}: {error}\n")


if __name__ == "__main__":
    main()

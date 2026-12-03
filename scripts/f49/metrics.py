"""Measure and compare F49's complete and single-clock simulators."""

import os

from f48 import gate as shared


WORK = shared.ROOT / "ptmp/firrtl-ingest/F49"
MODELS = ("complete", "single-clock")
WALL = "wall_s"
CYCLES = shared.CYCLES
COMPLETE_ENDPOINT = (73580, 49996, 50001, "0x80001312")
STAGE_RUNS = shared.STAGE_RUNS
STAGE_IMPROVEMENT_PCT = shared.STAGE_IMPROVEMENT_PCT
SINGLE_RUNS = 8
SINGLE_IMPROVEMENT_PCT = 0.5
REGRESSION_PCT = 0.5
P_MAX = 0.01


def hashes(paths):
    checksums = {}
    for side, path in paths.items():
        executable = path.resolve(strict=True)
        if not executable.is_file() or not os.access(executable, os.X_OK):
            raise ValueError(f"{side} emulator is missing or non-executable: {executable}")
        if side != "gsim" and (executable.parents[1] / "emu").resolve(strict=True) != executable:
            raise ValueError(f"{side} harness points to a different emulator: {executable}")
        checksums[side] = shared.digest(executable)
    if "gsim" in checksums and checksums["gsim"] != shared.GSIM_SHA256:
        raise ValueError(f"{paths['gsim']}: differs from the archived GSIM SHA-256")
    return checksums


def measure(args, output, paths, order, checksums, batches):
    rtl = args.rtl / "rtl/SimTop.sv"
    if not rtl.is_file():
        raise ValueError(f"Missing prebuilt XiangShan RTL: {rtl}")
    resolved = {side: path.resolve(strict=True) for side, path in paths.items()}
    endpoints = {}
    for side in paths:
        if side == "complete" or side.startswith("complete-"):
            endpoints[side] = COMPLETE_ENDPOINT
        elif side in ("gsim", "single-clock") or side.startswith("single-clock-"):
            endpoints[side] = None
        else:
            raise ValueError(f"Unknown measurement side: {side}")

    def verify_inputs():
        if any(path.resolve(strict=True) != resolved[side] for side, path in paths.items()):
            raise ValueError("Simulator paths changed during measurement")
        if hashes(resolved) != checksums:
            raise ValueError("Simulator binaries differ from the registered measurement inputs")

    shared.measure_order(args, output, resolved, order, batches, verify_inputs, verify_inputs,
                         workspace=WORK, endpoints=endpoints)


def summarize(batches, sides):
    summary = shared.summarize(batches, sides)
    for side in sides:
        rows = [row for batch in batches if batch["complete"]
                for row in batch["runs"] if row["side"] == side]
        summary[side][WALL]["values"] = [row[WALL] for row in rows]
        for event in shared.EVENTS:
            summary[side][event]["values"] = [row["counts"][event] for row in rows]
    return summary


def ratio(lhs, rhs, metric):
    return {stat: lhs[metric][stat] / rhs[metric][stat] for stat in ("mean", "median")}


def baseline(args, output, paths):
    if args.runs < 1:
        raise ValueError("RUNS must be positive")
    sides = (*MODELS, "gsim")
    steps, batches = [], []
    report = shared.inside(output / "baseline.json", WORK)
    if report.exists():
        raise ValueError(f"Baseline already exists: {report}")
    with shared.step(output, "baseline", steps, workspace=WORK):
        checksums = hashes(paths)
        order = shared.run_order(sides, args.runs)
        measure(args, output, paths, order, checksums, batches)
        summary = summarize(batches, sides)
    comparisons = {
        "complete_over_single_clock": ("complete", "single-clock"),
        "complete_over_gsim": ("complete", "gsim"),
        "single_clock_over_gsim": ("single-clock", "gsim"),
    }
    ratios = {name: {metric: ratio(summary[lhs], summary[rhs], metric)
                     for metric in (WALL, CYCLES)}
              for name, (lhs, rhs) in comparisons.items()}
    shared.publish(report, {"cpu": args.cpu, "launch": shared.launch_metadata(),
                            "primary_metric": WALL, "fresh_copies_used": True,
                            "runs_per_side": args.runs, "sha256": checksums,
                            "binaries": {side: str(path) for side, path in paths.items()},
                            "batches": batches, "summary": summary, "ratios": ratios,
                            "R": ratios["complete_over_single_clock"][WALL], "steps": steps},
                   workspace=WORK)
    print(report)


def round_order(stage, single_changed):
    complete = ("complete-frontier", "complete-candidate")
    single = ("single-clock-frontier", "single-clock-candidate")
    runs = STAGE_RUNS[stage]
    if not single_changed:
        return shared.run_order((*complete, single[0]), runs)
    return (shared.run_order(complete + single, runs)
            + shared.run_order(single, SINGLE_RUNS - runs))


def assess(frontier, candidate, stage):
    comparison = {"frontier": frontier, "candidate": candidate,
                  "unchanged": candidate is None, "regressed": False,
                  "wall_mean_and_median_lower": False, "wall_improved": False,
                  "cycles_mean_lower": None, "mann_whitney": None, "deltas": None}
    if candidate is None:
        comparison["result"] = "unchanged"
        return comparison

    before, after = frontier[WALL], candidate[WALL]
    rank_test = shared.mann_whitney(after["values"], before["values"])
    p_value = rank_test["p_two_sided"]
    wall_lower = all(after[stat] < before[stat] for stat in ("mean", "median"))
    wall_improved = shared.judge(before, after, stage, True, True, p_value) == "accept"
    cycles_lower = candidate[CYCLES]["mean"] < frontier[CYCLES]["mean"]
    regressed = (all(after[stat] * 100 >= before[stat] * (100 + REGRESSION_PCT)
                     for stat in ("mean", "median"))
                 or (after["mean"] > before["mean"] and p_value <= P_MAX))
    deltas = {}
    for metric in frontier:
        deltas[metric] = {}
        for stat in ("mean", "median"):
            reference = frontier[metric][stat]
            delta = candidate[metric][stat] - reference
            deltas[metric][stat] = {"absolute": delta,
                                    "pct": 100 * delta / reference if reference else None}

    result = "ambiguous"
    if regressed:
        result = "regressed"
    elif wall_improved and cycles_lower:
        result = "improved"
    comparison.update(result=result, regressed=regressed,
                      wall_mean_and_median_lower=wall_lower, wall_improved=wall_improved,
                      cycles_mean_lower=cycles_lower, mann_whitney=rank_test, deltas=deltas)
    return comparison


def results(batches, stage, driver, single_changed, partition_ok, correctness_ok):
    sides = ("complete-frontier", "complete-candidate", "single-clock-frontier")
    if single_changed:
        sides += ("single-clock-candidate",)
    summary = summarize(batches, sides)
    models = {
        "complete": assess(summary["complete-frontier"], summary["complete-candidate"], stage),
        "single-clock": assess(summary["single-clock-frontier"],
                              summary.get("single-clock-candidate"), "C"),
    }
    r = {"frontier": ratio(models["complete"]["frontier"], models["single-clock"]["frontier"], WALL),
         "candidate": ratio(models["complete"]["candidate"],
                            models["single-clock"]["candidate"] or models["single-clock"]["frontier"], WALL)}
    if (not (partition_ok and correctness_ok)
            or any(model["regressed"] for model in models.values())
            or not models[driver]["wall_mean_and_median_lower"]):
        verdict = "reject"
    elif any(model["result"] == "improved" for model in models.values()):
        verdict = "accept"
    else:
        verdict = "ambiguous"
    return {"verdict": verdict, "models": models, "primary_metric": WALL, "R": r}


def check():
    def rows(side, walls, cycles):
        return [{"side": side, WALL: wall, "counts": dict.fromkeys(shared.EVENTS, cycles)}
                for wall in walls]

    def batch(complete, single, cycles, count=8):
        samples = (rows("complete-frontier", (100.0,) * count, 1000)
                   + rows("complete-candidate", complete, cycles)
                   + rows("single-clock-frontier", (50.0,) * count, 500))
        if single is not None:
            samples += rows("single-clock-candidate", single, 490)
        return {"complete": True, "runs": samples}

    cases = (
        ("clean accept", "accept", (97.0,) * 8, (50.0,) * 8, 970, "complete", True, True),
        ("single-clock regression", "reject", (97.0,) * 8, (50.4,) * 8, 970, "complete", True, True),
        ("significant mean-only regression", "reject", (97.0,) * 8, (50.2,) * 8, 970, "complete", True, True),
        ("complete median misses threshold", "ambiguous", (94.0,) * 3 + (99.0,) * 5,
         (50.0,) * 8, 970, "complete", True, True),
        ("complete median equals frontier", "reject", (94.0,) * 3 + (100.0,) * 5,
         (50.0,) * 8, 970, "complete", True, True),
        ("cycles fail cross-check", "ambiguous", (97.0,) * 8, (50.0,) * 8, 1000, "complete", True, True),
        ("single-clock drives accept", "accept", (100.0,) * 8, (49.5,) * 8, 1000, "single-clock", True, True),
        ("single-clock unchanged", "accept", (97.0,) * 8, None, 970, "complete", True, True),
        ("correctness fails", "reject", (97.0,) * 8, (50.0,) * 8, 970, "complete", True, False),
        ("partition fails", "reject", (97.0,) * 8, (50.0,) * 8, 970, "complete", False, True),
    )
    for name, expected, complete, single, cycles, driver, partition_ok, correctness_ok in cases:
        report = results([batch(complete, single, cycles)], "A", driver, single is not None,
                         partition_ok, correctness_ok)
        if report["verdict"] != expected:
            raise ValueError(f"{name}: expected {expected}, got {report['verdict']}")
        unchanged = single is None
        if report["models"]["single-clock"]["unchanged"] != unchanged:
            raise ValueError(f"{name}: unexpected single-clock unchanged status")
        if unchanged and report["R"]["candidate"] != {"mean": 97 / 50, "median": 97 / 50}:
            raise ValueError(f"{name}: expected candidate R to use the single-clock frontier")

    first = batch((97.0,) * 4, None, 970, count=4)
    initial = results([first], "A", "complete", False, True, True)
    extended = results([first, first], "A", "complete", False, True, True)
    if (initial["verdict"] != "ambiguous" or extended["verdict"] != "accept"
            or len(extended["models"]["complete"]["candidate"][WALL]["values"]) != 8):
        raise ValueError("Expected a stage A result to use the combined samples after extension")

    for stage, count in STAGE_RUNS.items():
        for changed in (False, True):
            order = round_order(stage, changed)
            sweep = ("complete-frontier", "complete-candidate", "single-clock-frontier")
            if changed:
                sweep += ("single-clock-candidate",)
            if order[:2 * len(sweep)] != sweep + sweep[::-1]:
                raise ValueError(f"Unexpected interleaving for stage {stage}: {order}")
            for side in sweep:
                expected = SINGLE_RUNS if changed and side.startswith("single-clock") else count
                if order.count(side) != expected:
                    raise ValueError(f"Unexpected stage {stage} run count for {side}: {order}")
    print(f"PASS: {len(cases)} F49 verdict cases, extension and interleaving")

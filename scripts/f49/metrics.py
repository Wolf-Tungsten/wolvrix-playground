"""Summarize F49 performance measurements and evaluate the gate rules."""

import statistics

from f48 import gate as shared
from machine import load as load_machine
from sampling import WORK, hashes, reference_endpoint, side_model


MODELS = ("single-clock", "complete")
WALL = "wall_s"
CYCLES = shared.CYCLES
MACHINE = load_machine()
SCREEN_EVENTS = tuple(event for event in shared.EVENTS if event != CYCLES) + (MACHINE["icache_fill_event"],)
WALL_EVENTS = (CYCLES, *SCREEN_EVENTS)
STAGE_RUNS = {stage: config["runs"] for stage, config in MACHINE["stages"].items()}
P_MAX = 0.01
RATIOS = {"S": ("single-clock", "gsim"), "C": ("complete", "gsim"),
          "R": ("complete", "single-clock")}


def measure(args, output, paths, order, checksums, batches):
    """Retain the F49 attribution workflow's paired base-counter measurement."""
    rtl = args.rtl / "rtl/SimTop.sv"
    if not rtl.is_file():
        raise ValueError(f"Missing prebuilt XiangShan RTL: {rtl}")
    resolved = {side: path.resolve(strict=True) for side, path in paths.items()}
    endpoints = {side: reference_endpoint(side_model(side)) for side in paths}

    def verify_inputs():
        if any(path.resolve(strict=True) != resolved[side] for side, path in paths.items()):
            raise ValueError("Simulator paths changed during measurement")
        if hashes(resolved) != checksums:
            raise ValueError("Simulator binaries differ from the registered measurement inputs")

    shared.measure_order(args, output, resolved, order, batches, verify_inputs, verify_inputs,
                         workspace=WORK, endpoints=endpoints)


def summarize(batches, sides, events=shared.EVENTS):
    summary = {}
    for side in sides:
        rows = [row for batch in batches if batch["complete"] and not batch.get("void")
                for row in batch["runs"] if row["side"] == side]
        if not rows:
            continue
        values = {event: [row["counts"][event] for row in rows] for event in events}
        values[WALL] = [row[WALL] for row in rows]
        summary[side] = {}
        for metric, numbers in values.items():
            mean, low, high = statistics.mean(numbers), min(numbers), max(numbers)
            summary[side][metric] = {"mean": mean, "median": statistics.median(numbers),
                                     "min": low, "max": high, "spread": high - low,
                                     "spread_pct": 100 * (high - low) / mean if mean else None,
                                     "values": numbers}
    return summary


def ratio(lhs, rhs, metric):
    if lhs is None or rhs is None:
        return None
    return {stat: lhs[metric][stat] / rhs[metric][stat] if rhs[metric][stat] else None
            for stat in ("mean", "median")}


def compare_to_gsim(summary):
    ratios = {name: {metric: ratio(summary.get(lhs), summary.get(rhs), metric)
                     for metric in (WALL, *WALL_EVENTS)}
              for name, (lhs, rhs) in RATIOS.items()}
    gsim = summary.get("gsim")
    rank_tests = {model: shared.mann_whitney(summary[model][WALL]["values"], gsim[WALL]["values"])
                  if gsim is not None and model in summary else None for model in MODELS}
    return {**{name: ratios[name][WALL] for name in RATIOS},
            "ratios": ratios, "mann_whitney_vs_gsim": rank_tests}


def stage_for(ratios):
    def worst(name):
        values = ratios.get(name)
        if values is None or any(values[stat] is None for stat in ("mean", "median")):
            return None
        return max(values["mean"], values["median"])

    single, complete = worst("S"), worst("C")
    if single is None and complete is None:
        return None
    if (single is not None and single > 1.25) or (complete is not None and complete > 2.0):
        return "A"
    if (single is not None and single >= 1.05) or (complete is not None and complete >= 1.30):
        return "B"
    if single is not None and complete is not None and single <= 0.98 and complete <= 1.10:
        return "D"
    return "C"


def validate_stage(stage, baseline):
    expected = baseline.get("stage")
    if expected not in STAGE_RUNS:
        raise ValueError("The latest baseline has no usable stage. Run baseline first.")
    if stage != expected:
        raise ValueError(f"Stage {stage} differs from the latest baseline stage {expected}")
    return expected


def acceptance_threshold(stage, machine=None):
    if machine is None:
        machine = MACHINE
    noise = machine["noise_floor_pct"]
    if noise is None:
        raise ValueError("noise_floor_pct is null. Run R00e before round or extend.")
    stage_limit = machine["stages"][stage]["improvement_pct"]
    if stage_limit is None:
        raise ValueError(f"Stage {stage} is for confirmation. It has no candidate improvement threshold.")
    return max(stage_limit, 2 * noise)


def mark_sentinel(batch, limit_pct):
    walls = [row[WALL] for row in batch["runs"] if row["side"] == "gsim"]
    if not batch["complete"] or not walls or min(walls) <= 0:
        raise ValueError("The GSIM sentinel needs a complete batch with positive wall times")
    spread = 100 * (max(walls) - min(walls)) / statistics.mean(walls)
    void = limit_pct is not None and spread > limit_pct
    batch["sentinel"] = {"spread_pct": spread, "limit_pct": limit_pct}
    batch["void"] = void
    return void


def baseline_results(batches, sides):
    summary = summarize(batches, sides, events=WALL_EVENTS)
    report = compare_to_gsim(summary)
    report.update(summary=summary, stage=stage_for(report),
                  void_batches=[batch for batch in batches if batch.get("void")])
    return report


def assess(frontier, candidate, threshold, noise, state):
    comparison = {"frontier": frontier, "candidate": candidate,
                  "unchanged": state == "unchanged", "regressed": False,
                  "wall_mean_and_median_lower": False, "wall_improved": False,
                  "cycles_mean_lower": None, "mann_whitney": None, "deltas": None}
    if state != "changed":
        comparison["result"] = state
        return comparison
    if frontier is None or candidate is None:
        comparison["result"] = "unsampled"
        return comparison

    before, after = frontier[WALL], candidate[WALL]
    rank_test = shared.mann_whitney(after["values"], before["values"])
    p_value = rank_test["p_two_sided"]
    stats = ("mean", "median")
    wall_lower = all(after[stat] < before[stat] for stat in stats)
    wall_improved = (wall_lower and p_value <= P_MAX
                     and all(after[stat] * 100 <= before[stat] * (100 - threshold) for stat in stats))
    cycles_lower = candidate[CYCLES]["mean"] < frontier[CYCLES]["mean"]
    regressed = (all(after[stat] > before[stat]
                     and after[stat] * 100 >= before[stat] * (100 + noise) for stat in stats)
                 or (after["mean"] > before["mean"] and p_value <= P_MAX))
    deltas = {}
    for metric in frontier:
        deltas[metric] = {}
        for stat in stats:
            reference = frontier[metric][stat]
            delta = candidate[metric][stat] - reference
            deltas[metric][stat] = {"absolute": delta,
                                    "pct": 100 * delta / reference if reference else None}

    if regressed:
        result = "regressed"
    elif not wall_lower:
        result = "reject"
    elif wall_improved and cycles_lower:
        result = "improved"
    else:
        result = "ambiguous"
    comparison.update(result=result, regressed=regressed,
                      wall_mean_and_median_lower=wall_lower, wall_improved=wall_improved,
                      cycles_mean_lower=cycles_lower, mann_whitney=rank_test, deltas=deltas)
    return comparison


def results(batches, stage, states, partition_ok, correctness_ok, machine=None):
    if machine is None:
        machine = MACHINE
    threshold = acceptance_threshold(stage, machine)
    noise = machine["noise_floor_pct"]
    sides = tuple(dict.fromkeys(row["side"] for batch in batches for row in batch["runs"]))
    summary = summarize(batches, sides, events=WALL_EVENTS)
    models = {model: assess(summary.get(f"{model}-frontier"), summary.get(f"{model}-candidate"),
                           threshold, noise, states.get(model, "absent")) for model in MODELS}
    comparisons = {}
    for snapshot in ("frontier", "candidate"):
        measurements = {model: stats[snapshot] or (stats["frontier"] if stats["unchanged"] else None)
                        for model, stats in models.items()}
        measurements["gsim"] = summary.get("gsim")
        comparisons[snapshot] = compare_to_gsim({side: stats for side, stats in measurements.items()
                                                 if stats is not None})

    void_batches = [batch for batch in batches if batch.get("void")]
    if batches and batches[-1].get("void"):
        verdict = "void"
    elif not (partition_ok and correctness_ok) or any(model["regressed"] for model in models.values()):
        verdict = "reject"
    elif any(model["result"] == "improved" for model in models.values()):
        verdict = "accept"
    elif any(model["result"] == "ambiguous" for model in models.values()):
        verdict = "ambiguous"
    else:
        verdict = "reject"
    comparison_columns = {key: {snapshot: comparison[key] for snapshot, comparison in comparisons.items()}
                          for key in ("S", "C", "R", "ratios", "mann_whitney_vs_gsim")}
    return {**comparison_columns, "verdict": verdict, "summary": summary, "models": models,
            "primary_metric": WALL, "acceptance_threshold_pct": threshold, "void_batches": void_batches}


def parse_expect(text):
    expectations = []
    seen = set()
    for entry in text.split(",") if text else ():
        model, _, event_direction = entry.strip().partition(":")
        event, _, direction = event_direction.rpartition(":")
        if model not in MODELS or event not in SCREEN_EVENTS or direction not in ("up", "down"):
            raise ValueError(f"Invalid EXPECT entry {entry!r}. Use MODEL:EVENT:up or MODEL:EVENT:down.")
        if (model, event) in seen:
            raise ValueError(f"Duplicate EXPECT entry for {model}:{event}")
        seen.add((model, event))
        expectations.append({"side": model, "event": event, "direction": direction})
    return expectations


def screening_results(batch, expectations, states):
    if not batch["complete"]:
        raise ValueError("Screening batch is incomplete")
    counters = {row["side"]: row["counts"] for row in batch["runs"]}
    ratios = {}
    for model in MODELS:
        ratios[model] = None
        if states.get(model) != "changed":
            continue
        before, after = counters[f"{model}-frontier"], counters[f"{model}-candidate"]
        ratios[model] = {event: after[event] / before[event] if before[event] else None
                         for event in SCREEN_EVENTS}

    comparisons = []
    for expectation in expectations:
        model, event, direction = (expectation[key] for key in ("side", "event", "direction"))
        if ratios[model] is None:
            comparisons.append({**expectation, "observed": None, "opposite": False})
            continue
        before = counters[f"{model}-frontier"][event]
        after = counters[f"{model}-candidate"][event]
        observed = "down" if after < before else "up" if after > before else "same"
        comparisons.append({**expectation, "observed": observed,
                            "opposite": observed not in ("same", direction)})
    return {"batch": batch, "ratios": ratios, "expectations": comparisons,
            "reject": any(comparison["opposite"] for comparison in comparisons)}

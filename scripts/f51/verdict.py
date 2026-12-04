"""Plan complete-model sampling and apply the F51 decision rules."""

from collections import Counter

import metrics
import sampling


SIDES = ("frontier", "candidate", "gsim")
EVENTS = metrics.WALL_EVENTS
TIERS = {"light": (3, 3, 2), "standard": (5, 5, 5)}


def choose_tier(explicit_tier, c_ratio, machine):
    if explicit_tier:
        if explicit_tier not in TIERS:
            raise ValueError(f"Unknown F51 tier: {explicit_tier}")
        return explicit_tier
    if c_ratio and max(c_ratio["mean"], c_ratio["median"]) <= machine["standard_at_or_below_c"]:
        return "standard"
    return "light"


def round_order(tier, batch_index=0, *, extending=False):
    if extending:
        return sampling.run_order(SIDES, 2, batch_index)
    if tier == "light":
        frontier, candidate, gsim = SIDES
        if batch_index % 2:
            frontier, candidate = candidate, frontier
        return [frontier, candidate, gsim, candidate, frontier, gsim, frontier, candidate]
    return sampling.run_order(SIDES, TIERS[tier][0], batch_index)


def baseline_order(runs=3):
    if runs < 1:
        raise ValueError("RUNS must be positive")
    # Place GSIM at equal distances from the beginning and end of the baseline.
    edge = ["frontier"] * (runs // 3)
    middle = ["frontier"] * (runs - 2 * len(edge))
    return edge + ["gsim"] + middle + ["gsim"] + edge


def _mark_batch(batch, counts, machine):
    observed = Counter(row["side"] for row in batch["runs"])
    if observed != counts or not batch["complete"]:
        raise ValueError(f"Expected a complete batch with {dict(counts)} readings, got {dict(observed)}")
    metrics.mark_sentinel(batch, machine["sentinel_spread_limit_pct"])


def _c_ratio(summary, side):
    return metrics.ratio(summary.get(side), summary.get("gsim"), metrics.WALL)


def _light(frontier, candidate, threshold):
    before, after = frontier[metrics.WALL], candidate[metrics.WALL]
    mean_lower = after["mean"] < before["mean"]
    runs_separated = after["max"] < before["min"]
    mean_improved = after["mean"] * 100 <= before["mean"] * (100 - threshold)
    cycles_lower = candidate[metrics.CYCLES]["mean"] < frontier[metrics.CYCLES]["mean"]
    if not mean_lower:
        verdict = "reject"
    elif runs_separated and mean_improved and cycles_lower:
        verdict = "accept"
    else:
        verdict = "ambiguous"
    return verdict, {"wall_mean_lower": mean_lower, "wall_runs_separated": runs_separated,
                     "wall_mean_at_threshold": mean_improved, "cycles_mean_lower": cycles_lower}


def results(batches, tier, machine, *, extending=False):
    if not batches:
        raise ValueError("No F51 measurement batch")
    counts = dict(zip(SIDES, (2, 2, 2) if extending else TIERS[tier]))
    _mark_batch(batches[-1], counts, machine)
    summary = metrics.summarize(batches, SIDES, events=EVENTS)
    c_ratio = {side: _c_ratio(summary, side) for side in ("frontier", "candidate")}
    stage = metrics.stage_for({"C": c_ratio["frontier"]})
    if tier == "light":
        threshold = machine["noise_floor_pct"] if extending else machine["light_improvement_pct"]
    else:
        # A void first batch has no usable C. Both calibrated F51 tiers exceed the F49 stage limits.
        threshold = metrics.acceptance_threshold(stage or "A", {**metrics.MACHINE, **machine})
    detail = {}
    if batches[-1]["void"]:
        verdict = "void"
    elif tier == "light":
        verdict, detail = _light(summary["frontier"], summary["candidate"], threshold)
    else:
        detail = metrics.assess(summary["frontier"], summary["candidate"],
                                threshold, machine["noise_floor_pct"], "changed")
        verdict = {"improved": "accept", "regressed": "reject"}.get(detail["result"], detail["result"])
        detail = {key: value for key, value in detail.items() if key not in ("frontier", "candidate")}
    report = {"verdict": verdict, "tier": tier, "stage": stage, "C": c_ratio, "summary": summary,
              "acceptance_threshold_pct": threshold, "noise_floor_pct": machine["noise_floor_pct"],
              "p_max": metrics.P_MAX if tier == "standard" else None, "comparison": detail,
              "void_batches": [batch for batch in batches if batch.get("void")],
              "extend_used": extending}
    if extending and verdict == "ambiguous":
        report.update(verdict="discard", reason="ambiguous_after_extend")
    elif extending and tier == "light" and verdict == "reject":
        report.update(verdict="discard", reason="wall_mean_not_lower_after_extend")
    return report


def validate_extend(report):
    if report.get("extend_used") or report.get("verdict") != "ambiguous":
        raise ValueError("Extend is only available once after an ambiguous round")
    valid = [batch for batch in report["batches"] if batch["complete"] and not batch.get("void")]
    if len(valid) != 1:
        raise ValueError("Extend requires exactly one valid original batch")


def baseline_results(batch, machine):
    runs = sum(side == "frontier" for side in batch["order"])
    if runs < 1:
        raise ValueError("Baseline needs at least one frontier reading")
    _mark_batch(batch, {"frontier": runs, "gsim": 2}, machine)
    summary = metrics.summarize([batch], ("frontier", "gsim"), events=EVENTS)
    c_ratio = _c_ratio(summary, "frontier")
    return {"verdict": "void" if batch["void"] else "valid", "C": c_ratio, "summary": summary,
            "tier": choose_tier(None, c_ratio, machine) if c_ratio else None,
            "batch": batch}

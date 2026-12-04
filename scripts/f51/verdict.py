"""Plan complete-model sampling and apply the F51 decision rules."""

from collections import Counter
from statistics import median

import metrics
import sampling


SIDES = ("frontier", "candidate", "gsim")
AA_SIDES = ("frontier-a", "frontier-b")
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


def baseline_order(runs=3, gsim_runs=2):
    if min(runs, gsim_runs) < 1:
        raise ValueError("RUNS and GSIM_RUNS must be positive")
    if gsim_runs != 2:
        if runs == gsim_runs:
            return sampling.run_order(("frontier", "gsim"), runs)
        edge = ["frontier" if runs > gsim_runs else "gsim"] * abs(runs - gsim_runs)
        paired = sampling.run_order(("frontier", "gsim"), min(runs, gsim_runs))
        return edge[:len(edge) // 2] + list(paired) + edge[len(edge) // 2:]
    # Place GSIM at equal distances from the beginning and end of the baseline.
    edge = ["frontier"] * (runs // 3)
    middle = ["frontier"] * (runs - 2 * len(edge))
    return edge + ["gsim"] + middle + ["gsim"] + edge


def _position_rows(batch):
    if "position_order" not in batch:
        # Older batches took one measurement per copy.
        return {position: [row] for position, row in enumerate(batch["runs"])}
    order, repeats = batch["position_order"], batch["position_repeats"]
    schedule = sampling.position_schedule(order, repeats)
    if [(row["load"]["position"], row["side"]) for row in batch["runs"]] != schedule:
        raise ValueError("Runs differ from the planned load positions")
    positions = {position: [] for position in range(len(order))}
    for row in batch["runs"]:
        positions[row["load"]["position"]].append(row)
    identities = set()
    for rows in positions.values():
        files = {(row["load"]["device"], row["load"]["inode"]) for row in rows}
        if len(files) != 1 or identities & files:
            raise ValueError("Each position needs one distinct executable copy")
        identities.update(files)
    return positions


def summarize(batches, sides):
    reduced = []
    for batch in batches:
        if not batch["complete"] or batch.get("void"):
            continue
        rows = [{"side": position[0]["side"],
                 metrics.WALL: median(row[metrics.WALL] for row in position),
                 "counts": {event: median(row["counts"][event] for row in position) for event in EVENTS}}
                for position in _position_rows(batch).values()]
        reduced.append({**batch, "runs": rows})
    return metrics.summarize(reduced, sides, events=EVENTS)


def _validate_batch(batch, counts):
    observed = Counter(batch.get("position_order", batch["order"]))
    if observed != counts or not batch["complete"]:
        raise ValueError(f"Expected a complete batch with {dict(counts)} positions, got {dict(observed)}")
    if [row["side"] for row in batch["runs"]] != batch["order"]:
        raise ValueError("Runs differ from the planned order")


def _mark_batch(batch, counts, machine):
    _validate_batch(batch, counts)
    # Keep the run-level sentinel sensitive to spikes inside a position.
    metrics.mark_sentinel(batch, machine["sentinel_spread_limit_pct"])


def noise_calibration(batches, runs):
    if not batches:
        raise ValueError("A/A calibration needs at least one batch")
    readings = []
    for batch in batches:
        _validate_batch(batch, dict.fromkeys(AA_SIDES, runs))
        summary = summarize([batch], AA_SIDES)
        first, second = (summary[side][metrics.WALL] for side in AA_SIDES)
        if min(first["min"], second["min"]) <= 0:
            raise ValueError("A/A calibration needs positive wall times")
        differences = {stat: 200 * abs(first[stat] - second[stat]) / (first[stat] + second[stat])
                       for stat in ("mean", "median")}
        readings.append({"summary": summary, "wall_difference_pct": differences})
    floor = max(max(row["wall_difference_pct"].values()) for row in readings)
    return {"noise_floor_pct": floor, "light_improvement_pct": 2 * floor, "readings": readings}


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
    summary = summarize(batches, SIDES)
    c_ratio = {side: _c_ratio(summary, side) for side in ("frontier", "candidate")}
    stage = metrics.stage_for({"C": c_ratio["frontier"]})
    if tier == "light":
        threshold = machine["noise_floor_pct"] if extending else machine["light_improvement_pct"]
    else:
        # A void first batch has no usable C.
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


def validate_extend(report, load_policy=None):
    if report.get("extend_used") or report.get("verdict") != "ambiguous":
        raise ValueError("Extend is only available once after an ambiguous round")
    valid = [batch for batch in report["batches"] if batch["complete"] and not batch.get("void")]
    if len(valid) != 1:
        raise ValueError("Extend requires exactly one valid original batch")
    if load_policy is not None and valid[0].get("load_policy") != load_policy:
        raise ValueError("Extend requires the same load policy as the original batch")


def baseline_results(batch, machine, runs=None, gsim_runs=2):
    if runs is None:
        runs = batch.get("position_order", batch["order"]).count("frontier")
    if min(runs, gsim_runs) < 1:
        raise ValueError("Baseline needs at least one position on each side")
    _mark_batch(batch, {"frontier": runs, "gsim": gsim_runs}, machine)
    summary = summarize([batch], ("frontier", "gsim"))
    c_ratio = _c_ratio(summary, "frontier")
    return {"verdict": "void" if batch["void"] else "valid", "C": c_ratio, "summary": summary,
            "tier": choose_tier(None, c_ratio, machine) if c_ratio else None,
            "batch": batch}

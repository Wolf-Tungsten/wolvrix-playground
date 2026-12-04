"""Synthetic checks for the F51 sampling and decision rules."""

from collections import Counter
import math

import metrics
import sampling
import verdict


def batch(frontier, candidate, gsim, *, cycles=None):
    readings = {"frontier": frontier, "candidate": candidate, "gsim": gsim}
    rows = []
    for side, samples in readings.items():
        for wall in samples:
            counts = {event: 1000 for event in verdict.EVENTS}
            counts[metrics.CYCLES] = cycles[side] if cycles and side in cycles else round(wall * 1000)
            rows.append({"side": side, "counts": counts, metrics.WALL: wall})
    return {"complete": True, "order": [row["side"] for row in rows], "runs": rows}


def check_positions():
    order = ["frontier-a", "frontier-b"] * 3
    repeats = [2, 2, 2, 2, 1, 1]
    schedule = sampling.position_schedule(order, repeats)
    assert [position for position, _ in schedule] == [0, 1, 2, 3, 4, 5, 3, 2, 1, 0]
    samples = [[90, 110], [98, 102], [101, 103], [103, 105], [110], [103]]
    rows = []
    for position, side in schedule:
        wall = samples[position].pop(0)
        rows.append({"side": side, metrics.WALL: wall,
                     "counts": dict.fromkeys(verdict.EVENTS, wall * 1000),
                     "load": {"position": position, "device": 1, "inode": position + 100}})
    first = {"complete": True, "position_order": order, "position_repeats": repeats,
             "order": [row["side"] for row in rows], "runs": rows}
    second = {**first, "runs": [{**row, metrics.WALL: row[metrics.WALL] -
                               (6 if row["side"] == "frontier-b" else 0)} for row in rows]}
    report = verdict.noise_calibration([first, second], 3)
    stats = report["readings"][0]["summary"]["frontier-a"][metrics.WALL]
    assert stats["values"] == [100, 102, 110]
    assert stats["mean"] == 104 and stats["median"] == 102 and stats["spread"] == 10
    assert math.isclose(report["noise_floor_pct"], 200 * (104 - (307 / 3 - 6)) / (104 + (307 / 3 - 6)))
    assert report["light_improvement_pct"] == 2 * report["noise_floor_pct"]
    wrong_file = {**rows[-1], "load": {**rows[-1]["load"], "inode": 101}}
    try:
        verdict.noise_calibration([{**first, "runs": [*rows[:-1], wrong_file]}], 3)
    except ValueError:
        pass
    else:
        raise AssertionError("A position with two executable inodes was accepted")
    print("F51 load position reuse, equal weighting and A/A calibration passed")


def check(machine):
    check_positions()
    assert 0 <= machine["noise_floor_pct"] < 50
    assert machine["light_improvement_pct"] == 2 * machine["noise_floor_pct"]
    # Keep the decision examples independent of the host's measured noise.
    machine = {**machine, "noise_floor_pct": 3.21, "light_improvement_pct": 6.42}
    assert verdict.choose_tier(None, {"mean": 1.30, "median": 1.29}, machine) == "standard"
    assert verdict.choose_tier(None, {"mean": 1.29, "median": 1.31}, machine) == "light"
    assert verdict.choose_tier("standard", None, machine) == "standard"
    assert verdict.choose_tier("light", {"mean": 1.2, "median": 1.2}, machine) == "light"
    for tier, counts in verdict.TIERS.items():
        order = verdict.round_order(tier)
        assert Counter(order) == dict(zip(verdict.SIDES, counts))
        assert Counter(verdict.round_order(tier, 1, extending=True)) == dict.fromkeys(verdict.SIDES, 2)
    order = verdict.round_order("light")
    model_order = [side for side in order if side != "gsim"]
    assert model_order[:2] == model_order[2:4][::-1] == model_order[4:]
    for runs in (1, 2, 3, 8):
        order = verdict.baseline_order(runs)
        assert Counter(order) == {"frontier": runs, "gsim": 2}
        if runs > 1:
            assert order.index("gsim") + 1 != order.index("gsim", order.index("gsim") + 1)
    assert Counter(verdict.baseline_order(3, 3)) == {"frontier": 3, "gsim": 3}
    print("F51 sampling orders and tier boundary passed")

    frontier = [100, 101, 102]
    good = [91, 92, 93]
    gsim = [24, 25]

    def light(candidate, **kwargs):
        return verdict.results([batch(frontier, candidate, gsim, **kwargs)], "light", machine)

    accepted = light(good)
    assert accepted["verdict"] == "accept"
    assert accepted["acceptance_threshold_pct"] == machine["light_improvement_pct"]
    assert accepted["summary"]["candidate"][metrics.WALL]["values"] == good
    assert accepted["C"]["candidate"]["mean"] == 92 / 24.5
    assert accepted["C"]["frontier"]["median"] == 101 / 24.5
    assert light([98, 99, 99.5])["verdict"] == "ambiguous"
    assert light([80, 81, 100])["verdict"] == "ambiguous"
    assert light([63, 103, 104])["verdict"] == "ambiguous"
    assert light(good, cycles={"candidate": 101000})["verdict"] == "ambiguous"
    assert light([100, 101, 102])["verdict"] == "reject"
    boundary = 100 - machine["light_improvement_pct"]
    assert verdict.results([batch([100] * 3, [boundary] * 3, gsim)], "light", machine)["verdict"] == "accept"
    print("F51 light verdict, threshold and summary passed")

    standard_frontier = [100, 101, 102, 103, 104]
    standard_gsim = [88, 88, 89, 89, 90]

    def standard(candidate, **kwargs):
        return verdict.results([batch(standard_frontier, candidate, standard_gsim, **kwargs)],
                               "standard", machine)

    accepted = standard([90, 91, 92, 93, 94])
    assert accepted["verdict"] == "accept" and accepted["stage"] == "C"
    assert accepted["acceptance_threshold_pct"] == max(1, 2 * machine["noise_floor_pct"])
    assert math.isclose(accepted["comparison"]["mann_whitney"]["p_two_sided"], 2 / 252)
    assert standard([80, 81, 82, 83, 100])["verdict"] == "ambiguous"
    assert standard([97, 97, 97, 98, 98])["verdict"] == "ambiguous"
    assert standard([90, 91, 92, 93, 94], cycles={"candidate": 103000})["verdict"] == "ambiguous"
    assert standard([70, 71, 102, 103, 104])["verdict"] == "reject"
    assert standard([104, 105, 106, 107, 108])["verdict"] == "reject"
    low_noise = {**machine, "noise_floor_pct": 0.2}
    stage_a_batch = batch([100] * 5, [98] * 5, [40] * 5)
    stage_a = verdict.results([stage_a_batch], "standard", low_noise)
    assert stage_a["stage"] == "A" and stage_a["acceptance_threshold_pct"] == 3
    assert stage_a["verdict"] == "ambiguous"
    print("F51 standard verdict, noise threshold and exact rank sum passed")

    invalid = batch(frontier, good, [20, 30])
    void = verdict.results([invalid], "light", machine)
    assert void["verdict"] == "void" and void["void_batches"] == [invalid]
    assert void["summary"] == {}
    at_limit = verdict.results([batch(frontier, good, [91, 109])], "light", machine)
    assert at_limit["verdict"] == "accept"
    assert verdict.baseline_results(batch(frontier, [], [20, 30]), machine)["verdict"] == "void"
    baseline = verdict.baseline_results(batch(frontier, [], gsim), machine)
    assert baseline["C"]["mean"] == 101 / 24.5 and baseline["tier"] == "light"
    assert baseline["summary"]["gsim"][metrics.WALL]["values"] == gsim
    print("F51 GSIM sentinel and baseline passed")

    original = batch(frontier, [94, 95, 96], gsim)
    batches = [invalid, original]
    ambiguous = verdict.results(batches, "light", machine)
    assert ambiguous["verdict"] == "ambiguous"
    verdict.validate_extend({**ambiguous, "batches": batches})
    combined = [*batches, batch([101, 102], [95, 96], gsim)]
    extended = verdict.results(combined, "light", machine, extending=True)
    assert extended["verdict"] == "accept" and extended["extend_used"]
    assert extended["acceptance_threshold_pct"] == machine["noise_floor_pct"]
    assert extended["summary"]["candidate"][metrics.WALL]["values"] == [94, 95, 96, 95, 96]
    assert len(extended["summary"]["gsim"][metrics.WALL]["values"]) == 4
    try:
        verdict.validate_extend({**extended, "batches": combined, "verdict": "ambiguous"})
    except ValueError:
        pass
    else:
        raise AssertionError("A second extension was accepted")
    boundary = 100 - machine["noise_floor_pct"]
    boundary_batches = [batch([100] * 3, [boundary] * 3, gsim)]
    assert verdict.results([*boundary_batches, batch([100] * 2, [boundary] * 2, gsim)],
                           "light", machine, extending=True)["verdict"] == "accept"
    for first_batch, extension in (
        (batch([100] * 3, [97] * 3, gsim), batch([100] * 2, [97] * 2, gsim)),
        (original, batch([101, 102], [90, 100], gsim)),
        (original, batch([101, 102], [95, 96], gsim, cycles={"candidate": 120000})),
        (original, batch([101, 102], [110, 111], gsim)),
    ):
        discarded = verdict.results([first_batch, extension], "light", machine, extending=True)
        assert discarded["verdict"] == "discard" and discarded["extend_used"]
    void_extension = verdict.results([*batches, batch([101, 102], [95, 96], [20, 30])],
                                     "light", machine, extending=True)
    assert void_extension["verdict"] == "void" and void_extension["extend_used"]

    standard_batches = [batch(standard_frontier, [90, 91, 92, 93, 100], standard_gsim)]
    standard_result = verdict.results(standard_batches, "standard", machine)
    assert standard_result["verdict"] == "ambiguous"
    verdict.validate_extend({**standard_result, "batches": standard_batches})
    standard_batches.append(batch([101, 102], [90, 91], [88, 89]))
    extended_standard = verdict.results(standard_batches, "standard", machine, extending=True)
    assert extended_standard["verdict"] == "accept"
    assert extended_standard["comparison"]["mann_whitney"]["p_two_sided"] <= metrics.P_MAX
    print("F51 single extension, pooled samples and void exclusion passed")

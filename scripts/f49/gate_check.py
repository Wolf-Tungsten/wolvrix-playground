"""Exercise F49's measurement rules with synthetic observations."""

from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

import metrics
import sampling


def equal(name, actual, expected):
    if actual != expected:
        raise ValueError(f"{name}: expected {expected!r}, got {actual!r}")
    print(f"PASS: F49 {name}")


def raises(name, operation, message):
    try:
        operation()
    except ValueError as error:
        if message in str(error):
            print(f"PASS: F49 {name}")
            return
        raise
    raise ValueError(f"{name}: expected an error containing {message!r}")


def rows(side, walls, counts):
    return [{"side": side, metrics.WALL: wall, "counts": counts.copy()} for wall in walls]


def wall_rows(side, walls, cycles):
    return rows(side, walls, dict.fromkeys(metrics.WALL_EVENTS, cycles))


def wall_batch(single=None, complete=None, *, single_cycles=490, complete_cycles=970, size=8):
    samples = wall_rows("gsim", (40.0,) * size, 400)
    if single is not None:
        samples += wall_rows("single-clock-frontier", (50.0,) * size, 500)
        samples += wall_rows("single-clock-candidate", single, single_cycles)
    if complete is not None:
        samples += wall_rows("complete-frontier", (100.0,) * size, 1000)
        samples += wall_rows("complete-candidate", complete, complete_cycles)
    return {"complete": True, "runs": samples}


def check_verdicts():
    machine = {**metrics.MACHINE, "noise_floor_pct": 0.5}
    states = dict.fromkeys(metrics.MODELS, "changed")
    cases = (
        ("one side accepts and the other is equal", "accept", (50.0,) * 8, (97.0,) * 8),
        ("both sides accept", "accept", (48.0,) * 8, (97.0,) * 8),
        ("improvement below threshold is ambiguous", "ambiguous", (49.0,) * 8, None),
        ("mean fails to decrease", "reject", (49.0,) * 7 + (57.0,), None),
        ("median below threshold is ambiguous", "ambiguous", None, (94.0,) * 3 + (99.0,) * 5),
        ("median fails to decrease", "reject", None, (94.0,) * 3 + (100.0,) * 5),
        ("other side exceeds the noise floor", "reject", (50.4,) * 8, (97.0,) * 8),
        ("significant regression below the noise floor", "reject", (50.2,) * 8, (97.0,) * 8),
    )
    for name, expected, single, complete in cases:
        batch = wall_batch(single, complete)
        present = {model: "changed" for model, values in
                   (("single-clock", single), ("complete", complete)) if values is not None}
        result = metrics.results([batch], "A", present, True, True, machine)
        equal(name, result["verdict"], expected)
        if name == "both sides accept":
            equal("both model verdicts pass", {model: result["models"][model]["result"]
                                               for model in metrics.MODELS},
                  dict.fromkeys(metrics.MODELS, "improved"))

    batch = wall_batch((48.0,) * 8, (97.0,) * 8)
    for gate, partition, correctness in (("partition", False, True), ("correctness", True, False)):
        result = metrics.results([batch], "A", states, partition, correctness, machine)
        equal(f"{gate} failure rejects the round", result["verdict"], "reject")
    batch = wall_batch((48.0,) * 8, single_cycles=500)
    result = metrics.results([batch], "A", {"single-clock": "changed"}, True, True, machine)
    equal("cycles cross-check keeps wall improvement ambiguous", result["verdict"], "ambiguous")
    equal("round ratios omit a missing model", (result["C"], result["R"]),
          ({"frontier": None, "candidate": None}, {"frontier": None, "candidate": None}))

    batch = wall_batch(complete=(97.0,) * 8)
    batch["runs"] += wall_rows("single-clock-frontier", (50.0,) * 8, 500)
    result = metrics.results([batch], "A", {"single-clock": "unchanged", "complete": "changed"},
                             True, True, machine)
    equal("unchanged control uses its frontier in candidate ratios",
          (result["verdict"], result["models"]["single-clock"]["result"], result["S"]),
          ("accept", "unchanged", {key: {"mean": 1.25, "median": 1.25}
                                   for key in ("frontier", "candidate")}))

    first = wall_batch((47.0,) * 4 + (50.0,), size=5)
    changed = {"single-clock": "changed"}
    result = metrics.results([first], "A", changed, True, True, machine)
    equal("initial small batch is ambiguous", result["verdict"], "ambiguous")
    second = wall_batch((47.0,) * 4 + (50.0,), size=5)
    result = metrics.results([first, second], "A", changed, True, True, machine)
    equal("extension pools two valid batches", result["verdict"], "accept")

    noisy = {"complete": True, "runs": wall_rows("gsim", [39.0, 41.0], 400)}
    equal("sentinel boundary keeps the batch", metrics.mark_sentinel(noisy, 5), False)
    equal("sentinel exceedance voids the batch", metrics.mark_sentinel(noisy, 4), True)
    result = metrics.results([first, noisy], "A", changed, True, True, machine)
    equal("void is recorded and excluded from valid samples",
          (result["verdict"], result["void_batches"], result["summary"]["gsim"][metrics.WALL]["values"]),
          ("void", [noisy], [40.0] * 5))

    high_noise = {**machine, "noise_floor_pct": 2.5}
    equal("high noise uses twice the floor", metrics.acceptance_threshold("A", high_noise), 5)
    result = metrics.results([wall_batch((48.0,) * 8)], "A", changed, True, True, high_noise)
    equal("high noise applies the effective wall threshold", result["verdict"], "ambiguous")


def check_ratios_and_stage():
    batch = {"complete": True,
             "runs": wall_rows("single-clock", (55.0,) * 4 + (65.0,), 500)
             + wall_rows("gsim", (40.0,) * 5, 400)}
    report = metrics.baseline_results([batch], ("single-clock", "gsim"))
    equal("baseline publishes mean and median ratios separately", report["S"],
          {"mean": 57 / 40, "median": 55 / 40})
    equal("baseline wall and counter statistics",
          (report["summary"]["single-clock"][metrics.WALL]["min"],
           report["summary"]["single-clock"][metrics.WALL]["max"],
           report["summary"]["single-clock"][metrics.SCREEN_EVENTS[-1]]["mean"]), (55.0, 65.0, 500))
    equal("absent complete model yields null ratios and rank test",
          (report["C"], report["R"], report["mann_whitney_vs_gsim"]["complete"]), (None, None, None))
    if report["mann_whitney_vs_gsim"]["single-clock"]["p_two_sided"] > metrics.P_MAX:
        raise ValueError("Expected the non-overlapping single-clock and GSIM samples to be significant")
    equal("latest baseline stage is required", metrics.validate_stage("A", report), "A")
    raises("mismatched stage is rejected", lambda: metrics.validate_stage("B", report), "baseline stage A")
    equal("stage uses the worse of mean and median",
          metrics.stage_for({"S": {"mean": 1.26, "median": 1.03}}), "A")

    for single, complete, expected in ((0.98, 2.01, "A"), (1.05, 1.10, "B"),
                                       (0.99, 1.11, "C"), (0.98, 1.10, "D"),
                                       (0.98, None, "C")):
        ratios = {name: {"mean": value, "median": value} if value is not None else None
                  for name, value in (("S", single), ("C", complete))}
        equal(f"stage from S={single} and C={complete}", metrics.stage_for(ratios), expected)


def check_screening():
    before = dict.fromkeys(metrics.SCREEN_EVENTS, 100)
    after = {**before, "instructions:u": 101}
    batch = {"complete": True,
             "runs": rows("single-clock-frontier", (1.0,), before)
             + rows("single-clock-candidate", (1.0,), after)
             + rows("gsim", (1.0,), before)}
    event = metrics.MACHINE["icache_fill_event"]
    expect = metrics.parse_expect(f"single-clock:instructions:u:down,complete:{event}:down")
    result = metrics.screening_results(batch, expect, {"single-clock": "changed"})
    equal("EXPECT opposite direction rejects", (result["reject"], result["expectations"][0]["observed"]),
          (True, "up"))
    equal("screening reports four ratios and leaves absent side null",
          (result["ratios"]["single-clock"], result["ratios"]["complete"]),
          ({**dict.fromkeys(metrics.SCREEN_EVENTS, 1.0), "instructions:u": 1.01}, None))
    expect = metrics.parse_expect("single-clock:instructions:u:up,single-clock:branches:u:down")
    result = metrics.screening_results(batch, expect, {"single-clock": "changed"})
    equal("matching or equal counts pass screening", result["reject"], False)


def check_round_flow(gate):
    """Exercise the gate's batch and retry bookkeeping with synthetic samples."""
    scratch = gate.inside(gate.WORK / "tmp")
    scratch.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="round-flow-", dir=scratch) as directory:
        work = Path(directory)
        output = work / "rounds" / "synthetic"
        output.mkdir(parents=True)
        baseline = work / "rounds" / "baseline" / "baseline.json"
        gsim = work / "gsim"
        frontier = work / "frontier" / "single-clock"
        for path in (gsim, gate.binary(frontier)):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
        noisy = wall_batch(single=(49.0,) * 5, size=5)
        noisy["runs"][0][metrics.WALL] = 60.0
        clear = wall_batch(single=(49.0,) * 5, size=5)
        machine = {**metrics.MACHINE, "noise_floor_pct": 0.5, "sentinel_spread_limit_pct": 5.0}
        samples = iter((noisy, clear, {**noisy}, {**clear}))

        def measure(args, output, paths, order, checksums, batches, *, events, area="perf"):
            if area == "screening":
                runs = rows("single-clock-frontier", (1.0,), dict.fromkeys(events, 100))
                runs += rows("single-clock-candidate", (1.0,), dict.fromkeys(events, 101))
                runs += rows("gsim", (1.0,), dict.fromkeys(events, 100))
                batches.append({"complete": True, "runs": runs})
            else:
                batches.append(next(samples).copy())

        def build(args, output, candidate, frontiers, report):
            trial = candidate / "single-clock"
            executable = gate.binary(trial)
            executable.parent.mkdir(parents=True)
            executable.touch()
            for evidence in (trial / "partition.json", trial / "correctness/comparison.json",
                             output / "single-clock-source-comparison.json"):
                evidence.parent.mkdir(exist_ok=True)
                evidence.write_text("{}")
            report.update(unchanged=[], partition_ok=True, correctness_ok=True)

        def hashes(paths):
            return {side: str(path) for side, path in paths.items()}

        args = SimpleNamespace(action="round", stage="A", cpu=2, gsim=gsim, driver=None, expect=[])
        verdict = output / "verdict.json"
        with (patch.object(gate, "WORK", work), patch.object(metrics, "MACHINE", machine),
              patch.object(gate, "latest_baseline", return_value=(baseline, {"stage": "A"})),
              patch.object(gate.shared, "quiet"), patch.object(gate.shared, "MIN_FREE_BYTES", 0),
              patch.object(sampling, "hashes", side_effect=hashes),
              patch.object(sampling, "measure", side_effect=measure) as sample,
              patch.object(gate.models, "build_candidates", side_effect=build) as build_step):
            gate.run_round(args, output)
            equal("first screened wall batch can be void", gate.read(verdict)["verdict"], "void")
            gate.run_round(args, output)
            equal("round retry reuses the candidate and screening", (gate.read(verdict)["verdict"],
                                                                     build_step.call_count), ("ambiguous", 1))
            args.action = "extend"
            gate.run_round(args, output)
            report = gate.read(verdict)
            equal("void extension preserves the extension allowance",
                  (report["verdict"], report["extend_used"]), ("void", False))
            gate.run_round(args, output)
            report = gate.read(verdict)
            equal("second ambiguous valid batch marks the round for discard",
                  (report["verdict"], report["extend_used"], len(report["void_batches"])),
                  ("discard", True, 2))
            equal("only the first attempt screens", [call.kwargs.get("area") for call in sample.call_args_list],
                  ["screening", None, None, None, None])

            gate.discard(output)
            rejected = work / "rounds" / "screen-reject"
            rejected.mkdir()
            args.action = "round"
            args.expect = metrics.parse_expect("single-clock:instructions:u:down")
            sample.reset_mock()
            gate.run_round(args, rejected)
            report = gate.read(rejected / "verdict.json")
            equal("opposite screening direction skips the wall batch",
                  (report["verdict"], report["reason"], report["batches"],
                   [call.kwargs.get("area") for call in sample.call_args_list]),
                  ("reject", "screening_direction", [], ["screening"]))


def check_prepared_f50(gate):
    models = gate.models
    scratch_root = gate.inside(gate.WORK / "tmp")
    scratch_root.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="f50-prepared-", dir=scratch_root) as scratch:
        work = Path(scratch)
        frozen, single_frozen = work / "frozen-event", work / "frozen-single"
        frontier = work / "frontier"
        prepared = tuple(work / model for model in ("complete", "single-before", "single-after"))
        complete, before, after = (model / "model" for model in prepared)
        frontiers = {model: frontier / model for model in metrics.MODELS}
        for directory in (frozen, single_frozen, complete, before, after,
                          frontiers["complete"] / "model"):
            directory.mkdir(parents=True)
        inputs = {"source_0": {"sha256": "firrtl"}, "sources_manifest": {"sha256": "sources"}}
        models.save(frozen / "xiangshan_grhsim.generation-identity.json",
                    {"inputs": inputs, "configuration": {"arguments": {"top": "SimTop"}}})
        models.save(single_frozen / "partition.json", {"checkpoint_sha256": "checkpoint"})
        identity = {"kind": "original-firrtl-mixed", "inputs": inputs, "emit": {"model": "event"}}
        models.save(complete / models.GENERATION_IDENTITY, identity)
        models.save(complete / "manifest.json", {
            "top": "SimTop", "emitter": "grhsim-cpu-st-cpp", "nba_stats": "nba-stats.json",
            "functions": [{"name": "p_nba"}],
            "compute_functions": [{"kind": "write"}],
        })
        models.save(complete / "nba-stats.json", {"in_place_writers": 2, "nba_writers": 1})
        models.save(complete / "activation-stats.json", dict.fromkeys(models.PARTITION_STATS, 1))
        models.save(frontiers["complete"] / "model/commit-stats.json", {"writers": 3})
        for model in (before, after):
            models.save(model / "manifest.json", {})
            models.save(model / models.GENERATION_IDENTITY, {"inputs": {"checkpoint": {"sha256": "checkpoint"}}})
        with (patch.object(models, "FROZEN", frozen), patch.object(models, "SINGLE_CLOCK_FROZEN", single_frozen)):
            candidate = work / "candidate"
            evidence, comparison = models.prepare_f50_models(prepared, candidate, frontiers)
            equal("F50 accepts repartitioned event source and identical single-clock replay",
                  (comparison["identical"], evidence["complete"]["nba"]["nba_writers"],
                   (candidate / "complete/model/manifest.json").is_file()), (True, 1, True))
            models.save(after / "manifest.json", {"changed": True})
            raises("F50 rejects a changed single-clock replay",
                   lambda: models.prepare_f50_models(prepared, work / "reject", frontiers), "differ from the baseline")
            identity["inputs"] = {"source_0": {"sha256": "different"}}
            models.save(complete / models.GENERATION_IDENTITY, identity)
            raises("F50 rejects altered FIRRTL inputs",
                   lambda: models.prepare_f50_models(prepared, work / "reject", frontiers), "FIRRTL inputs differ")


def check_nba_frontier(gate):
    models = gate.models
    scratch_root = gate.inside(gate.WORK / "tmp")
    scratch_root.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="f49-nba-frontier-", dir=scratch_root) as scratch:
        work = Path(scratch)
        frontier, candidate = work / "frontier", work / "candidate"
        baseline, trial = frontier / "model", candidate / "model"
        checkpoint = work / "nba-partitioned.json"
        models.save(checkpoint, {})
        replay = {"kind": "checkpoint-reemit",
                  "inputs": {"checkpoint": {"sha256": models.digest(checkpoint)}}}
        manifest = {"nba_stats": "nba-stats.json", "compute_functions": [
            {"ordinal": 0, "partition": ["compute", "entry"], "operation_symbols": ["write"]},
        ]}
        for model, identity in ((baseline, {"kind": "original-firrtl-mixed"}), (trial, replay)):
            model.mkdir(parents=True)
            models.save(model / models.GENERATION_IDENTITY, identity)
            models.save(model / "manifest.json", manifest)
            models.save(model / "activation-stats.json", dict.fromkeys(models.PARTITION_STATS, 1))
        result = models.verify_complete_partition(frontier, candidate, checkpoint)
        equal("verifies an NBA checkpoint against the raw FIRRTL frontier",
              (result["checkpoint_sha256"], result["same_ordered_compute_members"]),
              (models.digest(checkpoint), True))
        models.save(baseline / models.GENERATION_IDENTITY, replay)
        models.save(trial / models.GENERATION_IDENTITY, {
            "kind": "checkpoint-reemit", "inputs": {"checkpoint": {"sha256": "different"}},
        })
        raises("rejects a different input checkpoint in an NBA round",
               lambda: models.verify_complete_partition(frontier, candidate, checkpoint), "wrong complete checkpoint")


def check(gate):
    check_verdicts()
    check_ratios_and_stage()
    check_screening()
    sides = ("single-clock-frontier", "single-clock-candidate", "gsim")
    equal("F48 symmetric interleaving within the batch", sampling.run_order(sides, 5),
          (sides + sides[::-1]) * 2 + sides)
    equal("odd final sweep rotates between batches", sampling.run_order(sides, 5, 1)[-3:],
          sides[1:] + sides[:1])

    unset_noise = {**metrics.MACHINE, "noise_floor_pct": None}
    with patch.object(metrics, "MACHINE", unset_noise):
        for action in ("round", "extend"):
            args = SimpleNamespace(action=action, stage="A")
            raises(f"{action} refuses unset noise floor before sampling",
                   lambda: gate.run_round(args, gate.WORK / "unused-synthetic-round"), "R00e")
    check_round_flow(gate)
    check_prepared_f50(gate)
    check_nba_frontier(gate)

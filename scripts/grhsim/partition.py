#!/usr/bin/env python3

import argparse
from collections import Counter
from contextlib import nullcontext
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

if __package__:
    from . import simplify
else:
    import simplify


CHECKPOINT = "partition.json"
MODEL = "model.json"
TIMING = "timing.json"
DUPLICATE_DECISIONS = "duplicate-decisions.csv"
STEPS = ("cones", "coarsen", "merge", "duplicate", "order", "verify", "stats")
EVENT_TWO_LAYER_MODE = "event-two-layer"
EVENT_TWO_LAYER_STEPS = ("cones", "coarsen", "merge", "verify-events", "stats")
DEFAULT_CAPACITY = 12288
DEFAULT_ACTIVITY_DRIVEN_OUTPUTS = True
PARTITION_MODES = ("legacy", "equal", "adjacent", "graph", "pack", "semantic")
PARTITION_MODE_CHOICES = (*PARTITION_MODES, EVENT_TWO_LAYER_MODE)


def partition_arguments(capacity, *, fixed_cost=0, boundary_cost=None, partition_mode=None,
                        partition_profile=None, event_contract=None, unbounded_same_source=False, unbounded_writes=False,
                        exact_wake_sources=False,
                        same_activity=False, split_activity=False, split_activity_min_members=None, prefix="-"):
    args = [f"{prefix}capacity={capacity}"]
    if fixed_cost:
        args.append(f"{prefix}fixed-cost={fixed_cost}")
    if boundary_cost is not None:
        args.append(f"{prefix}boundary-cost={boundary_cost}")
    if partition_mode is not None:
        args.append(f"{prefix}partition-mode={partition_mode}")
    if partition_profile is not None:
        args.append(f"{prefix}partition-profile={partition_profile.resolve()}")
    if event_contract is not None:
        args.append(f"{prefix}event-contract={int(event_contract)}")
    if unbounded_same_source:
        args.append(f"{prefix}unbounded-same-source")
    if unbounded_writes:
        args.append(f"{prefix}unbounded-writes")
    if exact_wake_sources:
        args.append(f"{prefix}exact-wake-sources")
    if same_activity:
        args.append(f"{prefix}same-activity")
    elif prefix == "--":
        args.append("--no-same-activity")
    if split_activity:
        args.append(f"{prefix}split-activity")
    if split_activity_min_members is not None:
        args.append(f"{prefix}split-activity-min-members={split_activity_min_members}")
    return args


def run_partition(source, top, output, threads, capacity=DEFAULT_CAPACITY, *, session=None, checkpoint=True, in_memory=True,
               cross_node_values=False, fixed_cost=0, boundary_cost=None, partition_mode=None,
               partition_profile=None, event_contract=None, unbounded_same_source=False, unbounded_writes=False,
               exact_wake_sources=False, duplicate_epsilon=None,
               duplicate_decisions=None, activity_driven_outputs=None, same_activity=None,
               split_activity=False, split_activity_min_members=None, stats_args=(), input_stats_args=(),
               verify_events=False, verify_events_diagnostic_limit=None, legacy_verifier_report=None,
               semantic_ownership_output=None, keep_declared_symbols=True, load_checkpoint=False):
    event_two_layer = partition_mode == EVENT_TWO_LAYER_MODE
    if event_contract is None:
        setting = os.environ.get("GRHSIM_EVENT_CONTRACT", "")
        if setting not in ("", "0", "1"):
            raise ValueError(f"Invalid GRHSIM_EVENT_CONTRACT: {setting}")
        if setting:
            event_contract = setting == "1"
    if event_contract and not event_two_layer:
        raise ValueError("event contraction requires event-two-layer partition mode")
    if semantic_ownership_output is not None and not event_two_layer:
        raise ValueError("semantic ownership output requires event-two-layer partition mode")
    selected_steps = EVENT_TWO_LAYER_STEPS if event_two_layer else STEPS
    if duplicate_epsilon is None:
        duplicate_epsilon = os.environ.get("GRHSIM_PARTITION_DUPLICATE_EPSILON") or None
    duplicate_max_members = os.environ.get("GRHSIM_PARTITION_DUPLICATE_MAX_MEMBERS")
    if duplicate_decisions is None:
        duplicate_decisions = os.environ.get("GRHSIM_PARTITION_DUPLICATE_DECISIONS") == "1"
    if activity_driven_outputs is None:
        activity_driven_outputs = DEFAULT_ACTIVITY_DRIVEN_OUTPUTS and not event_two_layer
    if same_activity is None:
        same_activity = os.environ.get("GRHSIM_PARTITION_SAME_ACTIVITY", "1") == "1"
    exact_wake_sources = exact_wake_sources or os.environ.get("GRHSIM_PARTITION_EXACT_WAKE_SOURCES") == "1"
    same_source_adjacent = exact_wake_sources and os.environ.get("GRHSIM_PARTITION_SAME_SOURCE_ADJACENT") == "1"
    topo_min_cut = os.environ.get("GRHSIM_PARTITION_TOPO_MINCUT") == "1"
    inline_capacity = os.environ.get("GRHSIM_PARTITION_INLINE_CAPACITY") == "1"
    split_activity = split_activity or os.environ.get("GRHSIM_PARTITION_SPLIT_ACTIVITY") == "1"
    if split_activity_min_members is None:
        split_activity_min_members = os.environ.get("GRHSIM_PARTITION_SPLIT_ACTIVITY_MIN_MEMBERS") or None
    source = source.resolve()
    output.mkdir(parents=True, exist_ok=True)
    loads, guide_passes, passes = [], [], []
    timing = {"schema": "wolvrix.grhsim.partition-timing.v1", "input": str(source),
              "read": loads, "guide": guide_passes, "passes": passes, "success": False}
    wall, cpu = time.perf_counter(), time.process_time()
    try:
        replay = session is None or load_checkpoint
        with (simplify.wolvrix.Session() if session is None else nullcontext(session)) as session, \
                tempfile.TemporaryDirectory(dir=output, prefix="partition-") as work:
            work = Path(work)
            if replay:
                simplify.measure(loads, "read-simplify-checkpoint", 1, lambda: simplify.read_input(session, source, top))
            if replay or not top:
                top = session.graph_metadata(design=simplify.DESIGN, top=top)["symbol"]
            timing["top"] = top
            guide_source = os.environ.get("GRHSIM_GUIDE_SOURCE")
            sample_prefix = os.environ.get("GRHSIM_GUIDE_SAMPLE_PREFIX")
            if partition_mode != "pack" and (not event_two_layer or guide_source or sample_prefix):
                guide_args = [f"-top={top}"]
                if guide_source:
                    guide_args.append(f"-source={guide_source}")
                if sample_prefix:
                    guide_args.append(f"-sample-signatures={Path(sample_prefix).resolve()}")
                simplify.run_pass(session, guide_passes, "grhsim-guide", simplify.DESIGN, 1, guide_args,
                                  keep_declared_symbols=keep_declared_symbols)
            stage_wall, stage_cpu = time.perf_counter(), time.process_time()
            try:
                for name in selected_steps:
                    pass_name = "grhsim-partition-" + name
                    args = [f"-top={top}", f"-threads={threads}"]
                    if in_memory:
                        args.append("-in-memory")
                    if name == "cones":
                        if partition_mode is not None:
                            args.append(f"-partition-mode={partition_mode}")
                        if event_two_layer:
                            args.append(f"-capacity={capacity}")
                            if event_contract is not None:
                                args.append(f"-event-contract={int(event_contract)}")
                        if activity_driven_outputs:
                            args.append("-activity-driven-outputs=1")
                    elif name == "merge":
                        args.extend(partition_arguments(
                            capacity, fixed_cost=fixed_cost, boundary_cost=boundary_cost,
                            partition_mode=partition_mode, partition_profile=partition_profile,
                            event_contract=event_contract if event_two_layer else None,
                            unbounded_same_source=unbounded_same_source, unbounded_writes=unbounded_writes,
                            exact_wake_sources=exact_wake_sources,
                            same_activity=same_activity, split_activity=split_activity,
                            split_activity_min_members=split_activity_min_members))
                        if semantic_ownership_output is not None:
                            args.append(f"-semantic-ownership-output={semantic_ownership_output.resolve()}")
                        if event_two_layer and duplicate_epsilon is not None:
                            args.append(f"-epsilon={duplicate_epsilon}")
                        if same_source_adjacent:
                            args.append("-same-source-adjacent")
                        if topo_min_cut:
                            args.append("-topo-mincut")
                        if inline_capacity:
                            args.append("-inline-capacity")
                    elif name == "duplicate":
                        if duplicate_epsilon is not None:
                            args.append(f"-epsilon={duplicate_epsilon}")
                        if duplicate_max_members:
                            args.append(f"-max-members={duplicate_max_members}")
                        if duplicate_decisions:
                            args.append(f"-decisions-output={work / DUPLICATE_DECISIONS}")
                    elif name == "verify" and checkpoint:
                        args.append(f"-checkpoint={work / CHECKPOINT}")
                    elif name == "stats":
                        pass_name = simplify.STATS_PASS
                        args.extend(["-part=partition", f"-model-output={work / MODEL}"])
                        if cross_node_values:
                            args.append("-cross-node-values")
                        args.extend(stats_args)
                    if name == "verify-events":
                        verify_event_schedule(session, passes, top, threads, verify_events_diagnostic_limit,
                                              in_memory=in_memory, keep_declared_symbols=keep_declared_symbols,
                                              checkpoint=work / CHECKPOINT if checkpoint else None)
                    else:
                        simplify.run_pass(session, passes, pass_name, simplify.DESIGN, threads, args,
                                          keep_declared_symbols=keep_declared_symbols)
                    if name == "cones" and input_stats_args:
                        simplify.run_pass(session, passes, simplify.STATS_PASS, simplify.DESIGN, threads,
                                          [f"-top={top}", f"-threads={threads}",
                                           *(["-in-memory"] if in_memory else []),
                                           "-part=partition", *input_stats_args],
                                          keep_declared_symbols=keep_declared_symbols)
                    if name == "duplicate" and duplicate_decisions:
                        (work / DUPLICATE_DECISIONS).replace(output / DUPLICATE_DECISIONS)
            finally:
                timing["partition"] = simplify.elapsed_metrics(passes, stage_wall, stage_cpu, threads)
            timing["model"] = json.loads((work / MODEL).read_text(encoding="utf-8"))
            if checkpoint:
                (work / CHECKPOINT).replace(output / CHECKPOINT)
                timing["checkpoint"] = str(output / CHECKPOINT)
            (work / MODEL).replace(output / MODEL)
            if verify_events and not event_two_layer:
                verify_event_schedule(session, passes, top, threads, verify_events_diagnostic_limit,
                                      in_memory=in_memory)
            if legacy_verifier_report is not None:
                write_legacy_verifier_report(session, top, threads, in_memory, legacy_verifier_report)
            timing["success"] = True
    except Exception as error:
        timing["error"] = str(error)
        raise
    finally:
        timing["pipeline"] = simplify.elapsed_metrics(loads + guide_passes + passes, wall, cpu, threads)
        simplify.write_json(output / TIMING, timing)
    print(f"Verified {top} with {timing['model']['node_count']} supernodes", flush=True)
    return timing


def verifier_diagnostics(session, name, args, keep_declared_symbols=True):
    print_level = session.diagnostics_print_min_level
    raise_level = session.diagnostics_raise_min_level
    session.diagnostics_print_min_level = "none"
    session.diagnostics_raise_min_level = "none"
    try:
        return session.run_pass(name, design=simplify.DESIGN, args=args, keep_declared_symbols=keep_declared_symbols)
    finally:
        session.diagnostics_print_min_level = print_level
        session.diagnostics_raise_min_level = raise_level


def verify_event_schedule(session, steps, top, threads, diagnostic_limit, *, in_memory=False, checkpoint=None,
                          keep_declared_symbols=True):
    name = "grhsim-partition-verify-events"
    args = [f"-top={top}", f"-threads={threads}"]
    if in_memory:
        args.append("-in-memory")
    if checkpoint is not None:
        args.append(f"-checkpoint={checkpoint}")
    if diagnostic_limit is not None:
        args.append(f"-diagnostic-limit={diagnostic_limit}")

    def check():
        for diagnostic in verifier_diagnostics(session, name, args, keep_declared_symbols):
            print(diagnostic["text"], file=sys.stderr)
        sys.stderr.flush()
        simplify.require_success(session, name)

    simplify.measure(steps, name, threads, check)


def write_legacy_verifier_report(session, top, threads, in_memory, output):
    name = "grhsim-partition-verify"
    args = [f"-top={top}", f"-threads={threads}"]
    if in_memory:
        args.append("-in-memory")
    diagnostics = verifier_diagnostics(session, name, args)
    counts = Counter()
    examples = {}
    for diagnostic in diagnostics:
        if diagnostic["kind"] != "error":
            continue
        message = diagnostic["message"]
        category, separator, _ = message.partition(":")
        if not separator:
            category = "other"
        counts[category] += 1
        examples.setdefault(category, message)
    result = {"pass": name, "success": session.history()[-1]["success"], "errors": sum(counts.values()),
              "counts": dict(sorted(counts.items())), "examples": examples}
    simplify.write_json(output, result)
    print(f"{name}: {result['errors']} errors, report {output}", flush=True)


def run_case(source, top, output, threads, capacity, oracle, **partition_options):
    first = output / "simplify"
    second = output / "partition"
    second.mkdir(parents=True, exist_ok=True)
    row = {"case": source.stem, "source": str(source), "success": False}
    print(f"Running {source.name}", flush=True)
    row["simplify"] = simplify.run_case(source, top, first, threads)
    row["simplify_checkpoint"] = str(first / simplify.CHECKPOINT)
    if not row["simplify"]["success"]:
        row["error"] = "simplify failed"
        return row
    options = ["run", "--input", row["simplify_checkpoint"], "--output", str(second)]
    options.extend(("--top", row["simplify"]["top"]))
    command = [sys.executable, "-S", str(Path(__file__).resolve()),
               "--threads", str(threads), *partition_arguments(capacity, prefix="--", **partition_options), *options]
    log_path = second / "run.log"
    with log_path.open("w", encoding="utf-8") as log:
        result = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, check=False)
    row["partition_log"] = str(log_path)
    if result.returncode:
        row["error"] = f"partition exited with status {result.returncode}"
        return row
    row["partition"] = json.loads((second / TIMING).read_text(encoding="utf-8"))
    row["success"] = row["partition"]["success"]
    if oracle and row["success"]:
        command = [str(oracle), "--checkpoint", str(second / CHECKPOINT), row["simplify_checkpoint"]]
        log_path = output / "differential.log"
        with log_path.open("w", encoding="utf-8") as log:
            result = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, check=False)
        status = {0: "pass", 77: "not-applicable"}.get(result.returncode, "fail")
        row["differential"] = {"status": status, "exit_status": result.returncode,
                               "log": str(log_path), "detail": log_path.read_text(encoding="utf-8").strip()}
    return row


def run_suite(sources, args):
    wall = time.perf_counter()
    rows = []
    for source in sources:
        row = run_case(source, args.top, args.output / source.stem, args.threads, args.capacity, args.oracle,
                       **args.partition_options)
        rows.append(row)
        status = row.get("differential", {}).get("status", "not-run")
        print(f"{source.stem}: verify={'pass' if row['success'] else 'fail'} differential={status}", flush=True)
    verified = [row for row in rows if row["success"]]
    differential = {key: 0 for key in ("pass", "not-applicable", "fail", "not-run")}
    for row in rows:
        differential[row.get("differential", {}).get("status", "not-run")] += 1
    partition_results = [row["partition"] for row in verified]
    aggregate = {
        "simplify_passes": simplify.totals_by_pass([row["simplify"] for row in verified], "passes"),
        "simplify_total": simplify.total_metrics([row["simplify"]["simplify"] for row in verified], args.threads),
        "partition_passes": simplify.totals_by_pass(partition_results, "passes"),
        "partition_total": simplify.total_metrics([row["partition"] for row in partition_results], args.threads),
        "pipeline_total": simplify.total_metrics(
            [p for row in verified for p in (row["simplify"]["pipeline"], row["partition"]["pipeline"])], None),
    }
    simplify.write_json(args.output / "summary.json", {
        "schema": "wolvrix.grhsim.partition-suite.v1", "threads": args.threads, "capacity": args.capacity,
        "wall_s": time.perf_counter() - wall, "total": len(rows), "verified": len(verified),
        "differential": differential, "timing_totals": aggregate, "cases": rows,
    })
    print(f"Verify {len(verified)}/{len(rows)} | differential {differential}", flush=True)
    return 0 if len(verified) == len(rows) and not differential["fail"] else 1


def check_determinism(sources, args):
    results = []
    for source in sources:
        output = args.output / source.stem
        runs = [run_case(source, args.top, output / f"threads-{threads}", threads, args.capacity, None,
                         **args.partition_options)
                for threads in (1, args.threads)]
        identical = False
        if all(row["success"] for row in runs):
            paths = [Path(row["partition"]["checkpoint"]) for row in runs]
            data = [path.read_bytes() for path in paths]
            identical = data[0] == data[1]
            for row, path, contents in zip(runs, paths, data):
                row["checkpoint_identity"] = simplify.checkpoint_identity(path, contents)
            with simplify.wolvrix.Session() as session:
                replay = output / "replay.json"
                simplify.read_input(session, paths[0], runs[0]["partition"]["top"])
                if args.partition_mode == EVENT_TWO_LAYER_MODE:
                    verify_event_schedule(session, [], runs[0]["partition"]["top"], args.threads, None,
                                          checkpoint=replay)
                else:
                    simplify.run_pass(session, [], "grhsim-partition-verify", simplify.DESIGN, args.threads,
                                      [f"-threads={args.threads}", f"-checkpoint={replay}"])
                replay_identical = replay.read_bytes() == data[0]
            identical = identical and replay_identical
        else:
            replay_identical = False
        print(f"{source.name}: {'identical' if identical else 'different or failed'}", flush=True)
        results.append({"source": str(source), "identical": identical, "replay_identical": replay_identical,
                        "runs": runs})
    simplify.write_json(args.output / "summary.json", {"threads": [1, args.threads], "results": results})
    return 0 if all(row["identical"] for row in results) else 1


def main():
    parser = argparse.ArgumentParser(description="Run and verify the GRHSIM partition passes")
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--capacity", type=int)
    parser.add_argument("--fixed-cost", type=int, default=0)
    parser.add_argument("--boundary-cost", type=int)
    parser.add_argument("--partition-mode", choices=PARTITION_MODE_CHOICES)
    parser.add_argument("--partition-profile", type=Path)
    parser.add_argument("--event-contract", type=int, choices=(0, 1),
                        help="enable B1 data contraction (default: enabled at K > 1 in event-two-layer)")
    parser.add_argument("--unbounded-same-source", action="store_true")
    parser.add_argument("--unbounded-writes", action="store_true")
    parser.add_argument("--exact-wake-sources", action="store_true",
                        help="use exact wake-source sets for partitioning")
    parser.add_argument("--same-activity", action=argparse.BooleanOptionalAction,
                        default=os.environ.get("GRHSIM_PARTITION_SAME_ACTIVITY", "1") == "1",
                        help="merge adjacent operations with identical sampled need signatures")
    parser.add_argument("--split-activity", action="store_true",
                        help="split nodes by sampled need signatures when the score is positive")
    parser.add_argument("--split-activity-min-members", type=int,
                        help="minimum membership of a split signature group")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("run", "suite", "determinism"):
        command = commands.add_parser(name)
        command.add_argument("--output", type=Path, required=True)
        command.add_argument("--top")
        if name == "run":
            command.add_argument("--input", type=Path, required=True)
            command.add_argument("--duplicate-epsilon", type=float,
                                 help="copy budget as a fraction of original graph size (emission size for "
                                      "zero-sample event-two-layer, operation count for legacy duplication)")
            command.add_argument("--duplicate-decisions", action="store_true", default=None)
            command.add_argument("--activity-driven-outputs", type=int, choices=(0, 1))
            command.add_argument("--structure-output", type=Path)
            command.add_argument("--event-census-output", type=Path,
                                 help="write the Compute event census before partition graph rewrites")
            command.add_argument("--event-census-canonical-roots", action="store_true",
                                 help="group census detectors by edge kind and value-preserving SSA root")
            command.add_argument("--effect-census-output", type=Path,
                                 help="write the read-only effect aggregation and contraction census")
            command.add_argument("--semantic-ownership-output", type=Path,
                                 help="write first-layer Compute ownership in event-two-layer mode")
            command.add_argument("--verify-events", action="store_true",
                                 help="check the completed schedule against the F57 event rules")
            command.add_argument("--verify-events-diagnostic-limit", type=int,
                                 help="limit printed samples per event violation reason")
            command.add_argument("--legacy-verifier-report", type=Path,
                                 help="write counts and examples from the legacy partition verifier")
        elif name == "suite":
            inputs = command.add_mutually_exclusive_group(required=True)
            inputs.add_argument("--inputs", type=Path, nargs="+")
            inputs.add_argument("--dut-dir", type=Path)
            command.add_argument("--oracle", type=Path, required=True)
        else:
            command.add_argument("--inputs", type=Path, nargs="+", required=True)
    args = parser.parse_args()
    if args.capacity is None:
        args.capacity = 1 if args.partition_mode == EVENT_TWO_LAYER_MODE else DEFAULT_CAPACITY
    if args.threads < 1 or args.capacity < 1:
        parser.error("--threads and --capacity must be positive")
    if args.event_contract and args.partition_mode != EVENT_TWO_LAYER_MODE:
        parser.error("--event-contract=1 requires --partition-mode event-two-layer")
    args.partition_options = {
        "fixed_cost": args.fixed_cost,
        "boundary_cost": args.boundary_cost,
        "partition_mode": args.partition_mode,
        "partition_profile": args.partition_profile,
        "event_contract": args.event_contract,
        "unbounded_same_source": args.unbounded_same_source,
        "unbounded_writes": args.unbounded_writes,
        "exact_wake_sources": args.exact_wake_sources,
        "same_activity": args.same_activity,
        "split_activity": args.split_activity,
        "split_activity_min_members": args.split_activity_min_members,
    }
    if args.command == "run":
        if args.semantic_ownership_output is not None and args.partition_mode != EVENT_TWO_LAYER_MODE:
            parser.error("--semantic-ownership-output requires --partition-mode event-two-layer")
        if args.event_census_canonical_roots and args.event_census_output is None:
            parser.error("--event-census-canonical-roots requires --event-census-output")
        if (args.verify_events_diagnostic_limit is not None and
                (args.verify_events_diagnostic_limit < 0 or
                 not (args.verify_events or args.partition_mode == EVENT_TWO_LAYER_MODE))):
            parser.error("--verify-events-diagnostic-limit requires event verification and a nonnegative limit")
        stats_args = [f"-structure-output={args.structure_output.resolve()}"] if args.structure_output else []
        input_stats_args = (["-event-census-only", f"-event-census-output={args.event_census_output.resolve()}"]
                            if args.event_census_output else [])
        if args.event_census_canonical_roots:
            input_stats_args.append("-event-census-canonical-roots")
        if args.effect_census_output:
            effect_arg = f"-effect-census-output={args.effect_census_output.resolve()}"
            input_stats_args.append(effect_arg)
            stats_args.append(effect_arg)
        run_partition(args.input, args.top, args.output, args.threads, args.capacity,
                   duplicate_epsilon=args.duplicate_epsilon, duplicate_decisions=args.duplicate_decisions,
                   activity_driven_outputs=args.activity_driven_outputs, stats_args=stats_args,
                   input_stats_args=input_stats_args, verify_events=args.verify_events,
                   verify_events_diagnostic_limit=args.verify_events_diagnostic_limit,
                   legacy_verifier_report=args.legacy_verifier_report,
                   semantic_ownership_output=args.semantic_ownership_output, **args.partition_options)
        return 0
    sources = args.inputs or sorted(args.dut_dir.glob("dut_*.v"))
    if not sources:
        parser.error("No suite inputs found")
    args.output.mkdir(parents=True, exist_ok=True)
    if args.command == "suite":
        return run_suite(sources, args)
    if args.threads < 2:
        parser.error("Determinism requires a multithreaded run")
    return check_determinism(sources, args)


if __name__ == "__main__":
    raise SystemExit(main())

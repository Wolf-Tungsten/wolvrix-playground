#!/usr/bin/env python3

import argparse
from contextlib import nullcontext
import hashlib
import json
import os
from pathlib import Path
import resource
import subprocess
import sys
import tempfile
import time

import wolvrix


SIMULATION_MODEL = "event-staged"
DESIGN = "design.main"
PREFIX = "grhsim-simplify-"
DECODE_PASS = "grhsim-partition-decode"
STATS_PASS = "grhsim-stats"
STATS_LABELS = {
    "-part=simplify": ("grhsim-simplify-stats", "grhsim-stats/simplify"),
    "-part=partition": ("grhsim-partition-stats", "grhsim-stats/partition"),
    "-part=emit": ("grhsim-emit-stats", "grhsim-stats/emit"),
}
OPTIMIZATION_PASSES = ("fold", "share", "cheapen", "state")
# Bound cross-pass convergence on long pipelines.
MAX_OPTIMIZATION_ROUNDS = 16
CHECKPOINT = "simplify.json"
MODEL = "model.json"
TIMING = "timing.json"


def write_json(path, value):
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        json.dump(value, stream, indent=2, allow_nan=False)
        stream.write("\n")
    temporary.replace(path)


def reset_peak_rss():
    try:
        Path("/proc/self/clear_refs").write_text("5\n", encoding="ascii")
    except OSError:
        return False
    return True


def peak_rss(reset):
    if reset:
        for line in Path("/proc/self/status").read_text(encoding="ascii").splitlines():
            if line.startswith("VmHWM:"):
                return int(line.split()[1]), "pass-window"
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss, "process-high-water"


def cpu_metrics(wall, cpu, threads):
    average_cpus = cpu / wall if wall else 0.0
    return {"wall_s": wall, "cpu_s": cpu, "mean_busy_threads": average_cpus,
            "thread_utilization": average_cpus / threads if threads else None, "threads": threads}


def measure(steps, name, threads, action, *, report_name=None, **details):
    reset = reset_peak_rss()
    wall_start = time.perf_counter()
    cpu_start = time.process_time()
    success = False
    try:
        action()
        success = True
    finally:
        cpu = time.process_time() - cpu_start
        wall = time.perf_counter() - wall_start
        rss, scope = peak_rss(reset)
        steps.append({"pass": report_name or name, **details, "success": success, **cpu_metrics(wall, cpu, threads),
                      "peak_rss_kib": rss, "peak_rss_scope": scope})
        print(f"{name} {wall:.6f}s wall {cpu:.6f}s CPU {rss} KiB RSS", flush=True)


def run_pass(session, steps, name, design, threads, args, *, keep_declared_symbols=True, **details):
    def action():
        diagnostics = session.run_pass(name, design=design, args=args, keep_declared_symbols=keep_declared_symbols)
        prefixes = {"grhsim-partition-order": ("partition ",),
                    "grhsim-partition-merge": ("partition same activity", "partition activity split",
                                               "partition split shared", "partition expression capacity"),
                    "grhsim-partition-local": ("event local plan:", "event local largest box:"),
                    "grhsim-partition-shape": ("event shape plan:",),
                    "grhsim-partition-verify-plan": ("event verification summary:",
                                                     "event local verification:",
                                                     "event shape verification:")}.get(name)
        if prefixes:
            for diagnostic in diagnostics:
                if diagnostic.get("kind") == "info" and diagnostic.get("message", "").startswith(prefixes):
                    print(diagnostic["text"], flush=True)
        require_success(session, name)

    log_name = report_name = name
    if name == STATS_PASS:
        log_name, report_name = next((STATS_LABELS[arg] for arg in args if arg in STATS_LABELS), (name, name))
    measure(steps, log_name, threads, action, report_name=report_name, **details)
    if os.environ.get("GRHSIM_TRACK_PROVENANCE") == "1":
        top = next((arg.removeprefix("-top=") for arg in args if arg.startswith("-top=")), None)
        steps[-1]["firrtl_provenance"] = session.graph_metadata(design=design, top=top)["firrtl_provenance"]


def require_success(session, name):
    if not session.history()[-1]["success"]:
        raise RuntimeError(f"{name} failed")


def read_input(session, source, top):
    suffix = source.suffix.lower()
    if suffix in {".sv", ".v"}:
        session.read_sv(str(source), out_design=DESIGN, slang_args=["--top", top] if top else [])
    elif suffix in {".fir", ".firrtl"}:
        session.read_firrtl(str(source), out_design=DESIGN, tops=[top] if top else [])
    elif suffix == ".json":
        session.read_json_file(str(source), out_design=DESIGN)
    else:
        raise ValueError(f"Unsupported simplify input extension {suffix!r}")
    require_success(session, "Read input")


def optimization_loop(session, stage_pass, stats_path):
    def probe_stats(iteration, after=None):
        stage_pass("stats", args=[f"-model-output={stats_path}"], role="optimization-probe",
                   iteration=iteration, after=after)

    probe_stats(0)
    normalized_stats = json.loads(stats_path.read_text(encoding="utf-8"))
    track_provenance = os.environ.get("GRHSIM_TRACK_PROVENANCE") == "1"
    iterations = []
    for iteration in range(1, MAX_OPTIMIZATION_ROUNDS + 1):
        accepted = False
        edits = []
        for name in OPTIMIZATION_PASSES:
            stage_pass(name, args=["-require-dead-operation"] if name == "fold" else [],
                       iteration=iteration)
            changed = session.history()[-1]["changed"]
            edit = {"pass": name, "accepted": changed}
            if name == "state":
                probe_stats(iteration, after=name)
                state = json.loads(stats_path.read_text(encoding="utf-8")).get("state")
                if state is not None:
                    edit["state"] = state
            elif changed and track_provenance:
                stage_pass("stats", role="optimization-probe", iteration=iteration, after=name)
            edits.append(edit)
            accepted |= changed
        iterations.append({"iteration": iteration, "accepted": accepted, "passes": edits})
        if not accepted:
            return normalized_stats, iterations, "fixed-point"
    print(f"simplify iteration limit {MAX_OPTIMIZATION_ROUNDS} reached", flush=True)
    if edits[-1]["accepted"]:
        stage_pass("fold", args=["-require-dead-operation"], iteration=MAX_OPTIMIZATION_ROUNDS + 1)
    return normalized_stats, iterations, "round-limit"


def elapsed_metrics(steps, wall_start, cpu_start, threads):
    wall = time.perf_counter() - wall_start
    cpu = time.process_time() - cpu_start
    rss = max([peak_rss(False)[0], *(step["peak_rss_kib"] for step in steps)])
    return {**cpu_metrics(wall, cpu, threads), "peak_rss_kib": rss}


def run_simplify(source, top, output, threads, *, frontend=None, ingest_threads=None, project_two_state=False,
               flat_output=None, session=None, checkpoint=True, keep_declared_symbols=True):
    source = source.resolve()
    output.mkdir(parents=True, exist_ok=True)
    prefix_steps = []
    passes = []
    timing = {"schema": "wolvrix.grhsim.simplify-timing.v1", "simulation_model": SIMULATION_MODEL,
              "input": str(source), "top": top, "prefix": prefix_steps, "passes": passes, "success": False}
    wall_start = time.perf_counter()
    cpu_start = time.process_time()
    try:
        with (wolvrix.Session() if session is None else nullcontext(session)) as session, \
                tempfile.TemporaryDirectory(dir=output, prefix="simplify-") as work:
            work = Path(work)
            is_checkpoint = frontend is None and source.suffix.lower() == ".json"

            def ingest():
                if frontend is None:
                    read_input(session, source, top)
                else:
                    frontend(session, top)
                    require_success(session, "Read input")

            measure(prefix_steps, "read-grh" if is_checkpoint else "ingest", 1 if is_checkpoint else ingest_threads,
                    ingest)
            if os.environ.get("GRHSIM_TRACK_PROVENANCE") == "1":
                prefix_steps[-1]["firrtl_provenance"] = session.graph_metadata(
                    design=DESIGN, top=top)["firrtl_provenance"]
            if not is_checkpoint:
                run_pass(session, prefix_steps, "xmr-resolve", DESIGN, 1, [])
                run_pass(session, prefix_steps, "hier-flatten", DESIGN, threads,
                         [f"-threads={threads}", "-sym-protect=stateful"])
            top = session.graph_metadata(design=DESIGN, top=top)["symbol"]
            timing["top"] = top
            if flat_output is not None:
                def store_flat():
                    session.store_json(design=DESIGN, output=str(flat_output), top=[top],
                                       emit_source_locations=True)
                    require_success(session, "Store flattened input")

                flat_output.parent.mkdir(parents=True, exist_ok=True)
                measure(prefix_steps, "store-flat-grh", 1, store_flat)
            stage_wall = time.perf_counter()
            stage_cpu = time.process_time()
            stage_args = [f"-top={top}", f"-threads={threads}"]

            def stage_pass(name, args=(), **details):
                pass_name = PREFIX + name
                if name == "stats":
                    pass_name = STATS_PASS
                    args = ["-part=simplify", *args]
                run_pass(session, passes, pass_name, DESIGN, threads, [*stage_args, *args],
                         keep_declared_symbols=keep_declared_symbols, **details)

            checkpoint_path = work / CHECKPOINT
            stats = work / MODEL
            try:
                if project_two_state:
                    stage_pass("two-state")
                stage_pass("import")
                stage_pass("normalize")
                normalized_stats, iterations, stop_reason = optimization_loop(session, stage_pass, stats)
                timing["normalized_model"] = normalized_stats
                timing["optimization_iterations"] = iterations
                timing["optimization_stop_reason"] = stop_reason
                # Keep decoder annotations in the verified simplify checkpoint.
                run_pass(session, passes, DECODE_PASS, DESIGN, threads, stage_args,
                         keep_declared_symbols=keep_declared_symbols)
                stage_pass("verify", args=[f"-checkpoint={checkpoint_path}"] if checkpoint else [])
                stage_pass("stats", args=[f"-model-output={stats}"], role="final")
            finally:
                timing["simplify"] = elapsed_metrics(passes, stage_wall, stage_cpu, threads)

            timing["model"] = json.loads(stats.read_text(encoding="utf-8"))
            timing["operation_count"] = timing["model"]["operation_count"]
            if checkpoint:
                checkpoint_path.replace(output / CHECKPOINT)
                timing["checkpoint"] = str(output / CHECKPOINT)
            stats.replace(output / MODEL)
            timing["success"] = True
    except Exception as error:
        timing["error"] = str(error)
        raise
    finally:
        timing["pipeline"] = elapsed_metrics(prefix_steps + passes, wall_start, cpu_start, None)
        write_json(output / TIMING, timing)
    print(f"Verified {top} with {timing['operation_count']} operations", flush=True)
    return timing


def run_case(source, top, output, threads):
    output.mkdir(parents=True, exist_ok=True)
    log_path = output / "run.log"
    command = [sys.executable, "-S", str(Path(__file__).resolve()), "--simulation-model", SIMULATION_MODEL,
               "--threads", str(threads), "run", "--input", str(source), "--output", str(output)]
    if top:
        command.extend(("--top", top))
    timing_path = output / TIMING
    previous_time = timing_path.stat().st_mtime_ns if timing_path.exists() else None
    with log_path.open("w", encoding="utf-8") as log:
        result = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, check=False)
    if not timing_path.is_file() or timing_path.stat().st_mtime_ns == previous_time:
        timing = {"success": False, "error": f"simplify exited with status {result.returncode}"}
    else:
        timing = json.loads(timing_path.read_text(encoding="utf-8"))
        timing["success"] = result.returncode == 0 and timing["success"]
        timing["timing"] = str(timing_path)
    timing["exit_status"] = result.returncode
    timing["log"] = str(log_path)
    return timing


def total_metrics(rows, threads):
    wall = sum(row["wall_s"] for row in rows)
    cpu = sum(row["cpu_s"] for row in rows)
    rss = max((row["peak_rss_kib"] for row in rows), default=0)
    return {"invocations": len(rows), **cpu_metrics(wall, cpu, threads), "peak_rss_kib": rss}


def totals_by_pass(results, key):
    grouped = {}
    for case in results:
        for step in case[key]:
            grouped.setdefault(step["pass"], []).append(step)
    return {name: total_metrics(rows, rows[0]["threads"]) for name, rows in grouped.items()}


def run_suite(cases, top, output, threads, suite):
    if not cases:
        raise ValueError(f"No input files for {suite}")

    results = []
    wall_start = time.perf_counter()
    for case in cases:
        timing = run_case(case, top, output / case.stem, threads)
        row = {"case": case.stem, "source": str(case), **timing}
        results.append(row)
        print(f"{'PASS' if row['success'] else 'FAIL'} {case.stem} {row['log']}", flush=True)

    passed = [row for row in results if row["success"]]
    write_json(output / "summary.json", {"schema": f"wolvrix.grhsim.simplify-{suite}.v1", "simulation_model": SIMULATION_MODEL,
                                        "threads": threads, "total": len(cases), "passed": len(passed),
                                        "failed": len(cases) - len(passed), "wall_s": time.perf_counter() - wall_start,
                                        "operation_count_total": sum(row["operation_count"] for row in passed),
                                        "prefix_pass_totals": totals_by_pass(passed, "prefix"),
                                        "prefix_total": total_metrics([step for row in passed for step in row["prefix"]], None),
                                        "pass_totals": totals_by_pass(passed, "passes"),
                                        "simplify_total": total_metrics([row["simplify"] for row in passed], threads),
                                        "pipeline_total": total_metrics([row["pipeline"] for row in passed], None),
                                        "cases": results})
    print(f"{suite} {len(passed)}/{len(cases)} passed", flush=True)
    return 0 if len(passed) == len(cases) else 1


def checkpoint_identity(path, data):
    return {"path": str(path), "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}


def check_determinism(source, top, output, threads, expected_fixed_points):
    if threads < 2:
        raise ValueError("The multithreaded determinism run requires at least two threads")
    one = output / "threads-1"
    many = output / f"threads-{threads}"
    runs = [run_case(source, top, one, 1), run_case(source, top, many, threads)]
    passed = all(run["success"] for run in runs)
    identical = False
    fixed_points = None
    if passed:
        paths = (one / CHECKPOINT, many / CHECKPOINT)
        documents = tuple(path.read_bytes() for path in paths)
        identical = documents[0] == documents[1]
        for run, path, data in zip(runs, paths, documents):
            run["checkpoint_identity"] = checkpoint_identity(path, data)
        if expected_fixed_points is not None:
            fixed_points = sum(op["kind"] == "grhsim.fixedPoint"
                               for graph in json.loads(documents[0])["graphs"] for op in graph["ops"])
    success = identical and (expected_fixed_points is None or fixed_points == expected_fixed_points)
    write_json(output / "summary.json", {"schema": "wolvrix.grhsim.simplify-determinism.v1", "simulation_model": SIMULATION_MODEL,
                                        "input": str(source), "threads": [1, threads], "identical": identical,
                                        "success": success, "fixed_points": fixed_points,
                                        "expected_fixed_points": expected_fixed_points,
                                        "runs": runs})
    print(f"{source.name} checkpoint comparison at 1 and {threads} threads: "
          f"{'identical' if identical else 'failed'}", flush=True)
    if expected_fixed_points is not None and fixed_points != expected_fixed_points:
        print(f"Expected {expected_fixed_points} fixed-point operations, found {fixed_points}", flush=True)
    return 0 if success else 1


def check_checkpoint_replay(source, top, output, threads):
    original = output / "original"
    result = run_case(source, top, original, threads)
    summary = {"schema": "wolvrix.grhsim.simplify-checkpoint-replay.v1", "run": result, "passes": [], "success": False}
    try:
        if not result["success"]:
            raise RuntimeError(f"Simplify failed, see {result['log']}")

        checkpoint = original / CHECKPOINT
        graphs = json.loads(checkpoint.read_text(encoding="utf-8"))["graphs"]
        top_graph = next(graph for graph in graphs if graph["symbol"] == top)
        fixed_points = [op for op in top_graph["ops"] if op["kind"] == "grhsim.fixedPoint"]
        bodies = [graph for graph in graphs if graph["symbol"] != top]
        if len(fixed_points) != 1 or len(bodies) != 1:
            raise RuntimeError("Expected one fixed-point operation and one private body graph")
        summary["body_graph"] = bodies[0]["symbol"]
        summary["body_operation_count"] = len(bodies[0]["ops"])

        replay_checkpoint = output / CHECKPOINT
        replay_stats = output / MODEL
        pass_args = [f"-top={top}", f"-threads={threads}"]
        with wolvrix.Session() as session:
            measure(summary["passes"], "read-grh", 1, lambda: read_input(session, checkpoint, top))
            run_pass(session, summary["passes"], PREFIX + "verify", DESIGN, threads,
                     [*pass_args, f"-checkpoint={replay_checkpoint}"])
            run_pass(session, summary["passes"], STATS_PASS, DESIGN, threads,
                     [*pass_args, "-part=simplify", f"-model-output={replay_stats}"])
        summary["same_checkpoint"] = checkpoint.read_bytes() == replay_checkpoint.read_bytes()
        summary["same_model"] = result["model"] == json.loads(replay_stats.read_text(encoding="utf-8"))
        summary["success"] = summary["same_checkpoint"] and summary["same_model"]
        if not summary["success"]:
            raise RuntimeError("Checkpoint replay changed the serialized graph or statistics")
    finally:
        write_json(output / "summary.json", summary)
    print("Fixed-point checkpoint replay preserved graph and statistics", flush=True)


def main():
    parser = argparse.ArgumentParser(description="Run the GRHSIM simplify passes")
    parser.add_argument("--simulation-model", choices=[SIMULATION_MODEL], default=SIMULATION_MODEL)
    parser.add_argument("--threads", type=int, default=4)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("run", "determinism", "checkpoint-test"):
        command = commands.add_parser(name)
        command.add_argument("--input", type=Path, required=True)
        command.add_argument("--top", required=name == "checkpoint-test")
        command.add_argument("--output", type=Path, required=True)
        if name == "determinism":
            command.add_argument("--fixed-points", type=int)
    hdlbits = commands.add_parser("hdlbits")
    hdlbits.add_argument("--dut-dir", type=Path, required=True)
    hdlbits.add_argument("--output", type=Path, required=True)
    firrtl = commands.add_parser("firrtl")
    firrtl.add_argument("--inputs", type=Path, nargs="+", required=True)
    firrtl.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.threads < 1:
        parser.error("--threads must be positive")
    if args.command == "run":
        run_simplify(args.input, args.top, args.output, args.threads)
        return 0
    if args.command == "hdlbits":
        return run_suite(sorted(args.dut_dir.glob("dut_*.v")), "top_module", args.output, args.threads, "hdlbits")
    if args.command == "firrtl":
        return run_suite(args.inputs, None, args.output, args.threads, "firrtl")
    if args.command == "checkpoint-test":
        check_checkpoint_replay(args.input, args.top, args.output, args.threads)
        return 0
    return check_determinism(args.input, args.top, args.output, args.threads, args.fixed_points)


if __name__ == "__main__":
    raise SystemExit(main())

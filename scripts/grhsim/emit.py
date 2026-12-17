#!/usr/bin/env python3
"""Generate, compile, and compare GRHSIM event-staged simulation models."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, nullcontext
import csv
import difflib
import filecmp
import json
import os
from pathlib import Path
import resource
import shutil
import subprocess
import sys
import tempfile
import time

from grhsim import simplify, partition


ROOT = Path(__file__).resolve().parents[2]
HDLBITS = ROOT / "testcase/hdlbits"
F50_MAKEFILE = ROOT / "scripts/f50/semantics.mk"
F50_FIXTURES = ROOT / "wolvrix/tests/emit/data/f50"
MODELS = ("event", "event-staged")
STEPS = ("local", "shape", "verify-plan", "stats", "skeleton", "emit")
GENERATION_SWITCHES = {
    "inline-limits": ("skeleton",),
    "activity-word-registers": ("shape", "skeleton"),
    "elide-perf-counters": ("shape", "skeleton"),
    "segment-large-supernodes": ("shape",),
}
PARTITION_PLAN = "partition-plan.json"
TIMING = "emit-timing.json"
TIMING_COLUMNS = ("status", "generate_wall_s", "generate_cpu_s", "cpp_files", "cpp_lines",
                  "compile_wall_s", "compile_cpu_s", "test_driver_link_wall_s")


def run_emit(source, top, output, model_dir, args, *, verify_only=False,
               session=None, checkpoint=True, provenance_passes=()):
    passes = []
    wall, cpu = time.perf_counter(), time.process_time()
    timing = {"schema": "wolvrix.grhsim.emit-timing.v1", "input": str(source),
              "passes": passes, "success": False}
    try:
        replay = session is None
        with (simplify.wolvrix.Session() if replay else nullcontext(session)) as session:
            if replay:
                simplify.measure(passes, "read-partition-checkpoint", 1, lambda: simplify.read_input(session, source, top))
            if replay or not top:
                top = session.graph_metadata(design=simplify.DESIGN, top=top)["symbol"]
            timing["top"] = top
            common = [f"-top={top}", f"-threads={args.threads}"]
            options = {
                "shape": [f"-max-function-ops={args.max_function_ops}"],
                "verify-plan": [f"-checkpoint={output / PARTITION_PLAN}"] if checkpoint else [],
                "stats": ["-part=emit", f"-model-output={output / 'model.json'}"],
                "skeleton": [f"-max-function-ops={args.max_function_ops}",
                             f"-max-tu-functions={args.max_tu_functions}",
                             f"-max-eval-rounds={args.max_eval_rounds}"],
                "emit": [f"-output={model_dir}"],
            }
            for budget in ("gsim-byte-node-budget", "gsim-byte-batch-budget"):
                value = getattr(args, budget.replace("-", "_"), None)
                if value is not None:
                    options["skeleton"].append(f"-{budget}={value}")
            segment_max_ops = getattr(args, "segment_max_ops", None)
            if segment_max_ops is not None:
                options["shape"].append(f"-segment-max-ops={segment_max_ops}")
            if getattr(args, "dynamic_counts", False):
                for name in ("shape", "skeleton", "emit"):
                    options[name].append("-dynamic-counts=1")
            if os.environ.get("GRHSIM_EVENT_SAMPLE") == "1":
                options["shape"].append("-sample-state=1")
                options["emit"].append("-sample-state=1")
            activity_word_dispatch = os.environ.get("GRHSIM_ACTIVITY_WORD_DIRECT_DISPATCH")
            if activity_word_dispatch in ("1", "2"):
                options["skeleton"].append(f"-activity-word-direct-dispatch={activity_word_dispatch}")
            for switch, steps in GENERATION_SWITCHES.items():
                setting = getattr(args, switch.replace("-", "_"), None)
                # The pass also handles environment overrides for direct users.
                # A compiler-only request must reach both planning steps here.
                if (switch == "elide-perf-counters" and setting is None
                        and not os.environ.get("GRHSIM_EVENT_ELIDE_PERF_COUNTERS")
                        and "-DWOLVRIX_GRHSIM_PERF=1" in getattr(args, "cxxflags", "").split()):
                    setting = 0
                if setting is not None:
                    for step in steps:
                        options[step].append(f"-{switch}={int(setting)}")
            round_continuation = getattr(args, "round_continuation", None)
            if round_continuation is not None:
                options["shape"].append(f"-round-continuation={round_continuation}")
            dispatch = getattr(args, "dispatch", None)
            if dispatch is not None:
                options["shape"].append(f"-dispatch={dispatch}")
                options["skeleton"].append(f"-dispatch={dispatch}")
            for name in (STEPS[:3] if verify_only else STEPS):
                if name == "stats":
                    pass_name = simplify.STATS_PASS
                elif name == "emit":
                    pass_name = "grhsim-emit"
                else:
                    pass_name = f"grhsim-partition-{name}"
                simplify.run_pass(session, passes, pass_name, simplify.DESIGN,
                                args.threads, [*common, *options.get(name, [])])
                if name == "verify-plan" and os.environ.get("GRHSIM_TRACK_PROVENANCE") == "1":
                    coverage = passes[-1]["firrtl_provenance"]
                    if coverage["missing"]:
                        raise ValueError(f"FIRRTL provenance missing for {coverage['missing']} operations")
            if os.environ.get("GRHSIM_TRACK_PROVENANCE") == "1" and not verify_only:
                path = output / "model.json"
                stats = json.loads(path.read_text(encoding="utf-8"))
                stats["firrtl_provenance"] = [
                    {"pass": step["pass"], **step["firrtl_provenance"]}
                    for step in (*provenance_passes, *passes) if "firrtl_provenance" in step
                ]
                simplify.write_json(path, stats)
        timing["success"] = True
    except Exception as error:
        timing["error"] = str(error)
        raise
    finally:
        timing["pipeline"] = simplify.elapsed_metrics(passes, wall, cpu, args.threads)
        simplify.write_json(output / TIMING, timing)


def generate_staged(source, top, output, model_dir, args, *, frontend=None, ingest_threads=None, flat_output=None,
                    overwrite=True, from_simplify=False, from_partition=False, hdlbits_alias=False, checkpoints=True):
    if model_dir == output or model_dir in output.parents:
        raise ValueError(f"Model output overlaps the checkpoint directory: {model_dir}")
    output.mkdir(parents=True, exist_ok=True)
    model_dir.parent.mkdir(parents=True, exist_ok=True)
    if model_dir.is_symlink() or (model_dir.exists() and not model_dir.is_dir()):
        raise ValueError(f"Model output must be a directory: {model_dir}")
    if model_dir.exists() and any(model_dir.iterdir()) and not overwrite:
        raise ValueError(f"Model output directory is not empty: {model_dir}")
    with (nullcontext() if from_partition else simplify.wolvrix.Session()) as session, \
            tempfile.TemporaryDirectory(dir=model_dir.parent, prefix=f".{model_dir.name}-") as work:
        provenance_passes = []
        if session is not None:
            first, second = output / "simplify", output / "partition"
            is_checkpoint = frontend is None and source.suffix.lower() == ".json"
            if not from_simplify:
                result = simplify.run_simplify(source, top, first, args.threads, frontend=frontend,
                                              ingest_threads=ingest_threads, project_two_state=True,
                                              flat_output=flat_output, session=session, checkpoint=checkpoints,
                                              keep_declared_symbols=is_checkpoint)
                top = result["top"]
                if os.environ.get("GRHSIM_TRACK_PROVENANCE") == "1":
                    provenance_passes.extend([*result["prefix"], *result["passes"]])
            second_result = partition.run_partition(source, top, second, args.threads, args.capacity,
                              session=session, load_checkpoint=from_simplify, checkpoint=checkpoints,
                              keep_declared_symbols=is_checkpoint,
                              fixed_cost=getattr(args, "fixed_cost", 0),
                              boundary_cost=getattr(args, "boundary_cost", None),
                              partition_mode=getattr(args, "partition_mode", None),
                              partition_profile=getattr(args, "partition_profile", None),
                              event_contract=getattr(args, "event_contract", None),
                              semantic_ownership_output=getattr(args, "semantic_ownership_output", None),
                              unbounded_same_source=getattr(args, "unbounded_same_source", False),
                              unbounded_writes=getattr(args, "unbounded_writes", False),
                              exact_wake_sources=getattr(args, "exact_wake_sources", False),
                              same_activity=getattr(args, "same_activity", None),
                              split_activity=getattr(args, "split_activity", False),
                              split_activity_min_members=getattr(args, "split_activity_min_members", None),
                              duplicate_epsilon=getattr(args, "duplicate_epsilon", None),
                              activity_driven_outputs=getattr(args, "activity_driven_outputs", None),
                              cross_node_values=os.environ.get("WOLVRIX_GRHSIM_CROSS_NODE_VALUES") == "1")
            top = second_result["top"]
            if os.environ.get("GRHSIM_TRACK_PROVENANCE") == "1":
                provenance_passes.extend(second_result["passes"])
        candidate = Path(work) / "generated"
        candidate.mkdir()
        run_emit(source, top, output, candidate, args, session=session, checkpoint=checkpoints,
                   provenance_passes=provenance_passes)
        if hdlbits_alias:
            write_hdlbits_alias(candidate)
        publish_model(candidate, model_dir)


def publish_model(candidate, model_dir):
    previous = candidate.with_name("previous")
    if model_dir.exists():
        model_dir.replace(previous)
    try:
        candidate.replace(model_dir)
    except BaseException:
        if previous.exists():
            previous.replace(model_dir)
        raise


def generate_from_existing_entry(source, top, output, model_dir, args, *, frontend=None, ingest_threads=None,
                                 flat_output=None, final_output=None, roundtrip_output=None,
                                 overwrite=True, checkpoints=True):
    output.mkdir(parents=True, exist_ok=True)
    wall, cpu = time.perf_counter(), time.process_time()
    row = {"schema": "wolvrix.grhsim.end-to-end.v1", "source": str(source), "model": "event-staged",
           "threads": args.threads, "capacity": args.capacity, "success": False,
           "compile": {"status": "not-requested"}}
    checkpoint = output / PARTITION_PLAN
    try:
        with measure_staged_generation(row, output, wall, cpu):
            generate_staged(source, top, output, model_dir, args, frontend=frontend, ingest_threads=ingest_threads,
                            flat_output=flat_output, overwrite=overwrite, checkpoints=checkpoints)
        row["generated"] = emitted_sources(model_dir)
        if final_output is not None:
            copy_checkpoint(checkpoint, final_output)
        if roundtrip_output is not None:
            replay = output / "roundtrip"
            replay.mkdir(exist_ok=True)
            run_emit(checkpoint, None, replay, model_dir, args, verify_only=True)
            if not filecmp.cmp(checkpoint, replay / checkpoint.name, shallow=False):
                raise ValueError("Partition plan checkpoint round trip changed stable GRH JSON bytes")
            copy_checkpoint(replay / checkpoint.name, roundtrip_output)
        row["success"] = True
    except Exception as error:
        row["error"] = str(error)
        raise
    finally:
        simplify.write_json(output / "timing.json", row)


def copy_checkpoint(source, destination):
    if source == destination:
        return
    destination.parent.mkdir(parents=True, exist_ok=True)
    with (tempfile.NamedTemporaryFile(dir=destination.parent, delete=False) as stream,
          source.open("rb") as original):
        shutil.copyfileobj(original, stream)
        temporary = Path(stream.name)
    temporary.replace(destination)


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_hdlbits_alias(model):
    header = model / "grhsim_top_module.hpp"
    if header.exists():
        return
    manifest = read_json(model / "manifest.json")
    header.write_text(f'#pragma once\n#include "{manifest["header"]}"\n'
                      f'using GrhSIM_top_module = {manifest["class"]};\n', encoding="ascii")


def emitted_sources(model):
    files = sorted(path for path in model.rglob("*")
                   if path.suffix in {".cpp", ".hpp", ".c", ".h", ".cc", ".inc"})
    lines = 0
    for path in files:
        with path.open("rb") as stream:
            lines += sum(1 for _ in stream)
    return {"cpp_files": len(files), "cpp_lines": lines,
            "cpp_bytes": sum(path.stat().st_size for path in files)}


def model_archive(model):
    manifest_path = model / "manifest.json"
    if manifest_path.is_file():
        archive = read_json(manifest_path).get("archive")
        if isinstance(archive, str) and (model / archive).is_file():
            return model / archive
    for line in (model / "Makefile").read_text(encoding="utf-8").splitlines():
        name, separator, archive = line.partition(":=")
        if separator and name.strip() == "LIB":
            path = model / archive.strip()
            if path.is_file():
                return path
    archives = sorted(model.glob("libgrhsim_*.a"))
    if len(archives) != 1:
        raise ValueError(f"Expected one generated GRHSIM archive under {model}")
    return archives[0]


def compile_command(args, *target):
    return ["make", "--no-print-directory", *target, f"CXX={args.cxx}",
            f"CXXFLAGS={args.cxxflags}"]


def subprocess_metrics(command, log_path, *, threads, cwd=ROOT):
    usage_before = resource.getrusage(resource.RUSAGE_CHILDREN)
    start = time.perf_counter()
    with log_path.open("w", encoding="utf-8") as log:
        status = subprocess.run(command, cwd=cwd, stdout=log, stderr=subprocess.STDOUT, check=False).returncode
    usage = resource.getrusage(resource.RUSAGE_CHILDREN)
    wall = time.perf_counter() - start
    cpu = usage.ru_utime + usage.ru_stime - usage_before.ru_utime - usage_before.ru_stime
    return {**simplify.cpu_metrics(wall, cpu, threads), "peak_rss_kib": usage.ru_maxrss,
            "peak_rss_scope": "child-process-high-water", "exit_status": status, "log": str(log_path)}


def require_command(row, name, command, output, *, threads, cwd=ROOT):
    result = subprocess_metrics(command, output / f"{name}.log", threads=threads, cwd=cwd)
    row[name] = result
    if result["exit_status"]:
        raise RuntimeError(f"{name} exited with status {result['exit_status']}; see {result['log']}")


def compile_model(row, model, output, args):
    require_command(row, "compile", compile_command(args, "-C", str(model), f"-j{args.compile_jobs}"),
                    output, threads=args.compile_jobs)


def run_hdlbits_driver(row, case, model, output, args):
    variables = [f"DUT={case}", f"GRHSIM_TEST_MODEL_DIR={model}", f"GRHSIM_TEST_MODEL_ARCHIVE={model_archive(model)}",
                 f"GRHSIM_TEST_DRIVER={output / 'driver'}", f"GRHSIM_TEST_CXX={args.cxx}",
                 f"GRHSIM_TEST_CXXFLAGS={args.cxxflags}"]
    for phase, make_target in (("link", "_grhsim_emit_hdlbits_driver"), ("simulate", "_grhsim_emit_hdlbits_run")):
        command = ["make", "--no-print-directory", make_target, *variables]
        require_command(row, phase, command, output, threads=1)


def staged_timings(output, from_partition):
    files = (TIMING,) if from_partition else (f"simplify/{simplify.TIMING}", f"partition/{partition.TIMING}", TIMING)
    return {path: path.stat().st_mtime_ns for file in files if (path := output / file).is_file()}


@contextmanager
def measure_staged_generation(row, output, wall, cpu, *, from_partition=False):
    previous = staged_timings(output, from_partition)
    try:
        yield
    finally:
        paths = [path for path, stamp in staged_timings(output, from_partition).items()
                 if previous.get(path) != stamp]
        row["pass_timings"] = [str(path) for path in paths]
        passes = []
        for path in paths:
            timing = read_json(path)
            passes.extend(step for group in ("prefix", "read", "passes") for step in timing.get(group, []))
        row["generation"] = simplify.elapsed_metrics(passes, wall, cpu, None)


def begin_generation(row, source, output, model, args):
    started = time.perf_counter()
    cpu = time.process_time()
    if args.model == "event-staged":
        with measure_staged_generation(row, output, started, cpu, from_partition=args.from_partition):
            generate_staged(source, args.top, output, model, args, from_simplify=args.from_simplify,
                            from_partition=args.from_partition,
                            hdlbits_alias=args.kind == "hdlbits", checkpoints=not args.no_checkpoints)
        return
    from grhsim.profile import profile_actions

    passes = row["passes"] = []
    try:
        with profile_actions(passes):
            if args.kind == "hdlbits":
                from wolvrix_hdlbits_grhsim import run_pipeline as run_event_hdlbits

                # The event emitter expects an empty destination.
                with tempfile.TemporaryDirectory(dir=output, prefix="event-") as work:
                    work = Path(work)
                    candidate = work / "generated"
                    candidate.mkdir()
                    run_event_hdlbits(source, candidate, None, None)
                    (work / f"{source.stem}_flat.grh.json").replace(output / f"{source.stem}_flat.grh.json")
                    publish_model(candidate, model)
            else:
                from f50.emit_semantics import emit_fixture

                emit_fixture(source, model, args.capacity, "split-compute-nba")
    finally:
        row["generation"] = simplify.elapsed_metrics(passes, started, cpu, None)


def event_codegen_deferred(error):
    return any(diagnostic["pass"] == "grhsim-partition-skeleton" and
               diagnostic["kind"] == "error" and
               diagnostic["message"].startswith(partition.EVENT_TWO_LAYER_MODE + " ")
               for diagnostic in getattr(error, "diagnostics", ()))


def run_case(args):
    source, output = args.input.resolve(), args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    model = output / "model"
    row = {"schema": "wolvrix.grhsim.end-to-end.v1", "case": args.case or source.stem, "source": str(source),
           "model": args.model, "capacity": args.capacity, "threads": args.threads, "success": False,
           "cxx": args.cxx, "cxxflags": args.cxxflags, "compile_jobs": args.compile_jobs}
    try:
        if args.kind == "trace":
            for name in ("trace.txt", "trace.txt.tmp"):
                (output / name).unlink(missing_ok=True)
        begin_generation(row, source, output, model, args)
        row["generated"] = emitted_sources(model)
        if not args.generate_only:
            compile_model(row, model, output, args)
            if args.kind == "hdlbits":
                run_hdlbits_driver(row, args.case, model, output, args)
            elif args.kind == "trace":
                command = ["make", "--no-print-directory", "-f", str(F50_MAKEFILE),
                           f"MODEL={args.case}", f"DRIVER_CXX={args.cxx}", f"DRIVER_FLAGS={args.cxxflags}"]
                require_command(row, "link", [*command, "driver"], output, threads=1, cwd=output)
                require_command(row, "trace", [*command, "--assume-old=driver", "run-model"],
                                output, threads=1, cwd=output)
        else:
            row["compile"] = {"status": "not-requested"}
        row["success"] = True
    except Exception as error:
        row["error"] = str(error)
        if not event_codegen_deferred(error):
            print(f"{row['case']} {args.model}: {error}", file=sys.stderr, flush=True)
    finally:
        simplify.write_json(output / "timing.json", row)
    return 0 if row["success"] else 1


def run_worker(args, case, source, output, capacity, *, kind, top):
    output.mkdir(parents=True, exist_ok=True)
    command = [sys.executable, "-S", str(Path(__file__).resolve()),
               "--threads", str(args.threads), "--capacity", str(capacity),
               "--max-function-ops", str(args.max_function_ops), "--max-tu-functions", str(args.max_tu_functions),
               "--max-eval-rounds", str(args.max_eval_rounds), "--cxx", args.cxx,
               f"--cxxflags={args.cxxflags}", "--compile-jobs", str(args.compile_jobs)]
    segment_max_ops = getattr(args, "segment_max_ops", None)
    if segment_max_ops is not None:
        command.extend(["--segment-max-ops", str(segment_max_ops)])
    if args.dynamic_counts:
        command.append("--dynamic-counts")
    if args.model == "event-staged":
        command.extend(partition.partition_arguments(
            capacity, fixed_cost=args.fixed_cost, boundary_cost=args.boundary_cost,
            partition_mode=args.partition_mode, partition_profile=args.partition_profile,
            event_contract=args.event_contract,
            unbounded_same_source=args.unbounded_same_source, unbounded_writes=args.unbounded_writes,
            exact_wake_sources=args.exact_wake_sources,
            same_activity=args.same_activity, split_activity=args.split_activity,
            split_activity_min_members=args.split_activity_min_members, prefix="--")[1:])
        if args.duplicate_epsilon is not None:
            command.append(f"--duplicate-epsilon={args.duplicate_epsilon}")
        for switch in GENERATION_SWITCHES:
            setting = getattr(args, switch.replace("-", "_"))
            if setting is not None:
                command.append(f"--{switch}={setting}")
    command.extend(["run", "--model", args.model, "--kind", kind, "--case", case,
                    "--input", str(source), "--top", top, "--output", str(output)])
    environment = {key: value for key, value in os.environ.items()
                   if key not in {"MAKEFLAGS", "MFLAGS", "MAKEOVERRIDES"}}
    log = output / "run.log"
    timing = output / "timing.json"
    timing.unlink(missing_ok=True)
    with log.open("w", encoding="utf-8") as stream:
        status = subprocess.run(command, stdout=stream, stderr=subprocess.STDOUT,
                                env=environment, check=False).returncode
    row = read_json(timing) if timing.is_file() else {"case": case, "source": str(source),
                                                    "success": False, "error": f"Worker exited with status {status}"}
    row["success"] = row["success"] and status == 0
    row["exit_status"] = status
    row["run_log"] = str(log)
    print(f"{'PASS' if row['success'] else 'FAIL'} {args.model} {case} "
          f"{capacity if kind == 'trace' else ''} {log}", flush=True)
    return row


def summarize(path, args, rows, elapsed):
    passed = [row for row in rows if row["success"]]
    measured_passes = []
    for row in rows:
        steps = list(row.get("passes", []))
        for timing in row.get("pass_timings", []):
            data = read_json(Path(timing))
            steps.extend(step for group in ("prefix", "read", "passes") for step in data.get(group, []))
        measured_passes.append({"passes": steps})
    result = {"schema": "wolvrix.grhsim.end-to-end-suite.v1", "model": args.model,
              "total": len(rows), "passed": len(passed), "failed": len(rows) - len(passed),
              "wall_s": elapsed, "pass_totals": simplify.totals_by_pass(measured_passes, "passes"),
              "generation_total": simplify.total_metrics([row["generation"] for row in rows
                                                        if "generation" in row], None),
              "archive_compile_total": simplify.total_metrics([row["compile"] for row in rows
                                                             if "compile" in row], args.compile_jobs),
              "driver_compile_total": simplify.total_metrics([row["link"] for row in rows if "link" in row], 1),
              "generated_total": {name: sum(row.get("generated", {}).get(name, 0) for row in rows)
                                  for name in ("cpp_files", "cpp_lines")},
              "cases": rows}
    simplify.write_json(path, result)
    write_case_timings(path.parent / "case-timings.tsv", rows)
    print(f"{args.model}: {len(passed)}/{len(rows)} passed", flush=True)
    return 0 if len(passed) == len(rows) else 1


def run_hdlbits(args):
    path = args.output.resolve() / args.model
    path.mkdir(parents=True, exist_ok=True)
    start = time.perf_counter()

    def job(dut):
        return run_worker(args, dut, HDLBITS / f"dut/dut_{dut}.v", path / dut, args.capacity,
                          kind="hdlbits", top="top_module")

    with ThreadPoolExecutor(max_workers=args.case_jobs) as executor:
        rows = list(executor.map(job, args.duts))
    return summarize(path / "summary.json", args, rows, time.perf_counter() - start)


def case_timing(row):
    values = []
    for group, fields in (("generation", ("wall_s", "cpu_s")), ("generated", ("cpp_files", "cpp_lines")),
                          ("compile", ("wall_s", "cpu_s")), ("link", ("wall_s",))):
        values.extend(row.get(group, {}).get(field) for field in fields)
    return ["pass" if row["success"] else "fail", *values]


def write_case_timings(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, delimiter="\t")
        writer.writerow(["case", "capacity", *TIMING_COLUMNS])
        for row in rows:
            writer.writerow([row["case"], row.get("capacity"), *case_timing(row)])


def compare_hdlbits(path):
    indexes = {name: {row["case"]: row for row in read_json(path / name / "summary.json")["cases"]}
               for name in MODELS}
    rows = []
    for case in sorted(set().union(*(set(index) for index in indexes.values()))):
        sides = {name: index.get(case) for name, index in indexes.items()}
        statuses = {name: "missing" if row is None else "pass" if row["success"] else "fail"
                    for name, row in sides.items()}
        rows.append({"case": case, "status": statuses, **sides})
    result = {"schema": "wolvrix.grhsim.hdlbits-comparison.v1", "total": len(rows),
              "passed": {name: sum(row["status"][name] == "pass" for row in rows) for name in MODELS},
              "differences": [row["case"] for row in rows if len(set(row["status"].values())) > 1],
              "cases": rows}
    simplify.write_json(path / "comparison.json", result)
    with (path / "comparison.tsv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, delimiter="\t")
        writer.writerow(["case", *(f"{model}_{column}" for model in MODELS for column in TIMING_COLUMNS)])
        for row in rows:
            values = [row["case"]]
            for model in MODELS:
                values.extend(case_timing(row[model]) if row[model]
                              else ["missing", *([None] * (len(TIMING_COLUMNS) - 1))])
            writer.writerow(values)
    print(f"HDLBits: {result['passed']} of {len(rows)}, different statuses {result['differences']}", flush=True)
    return 0 if all(count == len(rows) for count in result["passed"].values()) else 1


def trace_file(output):
    complete = output / "trace.txt"
    return complete if complete.is_file() else output / "trace.txt.tmp"


def compare_traces(output, rows):
    compared = []
    for row in rows:
        case, capacity = row["case"], str(row["capacity"])
        baseline = trace_file(output / "event" / case / capacity)
        staged = trace_file(output / "event-staged" / case / capacity)
        if baseline.is_file() and staged.is_file():
            old = baseline.read_bytes()
            new = staged.read_bytes()
            diff_path = staged.parent / "trace.diff"
            diff_path.write_bytes(b"".join(difflib.diff_bytes(
                difflib.unified_diff, old.splitlines(keepends=True), new.splitlines(keepends=True),
                fromfile=os.fsencode(baseline), tofile=os.fsencode(staged))))
            complete = baseline.name == staged.name == "trace.txt"
            status = "pass" if old == new and complete else "incomplete" if old == new else "different"
            compared.append({"case": case, "capacity": row["capacity"], "status": status,
                             "event": str(baseline), "event-staged": str(staged), "diff": str(diff_path)})
        else:
            compared.append({"case": case, "capacity": row["capacity"], "status": "unavailable",
                             "event": str(baseline), "event-staged": str(staged)})
    simplify.write_json(output / "comparison.json", {"schema": "wolvrix.grhsim.trace-comparison.v1",
                                                  "passed": sum(row["status"] == "pass" for row in compared),
                                                  "total": len(compared), "cases": compared})
    return 0 if all(row["status"] == "pass" for row in compared) else 1


def run_traces(args):
    output = args.output.resolve()
    path = output / args.model
    path.mkdir(parents=True, exist_ok=True)
    start = time.perf_counter()
    args.cxxflags += " -DWOLVRIX_GRHSIM_PERF=1"
    if args.model == "event-staged":
        args.dynamic_counts = True
    rows = [run_worker(args, case, F50_FIXTURES / f"{case}.sv", path / case / str(capacity), capacity,
                       kind="trace", top="top")
            for case in args.cases for capacity in args.capacities]
    status = summarize(path / "summary.json", args, rows, time.perf_counter() - start)
    if args.model == "event-staged" and (output / "event/summary.json").is_file():
        return max(status, compare_traces(output, rows))
    return status


def check_entry_frontend(output):
    expected = {
        "SV filelist": ("event-staged", ("ingest", "xmr-resolve", "hier-flatten", "store-flat-grh")),
        "sources manifest": ("firrtl/event-staged", ("ingest", "xmr-resolve", "hier-flatten", "store-flat-grh")),
        "flattened checkpoint": ("resume/event-staged", ("read-grh",)),
    }
    for entry, (directory, prefix) in expected.items():
        timing = read_json(output / directory / "simplify" / simplify.TIMING)
        actual = tuple(step["pass"] for step in timing["prefix"])
        if actual != prefix or timing["passes"][0]["pass"] != "grhsim-simplify-two-state":
            raise ValueError(f"Unexpected {entry} frontend: {actual}")
        print(f"{entry}: {', '.join(actual)}", flush=True)
    original = output / "event-staged/simplify" / simplify.CHECKPOINT
    replay = output / "resume/event-staged/simplify" / simplify.CHECKPOINT
    if not filecmp.cmp(original, replay, shallow=False):
        raise ValueError("Resuming the flat GRH changed the simplify checkpoint")
    if not filecmp.cmp(output / "final.json", output / "roundtrip.json", shallow=False):
        raise ValueError("Replaying the final checkpoint changed its bytes")
    without_checkpoints = output / "no-checkpoints"
    for path in ("flat.json", "final.json", "roundtrip.json", f"event-staged/simplify/{simplify.CHECKPOINT}",
                 f"event-staged/partition/{partition.CHECKPOINT}", f"event-staged/{PARTITION_PLAN}"):
        if (without_checkpoints / path).exists():
            raise ValueError(f"Unexpected checkpoint with persistence disabled: {path}")
    original_model = output / "model"
    replay_model = without_checkpoints / "model"
    original_names = {path.name for path in original_model.iterdir()}
    if original_names != {path.name for path in replay_model.iterdir()} or any(
            not filecmp.cmp(original_model / name, replay_model / name, shallow=False) for name in original_names):
        raise ValueError("Disabling checkpoints changed the emitted model")
    print("Final GRH round trip and model with checkpoints disabled: identical", flush=True)
    return 0


def add_partition_options(parser):
    parser.add_argument("--fixed-cost", type=int, default=0)
    parser.add_argument("--boundary-cost", type=int)
    parser.add_argument("--partition-mode", choices=partition.PARTITION_MODE_CHOICES)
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
    parser.add_argument("--duplicate-epsilon", type=float)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--capacity", type=int)
    add_partition_options(parser)
    parser.add_argument("--max-function-ops", type=int, default=64)
    parser.add_argument("--segment-max-ops", type=int,
                        help="maximum operations per event-two-layer supernode segment")
    parser.add_argument("--max-tu-functions", type=int, default=32,
                        help="limit functions or activity tables per translation unit in the skeleton plan")
    parser.add_argument("--max-eval-rounds", type=int, default=256)
    parser.add_argument("--gsim-byte-node-budget", type=int, default=32 * 1024)
    parser.add_argument("--gsim-byte-batch-budget", type=int, default=64 * 1024)
    parser.add_argument("--dispatch", choices=("switch", "straight", "gsim-byte"),
                        help="event-staged activity-word dispatch (default: switch)")
    parser.add_argument("--round-continuation", choices=("legacy", "precise"),
                        help="event-staged continuation rule (default: legacy)")
    parser.add_argument("--dynamic-counts", action="store_true",
                        help="emit an event-staged model with runtime operation counts")
    parser.add_argument("--activity-driven-outputs", type=int, choices=(0, 1))
    for switch in GENERATION_SWITCHES:
        parser.add_argument(f"--{switch}", type=int, choices=(0, 1))
    parser.add_argument("--cxx", default="clang++")
    parser.add_argument("--cxxflags", default="-std=c++20 -O2 -Wno-psabi")
    parser.add_argument("--compile-jobs", type=int, default=1)
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run")
    run.add_argument("--input", type=Path, required=True)
    run.add_argument("--top")
    run.add_argument("--case")
    run.add_argument("--kind", choices=("hdlbits", "trace", "fixture"))
    run.add_argument("--generate-only", action="store_true")
    replay = run.add_mutually_exclusive_group()
    replay.add_argument("--from-simplify", action="store_true", help="load a verified simplify GRH checkpoint")
    replay.add_argument("--from-partition", action="store_true", help="load a verified partition GRH checkpoint")
    run.add_argument("--semantic-ownership-output", type=Path,
                     help="write first-layer Compute ownership in event-two-layer mode")
    run.add_argument("--no-checkpoints", action="store_true", help="skip writing stage boundary checkpoints")
    hdlbits = commands.add_parser("hdlbits")
    hdlbits.add_argument("--duts", nargs="+", required=True)
    hdlbits.add_argument("--case-jobs", type=int, default=1)
    traces = commands.add_parser("traces")
    traces.add_argument("--cases", choices=("event", "pending"), nargs="+", required=True)
    traces.add_argument("--capacities", type=int, nargs="+", required=True)
    compare = commands.add_parser("compare-hdlbits")
    entry = commands.add_parser("check-entry-frontend")
    for command in (run, hdlbits, traces, compare, entry):
        command.add_argument("--output", type=Path, required=True)
    for command in (run, hdlbits, traces):
        command.add_argument("--model", choices=MODELS, default="event-staged")
    args = parser.parse_args()
    event_two_layer = args.partition_mode == partition.EVENT_TWO_LAYER_MODE
    if args.capacity is None:
        args.capacity = 1 if event_two_layer else partition.DEFAULT_CAPACITY
    if event_two_layer and getattr(args, "model", "event-staged") != "event-staged":
        parser.error("--partition-mode=event-two-layer requires --model=event-staged")
    if args.event_contract and not event_two_layer:
        parser.error("--event-contract=1 requires --partition-mode event-two-layer")
    if getattr(args, "semantic_ownership_output", None) is not None and (not event_two_layer or args.from_partition):
        parser.error("--semantic-ownership-output requires partitioning in event-two-layer mode")
    for name in ("threads", "capacity", "max_function_ops", "max_tu_functions",
                 "gsim_byte_node_budget", "gsim_byte_batch_budget",
                 "max_eval_rounds", "compile_jobs", "case_jobs"):
        if getattr(args, name, 1) < 1:
            parser.error(f"--{name.replace('_', '-')} must be positive")
    if args.segment_max_ops is not None and args.segment_max_ops < 1:
        parser.error("--segment-max-ops must be positive")
    if args.command == "hdlbits" and (len(set(args.duts)) != len(args.duts) or
                                       any(len(dut) != 3 or not dut.isascii() or not dut.isdecimal()
                                           for dut in args.duts)):
        parser.error("Specify each three-digit DUT number once")
    if args.command == "hdlbits":
        missing = [dut for dut in args.duts if not (HDLBITS / f"dut/dut_{dut}.v").is_file() or
                   not (HDLBITS / f"grhtb/grhtb_{dut}.cpp").is_file()]
        if missing:
            parser.error(f"HDLBits fixture or testbench missing for {', '.join(missing)}")
    if args.command == "traces" and any(capacity < 1 for capacity in args.capacities):
        parser.error("--capacities must be positive")
    if args.command == "run":
        if args.from_simplify and (args.model != "event-staged" or args.input.suffix.lower() != ".json"):
            parser.error("--from-simplify requires an event-staged GRH JSON checkpoint")
        if args.model == "event" and args.kind is None:
            parser.error("event is the reference for an HDLBits or F50 fixture")
        if args.model == "event" and args.dynamic_counts:
            parser.error("--dynamic-counts requires --model=event-staged")
        return run_case(args)
    if args.command == "hdlbits":
        return run_hdlbits(args)
    if args.command == "traces":
        return run_traces(args)
    if args.command == "check-entry-frontend":
        return check_entry_frontend(args.output.resolve())
    return compare_hdlbits(args.output.resolve())


if __name__ == "__main__":
    raise SystemExit(main())

"""Run one F51 replay in a fresh process using a selected compiler package."""

import argparse
from collections import Counter
from contextlib import contextmanager
import json
import os
from pathlib import Path
import resource
import sys
import tempfile
import time


SCRIPTS = Path(__file__).resolve().parents[1]
ROOT = SCRIPTS.parent
DESIGN = "design.main"
sys.path.insert(0, str(SCRIPTS))

import wolvrix
from grhsim_flow import (SINGLE_CLOCK_STAGES, STAGES, FlowOptions, checked, cpp_emit_switches,
                         emit_cpp, run_pass, simulation_stage, store_checkpoint)
from grhsim_provenance import capture_generation
from wolvrix_xs_grhsim import firrtl_canonical_pipeline, read_source_manifest


def configured_stages(config, flow):
    single_clock = config.simulation_model == "single-clock"
    pipeline = firrtl_canonical_pipeline(single_clock=single_clock,
                                         clock=config.clock_port, reset=config.reset_port)
    discard_declarations = {"split-static-array", "dead-code-elim", "expr-opt", "used-bits",
                            "split-nodes", "constant-analysis", "alias-analysis",
                            "pattern-detect", "common-expr"}
    occurrences = Counter()
    for name, kwargs in pipeline:
        if name == "hier-flatten" and config.flatten_threads is not None:
            kwargs["args"] = [f"-threads={config.flatten_threads}"]
        if name == "event-exemption":
            kwargs["top"] = config.top
        kwargs.setdefault("keep_declared_symbols", name not in discard_declarations)
        occurrences[name] += 1
        label = name if occurrences[name] == 1 else f"{name}#{occurrences[name]}"
        yield label, name, kwargs

    yield "grh-to-grhsim", "grh-to-grhsim", {"top": config.top, "logic_domain": "2state"}
    if single_clock:
        yield "event-free-activity-partition", "event-free-activity-partition", {
            "top": config.top, **flow.compute_options(single_clock=True)}
    else:
        yield "split-event-output", "split-event-output", {"top": config.top}
        yield "activity-partition", "activity-partition", {"top": config.top, **flow.compute_options()}
        yield "split-compute-nba", "split-compute-nba", {"top": config.top}


@contextmanager
def measure(metrics, key):
    start = time.perf_counter()
    print(f"[f51-replay] {key} start", file=sys.stderr, flush=True)
    try:
        yield
    finally:
        metrics[key] = time.perf_counter() - start
        print(f"[f51-replay] {key} done {metrics[key]:.3f}s", file=sys.stderr, flush=True)


def ingest(session, config, scratch, metrics):
    request = read_source_manifest(Path(config.sources_manifest), config.top)
    scratch.mkdir(parents=True, exist_ok=True)
    original_cwd = Path.cwd()
    with tempfile.TemporaryDirectory(prefix="ingest-", dir=scratch) as directory:
        workdir = Path(directory)
        (workdir / "AGENTS.md").symlink_to(ROOT / "AGENTS.md")
        (workdir / "wolvrix").symlink_to(ROOT / "wolvrix", target_is_directory=True)
        os.chdir(workdir)
        try:
            with measure(metrics, "stage_s"):
                checked(session.read_sources(**request, out_design=DESIGN), "ingest-firrtl")
        finally:
            os.chdir(original_cwd)


def emit(session, args, config, flow, metrics):
    identity = capture_generation("f51-emit-replay",
                                  configuration={"frontier_checkpoint": str(args.input)})
    single_clock = config.simulation_model == "single-clock"
    switches = cpp_emit_switches(config, when_size=flow.merge_when_size, single_clock=single_clock)
    if config.no_inspection_artifacts:
        switches["inspection_artifacts"] = False
    # JSON holds the graph. The session's revision-local schedule comes from the final pass.
    metadata = session.graph_metadata(design=DESIGN, top=config.top)["metadata"]
    final_stage = SINGLE_CLOCK_STAGES[-1] if single_clock else STAGES[-1]
    if simulation_stage(metadata) != final_stage:
        raise ValueError(f"emit replay requires a {final_stage} checkpoint")
    schedule_pass = "event-free-activity-partition" if single_clock else "split-compute-nba"
    with measure(metrics, "schedule_s"):
        run_pass(session, schedule_pass, design=DESIGN, top=config.top)
    with measure(metrics, "stage_s"):
        emit_cpp(session, design=DESIGN, top=config.top, output=args.output,
                 generation_identity=identity, overwrite=config.overwrite_emit_cpp,
                 max_function_lines=config.max_function_lines, max_tu_bytes=config.max_tu_bytes,
                 max_round=config.max_round, waveform=config.emit_waveform,
                 max_output_file_bytes=config.max_output_file_bytes, **switches)


def replay(args, config, flow, metrics):
    with wolvrix.Session() as session:
        session.log_level = config.log_level
        session.diagnostics_raise_min_level = "none"
        if args.input is not None:
            with measure(metrics, "load_s"):
                checked(session.read_json_file(str(args.input), out_design=DESIGN), "load GRH checkpoint")
        if args.mode == "ingest":
            ingest(session, config, args.scratch, metrics)
        if args.mode == "stage":
            name, options = {
                label: (name, options) for label, name, options in configured_stages(config, flow)
            }[args.stage]
            with measure(metrics, "stage_s"):
                run_pass(session, name, design=DESIGN, **options)
        if args.mode == "emit":
            emit(session, args, config, flow, metrics)
        else:
            with measure(metrics, "store_s"):
                store_checkpoint(session, args.output, design=DESIGN, top=config.top)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", required=True, choices=("stage", "ingest", "emit", "roundtrip"))
    parser.add_argument("--stage")
    parser.add_argument("--input", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--metrics", required=True, type=Path)
    parser.add_argument("--identity", required=True, type=Path)
    parser.add_argument("--scratch", type=Path,
                        default=ROOT / "ptmp/firrtl-ingest/F51/rounds/G01/prep/.replay-scratch")
    args = parser.parse_args()
    if args.mode != "ingest" and args.input is None:
        parser.error(f"--input is required for {args.mode}")
    if args.mode == "ingest" and args.input is not None:
        parser.error("ingest reads original sources, without --input")
    for name in ("input", "output", "metrics", "scratch"):
        path = getattr(args, name)
        if path is not None:
            setattr(args, name, path.resolve())
    if args.input == args.output:
        parser.error("--input and --output must be different")

    package = Path(os.environ["PYTHONPATH"].split(os.pathsep)[0]).resolve()
    if not Path(wolvrix.__file__).resolve().is_relative_to(package):
        raise RuntimeError(f"Expected wolvrix from {package}, imported {wolvrix.__file__}")
    identity = json.loads(args.identity.read_text())
    config = argparse.Namespace(**identity["configuration"]["arguments"])
    flow = FlowOptions(**identity["configuration"]["flow"])
    if args.mode == "stage":
        if args.stage == "dead-code-elim#1":
            args.stage = "dead-code-elim"
        if args.stage not in {label for label, _, _ in configured_stages(config, flow)}:
            parser.error(f"unknown stage {args.stage!r}")

    metrics = {"mode": args.mode, "stage": args.stage, "load_s": 0.0, "stage_s": 0.0,
               "store_s": 0.0, "schedule_s": 0.0, "package": str(package), "success": False}
    start = time.perf_counter()
    try:
        replay(args, config, flow, metrics)
        metrics["success"] = True
    finally:
        metrics["wall_s"] = time.perf_counter() - start
        metrics["peak_rss_kib"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        args.metrics.parent.mkdir(parents=True, exist_ok=True)
        args.metrics.write_text(json.dumps(metrics, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()

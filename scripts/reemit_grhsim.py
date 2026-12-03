"""Resume an ordinary GRH checkpoint, rebuild its NBA schedule and emit C++."""

from __future__ import annotations

import argparse
import dataclasses
from pathlib import Path
import resource
import time

import wolvrix

from grhsim_flow import (FlowOptions, STAGES, SINGLE_CLOCK_STAGES, add_cpp_emit_switches, checked, cpp_emit_switches,
                         emit_cpp, finish_simulation_graph, simulation_stage, store_checkpoint)
from grhsim_provenance import capture_generation, write_identity


def parse_args(argv=None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, required=True, help="ordinary GRH JSON, at any completed stage")
    parser.add_argument("--flow", type=Path, required=True)
    parser.add_argument("--top", help="top graph; defaults to the unique top in the checkpoint")
    parser.add_argument("--overwrite", action="store_true")
    parser.add_argument("--store-checkpoint", action="store_true",
                        help="write the resumed checkpoint even when the input is at the final stage")
    parser.add_argument("--checkpoint-only", action="store_true",
                        help="write the resumed checkpoint without emitting C++")
    parser.add_argument("--emit-waveform", action="store_true")
    parser.add_argument("--no-inspection-artifacts", action="store_true")
    add_cpp_emit_switches(parser)
    parser.add_argument("--execution-counters", action="store_true", help="diagnostic native operation/site counts; changes generated ABI")
    parser.add_argument("--max-function-lines", type=int, help="override the emitter's model-specific line budget")
    parser.add_argument("--max-tu-bytes", type=int, default=1024 * 1024)
    parser.add_argument("--max-output-file-bytes", type=int, default=4 * 1024**3,
                        help="per-artifact limit, including readable graph and code map")
    parser.add_argument("--max-round", type=int, default=100000)
    parser.add_argument("--max-supernode-nodes", type=int, help="maximum unified nodes per supernode")
    parser.add_argument("--merge-when-size", type=int)
    parser.add_argument("--merge-trace")
    parser.add_argument("--isolate-rising-calls", action="store_true", default=None)
    parser.add_argument("--group-next-state", action=argparse.BooleanOptionalAction, default=None)
    parser.add_argument("--change-driven-system-tasks", action=argparse.BooleanOptionalAction, default=None)
    parser.add_argument("--absorb-state-reads", action=argparse.BooleanOptionalAction, default=None)
    parser.add_argument("--stop-after", choices=(*STAGES, SINGLE_CLOCK_STAGES[-1]))
    args = parser.parse_args(argv)
    root = Path(__file__).resolve().parents[1]
    flow = args.flow.resolve()
    if not any(flow.is_relative_to(base) and flow != base for base in (root / "ptmp", root / "build")):
        parser.error("flow must be a subdirectory of repository ptmp or build")
    if (args.max_function_lines is not None and args.max_function_lines < 8) or args.max_tu_bytes < 1 or args.max_round < 1:
        parser.error("max-function-lines must be >=8; max-tu-bytes/max-round must be positive")
    if not 0 < args.max_output_file_bytes < 2**64:
        parser.error("max-output-file-bytes must be a positive uint64")
    return args


def main() -> int:
    args = parse_args()
    started = time.monotonic()
    def progress(stage):
        print(f"[grhsim] {stage}; elapsed={time.monotonic() - started:.1f}s; "
              f"peak_rss_mib={resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024:.1f}", flush=True)

    flow = args.flow.resolve()
    parser = argparse.ArgumentParser(description=__doc__)
    flow.mkdir(parents=True, exist_ok=True)
    progress("capture generation identity")
    identity = capture_generation("checkpoint-reemit", inputs={"checkpoint": args.model}, configuration=vars(args))
    write_identity(flow / "generation-identity.json", identity)
    with wolvrix.Session() as session:
        session.diagnostics_raise_min_level = "none"
        checked(session.read_json_file(str(args.model.resolve()), out_design="design.main"), "load ordinary GRH checkpoint")
        progress("checkpoint loaded")
        info = session.graph_metadata(design="design.main", top=args.top)
        top, metadata = info["symbol"], info["metadata"]
        options = FlowOptions()
        for field in dataclasses.fields(options):
            if getattr(args, field.name) is not None:
                setattr(options, field.name, getattr(args, field.name))
        stage = simulation_stage(metadata)
        single_clock = metadata.get("grhsim.model") == "single-clock"
        final_stage = SINGLE_CLOCK_STAGES[-1] if single_clock else STAGES[-1]
        if stage in ("activity-partitioned", "compute-partitioned", final_stage):
            if any(getattr(args, field.name) is not None for field in dataclasses.fields(options)):
                parser.error("Activity options require a checkpoint taken before activity-partition")
        preprocessed = False
        if stage is None and args.model.with_name(args.model.stem + ".prefix-identity.json").is_file():
            from wolvrix_xs_grhsim import resolve_flat_prefix

            preprocessed, _ = resolve_flat_prefix(args.model, top=top)
        if final_stage != SINGLE_CLOCK_STAGES[-1]:
            for name in ("isolate_rising_calls", "group_next_state", "change_driven_system_tasks"):
                if getattr(options, name) is not None:
                    parser.error(f"--{name.replace('_', '-')} requires a single-clock checkpoint")
        finish_simulation_graph(session, design="design.main", top=top, options=options,
                                stop_after=args.stop_after, preprocessed=preprocessed)
        progress("schedule ready")
        # A final-stage checkpoint already contains the complete graph
        # state needed by the emitter.  Re-saving a multi-gigabyte JSON after
        # rebuilding its revision-local schedule only duplicates work and
        # can dominate a checkpoint re-emit.  Keep the old artifact-producing
        # behavior for earlier stages, and allow callers to request the
        # redundant write explicitly when they need a fresh checkpoint file.
        if stage != final_stage or args.store_checkpoint or args.checkpoint_only:
            store_checkpoint(session, flow / "xiangshan_grhsim.json", design="design.main", top=top)
        if not args.checkpoint_only and args.stop_after in (None, final_stage):
            progress("emit model")
            switches = cpp_emit_switches(args, when_size=options.merge_when_size, single_clock=single_clock)
            if args.no_inspection_artifacts:
                switches["inspection_artifacts"] = False
            emit_cpp(session, design="design.main", top=top, output=flow / "model", overwrite=args.overwrite,
                     generation_identity=identity,
                     max_function_lines=args.max_function_lines, max_tu_bytes=args.max_tu_bytes,
                     max_output_file_bytes=args.max_output_file_bytes,
                     max_round=args.max_round, waveform=args.emit_waveform, execution_counters=args.execution_counters,
                     **switches)
            progress("model published")
    print("CHECKPOINT SCREENING ONLY: this timing does not qualify as full SV generation", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

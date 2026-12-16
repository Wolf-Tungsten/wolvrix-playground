#!/usr/bin/env python3
"""Generate a partitioned ordinary GRH checkpoint and its single-thread C++ model."""

from __future__ import annotations

import argparse
import filecmp
import json
import os
import shlex
import sys
import time
from pathlib import Path

import wolvrix

from grhsim.partition import EVENT_TWO_LAYER_MODE, PARTITION_MODE_CHOICES
from grhsim_flow import (FlowOptions, add_cpp_emit_switches, checked, cpp_emit_switches, emit_cpp,
                         finish_simulation_graph, record_stage_event, run_pass, stage_journal_scope,
                         store_checkpoint)


GRH_PIPELINE: list[tuple[str, dict]] = [
    ("xmr-resolve", {}),
    # Stage-07 编译期主修复：firtool preserve-aggregate 把字段级动态访问展开成
    # 常量索引 mux 树/逐元素写译码/pad 拼接读；在图最小的模块级阶段逆向折叠回
    # 动态数组访问，显著缩小后续 pass（尤其 simplify）与 emit 的图规模。
    # 先折叠已有的简单链，再在完整写组上提取保持分支，恢复剩余多写口译码。
    ("mux-tree-fold", {}),
    ("register-write-normalize", {"semantics": "2state"}),
    ("mux-tree-fold", {"guarded_writes": "2state"}),
    ("memory-read-retime", {}),
    ("multidriven-guard", {}),
    ("blackbox-guard", {}),
    ("latch-transparent-read", {}),
    ("hier-flatten", {}),
    ("comb-loop-elim", {"fail_on_true_loop": True}),
    # Stage-07 hardening: verify shape/op invariants before and after the
    # simplify fixed point (cheap, ~4s on XiangShan) instead of discovering
    # geometry violations deep inside const-fold or at the grhsim boundary.
    ("grh.verify", {}),
    ("simplify", {"semantics": "2state"}),
    ("grh.verify", {}),
    ("memory-init-check", {}),
]

# The default pipeline keeps the full lowering and cleanup sequence.  A
# bring-up run can omit the optional graph-size reduction passes so that a
# frozen full-chip input reaches flatten/emit within the producer's hard
# wall-clock budget.  This profile is intentionally opt-in; it is for proving
# end-to-end behavior before spending time on instruction-count tuning.
GRH_BRINGUP_PIPELINE: list[tuple[str, dict]] = [
    ("xmr-resolve", {}),
    ("multidriven-guard", {}),
    ("blackbox-guard", {}),
    ("latch-transparent-read", {}),
    ("hier-flatten", {}),
    ("comb-loop-elim", {"fail_on_true_loop": True}),
    # grh-to-grhsim performs full verification before and after conversion.
    ("memory-init-check", {}),
]


def grh_pipeline() -> list[tuple[str, dict]]:
    profile = os.environ.get("XS_GRHSIM_PIPELINE_PROFILE", "full").strip().lower()
    if profile == "full":
        return GRH_PIPELINE
    if profile == "bringup":
        return GRH_BRINGUP_PIPELINE
    raise ValueError(f"XS_GRHSIM_PIPELINE_PROFILE must be 'full' or 'bringup', got {profile!r}")


def firrtl_grh_pipeline(pipeline: list[tuple[str, dict]]) -> list[tuple[str, dict]]:
    result = []
    for name, options in pipeline:
        result.append((name, options))
        if name == "hier-flatten":
            result.append(("remove-singleton-state-axis", {}))
        elif name == "comb-loop-elim":
            result.append(("split-static-array", {}))
    if not any(name == "split-static-array" for name, _ in result):
        raise ValueError("FIRRTL GRH pipeline has no comb-loop-elim stage")
    if not any(name == "remove-singleton-state-axis" for name, _ in result):
        raise ValueError("FIRRTL GRH pipeline has no hier-flatten stage")
    return result


def firrtl_canonical_pipeline(*, remove_singleton_state_axis: bool = True,
                             single_clock: bool = False, clock: str = "clock",
                             reset: str = "reset") -> list[tuple[str, dict]]:
    """Return the FIRRTL stages before dialect translation.

    Ingest itself is timed separately.  Conversion and the partition/emitter
    tail are resumed by ``finish_simulation_graph`` so checkpoint restart uses
    the same canonical names and stage metadata. Historical captures can
    replay the original sequence with ``remove_singleton_state_axis=False``.
    """
    pipeline = [
        ("xmr-resolve", {}),
        ("hier-flatten", {}),
        ("comb-loop-elim", {"fail_on_true_loop": True}),
        ("split-static-array", {}),
        ("dead-code-elim", {"keep_declared_symbols": False}),
        ("expr-opt", {"semantics": "2state"}),
        ("used-bits", {"semantics": "2state"}),
        ("split-nodes", {"semantics": "2state"}),
        ("dead-code-elim", {"keep_declared_symbols": False}),
        ("constant-analysis", {"semantics": "2state"}),
        ("dead-code-elim", {"keep_declared_symbols": False,
                            "drop_disabled_firrtl_assertions": True}),
        ("alias-analysis", {}),
        ("pattern-detect", {"semantics": "2state"}),
        ("common-expr", {}),
        ("dead-code-elim", {"keep_declared_symbols": False}),
    ]
    if remove_singleton_state_axis:
        pipeline.insert(2, ("remove-singleton-state-axis", {}))
    if single_clock:
        pipeline.insert(2, ("event-exemption", {"clock": clock, "reset": reset}))
    return pipeline


def env_int(name: str, default: int, *, minimum: int = 0, maximum: int = 2147483647) -> int:
    raw = os.environ.get(name, str(default)).strip()
    try:
        value = int(raw)
    except ValueError:
        raise ValueError(f"{name} must be an integer, got {raw!r}") from None
    if not minimum <= value <= maximum:
        raise ValueError(f"{name} must be in [{minimum},{maximum}], got {raw!r}")
    return value


def default_flow_options() -> FlowOptions:
    return FlowOptions(
        max_supernode_nodes=env_int("XS_GRHSIM_MAX_SUPERNODE_NODES", 35, minimum=1),
        merge_when_size=env_int("XS_GRHSIM_MERGE_WHEN_SIZE", 5),
    )


def log(message: str) -> None:
    print(f"[wolvrix-xs-grhsim] {message}", file=sys.stderr, flush=True)


def require_ok(diagnostics: list[dict], action: str) -> None:
    checked(diagnostics, action)


def timed(action: str, callback, *, check_diagnostics: bool = False):
    start = time.perf_counter()
    log(f"{action} start")
    record_stage_event(action, "start")
    try:
        result = callback()
        if check_diagnostics:
            checked(result, action)
    except BaseException as error:
        elapsed = time.perf_counter() - start
        record_stage_event(action, "failed", elapsed_s=elapsed, detail=str(error))
        raise
    elapsed = time.perf_counter() - start
    record_stage_event(action, "done", elapsed_s=elapsed)
    log(f"{action} done {round(elapsed * 1000)}ms")
    return result


def parse_args(argv=None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("filelist")
    parser.add_argument("top")
    parser.add_argument("flat_grh_json")
    parser.add_argument("grhsim_json", help="ordinary GRH JSON containing grhsim dialect ops")
    parser.add_argument("roundtrip_json")
    parser.add_argument("read_args_file")
    parser.add_argument("log_level", nargs="?", default="info")
    parser.add_argument("--sources-manifest", type=Path,
                        help="mixed FIRRTL/SV read_sources request; bypass the SV filelist")
    parser.add_argument("--simulation-model", choices=("single-clock", "event", "event-staged"),
                        help="select the FIRRTL execution model; checkpoints retain their model")
    parser.add_argument("--event-staged-max-function-ops", type=int, default=argparse.SUPPRESS)
    parser.add_argument("--event-staged-segment-max-ops", type=int, default=argparse.SUPPRESS,
                        help="maximum operations per event-two-layer supernode segment")
    parser.add_argument("--event-staged-max-tu-functions", type=int, default=argparse.SUPPRESS,
                        help="limit functions or activity tables per translation unit in the skeleton plan")
    parser.add_argument("--event-staged-fixed-cost", type=int, default=argparse.SUPPRESS,
                        help="fixed cost per event-staged supernode execution (default: 0)")
    parser.add_argument("--event-staged-boundary-cost", type=int,
                        help="partition publication cost in member execution units")
    parser.add_argument("--event-staged-partition-mode", choices=PARTITION_MODE_CHOICES,
                        help="supernode partition strategy")
    parser.add_argument("--event-staged-partition-profile", type=Path,
                        help="measured execution frequencies for partition experiments")
    parser.add_argument("--event-staged-event-contract", type=int, choices=(0, 1),
                        help="enable B1 data contraction (default: enabled at K > 1 in event-two-layer)")
    parser.add_argument("--event-staged-semantic-ownership-output", type=Path,
                        help="write first-layer Compute ownership in event-two-layer mode")
    parser.add_argument("--event-staged-unbounded-same-source", action="store_true",
                        help="remove the capacity limit on same-source combinational merges")
    parser.add_argument("--event-staged-unbounded-writes", action="store_true",
                        help="keep write groups intact regardless of capacity")
    parser.add_argument("--event-staged-exact-wake-sources", action="store_true",
                        help="use exact wake-source sets for partitioning")
    parser.add_argument("--event-staged-same-activity", action=argparse.BooleanOptionalAction,
                        help="merge adjacent operations with identical sampled need signatures")
    parser.add_argument("--event-staged-split-activity", action="store_true",
                        help="split nodes by sampled need signatures when the score is positive")
    parser.add_argument("--event-staged-split-activity-min-members", type=int,
                        help="minimum membership of a split signature group")
    parser.add_argument("--event-staged-duplicate-epsilon", type=float,
                        help="copy budget as a fraction of the pre-duplication graph operation count")
    parser.add_argument("--event-staged-dispatch", choices=("switch", "straight", "gsim-byte"),
                        help="event-staged activity-word dispatch (default: switch)")
    parser.add_argument("--event-staged-gsim-byte-node-budget", type=int, default=argparse.SUPPRESS,
                        help="node body byte budget for gsim-byte dispatch")
    parser.add_argument("--event-staged-gsim-byte-batch-budget", type=int, default=argparse.SUPPRESS,
                        help="batch byte budget for gsim-byte dispatch")
    parser.add_argument("--event-staged-round-continuation", choices=("legacy", "precise"),
                        help="event-staged continuation rule (default: legacy)")
    parser.add_argument("--event-staged-dynamic-counts", action="store_true",
                        help="emit an event-staged model with runtime operation counts")
    parser.add_argument("--event-staged-activity-driven-outputs", type=int, choices=(0, 1))
    for switch in ("inline-limits", "activity-word-registers", "elide-perf-counters", "segment-large-supernodes"):
        parser.add_argument(f"--event-staged-{switch}", type=int, choices=(0, 1))
    parser.add_argument("--clock-port", default="clock")
    parser.add_argument("--reset-port", default="reset")
    parser.add_argument("--flatten-threads", type=int,
                        help="worker count for FIRRTL hierarchy flattening (0 uses the pass default)")
    parser.add_argument("--resume-from-flat-grh", action="store_true")
    parser.add_argument("--roundtrip-verify", action=argparse.BooleanOptionalAction, default=None)
    parser.add_argument("--store-grh-checkpoints", action=argparse.BooleanOptionalAction, default=True,
                        help="write automatic flat/final GRH JSON checkpoints; explicit dumps remain independent")
    parser.add_argument("--emit-cpp-dir", type=Path)
    parser.add_argument("--overwrite-emit-cpp", action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument("--emit-waveform", action="store_true")
    parser.add_argument("--no-inspection-artifacts", action="store_true",
                        help="omit the readable GRHSIM graph and C++ code map")
    add_cpp_emit_switches(parser)
    parser.add_argument("--max-function-lines", type=int, help="override the emitter's model-specific line budget")
    parser.add_argument("--max-tu-bytes", type=int, default=1024 * 1024)
    parser.add_argument("--max-output-file-bytes", type=int, default=4 * 1024**3,
                        help="maximum bytes in one generated file (positive uint64)")
    parser.add_argument("--max-round", type=int, default=100000)
    parser.add_argument("--dump-post-conversion-json", type=Path)
    parser.add_argument("--dump-pre-simplify-json", type=Path,
                        help="SV route only: checkpoint before the simplify stage")
    parser.add_argument("--dump-pre-partition-json", type=Path,
                        help="checkpoint after Compute/Commit split and before partitioning")
    parser.add_argument("--checkpoint-dir", type=Path, help="store each completed graph stage")
    parser.add_argument("--max-supernode-nodes", type=int, help="maximum unified nodes per supernode")
    parser.add_argument("--merge-when-size", type=int)
    parser.add_argument("--merge-trace", help="write the Compute partition decisions as TSV")
    args = parser.parse_args(argv)
    if args.roundtrip_verify is None:
        args.roundtrip_verify = args.simulation_model != "event-staged"
    if args.simulation_model == "single-clock" and not (args.sources_manifest or args.resume_from_flat_grh):
        parser.error("single-clock execution requires FIRRTL input")
    byte_budgets = ("event_staged_gsim_byte_node_budget", "event_staged_gsim_byte_batch_budget")
    if any(hasattr(args, name) for name in byte_budgets) and (
            args.simulation_model != "event-staged" or args.event_staged_dispatch != "gsim-byte"):
        parser.error("Byte budgets require --simulation-model=event-staged and --event-staged-dispatch=gsim-byte")
    if args.simulation_model == "event-staged":
        if args.emit_waveform:
            parser.error("--emit-waveform requires event or single-clock")
        if args.dump_pre_simplify_json or args.dump_post_conversion_json or args.dump_pre_partition_json:
            parser.error("Legacy pass checkpoint dump switches require event or single-clock")
        for name in ("event_staged_max_function_ops", "event_staged_max_tu_functions",
                     "event_staged_segment_max_ops", *byte_budgets):
            if hasattr(args, name) and not 1 <= getattr(args, name) <= 2147483647:
                parser.error(f"--{name.replace('_', '-')} must be a positive int32")
        if getattr(args, "event_staged_fixed_cost", 0) < 0:
            parser.error("--event-staged-fixed-cost must be nonnegative")
        if args.event_staged_boundary_cost is not None and args.event_staged_boundary_cost < 1:
            parser.error("--event-staged-boundary-cost must be positive")
        if (args.event_staged_event_contract or args.event_staged_semantic_ownership_output is not None) and \
                args.event_staged_partition_mode != EVENT_TWO_LAYER_MODE:
            parser.error("B1 contraction and semantic ownership output require --event-staged-partition-mode event-two-layer")
        if args.event_staged_duplicate_epsilon is not None and not 0 <= args.event_staged_duplicate_epsilon <= 1:
            parser.error("--event-staged-duplicate-epsilon must be in [0, 1]")
    elif args.event_staged_dynamic_counts:
        parser.error("--event-staged-dynamic-counts requires --simulation-model=event-staged")
    elif args.event_staged_activity_driven_outputs is not None:
        parser.error("--event-staged-activity-driven-outputs requires --simulation-model=event-staged")
    elif any(getattr(args, f"event_staged_{switch}") is not None
             for switch in ("inline_limits", "activity_word_registers", "elide_perf_counters",
                            "segment_large_supernodes")):
        parser.error("Emit generation switches require --simulation-model=event-staged")
    elif hasattr(args, "event_staged_fixed_cost"):
        parser.error("--event-staged-fixed-cost requires --simulation-model=event-staged")
    elif args.event_staged_boundary_cost is not None:
        parser.error("--event-staged-boundary-cost requires --simulation-model=event-staged")
    elif args.event_staged_partition_mode is not None or args.event_staged_partition_profile is not None:
        parser.error("--event-staged-partition-* switches require --simulation-model=event-staged")
    elif args.event_staged_event_contract is not None or args.event_staged_semantic_ownership_output is not None:
        parser.error("B1 contraction and semantic ownership output require --simulation-model=event-staged")
    elif args.event_staged_unbounded_same_source or args.event_staged_unbounded_writes:
        parser.error("--event-staged-unbounded-* switches require --simulation-model=event-staged")
    elif args.event_staged_exact_wake_sources:
        parser.error("--event-staged-exact-wake-sources requires --simulation-model=event-staged")
    elif args.event_staged_same_activity is not None:
        parser.error("--event-staged-same-activity requires --simulation-model=event-staged")
    elif args.event_staged_split_activity or args.event_staged_split_activity_min_members is not None:
        parser.error("--event-staged-split-activity switches require --simulation-model=event-staged")
    elif args.event_staged_duplicate_epsilon is not None:
        parser.error("--event-staged-duplicate-epsilon requires --simulation-model=event-staged")
    elif args.event_staged_dispatch is not None:
        parser.error("--event-staged-dispatch requires --simulation-model=event-staged")
    elif args.event_staged_round_continuation is not None:
        parser.error("--event-staged-round-continuation requires --simulation-model=event-staged")
    elif any(hasattr(args, name) for name in ("event_staged_max_function_ops", "event_staged_max_tu_functions",
                                               "event_staged_segment_max_ops")):
        parser.error("--event-staged-max-* switches require --simulation-model=event-staged")
    if args.sources_manifest and args.dump_pre_simplify_json:
        parser.error("--dump-pre-simplify-json is only supported by the SV route; "
                     "canonical FIRRTL has no simplify stage")
    if not args.store_grh_checkpoints:
        if args.emit_cpp_dir is None:
            parser.error("--no-store-grh-checkpoints requires --emit-cpp-dir")
        if args.roundtrip_verify:
            parser.error("--no-store-grh-checkpoints requires --no-roundtrip-verify")
    if not 0 < args.max_output_file_bytes < 2**64:
        parser.error("--max-output-file-bytes must be a positive uint64")
    for name, minimum in (("max_function_lines", 8), ("max_tu_bytes", 1), ("max_round", 1),
                          ("max_supernode_nodes", 1), ("merge_when_size", 0)):
        value = getattr(args, name)
        if value is not None and not minimum <= value <= 2147483647:
            parser.error(f"--{name.replace('_', '-')} must be in [{minimum},2147483647]")
    return args


def read_slang_args(filelist: Path, top: str, read_args_file: Path) -> list[str]:
    if not filelist.is_file():
        raise RuntimeError(f"filelist not found: {filelist}")
    if not read_args_file.is_file():
        raise RuntimeError(f"read args file not found: {read_args_file}")
    result = ["-f", str(filelist), "--top", top]
    for line in read_args_file.read_text(encoding="utf-8").splitlines():
        if line.strip():
            result.extend(shlex.split(line))
    return result


def read_source_manifest(path: Path, top: str) -> dict:
    """Resolve explicit inputs without collecting generated FIRRTL-to-SV files."""
    path = path.resolve()
    request = json.loads(path.read_text(encoding="utf-8"))
    allowed = {"schema", "sources", "tops", "input_root", "slang_args",
               "firrtl_options", "external_bindings"}
    if not isinstance(request, dict) or set(request) - allowed:
        raise ValueError("invalid mixed sources manifest fields")
    if request.pop("schema", None) != "wolvrix.xs.firrtl-inputs.v1":
        raise ValueError("unsupported mixed sources manifest schema")
    sources = request.get("sources")
    if not isinstance(sources, list) or not sources or not any(
            source.get("language") == "firrtl" for source in sources if isinstance(source, dict)):
        raise ValueError("mixed sources manifest requires a FIRRTL source")
    root = Path(request.get("input_root", "."))
    if not root.is_absolute():
        root = path.parent / root
    request["input_root"] = str(root.resolve())
    for source in sources:
        if not isinstance(source, dict) or source.get("language") not in ("firrtl", "sv"):
            raise ValueError("invalid mixed source language")
        source_path = Path(source["path"])
        if not source_path.is_absolute():
            source_path = root / source_path
        if not source_path.is_file():
            raise ValueError(f"mixed input not found: {source_path}")
        source["path"] = str(source_path.resolve())
    if request.setdefault("tops", [top]) != [top]:
        raise ValueError("mixed sources manifest top differs from selected top")
    return request


def flat_prefix_identity_path(path: Path) -> Path:
    return path.with_name(path.stem + ".prefix-identity.json")


def flat_checkpoint_stat(path: Path) -> dict:
    """Bind a local sidecar without rereading a multi-gigabyte checkpoint.

    This is a local freshness guard, not a cryptographic content identity.
    Generation provenance independently hashes the resume input when it is read.
    """
    info = path.stat()
    return {"device": info.st_dev, "inode": info.st_ino, "bytes": info.st_size,
            "mtime_ns": info.st_mtime_ns, "ctime_ns": info.st_ctime_ns}


def write_flat_prefix_identity(path: Path, *, top: str, stage: str) -> dict:
    from grhsim_provenance import write_identity

    identity = {"top": top, "stage": stage, "checkpoint_stat": flat_checkpoint_stat(path)}
    write_identity(flat_prefix_identity_path(path), identity)
    return identity


def resolve_flat_prefix(path: Path, *, top: str) -> tuple[bool, dict]:
    """Read which preprocessing a flat checkpoint has completed."""
    marker = flat_prefix_identity_path(path)
    if not marker.is_file():
        raise ValueError(f"Flat GRH checkpoint lacks prefix identity: {marker}")
    identity = json.loads(marker.read_text(encoding="utf-8"))
    if (not isinstance(identity, dict) or identity.get("stage") not in ("pre-opt", "post-opt")
            or identity.get("top") != top):
        raise ValueError(f"Invalid flat GRH prefix identity: {marker}")
    if identity.get("checkpoint_stat") != flat_checkpoint_stat(path):
        raise ValueError(f"Stale flat GRH prefix identity does not match checkpoint: {marker}")
    return identity["stage"] == "post-opt", {**identity, "source": str(marker)}


def run_event_staged(args) -> int:
    from grhsim.emit import event_codegen_deferred, generate_from_existing_entry
    from grhsim.partition import DEFAULT_CAPACITY

    flat = Path(args.flat_grh_json).resolve()
    final = Path(args.grhsim_json).resolve()
    output = args.checkpoint_dir.resolve() if args.checkpoint_dir else final.parent / "event-staged"
    model = args.emit_cpp_dir.resolve() if args.emit_cpp_dir else output / "model"
    frontend = None
    ingest_threads = None
    if args.resume_from_flat_grh:
        source = flat
    elif args.sources_manifest:
        source = args.sources_manifest
        request = read_source_manifest(source, args.top)
        ingest_threads = request.get("firrtl_options", {}).get("lower_threads", 1)

        def frontend(session, top):
            session.read_sources(**request, out_design="design.main")
    else:
        source = Path(args.filelist)
        slang_args = read_slang_args(source.resolve(), args.top, Path(args.read_args_file).resolve())

        def frontend(session, top):
            session.read_sv(None, out_design="design.main", slang_args=slang_args)

    options = argparse.Namespace(
        threads=args.flatten_threads or 4,
        capacity=args.max_supernode_nodes or (
            1 if args.event_staged_partition_mode == EVENT_TWO_LAYER_MODE else DEFAULT_CAPACITY),
        fixed_cost=getattr(args, "event_staged_fixed_cost", 0),
        boundary_cost=args.event_staged_boundary_cost,
        partition_mode=args.event_staged_partition_mode,
        partition_profile=args.event_staged_partition_profile,
        event_contract=args.event_staged_event_contract,
        semantic_ownership_output=args.event_staged_semantic_ownership_output,
        unbounded_same_source=args.event_staged_unbounded_same_source,
        unbounded_writes=args.event_staged_unbounded_writes,
        exact_wake_sources=args.event_staged_exact_wake_sources,
        same_activity=args.event_staged_same_activity,
        split_activity=args.event_staged_split_activity,
        split_activity_min_members=args.event_staged_split_activity_min_members,
        duplicate_epsilon=args.event_staged_duplicate_epsilon,
        dispatch=args.event_staged_dispatch,
        gsim_byte_node_budget=getattr(args, "event_staged_gsim_byte_node_budget", None),
        gsim_byte_batch_budget=getattr(args, "event_staged_gsim_byte_batch_budget", None),
        round_continuation=args.event_staged_round_continuation,
        max_function_ops=getattr(args, "event_staged_max_function_ops", 64),
        max_tu_functions=getattr(args, "event_staged_max_tu_functions", 32),
        max_eval_rounds=args.max_round,
        dynamic_counts=args.event_staged_dynamic_counts,
        activity_driven_outputs=args.event_staged_activity_driven_outputs,
        inline_limits=args.event_staged_inline_limits,
        activity_word_registers=args.event_staged_activity_word_registers,
        elide_perf_counters=args.event_staged_elide_perf_counters,
        segment_large_supernodes=args.event_staged_segment_large_supernodes,
        segment_max_ops=getattr(args, "event_staged_segment_max_ops", None),
    )
    try:
        generate_from_existing_entry(
            source, args.top, output, model, options, frontend=frontend,
            ingest_threads=ingest_threads,
            flat_output=flat if args.store_grh_checkpoints and not args.resume_from_flat_grh else None,
            final_output=final if args.store_grh_checkpoints else None,
            roundtrip_output=Path(args.roundtrip_json).resolve() if args.roundtrip_verify else None,
            overwrite=args.overwrite_emit_cpp,
            checkpoints=args.store_grh_checkpoints,
        )
    except RuntimeError as error:
        if event_codegen_deferred(error):
            return 1
        raise
    return 0


def main() -> int:
    args = parse_args()
    if args.simulation_model == "event-staged":
        return run_event_staged(args)
    options = default_flow_options()
    if args.max_supernode_nodes is not None:
        options.max_supernode_nodes = args.max_supernode_nodes
    if args.merge_when_size is not None:
        options.merge_when_size = args.merge_when_size
    options.merge_trace = args.merge_trace
    pipeline = grh_pipeline()
    log("pipeline profile=" + os.environ.get("XS_GRHSIM_PIPELINE_PROFILE", "full"))
    log("configuration " + json.dumps(vars(options), sort_keys=True))
    flat_path = Path(args.flat_grh_json).resolve()
    final_path = Path(args.grhsim_json).resolve()
    roundtrip_path = Path(args.roundtrip_json).resolve()
    started = time.perf_counter()
    from grhsim_provenance import capture_generation, write_identity
    mixed_request = read_source_manifest(args.sources_manifest, args.top) if args.sources_manifest else None
    if mixed_request:
        pipeline = firrtl_canonical_pipeline(single_clock=args.simulation_model == "single-clock",
                                             clock=args.clock_port, reset=args.reset_port)
        if args.flatten_threads is not None:
            for name, pass_options in pipeline:
                if name == "hier-flatten":
                    pass_options["args"] = [f"-threads={args.flatten_threads}"]
    flat_preprocessed = bool(mixed_request)
    single_clock = args.simulation_model == "single-clock"
    inputs = {"filelist": args.filelist, "read_args": args.read_args_file}
    if mixed_request:
        inputs = {"sources_manifest": args.sources_manifest}
        inputs.update({f"source_{i}": source["path"] for i, source in enumerate(mixed_request["sources"])})
        for i, name in enumerate(mixed_request.get("firrtl_options", {}).get("annotation_files", [])):
            inputs[f"annotation_{i}"] = Path(mixed_request["input_root"]) / name
    identity = capture_generation("flat-grh-resume" if args.resume_from_flat_grh else
                                  "original-firrtl-mixed" if mixed_request else "original-sv",
        inputs=({"flat_grh": flat_path} if args.resume_from_flat_grh else inputs),
        configuration={"arguments": vars(args), "flow": vars(options)})
    write_identity(final_path.with_name(final_path.stem + ".generation-identity.json"), identity)
    with wolvrix.Session() as session:
        session.log_level = args.log_level
        session.diagnostics_raise_min_level = "none"
        if args.resume_from_flat_grh:
            def load_flat_grh():
                nonlocal flat_preprocessed
                flat_preprocessed, prefix_identity = resolve_flat_prefix(flat_path, top=args.top)
                identity["flat_grh_prefix"] = prefix_identity
                return session.read_json_file(str(flat_path), out_design="design.main")

            timed("load flat GRH", load_flat_grh, check_diagnostics=True)
            metadata = session.graph_metadata(design="design.main", top=args.top)["metadata"]
            checkpoint_model = metadata.get("grhsim.model", "event")
            if args.simulation_model and checkpoint_model != args.simulation_model:
                raise ValueError("Flat checkpoint execution model differs from --simulation-model")
            single_clock = checkpoint_model == "single-clock"
            write_identity(final_path.with_name(final_path.stem + ".generation-identity.json"), identity)
        else:
            if mixed_request:
                timed("ingest-firrtl", lambda: session.read_sources(
                    **mixed_request, out_design="design.main"), check_diagnostics=True)
            else:
                slang_args = read_slang_args(Path(args.filelist).resolve(), args.top, Path(args.read_args_file).resolve())
                timed("ingest RTL", lambda: session.read_sv(None, out_design="design.main", slang_args=slang_args),
                      check_diagnostics=True)
            identity["ingest_dependencies"] = session.graph_metadata(
                design="design.main", top=args.top)["metadata"].get("ingest.dependencies", [])
            write_identity(final_path.with_name(final_path.stem + ".generation-identity.json"), identity)
            for name, pass_options in pipeline:
                pass_options = dict(pass_options)
                if name == "event-exemption":
                    pass_options["top"] = args.top
                if name == "simplify" and args.dump_pre_simplify_json:
                    store_checkpoint(session, args.dump_pre_simplify_json.resolve(), design="design.main", top=args.top)
                explicit_keep = pass_options.pop("keep_declared_symbols", None)
                keep_declared = (explicit_keep if explicit_keep is not None else
                                 name not in {"split-static-array", "dead-code-elim", "expr-opt", "used-bits", "split-nodes",
                                              "constant-analysis", "alias-analysis", "pattern-detect", "common-expr"})
                run_pass(session, name, design="design.main", keep_declared_symbols=keep_declared, **pass_options)
            if args.store_grh_checkpoints:
                store_checkpoint(session, flat_path, design="design.main", top=args.top)
                identity["flat_grh_prefix"] = write_flat_prefix_identity(
                    flat_path, top=args.top, stage="post-opt" if flat_preprocessed else "pre-opt")
                write_identity(final_path.with_name(final_path.stem + ".generation-identity.json"), identity)

        before_partition = "converted" if single_clock else "event-output-split"

        def checkpoint(stage):
            if stage == "converted" and args.dump_post_conversion_json:
                store_checkpoint(session, args.dump_post_conversion_json.resolve(), design="design.main", top=args.top)
            if args.dump_pre_partition_json and stage == before_partition:
                store_checkpoint(session, args.dump_pre_partition_json.resolve(), design="design.main", top=args.top)
            if args.checkpoint_dir:
                store_checkpoint(session, args.checkpoint_dir.resolve() / f"{stage}.json", design="design.main", top=args.top)

        finish_simulation_graph(session, design="design.main", top=args.top, options=options,
                                checkpoint=checkpoint,
                                preprocessed=flat_preprocessed)
        if args.store_grh_checkpoints:
            store_checkpoint(session, final_path, design="design.main", top=args.top)
        if args.emit_cpp_dir:
            switches = cpp_emit_switches(args, when_size=options.merge_when_size, single_clock=single_clock)
            if args.no_inspection_artifacts:
                switches["inspection_artifacts"] = False
            timed("emit-grhsim-cpp", lambda: emit_cpp(
                session, design="design.main", top=args.top, output=args.emit_cpp_dir,
                generation_identity=identity,
                overwrite=args.overwrite_emit_cpp, max_function_lines=args.max_function_lines,
                max_tu_bytes=args.max_tu_bytes, max_round=args.max_round, waveform=args.emit_waveform,
                max_output_file_bytes=args.max_output_file_bytes,
                **switches))
    if args.roundtrip_verify:
        def verify_roundtrip():
            with wolvrix.Session() as session:
                session.diagnostics_raise_min_level = "none"
                checked(session.read_json_file(str(final_path), out_design="design.main"), "load ordinary GRH checkpoint")
                # A fresh session cannot reuse resolved IDs from the producer.
                finish_simulation_graph(session, design="design.main", top=args.top)
                store_checkpoint(session, roundtrip_path, design="design.main", top=args.top)
            if not filecmp.cmp(final_path, roundtrip_path, shallow=False):
                raise RuntimeError("GRH store/load/schedule-rebuild/store changed stable JSON bytes")

        with stage_journal_scope("verification"):
            timed("verify-roundtrip", verify_roundtrip)
        log("single-clock GRH round trip verified" if single_clock else
            "ordinary GRH round trip and schedule rebuild verified")
    log(f"total done {round((time.perf_counter() - started) * 1000)}ms")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

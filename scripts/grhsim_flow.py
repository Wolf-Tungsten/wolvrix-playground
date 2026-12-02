"""Shared ordinary-GRH simulation flow; no independent model or CPU planning pass."""

from __future__ import annotations

import argparse
import dataclasses
from contextlib import contextmanager
from contextvars import ContextVar
import json
import os
import shutil
import stat
import sys
import tempfile
import time
import uuid
from pathlib import Path

from grhsim_provenance import capture_generation, generated_identity, write_identity


_STAGE_JOURNAL_SCOPE = ContextVar("grhsim_stage_journal_scope", default="pipeline")

_CPP_EMIT_SWITCHES = {
    "shadow_commit": "schedule Commit by shadow-partition dirty bits",
    "inline_supernodes": "inline SuperNode bodies into Compute batches",
    "branchless_publications": "publish boundary changes with masked bit updates",
    "private_mux_regions": "evaluate private mux arms conditionally",
    "compact_boundaries": "emit compact boundary storage and direct scalar state reads",
}

_EXPERIMENTAL_CPP_EMIT_SWITCHES = {
    "bitmap_next_array_rows": "mark constant array rows directly in the Commit bitmap",
    "prioritize_array_writers": "evaluate same-row writes in priority order",
    "align_array_writer_chunks": "keep each array write priority tree in one chunk",
    "sparse_compute_words": "dispatch single-clock Compute by set bits in activity words",
}


def add_cpp_emit_switches(parser: argparse.ArgumentParser) -> None:
    for name, help_text in _CPP_EMIT_SWITCHES.items():
        parser.add_argument("--" + name.replace("_", "-"), action=argparse.BooleanOptionalAction,
                            default=True, help=help_text)
    parser.add_argument("--split-sibling-marking", action=argparse.BooleanOptionalAction,
                        default=False, help="hoist the current shadow exclusion out of sibling marking loops")
    parser.add_argument("--sparse-commit-words", default="",
                        help="comma-separated global Commit dirty word indices or inclusive ranges")
    parser.add_argument("--hoist-commit-word-enable", action=argparse.BooleanOptionalAction,
                        default=False, help="consume a dirty word with a shared write enable once")
    parser.add_argument("--sparse-compute-bytes", default="",
                        help="comma-separated Compute pending byte indices or inclusive ranges, or all")
    parser.add_argument("--group-commit-events", action=argparse.BooleanOptionalAction,
                        default=False, help="share event tests across consecutive Commit blocks")
    parser.add_argument("--commit-dirty-hints", action=argparse.BooleanOptionalAction,
                        default=False, help="tell the compiler that Commit dirty tests usually return false")
    parser.add_argument("--guard-compute-batches", action=argparse.BooleanOptionalAction,
                        default=False, help="skip out-of-line Compute batches with no pending bits")
    parser.add_argument("--inline-compute-segment-bytes", type=int, default=0,
                        help="target source bytes per inline Compute segment (0 uses the line budget)")
    parser.add_argument("--guard-inline-compute-words", action=argparse.BooleanOptionalAction,
                        default=False, help="skip complete groups of eight empty pending bytes in inline Compute segments")
    parser.add_argument("--unroll-sibling-marking", action=argparse.BooleanOptionalAction,
                        default=False, help="emit straight-line sibling updates for large tables")
    parser.add_argument("--precise-scalar-shadows", action=argparse.BooleanOptionalAction,
                        default=False, help="invalidate eligible Commit shadows on operand changes")
    parser.add_argument("--restore-consumed-sibling-bit", action=argparse.BooleanOptionalAction,
                        default=False, help="restore the consumed bit after publishing a sibling table")
    parser.add_argument("--guard-write-arguments", action=argparse.BooleanOptionalAction,
                        default=False, help="evaluate private scalar write arguments inside the task guard")
    parser.add_argument("--nested-private-mux-regions", action=argparse.BooleanOptionalAction,
                        default=False, help="include private nested muxes in the enclosing arm")
    parser.add_argument("--dense-next-arrays", action=argparse.BooleanOptionalAction,
                        default=False, help="use fixed NEXT slots for small arrays in the single-clock model")
    parser.add_argument("--sparse-next-commit", action=argparse.BooleanOptionalAction,
                        default=False, help="dispatch only set state bits in single-clock Commit")
    parser.add_argument("--compact-supernode-expressions", action=argparse.BooleanOptionalAction,
                        default=False, help="fold private scalar expressions and budget SuperNodes by executable statements")
    parser.add_argument("--compact-next-arrays", action=argparse.BooleanOptionalAction,
                        default=False, help="activate on array writes, use safe in-place updates or dirty-row commit, and emit small array muxes directly")
    parser.add_argument("--compact-compute-dispatch", action=argparse.BooleanOptionalAction,
                        default=False, help="guard single-clock Compute batches and colocate their out-of-line nodes")
    parser.add_argument("--group-scalar-next", action=argparse.BooleanOptionalAction,
                        default=False, help="commit dirty groups of scalar NEXT states in the single-clock model")
    parser.add_argument("--fuse-private-mux-regions", action=argparse.BooleanOptionalAction,
                        default=False, help="merge adjacent profitable private muxes with the same condition")
    for name, help_text in _EXPERIMENTAL_CPP_EMIT_SWITCHES.items():
        parser.add_argument("--" + name.replace("_", "-"), action=argparse.BooleanOptionalAction,
                            default=False, help=help_text)
    parser.add_argument("--small-next-array-bytes", type=int, default=0,
                        help="maximum byte size for grouped array Commit")
    parser.add_argument("--compute-inline-max-lines", type=int,
                        help="maximum lines for inlining short Compute SuperNodes")


def cpp_emit_switches(args: argparse.Namespace, *, when_size: int) -> dict:
    options = {**{name: getattr(args, name) for name in _CPP_EMIT_SWITCHES},
               "private_mux_threshold": when_size}
    if args.split_sibling_marking:
        options["split_sibling_marking"] = True
    if args.sparse_commit_words:
        options["sparse_commit_words"] = args.sparse_commit_words
    if args.hoist_commit_word_enable:
        options["hoist_commit_word_enable"] = True
    if args.sparse_compute_bytes:
        options["sparse_compute_bytes"] = args.sparse_compute_bytes
    if args.group_commit_events:
        options["group_commit_events"] = True
    if args.commit_dirty_hints:
        options["commit_dirty_hints"] = True
    if args.guard_compute_batches:
        options["guard_compute_batches"] = True
    if args.inline_compute_segment_bytes:
        options["inline_compute_segment_bytes"] = args.inline_compute_segment_bytes
    if args.guard_inline_compute_words:
        options["guard_inline_compute_words"] = True
    if args.unroll_sibling_marking:
        options["unroll_sibling_marking"] = True
    if args.precise_scalar_shadows:
        options["precise_scalar_shadows"] = True
    if args.restore_consumed_sibling_bit:
        options["restore_consumed_sibling_bit"] = True
    if args.guard_write_arguments:
        options["guard_write_arguments"] = True
    if args.nested_private_mux_regions:
        options["nested_private_mux_regions"] = True
    if args.dense_next_arrays:
        options["dense_next_arrays"] = True
    if args.sparse_next_commit:
        options["sparse_next_commit"] = True
    if args.compact_supernode_expressions:
        options["compact_supernode_expressions"] = True
    if args.compact_next_arrays:
        options["compact_next_arrays"] = True
    if args.compact_compute_dispatch:
        options["compact_compute_dispatch"] = True
    if args.group_scalar_next:
        options["group_scalar_next"] = True
    if args.fuse_private_mux_regions:
        options["fuse_private_mux_regions"] = True
    options.update({name: True for name in _EXPERIMENTAL_CPP_EMIT_SWITCHES if getattr(args, name)})
    if not 0 <= args.small_next_array_bytes < 2**64:
        raise ValueError("small-next-array-bytes must be a uint64")
    if args.small_next_array_bytes:
        options["small_next_array_bytes"] = args.small_next_array_bytes
    if args.compute_inline_max_lines is not None:
        if not 0 <= args.compute_inline_max_lines < 2**31:
            raise ValueError("compute-inline-max-lines must be a nonnegative int32")
        options["compute_inline_max_lines"] = args.compute_inline_max_lines
    return options


@contextmanager
def stage_journal_scope(scope: str):
    """Keep verification and replay work separate from the production stages."""
    token = _STAGE_JOURNAL_SCOPE.set(scope)
    try:
        yield
    finally:
        _STAGE_JOURNAL_SCOPE.reset(token)


def _stage_log_path() -> Path | None:
    """Return the optional JSONL stage journal configured by the caller.

    The production XiangShan Make target sets ``XS_FIRRTL_STAGE_LOG``.  Keeping
    the journal opt-in avoids adding filesystem work to the small fixture and
    unit-test flows while still making every long-running stage auditable in a
    full-chip run.
    """
    raw = os.environ.get("XS_FIRRTL_STAGE_LOG", "").strip()
    return Path(raw).resolve() if raw else None


def record_stage_event(stage: str, event: str, *, elapsed_s: float | None = None,
                       detail: str | None = None) -> None:
    """Append one stage lifecycle event to the configured JSONL journal.

    Journal failures are deliberately non-fatal: a diagnostic record must not
    change the simulation graph or hide the actual pass error.  The parent
    directory is created lazily so a caller can point the journal into its
    per-run ``ptmp`` evidence directory.
    """
    path = _stage_log_path()
    if path is None:
        return
    row = {"scope": _STAGE_JOURNAL_SCOPE.get(), "stage": stage,
           "event": event, "time": time.time()}
    if elapsed_s is not None:
        row["elapsed_s"] = elapsed_s
    if detail:
        row["detail"] = detail
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")
    except OSError:
        # Evidence collection is best effort.  Preserve the original workflow
        # error and keep the normal no-journal path allocation-free.
        return


STAGES = ("converted", "event-output-split", "activity-partitioned", "commit-partitioned")
SINGLE_CLOCK_STAGES = ("converted", "event-free-activity-partitioned")


def simulation_stage(metadata):
    """Return the completed simulation step described by checkpoint metadata."""
    if "grhsim.executionFailed" in metadata:
        raise ValueError("Cannot resume a failed GRHSIM checkpoint")
    for key, stage in (
        ("grhsim.eventFreeActivityPartitioned", SINGLE_CLOCK_STAGES[-1]),
        ("grhsim.commitPartitioned", "commit-partitioned"),
        ("grhsim.activityPartitioned", "activity-partitioned"),
        ("grhsim.computePartitioned", "compute-partitioned"),
        ("grhsim.computeCommitSplit", "compute-commit-split"),
        ("grhsim.eventOutputSplit", "event-output-split"),
        ("grhsim.logicDomain", "converted"),
    ):
        if key in metadata:
            return stage
    return None


def checked(diagnostics: list[dict], action: str) -> list[dict]:
    errors = [entry for entry in diagnostics if str(entry.get("kind", "")).lower() == "error"]
    if errors:
        raise RuntimeError(f"{action}: " + json.dumps(errors, ensure_ascii=False))
    return diagnostics


def run_pass(session, name: str, *, design: str, top: str | None = None, **options):
    start = time.perf_counter()
    print(f"[grhsim] {name} start", file=sys.stderr, flush=True)
    record_stage_event(name, "start")
    try:
        pass_kwargs = {"design": design, **options}
        if top is not None:
            pass_kwargs["top"] = top
        diagnostics = session.run_pass(name, **pass_kwargs)
        checked(diagnostics, name)
        session.print_diagnostics(diagnostics, min_level="info")
    except BaseException as error:
        elapsed = time.perf_counter() - start
        record_stage_event(name, "failed", elapsed_s=elapsed, detail=str(error))
        raise
    elapsed = time.perf_counter() - start
    record_stage_event(name, "done", elapsed_s=elapsed)
    print(f"[grhsim] {name} done {round(elapsed * 1000)}ms", file=sys.stderr, flush=True)
    return diagnostics


@dataclasses.dataclass
class FlowOptions:
    max_supernode_nodes: int = 35
    merge_when_size: int = 5
    merge_trace: str | None = None
    isolate_rising_calls: bool | None = None
    group_next_state: bool | None = None
    change_driven_system_tasks: bool | None = None

    def compute_options(self, *, single_clock: bool = False) -> dict:
        options = {
            "max_supernode_nodes": self.max_supernode_nodes,
            "merge_when_size": self.merge_when_size,
        }
        if self.merge_trace is not None:
            options["merge_trace"] = self.merge_trace
        if single_clock:
            for name in ("isolate_rising_calls", "group_next_state", "change_driven_system_tasks"):
                value = getattr(self, name)
                if value is not None:
                    options[name] = value
        return options


def finish_simulation_graph(session, *, design: str, top: str,
                            options: FlowOptions | None = None, checkpoint=None,
                            stop_after: str | None = None,
                            preprocessed: bool = False) -> None:
    """Resume completed graph stages and always rebuild the revision-local schedule."""
    info = session.graph_metadata(design=design, top=top)
    metadata = info["metadata"]
    stage = simulation_stage(metadata)
    single_clock = metadata.get("grhsim.model") == "single-clock"
    sequence = SINGLE_CLOCK_STAGES if single_clock else STAGES
    if stop_after is None:
        stop_after = sequence[-1]
    if stop_after not in sequence:
        raise ValueError(f"Unknown stop stage: {stop_after}")
    options = options or FlowOptions()
    # The old pre-Compute checkpoint still contains all inputs to Activity.
    # The old post-Compute checkpoint can also finish its original schedule.
    stage_index = {"compute-commit-split": 1, "compute-partitioned": 2}
    index = stage_index.get(stage) if stage not in sequence else sequence.index(stage)
    if index is not None and index > sequence.index(stop_after):
        raise ValueError("Checkpoint has already passed the requested stop stage")

    def run(name, **kwargs):
        # DCE and the whole-graph F22/F23 passes have no -top parameter;
        # partitioned simulation passes are graph-selectable.
        if name in {"dead-code-elim", "expr-opt", "used-bits", "split-nodes", "constant-analysis",
                    "alias-analysis", "pattern-detect", "common-expr"}:
            return run_pass(session, name, design=design, **kwargs)
        return run_pass(session, name, design=design, top=top, **kwargs)

    def saved():
        if checkpoint:
            checkpoint(stage)

    if stage is None and not preprocessed:
        # GSIM's F22/F23 passes operate on the ordinary GRH node graph. Keep
        # every liveness boundary explicit: DCE is a separate user-visible
        # pass around expression cleanup, used-bit narrowing, node splitting,
        # and constant propagation before lowering to GrhSIM.
        run("dead-code-elim", keep_declared_symbols=False)
        run("expr-opt", semantics="2state")
        run("used-bits", semantics="2state")
        run("split-nodes", semantics="2state")
        # SplitNodes creates slice-specific producers and leaves complete
        # reachability cleanup to the caller, matching GSIM's RemoveDeadNodes1
        # boundary.
        run("dead-code-elim", keep_declared_symbols=False)
        run("constant-analysis", semantics="2state")
        run("dead-code-elim", keep_declared_symbols=False)
        run("alias-analysis")
        run("pattern-detect")
        run("common-expr")
        run("dead-code-elim", keep_declared_symbols=False)
        run("grh-to-grhsim", logic_domain="2state")
        stage = "converted"
    elif stage is None and preprocessed:
        # F24 executes the complete ordinary-GRH prefix explicitly so its
        # stage journal matches the explicit ordinary-GRH prefix. Conversion
        # is still owned by this shared tail and establishes the checkpoint
        # stage used by restart and round-trip verification.
        run("grh-to-grhsim", logic_domain="2state")
        stage = "converted"
    if single_clock:
        if stage == "converted":
            saved()
            if stage == stop_after:
                return
            run("event-free-activity-partition", **options.compute_options(single_clock=True))
        elif stage == sequence[-1]:
            run("event-free-activity-partition")
        else:
            raise ValueError(f"Incompatible stage for single-clock model: {stage}")
        stage = sequence[-1]
        saved()
        return
    stages = (
        ("split-event-output", {}),
        ("activity-partition", options.compute_options()),
        ("split-compute-commit", {}),
    )
    if stage == "commit-partitioned":
        # The commit schedule uses graph-local IDs and is rebuilt after load.
        run("split-compute-commit")
    else:
        start = stage_index.get(stage) if stage not in STAGES else STAGES.index(stage)
        for index in range(start, len(stages)):
            saved()
            if stage == stop_after:
                return
            name, kwargs = stages[index]
            run(name, **kwargs)
            stage = STAGES[index + 1]
    saved()


def emit_cpp(session, *, design: str, top: str, output: Path, overwrite: bool = False,
             generation_identity=None, **options) -> None:
    """Generate a replacement fully before moving the previous model aside."""
    output = output.resolve()
    if output.exists() and (not output.is_dir() or output.is_symlink()):
        raise ValueError(f"CPU output must be a directory: {output}")
    if output.exists() and any(output.iterdir()) and not overwrite:
        raise ValueError(f"CPU output directory is not empty: {output}")
    output.parent.mkdir(parents=True, exist_ok=True)
    candidate = Path(tempfile.mkdtemp(prefix=f".{output.name}.generated-", dir=output.parent))
    backup = candidate.with_name(candidate.name + ".previous")
    try:
        identity = generation_identity if generation_identity is not None else capture_generation("api-emit")
        metadata = session.graph_metadata(design=design, top=top)["metadata"]
        single_clock = metadata.get("grhsim.model") == "single-clock"
        emitter = (session.emit_grhsim_single_clock_cpu_st_cpp if single_clock
                   else session.emit_grhsim_cpu_st_cpp)
        checked(emitter(design=design, top=[top], output=str(candidate), **options), emitter.__name__)
        write_identity(candidate / "generation-identity.json", {
            **identity, "emit": {"top": top, "options": options, "model": metadata.get("grhsim.model", "event")},
            "firrtl_node_policy": {key: value for key, value in
                metadata.items()
                if key in ("firrtl.nodeOptimization",
                           "grhsim.activityPartitioned", "grhsim.computePartitioned",
                           "grhsim.eventFreeActivityPartitioned")},
            "generated": generated_identity(candidate)})
        if output.exists():
            os.rename(output, backup)
        try:
            os.rename(candidate, output)
        except BaseException:
            if backup.exists():
                os.rename(backup, output)
            raise
        if backup.exists():
            shutil.rmtree(backup)
    finally:
        if candidate.exists():
            shutil.rmtree(candidate)


def store_checkpoint(session, path: Path, *, design: str, top: str) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    start = time.perf_counter()
    print(f"[grhsim] store checkpoint {path} start", file=sys.stderr, flush=True)
    pending = path.with_name(f".{path.name}.{uuid.uuid4().hex}.pending")
    descriptor = os.open(pending, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666)
    os.close(descriptor)
    try:
        checked(session.store_json(design=design, top=[top], mode="pretty-compact", output=str(pending)),
                f"store {path}")
        size = pending.stat().st_size
        if not size:
            raise RuntimeError(f"store {path}: empty checkpoint")
        if path.exists():
            pending.chmod(stat.S_IMODE(path.stat().st_mode))
        pending.replace(path)
        print(f"[grhsim] store checkpoint {path} done {round((time.perf_counter() - start) * 1000)}ms bytes={size}",
              file=sys.stderr, flush=True)
    finally:
        pending.unlink(missing_ok=True)

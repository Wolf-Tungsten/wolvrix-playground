"""Shared ordinary-GRH simulation flow; no independent model or CPU planning pass."""

from __future__ import annotations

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


STAGES = ("converted", "event-output-split", "compute-commit-split",
          "compute-partitioned", "commit-partitioned")


def simulation_stage(metadata):
    """Return the completed simulation step described by checkpoint metadata."""
    if "grhsim.executionFailed" in metadata:
        raise ValueError("Cannot resume a failed GRHSIM checkpoint")
    for key, stage in (
        ("grhsim.commitPartitioned", "commit-partitioned"),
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

    def compute_options(self) -> dict:
        options = {
            "max_supernode_nodes": self.max_supernode_nodes,
            "merge_when_size": self.merge_when_size,
        }
        if self.merge_trace is not None:
            options["merge_trace"] = self.merge_trace
        return options


def finish_simulation_graph(session, *, design: str, top: str,
                            options: FlowOptions | None = None, checkpoint=None,
                            stop_after: str = "commit-partitioned",
                            preprocessed: bool = False) -> None:
    """Resume completed graph stages and always rebuild the revision-local schedule."""
    info = session.graph_metadata(design=design, top=top)
    metadata = info["metadata"]
    stage = simulation_stage(metadata)
    if stop_after not in STAGES:
        raise ValueError(f"Unknown stop stage: {stop_after}")
    options = options or FlowOptions()
    if stage is not None and STAGES.index(stage) > STAGES.index(stop_after):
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
    stages = (
        ("split-event-output", {}),
        ("split-compute-commit", {}),
        ("partition-compute", options.compute_options()),
        ("partition-commit", {}),
    )
    if stage == "commit-partitioned":
        # The commit schedule uses graph-local IDs and is rebuilt after load.
        run("partition-commit")
    else:
        for index in range(STAGES.index(stage), len(stages)):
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
        checked(session.emit_grhsim_cpu_st_cpp(design=design, top=[top], output=str(candidate), **options), "emit grhsim-cpu-st-cpp")
        write_identity(candidate / "generation-identity.json", {
            **identity, "emit": {"top": top, "options": options},
            "firrtl_node_policy": {key: value for key, value in
                session.graph_metadata(design=design, top=top)["metadata"].items()
                if key in ("firrtl.nodeOptimization",
                           "grhsim.computePartitioned")},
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

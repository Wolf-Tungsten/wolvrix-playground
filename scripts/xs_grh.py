"""Shared XiangShan GRH preprocessing and checkpoint utilities."""

import json
import os
from pathlib import Path
import shlex
import stat
import sys
import time
import uuid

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
    # geometry violations deep inside const-fold.
    ("grh.verify", {}),
    ("simplify", {"semantics": "2state"}),
    ("grh.verify", {}),
    ("memory-init-check", {}),
]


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


def firrtl_canonical_pipeline(*, remove_singleton_state_axis: bool = True) -> list[tuple[str, dict]]:
    """Return the FIRRTL GRH preprocessing stages after ingest."""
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
    return pipeline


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


def checked(diagnostics: list[dict], action: str) -> list[dict]:
    errors = [entry for entry in diagnostics if str(entry.get("kind", "")).lower() == "error"]
    if errors:
        raise RuntimeError(f"{action}: " + json.dumps(errors, ensure_ascii=False))
    return diagnostics


def timed(action, callback, *, check_diagnostics=False):
    start = time.perf_counter()
    print(f"[xs-grh] {action} start", file=sys.stderr, flush=True)
    try:
        result = callback()
        return checked(result, action) if check_diagnostics else result
    finally:
        print(f"[xs-grh] {action} elapsed {round((time.perf_counter() - start) * 1000)}ms",
              file=sys.stderr, flush=True)


def run_pass(session, name, *, design, **options):
    diagnostics = timed(name, lambda: session.run_pass(name, design=design, **options),
                        check_diagnostics=True)
    session.print_diagnostics(diagnostics, min_level="info")
    return diagnostics


def store_checkpoint(session, path: Path, *, design: str, top: str, emit_def_users: bool = False) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    start = time.perf_counter()
    print(f"[xs-grh] store checkpoint {path} start", file=sys.stderr, flush=True)
    pending = path.with_name(f".{path.name}.{uuid.uuid4().hex}.pending")
    descriptor = os.open(pending, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666)
    os.close(descriptor)
    try:
        checked(session.store_json(design=design, top=[top], mode="pretty-compact",
                                   emit_def_users=emit_def_users, output=str(pending)),
                f"store {path}")
        size = pending.stat().st_size
        if not size:
            raise RuntimeError(f"store {path}: empty checkpoint")
        if path.exists():
            pending.chmod(stat.S_IMODE(path.stat().st_mode))
        pending.replace(path)
        print(f"[xs-grh] store checkpoint {path} done {round((time.perf_counter() - start) * 1000)}ms bytes={size}",
              file=sys.stderr, flush=True)
    finally:
        pending.unlink(missing_ok=True)

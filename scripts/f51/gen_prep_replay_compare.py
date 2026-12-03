"""Run F51 replay workers under the big-memory lock and compare their files."""

import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import NamedTemporaryFile
import time

from gen_compare import compare_models, first_difference


ROOT = Path(__file__).resolve().parents[2]
WORKER = Path(__file__).with_name("gen_prep_replay_worker.py")
LOCK_LIMIT_S = 355


def read_json(path):
    return json.loads(path.read_text())


def write_json(path, value):
    with NamedTemporaryFile(mode="w", dir=path.parent, prefix=f".{path.name}.",
                            suffix=".pending", delete=False) as stream:
        pending = Path(stream.name)
        json.dump(value, stream, indent=2, sort_keys=True)
        stream.write("\n")
    pending.replace(path)


def checkpoint_entries(root, *, allow_in_progress=False):
    directory = root / "checkpoints"
    manifest = directory / "manifest.json"
    if allow_in_progress and not manifest.is_file():
        journal = directory.resolve().parent / "metrics.jsonl"
        # The driver writes this row only after atomically publishing the checkpoint.
        lines = journal.read_text().split("\n")[:-1]
        rows = [json.loads(line) for line in lines]
        records = [row for row in rows if row["event"] == "checkpoint"]
    else:
        records = read_json(manifest)["checkpoints"]
    entries = {}
    for entry in records:
        stage = entry["stage"]
        name = entry["file"]
        if stage in entries or Path(name).name != name:
            raise ValueError(f"Invalid checkpoint entry {entry} in {directory}")
        entries[stage] = entry | {"path": directory / name}
    if next(iter(entries), None) != "ingest-firrtl":
        raise ValueError(f"Missing initial ingest-firrtl checkpoint in {directory}")
    return entries


def difference(reference, candidate):
    return first_difference(reference, candidate, checkpoint=True)


def run_worker(args, mode, package, output, logs, *, stage=None, source=None):
    logs.mkdir(parents=True, exist_ok=True)
    metrics = logs / "worker.json"
    metrics.unlink(missing_ok=True)
    log = logs / "worker.log"
    env = os.environ | {
        "PYTHONPATH": str(package), "PYTHONDONTWRITEBYTECODE": "1", "TMPDIR": str(args.scratch),
        "WOLVRIX_FIRRTL_INGEST_PROFILE": "1", "WOLVRIX_SIMPLIFY_PHASE_TIMING": "1",
        "WOLVRIX_GRHSIM_SN_TIMING": "0", "WOLVRIX_GRHSIM_PERF": "0",
    }
    command = [
        "flock", "--close", str(args.lock),
        "timeout", "--signal=KILL", f"{LOCK_LIMIT_S}s",
        args.python, "-S", str(WORKER), "--mode", mode,
        "--output", str(output), "--metrics", str(metrics),
        "--identity", str(args.identity), "--scratch", str(args.scratch),
    ]
    if stage is not None:
        command += ["--stage", stage]
    if source is not None:
        command += ["--input", str(source)]
    started = time.perf_counter()
    with log.open("w") as stream:
        result = subprocess.run(command, cwd=ROOT, env=env, stdout=stream, stderr=subprocess.STDOUT)
    measured = read_json(metrics) if metrics.is_file() else {}
    return measured | {
        "exit_status": result.returncode,
        "elapsed_with_lock_wait_s": time.perf_counter() - started,
        "log": str(log),
    }


def check_worker(result):
    if result.get("exit_status") or not result.get("success"):
        raise RuntimeError(f"Replay worker failed with status {result['exit_status']}. See {result['log']}")


def cache_key(args, stage, before, after):
    # A package rebuilt in place and changes in the replay driver invalidate the cache.
    package_files = []
    for path in sorted((args.frontier_package / "wolvrix").rglob("*")):
        if path.is_file() and (path.suffix == ".py" or ".so" in path.suffixes):
            stat = path.stat()
            package_files.append((str(path), stat.st_size, stat.st_mtime_ns, stat.st_ino))
    def digest(entry):
        if "sha256" in entry:
            return entry["sha256"]
        with entry["path"].open("rb") as stream:
            return hashlib.file_digest(stream, "sha256").hexdigest()

    identity = {
        "stage": stage,
        "before": digest(before),
        "after": digest(after),
        "config": hashlib.sha256(args.identity.read_bytes()).hexdigest(),
        "worker": hashlib.sha256(WORKER.read_bytes()).hexdigest(),
        "package": str(args.frontier_package),
        "package_files": package_files,
    }
    return hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()


def replay_reference(args, stage, before, after, candidate, result):
    """Cache the same stage run on the frontier package and loaded graph."""
    key = cache_key(args, stage, before, after)
    directory = args.cache_dir / f"{stage}-{key}"
    directory.mkdir(parents=True, exist_ok=True)
    reference = directory / "checkpoint.json"
    verdict = directory / "reference.json"
    # Serialize cache construction per stage independently of the global lock.
    with (directory / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if verdict.is_file() and reference.is_file():
            details = read_json(verdict)
            return reference if details["use_replayed_reference"] else after["path"], details | {
                "cached": True
            }
        if args.package == args.frontier_package:
            reference.unlink(missing_ok=True)
            try:
                reference.hardlink_to(candidate)
            except OSError:
                shutil.copyfile(candidate, reference)
            baseline = result
        else:
            baseline = run_worker(args, "stage", args.frontier_package, reference, directory,
                                  stage=stage, source=before["path"])
            check_worker(baseline)
        baseline_difference = difference(after["path"], reference)
        details = {"use_replayed_reference": baseline_difference is not None, "worker": baseline}
        if baseline_difference is not None:
            roundtrip_file = directory / "roundtrip.json"
            roundtrip = run_worker(args, "roundtrip", args.frontier_package, roundtrip_file,
                                   directory / "roundtrip", source=before["path"])
            details["roundtrip"] = roundtrip
            if roundtrip.get("success") and not roundtrip["exit_status"]:
                details["input_roundtrip_difference"] = difference(before["path"], roundtrip_file)
                details["reason"] = (
                    "load/store changed the input checkpoint bytes"
                    if details["input_roundtrip_difference"] is not None else
                    "load/store preserved the input bytes, but the frontier stage on a loaded graph "
                    "changed the output bytes"
                )
            else:
                details["reason"] = "frontier stage on the loaded checkpoint changed its output bytes"
            roundtrip_file.unlink(missing_ok=True)
            details["frontier_stage_difference"] = baseline_difference
        write_json(verdict, details)
        return reference if baseline_difference is not None else after["path"], details | {"cached": False}


def run_replay(args):
    args.out.mkdir(parents=True, exist_ok=True)
    verdict = args.out / "replay.json"
    verdict.unlink(missing_ok=True)
    result = {"schema": "wolvrix.f51.replay.v1", "command": args.command, "identical": None}
    try:
        entries = checkpoint_entries(args.frontier_dir, allow_in_progress=True)
        if args.command == "ingest-replay":
            stage, mode, before = "ingest-firrtl", "ingest", None
        elif args.command == "emit-replay":
            stage, mode, before = "emit-grhsim-cpp", "emit", entries.get("split-compute-nba")
            if before is None:
                raise ValueError("The frontier split-compute-nba checkpoint is still pending")
        else:
            stage, mode = args.stage, "stage"
            if stage == "dead-code-elim#1":
                stage = "dead-code-elim"
            stages = list(entries)
            if stage not in stages[1:]:
                raise ValueError(f"No frontier checkpoint for transform stage {stage!r}; "
                                 f"available stages: {', '.join(stages[1:])}")
            before = entries[stages[stages.index(stage) - 1]]
        source = before["path"] if before is not None else None
        output = args.out / ("model" if mode == "emit" else "checkpoint.json")
        result.update(run_worker(args, mode, args.package, output, args.out, stage=stage, source=source))
        result.update(stage=stage, input=str(source) if source else None, output=str(output))
        check_worker(result)
        started = time.perf_counter()
        if mode == "emit":
            reference = args.frontier_dir / "model"
            model = compare_models(reference, output)
            result.update(identical=model["identical"], model=model, reference=str(reference),
                          compare_s=time.perf_counter() - started)
        else:
            after = entries[stage]
            reference = after["path"]
            raw_difference = difference(reference, output)
            if mode == "stage" and raw_difference is not None:
                reference, baseline = replay_reference(args, stage, before, after, output, result.copy())
                result["frontier_reference"] = baseline
            detail = raw_difference if reference == after["path"] else difference(reference, output)
            result.update(identical=detail is None, reference=str(reference), first_difference=detail,
                          frontier_checkpoint_difference=raw_difference, frontier_stage_s=after["elapsed_s"],
                          stage_delta_s=result["stage_s"] - after["elapsed_s"],
                          comparison_and_reference_s=time.perf_counter() - started)
    except (OSError, ValueError, RuntimeError, KeyError) as error:
        result["error"] = str(error)
    write_json(verdict, result)
    if "error" in result:
        print(f"{result['error']} ({verdict})", file=sys.stderr)
        return 2
    print(f"{result['stage']}: {'identical' if result['identical'] else 'different'} ({verdict})")
    return 0 if result["identical"] else 1


def bisect(args):
    reference = checkpoint_entries(args.frontier_dir)
    candidate = list(checkpoint_entries(args.candidate_dir).values())
    verdict = args.candidate_dir / "bisect.json"
    compared = []
    first = None
    for index, stage in enumerate(reference):
        old = reference[stage]["path"]
        new = candidate[index] if index < len(candidate) else None
        if new is None or new["stage"] != stage:
            first = {"stage": stage, "kind": "stage-sequence", "candidate_stage": new and new["stage"]}
            break
        if not new["path"].is_file():
            first = {"stage": stage, "kind": "missing-checkpoint", "candidate": str(new["path"])}
            break
        detail = difference(old, new["path"])
        compared.append(stage)
        if detail is not None:
            first = {"stage": stage, "kind": "checkpoint", "difference": detail}
            break
    if first is None and len(candidate) > len(reference):
        first = {"stage": candidate[len(reference)]["stage"], "kind": "unexpected-stage"}
    if first is None:
        stage = "emit-grhsim-cpp"
        model = compare_models(args.frontier_dir / "model", args.candidate_dir / "model")
        compared.append(stage)
        if not model["identical"]:
            first = {"stage": stage, "kind": "emitted-model", "difference": model["first_difference"]}
    write_json(verdict, {"identical": first is None, "compared_stages": compared,
                         "first_different_stage": first["stage"] if first else None, "first_difference": first})
    print(f"{'All stages identical' if first is None else 'First difference: ' + first['stage']} ({verdict})")
    return 0 if first is None else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("stage-replay", "ingest-replay", "emit-replay", "gen-bisect"))
    parser.add_argument("--frontier-dir", "--frontier", type=Path, required=True)
    parser.add_argument("--frontier-package", type=Path)
    parser.add_argument("--python", default=sys.executable)
    parser.add_argument("--lock", type=Path)
    parser.add_argument("--identity", type=Path)
    parser.add_argument("--scratch", type=Path)
    parser.add_argument("--cache-dir", type=Path)
    parser.add_argument("--stage")
    parser.add_argument("--package", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--candidate-dir", type=Path)
    args = parser.parse_args()
    for name in ("frontier_dir", "frontier_package", "lock", "identity", "scratch", "cache_dir",
                 "package", "out", "candidate_dir"):
        path = getattr(args, name)
        if path is not None:
            setattr(args, name, path.absolute())
    if args.command == "gen-bisect":
        if args.candidate_dir is None:
            parser.error("--candidate-dir is required for gen-bisect")
        return bisect(args)
    if args.out is None or args.package is None or args.lock is None:
        parser.error("--out, --package and --lock are required for replay")
    if args.command == "stage-replay" and (not args.stage or args.frontier_package is None):
        parser.error("--stage and --frontier-package are required for stage-replay")
    args.package = args.package.resolve()
    if args.frontier_package is not None:
        args.frontier_package = args.frontier_package.resolve()
    args.identity = args.identity or args.frontier_dir / "config.json"
    args.scratch = args.scratch or args.frontier_dir / "scratch"
    args.cache_dir = args.cache_dir or args.frontier_dir / "reference-cache"
    return run_replay(args)


if __name__ == "__main__":
    raise SystemExit(main())

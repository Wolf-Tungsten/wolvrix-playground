"""Capture each boundary of the G00 generation path through the root Makefile."""

import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import time
from tempfile import TemporaryDirectory

from gen_compare import compare_checkpoints, compare_models
from gen_run import ROOT, append_json, make_command, proc_status


def load_json(path):
    return json.loads(path.read_text())


def write_json(path, data):
    pending = path.with_suffix(".pending")
    pending.write_text(json.dumps(data, indent=2) + "\n")
    pending.replace(path)


def file_sha256(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def generate(args):
    output = args.out.resolve()
    output.mkdir(parents=True, exist_ok=True)
    if (output / "stages.jsonl").exists():
        raise ValueError(f"Provide a fresh generation directory: {output}")
    scratch = (args.scratch or output.parent / "tmp").resolve()
    scratch.mkdir(parents=True, exist_ok=True)
    # Scratch depth determines slang's source locations embedded in generated C++.
    if len(scratch.relative_to(ROOT).parts) != 7:
        raise ValueError(f"Generation scratch must match the G00 depth: {scratch}")
    package = args.package.resolve()
    if not (package / "wolvrix/_wolvrix.so").is_file():
        raise ValueError(f"Missing compiler package: {package}")
    baseline = load_json(args.base / "xiangshan_grhsim.generation-identity.json")
    baseline_package = Path(load_json(args.base / "gen-summary.json")["package"]).resolve()
    if package == baseline_package:
        for library in baseline["loaded_libraries"]:
            if file_sha256(Path(library["path"])) != library["sha256"]:
                raise ValueError(f"G00 library hash changed: {library['path']}")
    values = {
        "PYTHONPATH": str(package),
        "PYTHONDONTWRITEBYTECODE": "1",
        "TMPDIR": str(scratch),
        "WOLF_ENV_SOURCED": "1",
        "WOLVRIX_FIRRTL_INGEST_PROFILE": "1",
        "WOLVRIX_SIMPLIFY_PHASE_TIMING": "1",
        "XS_GRHSIM_PIPELINE_PROFILE": "full",
        "GEN_PREP_DRIVER": str(package),
        "GEN_PREP_CHECKPOINTS": str(output / "checkpoints"),
        "GEN_PREP_METRICS": str(output / "metrics.jsonl"),
    }
    env = {key: value for key, value in os.environ.items()
           if key not in {"MAKEFLAGS", "MFLAGS", "MAKEOVERRIDES"}}
    command = [f"XS_GRHSIM_SCRIPT={Path(__file__).resolve()}" if arg.startswith("XS_GRHSIM_SCRIPT=") else arg
               for arg in make_command(args, output)]
    # The generation and all graph stores run under the same kernel lock.
    command = ["flock", str(args.lock.resolve()), *command]
    with (output / "make.log").open("w") as log:
        print(shlex.join(command), file=log, flush=True)
        started = time.monotonic()
        result = subprocess.run(command, cwd=ROOT, env=env | values, stdout=log, stderr=subprocess.STDOUT)
    write_json(output / "run.json", {"wall_s": time.monotonic() - started,
                                    "exit_status": result.returncode, "command": command})
    if result.returncode == 0:
        manifest(output)
    return result.returncode


def driver():
    sys.path.insert(0, str(ROOT / "scripts"))
    import grhsim_flow as flow
    import wolvrix
    import wolvrix_xs_grhsim as xs

    package = Path(os.environ["GEN_PREP_DRIVER"])
    if not Path(wolvrix.__file__).resolve().is_relative_to(package):
        raise RuntimeError(f"Expected Wolvrix from {package}, loaded {wolvrix.__file__}")
    output = Path(os.environ["GEN_PREP_CHECKPOINTS"])
    # Keep the production checkpoint callback for its normal tail. The pass
    # boundaries below cover that tail and the canonical FIRRTL prefix.
    sys.argv.extend(("--checkpoint-dir", str(output / ".tail")))
    original_store = xs.store_checkpoint
    original_run = flow.run_pass
    original_timed = xs.timed
    occurrences = Counter()

    with Path(os.environ["GEN_PREP_METRICS"]).open("w") as log:
        def sample(stage, event, elapsed=None, file=None):
            status = proc_status(os.getpid())
            append_json(log, {"stage": stage, "event": event, "elapsed_s": elapsed,
                              "file": file, "peak_rss_kib": status["VmHWM"],
                              "rss_kib": status["VmRSS"]})

        def save(session, name, started):
            elapsed = time.perf_counter() - started
            path = output / f"{name}.json"
            original_store(session, path, design="design.main", top="SimTop")
            sample(name, "checkpoint", elapsed, path.name)

        def run_pass(session, name, **kwargs):
            occurrences[name] += 1
            occurrence = occurrences[name]
            stage = name if occurrence == 1 else f"{name}#{occurrence}"
            started = time.perf_counter()
            sample(stage, "start")
            result = original_run(session, name, **kwargs)
            save(session, stage, started)
            return result

        def timed(name, callback, **kwargs):
            sample(name, "start")
            started = time.perf_counter()
            result = original_timed(name, callback, **kwargs)
            sample(name, "done", time.perf_counter() - started)
            return result

        class Session(wolvrix.Session):
            def __enter__(self):
                nonlocal active_session
                active_session = super().__enter__()
                return active_session

        def store_checkpoint(session, path, **kwargs):
            if path.parent == output / ".tail":
                # The pass wrappers just wrote this boundary.
                return
            return original_store(session, path, **kwargs)

        def timed_ingest(name, callback, **kwargs):
            started = time.perf_counter()
            result = timed(name, callback, **kwargs)
            if name == "ingest-firrtl":
                save(active_session, name, started)
            return result

        active_session = None
        wolvrix.Session = Session
        flow.run_pass = xs.run_pass = run_pass
        xs.timed = timed_ingest
        xs.store_checkpoint = store_checkpoint
        with TemporaryDirectory(prefix="ingest-", dir=os.environ["TMPDIR"]) as directory:
            scratch = Path(directory)
            (scratch / "AGENTS.md").symlink_to(ROOT / "AGENTS.md")
            (scratch / "wolvrix").symlink_to(ROOT / "wolvrix", target_is_directory=True)
            os.chdir(scratch)
            try:
                return xs.main()
            finally:
                os.chdir(ROOT)


def manifest(output):
    rows = [json.loads(line) for line in (output / "metrics.jsonl").read_text().splitlines()]
    checkpoints = output / "checkpoints"
    entries = [
        {"stage": row["stage"], "file": row["file"], "elapsed_s": row["elapsed_s"],
         "bytes": (checkpoints / row["file"]).stat().st_size,
         "sha256": file_sha256(checkpoints / row["file"])}
        for row in rows if row["event"] == "checkpoint"
    ]
    if len(entries) != 21 or entries[-1]["stage"] != "split-compute-nba":
        raise ValueError(f"Incomplete checkpoint sequence: {[entry['stage'] for entry in entries]}")
    write_json(checkpoints / "manifest.json", {"checkpoints": entries})


def publish(args):
    args.frontier.mkdir(parents=True, exist_ok=True)
    for name, source in (
        ("checkpoints", args.out / "checkpoints"),
        ("model", args.out / "model"),
        ("metrics.jsonl", args.out / "metrics.jsonl"),
        ("config.json", args.base / "xiangshan_grhsim.generation-identity.json"),
        ("scratch", args.out.parent / "tmp"),
    ):
        target = args.frontier / name
        if target.is_symlink() and target.resolve() == source.resolve():
            continue
        target.symlink_to(source.resolve(), target_is_directory=source.is_dir())


def verify(args):
    reference = args.base.resolve()
    output = args.out.resolve()
    models = compare_models(reference / "model", output / "model")
    checkpoints = compare_checkpoints(reference, output)
    reference_identity = load_json(reference / "xiangshan_grhsim.generation-identity.json")
    identity = load_json(output / "xiangshan_grhsim.generation-identity.json")
    same_inputs = {key: entry["sha256"] for key, entry in identity["inputs"].items()} == {
        key: entry["sha256"] for key, entry in reference_identity["inputs"].items()
    }
    same_libraries = identity["loaded_libraries"] == reference_identity["loaded_libraries"]
    path_arguments = {"checkpoint_dir", "emit_cpp_dir", "filelist", "flat_grh_json",
                      "grhsim_json", "read_args_file", "roundtrip_json", "sources_manifest"}
    old_args, new_args = (record["configuration"]["arguments"]
                         for record in (reference_identity, identity))
    differing_options = sorted(
        key for key in old_args.keys() | new_args.keys()
        if key not in path_arguments and old_args.get(key) != new_args.get(key)
    )
    same_flow = identity["configuration"]["flow"] == reference_identity["configuration"]["flow"]
    write_json(args.report, {"model": models, "checkpoints": checkpoints,
                             "same_input_hashes": same_inputs, "same_libraries": same_libraries,
                             "same_flow": same_flow, "differing_options": differing_options})
    print(f"{args.report}: emitted files identical={models['identical']}")
    passed = (models["identical"] and same_inputs and same_libraries and same_flow
              and not differing_options and all(row["identical"] for row in checkpoints.values()))
    return 0 if passed else 1


def main():
    if os.environ.get("GEN_PREP_DRIVER"):
        return driver()
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="action", required=True)
    for action in ("generate", "publish", "verify"):
        subparser = subparsers.add_parser(action)
        subparser.add_argument("--base", type=Path, required=True)
        subparser.add_argument("--out", type=Path, required=True)
    generation = subparsers.choices["generate"]
    generation.add_argument("--package", type=Path, required=True)
    generation.add_argument("--python", required=True)
    generation.add_argument("--make", required=True)
    generation.add_argument("--lock", type=Path, required=True)
    generation.add_argument("--scratch", type=Path)
    subparsers.choices["publish"].add_argument("--frontier", type=Path, required=True)
    subparsers.choices["verify"].add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    return {"generate": generate, "publish": publish, "verify": verify}[args.action](args)


if __name__ == "__main__":
    raise SystemExit(main())

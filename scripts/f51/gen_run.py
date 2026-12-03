"""Measure full-model generation through its normal Makefile entry point."""

import argparse
import fcntl
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import time


ROOT = Path(__file__).resolve().parents[2]
ROUNDS = ROOT / "ptmp/firrtl-ingest/F51/rounds"
F50 = ROOT / "ptmp/firrtl-ingest/F50/complete"
STAGE_SCRIPT = Path(__file__).with_name("gen_measure.py")
SAMPLE_INTERVAL_S = 2
GEN_LOWER_THREADS = 4


def append_json(stream, row):
    print(json.dumps(row, sort_keys=True), file=stream, flush=True)


def proc_status(pid):
    fields = {}
    for line in (Path("/proc") / str(pid) / "status").read_text().splitlines():
        key, _, value = line.partition(":")
        if key in {"VmRSS", "VmHWM", "Threads"}:
            fields[key] = int(value.split()[0])
    return fields


def busy_jobs():
    own_uid = os.getuid()
    jobs = []
    for path in Path("/proc").iterdir():
        if not path.name.isdecimal():
            continue
        try:
            if path.stat().st_uid != own_uid:
                continue
            args = (path / "cmdline").read_bytes().decode(errors="replace").strip("\0").split("\0")
            executable = Path(args[0]).name
            generator = any(Path(argument).name in {
                "wolvrix_xs_grhsim.py", "regen.py", "gen_measure.py", "xs_firrtl_grhsim",
                "_f51-regen", "wolvrix", "wolf-sv-parser",
            } for argument in args)
            competing = generator or executable.startswith("clang++") or executable in {"clang", "emu"}
            if not competing:
                competing = any(Path(argument).name in {
                    "measure_profile.py", "measure_counting.py", "measure.py",
                } for argument in args)
            if competing:
                jobs.append({"pid": int(path.name), "command": args, "generator": generator})
        except (FileNotFoundError, ProcessLookupError, PermissionError):
            continue
    return sorted(jobs, key=lambda row: row["pid"])


def machine_state(jobs):
    return {"time": time.time(), "loadavg": os.getloadavg(),
            "competing_jobs": jobs, "meminfo": (Path("/proc/meminfo").read_text().splitlines()[:5])}


def wait_for_machine(output, baseline):
    started = time.monotonic()
    with (output / "machine.jsonl").open("w") as stream:
        while True:
            jobs = busy_jobs()
            waited_s = time.monotonic() - started
            state = machine_state(jobs)
            state["waited_s"] = waited_s
            may_overlap = baseline and waited_s >= 900 and not any(job["generator"] for job in jobs)
            if not jobs or may_overlap:
                state["event"] = "start"
                append_json(stream, state)
                return state
            state["event"] = "wait"
            append_json(stream, state)
            time.sleep(5)


def run_logged(command, env, log):
    with log.open("w") as stream:
        print(shlex.join(command), file=stream, flush=True)
        subprocess.run(command, cwd=ROOT, env=env, stdout=stream, stderr=subprocess.STDOUT, check=True)


def build_compiler(args, output, env):
    compiler = output / "compiler"
    package = compiler / "compiler-package"
    compiler.mkdir(exist_ok=True)
    variables = {
        "PYTHON": args.python,
        "F51_BUILD_CACHE": compiler / "ccache",
        "F51_COMPILER": compiler,
        "F51_COMPILER_BUILD": compiler / "skbuild",
        "F49_COMPLETE_PACKAGE": package,
    }
    build_env = env | {"CCACHE_DIR": str(variables["F51_BUILD_CACHE"])}
    command = [args.make, "--no-print-directory", "-f", "scripts/f49/Makefile",
               "-f", "scripts/f51/build.mk", "_f51-compiler"]
    run_logged(command + [f"{name}={value}" for name, value in variables.items()],
               build_env, compiler / "make.log")
    return package


def perf_command(args, output, env):
    if not args.perf:
        return [], None
    options = ["perf", "record", "--no-buildid-cache", "-e", "cycles:u", "-F", "49",
               "--clockid", "mono", "--call-graph", "dwarf,16384", "-o"]
    try:
        run_logged([*options, str(output / "perf-probe.data"), "--", "/usr/bin/true"],
                   env, output / "perf-probe.log")
    except (OSError, subprocess.CalledProcessError) as error:
        return [], str(error)
    return [*options, str(output / "perf.data"), "--"], None


def read_metrics(path):
    if path.exists():
        return [json.loads(line) for line in path.read_text().splitlines()]
    return []


def collect_rss(process, output):
    metrics = output / "metrics.jsonl"
    pid = None
    next_sample = time.monotonic()
    with (output / "rss.jsonl").open("w") as stream:
        while process.poll() is None:
            if pid is None and metrics.exists():
                try:
                    pid = read_metrics(metrics)[0]["pid"]
                except (IndexError, json.JSONDecodeError):
                    pass
            if pid is not None:
                try:
                    fields = proc_status(pid)
                    append_json(stream, {"monotonic_ns": time.monotonic_ns(), "time": time.time(),
                                         "pid": pid, "rss_kib": fields.get("VmRSS"),
                                         "peak_rss_kib": fields.get("VmHWM"),
                                         "threads": fields.get("Threads")})
                except (FileNotFoundError, ProcessLookupError):
                    pass
            next_sample += SAMPLE_INTERVAL_S
            try:
                process.wait(timeout=max(0, next_sample - time.monotonic()))
            except subprocess.TimeoutExpired:
                continue


def generation_sources(args, output):
    frozen = F50 / "sources.json"
    if args.round == "G00" and args.variant == "baseline":
        return frozen

    request = json.loads(frozen.read_text(encoding="utf-8"))
    request["input_root"] = str((frozen.parent / request.get("input_root", ".")).resolve())
    request["firrtl_options"]["lower_threads"] = GEN_LOWER_THREADS
    manifest = output / "input-sources.json"
    manifest.write_text(json.dumps(request, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return manifest


def make_command(args, output):
    variables = {
        # An editable install in the venv can redirect wolvrix ahead of PYTHONPATH.
        "PYTHON": shlex.quote(args.python) + " -S",
        "SKIP_PY_INSTALL": 1,
        "XS_GRHSIM_SCRIPT": STAGE_SCRIPT,
        "XS_FIRRTL_BUILD": output,
        "XS_LOG_DIR": output,
        "RUN_ID": "gen",
        "XS_FIRRTL_STAGE_LOG": output / "stages.jsonl",
        "XS_FIRRTL_SOURCES_MANIFEST": generation_sources(args, output),
        "XS_FIRRTL_SIMULATION_MODEL": "event",
        "XS_FIRRTL_FLATTEN_THREADS": 16,
        "XS_FIRRTL_GENERATION_TIMEOUT": "40m",
        "XS_GRHSIM_MAX_SUPERNODE_NODES": 64,
        "XS_GRHSIM_MERGE_WHEN_SIZE": 5,
        "XS_GRHSIM_ROUNDTRIP_VERIFY": 0,
        "XS_GRHSIM_INSPECTION_ARTIFACTS": 0,
        "XS_GRHSIM_STORE_GRH_CHECKPOINTS": 1,
        "XS_GRHSIM_RESUME_FROM_FLAT_GRH_JSON": 0,
        "WOLVRIX_GRHSIM_WAVEFORM": 0,
        "GRHSIM_CPP_ENABLE": "",
        "GRHSIM_CPP_DISABLE": "",
        "WOLF_LOG": "info",
    }
    return [args.make, "--no-print-directory", "-C", str(ROOT), "xs_firrtl_grhsim",
            *(f"{name}={value}" for name, value in variables.items())]


def run(args, output, package, env):
    env["PYTHONPATH"] = str(package)
    env["GEN_PACKAGE"] = str(package)
    env["GEN_METRICS_FILE"] = str(output / "metrics.jsonl")
    timing_options = {
        "WOLVRIX_FIRRTL_INGEST_PROFILE": args.ingest_timing,
        "WOLVRIX_SIMPLIFY_PHASE_TIMING": args.phase_timing,
    }
    for name, enabled in timing_options.items():
        if enabled:
            env[name] = "1"
        else:
            env.pop(name, None)

    prefix, perf_error = perf_command(args, output, env)
    state = wait_for_machine(output, baseline=args.round == "G00" and args.variant == "baseline")
    command = prefix + make_command(args, output)
    print(f"Generation starting in {output} (perf={bool(prefix)}, idle wait={state['waited_s']:.1f} s)",
          flush=True)
    with (output / "make.log").open("w") as stream:
        print(shlex.join(command), file=stream, flush=True)
        start_ns = time.monotonic_ns()
        process = subprocess.Popen(command, cwd=ROOT, env=env, stdout=stream, stderr=subprocess.STDOUT)
        collect_rss(process, output)
        process.wait()
        finish_ns = time.monotonic_ns()

    metrics = read_metrics(output / "metrics.jsonl")
    emitted = next((row for row in metrics if row["stage"] == "emit-grhsim-cpp"
                    and row["event"] == "done"), None)
    run_start_ns = metrics[0]["monotonic_ns"] if metrics else None
    emit_done_ns = emitted["monotonic_ns"] if emitted else None
    summary = {"schema": "wolvrix.f51.generation-measurement.v1",
               "command": command, "package": str(package), "affinity": sorted(os.sched_getaffinity(0)),
               "machine_at_start": state, "perf_recorded": bool(prefix), "perf_probe_error": perf_error,
               "timing_options": timing_options,
               "make_start_ns": start_ns, "process_start_ns": run_start_ns, "emit_done_ns": emit_done_ns,
               "wall_s": ((emit_done_ns - run_start_ns) / 1e9) if emit_done_ns is not None else None,
               "make_to_emit_s": ((emit_done_ns - start_ns) / 1e9) if emit_done_ns is not None else None,
               "make_wall_s": (finish_ns - start_ns) / 1e9,
               "peak_rss_kib": emitted["peak_rss_kib"] if emitted else
                               max((row["peak_rss_kib"] for row in metrics), default=None),
               "process_peak_rss_kib": max((row["peak_rss_kib"] for row in metrics), default=None),
               "exit_status": process.returncode}
    (output / "gen-summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    return process.returncode


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--round", required=True)
    parser.add_argument("--variant", required=True)
    parser.add_argument("--gen-dir", type=Path, required=True)
    parser.add_argument("--python", required=True)
    parser.add_argument("--make", required=True)
    parser.add_argument("--package", default="")
    parser.add_argument("--perf", type=int, choices=(0, 1), required=True)
    parser.add_argument("--ingest-timing", type=int, choices=(0, 1), required=True)
    parser.add_argument("--phase-timing", type=int, choices=(0, 1), required=True)
    args = parser.parse_args()
    if not re.fullmatch(r"G[0-9]{2,}", args.round):
        parser.error("ROUND must be a generation round such as G00 or G01")
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]*", args.variant):
        parser.error("VARIANT must be a single path component")
    is_baseline = args.round == "G00" and args.variant == "baseline"
    output = ROUNDS / args.round / "gen"
    if not is_baseline:
        output /= args.variant
    if args.gen_dir.resolve() != output:
        parser.error(f"unexpected generation output directory: {args.gen_dir}")

    lock_path = ROUNDS / "G00/.gen.lock"
    with lock_path.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        output.mkdir(parents=True, exist_ok=True)
        if (output / "stages.jsonl").exists() or (output / "model").exists():
            parser.error(f"generation already exists in {output}; provide a fresh ROUND/VARIANT")
        # slang records SV filenames relative to the ingest working directory.
        # Keep its depth fixed so emitted source comments compare across variants.
        scratch = ROUNDS / args.round / "gen" / ".scratch"
        scratch.mkdir(exist_ok=True)
        inherited_make = {"MAKEFLAGS", "MFLAGS", "MAKEOVERRIDES"}
        env = {name: value for name, value in os.environ.items() if name not in inherited_make}
        env.update(TMPDIR=str(scratch), CCACHE_TEMPDIR=str(scratch),
                   PYTHONDONTWRITEBYTECODE="1", WOLF_ENV_SOURCED="1")
        package = Path(args.package).resolve() if args.package else None
        if package is None:
            package = build_compiler(args, output, env)
        if not (package / "wolvrix/_wolvrix.so").is_file():
            parser.error(f"missing compiler package: {package}")
        return run(args, output, package, env)


if __name__ == "__main__":
    raise SystemExit(main())

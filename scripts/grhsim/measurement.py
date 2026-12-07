"""Measure XiangShan emulators on fresh ext4 copies with a serialized PMU run."""

import argparse
from collections import Counter
import csv
from datetime import datetime
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time


ROOT = Path(__file__).resolve().parents[2]
ARCHIVE = ROOT / "ptmp/firrtl-ingest"
ROUNDS = ARCHIVE / "F54/rounds"
READY = ROOT / "testcase/xiangshan/ready-to-run"
CAP = ROOT / "scripts/run_resource_capped.py"
LAUNCH = ROOT / "scripts/f48/launch.sh"
CPU = 2
TIMEOUT = 150
PROGRESS = re.compile(rb"\[EMU_PROGRESS\] host_cycles=(\d+)[^\n]*? host_ms=(\d+)")
CYCLE_LIMIT = re.compile(rb"\[CYCLE_LIMIT\] cycles=(\d+) max_cycles=(\d+)")
sys.path.insert(0, str(ROOT / "scripts/f49"))
from load_metadata import observe_load, text_section
from measurement_summary import EVENTS, FRONTEND_EVENTS, measure, render_summary


def write_json(path, value):
    scratch = path.with_suffix(".new")
    scratch.write_text(json.dumps(value, indent=2) + "\n")
    scratch.replace(path)


def note(progress, message):
    print(message, flush=True)
    if progress:
        with progress.open("a") as log:
            log.write(f"- {datetime.now():%H:%M:%S} {message}\n")


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def relay(source, directory):
    pending = b""
    with (directory / "emu.log").open("wb", buffering=0) as log, (
        directory / "progress-clock.tsv"
    ).open("w", buffering=1) as clocks:
        clocks.write("monotonic_ns\thost_cycles\thost_ms\n")
        while chunk := source.read1(65536):
            received = time.monotonic_ns()
            log.write(chunk)
            complete, newline, pending = (pending + chunk).rpartition(b"\n")
            if newline:
                for match in PROGRESS.finditer(complete):
                    cycle, milliseconds = (int(value) for value in match.groups())
                    clocks.write(f"{received}\t{cycle}\t{milliseconds}\n")
                for match in CYCLE_LIMIT.finditer(complete):
                    cycle, cap = (int(value) for value in match.groups())
                    if cycle == cap:
                        (directory / "cycle_limit_clock.tsv").write_text(f"{received}\t{cycle}\t{cap}\n")


def preflight(sources):
    identity = ARCHIVE / "F49/identity.json"
    checksums = identity.parent / json.loads(identity.read_text())["runtime_inputs"]
    subprocess.run(["sha256sum", "-c", str(checksums)], cwd=ROOT, check=True)
    ready = dict.fromkeys(sources.values())
    for path in ready:
        if not path.is_file() or not os.access(path, os.X_OK):
            raise ValueError(f"Not an executable file: {path}")
        ready[path] = (digest(path), text_section(path))
    references = {}
    if "GSIM" in sources:
        references["GSIM"] = (ROUNDS / "R07/gsim-baseline/binary.sha256").read_text().split()[0]
    if "frontier" in sources:
        references["frontier"] = json.loads((ARCHIVE / "F53/frontier.json").read_text())["current"]["sha256"]
    for label, expected in references.items():
        if ready[sources[label]][0] != expected:
            raise ValueError(f"Unexpected {label} ELF identity: {sources[label]}")
    subprocess.run(["taskset", "-c", str(CPU), "setarch", "-R", "true"], check=True)
    return ready


def frontend_preflight():
    result = subprocess.run(
        ["perf", "stat", "-x", ";", "-e", ",".join(FRONTEND_EVENTS), "--",
         "taskset", "-c", str(CPU), "setarch", "-R", "bash", "-c",
         "for ((i=0;i<150000;i++)); do :; done"],
        check=True, stderr=subprocess.PIPE, text=True,
    )
    print(result.stderr, end="")
    running = {}
    for row in csv.reader(result.stderr.splitlines(), delimiter=";"):
        if len(row) >= 5 and row[2] in FRONTEND_EVENTS and not row[0].startswith("<"):
            running[row[2]] = float(row[4])
    if any(running.get(event, 0) < 99 for event in FRONTEND_EVENTS):
        raise ValueError(f"PMU preflight requires at least 99% occupancy for every event: {running}")


def run_sample(directory, label, source, sha, section, start, end, progress, events):
    directory.mkdir()
    copy = directory / "emu"
    if source.stat().st_dev != directory.stat().st_dev:
        raise ValueError(f"Source and sample must share the ext4 filesystem: {source}")
    try:
        with source.open("rb") as original, copy.open("xb") as destination:
            shutil.copyfileobj(original, destination, length=1024 * 1024)
        shutil.copymode(source, copy)
        if digest(copy) != sha:
            raise ValueError(f"Executable changed while preparing {directory}")
        metadata = {"label": label, "copy": str(copy), "source": str(source), "sha256": sha,
                    "start_cycle": start, "end_cycle": end}
        write_json(directory / "metadata.json", metadata)
        note(progress, f"{directory.name} start, copy `{copy}`")
        command = [sys.executable, str(CAP), "--memory-max-bytes", str(16 * 1024**3),
                   "--runtime-max-seconds", str(TIMEOUT), "--output", str(directory / "resources.json"),
                   "--", "perf", "stat", "-I", "1000", "-x", ";", "-e", ",".join(events),
                   "-o", str(directory / "perf-stat.csv"), "--",
                   sys.executable, __file__, "--mark", str(directory / "clock.tsv"),
                   "taskset", "-c", str(CPU), "prlimit", "--stack=8388608:", "setarch", "-R",
                   "sh", str(LAUNCH), "stdbuf", "-oL", "-eL", "./emu",
                   "-i", str(READY / "coremark-2-iteration.bin"),
                   "--diff", str(READY / "riscv64-nemu-interpreter-so"),
                   "-b", "0", "-e", str(end + 1), "-C", str(end), "--dump-commit-trace"]
        env = {name: os.environ[name] for name in ("PATH", "HOME", "USER", "XDG_RUNTIME_DIR",
                                                   "DBUS_SESSION_BUS_ADDRESS") if name in os.environ}
        env.update(LC_ALL="C", TMPDIR=str(directory), PYTHONDONTWRITEBYTECODE="1",
                   EMU_PROGRESS_EVERY_CYCLES="100", EMU_RUNTIME_PROFILE="0", EMU_PHASE_TIMING="0")
        (directory / "make.log").symlink_to("emu.log")
        l3 = Path(f"/sys/devices/system/cpu/cpu{CPU}/cache/index3/shared_cpu_list").read_text().strip()
        neighbors = set()
        for span in l3.split(","):
            first, _, last = span.partition("-")
            neighbors.update(range(int(first), int(last or first) + 1))
        with observe_load(directory, copy, section, CPU, neighbors) as loading:
            with subprocess.Popen(command, cwd=directory, env=env, stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT) as child:
                relay(child.stdout, directory)
                status = child.wait()
            (directory / "exit-status").write_text(f"{status}\n")
        metadata["load"] = loading
        write_json(directory / "metadata.json", metadata)
        try:
            result = sample_metrics(directory, metadata, events)
        except (ValueError, OSError, StopIteration) as error:
            note(progress, f"{directory.name} invalid: {error}")
            return False
        write_json(directory / "metrics.json", result)
        counters = (f", {result['l1i_misses_per_sim_cycle']/1e3:.3f} k L1I misses/cycle, "
                    f"{result['itlb_misses_per_sim_cycle']/1e3:.3f} k iTLB misses/cycle, "
                    f"{result['branch_misses_per_sim_cycle']/1e3:.3f} k branch misses/cycle"
                    if events == FRONTEND_EVENTS else "")
        note(progress, f"{directory.name} {result['cycles_per_sim_cycle']/1e6:.3f} M cycles/cycle, "
                       f"{result['instructions_per_sim_cycle']/1e6:.3f} M instructions/cycle, "
                       f"{result['wall_seconds']:.3f} s{counters}")
        return True
    finally:
        copy.unlink(missing_ok=True)


def sample_metrics(directory, metadata, events):
    load = metadata["load"]
    if load["error"] or load["aslr_enabled"] is not False or load["stack_soft_kib"] != 8192:
        raise ValueError(load["error"] or "F51 launch settings could not be verified")
    resources = json.loads((directory / "resources.json").read_text())
    if (resources["status"] != "success" or not resources["enforcement_verified"]
            or resources["memory_max_bytes"] != 16 * 1024**3 or resources["swap_max_bytes"] != 0
            or resources["runtime_max_seconds"] != TIMEOUT):
        raise ValueError("sample resource enforcement or exit was invalid")
    result = measure(directory, metadata["start_cycle"], metadata["end_cycle"], events)
    if min(result["perf_min_running_pct"].values()) < 99:
        raise ValueError("perf event occupancy is below 99%")
    return result


def summarize(output):
    report = render_summary(output)
    (output / "comparison.md").write_text(report)
    print(report, end="")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--side", nargs=2, action="append", default=[])
    parser.add_argument("--reference", nargs=2, action="append", default=[])
    parser.add_argument("--samples", type=int, default=5)
    parser.add_argument("--reference-samples", type=int, default=2)
    parser.add_argument("--start", type=int, default=8000)
    parser.add_argument("--end", type=int, default=20000)
    parser.add_argument("--progress", type=Path)
    parser.add_argument("--deadline-file", type=Path)
    parser.add_argument("--deadline-minutes", type=int, default=39)
    parser.add_argument("--rotate", action="store_true")
    parser.add_argument("--frontend-counters", action="store_true")
    parser.add_argument("--frontend-preflight", action="store_true")
    parser.add_argument("--summarize", action="store_true")
    args = parser.parse_args()
    if args.frontend_preflight:
        return frontend_preflight()
    if args.out is None:
        parser.error("--out is required")
    output = args.out.resolve()
    if not output.is_relative_to(ROUNDS) or output == ROUNDS:
        parser.error("--out must be inside the F54 rounds archive")
    if args.summarize:
        return summarize(output)
    if not (0 < args.start < args.end <= 20000 and args.start % 100 == args.end % 100 == 0):
        parser.error("window endpoints must be multiples of 100 within 100–20000")
    sides = args.side + args.reference
    labels = [label for label, _ in sides]
    if (len(args.side) < 2 or len(set(labels)) != len(labels) or args.samples < 1
            or args.reference_samples < 1
            or any(not re.fullmatch(r"[\w-]+", label) for label in labels)):
        parser.error("supply two or more uniquely named sides and a positive sample count")
    sources = {label: Path(path).resolve(strict=True) for label, path in sides}
    output.mkdir(parents=True)
    filesystem = subprocess.check_output(["findmnt", "-n", "-T", str(output), "-o", "FSTYPE"], text=True)
    if filesystem.strip() != "ext4":
        raise ValueError(f"Sample directory must be on ext4: {output}")
    prepared = preflight(sources)
    deadline = (int(args.deadline_file.read_text()) + args.deadline_minutes * 60
                if args.deadline_file else float("inf"))
    events = FRONTEND_EVENTS if args.frontend_counters else EVENTS
    if args.rotate:
        schedule = []
        candidates = [label for label, _ in args.side]
        references = [label for label, _ in args.reference]
        for index in range(max(args.samples, args.reference_samples)):
            shift = index % len(candidates)
            round_labels = candidates[shift:] + candidates[:shift] if index < args.samples else []
            if index < args.reference_samples:
                position = min(index + 1, len(round_labels))
                round_labels[position:position] = references
            schedule.extend(round_labels)
    else:
        schedule = [label for _ in range(args.samples) for label, _ in args.side]
        schedule += [label for _ in range(args.reference_samples) for label, _ in args.reference]
    schedule_record = {"order": schedule, "samples": dict(Counter(schedule))}
    if args.frontend_counters:
        schedule_record["events"] = events
        schedule_record["baseline"] = args.side[0][0]
    write_json(output / "schedule.json", schedule_record)
    complete = True
    lock_path = Path(os.environ.get("GRHSIM_MEASUREMENT_LOCK", ROUNDS / "R33/measurement.lock"))
    with lock_path.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        for ordinal, label in enumerate(schedule, 1):
            if time.time() + TIMEOUT + 5 > deadline:
                note(args.progress, "Batch deadline leaves insufficient time for the next 150 s sample")
                complete = False
                break
            directory = output / f"{ordinal:03}-{label}"
            source = sources[label]
            sha, section = prepared[source]
            valid = run_sample(directory, label, source, sha, section, args.start, args.end, args.progress, events)
            complete &= valid
            if not valid and (args.rotate or ordinal == 1):
                note(args.progress, "Batch stopped after a sample failed validation")
                break
    summarize(output)
    return int(not complete)


if __name__ == "__main__":
    if len(sys.argv) >= 4 and sys.argv[1] == "--mark":
        Path(sys.argv[2]).write_text(f"stat_child_start_ns\t{time.monotonic_ns()}\n")
        os.execvp(sys.argv[3], sys.argv[3:])
    sys.exit(main())

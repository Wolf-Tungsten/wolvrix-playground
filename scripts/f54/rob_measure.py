"""Run standalone ROB correctness and controlled PMU sampling."""

import argparse
from collections import defaultdict
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import shutil
from statistics import median
import subprocess
import sys
import time


ROOT = Path(__file__).resolve().parents[2]
WORK = ROOT / "ptmp/firrtl-ingest/F54/rob"
ROUND = ROOT / "ptmp/firrtl-ingest/F54/rounds/R48"
CPU = 2
ORDERS = ("original", "shuffle-43", "shuffle-44")
SAMPLES = 3
STEADY_START = 8000
EVENTS = ("cpu_cycles", "instructions", "l1i_misses", "itlb_misses", "branch_misses")


def write_json(path, value):
    scratch = path.with_suffix(".partial")
    scratch.write_text(json.dumps(value, indent=2) + "\n")
    scratch.replace(path)


def note(progress, message):
    print(message, flush=True)
    if progress:
        with progress.open("a") as stream:
            stream.write(f"- {datetime.now():%H:%M:%S} {message}\n")


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def records(log, kind):
    prefix = f"ROB_{kind} "
    return [dict(field.split("=", 1) for field in line[len(prefix):].split())
            for line in log.splitlines() if line.startswith(prefix)]


def check_storage(root):
    blocks = subprocess.check_output(["du", "-s", "-B1", "--", root, ROUND], text=True)
    used = sum(int(line.split()[0]) for line in blocks.splitlines())
    if used >= 29 * 1024**3:
        raise ValueError(f"ROB and R48 artifacts have reached {used} bytes")


def one_run(args, directory, model, order, source, digest, peer=None):
    check_storage(args.root)
    directory.mkdir()
    measured = args.mode == "measure"
    executable = source
    if measured:
        executable = directory / "rob_replay"
        if source.stat().st_dev != directory.stat().st_dev:
            raise ValueError(f"ELF and sample must share ext4: {source}")
        if shutil.disk_usage(directory).free < source.stat().st_size:
            raise ValueError("insufficient space for a fresh ELF copy")
        with source.open("rb") as original, executable.open("xb") as copy:
            shutil.copyfileobj(original, copy, length=1024 * 1024)
        shutil.copymode(source, executable)
        if sha256(executable) != digest:
            raise ValueError(f"ELF copy differs from {source}")
    metadata = {"model": model, "order": order, "elf": str(source), "elf_sha256": digest,
                "cpu": CPU, "aslr": False}
    if measured:
        metadata["copy_inode"] = executable.stat().st_ino
    write_json(directory / "metadata.json", metadata)
    command = ["timeout", "--kill-after=3s", f"{args.limit}s",
               "taskset", "-c", str(CPU), "setarch", "-R", str(executable),
               "--measure" if measured else "--verify", "--trace", str(args.trace),
               "--trace-mask", str(args.mask), "--steady-start", str(STEADY_START)]
    if peer is not None:
        command += ["--capture-unobserved" if model == "gsim" else "--compare-unobserved",
                    str(peer)]
    started = time.monotonic()
    try:
        with (directory / "run.log").open("w") as stream:
            result = subprocess.run(command, cwd=directory, stdout=stream, stderr=subprocess.STDOUT,
                                    env=os.environ | {"TMPDIR": str(directory)})
    finally:
        if measured:
            executable.unlink()
    metadata.update(returncode=result.returncode, wall_seconds=time.monotonic() - started)
    log = (directory / "run.log").read_text()
    metadata["prepare"] = records(log, "PREPARE")
    if measured:
        rows = {}
        for row in records(log, "MEASURE"):
            segment = row.pop("segment")
            row = {key: int(value) for key, value in row.items()}
            row["running_fraction"] = row["perf_running_ns"] / row["perf_enabled_ns"]
            row["per_cycle"] = {event: row[event] / row["cycles"] for event in EVENTS}
            rows[segment] = row
        metadata["segments"] = rows
        metadata["status"] = records(log, "MEASURE_STATUS")
        trace_cycles = metadata["prepare"][0]["cycles"] if metadata["prepare"] else "0"
        metadata["counters_valid"] = (result.returncode in (0, 1)
                              and len(metadata["status"]) == 1 and set(rows) == {"full", "steady"}
                              and rows["full"]["cycles"] == int(trace_cycles)
                              and rows["steady"]["cycles"] == rows["full"]["cycles"] - STEADY_START
                              and all(row["running_fraction"] >= 0.99 for row in rows.values()))
        metadata["usable"] = (metadata["counters_valid"] and result.returncode == 0
                              and metadata["status"][0]["assertion_count"] == "0")
        readings = ", ".join(f"{name} {row['per_cycle']['cpu_cycles']:.0f} cycles, "
                             f"{row['per_cycle']['instructions']:.0f} instructions per sim cycle"
                             for name, row in rows.items())
        if metadata["status"]:
            readings += " " + " ".join(f"{key}={value}" for key, value in metadata["status"][0].items())
    else:
        metadata["status"] = records(log, "VERIFY")
        metadata["first_difference"] = records(log, "DIFF")
        metadata["usable"] = (result.returncode == 0 and len(metadata["status"]) == 1
                              and metadata["status"][0]["assertion_count"] == "0"
                              and metadata["status"][0]["skipped_cycles"] == "1"
                              and int(metadata["status"][0]["compared_cycles"]) ==
                              int(metadata["status"][0]["cycles"]) - 1
                              and metadata["status"][0]["matched_cycles"] ==
                              metadata["status"][0]["compared_cycles"])
        readings = " ".join(line for line in log.splitlines()
                            if line.startswith(("ROB_DIFF ", "ROB_VERIFY ")))
    write_json(directory / "result.json", metadata)
    note(args.progress, f"{directory.name} exit={result.returncode} "
         f"usable={str(metadata['usable']).lower()} {readings}".rstrip())
    return metadata


def summarize(results):
    groups = defaultdict(list)
    for result in results:
        if result["counters_valid"]:
            groups[result["model"]].append(result)
    summary = {}
    for model, samples in groups.items():
        summary[model] = {"samples": len(samples),
                          "correct_samples": sum(row["usable"] for row in samples), "orders": {}}
        for order in dict.fromkeys(row["order"] for row in samples):
            order_rows = [row for row in samples if row["order"] == order]
            summary[model]["orders"][order] = segment_medians(order_rows)
        summary[model]["segments"] = segment_medians(samples)
    for model, info in summary.items():
        if model == "empty":
            continue
        for label, row in info["segments"].items():
            if "empty" in summary:
                empty = summary["empty"]["segments"][label]["per_cycle"]
                row["minus_driver_per_cycle"] = {event: row["per_cycle"][event] - empty[event]
                                                 for event in EVENTS}
            if "gsim" in summary:
                gsim = summary["gsim"]["segments"][label]["per_cycle"]
                fields = ("cpu_cycles", "instructions")
                row["relative_to_gsim"] = {event: row["per_cycle"][event] / gsim[event]
                                           for event in fields}
                if "empty" in summary:
                    row["relative_to_gsim_minus_driver"] = {
                        event: row["minus_driver_per_cycle"][event] / (gsim[event] - empty[event])
                        if gsim[event] > empty[event] else None for event in fields}
    return summary


def segment_medians(samples):
    return {
        segment: {
            "cycles": rows[0]["cycles"],
            "wall_seconds": median(row["wall_ns"] for row in rows) / 1e9,
            "per_cycle": {event: median(row["per_cycle"][event] for row in rows)
                          for event in EVENTS},
        }
        for segment in ("full", "steady")
        for rows in [[sample["segments"][segment] for sample in samples]]
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("replay", "measure"))
    for name in ("root", "out", "trace", "mask"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument("--work", type=Path, default=WORK)
    parser.add_argument("--progress", type=Path)
    parser.add_argument("--limit", type=int, required=True)
    parser.add_argument("--elf", nargs=3, action="append", metavar=("MODEL", "ORDER", "PATH"),
                        required=True)
    args = parser.parse_args()
    started = time.monotonic()
    args.root = args.root.resolve()
    args.work = args.work.resolve()
    args.out = args.out.resolve()
    args.trace = args.trace.resolve(strict=True)
    args.mask = args.mask.resolve(strict=True)
    if args.limit < 1 or not args.root.is_relative_to(WORK) or not (
            args.out.is_relative_to(WORK) or args.out.is_relative_to(ROUND) or
            args.out.is_relative_to(args.work)
    ):
        raise ValueError("sample directories must stay within F54/rob, R48 or the requested ROB work directory")
    measured = args.mode == "measure"
    sources = {}
    for model, order, filename in args.elf:
        key = (model, order)
        if key in sources or order not in ORDERS or not model.replace("-", "").isalnum():
            raise ValueError(f"invalid or duplicate ELF key {key}")
        source = Path(filename).resolve(strict=True)
        if not (source.is_relative_to(WORK) or source.is_relative_to(args.work)) or not os.access(source, os.X_OK):
            raise ValueError(f"expected a ROB executable: {source}")
        sources[key] = (source, sha256(source))
    models = tuple(dict.fromkeys(model for model, _ in sources))
    orders = ORDERS if measured else ("original",)
    expected = {(model, order) for model in models for order in orders
                if model != "empty" or order == "original"}
    if sources.keys() != expected or measured and "empty" not in models:
        raise ValueError("measurement requires all three link orders and the empty comparator")
    args.out.mkdir(parents=True, exist_ok=False)
    if measured and subprocess.check_output(
            ["findmnt", "-n", "-o", "FSTYPE", "-T", args.out], text=True).strip() != "ext4":
        raise ValueError(f"sample directory must be on ext4: {args.out}")
    write_json(args.out / "inputs.json", {"trace": str(args.trace), "mask": str(args.mask),
                                         "steady_start": STEADY_START,
                                         "trace_sha256": sha256(args.trace),
                                         "mask_sha256": sha256(args.mask)})
    results = []
    if not measured:
        peer = args.out / "gsim-unobserved.bin" if "gsim" in models else None
        if peer:
            models = ("gsim", *(model for model in models if model != "gsim"))
        for model in models:
            directory = args.out / f"01-original-{model}"
            comparison = peer if model == "gsim" or peer and peer.is_file() else None
            results.append(one_run(args, directory, model, "original", *sources[model, "original"],
                                   peer=comparison))
    for repetition in range(SAMPLES if measured else 0):
        for index, order in enumerate(orders):
            active = [model for model in models if (model, order) in sources]
            shift = (repetition + index) % len(active)
            for model in active[shift:] + active[:shift]:
                directory = args.out / f"{repetition + 1:02d}-{order}-{model}"
                results.append(one_run(args, directory, model, order, *sources[model, order]))
    usable = all(row["usable"] for row in results)
    summary = {"wall_seconds": time.monotonic() - started, "usable": usable,
               "completed": len(results), "results": results}
    if measured:
        summary["models"] = summarize(results)
    write_json(args.out / "summary.json", summary)
    note(args.progress, f"{args.mode} {summary['wall_seconds']:.3f} s, "
         f"{sum(row['usable'] for row in results)}/{len(results)} valid runs")
    return 0 if usable else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        sys.exit(str(error))

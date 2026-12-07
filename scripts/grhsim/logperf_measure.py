"""Prepare standalone link layouts and run controlled LogPerfEndpoint PMU trials."""

import argparse
from collections import defaultdict
import hashlib
import json
import os
from pathlib import Path
import random
import shlex
import shutil
from statistics import median
import subprocess
import sys
import time


ROOT = Path(__file__).resolve().parents[2]
ORDERS = ("original", "shuffle-43", "shuffle-44")
GROUPS = ("core", "l1", "frontend", "outer", "itlb")
MODELS = ("event-staged", "gsim")
WINDOW = 12000
MEMORY = 16 * 1024**3
LIMIT = 120


def write_text(path, value):
    partial = path.with_name(path.name + ".partial")
    partial.write_text(value)
    partial.replace(path)


def write_json(path, value):
    write_text(path, json.dumps(value, indent=2) + "\n")


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def link_order(args):
    objects = [Path(item) for item in args.objects.read_text().splitlines()]
    if not objects or len(objects) != len(set(objects)) or any(
            not obj.is_absolute() or not obj.is_file() for obj in objects):
        raise ValueError(f"invalid model object list: {args.objects}")
    if args.order != "original":
        random.Random(int(args.order.removeprefix("shuffle-"))).shuffle(objects)
    write_text(args.output, "".join(shlex.quote(str(obj)) + "\n" for obj in objects))


def note(progress, line):
    timestamp = subprocess.check_output(["date", "+%F %T %Z"], text=True).strip()
    print(line, flush=True)
    with progress.open("a") as stream:
        stream.write(f"- {timestamp} {line}\n")


def fields(log, prefix):
    rows = [dict(item.split("=", 1) for item in line.split()[1:])
            for line in log.splitlines() if line.startswith(prefix + " ")]
    return rows[0] if len(rows) == 1 else {}


def one_run(args, source, sha256, model, order, mode, group, repetition):
    directory = args.output / group / f"{repetition:02d}-{model}-{order}-{mode}"
    directory.mkdir(parents=True)
    binary = directory / "logperf_measure"
    if source.stat().st_dev != directory.stat().st_dev:
        raise ValueError(f"ELF staging requires its original ext4 filesystem: {source}")
    with source.open("rb") as original, binary.open("xb") as copy:
        shutil.copyfileobj(original, copy, length=1024**2)
    shutil.copymode(source, binary)
    if digest(binary) != sha256 or binary.stat().st_ino == source.stat().st_ino:
        raise ValueError(f"fresh ELF copy verification failed: {binary}")
    row = {"model": model, "order": order, "mode": mode, "group": group, "repetition": repetition,
           "source": str(source), "source_sha256": sha256, "copy_inode": binary.stat().st_ino,
           "source_inode": source.stat().st_ino, "cpu": 2, "aslr": False,
           "resources": str(directory / "resources.json")}
    write_json(directory / "metadata.json", row)
    started = time.monotonic()
    command = [sys.executable, "-S", str(ROOT / "scripts/run_resource_capped.py"),
               "--memory-max-bytes", str(MEMORY), "--runtime-max-seconds", str(LIMIT),
               "--output", row["resources"], "--", "taskset", "-c", "2", "setarch", "-R",
               str(binary), str(args.trace), str(args.edges), "--group", group, "--mode", mode]
    with (directory / "run.log").open("w") as log:
        result = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, check=False)
    binary.unlink()
    log = (directory / "run.log").read_text()
    status = fields(log, "LOGPERF_MEASURE")
    pmu = {key: int(value) for key, value in fields(log, "LOGPERF_PMU").items()}
    row.update(returncode=result.returncode, wall_seconds=time.monotonic() - started,
               status=status, pmu=pmu,
               unavailable=[line.split()[1] for line in log.splitlines() if line.startswith("LOGPERF_UNAVAILABLE ")])
    enabled = pmu.get("perf_enabled_ns", 0)
    running = pmu.get("perf_running_ns", 0)
    row["running_fraction"] = running / enabled if enabled else 0
    row["usable"] = (result.returncode == 0 and row["running_fraction"] >= 0.99 and
                     status.get("guest_cycles") == str(WINDOW) and status.get("guest_start") == "8000" and
                     status.get("guest_end") == "20000" and status.get("assertions") == "0" and
                     (group != "core" or {"cpu_cycles", "instructions", "branches", "branch_misses"} <= pmu.keys()))
    row["per_cycle"] = {key: value * enabled / running / WINDOW for key, value in pmu.items()
                        if running and not key.startswith("perf_")}
    write_json(directory / "result.json", row)
    readings = ", ".join(f"{key}={value:.2f}" for key, value in row["per_cycle"].items())
    note(args.progress, f"{group}/{directory.name} rc={result.returncode} PMU={row['running_fraction']:.5f} {readings}")
    return row


def aggregate(rows):
    values = defaultdict(list)
    for row in rows:
        if row["usable"]:
            for key, value in row["per_cycle"].items():
                values[key].append(value)
    return {key: median(samples) for key, samples in values.items()}


def subtract_counts(raw, control):
    result = {key: value - control[key] for key, value in raw.items() if key in control}
    if result.get("instructions", 0) > 0:
        result["cpi"] = result["cpu_cycles"] / result["instructions"]
    if result.get("branches", 0) > 0:
        result["branch_miss_fraction"] = result["branch_misses"] / result["branches"]
    return result


def summarize(rows, groups, sources):
    result = {}
    for model, order in sources:
        model_result = result.setdefault(model, {"orders": {}})
        order_result = model_result["orders"].setdefault(order, {})
        for group in groups:
            group_rows = [row for row in rows if row["model"] == model and row["group"] == group]
            raw = aggregate(row for row in group_rows if row["order"] == order and row["mode"] == "model")
            empty = aggregate(row for row in group_rows if row["mode"] == "empty")
            inputs = aggregate(row for row in group_rows if row["mode"] == "inputs")
            order_result[group] = {"raw": raw, "empty_control": empty, "inputs_control": inputs,
                                   "minus_empty": subtract_counts(raw, empty),
                                   "minus_inputs": subtract_counts(raw, inputs)}
    for model, model_result in result.items():
        overall = model_result["groups"] = {}
        for group in groups:
            group_rows = [row for row in rows if row["model"] == model and row["group"] == group]
            raw = aggregate(row for row in group_rows if row["mode"] == "model")
            empty = aggregate(row for row in group_rows if row["mode"] == "empty")
            inputs = aggregate(row for row in group_rows if row["mode"] == "inputs")
            net = subtract_counts(raw, empty)
            dispersion = {}
            for key in net:
                values = [order_data[group]["minus_empty"][key] for order_data in model_result["orders"].values()
                          if key in order_data[group]["minus_empty"]]
                dispersion[key] = {"minimum": min(values), "maximum": max(values),
                                   "range_fraction": (max(values) - min(values)) / abs(net[key]) if net[key] else None}
            overall[group] = {"raw": raw, "empty_control": empty, "inputs_control": inputs,
                              "minus_empty": net, "minus_inputs": subtract_counts(raw, inputs),
                              "orders_dispersion": dispersion}
    return result


def run(args):
    started = time.monotonic()
    args.output = args.output.resolve()
    args.trace = args.trace.resolve(strict=True)
    args.edges = args.edges.resolve(strict=True)
    args.progress = args.progress.resolve()
    args.output.mkdir(parents=True, exist_ok=False)
    filesystem = subprocess.check_output(["findmnt", "-n", "-o", "FSTYPE", "-T", args.output], text=True).strip()
    if filesystem != "ext4":
        raise ValueError(f"expected ext4 for ELF copies, found {filesystem}")
    sources = {}
    for model, order, filename in args.elf:
        if model not in MODELS or order not in ORDERS or (model, order) in sources:
            raise ValueError(f"invalid or repeated model layout {model}/{order}")
        path = Path(filename).resolve(strict=True)
        if not os.access(path, os.X_OK):
            raise ValueError(f"expected executable model ELF: {path}")
        sources[model, order] = (path, digest(path))
    models = tuple(dict.fromkeys(model for model, _ in sources))
    if any((model, "original") not in sources for model in models):
        raise ValueError("an original link is required for every model's controls")
    if args.repetitions < 1 or len(args.groups) != len(set(args.groups)):
        raise ValueError("expected positive repetitions and unique PMU groups")
    write_json(args.output / "input.json", {"trace": str(args.trace), "trace_sha256": digest(args.trace),
                                          "edges": str(args.edges), "edges_sha256": digest(args.edges),
                                          "timer_low_start": 8000, "timer_low_end_excluded": 20000,
                                          "timer_high_first": 8001, "timer_high_last": 20000,
                                          "filesystem": filesystem, "repetitions": args.repetitions})
    rows = []

    def trial(model, order, mode):
        rows.append(one_run(args, *sources[model, order], model, order, mode, group, repetition))
        write_json(args.output / "summary.json", {"wall_seconds": time.monotonic() - started,
                   "usable": sum(row["usable"] for row in rows), "completed": len(rows),
                   "models": summarize(rows, args.groups, sources), "trials": rows})

    for group in args.groups:
        for repetition in range(1, args.repetitions + 1):
            for index, order in enumerate(ORDERS):
                active = [model for model in models if (model, order) in sources]
                if (index + repetition) % 2 == 0:
                    active.reverse()
                for model in active:
                    trial(model, order, "model")
                    if order == "original":
                        trial(model, order, "empty")
                        trial(model, order, "inputs")
    valid = sum(row["usable"] for row in rows)
    note(args.progress, f"logperf_measure {valid}/{len(rows)} valid trials, {time.monotonic() - started:.3f} s")
    return 0 if valid == len(rows) else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    linker = commands.add_parser("link-order")
    linker.add_argument("--objects", type=Path, required=True)
    linker.add_argument("--order", choices=ORDERS, required=True)
    linker.add_argument("--output", type=Path, required=True)
    measure = commands.add_parser("run")
    for name in ("trace", "edges", "output", "progress"):
        measure.add_argument(f"--{name}", type=Path, required=True)
    measure.add_argument("--groups", nargs="+", choices=GROUPS, default=GROUPS)
    measure.add_argument("--repetitions", type=int, default=2)
    measure.add_argument("--elf", nargs=3, action="append", metavar=("MODEL", "ORDER", "PATH"), required=True)
    args = parser.parse_args()
    if args.command == "link-order":
        link_order(args)
        return 0
    return run(args)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        sys.exit(str(error))

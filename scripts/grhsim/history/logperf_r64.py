"""Compare, measure, and summarize one R64 LogPerfEndpoint variant."""

import argparse
from contextlib import redirect_stdout
import csv
import json
import os
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import logperf_measure as measurement
from logperf_counts import replace_once
from logperf_r64_guards import summarize as summarize_guards
from logperf_state import DUMP


EVENTS = {
    "core": {"cpu_cycles", "instructions", "branches", "branch_misses"},
    "outer": {"l1i_tag_misses"},
}


def read_json(path):
    return json.loads(path.read_text())


def compare(args):
    def sources(root):
        return {
            path.relative_to(root): measurement.digest(path)
            for path in root.rglob("*")
            if path.is_file() and path.suffix not in {".o", ".a", ".pch"}
        }

    candidate, reference = sources(args.candidate), sources(args.reference)
    differences = sorted(str(path) for path in candidate.keys() | reference.keys()
                         if candidate.get(path) != reference.get(path))
    value = {"files": len(candidate), "reference_files": len(reference), "differences": differences}
    measurement.write_json(args.output, value)
    print(json.dumps(value), flush=True)
    if differences:
        raise ValueError("R64 default generation differs from R62")


def registers(args):
    storage = {}
    for source in args.model.glob("grhsim_LogPerfEndpoint_tu*.cpp"):
        with source.open() as stream:
            for line in stream:
                if match := DUMP.search(line):
                    name, offset, width = match.groups()
                    if name in storage:
                        raise ValueError(f"duplicate generated register {name}")
                    storage[name] = int(offset), int(width)
    if len(storage) != 33037 or len({offset for offset, _ in storage.values()}) != len(storage):
        raise ValueError("generated state register map has unexpected size or duplicate offsets")
    with args.frozen.open(newline="") as stream:
        frozen = list(csv.DictReader(stream, delimiter="\t"))
    header = ("name", "offset", "handle", "width", "sample")
    changed = 0
    lines = ["\t".join(header) + "\n"]
    for row in frozen:
        offset, width = storage[row["name"]]
        if width != int(row["width"]):
            raise ValueError(f"generated register width changed for {row['name']}")
        changed += offset != int(row["offset"])
        row["offset"] = str(offset)
        lines.append("\t".join(row[key] for key in header) + "\n")
    measurement.write_text(args.output, "".join(lines))
    print(f"registers={len(frozen)} remapped_offsets={changed}", flush=True)


def count_driver(args):
    source = args.source.read_text()
    source = replace_once(source, "!CPU_ISSET(2, &affinity) || ",
                          "(!options.group.empty() && !CPU_ISSET(2, &affinity)) || ")
    source = replace_once(source, '" cpu=2 aslr=off assertions="',
                          '" cpu=" << sched_getcpu() << " aslr=off assertions="')
    measurement.write_text(args.output, source)


def measure(args):
    args.trace = args.trace.resolve(strict=True)
    args.edges = args.edges.resolve(strict=True)
    args.output.mkdir(parents=True, exist_ok=False)
    filesystem = subprocess.check_output(["findmnt", "-n", "-o", "FSTYPE", "-T", args.output],
                                         text=True).strip()
    if filesystem != "ext4":
        raise ValueError(f"expected ext4 for ELF copies, found {filesystem}")
    sources = {}
    for order, name in args.elf:
        path = Path(name).resolve(strict=True)
        if order not in measurement.ORDERS or order in sources or not os.access(path, os.X_OK):
            raise ValueError(f"invalid model layout {order}: {path}")
        sources[order] = path, measurement.digest(path)
    if "original" not in sources:
        raise ValueError("original link order is required for empty-driver controls")
    measurement.write_json(args.output / "input.json", {
        "trace": str(args.trace), "trace_sha256": measurement.digest(args.trace),
        "edges": str(args.edges), "edges_sha256": measurement.digest(args.edges),
        "filesystem": filesystem, "guest_window": [8000, 20000], "repetitions": 2,
    })
    rows = []
    progress = args.progress
    measurement.note(progress, f"{args.variant} PMU 开始")
    for group, events in EVENTS.items():
        for repetition in range(1, 3):
            for order, (source, digest) in sources.items():
                modes = ("model", "empty") if order == "original" else ("model",)
                for mode in modes:
                    row = measurement.one_run(args, source, digest, "event-staged", order, mode, group, repetition)
                    rows.append(row)
                    if not row["usable"] or not events <= row["pmu"].keys():
                        raise ValueError(f"{args.variant} invalid PMU trial {group}/{order}/{mode}/{repetition}")
        measurement.note(progress, f"{args.variant} {group} PMU 完成")
    for order in sources:
        readings = {}
        for group, events in EVENTS.items():
            group_rows = [row for row in rows if row["group"] == group]
            raw = measurement.aggregate(row for row in group_rows if row["mode"] == "model" and row["order"] == order)
            empty = measurement.aggregate(row for row in group_rows if row["mode"] == "empty")
            net = measurement.subtract_counts(raw, empty)
            readings.update({key: net[key] for key in events})
            if group == "core":
                readings.update(cpi=net["cpi"], branch_miss_fraction=net["branch_miss_fraction"])
        measurement.write_json(args.output / f"{order}.json", readings)
    measurement.write_json(args.output / "summary.json", {"trials": rows, "usable": len(rows)})


def result(args):
    logs, work = args.logs, args.work
    model = work / "event-staged"
    counts = read_json(logs / "counts/event-staged/summary.json")
    counts.update(guards(args))
    groups = counts["groups"]
    production_graph = read_json(model / "stage2/model.json")
    production_members = sum(read_json(model / "model.json")["node_operations"])
    if (production_graph["node_count"] != groups["all"]["nodes"]
            or production_members != groups["all"]["members"]):
        raise ValueError("production and counting graphs differ")
    binary = work / "measure/build/event-staged/original/logperf_measure"
    sections = subprocess.check_output(["size", "-A", str(binary)], text=True)
    text_bytes, = (int(item[1]) for line in sections.splitlines()
                   if (item := line.split()) and item[0] == ".text")
    pmu = {
        order: read_json(logs / args.tag / f"{order}.json")
        for order in measurement.ORDERS if (logs / args.tag / f"{order}.json").is_file()
    }
    data = {
        "variant": args.variant,
        "timings_s": {phase: read_json(logs / f"{phase}.resources.json")["elapsed_s"]
                      for phase in ("generate", "compile", "count-generate", "count-compile")},
        "static": {"supernodes": production_graph["node_count"], "members": production_members,
                   "text_bytes": text_bytes},
        "counts": counts,
        "pmu": pmu,
    }
    filename = "result.json" if args.tag == "pmu" else f"{args.tag}-result.json"
    measurement.write_json(logs / filename, data)
    print(json.dumps(data, separators=(",", ":")), flush=True)
    with redirect_stdout(sys.stderr):
        measurement.note(logs.parents[1] / "progress.md",
                         f"{args.variant} {args.tag} 完成，CPU 周期 {pmu['original']['cpu_cycles']:.2f}/guest 周期")


def guards(args):
    counts = args.logs / "counts/event-staged"
    cycles = read_json(counts / "summary.json")["cycles"]
    reading = summarize_guards(args.work / "event-staged-counts/model", counts, cycles)
    measurement.write_json(args.logs / "guard-counts.json", reading)
    print(json.dumps(reading, separators=(",", ":")), file=sys.stderr, flush=True)
    return reading


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    comparison = commands.add_parser("compare")
    for name in ("candidate", "reference", "output"):
        comparison.add_argument(name, type=Path)
    comparison.set_defaults(handler=compare)
    mapping = commands.add_parser("registers")
    for name in ("model", "frozen", "output"):
        mapping.add_argument(name, type=Path)
    mapping.set_defaults(handler=registers)
    driver = commands.add_parser("count-driver")
    driver.add_argument("source", type=Path)
    driver.add_argument("output", type=Path)
    driver.set_defaults(handler=count_driver)
    pmu = commands.add_parser("measure")
    for name in ("trace", "edges", "output", "progress"):
        pmu.add_argument(f"--{name}", type=Path, required=True)
    pmu.add_argument("--variant", required=True)
    pmu.add_argument("--elf", nargs=2, action="append", metavar=("ORDER", "PATH"), required=True)
    pmu.set_defaults(handler=measure)
    summary = commands.add_parser("result")
    summary.add_argument("variant")
    summary.add_argument("logs", type=Path)
    summary.add_argument("work", type=Path)
    summary.add_argument("tag")
    summary.set_defaults(handler=result)
    guard_count = commands.add_parser("guards")
    for name in ("work", "logs"):
        guard_count.add_argument(name, type=Path)
    guard_count.set_defaults(handler=guards)
    args = parser.parse_args()
    args.handler(args)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        sys.exit(str(error))

"""Reduce standalone LogPerfEndpoint samples and compare R57 use costs."""

import argparse
from bisect import bisect_right
from collections import Counter, defaultdict
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from provenance import (
    DSO_OFFSET, PERF_ROW, executable_segments, function_name, record_fields,
    tsv_rows, write_json, write_tsv,
)


TOP = "LogPerfEndpoint"
PURPOSES = ("operation", "call", "dispatch", "activity", "boundary",
            "state_guard", "state_write", "persistent_load")
METRICS = ("instructions_per_cycle", "cpu_cycles_per_cycle")
KEY_EVENTS = ("instructions:u", "ibs_op/swfilt/u")
SAMPLE_FLAGS = re.compile(r"PERF_RECORD_SAMPLE\(IP, (0x[\da-f]+)\)")
NODE_FUNCTION = re.compile(r"compute_node_(\d+)$")
GSIM_STEP_FUNCTION = re.compile(r"_ZN16SLogPerfEndpoint(?:4step|8resetAll|8subStep[0-7])Ev$")


def run_fields(log, prefix):
    rows = [record_fields(line) for line in log.splitlines() if line.startswith(prefix + " ")]
    if len(rows) != 1:
        raise ValueError(f"expected exactly one {prefix} record")
    return rows[0]


def read_window(run_log):
    log = run_log.read_text()
    window = run_fields(log, "LOGPERF_MEASURE")
    expected = {"guest_start": "8000", "guest_end": "20000", "guest_cycles": "12000",
                "cpu": "2", "aslr": "off", "assertions": "0"}
    if any(window.get(key) != value for key, value in expected.items()):
        raise ValueError(f"unexpected replay window: {window}")
    fields = run_fields(log, "LOGPERF_PMU")
    running = int(fields["perf_running_ns"]) / int(fields["perf_enabled_ns"])
    if running < 0.95:
        raise ValueError(f"insufficient PMU residency in {run_log}: {running:.2%}")
    totals = {event: int(fields[field]) / running
              for event, field in (("cycles:u", "cpu_cycles"), ("instructions:u", "instructions"))}
    if any(value <= 0 for value in totals.values()):
        raise ValueError(f"invalid cycle/instruction totals in {run_log}")
    # Counters and record FIFOs bracket the same 12,000 guest steps.
    guest_cycles = int(window["guest_cycles"])
    return {
        "sim_cycles": guest_cycles,
        "wall_seconds": int(window["wall_ns"]) / 1e9,
        "minimum_running_percent": 100 * running,
        "per_sim_cycle": {event: value / guest_cycles for event, value in totals.items()},
    }


def record(args):
    directory = args.directory.resolve()
    elf = args.elf.resolve(strict=True)
    copy = directory / "logperf_replay"
    subprocess.run(["cp", "--reflink=never", "--sparse=never", "--", elf, copy], check=True)
    control, ack = (directory / filename for filename in ("record.control", "record.ack"))
    os.mkfifo(control)
    os.mkfifo(ack)
    descriptors = [os.open(path, os.O_RDWR | os.O_NONBLOCK) for path in (control, ack)]
    try:
        command = [
            "perf", "record", "--no-buildid-cache", "--clockid", "mono", "-P", "-T",
            "-c", str(args.period), "-e", ",".join(KEY_EVENTS), "-D", "-1",
            "--control", f"fifo:{control},{ack}", "-o", "perf.data", "--",
            "taskset", "-c", "2", "prlimit", "--stack=8388608:", "setarch", "-R",
            "./logperf_replay", args.trace.resolve(), args.edges.resolve(), "--control", control, ack,
        ]
        with (directory / "run.log").open("w") as log, (directory / "perf.stderr").open("w") as stderr:
            subprocess.run(command, cwd=directory, stdout=log, stderr=stderr, check=True)
        read_window(directory / "run.log")
    finally:
        for descriptor in descriptors:
            os.close(descriptor)
        control.unlink()
        ack.unlink()


def function_ranges(elf):
    header = subprocess.check_output(["readelf", "-SW", str(elf)], text=True)
    match = re.search(r"^\s*\[\s*(\d+)\]\s+\.text\s+PROGBITS\s+([\da-f]+)\s+[\da-f]+\s+([\da-f]+)\s",
                      header, re.MULTILINE)
    if not match:
        raise ValueError(f"no .text section in {elf}")
    section, start, size = match.groups()
    start, size = int(start, 16), int(size, 16)
    end = start + size
    symbols = defaultdict(set)
    rows = subprocess.check_output(["readelf", "-sW", str(elf)], text=True)
    for fields in map(str.split, rows.splitlines()):
        if len(fields) < 8 or fields[3] not in ("FUNC", "IFUNC") or fields[6] != section:
            continue
        address, length = int(fields[1], 16), int(fields[2], 0)
        if length and start <= address < end:
            symbols[address].add((min(address + length, end), fields[7]))
    return symbols


def touched_functions(elf, addresses):
    ranges = function_ranges(elf)
    starts = sorted(ranges)
    ends = {address: max(end for end, _ in descriptors) for address, descriptors in ranges.items()}
    touched = set()
    misses = 0
    for address in addresses:
        index = bisect_right(starts, address) - 1
        while index >= 0 and address >= ends[starts[index]] and index > 0:
            if ends[starts[index - 1]] <= starts[index]:
                break
            index -= 1
        if index < 0 or address >= ends[starts[index]]:
            misses += 1
        else:
            touched.add(starts[index])
    return [(start, ends[start], "|".join(sorted(name for _, name in ranges[start])))
            for start in sorted(touched)], misses


def byte_footprint(ranges, *, model_only=False):
    if model_only:
        model_symbol = re.compile(r"(?:^|\|)_ZNK?\d+(?:GrhSIM_LogPerfEndpoint|SLogPerfEndpoint)")
        ranges = [(start, stop, name) for start, stop, name in ranges if model_symbol.search(name)]
    total = end = 0
    for start, stop, _ in sorted(ranges):
        total += max(0, stop - max(end, start))
        end = max(end, stop)
    return {"text_bytes": total, "functions": len(ranges)}


def counted_functions(elf, route, nodes, dispatch):
    if route == "event-staged":
        active = {int(row["node"]) for row in tsv_rows(nodes) if int(row["executions"])}
        wrappers = {row["function"] for row in tsv_rows(dispatch) if int(row["node"]) in active}

        def executed(symbol):
            name = function_name(symbol)
            node = NODE_FUNCTION.fullmatch(name)
            return name in wrappers or bool(node and int(node[1]) in active)
    else:
        def executed(symbol):
            return bool(GSIM_STEP_FUNCTION.fullmatch(symbol))

    ranges = []
    for start, descriptors in sorted(function_ranges(elf).items()):
        observed = sorted((end, name) for end, name in descriptors if executed(name))
        if observed:
            ranges.append((start, observed[-1][0], "|".join(name for _, name in observed)))
    if not ranges:
        raise ValueError(f"could not match execution evidence to {elf}")
    return ranges


def sample_rows(directory):
    with (directory / "perf-script.stderr").open("w") as stderr, subprocess.Popen(
        ["perf", "script", "--ns", "--no-demangle", "--show-lost-events", "-i", "perf.data",
         "-F", "time,event,period,ip,sym,dso,dsoff"], cwd=directory,
        stdout=subprocess.PIPE, stderr=stderr, text=True
    ) as process:
        for line in process.stdout:
            if match := PERF_ROW.match(line):
                yield match.groups()
            elif "LOST" in line.upper():
                raise ValueError(f"lost sample records in {directory}: {line.rstrip()}")
        if process.wait():
            raise RuntimeError(f"perf script failed in {directory}")


def audit_sampling(directory):
    flags = Counter()
    lost = 0
    with subprocess.Popen(["perf", "report", "--stdio", "--ns", "-D", "-i", "perf.data"],
                          cwd=directory, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          text=True) as process:
        for line in process.stdout:
            if match := SAMPLE_FLAGS.search(line):
                flags[match[1]] += 1
            elif "PERF_RECORD_LOST" in line:
                lost += 1
        if process.wait():
            raise ValueError(f"perf report failed in {directory}: {process.stderr.read()}")
    write_json(directory / "sampling-audit.json", {"ip_flags": flags, "lost_records": lost})
    if lost or not any(int(flag, 16) & 0x4000 for flag in flags):
        raise ValueError(f"lost records or no precise IP marks in {directory}")


def reduce(args):
    directory = args.directory.resolve()
    elf = args.elf.resolve()
    with elf.open("rb") as executable, (directory / "logperf_replay").open("rb") as copy:
        digest = hashlib.file_digest(executable, "sha256").hexdigest()
        if hashlib.file_digest(copy, "sha256").hexdigest() != digest:
            raise ValueError("perf sample executable does not match the linked ELF")
    window = read_window(directory / "run.log")
    audit_sampling(directory)
    segments = executable_segments(elf)
    addresses = []
    counts, periods, symbols = Counter(), Counter(), Counter()

    def rows():
        for timestamp, period, event, ip, symbol, descriptor in sample_rows(directory):
            if event not in KEY_EVENTS:
                continue
            offset = DSO_OFFSET.fullmatch(descriptor)
            filename = offset[1] if offset else descriptor
            if Path(filename).name == "logperf_replay":
                if not offset:
                    raise ValueError(f"missing executable file offset for IP {ip}")
                fp = int(offset[2], 16)
                address = next((fp - lo + base for lo, hi, base in segments if lo <= fp < hi), None)
                if address is None:
                    raise ValueError(f"sample IP {ip} outside the executable PT_LOAD ranges")
                addresses.append(address)
                symbols[symbol] += 1
            counts[event] += 1
            periods[event] += int(period)
            yield timestamp, event, period, ip, symbol, descriptor

    write_tsv(directory / "samples.tsv", ("time", "event", "period", "ip", "sym", "dso"), rows())
    if set(counts) != set(KEY_EVENTS) or not addresses:
        raise ValueError(f"missing instruction, cycle or executable samples in {directory}")

    # The control FIFO limits the samples themselves. Use their observed
    # bounds for the generic provenance reader, with a nanosecond-inclusive end.
    timestamps = [float(row["time"]) for row in tsv_rows(directory / "samples.tsv")]
    window.update(start_time=min(timestamps) - 1e-9, end_time=max(timestamps) + 1e-9)
    write_json(directory / "metadata.json", {"elf_sha256": digest, "sample_dso": "logperf_replay"})
    write_json(directory / "window.json", window)
    ranges, misses = touched_functions(elf, addresses)
    write_tsv(directory / "sampled-functions.tsv", ("start_address", "end_address", "symbol"),
              ((hex(start), hex(stop), name) for start, stop, name in ranges))
    footprint = {
        **byte_footprint(ranges),
        "model": byte_footprint(ranges, model_only=True),
        "samples_without_text_function": misses,
        "sample_counts": counts,
        "period_sums": periods,
        "executable_samples": len(addresses),
        "most_sampled_symbols": symbols.most_common(15),
    }
    write_json(directory / "footprint.json", footprint)


def compare(args):
    whole = next(row for row in tsv_rows(args.whole) if row["module"] == TOP)
    analysis = args.analysis
    standalone = next(row for row in tsv_rows(analysis / "modules.tsv") if row["module"] == TOP)
    purposes = {row["purpose"]: row for row in tsv_rows(analysis / "module-purpose.tsv")
                if row["module"] == TOP}
    columns = ("instructions", "cpu_cycles")
    rows = []
    for purpose in ("total", *PURPOSES, *sorted(purposes.keys() - set(PURPOSES))):
        entry = standalone if purpose == "total" else purposes.get(purpose, {})
        old = [float(whole.get(f"{purpose}_primary_{metric}", 0)) for metric in METRICS]
        new = [float(entry.get(metric, 0)) for metric in METRICS]
        for field in ("static_instructions", "static_bytes"):
            if purpose == "total" and not float(entry[field]):
                raise ValueError(f"missing attributed {field}")
        delta = [100 * (after / before - 1) if before else None for before, after in zip(old, new)]
        rows.append((purpose, *[value for metric in zip(old, new, delta) for value in metric]))
    write_tsv(args.out / "purpose-comparison.tsv", ("purpose", *(f"{kind}_{metric}"
              for metric in columns for kind in ("whole", "standalone", "change_pct"))), rows)
    summary = {
        "whole_primary_activity": float(whole["total_primary_instructions_per_cycle"])
        / float(whole["total_primary_static_instructions"]),
        "standalone_primary_activity": float(standalone["instructions_per_cycle"])
        / float(standalone["static_instructions"]),
    }
    for route in ("event-staged", "gsim"):
        dirs = sorted(path.parent for path in args.out.glob(f"{route}-*/footprint.json"))
        profiles = [json.loads((directory / "footprint.json").read_text()) for directory in dirs]
        if profiles:
            summary[f"{route}_runs"] = profiles
            ranges = {(int(row["start_address"], 16), int(row["end_address"], 16), row["symbol"])
                      for directory in dirs for row in tsv_rows(directory / "sampled-functions.tsv")}
            elf = args.staged if route == "event-staged" else args.gsim
            counted = counted_functions(elf, route, args.nodes, args.dispatch)
            write_tsv(args.out / f"{route}-counted-functions.tsv",
                      ("start_address", "end_address", "symbol"),
                      ((hex(start), hex(stop), name) for start, stop, name in counted))
            combined = {(start, stop): name for start, stop, name in ranges | set(counted)}
            observed = [(start, stop, name) for (start, stop), name in combined.items()]
            summary[f"{route}_union"] = {
                "main_executable": byte_footprint(ranges),
                "model": byte_footprint(ranges, model_only=True),
                "counted_model": byte_footprint(counted),
                "sampled_or_counted_model": byte_footprint(observed, model_only=True),
            }
    write_json(args.out / "summary.json", summary)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subcommands = parser.add_subparsers(required=True)
    record_parser = subcommands.add_parser("record")
    reduce_parser = subcommands.add_parser("reduce")
    for command in (record_parser, reduce_parser):
        command.add_argument("--directory", required=True, type=Path)
        command.add_argument("--elf", required=True, type=Path)
    record_parser.add_argument("--trace", required=True, type=Path)
    record_parser.add_argument("--edges", required=True, type=Path)
    record_parser.add_argument("--period", required=True, type=int)
    record_parser.set_defaults(run=record)
    reduce_parser.set_defaults(run=reduce)
    compare_parser = subcommands.add_parser("compare")
    compare_parser.add_argument("--whole", required=True, type=Path)
    compare_parser.add_argument("--analysis", required=True, type=Path)
    compare_parser.add_argument("--out", required=True, type=Path)
    for name in ("staged", "gsim", "nodes", "dispatch"):
        compare_parser.add_argument(f"--{name}", required=True, type=Path)
    compare_parser.set_defaults(run=compare)
    args = parser.parse_args()
    args.run(args)


if __name__ == "__main__":
    main()

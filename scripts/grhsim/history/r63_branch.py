"""Collect and classify LogPerfEndpoint IBS samples carrying branch flags."""

import argparse
from collections import Counter
import json
import os
from pathlib import Path
import re
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from logperf_provenance import read_window
from provenance import PERF_ROW, tsv_rows, write_json, write_tsv


SAMPLE = re.compile(
    r"(\d+) 0x[\da-f]+ \[0x[\da-f]+\]: PERF_RECORD_SAMPLE\(IP, (0x[\da-f]+)\):"
    r" \d+/\d+: 0x([\da-f]+) period: (\d+)"
)
RAW = re.compile(r"ibs_op_data:\s+([\da-f]+) ")
PURPOSES = ("dispatch", "activity", "state_guard", "operation", "call", "boundary",
            "persistent_load", "state_write", "driver", "other", "unresolved")


def record(args):
    directory = args.directory.resolve()
    executable = directory / "logperf_replay"
    subprocess.run(["cp", "--reflink=never", "--sparse=never", "--", args.elf, executable], check=True)
    control, ack = (directory / name for name in ("record.control", "record.ack"))
    descriptors = []
    try:
        for fifo in (control, ack):
            os.mkfifo(fifo)
            descriptors.append(os.open(fifo, os.O_RDWR | os.O_NONBLOCK))
        # Core PMU branch-misses rejects precise_ip. The IBS op tag supplies
        # the retiring branch's exact RIP together with its misprediction bit.
        command = [
            "perf", "record", "-R", "--no-buildid-cache", "--clockid", "mono", "-P", "-T",
            "-c", "65521", "-e", "ibs_op/cnt_ctl=1,swfilt/u", "-D", "-1",
            "--control", f"fifo:{control},{ack}", "-o", "perf.data", "--",
            "taskset", "-c", "2", "prlimit", "--stack=8388608:", "setarch", "-R",
            "./logperf_replay", args.trace.resolve(), args.edges.resolve(), "--control", control, ack,
        ]
        with (directory / "run.log").open("w") as log, (directory / "perf.stderr").open("w") as stderr:
            subprocess.run(command, cwd=directory, stdout=log, stderr=stderr, check=True)
    finally:
        for descriptor in descriptors:
            os.close(descriptor)
        for fifo in (control, ack):
            fifo.unlink(missing_ok=True)
    write_json(directory / "window.json", read_window(directory / "run.log"))


def raw_samples(path):
    value = None
    with path.open() as stream:
        for line in stream:
            if match := RAW.match(line):
                if value is not None:
                    raise ValueError(f"unused IBS payload in {path}")
                value = int(match[1], 16)
            elif match := SAMPLE.search(line):
                if value is None:
                    raise ValueError(f"missing IBS payload for {line.rstrip()}")
                timestamp, flags, ip, period = match.groups()
                yield int(timestamp), int(flags, 16), ip, int(period), value
                value = None
            else:
                raise ValueError(f"unexpected IBS record {line.rstrip()}")
    if value is not None:
        raise ValueError(f"trailing unused IBS payload in {path}")


def prepare(args):
    directory = args.directory
    results = Counter()

    def rows():
        with (directory / "samples.txt").open() as stream:
            records = raw_samples(directory / "raw-branches.txt")
            for (nanoseconds, flags, raw_ip, raw_period, value), line in zip(records, stream, strict=True):
                if (match := PERF_ROW.fullmatch(line)) is None:
                    raise ValueError(f"unexpected sample {line.rstrip()}")
                timestamp, period, event, ip, symbol, dso = match.groups()
                if (int(timestamp.replace(".", "")), ip, int(period)) != (nanoseconds, raw_ip, raw_period):
                    raise ValueError(f"raw sample and symbolized sample differ at {timestamp}")
                results["ibs_samples"] += 1
                if not flags & 0x4000 or value & (1 << 38):
                    results["inexact_or_invalid_ip"] += 1
                    continue
                # AMD IBS Op Data reports retired branch and miss on bits 37 and 35.
                if not value & (1 << 37):
                    continue
                results["precise_retiring_branch_samples"] += 1
                if not value & (1 << 35):
                    continue
                results["precise_mispredict_samples"] += 1
                results["miss_period_sum"] += raw_period
                results["return_mispredict_samples"] += bool(value & (1 << 34))
                results["fused_mispredict_samples"] += bool(value & (1 << 39))
                yield timestamp, event, period, ip, symbol, dso

    write_tsv(directory / "misses-sample.tsv", ("time", "event", "period", "ip", "sym", "dso"), rows())
    if not results["precise_mispredict_samples"]:
        raise ValueError("no precise mispredicts in standalone capture")
    write_json(directory / "ibsaudit.json", results)


def summarize(args):
    directory = args.directory
    rows = list(tsv_rows(directory / "attribution" / "sampled-ips.tsv"))
    audit = json.loads((directory / "capture" / "ibsaudit.json").read_text())
    r62 = json.loads(args.pmu.read_text())["models"]["event-staged"]["orders"]["original"]["core"]["minus_empty"]
    shares = Counter()
    non_branch_labels = Counter()
    for row in rows:
        weight = float(row["cpu_cycles_per_cycle"])
        purpose = row["purpose"] if row["purpose"] in PURPOSES else "other"
        if row["category"] == "driver":
            purpose = "driver"
        mnemonic = row["assembly"].split()[0]
        if not mnemonic.startswith(("j", "call", "ret", "loop")):
            # A macro-fused sample may point to the comparison's address.
            non_branch_labels[mnemonic] += weight
        shares[purpose] += weight
    shares["unresolved"] = max(0., 1. - sum(shares.values()))
    if sum(shares.values()) > 1.000001:
        raise ValueError("mispredict sample shares exceed one")

    misses, cycles = r62["branch_misses"], r62["cpu_cycles"]
    penalties = (10, 13, 20)

    def result(purpose, share):
        estimated_misses = share * misses
        return (purpose, round(share * audit["precise_mispredict_samples"]), share,
                estimated_misses, *(estimated_misses * penalty / cycles for penalty in penalties))

    write_tsv(directory / "purpose.tsv",
              ("purpose", "samples", "sample_share", "estimated_misses_per_guest_cycle",
               *(f"cycle_share_at_{penalty}_cycles_per_miss" for penalty in penalties)),
              [*(result(purpose, shares[purpose]) for purpose in PURPOSES), result("total", 1.)])
    write_json(directory / "attribution-audit.json", {
        "unique_resolved_ips": len(rows), "non_branch_mnemonic_shares": non_branch_labels,
        "r62_original_order_empty_subtracted": {"misses_per_guest_cycle": misses, "cpu_cycles_per_guest_cycle": cycles},
    })


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subcommands = parser.add_subparsers(required=True)
    capture = subcommands.add_parser("record")
    for name in ("directory", "elf", "trace", "edges"):
        capture.add_argument(name, type=Path)
    capture.set_defaults(func=record)
    preparation = subcommands.add_parser("prepare")
    preparation.add_argument("directory", type=Path)
    preparation.set_defaults(func=prepare)
    summary = subcommands.add_parser("summarize")
    summary.add_argument("directory", type=Path)
    summary.add_argument("pmu", type=Path)
    summary.set_defaults(func=summarize)
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()

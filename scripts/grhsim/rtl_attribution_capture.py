"""Normalize a ROB perf recording and audit AMD IBS branch-miss selection."""

import argparse
from collections import Counter
from itertools import zip_longest
from pathlib import Path
import re
import subprocess
import sys

from provenance import PERF_ROW, write_json, write_tsv


IBS = "ibs_op/cnt_ctl=1,swfilt/u"
RAW_SAMPLE = re.compile(
    r"(?P<time>\d+) 0x[0-9a-f]+ \[0x[0-9a-f]+\]: PERF_RECORD_SAMPLE\(IP, "
    r"(?P<flags>0x[0-9a-f]+)\): \d+/\d+: 0x(?P<ip>[0-9a-f]+) period: (?P<period>\d+)"
)
IBS_OP_DATA = re.compile(r"ibs_op_data:\s+([0-9a-f]+) ")
DISPLAYED_MISS = re.compile(r"\bOpBrnMisp ([01])\b")
EXACT_IP = 1 << 14
OP_RETURN = 1 << 34
BRANCH_MISPREDICTED = 1 << 36
BRANCH_RETIRED = 1 << 37
RIP_INVALID = 1 << 38
BRANCH_FUSED = 1 << 39
COLUMNS = ("time", "event", "period", "ip", "sym", "dso", "fused")


def samples(perf, audit, data="perf.data"):
    command = [perf, "script", "--ns", "--no-demangle", "--show-lost-events", "-i",
               str(data), "-F", "time,event,period,ip,sym,dso,dsoff"]
    with subprocess.Popen(command, stdout=subprocess.PIPE, text=True) as process:
        for line in process.stdout:
            if match := PERF_ROW.fullmatch(line):
                time, period, event, ip, symbol, dso = match.groups()
                yield time, event, int(period), ip, symbol, dso
            elif "LOST" in line.upper():
                audit["lost_records"] += 1
            elif line.strip():
                raise ValueError(f"unrecognized perf script row: {line.rstrip()}")
        if process.wait():
            raise RuntimeError("perf script failed")


def raw_ibs(perf, audit, data="perf.data"):
    command = [perf, "script", "-D", "--ns", "-i", str(data)]
    payload = None
    with subprocess.Popen(command, stdout=subprocess.PIPE, text=True) as process:
        for line in process.stdout:
            if match := IBS_OP_DATA.match(line):
                if payload is not None:
                    raise ValueError("duplicate IBS op data")
                payload = int(match[1], 16)
                miss = DISPLAYED_MISS.search(line)
                if miss and bool(payload & BRANCH_MISPREDICTED) != (miss[1] == "1"):
                    raise ValueError("IBS misprediction bit disagrees with perf's OpBrnMisp")
            elif match := RAW_SAMPLE.search(line):
                if payload is None:
                    raise ValueError("sample has no IBS op data")
                yield match, payload
                payload = None
            elif "PERF_RECORD_LOST" in line:
                audit["raw_lost_records"] += 1
        if process.wait():
            raise RuntimeError("perf script raw decode failed")
    if payload is not None:
        raise ValueError("trailing IBS op data")


def branch_misses(perf, audit, data="perf.data"):
    for row, raw in zip_longest(samples(perf, audit, data), raw_ibs(perf, audit, data)):
        if row is None or raw is None:
            raise ValueError("raw and symbolized IBS sample counts differ")
        time, event, period, ip, symbol, dso = row
        if not event.startswith("ibs_op/"):
            raise ValueError(f"expected IBS Op samples, found {event}")
        match, payload = raw
        if (match["time"], int(match["period"]), int(match["ip"], 16)) != (
            time.replace(".", ""), period, int(ip, 16)
        ):
            raise ValueError(f"raw and symbolized IBS records differ at {time}")
        audit["ibs_samples"] += 1
        if not int(match["flags"], 16) & EXACT_IP or payload & RIP_INVALID:
            audit["inexact_or_invalid_ip"] += 1
            if payload & BRANCH_RETIRED and payload & BRANCH_MISPREDICTED:
                audit["tagged_miss_without_valid_ip"] += 1
            continue
        if not payload & BRANCH_RETIRED:
            audit["precise_non_branch_samples"] += 1
            continue
        if not payload & BRANCH_MISPREDICTED:
            audit["precise_correct_branch_samples"] += 1
            continue
        audit["precise_mispredict_samples"] += 1
        audit["return_mispredict_samples"] += bool(payload & OP_RETURN)
        audit["fused_mispredict_samples"] += bool(payload & BRANCH_FUSED)
        audit["period_sum"] += period
        yield time, "branch-misses", period, ip, symbol, dso, int(bool(payload & BRANCH_FUSED))


def core_samples(perf, audit):
    for row in samples(perf, audit):
        audit["samples"] += 1
        audit["period_sum"] += row[2]
        yield (*row, 0)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("perf")
    parser.add_argument("event")
    args = parser.parse_args()
    audit = Counter()
    rows = branch_misses if args.event == IBS else core_samples
    output = Path("samples.tsv")
    partial = output.with_suffix(".partial")
    write_tsv(partial, COLUMNS, rows(args.perf, audit))
    write_json(Path("capture-audit.json"), {
        "event": args.event,
        "exact_ip_required": args.event == IBS,
        "lost_records": 0,
        "raw_lost_records": 0,
        **audit,
    })
    if audit["lost_records"] or audit["raw_lost_records"]:
        raise ValueError("perf reported lost samples")
    if not audit["period_sum"]:
        raise ValueError("perf yielded no attributable samples")
    partial.replace(output)


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, ValueError) as error:
        sys.exit(f"ROB capture: {error}")

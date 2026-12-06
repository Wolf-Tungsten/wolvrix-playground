"""Summarize the observed prefix of an unfinished F54 CoreMark 50k run."""

import argparse
from dataclasses import asdict
import json
from pathlib import Path

from coremark_trace import RETIRE, TRACE, Trace


def observe(log, expected):
    report = {
        "log": str(log),
        "reset_completed": False,
        "difftest_enabled": False,
        "first_commit": None,
        "commit_1000": None,
        "commit_records": 0,
        "trace_rows": 0,
        "first_trace_difference": None,
    }
    if not log.is_file():
        return report
    with log.open(errors="replace") as stream:
        for line in stream:
            if not line.endswith("\n"):
                break
            if line.startswith("Using simulated") and " RAM" in line:
                report["reset_completed"] = True
            if "Difftest enabled" in line:
                report["difftest_enabled"] = True
            match = TRACE.search(line)
            if match is None:
                continue
            index, event, cycle, pc, inst, detail = match.groups()
            if event == "commit":
                retire = RETIRE.match(detail)
                effect = " ".join(retire.groups()[:3]) if retire and retire[1] == "1" else ""
            else:
                effect = detail.split(" cause ")[-1].split()[0] if " cause " in detail else ""
            trace = asdict(Trace(int(index), int(cycle), event, pc, inst, effect, detail))
            row = report["trace_rows"]
            reference = expected[row] if row < len(expected) else None
            if report["first_trace_difference"] is None and reference != trace:
                report["first_trace_difference"] = {
                    "index": row, "reference": reference, "candidate": trace,
                }
            report["trace_rows"] += 1
            if event == "commit":
                report["commit_records"] += 1
                if report["commit_records"] == 1:
                    report["first_commit"] = trace
                if report["commit_records"] == 1000:
                    report["commit_1000"] = trace
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("log", type=Path)
    parser.add_argument("reference", type=Path)
    args = parser.parse_args()
    reference = json.loads(args.reference.read_text())
    print(json.dumps(observe(args.log, reference["trace"]), indent=2))


if __name__ == "__main__":
    main()

"""Compare three complete XiangShan CoreMark traces against Verilator."""

import json
from pathlib import Path
import sys

from measure import workload
from trace import COMMIT, trace


def summarize(directory, console_path):
    # UART characters can precede commit records on the same line.
    # Strip just the records, including their own newlines, for CoreMark.
    with (directory / "emu.log").open("rb") as source, console_path.open("wb") as console:
        for line in source:
            console.write(COMMIT.sub(b"", line))
    result = workload(directory, console_path.resolve())
    del result["host_ms"]
    stream = trace(directory / "emu.log")
    frozen = directory / "trace.json"
    if frozen.exists() and stream != json.loads(frozen.read_text()):
        raise ValueError(f"{directory}: trace differs from saved digest")
    if stream["elapsed_ticks"] != result["coremark_ms"]:
        raise ValueError(f"{directory}: timer reads disagree with CoreMark")
    return {**result, **stream}


def records(directory):
    with (directory / "emu.log").open("rb") as source:
        for line in source:
            if match := COMMIT.search(line):
                yield match


def compare(reference, candidate):
    # After the first control-flow divergence, equal indices no longer
    # necessarily refer to the same dynamic instruction.
    first = {}
    pc_inst_prefix = 0
    changed = {"writeback": 0, "inactive_data": 0, "other": 0}
    for left, right in zip(records(reference), records(candidate)):
        if left[0] == right[0]:
            pc_inst_prefix += 1
            continue
        pair = [m[0].decode().rstrip() for m in (left, right)]
        first.setdefault("record", pair)
        if (left[2], left[3]) != (right[2], right[3]):
            first["pc_or_inst"] = pair
            break
        pc_inst_prefix += 1
        if left[4] != right[4] or (left[4] == b"1" and (left[5], left[6]) != (right[5], right[6])):
            changed["writeback"] += 1
            first.setdefault("writeback", pair)
        elif left[4] == b"0" and left[6] != right[6]:
            changed["inactive_data"] += 1
        else:
            changed["other"] += 1
    return {"pc_inst_prefix": pc_inst_prefix, "changed_in_prefix": changed, "first": first}


def main(verilator, grhsim, gsim):
    paths = {"verilator": verilator, "grhsim": grhsim, "gsim": gsim}
    results = {key: summarize(path, verilator.parent / f"{key}.console.log")
               for key, path in paths.items()}
    comparisons = {}
    for key in ("grhsim", "gsim"):
        diff = compare(verilator, paths[key])
        diff["matches"] = results[key] == results["verilator"] and not diff["first"]
        comparisons[key] = diff
    report = json.dumps({"runs": results, "vs_verilator": comparisons}, indent=2)
    (verilator.parent / "alignment.json").write_text(report + "\n")
    print(report)
    if not comparisons["grhsim"]["matches"]:
        raise SystemExit("GRHSIM differs from Verilator, see alignment.json")


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:]))

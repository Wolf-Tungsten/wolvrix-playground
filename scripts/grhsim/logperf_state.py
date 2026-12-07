#!/usr/bin/env python3
"""Map frozen FIRRTL state names to the reference FST and staged state array."""

import argparse
import json
from pathlib import Path
import random
import re


PREFIX = "TOP.SimTop.logEndpoint."
REGISTER = re.compile(r"^    reg(?:reset)? (\w+) : [US]Int<(\d+)>")
DUMP = re.compile(r'(?P<prefix>grh|f54)_runtime::dump\(stream, "(?P<name>\w+)", '
                  r'(?P=prefix)_runtime::arg\((?P=prefix)_state_0\[(?P<offset>\d+)\], '
                  r'(?P<width>\d+), (?:false|true)\)\);')


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("firrtl", type=Path)
    parser.add_argument("staged_model", type=Path)
    parser.add_argument("signals", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()

    registers = {}
    with args.firrtl.open() as stream:
        for line in stream:
            if match := REGISTER.match(line):
                name, width = match.groups()
                registers[name] = int(width)
    storage = {}
    for source in sorted(args.staged_model.glob("grhsim_LogPerfEndpoint_tu*.cpp")):
        with source.open() as stream:
            for line in stream:
                if match := DUMP.search(line):
                    name, offset, width = match.group("name", "offset", "width")
                    if name in storage:
                        raise ValueError(f"duplicate staged state name {name}")
                    storage[name] = (int(offset), int(width))
    if set(storage) != set(registers):
        missing = list(set(registers) - set(storage))[:10]
        extra = list(set(storage) - set(registers))[:10]
        raise ValueError(f"staged and FIRRTL register sets differ: missing={missing} extra={extra}")
    if len({offset for offset, _ in storage.values()}) != len(storage):
        raise ValueError("duplicate staged register offset")

    signals = {}
    with args.signals.open() as stream:
        for line in stream:
            handle, width, path = line.split(maxsplit=2)
            name = path.rstrip().removeprefix(PREFIX)
            if name in signals:
                raise ValueError(f"duplicate FST path {path}")
            signals[name] = (int(handle), int(width))

    matched = []
    unmatched = []
    for name, declared_width in registers.items():
        offset, staged_width = storage[name]
        if staged_width != declared_width:
            raise ValueError(f"staged width differs for {name}")
        if name in signals and signals[name][1] == declared_width:
            matched.append((name, offset, *signals[name]))
        else:
            reason = "no_path" if name not in signals else "width_mismatch"
            width = signals.get(name, (0, 0))[1]
            unmatched.append((name, declared_width, reason, width))

    if len(matched) < 200:
        raise ValueError(f"too few FST register matches: {len(matched)}")
    sample = set(random.Random(61).sample(range(len(matched)), 200))
    args.out.mkdir(parents=True, exist_ok=True)
    with (args.out / "registers.tsv").open("w") as result:
        result.write("name\toffset\thandle\twidth\tsample\n")
        for index, (name, offset, handle, width) in enumerate(matched):
            result.write(f"{name}\t{offset}\t{handle}\t{width}\t{int(index in sample)}\n")
    with (args.out / "registers-unmatched.tsv").open("w") as result:
        result.write("name\twidth\treason\tfst_width\n")
        for name, declared_width, reason, width in unmatched:
            result.write(f"{name}\t{declared_width}\t{reason}\t{width}\n")
    with (args.out / "register-coverage.json").open("w") as result:
        json.dump({"registers": len(registers), "matched": len(matched),
                   "matched_bits": sum(width for _, _, _, width in matched),
                   "total_bits": sum(registers.values()), "unmatched": len(unmatched),
                   "matched_fraction": len(matched) / len(registers), "sampled": len(sample),
                   "sample_seed": 61, "clock_handle": signals["clock"][0],
                   "timer_handle": signals["io_timer"][0],
                   "reset_handle": signals["reset"][0]}, result, indent=2)
        result.write("\n")


if __name__ == "__main__":
    main()

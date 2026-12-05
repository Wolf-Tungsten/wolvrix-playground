"""Compare the R18 and F53 event-model frame analyses."""

import argparse
from collections import Counter
from pathlib import Path
import re

from frontier import digest
from round_clock import read
from static_count import publish


ACCESS = ("load", "store", "readwrite")
MEMORY_SHAPES = tuple(f"{base}_{access}" for base in ("stack", "chunk") for access in ACCESS)
EXTRA_SHAPES = ("parameter_spill", "prologue_epilogue")
COMPILE_TU = re.compile(r"^(\d+(?:\.\d+)?) 0 .* -c (?:[^ ]*/)?(grhsim_SimTop_tu\d+\.cpp) ")
COMPILE_TIME = re.compile(r"^\s*Elapsed \(wall clock\) time .*: ([\d:.]+)$", re.MULTILINE)


def compilation(times):
    durations = {}
    for line in (times / "compile-tus.time").read_text().splitlines():
        if match := COMPILE_TU.match(line):
            durations[match[2]] = max(float(match[1]), durations.get(match[2], 0))
    if not durations:
        raise ValueError(f"Missing model TU compile times in {times}")
    slowest = max(durations, key=durations.__getitem__)
    wall = COMPILE_TIME.search((times / "compile.time").read_text())
    if wall is None:
        raise ValueError(f"Missing compile wall time in {times}")
    seconds = sum(float(field) * 60 ** place for place, field in enumerate(reversed(wall[1].split(":"))))
    return {"wall_s": seconds, "model_tus": len(durations),
            "slowest_model_tu": {"source": slowest, "wall_s": durations[slowest]}}


def snapshot(directory, times):
    linked = read(directory / "linked.json")
    if linked["decoded_instruction_bytes"] != linked["decoded_symbol_bytes"]:
        raise ValueError(f"Incomplete linked symbol decoding in {directory}")
    counts = Counter()
    widths = Counter()
    for shape, row in linked["linked"].items():
        _, _, kind = shape.partition("|")
        counts[kind] += row["instructions"]
        widths[kind] += row["bytes"]
    return {
        "scope": {"symbols": linked["symbols"], "decoded_bytes": linked["decoded_instruction_bytes"],
                  "instructions": counts.total()},
        "frames": read(directory / "frames.json")["candidate_frames"],
        "accesses": {kind: {"instructions": counts[kind], "bytes": widths[kind]}
                     for kind in (*MEMORY_SHAPES, *EXTRA_SHAPES)},
        "compilation": compilation(times),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("r18", "r18-times", "trial", "trial-times", "static"):
        parser.add_argument(f"--{option}", type=Path, required=True)
    args = parser.parse_args()
    baseline_hash = read(args.r18 / "summary.json")["candidate_sha256"]
    trial = read(args.static)["event"]
    trial_elf = Path(read(args.trial / "linked.json")["elf"]).resolve(strict=True)
    if trial_elf != Path(trial["path"]) or digest(trial_elf) != trial["sha256"]:
        raise ValueError("Frame analysis and static count must use the same trial ELF")

    before = snapshot(args.r18, args.r18_times)
    after = snapshot(args.trial, args.trial_times)
    access_delta = {kind: {unit: after["accesses"][kind][unit] - value for unit, value in old.items()}
                    for kind, old in before["accesses"].items()}
    publish(args.trial / "report.json", {
        "scope": "F51 R18 linked attribution for supernode, batch and substep symbol ranges",
        "r18": {"sha256": baseline_hash, **before},
        "trial": {"sha256": trial["sha256"], **after},
        "delta": {
            "frames": {scope: {name: after["frames"][scope][name] - count for name, count in before_counts.items()}
                       for scope, before_counts in before["frames"].items()},
            "accesses": access_delta,
            "compile_wall_s": round(after["compilation"]["wall_s"] - before["compilation"]["wall_s"], 2),
        },
    })


if __name__ == "__main__":
    main()

"""Read the original GSIM partition trace, run log and emitter statistics."""

import argparse
import csv
import json
import re
from collections import Counter
from pathlib import Path


PARTITION_PHASES = (
    "entry",
    "mergeResetAll",
    "mergeWhenNodes",
    "mergeOut1",
    "mergeIn1",
    "mergeSublings",
    "graphInitPartition",
)


def parse_native_run(run_dir, top):
    counts = Counter()
    with (run_dir / "partition.tsv").open("rb") as trace:
        for line in trace:
            if line.startswith(b"super\t"):
                _, phase, _ = line.split(b"\t", 2)
                counts[phase.decode("ascii")] += 1
    if not set(PARTITION_PHASES).issubset(counts):
        raise ValueError(f"missing partition snapshots: {set(PARTITION_PHASES) - counts.keys()}")

    log = (run_dir / "gsim.log").read_text(encoding="utf-8")
    for tag, phase in (("replication", "Replication"), ("instGenerator", "InstsGenerator")):
        match = re.search(rf"\[{tag}\] remove \d+ superNodes \((\d+) -> (\d+)\)", log)
        if not match:
            raise ValueError(f"missing {tag} stage count")
        before, after = map(int, match.groups())
        expected = counts["graphInitPartition"] if tag == "replication" else counts["Replication"]
        if before != expected:
            raise ValueError(f"{tag} stage input count {before} differs from previous stage {expected}")
        counts[phase] = after

    # generateStmtTree changes connectivity and the member order in existing supernodes.
    counts["GenerateStmtTree"] = counts["Replication"]
    counts["cppEmitter.graph"] = counts["InstsGenerator"]
    model_dir = run_dir / "model"
    stats = json.loads((model_dir / f"{top}_supernode_stats.json").read_text(encoding="utf-8"))
    counts["cppEmitter.emitted"] = stats["supernodes"]
    reset_decl = re.compile(rb"\s*void subReset\d+\(\);\s*")
    with (model_dir / f"{top}.h").open("rb") as header:
        counts["emitted-reset-groups"] = sum(reset_decl.fullmatch(line) is not None for line in header)
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--top", required=True)
    args = parser.parse_args()
    counts = parse_native_run(args.run_dir, args.top)
    phases = (*PARTITION_PHASES, "Replication", "GenerateStmtTree", "InstsGenerator",
              "cppEmitter.graph", "cppEmitter.emitted")
    output_path = args.run_dir / "phases.tsv"
    pending_path = output_path.with_suffix(".tsv.incomplete")
    with pending_path.open("w", encoding="utf-8", newline="") as output:
        writer = csv.writer(output, delimiter="\t", lineterminator="\n")
        writer.writerow(("phase", "supernodes", "reset_groups"))
        for phase in phases:
            reset_key = "emitted-reset-groups" if phase == "cppEmitter.emitted" else "reset-groups"
            writer.writerow((phase, counts[phase], counts[reset_key] if phase != "entry" else 0))
    pending_path.replace(output_path)


if __name__ == "__main__":
    main()

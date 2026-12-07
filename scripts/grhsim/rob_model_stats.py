#!/usr/bin/env python3
"""Collect standalone ROB model shape, build timing, and ELF .text sizes."""

import argparse
import json
from pathlib import Path
import re
import subprocess


def read_json(path):
    return json.loads(path.read_text())


def wall_seconds(path):
    if not path.is_file():
        return None
    data = path.read_text()
    if not re.search(r"(?m)^\s*Exit status: 0\s*$", data):
        return None
    match = re.search(r"(?m)Elapsed \(wall clock\) time \(h:mm:ss or m:ss\): (\S+)$", data)
    if match:
        total = 0.0
        for component in match[1].split(":"):
            total = total * 60 + float(component)
        return total
    return None


def elf_text(path):
    table = subprocess.run(["size", "-A", "-d", path], text=True, check=True, stdout=subprocess.PIPE).stdout
    return sum(int(line.split()[1]) for line in table.splitlines() if line.split()[:1] == [".text"])


def model_shape(name, root):
    if name == "gsim":
        candidates = list((root / "model").glob("Rob_*Final_Stats.json"))
        if len(candidates) == 1:
            model = read_json(candidates[0])
            return {"supernodes": model["supernode_count"], "members": model["supernodes_members"]["sum"],
                    "emitted_supernodes": model["emitted_supernode_count"], "scope": "Final GSIM graph"}
    elif name == "event-staged":
        partition_path, emit_path = root / "partition/model.json", root / "model.json"
        if not partition_path.exists():
            partition_path = root / "stage2/model.json"  # Frozen F54 model layout.
        if partition_path.is_file() and emit_path.is_file():
            return {"supernodes": read_json(partition_path)["node_count"], "members": read_json(emit_path)["operations"],
                    "scope": "scheduled Compute (member operations)"}
    elif name == "event":
        log = root / "generation.log"
        if log.is_file():
            match = re.search(r"compute_nodes=(\d+) supernodes=(\d+)", log.read_text())
            if match:
                return {"supernodes": int(match[2]), "members": int(match[1]),
                        "scope": "Compute activity partition (unified nodes)"}
    return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--model", nargs=2, metavar=("NAME", "ROOT"), action="append", required=True)
    args = parser.parse_args()
    results = {}
    for name, directory in args.model:
        root = Path(directory)
        generated = not (root / ".generation-incomplete").exists()
        ready = (root / "bin/.ready").is_file()
        results[name] = {
            "shape": model_shape(name, root) if generated else None,
            "generation_s": wall_seconds(root / "generation.time") if generated else None,
            "compile_s": wall_seconds(root / "compile.time") if ready else None,
            "compile_total_s": wall_seconds(root / "compile-total.time") if ready else None,
            "link_s": wall_seconds(root / "link.time") if ready else None,
            "text_bytes": {elf.parent.name: elf_text(elf) for elf in sorted(root.glob("bin/*/rob_replay"))} if ready else {},
        }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(results, indent=2) + "\n")


if __name__ == "__main__":
    main()

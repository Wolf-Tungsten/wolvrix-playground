#!/usr/bin/env python3
"""Summarize static code sizes for the F50 inline-supernodes executable."""

import argparse
import hashlib
import json
import re
import subprocess
from collections import Counter, defaultdict
from pathlib import Path


BATCH = re.compile(r"compute_active_batch_(\d+)(?:_chunk\d+)?")
SCHEDULE = re.compile(r"(?:eval|p_(?:input|event|compute|nba|output))(?:_chunk\d+)?")
MODEL_METHOD = re.compile(r"GrhSIM_SimTop::(\w+)\(")
FUNCTION = re.compile(r"^([0-9a-f]+)\s+\w+\s+F\s+\.text\s+([0-9a-f]+)\s+(.*)$")
TEXT = re.compile(r"^\s*\[\s*\d+\]\s+\.text\s+PROGBITS\s+([0-9a-f]+)\s+([0-9a-f]+)\s+([0-9a-f]+)\s", re.M)


def capture(output, *command):
    contents = subprocess.check_output(command, text=True)
    output.write_text(contents)
    return contents


def read_text_functions(table, start, size):
    functions = defaultdict(list)
    for line in table.splitlines():
        match = FUNCTION.fullmatch(line)
        if match is None:
            continue
        address, length, name = match.groups()
        address, length = int(address, 16), int(length, 16)
        if length:
            functions[address, length].append(name)

    end = start
    for (address, length), names in sorted(functions.items()):
        if address < end or address + length > start + size:
            raise ValueError(f"overlapping or out-of-section function extent: {names}")
        end = address + length
    return functions


def batch_distribution(sizes):
    values = sorted(sizes)
    upper_bounds = (128, 256, 512, 1024, 2048, 4096, 8192, 16384, 32768, 65536, 131072)
    buckets = []
    start = 0
    for end in upper_bounds:
        buckets.append({"start": start, "end_exclusive": end,
                        "count": sum(start <= value < end for value in values)})
        start = end
    buckets.append({"start": start, "end_exclusive": None,
                    "count": sum(value >= start for value in values)})
    percentiles = {f"p{percent}": values[(len(values) * percent + 99) // 100 - 1]
                   for percent in (50, 90, 95, 99)}
    return {"min": values[0], **percentiles, "max": values[-1], "histogram": buckets}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    model = args.build / "model/manifest.json"
    binary = args.build / "emu/grhsim-compile/emu"
    manifest = json.loads(model.read_bytes())
    if not manifest["inline_supernodes"]:
        raise ValueError("expected the F50 inline-supernodes manifest")

    sections_path = args.output / "static-sections.txt"
    symbols_path = args.output / "static-symbols.txt"
    sections = capture(sections_path, "readelf", "-SW", str(binary))
    start, offset, size = (int(field, 16) for field in TEXT.search(sections).groups())
    symbols = capture(symbols_path, "objdump", "-t", "-C", "-j", ".text", str(binary))
    functions = read_text_functions(symbols, start, size)
    linked_by_batch = defaultdict(dict)
    schedule = Counter()
    other = 0
    for (_, length), names in functions.items():
        methods = {match[1] for name in names if (match := MODEL_METHOD.match(name))}
        if len(methods) > 1:
            raise ValueError(f"ambiguous aliases for a model method: {names}")
        method = next(iter(methods), "")
        batch = BATCH.fullmatch(method)
        if batch:
            linked_by_batch[int(batch[1])][method] = length
        elif SCHEDULE.fullmatch(method):
            schedule[method.split("_chunk", 1)[0]] += length
        else:
            other += length

    emitted_by_batch = defaultdict(dict)
    for function in manifest["functions"]:
        name = function["name"]
        if match := BATCH.fullmatch(name):
            emitted_by_batch[int(match[1])][name] = function["lines"]
    kind_by_batch = defaultdict(Counter)
    for compute in manifest["compute_functions"]:
        batch = BATCH.fullmatch(compute["function"])
        if batch is None or compute["function"] not in emitted_by_batch[int(batch[1])]:
            raise ValueError(f"unrecognized batch for ordinal {compute['ordinal']}")
        kind_by_batch[int(batch[1])][compute["kind"]] += 1
    if set(emitted_by_batch) != set(kind_by_batch) or set(emitted_by_batch) != set(linked_by_batch):
        raise ValueError("batch identities disagree between emitted sources and linked binary")

    batches = []
    mixed = 0
    bytes_by_kind_set = Counter()
    count_by_kind_set = Counter()
    for batch_id, emitted in sorted(emitted_by_batch.items()):
        linked = linked_by_batch[batch_id]
        if emitted.keys() != linked.keys():
            raise ValueError(f"batch {batch_id} has different emitted and linked function sets")
        batch_bytes = sum(linked.values())
        kinds = kind_by_batch[batch_id]
        kind_set = "+".join(sorted(kinds))
        batches.append({"batch": batch_id, "bytes": batch_bytes, "supernodes": dict(kinds),
                        "symbol_bytes": linked})
        count_by_kind_set[kind_set] += 1
        bytes_by_kind_set[kind_set] += batch_bytes
        mixed += batch_bytes

    unowned = size - mixed - other - sum(schedule.values())
    if unowned != size - sum(length for _, length in functions):
        raise ValueError("section accounting mismatch")
    with binary.open("rb") as handle:
        handle.seek(offset)
        text_sha256 = hashlib.sha256(handle.read(size)).hexdigest()
    summary = {
        "binary": str(binary), "manifest": str(model),
        "evidence": {"sections": str(sections_path), "symbols": str(symbols_path)},
        "text": {
            "bytes": size, "sha256": text_sha256,
            "schedule_standalone_bytes": sum(schedule.values()),
            "schedule_standalone_bytes_by_phase": dict(schedule),
            "compute_batch_mixed_bytes": mixed, "other_function_bytes": other,
            "outside_nonzero_function_symbols_bytes": unowned,
            "standalone_supernode_body_bytes": None,
            "limitations": [
                "The .text section is partitioned by nonzero function-symbol extents after aliases are deduplicated.",
                "Inlined batch extents contain scheduling, supernode bodies and publication. The default ELF has no instruction-to-source mapping to split those bytes by role.",
                "The other-function category includes NBA-block body, initialization, snapshot helpers, harness and linked libraries.",
            ],
        },
        "batches": {
            "count": len(batches), "linked_symbols": sum(len(item["symbol_bytes"]) for item in batches),
            "definition": "One top-level compute_active_batch_N plus all its _chunkM functions, excluding inter-symbol padding",
            "bytes_distribution": batch_distribution(item["bytes"] for item in batches),
            "count_by_supernode_kind_set": dict(count_by_kind_set),
            "bytes_by_supernode_kind_set": dict(bytes_by_kind_set),
            "per_batch": batches,
        },
    }
    (args.output / "static.json").write_text(json.dumps(summary, indent=2) + "\n")


if __name__ == "__main__":
    main()

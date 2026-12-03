#!/usr/bin/env python3
"""Map F50 Compute text bytes to source ranges through a matching DWARF build."""

import argparse
import hashlib
import json
import re
import subprocess
from bisect import bisect_right
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from measure_static import BATCH, MODEL_METHOD, TEXT, read_text_functions


SOURCE_FUNCTION = re.compile(rb"void GrhSIM_SimTop::(compute_active_batch_\d+(?:_chunk\d+)?)\(")
NODE_GUARD = re.compile(rb"if \((?:(?:(?:chunkFrame|localFrame)\.)?compute_active_flags_(\d+)|compute_partition_pending_bits\[(\d+)\]) & UINT8_C\((\d+)\)\) \{")
CHUNK_CALL = re.compile(rb"(compute_active_batch_\d+_chunk\d+)\(chunkFrame\);")
DISPATCH = re.compile(rb"(?:if \((?:compute_partition_pending_bits\[|event_gate_open_\[|compute_pending_word\()|[^{};]*= std::exchange\(compute_partition_pending_bits\[|compute_partition_pending_bits\[\d+\] &=)")


@dataclass
class SourceFunction:
    name: str
    start: int
    end: int = 0
    node_starts: list = field(default_factory=list)
    node_ends: list = field(default_factory=list)
    node_ordinals: list = field(default_factory=list)
    dispatch_lines: set = field(default_factory=set)
    calls: dict = field(default_factory=dict)


def scan_source(path, nodes):
    functions = []
    current, ordinal = None, None
    with path.open("rb") as stream:
        for number, raw in enumerate(stream, 1):
            if current is None:
                if match := SOURCE_FUNCTION.match(raw):
                    current = SourceFunction(match[1].decode(), number)
                continue
            if raw.startswith(b"}"):
                if ordinal is not None:
                    raise ValueError(f"unclosed supernode at {path}:{number}")
                current.end = number
                functions.append(current)
                current = None
                continue

            code = raw.strip()
            if ordinal is not None and code == b"}" and raw.startswith(indent + b"}"):
                current.node_ends.append(number)
                ordinal = None
            if match := NODE_GUARD.fullmatch(code):
                if ordinal is not None:
                    raise ValueError(f"nested supernode guards at {path}:{number}")
                local_byte, pending_byte, mask = match.groups()
                ordinal = int(local_byte or pending_byte) * 8 + int(mask).bit_length() - 1
                batch = BATCH.fullmatch(current.name)[1]
                if nodes[ordinal]["function"] != f"compute_active_batch_{batch}":
                    raise ValueError(f"source and manifest disagree at {path}:{number}")
                indent = raw[:len(raw) - len(raw.lstrip())]
                current.node_starts.append(number + 1)
                current.node_ordinals.append(ordinal)
                current.dispatch_lines.add(number)
            elif match := CHUNK_CALL.fullmatch(code):
                current.calls[match[1].decode()] = ordinal
                current.dispatch_lines.add(number)
            elif DISPATCH.match(code):
                current.dispatch_lines.add(number)
    if current is not None:
        raise ValueError(f"unterminated function in {path}")
    return [item.start for item in functions], functions


def source_index(model, manifest):
    nodes = {row["ordinal"]: row for row in manifest["compute_functions"]}
    files = {name: scan_source(model / name, nodes) for name in manifest["sources"]}
    functions = {item.name: item for _, entries in files.values() for item in entries}
    seen_nodes = Counter(ordinal for item in functions.values() for ordinal in item.node_ordinals)
    if seen_nodes != dict.fromkeys(nodes, 1):
        raise ValueError("each supernode must have one recognized activity guard")

    inherited = {}

    def inherit(item, ordinal):
        inherited[item.name] = ordinal
        for callee, owner in item.calls.items():
            if callee in inherited:
                raise ValueError(f"multiple source call sites for {callee}")
            inherit(functions[callee], ordinal if owner is None else owner)

    for item in functions.values():
        if "_chunk" not in item.name:
            inherit(item, None)
    if inherited.keys() != functions.keys():
        raise ValueError("Compute chunk graph has unresolved functions")
    return files, nodes, inherited


def source_role(filename, line, name, files, nodes, inherited):
    positions, functions = files.get(filename, ((), ()))
    index = bisect_right(positions, line) - 1
    if index < 0:
        return "unresolved"
    function = functions[index]
    if function.name != name or line > function.end:
        return "unresolved"
    if line in function.dispatch_lines:
        return "dispatch"
    node_index = bisect_right(function.node_starts, line) - 1
    ordinal = inherited[name]
    if node_index >= 0 and line < function.node_ends[node_index]:
        ordinal = function.node_ordinals[node_index]
    return "unresolved" if ordinal is None else nodes[ordinal]["kind"]


def line_ranges(binary):
    command = ["readelf", "--debug-dump=decodedline", "--wide", str(binary)]
    with subprocess.Popen(command, stdout=subprocess.PIPE, text=True, encoding="utf-8", errors="replace") as process:
        previous = None
        for raw in process.stdout:
            if raw.startswith("CU:"):
                previous = None
            fields = raw.split(None, 3)
            if len(fields) < 3 or not (fields[1].isdigit() or fields[1] == "-"):
                continue
            try:
                address = int(fields[2], 16)
            except ValueError:
                continue
            if previous and previous[0] < address:
                start, filename, line = previous
                yield start, address, filename, line
            previous = None if fields[1] == "-" else (address, Path(fields[0]).name, int(fields[1]))
        if process.wait():
            raise ValueError("readelf failed to decode line table")


def text_identity(binary):
    sections = subprocess.check_output(["readelf", "-SW", str(binary)], text=True)
    start, offset, size = (int(field, 16) for field in TEXT.search(sections).groups())
    with binary.open("rb") as stream:
        stream.seek(offset)
        data = stream.read(size)
    return start, size, hashlib.sha256(data).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, required=True)
    parser.add_argument("--line-build", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    static = json.loads((args.output / "static.json").read_bytes())
    original = args.build / "emu/grhsim-compile/emu"
    line_binary = args.line_build / "emu/grhsim-compile/emu"
    original_start, size, original_hash = text_identity(original)
    line_start, line_size, line_hash = text_identity(line_binary)
    result = {
        "binary": str(original),
        "line_table_binary": str(line_binary),
        "text_bytes": size,
        "line_table_text_bytes": line_size,
        "text_sha256": original_hash,
        "line_table_text_sha256": line_hash,
    }
    target = args.output / "static-lines.json"
    if (size, original_hash) != (line_size, line_hash):
        result["reason"] = "Line-table rebuild does not match the F50 default .text"
        target.write_text(json.dumps(result, indent=2) + "\n")
        return
    if (size, original_hash) != (static["text"]["bytes"], static["text"]["sha256"]):
        raise ValueError("static symbol evidence belongs to a different .text")

    model = args.build / "model"
    manifest = json.loads((model / "manifest.json").read_bytes())
    files, nodes, inherited = source_index(model, manifest)
    symbols = (args.output / "static-symbols.txt").read_text()
    functions = read_text_functions(symbols, original_start, size)
    extents = []
    shift = line_start - original_start
    for (start, length), names in functions.items():
        for name in names:
            method = MODEL_METHOD.match(name)
            if method and BATCH.fullmatch(method[1]):
                extents.append((start + shift, start + shift + length, method[1]))
                break
    extents.sort()
    addresses = [start for start, _, _ in extents]
    accounted = Counter()
    coverage = {}
    for start, end, filename, line in line_ranges(line_binary):
        index = max(0, bisect_right(addresses, start) - 1)
        while index < len(extents) and extents[index][0] < end:
            begin, finish, name = extents[index]
            left, right = max(start, begin), min(end, finish)
            if left < right:
                if coverage.get(name, begin) > left:
                    raise ValueError(f"overlapping line-table intervals for {name}")
                coverage[name] = right
                role = source_role(filename, line, name, files, nodes, inherited)
                accounted[role] += right - left
            index += 1
    batch_bytes = sum(end - start for start, end, _ in extents)
    if batch_bytes != static["text"]["compute_batch_mixed_bytes"]:
        raise ValueError("Compute batch function extents shifted incorrectly")
    accounted["no_line_range"] = batch_bytes - accounted.total()
    if accounted["no_line_range"] < 0:
        raise ValueError("Compute line attribution exceeded the batch footprint")
    result.update({
        "model_manifest": str(model / "manifest.json"),
        "linked_compute_batch_bytes": batch_bytes,
        "batch_bytes_by_source_role": dict(accounted),
        "limitations": [
            "Positive-width DWARF line ranges are clipped to linked batch function extents.",
            "Bytes are attributed by the generated source location reported by the compiler. "
            "Optimization can fold work from multiple source roles into the same machine instruction.",
            "Explicit batch calls, event gates and activity scans are dispatch. "
            "Code mapped inside a supernode's active branch or its source chunk inherits that node's kind. "
            "The body count includes that node's state change detection and publication.",
            "Header locations, unclassified statements and absent line ranges remain unresolved.",
        ],
    })
    target.write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()

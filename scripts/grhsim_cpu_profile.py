#!/usr/bin/env python3
"""Summarize flat PCs from a 64-bit little-endian gperftools CPU profile."""

import argparse
from bisect import bisect_right
from collections import Counter
import json
from pathlib import Path
import re
import struct
import subprocess


def read_profile(data, keep_stacks=False):
    if len(data) < 40:
        raise ValueError("truncated profile header")
    count, depth, version, period, padding = struct.unpack_from("<5Q", data)
    if (count, depth, version, padding) != (0, 3, 0, 0) or period == 0:
        raise ValueError("expected 64-bit little-endian gperftools v0 profile")
    pos, records = 40, []
    while True:
        if pos + 16 > len(data):
            raise ValueError("missing profile terminator")
        count, depth = struct.unpack_from("<2Q", data, pos)
        pos += 16
        if depth < 1 or depth > 1024 or pos + depth * 8 > len(data):
            raise ValueError("invalid stack depth or truncated record")
        pcs = struct.unpack_from(f"<{depth}Q", data, pos)
        pos += depth * 8
        if count == 0 and pcs == (0,):
            break
        if count == 0 or pcs[0] == 0:
            raise ValueError("empty sample record")
        records.append((count, pcs if keep_stacks else pcs[0]))
    maps = []
    for line in data[pos:].decode("utf-8").splitlines():
        if not line.strip():
            continue
        match = re.fullmatch(
            r"([0-9a-f]+)-([0-9a-f]+)\s+(\S+)\s+([0-9a-f]+)\s+\S+\s+\d+\s*(.*)", line
        )
        if not match:
            raise ValueError(f"invalid mapping: {line}")
        start, end, flags, offset, name = match.groups()
        maps.append((int(start, 16), int(end, 16), flags, int(offset, 16), name))
    if not records or not maps:
        raise ValueError("profile lacks samples or mappings")
    return period, records, maps


def symbols(binary):
    # Only executable LOAD segments must match code offsets. A data segment
    # can have a different virtual/file offset without affecting sampled PCs.
    segments = subprocess.check_output(["readelf", "-lW", str(binary)], text=True)
    loads = re.findall(r"^\s*LOAD\s+(0x[0-9a-f]+)\s+(0x[0-9a-f]+)\s+0x[0-9a-f]+\s+0x[0-9a-f]+\s+0x[0-9a-f]+\s+[^\n]*E[^\n]*$", segments, re.M)
    if not loads or any(int(offset, 16) != int(addr, 16) for offset, addr in loads):
        raise ValueError("unsupported ELF LOAD virtual/file offset relationship")
    output = subprocess.check_output(["nm", "-n", "-S", "-C", "--defined-only", str(binary)], text=True)
    result = {}
    for line in output.splitlines():
        match = re.fullmatch(r"([0-9a-f]+)\s+([0-9a-f]+)\s+[TtWw]\s+(.+)", line)
        if match:
            start, size, name = match.groups()
            if int(size, 16):
                result.setdefault(int(start, 16), (int(size, 16), name))
    if not result:
        raise ValueError("no native function symbols")
    return result


def phase_category(name):
    if "::" not in name:
        return "main_other"
    method = name.split("::", 1)[1]
    for prefix, category in ((r"sn_\d+", "compute_supernode"),
                             (r"compute_active_batch_\d+", "compute_schedule"),
                             (r"nba_block_\d+", "nba_block"),
                             (r"commit_block_\d+", "commit_block"),
                             (r"output_task_\d+", "output")):
        if re.match(rf"{prefix}(?:_chunk\d+)?\(", method):
            return category
    for method_name, category in (("p_input", "input"), ("p_event", "event"),
                                  ("p_compute", "compute_schedule"), ("p_commit", "commit_schedule"),
                                  ("p_nba", "nba_schedule"),
                                  ("p_output", "output"),
                                  ("eval", "evaluator"), ("init", "initialization"),
                                  ("dump_waveform", "waveform"), ("ensure_waveform_open", "waveform"),
                                  ("dump_runtime_profile", "profile")):
        if re.match(rf"{method_name}(?:_chunk\d+)?\(", method):
            return category
    return "main_other"


def validate_model(model):
    manifest = model / "manifest.json" if model.is_dir() else model.parent / "manifest.json"
    info = json.loads(manifest.read_bytes())
    functions = info.get("functions")
    names = {item.get("name") for item in functions if isinstance(item, dict)} if isinstance(functions, list) else set()
    if (info.get("emitter") != "grhsim-cpu-st-cpp" or not isinstance(functions, list)
            or not isinstance(info.get("compute_functions"), list)
            or not {"p_input", "p_event", "p_compute", "p_output"} <= names
            or not names.intersection({"p_nba", "p_commit"})):
        raise ValueError("incomplete five-phase CPU emitter manifest")


def summarize(profile, binary, model, expected_samples, top, output_json=None):
    period, records, maps = read_profile(profile.read_bytes())
    total = sum(count for count, _ in records)
    if total != expected_samples:
        raise ValueError(f"sample total {total} != profiler diagnostic {expected_samples}")
    native = symbols(binary)
    starts = sorted(native)
    validate_model(model)
    functions, categories, pcs_by_symbol = Counter(), Counter(), {}
    main_maps = [m for m in maps if "x" in m[2] and m[4] and Path(m[4]).resolve() == binary.resolve()]
    if not main_maps or len({m[0] - m[3] for m in main_maps}) != 1:
        raise ValueError("missing or inconsistent executable mapping")
    base = main_maps[0][0] - main_maps[0][3]
    for count, pc in records:
        mapping = next((m for m in maps if m[0] <= pc < m[1]), None)
        name, category = "[unmapped]", "unmapped"
        if mapping in main_maps:
            address = pc - base
            index = bisect_right(starts, address) - 1
            name, category = "[main unresolved]", "main_unresolved"
            if index >= 0:
                start = starts[index]
                size, symbol = native[start]
                if address < start + size:
                    name, category = symbol, phase_category(symbol)
                    pcs_by_symbol.setdefault(name, Counter())[address - start] += count
        elif mapping:
            name = "[external] " + (mapping[4] or "anonymous")
            category = "external"
        functions[name] += count
        categories[category] += count
    if sum(functions.values()) != total or sum(categories.values()) != total:
        raise ValueError("sample accounting mismatch")
    print(f"samples={total} records={len(records)} period_us={period} nominal_cpu_s={total * period / 1e6:.6f}")
    print("backend=five_phase")
    print("category samples percent")
    for name, count in categories.most_common():
        print(f"{name} {count} {count / total * 100:.6f}")
    print("function samples percent")
    for name, count in functions.most_common(top):
        print(f"{count} {count / total * 100:.6f} {name}")
        offsets = pcs_by_symbol.get(name, Counter()).most_common(5)
        if offsets:
            print("  top_offsets " + " ".join(f"+0x{offset:x}:{n}" for offset, n in offsets))
    owners = Counter()
    for name, count in functions.items():
        owners[re.sub(r"_chunk\d+(?=\()", "", name).split("(", 1)[0]] += count
    print("owner samples percent")
    for name, count in owners.most_common(top):
        print(f"{count} {count / total * 100:.6f} {name}")
    if output_json is not None:
        output_json.write_text(json.dumps({"samples": total, "period_us": period,
            "categories": dict(categories), "owners": dict(owners.most_common()),
            "functions": dict(functions.most_common()),
            "offsets": {name: dict(counts) for name, counts in pcs_by_symbol.items()}}, indent=2) + "\n")
    print("PASS: profile terminator, mappings, ELF layout, five-phase symbols, symbol bounds, sample totals")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", type=Path, required=True)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--expected-samples", type=int, required=True)
    parser.add_argument("--top", type=int, default=25)
    parser.add_argument("--output-json", type=Path)
    args = parser.parse_args()
    summarize(args.profile, args.binary, args.model, args.expected_samples, args.top, args.output_json)

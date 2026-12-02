"""Frozen execution weights and frontier symbol sizes for F48 isomorphism."""

import csv
import json
from pathlib import Path
import re
import subprocess


def load_activity(activity_dir):
    """Return model steps and per-ordinal fires, checking the common first pass."""
    activity_dir = Path(activity_dir)
    with (activity_dir / "summary.json").open() as stream:
        summary = json.load(stream)
    steps = summary["model_steps"]
    executions = {}
    with (activity_dir / "grh-executions.tsv").open() as stream:
        for row in csv.DictReader(stream, delimiter="\t"):
            ordinal = int(row["ordinal"])
            fires = int(row["candidate_fires"])
            if ordinal in executions or not 1 <= fires <= steps:
                raise ValueError(f"Invalid frozen activity row for ordinal {ordinal}")
            executions[ordinal] = fires
    if set(executions) != set(range(len(executions))):
        raise ValueError("Frozen Compute ordinals are not dense from zero")
    if sum(executions.values()) != summary["candidate_executions"]:
        raise ValueError("Frozen activity sum disagrees with the capture summary")

    # Recover the one known intersection. The first pending-byte histogram
    # covers every Compute ordinal, because even the final byte is full.
    with (activity_dir / "compute.tsv").open() as stream:
        rows = csv.DictReader(stream, delimiter="\t")
        first = next(rows)
        pass_count = 1 + sum(1 for _ in rows)
    if (int(first["compute_pass"]) != 1
            or 8 * int(first["set_bits_8"]) != len(executions)
            or int(first["nonzero_bytes"]) != int(first["set_bits_8"])
            or pass_count != steps):
        raise ValueError("The frozen dispatch histogram does not verify a full first pass")
    return steps, executions


def load_symbols(binary):
    """Collect sized Compute entries and chunk helpers from the linked ELF."""
    sections = subprocess.check_output(["objdump", "-h", str(binary)], text=True)
    section = re.search(r"^\s*\d+\s+\.text\s+([a-f0-9]+)\s+([a-f0-9]+)\s", sections, re.M)
    if section is None:
        raise ValueError(f"No .text section in {binary}")
    text_size, text_start = (int(value, 16) for value in section.groups())

    output = subprocess.check_output(["nm", "-S", "-C", "--defined-only", str(binary)], text=True)
    symbol = re.compile(
        r"^([a-f0-9]+)\s+([a-f0-9]+)\s+[tTwW]\s+"
        r"GrhSIM_[\w]+::sn_(\d+)(_chunk\d+)?\(.*\)$"
    )
    entry = {}
    chunks = {}
    intervals = []
    for line in output.splitlines():
        match = symbol.fullmatch(line)
        if not match:
            if re.search(r"\s[tTwW]\s+GrhSIM_[\w]+::sn_\d+", line):
                raise ValueError(f"Unhandled Compute text symbol: {line}")
            continue
        address, size = (int(value, 16) for value in match.group(1, 2))
        if not text_start <= address < address + size <= text_start + text_size:
            raise ValueError(f"Compute symbol outside .text: {line}")
        ordinal = int(match.group(3))
        intervals.append((address, address + size))
        if match.group(4):
            chunks.setdefault(ordinal, []).append(size)
        else:
            if ordinal in entry:
                raise ValueError(f"Several Compute entry symbols for ordinal {ordinal}")
            entry[ordinal] = size
    if not entry or chunks.keys() - entry.keys():
        raise ValueError(f"Incomplete Compute symbols in {binary}")
    last_end = text_start
    for start, end in sorted(intervals):
        if start < last_end:
            raise ValueError(f"Overlapping Compute text symbols in {binary}")
        last_end = end
    return {
        "elf_text_bytes": text_size,
        "entry_bytes": entry,
        "chunk_bytes": chunks,
    }


def class_steps(members, executions, steps):
    fires = [executions[ordinal] for ordinal in members]
    # Everyone fires on pass one. Later active steps could nest or be disjoint.
    return max(fires), 1 + min(steps - 1, sum(fires) - len(fires))


def measure_code_bytes(symbols, executions, steps, classes, statements):
    """Measure baseline bytes and bounds for replacing groups with one body.

    `classes` maps each strictness level to disjoint groups of ordinals.
    Singleton groups may be omitted. `statements` maps ordinals to counts.
    """
    entry = symbols["entry_bytes"]
    chunks = symbols["chunk_bytes"]
    if entry.keys() - executions.keys():
        raise ValueError("Frontier Compute symbols include ordinals outside the frozen partition")
    sizes = {ordinal: size + sum(chunks.get(ordinal, ())) for ordinal, size in entry.items()}
    baseline_text = sum(sizes.values())
    baseline_weighted = sum(size * executions[ordinal] for ordinal, size in sizes.items())
    report = {
        "elf_text_bytes": symbols["elf_text_bytes"],
        "compute_text_bytes": baseline_text,
        "entry_text_bytes": sum(entry.values()),
        "chunk_text_bytes": baseline_text - sum(entry.values()),
        "entry_symbols": len(entry),
        "chunk_symbols": sum(map(len, chunks.values())),
        "chunked_ordinals": len(chunks),
        "ordinals_without_symbol": sorted(executions.keys() - entry.keys()),
        "model_steps": steps,
        "baseline_byte_fires": baseline_weighted,
        "baseline_bytes_per_step": baseline_weighted / steps,
        "minimum_class_size": 4,
        "minimum_statements": 8,
        "representative_size": "Current linked size of the lowest-ordinal member with a symbol, including its chunks.",
        "sharing": {},
    }
    for level, groups in classes.items():
        kept_text = baseline_text
        kept_text_min = baseline_text
        kept_text_max = baseline_text
        weighted_lower = baseline_weighted
        weighted_upper = baseline_weighted
        named_weighted_lower = baseline_weighted
        named_weighted_upper = baseline_weighted
        eligible_classes = 0
        measured_classes = 0
        exact_step_classes = 0
        missing_symbols = 0
        seen = set()
        for group in groups:
            members = sorted(group)
            if len(members) < 4 or min(statements[ordinal] for ordinal in members) < 8:
                continue
            if len(set(members)) != len(members) or seen.intersection(members):
                raise ValueError(f"Overlapping Compute shape classes at level {level}")
            seen.update(members)
            eligible_classes += 1
            named = [ordinal for ordinal in members if ordinal in sizes]
            missing_symbols += len(members) - len(named)
            if not named:
                continue
            measured_classes += 1
            group_sizes = [sizes[ordinal] for ordinal in named]
            representative_size = group_sizes[0]
            removed = sum(group_sizes)
            kept_text += representative_size - removed
            kept_text_min += min(group_sizes) - removed
            kept_text_max += max(group_sizes) - removed

            weighted_removed = sum(sizes[ordinal] * executions[ordinal] for ordinal in named)
            lower, upper = class_steps(members, executions, steps)
            named_lower, named_upper = class_steps(named, executions, steps)
            exact_step_classes += lower == upper
            weighted_lower += representative_size * lower - weighted_removed
            weighted_upper += representative_size * upper - weighted_removed
            named_weighted_lower += representative_size * named_lower - weighted_removed
            named_weighted_upper += representative_size * named_upper - weighted_removed
        report["sharing"][level] = {
            "eligible_classes": eligible_classes,
            "eligible_ordinals": len(seen),
            "measured_classes": measured_classes,
            "exact_step_classes": exact_step_classes,
            "eligible_ordinals_without_symbol": missing_symbols,
            "compute_text_bytes": kept_text,
            "compute_text_bytes_min_representative": kept_text_min,
            "compute_text_bytes_max_representative": kept_text_max,
            "byte_fires_lower_bound": weighted_lower,
            "byte_fires_upper_bound": weighted_upper,
            "bytes_per_step_lower_bound": weighted_lower / steps,
            "bytes_per_step_upper_bound": weighted_upper / steps,
            "named_scope_bytes_per_step_lower_bound": named_weighted_lower / steps,
            "named_scope_bytes_per_step_upper_bound": named_weighted_upper / steps,
        }
    return report

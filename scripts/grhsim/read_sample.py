#!/usr/bin/env python3
"""Summarize event-staged GRHSIM window recordings."""

import argparse
from collections import Counter
import csv
from dataclasses import dataclass, field
from itertools import combinations
import json
import math
from pathlib import Path
import struct
import sys


CLASSES = ("register", "memory", "input", "external")
OBJECT_COLUMNS = ("id", "class", "bits", "leaf_bits", "key", "name", "reason")
MAGIC = b"GrhSmp01"
WINDOW = struct.Struct("<QQI")
EVAL = struct.Struct("<QI")
OBJECT = struct.Struct("<I")
EVENT = struct.Struct("<IB")
EVALUATED, VALUE, CHANGED, FIRST = 1, 2, 4, 8


@dataclass(frozen=True)
class SampleObject:
    index: int
    kind: str
    bits: int
    leaf_bits: int
    key: str
    name: str
    reason: str

    @property
    def payload_bytes(self):
        return (self.bits // self.leaf_bits) * ((self.leaf_bits + 7) // 8) if self.bits else 0


@dataclass
class Window:
    start: int
    requested_cycles: int
    stride: int
    cycles: int = 0
    evals: int = 0
    terminal_evals: int = 0
    bytes: int = 0
    evaluated: Counter = field(default_factory=Counter)
    changed: Counter = field(default_factory=Counter)
    evaluated_cycles: Counter = field(default_factory=Counter)
    changed_cycles: Counter = field(default_factory=Counter)
    snapshots: set = field(default_factory=set)
    observed: set = field(default_factory=set)
    record_bytes: Counter = field(default_factory=Counter)
    snapshot_bytes: Counter = field(default_factory=Counter)

    @property
    def complete(self):
        return not self.terminal_evals and self.evals == self.requested_cycles * self.stride


def read_objects(path):
    objects = []
    keys = set()
    with path.open(encoding="utf-8", newline="") as source:
        rows = csv.DictReader(source, delimiter="\t", quoting=csv.QUOTE_NONE)
        if rows.fieldnames != list(OBJECT_COLUMNS):
            raise ValueError(f"{path}: unexpected object table header")
        for row in rows:
            if None in row or any(value is None for value in row.values()):
                raise ValueError(f"{path}:{rows.line_num}: wrong number of object table columns")
            index, bits, leaf_bits = (int(row[key]) for key in ("id", "bits", "leaf_bits"))
            kind, key, reason = (row[key] for key in ("class", "key", "reason"))
            if index != len(objects) or kind not in CLASSES or not key or key in keys:
                raise ValueError(f"{path}:{rows.line_num}: invalid object index, class, or key")
            if bits < 0 or leaf_bits < 0 or (bits and (not leaf_bits or bits % leaf_bits)):
                raise ValueError(f"{path}:{rows.line_num}: invalid logical widths")
            keys.add(key)
            objects.append(SampleObject(index, kind, bits, leaf_bits, key, row["name"], reason))
    return objects


def read_exact(source, size):
    data = source.read(size)
    if len(data) != size:
        raise ValueError(f"truncated record at offset {source.tell() - len(data)}")
    return data


def count_event(counter, cycle_counter, seen, index):
    counter[index] += 1
    if index not in seen:
        seen.add(index)
        cycle_counter[index] += 1


def read_windows(source, objects):
    if read_exact(source, len(MAGIC)) != MAGIC:
        raise ValueError("bad GRHSIM sample trace magic")
    windows = []
    window = None
    eval_open = False
    evaluated_in_cycle, changed_in_cycle = set(), set()
    payload_sizes = [obj.payload_bytes for obj in objects]
    while tag := source.read(1):
        offset = source.tell() - 1
        if window and window.terminal_evals:
            raise ValueError(f"record after a terminal eval at offset {offset}")
        if tag == b"W":
            start, requested_cycles, stride = WINDOW.unpack(read_exact(source, WINDOW.size))
            if eval_open or not requested_cycles or not stride:
                raise ValueError(f"invalid window header at offset {offset}")
            if window:
                if not window.complete or start < window.start + window.requested_cycles:
                    raise ValueError(f"incomplete or overlapping window at offset {offset}")
                window.bytes = offset - window.bytes
            window = Window(start, requested_cycles, stride, bytes=offset)
            windows.append(window)
            continue
        if window is None:
            raise ValueError(f"record outside a window at offset {offset}")
        if tag == b"E":
            cycle, phase = EVAL.unpack(read_exact(source, EVAL.size))
            cycle_index, ordinal = divmod(window.evals, window.stride)
            if eval_open or window.complete or (cycle, phase) != (window.start + cycle_index, ordinal):
                raise ValueError(f"unexpected cycle or eval ordinal at offset {offset}")
            eval_open = True
            if not phase:
                evaluated_in_cycle.clear()
                changed_in_cycle.clear()
                window.cycles += 1
            continue
        if not eval_open:
            raise ValueError(f"record outside an eval at offset {offset}")
        if tag in (b"X", b"T"):
            eval_open = False
            window.evals += 1
            window.terminal_evals += tag == b"T"
            continue
        if tag == b"B":
            index, = OBJECT.unpack(read_exact(source, OBJECT.size))
            flags = EVALUATED
            record_bytes = 1 + OBJECT.size
        elif tag in (b"V", b"S"):
            index, flags = EVENT.unpack(read_exact(source, EVENT.size))
            record_bytes = 1 + EVENT.size
        else:
            raise ValueError(f"unknown record {tag!r} at offset {offset}")
        if index >= len(objects) or objects[index].reason:
            raise ValueError(f"invalid sampled object {index} at offset {offset}")
        if not flags or flags & ~(EVALUATED | VALUE | CHANGED | FIRST):
            raise ValueError(f"invalid flags {flags:#x} at offset {offset}")
        if tag == b"S" and (not flags & EVALUATED or bool(flags & VALUE) != bool(payload_sizes[index])):
            raise ValueError(f"invalid external source record at offset {offset}")
        if flags & (FIRST | CHANGED) and not flags & VALUE:
            raise ValueError(f"missing value at offset {offset}")
        if flags & FIRST and (index in window.snapshots or flags & CHANGED):
            raise ValueError(f"invalid snapshot for object {index} at offset {offset}")
        if flags & VALUE:
            size = payload_sizes[index]
            if not size or (index not in window.snapshots and not flags & FIRST):
                raise ValueError(f"unexpected payload for object {index} at offset {offset}")
            read_exact(source, size)
            record_bytes += size
            window.snapshots.add(index)
        kind = objects[index].kind
        window.record_bytes[kind] += record_bytes
        if flags & FIRST:
            window.snapshot_bytes[kind] += record_bytes
        if flags & VALUE or (tag == b"S" and not payload_sizes[index]):
            window.observed.add(index)
        if flags & EVALUATED:
            count_event(window.evaluated, window.evaluated_cycles, evaluated_in_cycle, index)
        if flags & CHANGED:
            count_event(window.changed, window.changed_cycles, changed_in_cycle, index)
    if eval_open or (window and not window.evals):
        raise ValueError("sample trace ends inside an eval or before the first eval of a window")
    if window:
        window.bytes = source.tell() - window.bytes
    return windows, source.tell()


def add_count(counts, obj):
    counts["objects"] += 1
    counts["bits"] += obj.bits


def coverage(objects, observed, has_windows):
    result = {kind: {"total": Counter(), "recordable": Counter(), "observed": Counter(), "unrecorded": {}}
              for kind in CLASSES}
    for obj in objects:
        counts = result[obj.kind]
        add_count(counts["total"], obj)
        reason = obj.reason
        if not reason:
            add_count(counts["recordable"], obj)
            if obj.index in observed:
                add_count(counts["observed"], obj)
            elif not has_windows:
                reason = "no_sampled_windows"
            elif obj.kind == "external" and not obj.bits:
                reason = "not_executed_in_windows"
            else:
                reason = "missing_value_in_windows"
        if reason:
            add_count(counts["unrecorded"].setdefault(reason, Counter()), obj)
    for counts in result.values():
        for field_name in ("total", "recordable", "observed"):
            counts[field_name].setdefault("objects", 0)
            counts[field_name].setdefault("bits", 0)
    return result


def correlation(left, right):
    """Pearson correlation, undefined when either vector is constant."""
    if len(left) < 2:
        return None
    x_mean, y_mean = math.fsum(left) / len(left), math.fsum(right) / len(right)
    differences = [(x - x_mean, y - y_mean) for x, y in zip(left, right)]
    covariance = math.fsum(x * y for x, y in differences)
    variance_product = math.fsum(x * x for x, _ in differences) * math.fsum(y * y for _, y in differences)
    if not variance_product:
        return None
    return max(-1.0, min(1.0, covariance / math.sqrt(variance_product)))


def summarize(objects, windows, file_bytes):
    # Action-only records represent evaluations and have no value to change.
    values = [obj.index for obj in objects if obj.bits and not obj.reason]
    observed = set()
    results = []
    vectors = []
    for window in windows:
        evaluated = window.evaluated_cycles.total()
        changed = window.changed_cycles.total()
        denominator = len(values) * window.cycles
        observed.update(window.observed)
        results.append({
            "start": window.start,
            "cycles": window.cycles,
            "requested_cycles": window.requested_cycles,
            "evals": window.evals,
            "terminal_evals": window.terminal_evals,
            "completed_cycles": (window.evals - window.terminal_evals) // window.stride,
            "evals_per_cycle": window.stride,
            "complete": window.complete,
            "observed_objects": len(window.observed),
            "snapshot_objects": len(window.snapshots),
            "recordable_value_objects": len(values),
            "bytes": window.bytes,
            "bytes_per_cycle": window.bytes / window.cycles if window.cycles else None,
            "object_record_bytes_by_class": {kind: window.record_bytes[kind] for kind in CLASSES},
            "first_value_record_bytes_by_class": {kind: window.snapshot_bytes[kind] for kind in CLASSES},
            "evaluations_or_writes": window.evaluated.total(),
            "value_changes": window.changed.total(),
            "evaluated_object_cycles": evaluated,
            "changed_object_cycles": changed,
            "change_rate": changed / denominator if denominator else None,
        })
        if window.cycles:
            vectors.append((window.start, [window.changed_cycles[index] / window.cycles for index in values]))
    return {
        "file_bytes": file_bytes,
        "coverage": coverage(objects, observed, bool(windows)),
        "windows": results,
        "change_rate_pearson": [
            {"left_start": left_start, "right_start": right_start, "pearson": correlation(left, right)}
            for (left_start, left), (right_start, right) in combinations(vectors, 2)
        ],
    }


def write_counts(destination, objects, windows):
    rows = csv.writer(destination, delimiter="\t", lineterminator="\n")
    rows.writerow(("window_start", "cycles", *OBJECT_COLUMNS, "evaluations_or_writes", "value_changes",
                   "evaluated_cycles", "changed_cycles"))
    for window in windows:
        for obj in objects:
            counts = (None,) * 4 if obj.reason else (
                window.evaluated[obj.index], window.changed[obj.index],
                window.evaluated_cycles[obj.index], window.changed_cycles[obj.index],
            )
            rows.writerow((window.start, window.cycles, obj.index, obj.kind, obj.bits,
                           obj.leaf_bits, obj.key, obj.name, obj.reason, *counts))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("objects", type=Path, help="sample-objects.tsv generated with the model")
    parser.add_argument("trace", type=Path, help="binary recording from the same model")
    parser.add_argument("--counts", type=Path, help="per-window per-object TSV (default stdout)")
    parser.add_argument("--summary", type=Path, help="coverage, sizes, and correlations as JSON")
    args = parser.parse_args()
    try:
        objects = read_objects(args.objects)
        with args.trace.open("rb") as source:
            windows, file_bytes = read_windows(source, objects)
        if args.counts:
            with args.counts.open("w", encoding="utf-8", newline="") as destination:
                write_counts(destination, objects, windows)
        else:
            write_counts(sys.stdout, objects, windows)
        if args.summary:
            result = summarize(objects, windows, file_bytes)
            args.summary.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    except (OSError, ValueError) as error:
        parser.exit(1, f"{parser.prog}: {error}\n")


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Query per-value change signatures emitted by grhsim-sample-replay."""

import argparse
import json
from pathlib import Path
import struct
import sys

MAGIC = b"GrhSig01"
HEADER = struct.Struct("<QQQ")
OFFSET = struct.Struct("<Q")
ZERO_OFFSET = (1 << 64) - 1


class SignatureFile:
    def __init__(self, path):
        self.path = Path(path)
        self.source = self.path.open("rb")
        if self.source.read(len(MAGIC)) != MAGIC:
            raise ValueError(f"{self.path}: invalid signature file magic")
        header = self.source.read(HEADER.size)
        if len(header) != HEADER.size:
            raise ValueError(f"{self.path}: truncated signature file header")
        self.value_count, self.phase_count, self.active_count = HEADER.unpack(header)
        if not self.value_count or not self.phase_count:
            raise ValueError(f"{self.path}: empty signature file")
        if self.active_count > self.value_count:
            raise ValueError(f"{self.path}: active row count exceeds value count")
        self.row_bytes = (self.phase_count + 7) // 8
        self.offsets_start = len(MAGIC) + HEADER.size
        self.rows_start = self.offsets_start + self.value_count * OFFSET.size
        expected_size = self.rows_start + self.active_count * self.row_bytes
        actual_size = self.path.stat().st_size
        if actual_size != expected_size:
            raise ValueError(f"{self.path}: size {actual_size} does not match header size {expected_size}")

    def read_signature(self, key):
        if not key.startswith("v:"):
            raise ValueError(f"unsupported stable value key {key!r}, expected v:<id>")
        try:
            value_id = int(key[2:])
        except ValueError as error:
            raise ValueError(f"invalid stable value key {key!r}") from error
        if value_id < 1 or value_id > self.value_count or str(value_id) != key[2:]:
            raise ValueError(f"unknown stable value key {key!r}")
        self.source.seek(self.offsets_start + (value_id - 1) * OFFSET.size)
        packed = self.source.read(OFFSET.size)
        if len(packed) != OFFSET.size:
            raise ValueError(f"{self.path}: truncated signature offset table")
        row_offset = OFFSET.unpack(packed)[0]
        if row_offset == ZERO_OFFSET:
            return bytes(self.row_bytes)
        if row_offset < self.rows_start or row_offset + self.row_bytes > self.path.stat().st_size:
            raise ValueError(f"{self.path}: invalid signature row offset for {key}")
        if (row_offset - self.rows_start) % self.row_bytes:
            raise ValueError(f"{self.path}: unaligned signature row offset for {key}")
        self.source.seek(row_offset)
        row = self.source.read(self.row_bytes)
        if len(row) != self.row_bytes:
            raise ValueError(f"{self.path}: truncated signature row for {key}")
        unused_bits = self.row_bytes * 8 - self.phase_count
        if unused_bits and row[-1] >> (8 - unused_bits):
            raise ValueError(f"{self.path}: nonzero padding bits for {key}")
        return row

    def close(self):
        self.source.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        self.close()


def load_groups(path):
    value = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(value, list) or not value:
        raise ValueError("groups JSON must be a non-empty array of key arrays")
    groups = []
    for index, group in enumerate(value, 1):
        if not isinstance(group, list) or not group or any(not isinstance(key, str) for key in group):
            raise ValueError(f"group {index} must be a non-empty array of stable-key strings")
        if len(set(group)) != len(group):
            raise ValueError(f"group {index} contains a duplicate stable key")
        groups.append(group)
    return groups


def count_bits(data):
    return sum(byte.bit_count() for byte in data)


def intersect_count(left, right):
    return sum((a & b).bit_count() for a, b in zip(left, right))


def query_group(signatures, keys):
    rows = {key: signatures.read_signature(key) for key in keys}
    union = bytearray(signatures.row_bytes)
    intersection = bytearray([0xFF]) * signatures.row_bytes
    for row in rows.values():
        for index, byte in enumerate(row):
            union[index] |= byte
            intersection[index] &= byte
    tail_bits = signatures.phase_count % 8
    if tail_bits:
        mask = (1 << tail_bits) - 1
        union[-1] &= mask
        intersection[-1] &= mask
    pairwise = []
    ordered = list(rows)
    for left_index, left_key in enumerate(ordered):
        for right_key in ordered[left_index + 1:]:
            left, right = rows[left_key], rows[right_key]
            together = intersect_count(left, right)
            either = count_bits(bytes(a | b for a, b in zip(left, right)))
            pairwise.append({
                "left": left_key,
                "right": right_key,
                "together_phases": together,
                "either_changes_phases": either,
                "co_change_proportion": together / signatures.phase_count,
                "co_change_given_any_proportion": together / either if either else 0.0,
            })
    return {
        "values": keys,
        "at_least_one_changes_phases": count_bits(union),
        "all_change_phases": count_bits(intersection),
        "pairwise": pairwise,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("signatures", help=".signatures.bin file")
    parser.add_argument("groups", help="JSON array, for example [[\"v:1\", \"v:4\"]]")
    args = parser.parse_args()
    signatures = None
    try:
        groups = load_groups(args.groups)
        signatures = SignatureFile(args.signatures)
        results = [query_group(signatures, group) for group in groups]
        print(json.dumps({
            "phase_count": signatures.phase_count,
            "results": results,
        }, indent=2))
    except (OSError, ValueError, json.JSONDecodeError) as error:
        print(f"query_sample_signatures: {error}", file=sys.stderr)
        return 2
    finally:
        if signatures is not None:
            signatures.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

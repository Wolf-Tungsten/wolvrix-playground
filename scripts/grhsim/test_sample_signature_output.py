#!/usr/bin/env python3
"""Check replay signatures, phase ordering, and thread-count determinism."""

import struct
import sys
from pathlib import Path


HEADER = struct.Struct("<QQQ")
OFFSET = struct.Struct("<Q")
ZERO_OFFSET = (1 << 64) - 1


def read_signature(prefix, key):
    path = Path(f"{prefix}.signatures.bin")
    data = path.read_bytes()
    if data[:8] != b"GrhSig01" or len(data) < 32:
        raise ValueError(f"{path}: invalid signature header")
    value_count, phase_count, active_count = HEADER.unpack_from(data, 8)
    if phase_count != 12 or active_count > value_count:
        raise ValueError(f"{path}: unexpected signature dimensions")
    value_id = int(key.removeprefix("v:"))
    if not 1 <= value_id <= value_count:
        raise ValueError(f"{path}: unknown value key {key}")
    offset = OFFSET.unpack_from(data, 32 + (value_id - 1) * OFFSET.size)[0]
    if offset == ZERO_OFFSET:
        return bytes((phase_count + 7) // 8), True
    row_size = (phase_count + 7) // 8
    if offset < 32 + value_count * OFFSET.size or offset + row_size > len(data):
        raise ValueError(f"{path}: invalid row offset for {key}")
    return data[offset : offset + row_size], False


def signature_bits(row, phase_count):
    return "".join(str((row[index // 8] >> (index % 8)) & 1) for index in range(phase_count))


def compare_outputs(serial, parallel):
    serial_prefix = Path(serial)
    parallel_prefix = Path(parallel)
    suffixes = (
        ".counts.tsv",
        ".summary.tsv",
        ".mismatches.tsv",
        ".signatures.bin",
        ".signatures.tsv",
        ".signatures.zero.tsv",
        ".signatures.windows.tsv",
    )
    for suffix in suffixes:
        left = Path(f"{serial_prefix}{suffix}").read_bytes()
        right = Path(f"{parallel_prefix}{suffix}").read_bytes()
        if left != right:
            raise ValueError(f"thread-count output differs: {suffix}")

    expected = {"v:1": "001000001000", "v:2": "000000001000", "v:9": "000000000000"}
    for key, bits in expected.items():
        row, omitted = read_signature(serial_prefix, key)
        if signature_bits(row, 12) != bits or omitted != (key == "v:9"):
            raise ValueError(f"{key}: expected {bits}, got {signature_bits(row, 12)}")


def main():
    if len(sys.argv) != 3:
        print("usage: test_sample_signature_output.py SERIAL_PREFIX PARALLEL_PREFIX", file=sys.stderr)
        return 2
    try:
        compare_outputs(sys.argv[1], sys.argv[2])
    except (OSError, ValueError, struct.error) as error:
        print(f"test_sample_signature_output: {error}", file=sys.stderr)
        return 1
    print("thread-count output and signature bit-order checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

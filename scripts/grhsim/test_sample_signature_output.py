#!/usr/bin/env python3
"""Check replay signatures, phase ordering, and thread-count determinism."""

import struct
import sys
from pathlib import Path


HEADER = struct.Struct("<QQQ")
OFFSET = struct.Struct("<Q")
ZERO_OFFSET = (1 << 64) - 1
ABSENT_OFFSET = ZERO_OFFSET - 1


def read_signature(prefix, key):
    path = Path(f"{prefix}.signatures.bin")
    data = path.read_bytes()
    if data[:8] != b"GrhSig01" or len(data) < 32:
        raise ValueError(f"{path}: invalid signature header")
    value_count, phase_count, active_count = HEADER.unpack_from(data, 8)
    if phase_count != 12 or active_count > value_count:
        raise ValueError(f"{path}: unexpected signature dimensions")
    value_id = int(key.split(":", 1)[1])
    if not 1 <= value_id <= value_count:
        raise ValueError(f"{path}: unknown value key {key}")
    offset = OFFSET.unpack_from(data, 32 + (value_id - 1) * OFFSET.size)[0]
    if offset == ZERO_OFFSET:
        return bytes((phase_count + 7) // 8), True
    if offset == ABSENT_OFFSET:
        return None, True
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
    activity_suffixes = tuple(
        f".{name}{suffix}" for name in ("need", "tru", "state") for suffix in suffixes[3:]
    )
    for suffix in suffixes + activity_suffixes:
        left = Path(f"{serial_prefix}{suffix}").read_bytes()
        right = Path(f"{parallel_prefix}{suffix}").read_bytes()
        if left != right:
            raise ValueError(f"thread-count output differs: {suffix}")

    expected = {"v:1": "001000001000", "v:2": "000000001000", "v:9": "000000000000"}
    for key, bits in expected.items():
        row, omitted = read_signature(serial_prefix, key)
        if signature_bits(row, 12) != bits or omitted != (key == "v:9"):
            raise ValueError(f"{key}: expected {bits}, got {signature_bits(row, 12)}")

    activity_expected = {
        "need": {"o:6": "001010001010", "o:9": "000000000000", "o:10": "001010001010",
                 "o:12": "011111011111"},
        "tru": {"v:3": None, "v:4": "110011110011", "v:11": "010101010101"},
        "state": {"o:1": "010001010001", "o:3": "000001010001", "o:5": "010001010001",
                  "o:13": None},
    }
    for name, expected in activity_expected.items():
        for key, bits in expected.items():
            row, omitted = read_signature(f"{serial_prefix}.{name}", key)
            actual = None if row is None else signature_bits(row, 12)
            if actual != bits or omitted != (bits is None or "1" not in bits):
                raise ValueError(f"{name}({key}): expected {bits}, got {actual}")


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

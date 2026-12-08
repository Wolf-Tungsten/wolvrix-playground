#!/usr/bin/env python3
"""Targeted tests for sparse, on-demand change-signature queries."""

import json
from pathlib import Path
import struct
import sys
import tempfile
import unittest

from query_sample_signatures import MAGIC, OFFSET, ZERO_OFFSET, HEADER, SignatureFile, load_groups, query_group


def write_signatures(path):
    phase_count = 9
    rows = [bytes((0b00000101, 0b00000001)), bytes((0b00001100, 0)), bytes(2)]
    active = [(index, row) for index, row in enumerate(rows) if any(row)]
    rows_start = len(MAGIC) + HEADER.size + len(rows) * OFFSET.size
    offsets = [ZERO_OFFSET] * len(rows)
    next_offset = rows_start
    for index, row in active:
        offsets[index] = next_offset
        next_offset += len(row)
    with path.open("wb") as output:
        output.write(MAGIC)
        output.write(HEADER.pack(len(rows), phase_count, len(active)))
        for offset in offsets:
            output.write(OFFSET.pack(offset))
        for _, row in active:
            output.write(row)


class SignatureQueryTest(unittest.TestCase):
    def test_sparse_offsets_and_phase_order(self):
        with tempfile.TemporaryDirectory(dir=sys.argv[1] if len(sys.argv) > 1 else None) as directory:
            root = Path(directory)
            signature_path = root / "sample.signatures.bin"
            write_signatures(signature_path)
            groups_path = root / "groups.json"
            groups_path.write_text(json.dumps([["v:1", "v:2", "v:3"]]), encoding="utf-8")

            with SignatureFile(signature_path) as signatures:
                self.assertEqual(signatures.read_signature("v:1"), bytes((0b00000101, 1)))
                self.assertEqual(signatures.read_signature("v:3"), bytes(2))
                result = query_group(signatures, load_groups(groups_path)[0])

            self.assertEqual(result["at_least_one_changes_phases"], 4)
            self.assertEqual(result["all_change_phases"], 0)
            pair = result["pairwise"][0]
            self.assertEqual(pair["together_phases"], 1)
            self.assertEqual(pair["either_changes_phases"], 4)
            self.assertAlmostEqual(pair["co_change_proportion"], 1 / 9)
            self.assertAlmostEqual(pair["co_change_given_any_proportion"], 0.25)


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]], verbosity=2)

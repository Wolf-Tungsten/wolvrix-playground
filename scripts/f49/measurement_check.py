"""Exercise phase attribution on legacy and F50 generated symbols."""

from collections import Counter
import unittest

import branch_classify
from measurement import CATEGORIES, event_construct, symbol_class, validate_body_samples


class MeasurementTest(unittest.TestCase):
    def test_symbols(self):
        for method, expected in (
            ("compute_active_batch_42_chunk7()", "compute_dispatch"),
            ("sn_4_chunk7()", "supernode_bodies"),
            ("p_commit()", "commit_dispatch"),
            ("commit_block_8_chunk2()", "commit_blocks"),
            ("p_nba_chunk1()", "nba_dispatch"),
            ("nba_block_8_chunk2()", "nba_blocks"),
        ):
            with self.subTest(method=method):
                self.assertEqual(symbol_class(f"GrhSIM_SimTop::{method}", "emu"), expected)

    def test_rare_nba_blocks_need_no_samples(self):
        counts = {category: Counter() for category in CATEGORIES}
        counts["compute_dispatch"]["cycles:u"] = 200
        validate_body_samples(counts, nba_model=True)
        with self.assertRaisesRegex(ValueError, "Commit body"):
            validate_body_samples(counts, nba_model=False)
        counts["commit_blocks"]["cycles:u"] = 10
        validate_body_samples(counts, nba_model=False)
        counts["compute_dispatch"].clear()
        with self.assertRaisesRegex(ValueError, "Missing Compute"):
            validate_body_samples(counts, nba_model=True)

    def test_source_constructs(self):
        for method, line, expected in (
            ("compute_active_batch_12_chunk5", "if (event_gate_open_[4]) {", branch_classify.EVENT_GATE),
            ("sn_9", "if (enabled) { /* compute writer; op o3 grhsim.registerWriteMaskPort */",
             branch_classify.IN_PLACE_WRITER),
            ("p_nba", "if (event_gate_open_[4]) {", branch_classify.NBA_DISPATCH),
            ("nba_block_0_chunk1", "if (enabled) { /* nba writer; op o4 grhsim.registerWritePort */",
             branch_classify.NBA_WRITER),
            ("p_commit_scalars", "if (dirty) {", branch_classify.GROUP_LOOP),
        ):
            with self.subTest(method=method):
                source = [f"    {line}\n"]
                function = f"GrhSIM_SimTop::{method}()"
                self.assertEqual(event_construct(source, 1, function, "grhsim_SimTop_tu1.cpp")[0], expected)


if __name__ == "__main__":
    unittest.main()

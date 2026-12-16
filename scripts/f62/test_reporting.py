"""Exercise paired PGO comparisons without needing a XiangShan build."""

import json
from pathlib import Path
import tempfile
import unittest

from report import compare
from trace import trace


class ReportTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        for side, first, second in (("grhsim", 30, 32), ("gsim", 94, 92)):
            for label, wall in (("first", first), ("second", second)):
                sample = {
                    "inputs": "fixed", "cpu": 2, "peak_peer_pct": 2, "off_cpu_s": 0.01,
                    "binary": side, "profile": "train-" + side, "train_slp": 0,
                    "options": {"train": "-fprofile-generate=@PGO", "use": "-fprofile-use=@PGO/default.profdata"},
                    "pc": "0x80001ca0", "crc": {"crcfinal": "72be"}, "dram_reads": 277, "dram_writes": 0,
                    "instrCnt": 663692, "cycleCnt": 302639, "guest_cycles": 302645, "coremark_ms": 2515,
                    "wall_s": wall, "simulation_hz": 302645 / wall,
                    "events": {"instructions:u": 1000, "cycles:u": 1200, "branches:u": 200, "branch-misses:u": 7},
                }
                path = self.root / "measure" / f"{label}-{side}"
                path.mkdir(parents=True)
                (path / "result.json").write_text(json.dumps(sample))
        self.labels = ["first", "second"]
        self.path = self.root / "measure" / "second-gsim" / "result.json"
        self.base = json.loads(self.path.read_text())

    def test_strict_threshold_and_order(self):
        summary = compare(self.root, self.labels)
        self.assertEqual(summary["paired_speedups"], [94 / 30, 92 / 32])
        self.assertEqual(summary["wall_speedup"], 3)
        self.assertFalse(summary["above_3x"])
        self.path.write_text(json.dumps({**self.base, "wall_s": 93, "simulation_hz": 302645 / 93}))
        self.assertTrue(compare(self.root, list(reversed(self.labels)))["above_3x"])

    def test_mixed_runs(self):
        for key, replacement in (
            ("cpu", 3), ("inputs", "other"), ("options", {}), ("train_slp", 1),
            ("events", {**self.base["events"], "ic_cache_fill_sys:u": 1}),
            ("pc", "0x0"), ("crc", {}), ("dram_reads", 1), ("dram_writes", 1),
            ("instrCnt", 1), ("cycleCnt", 1), ("guest_cycles", 1), ("coremark_ms", 1),
            ("binary", "other"), ("profile", "other"), ("peak_l3_peer_pct", 10.01),
            ("peak_smt_peer_pct", 5.01), ("off_cpu_s", 1), ("off_cpu_s", -1),
        ):
            with self.subTest(key=key):
                self.path.write_text(json.dumps({**self.base, key: replacement}))
                with self.assertRaises(ValueError):
                    compare(self.root, self.labels)

    def test_reused_measurements(self):
        with self.assertRaises(ValueError):
            compare(self.root, ["first", "first"])
        self.path.write_text(json.dumps({**self.base, "profile": "train-grhsim"}))
        with self.assertRaises(ValueError):
            compare(self.root, ["second"])

    def test_commit_integrity(self):
        path = self.root / "trace.log"
        records = "".join(f"[{index}] commit pc 80001c84 inst 1 wen 1 dst 01 data {value:x} idx 000\n"
                          for index, value in enumerate((18, 157, 2672)))
        path.write_text(records)
        self.assertEqual(trace(path)["elapsed_ticks"], 2515)
        for bad in (records.replace("[2]", "[3]"), records + "[3] commit pc 80000000\n"):
            path.write_text(bad)
            with self.assertRaises(ValueError):
                trace(path)


if __name__ == "__main__":
    unittest.main()

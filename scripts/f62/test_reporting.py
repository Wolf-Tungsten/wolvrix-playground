"""Exercise paired PGO comparisons without needing a XiangShan build."""

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from measure import measure_fast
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


class FastScreenTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        files = {
            "emu.log": """DRAMsim3 memory system initialized.
Running CoreMark for 2 iterations
Difftest enabled.
Iterations : 2
seedcrc : 0xe9f5 crclist : 0xe714 crcmatrix : 0x1fd7 crcstate : 0x8e3a crcfinal : 0x72be
Total time (ms) : 2,515
HIT GOOD TRAP at pc = 0x80001ca0
Core-0 instrCnt = 663,692 cycleCnt = 302,639
Seed=0 Guest cycle spent: 302,645
Host time spent: 10,000ms""",
            "dramsim3.json": json.dumps({i: dict(num_reads_done=n, num_writes_done=0)
                                         for i, n in enumerate((141, 136))}),
            "cpu": "2", "binary.sha256": "emu  /emu", "inputs.sha256": "fixed",
            "options": "-O3 -march=native",
            "before": "cpu2 0 0 0 0 0\ncpu3 0 0 0 0 0\ncpu18 0 0 0 0 0",
            "after": "cpu2 100 0 0 0 0\ncpu3 9 0 0 91 0\ncpu18 4 0 0 96 0",
            "stat.csv": """1200,,cycles:u,100,100.00
1000,,instructions:u,100,100.00
200,,branches:u,100,100.00
7,,branch-misses:u,100,100.00
100,,ic_cache_fill_sys:u,100,100.00
10000.00,msec,task-clock,100,100.00
10000000000,,duration_time,1,100.00""",
        }
        for name, content in files.items():
            (self.root / name).write_text(content)
        topology = patch("measure.shared_cpus", side_effect=lambda cpu, path: (
            {2, 18} if "siblings" in path else {2, 3, 18}))
        topology.start()
        self.addCleanup(topology.stop)

    def test_no_training_required(self):
        result = measure_fast(self.root)
        self.assertEqual(result["wall_s"], 10)
        self.assertEqual(result["cycles_per_instruction"], 1.2)
        self.assertNotIn("profile", result)

    def test_invalid_screen(self):
        for name, old, new in (
            ("emu.log", "663,692", "663,764"), ("emu.log", "72be", "72bf"),
            ("emu.log", "GOOD", "BAD"), ("dramsim3.json", "141", "142"),
            ("options", "-O3", "-O3 -fprofile-use=pgo"),
            ("stat.csv", "ic_cache_fill_sys:u", "ic_cache_fill_l2:u"),
            ("stat.csv", "cycles:u,100,", "cycles:u,99,"),
            ("stat.csv", "100.00", "99.99"), ("stat.csv", "10000.00", "9800.00"),
            ("after", "9 0 0 91", "11 0 0 89"), ("after", "4 0 0 96", "6 0 0 94"),
        ):
            with self.subTest(name=name, old=old):
                path = self.root / name
                original = path.read_text()
                path.write_text(original.replace(old, new))
                with self.assertRaises(ValueError):
                    measure_fast(self.root)
                path.write_text(original)


if __name__ == "__main__":
    unittest.main()

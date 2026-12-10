"""Focused compatibility tests for staged event-count metadata."""

import csv
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import logperf_counts


ROOT = Path(__file__).resolve().parents[2]
ROUND = ROOT / "ptmp/firrtl-ingest/F58/rounds/R19"


class LogperfCountsTests(unittest.TestCase):
    def test_summarize_event_accepts_v1_kind_and_v2_event_rows(self):
        cases = (
            ("kind", ("combinational", "write")),
            ("event", ("top", "gate")),
        )
        with tempfile.TemporaryDirectory(prefix="logperf-counts-test-", dir=ROUND) as work:
            root = Path(work)
            for type_field, labels in cases:
                with self.subTest(type_field=type_field):
                    model = root / f"{type_field}-model"
                    output = root / f"{type_field}-output"
                    model.mkdir()
                    output.mkdir()
                    headers = ["node", type_field, "operations", "op_kinds", "examples",
                               "operation_ordinals"]
                    with (model / "dynamic-count-nodes.tsv").open("w", newline="") as stream:
                        writer = csv.DictWriter(stream, fieldnames=headers, delimiter="\t",
                                                lineterminator="\n")
                        writer.writeheader()
                        writer.writerow({"node": 0, type_field: labels[0], "operations": 3})
                        writer.writerow({"node": 1, type_field: labels[1], "operations": 4})
                    (model / "dynamic-count-publications.json").write_text("{}\n")
                    (output / "counts.8000.bin").write_bytes(b"start")
                    (output / "counts.latest.bin").write_bytes(b"end")

                    snapshots = {
                        "counts.8000.bin": ((0, 0, 0, 0, 0), [0, 0], [0, 0]),
                        "counts.latest.bin": ((24000, 30000, 40, 10, 8), [11, 13], [5, 6]),
                    }
                    with patch.object(logperf_counts, "read_snapshot",
                                      side_effect=lambda path, _nodes, _cycle: snapshots[path.name]):
                        logperf_counts.summarize_event(model, output)

                    with (output / "nodes.tsv").open(newline="") as stream:
                        rows = list(csv.DictReader(stream, delimiter="\t"))
                    self.assertEqual([row["node"] for row in rows], ["0", "1"])
                    self.assertEqual([row[type_field] for row in rows], list(labels))
                    summary = json.loads((output / "summary.json").read_text())
                    self.assertEqual(summary["groups"][labels[0]]["nodes"], 1)
                    self.assertEqual(summary["groups"][labels[1]]["nodes"], 1)
                    self.assertEqual(summary["groups"]["all"]["nodes"], 2)


if __name__ == "__main__":
    unittest.main()

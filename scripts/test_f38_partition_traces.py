"""Regression tests for the F38 partition trace reader."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from compare_f38_partition_traces import STAGES, Trace, match_nodes


HEADER = "graph\ttop\tinput\t1\t5\t7000\t30\nrevision\ttest\n"


def nodes(*names):
    return "".join(
        f"node\t{index}\t0\nsemantic\t{index}\t{index}\t{name}\n"
        for index, name in enumerate(names)
    )


def snapshot(stage, count, target, kind="data"):
    return (
        f"super\t{stage}\t0\t0\t0\t0\n"
        f"edge\t{stage}\t0\t{target}\t{kind}\n"
        + "".join(f"super\t{stage}\t{index}\t{index}\t0\t{index}\n" for index in range(1, count))
    )


def replay_fixture(*, change_edge=False, change_cut=False):
    rows = [HEADER, nodes("a", "b")]
    for index, stage in enumerate(STAGES):
        if stage == b"graphInitPartition":
            rows.extend((
                "window\t0\t1\t1\t1\t1\t1\n",
                "window\t1\t2\t1\t0\t1\t1\n",
                f"cut\t0\t1\t{int(change_cut)}\n",
                "cut\t1\t2\t1\n",
            ))
        kind = "order" if change_edge and index == 1 else "data"
        rows.append(snapshot(stage.decode(), 2, 1, kind))
    return "".join(rows)


class PartitionTraceTest(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.directory = Path(directory)

    def trace(self, name, content):
        path = self.directory / name
        path.write_text(content, encoding="utf-8")
        return Trace(self.enterContext(path.open("rb")), name)

    def replay(self, content):
        trace = self.trace("gsim", content)
        return [trace.snapshot(index, 0).groups for index in range(len(STAGES))]

    def test_replay_edges(self):
        self.assertEqual(self.replay(replay_fixture()), [2] * len(STAGES))
        with self.assertRaisesRegex(ValueError, "mergeResetAll dependencies disagree"):
            self.replay(replay_fixture(change_edge=True))

    def test_replay_cuts(self):
        with self.assertRaisesRegex(ValueError, "unexpected initial partition cut"):
            self.replay(replay_fixture(change_cut=True))

    def test_match_duplicate_name_by_entry_dependency(self):
        left = self.trace("wolvrix", HEADER + nodes("root", "branch", "branch") + snapshot("entry", 3, 2))
        right = self.trace("gsim", HEADER + nodes("root", "branch") + snapshot("entry", 2, 1))
        lhs, rhs, exact = match_nodes(left, right)
        self.assertEqual(list(lhs), [0, 2])
        self.assertEqual(list(rhs), [0, 1])
        self.assertEqual(exact, 1)

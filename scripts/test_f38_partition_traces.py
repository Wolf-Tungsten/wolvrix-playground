"""Regression tests for the F38 partition trace reader."""

from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest

from census_f39_compute_membership import membership_changes, pairing_changes, summarize
from compare_f38_partition_traces import STAGES, Trace, match_nodes
from compare_f46_supernode_members import compare as compare_supernode_members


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

    def test_replay_initial_partition_order(self):
        rows = [HEADER, nodes("a", "b", "c")]
        for stage in STAGES[:-1]:
            rows.append(snapshot(stage.decode(), 3, 2, "order"))
        rows.extend((
            "partition-order\t1,0,2\n",
            "window\t0\t1\t1\t0\t0\t1\n",
            "window\t1\t2\t1\t0\t0\t1\n",
            "window\t2\t3\t1\t0\t0\t1\n",
            "cut\t0\t1\t1\n",
            "cut\t1\t2\t0\n",
            "cut\t2\t3\t2\n",
            "super\tgraphInitPartition\t0\t1\t0\t1\n",
            "super\tgraphInitPartition\t1\t0\t0\t0\n",
            "edge\tgraphInitPartition\t0\t2\torder\n",
            "super\tgraphInitPartition\t2\t2\t0\t2\n",
        ))
        content = "".join(rows)
        self.assertEqual(self.replay(content), [3] * len(STAGES))
        with self.assertRaisesRegex(ValueError, "must contain each coarse group once"):
            self.replay(content.replace("1,0,2", "1,0,0"))
        with self.assertRaisesRegex(ValueError, "order contradicts a dependency"):
            self.replay(content.replace("1,0,2", "1,2,0"))

    def test_match_duplicate_name_by_entry_dependency(self):
        left = self.trace("wolvrix", HEADER + nodes("root", "branch", "branch") + snapshot("entry", 3, 2))
        right = self.trace("gsim", HEADER + nodes("root", "branch") + snapshot("entry", 2, 1))
        lhs, rhs, exact = match_nodes(left, right)
        self.assertEqual(list(lhs), [0, 2])
        self.assertEqual(list(rhs), [0, 1])
        self.assertEqual(exact, 1)

    def test_membership_census_counts_split_and_combined_pairs(self):
        summary = summarize(3, [10, 10, 10, 11], 2, [12, 12, 13, 13], 1)
        self.assertEqual(summary["nonempty_intersections"], 3)
        self.assertEqual(summary["split_gsim_groups"], 1)
        self.assertEqual(summary["combined_wolvrix_groups"], 1)
        self.assertEqual(summary["gsim_groups_without_cohort_members"], 1)
        self.assertEqual(summary["wolvrix_groups_without_cohort_members"], 0)
        self.assertEqual(summary["extra_blocks_split_from_gsim_groups"], 1)
        self.assertEqual(summary["extra_blocks_combined_by_wolvrix_groups"], 1)
        self.assertEqual(summary["cohort_pairs_separated_in_wolvrix"], 2)
        self.assertEqual(summary["cohort_pairs_combined_in_wolvrix"], 1)
        self.assertEqual(summary["split_samples"], [{
            "gsim_supernode": 10,
            "separated_pairs": 2,
            "cohort_members": 3,
            "wolvrix_supernodes": {12: [0, 1], 13: [2]},
        }])

    def test_membership_census_identifies_pairing_changes(self):
        gsim = self.trace("gsim", HEADER + nodes("shared", "lost", "recovered"))
        sides = [({}, None, [7, 8], [0, 1]), ({}, None, [9, 10], [0, 2])]
        self.assertEqual(pairing_changes(gsim.path, [0], sides), {
            "lost": [{"gsim_node": 1, "wolvrix_node": 8, "names": ["lost"]}],
            "recovered": [{"gsim_node": 2, "wolvrix_node": 10, "names": ["recovered"]}],
        })

    def test_membership_census_reports_pair_changes_with_unchanged_totals(self):
        gsim = [1, 1, 1, 2, 3]
        before = [10, 10, 11, 11, 12]
        after = [21, 20, 20, 22, 21]
        baseline = summarize(3, gsim, 3, before, 0)
        candidate = summarize(3, gsim, 3, after, 0)
        self.assertEqual(baseline, candidate)
        self.assertEqual(membership_changes(gsim, before, after, baseline, candidate), {
            "cohort_pairs_reunited_in_wolvrix": 1,
            "cohort_pairs_newly_separated_in_wolvrix": 1,
            "cohort_pairs_no_longer_combined_in_wolvrix": 1,
            "cohort_pairs_newly_combined_in_wolvrix": 1,
        })

    def test_complete_supernode_alignment_uses_full_sorted_member_lists(self):
        digest = "a" * 64
        header = HEADER.replace("\tinput\t", f"\t{digest}\t")

        def partition_trace(names, groups, special=""):
            return header + nodes(*names) + special + "".join(
                f"super\t{stage.decode()}\t{ordinal}\t{members[0]}\t0\t{','.join(map(str, members))}\n"
                for stage in STAGES for ordinal, members in enumerate(groups)
            )

        gsim = self.directory / "gsim.tsv"
        gsim.write_text(partition_trace(
            ("a", "b", "c", "x", "x", "d", "d", "e", "w"),
            ((0, 1), (2,), (3,), (4,), (5, 6), (7,), (8,)),
        ))
        grh = self.directory / "grh.tsv"
        grh.write_text(partition_trace(
            ("b", "a", "c", "", "x", "reset", "d", "e", "w", "new"),
            ((0, 1), (2, 3), (4,), (5,), (6,), (7, 9), (8,)),
            "special\t5\tasync-reset\nspecial\t8\texternal-module\n",
        ))
        grh.with_name("wolvrix-input.json").write_text(json.dumps({
            "input_sha256": digest, "top": "top", "max_supernode_nodes": 1, "merge_when_size": 5,
        }))

        report = compare_supernode_members(gsim, {"baseline": grh})["baseline"]
        self.assertEqual(report["dedicated_reset_groups"], 1)
        for stage in STAGES:
            self.assertEqual(report["stages"][stage.decode()], {
                "gsim_supernodes": 7,
                "grh_supernodes": 6,
                "aligned_supernodes": 3,
                "grh_alignment": 3 / 6,
                "gsim_alignment": 3 / 7,
                "gsim_multimember_supernodes": 2,
                "grh_multimember_supernodes": 3,
                "aligned_multimember_supernodes": 1,
                "grh_multimember_alignment": 1 / 3,
                "gsim_multimember_alignment": 1 / 2,
            })

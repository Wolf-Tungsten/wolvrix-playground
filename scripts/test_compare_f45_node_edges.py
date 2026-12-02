import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from compare_f45_node_edges import ROOT, SCHEMA, STAGES, compare
from semantic_node_exchange import encode_cell


SOURCE_HASH = "a" * 64


def snapshot(directory, key, nodes, edges):
    directory.mkdir()
    engine, _ = key.split("_", 1)
    metadata = {"schema": SCHEMA, "engine": engine, "run_id": "test", "graph_id": "test-graph",
                "exchange_session_id": "test-session", "snapshot_id": key, "stage": STAGES[key],
                "input_identity": {"sha256": SOURCE_HASH}, "table": "nodes"}
    footer = {"complete": True, "rowCount": len(nodes), "nodeInventoryComplete": True}
    with (directory / "nodes.tsv").open("w", encoding="utf-8") as stream:
        stream.write(f"#meta\t{json.dumps(metadata)}\nnode_id\tname_path_json\tnative_name\n")
        for identifier, tokens in nodes:
            path = encode_cell(json.dumps(tokens) if tokens is not None else None)
            stream.write(f"{identifier}\t{path}\tnative\n")
        stream.write(f"#footer\t{json.dumps(footer)}\n")
    with (directory / "edges.tsv").open("w", encoding="utf-8") as stream:
        if engine == "gsim":
            edge_metadata = {**metadata, "table": "edges", "relation": "resolved_dependency"}
            stream.write(f"#meta\t{json.dumps(edge_metadata)}\n")
        stream.write("src_id\tdst_id\n")
        for source, target in edges:
            stream.write(f"{source}\t{target}\n")
        if engine == "gsim":
            stream.write(f"#footer\t{json.dumps({'complete': True, 'rowCount': len(edges)})}\n")
    connections = {**metadata, "table": "connections"}
    coverage = {"dependency": {"resolved": len(edges), "unresolved": 0}}
    with (directory / "connections.tsv").open("w", encoding="utf-8") as stream:
        stream.write(f"#meta\t{json.dumps(connections)}\n")
        stream.write(f"#footer\t{json.dumps({'complete': True, 'connectionCoverage': coverage})}\n")
    if engine == "grh":
        (directory / "capture.json").write_text(json.dumps({
            "engine": engine, "stage": STAGES[key], "input_sha256": SOURCE_HASH,
            "edges": len(edges), "self_edges": sum(source == target for source, target in edges),
        }), encoding="utf-8")


class CompareNodeEdgesTest(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(TemporaryDirectory(dir=ROOT / "ptmp"))
        self.root = Path(temp)
        self.directories = {key: self.root / key for key in STAGES}
        for key, directory in self.directories.items():
            if key.startswith("grh"):
                snapshot(directory, key,
                         [(1, ["top.a"]), (2, ["top.b"]), (3, ["top.c"]),
                          (4, ["top", "duplicate"]), (5, ["top.duplicate"]), (6, None)],
                         [(1, 1), (1, 2), (2, 3), (4, 1), (5, 6)])
            else:
                snapshot(directory, key,
                         [(10, ["top", "a"]), (20, ["top", "b"]), (30, ["top", "c"]),
                          (40, ["top", "duplicate"])],
                         [(10, 10), (20, 10), (20, 30), (30, 40)])

    def test_directed_difference_and_ambiguous_names(self):
        output = self.root / "comparison"
        output.mkdir()
        report = compare(self.directories, output, SOURCE_HASH, sample_count=1)
        self.assertEqual(report["snapshots"]["grh_ingest"]["nodes"]["ambiguous_nodes"], 2)
        self.assertEqual(report["snapshots"]["grh_ingest"]["nodes"]["anonymous"], 1)
        pair = report["comparisons"]["ingest"]
        self.assertEqual(pair["matched_nodes"], 3)
        self.assertEqual(pair["common_edges"], 2)
        self.assertEqual(pair["reverse_direction_pairs"], 1)
        self.assertEqual(pair["left"]["counts"]["outside_common_node_domain"], 2)
        self.assertEqual(pair["left"]["common_edge_fraction_of_total"], 2 / 5)
        self.assertEqual(pair["left"]["common_edge_fraction_of_comparable"], 2 / 3)
        self.assertEqual(pair["left"]["counts"]["comparable_self_edges"], 1)
        self.assertEqual(pair["right"]["counts"]["unmatched_target"], 1)
        self.assertEqual(pair["left"]["samples"]["reverse_only"][0]["target"], "top.b")
        self.assertEqual(Path(pair["left"]["difference_file"]).read_text(encoding="utf-8").splitlines()[1:],
                         ["1\t2\tonly\t1", "4\t1\tunmatched_source\t0", "5\t6\tunmatched_both\t0"])
        self.assertEqual(report["comparisons"]["grh_ingest_to_dce"]["common_edges"], 3)
        self.assertTrue((output / "summary.json").is_file())

    def test_edge_must_reference_an_exported_node(self):
        path = self.directories["grh_ingest"] / "edges.tsv"
        with path.open("a", encoding="utf-8") as stream:
            stream.write("50\t50\n")
        with self.assertRaisesRegex(ValueError, "endpoint is absent"):
            compare(self.directories, self.root / "comparison", SOURCE_HASH)


if __name__ == "__main__":
    unittest.main()

"""Native graph diagnostics: scope, type boundaries and fire-driven writes."""

import copy
import unittest

from grh_snapshot import GraphReader


class Fixture:
    def __init__(self, top="top"):
        self.graph = {"symbol": top, "ops": [], "vals": [], "declaredSymbols": ["q", "memory"],
                      "ports": {"in": [], "out": [], "inout": []}}
        self.model = {"tops": [top], "graphs": [self.graph]}
        self.op("q", "grh.registerDecl", attrs={"width": 8, "domain": "2state"})
        self.op("memory", "grh.registerDecl", attrs={"width": 64, "shape": [2, 4], "domain": "2state"})
        self.input("fire", 1)
        self.input("enable", 1)
        self.input("address", 2)
        self.op("one", "grh.constant", out="one_value", attrs={"constValue": "8'h1"})
        self.op("read", "grh.registerReadPort", out="current", attrs={"regSymbol": "q"})
        self.op("xor", "grh.bitXor", ["current", "one_value"], "next")
        self.op("write", "grh.registerWriteMaskPort", ["fire", "enable", "next", "one_value"],
                attrs={"regSymbol": "q"})

    def input(self, name, width):
        self.graph["vals"].append({"sym": name, "w": width, "type": "logic", "domain": "2state"})
        self.graph["ports"]["in"].append({"name": name, "val": name})

    def op(self, name, kind, args=(), out=None, attrs=None, width=8, shape=(), domain="2state", signed=False):
        typed = {}
        for key, value in (attrs or {}).items():
            typed[key] = {"vs" if isinstance(value, list) else "v": value}
        record = {"sym": name, "kind": kind, "in": list(args), "out": [out] if out else [], "attrs": typed}
        self.graph["ops"].append(record)
        if out:
            self.graph["vals"].append({"sym": out, "w": width, "sgn": signed, "type": "logic",
                                       "domain": domain, "shape": list(shape), "def": name})
        return record


class ReaderTests(unittest.TestCase):

    def test_native_records_and_array_total_width(self):
        fixture = Fixture()
        reader = GraphReader(fixture.model)
        self.assertIs(reader.ops["xor"], fixture.graph["ops"][-2])
        summary, registers, arrays = reader.state_census()
        self.assertEqual(summary["states"], 2)
        self.assertEqual(summary["array_storage_bits"], 64)
        self.assertEqual(arrays["memory"]["element_width"], 8)
        self.assertEqual(arrays["memory"]["shape"], [2, 4])
        self.assertEqual(registers["q"]["width"], 8)
        self.assertEqual(reader.cone(["next"]), {"read", "one", "xor"})
        self.assertEqual(reader.writes["q"], ["write"])
        self.assertNotIn("fire", reader.ops)

    def test_slim_checkpoint_uses_operation_edges(self):
        fixture = Fixture()
        for value in fixture.graph["vals"]:
            value.pop("def", None)
            value.pop("users", None)
        reader = GraphReader(fixture.model)
        self.assertEqual(reader.producer["next"], "xor")
        self.assertEqual(reader.cone(["next"]), {"read", "one", "xor"})

    def test_v4_numeric_references_use_declared_symbols(self):
        fixture = Fixture()
        value_ids = {row["sym"]: index for index, row in enumerate(fixture.graph["vals"], 1)}
        operation_ids = {row["sym"]: index for index, row in enumerate(fixture.graph["ops"], 1)}
        for row in fixture.graph["ops"]:
            row["id"] = operation_ids[row["sym"]]
            row["in"] = [value_ids[value] for value in row["in"]]
            row["out"] = [value_ids[value] for value in row["out"]]
        for row in fixture.graph["vals"]:
            row["id"] = value_ids[row["sym"]]
            if "def" in row:
                row["def"] = operation_ids[row["def"]]
            row.pop("users", None)
        for port in fixture.graph["ports"]["in"]:
            port["val"] = value_ids[port["val"]]
        reader = GraphReader(fixture.model)
        self.assertEqual(reader.producer["next"], "xor")
        self.assertEqual(reader.cone(["next"]), {"read", "one", "xor"})
        self.assertEqual(set(reader.inputs), {"fire", "enable", "address"})

    def test_graph_scope_requires_one_top(self):
        fixture, second = Fixture(), Fixture("other")
        second.graph["declaredSymbols"] = []
        fixture.model["graphs"].append(second.graph)
        self.assertEqual(GraphReader(fixture.model).declared, {"q", "memory"})
        self.assertEqual(GraphReader(fixture.model, "other").declared, set())
        fixture.model["tops"].append("other")
        with self.assertRaisesRegex(ValueError, "explicit top"):
            GraphReader(fixture.model)
        with self.assertRaisesRegex(ValueError, "exactly one"):
            GraphReader(fixture.model, "missing")

    def test_broken_symbols_are_rejected(self):
        original = Fixture().model
        for edit, message in (
            (lambda g: g["ops"].append(copy.deepcopy(g["ops"][0])), "operation symbol"),
            (lambda g: g["vals"].append(copy.deepcopy(g["vals"][0])), "value symbol"),
            (lambda g: g["ops"][-1]["in"].append("missing"), "missing value"),
            (lambda g: g["ops"][-1]["attrs"]["regSymbol"].update(v="foreign"), "missing state"),
            (lambda g: g["vals"][-1].update({"def": "foreign"}), "inconsistent producer"),
        ):
            model = copy.deepcopy(original)
            edit(model["graphs"][0])
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                GraphReader(model)

    def test_invalid_array_shape_rejected(self):
        fixture = Fixture()
        fixture.graph["ops"][1]["attrs"]["shape"]["vs"] = [0]
        with self.assertRaisesRegex(ValueError, "total width/shape"):
            GraphReader(fixture.model).state_census()

    def test_unused_value_symbols_are_preserved(self):
        fixture = Fixture()
        fixture.graph["vals"].append({"sym": "unused_alias", "w": 8, "type": "logic", "domain": "2state"})
        reader = GraphReader(fixture.model)
        self.assertIn("unused_alias", reader.values)
        self.assertEqual(reader.cone(["next"]), {"read", "xor", "one"})
        with self.assertRaisesRegex(ValueError, "missing value producer"):
            reader.cone(["unused_alias"])





if __name__ == "__main__":
    unittest.main()

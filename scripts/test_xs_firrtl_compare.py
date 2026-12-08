"""Check component port geometry and source evidence."""

import json
from pathlib import Path
import struct
import tempfile
from types import SimpleNamespace
import unittest

from xs_firrtl_compare import (ROOT, audit_retained_inputs, bindings, observe_register_data_checkpoint,
                               observation_source_evidence, port_values, rob_trace_activity, word_layout)


class ComponentCompareTests(unittest.TestCase):
    def setUp(self):
        (ROOT / "ptmp").mkdir(exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(prefix="firrtl-compare-", dir=ROOT / "ptmp")
        self.addCleanup(self.temp.cleanup)
        self.args = SimpleNamespace(output=Path(self.temp.name), cycles=512)

    def test_trace_activity(self):
        self.args.cycles = 3
        self.args.rob_trace = self.args.output / "trace.bin"
        self.args.rob_layout = self.args.output / "trace-layout.json"
        self.args.rob_layout.write_text(json.dumps({"in_words": 2, "out_words": 1,
            "inputs": word_layout([("io_enq_req_0_valid", 1), ("io_writeback_0_valid", 1)]),
            "outputs": word_layout([("io_commits_commitValid_0", 1)])}))
        self.args.rob_trace.write_bytes(struct.pack("<8sQII", b"RobTrc01", 3, 2, 1) +
            struct.pack("<12Q", 0, 1, 0, 0, 0, 1, 1, 0, 0, 0, 0, 1))
        self.assertEqual(rob_trace_activity(self.args), {"cycles": 3,
            "valid_lanes": {"enqueue": 2, "writeback": 1, "commit": 1},
            "first_cycle": {"enqueue": 0, "writeback": 1, "commit": 2}})

    def checkpoint(self, duplicate_write=False):
        value = {"id": 1, "sym": "next", "w": 1, "in": False, "out": False, "inout": False}
        output = {"id": 2, "sym": "shared", "w": 2, "in": False, "out": True, "inout": False}
        write = {"id": 1, "sym": "write", "kind": "grh.registerWritePort", "in": [3, 1, 4],
                 "out": [], "attrs": {"regSymbol": {"t": "string", "v": "r"},
                                       "eventEdge": {"t": "string[]", "vs": ["posedge"]}}}
        path = self.args.output / "checkpoint.json"
        path.write_text('{"graphs": [{\n      "symbol": "top",\n      "vals": [\n' +
            '        ' + json.dumps(value) + ',\n        ' + json.dumps(output) + '\n      ],\n' +
            '      "ports": {\n        "in": [],\n        "out": [\n' +
            '          {"name": "first", "val": 2},\n' +
            '          {"name": "second", "val": 2}\n        ]\n      },\n' +
            '      "ops": [\n        ' + json.dumps(write) +
            (',\n        ' + json.dumps({**write, "sym": "write2"}) if duplicate_write else '') +
            '\n      ]\n    }]}\n')
        return path

    def test_port_geometry_keeps_output_aliases(self):
        values = port_values(self.checkpoint(), "top")
        self.assertEqual(set(values), {"first", "second"})
        self.assertEqual(values["first"]["value_symbol"], "shared")
        self.assertEqual(values["second"]["w"], 2)

    def test_port_geometry_uses_each_port_direction(self):
        path = self.checkpoint()
        path.write_text(path.read_text().replace('"in": [],\n        "out": [',
            '"in": [\n          {"name": "input_alias", "val": 2}\n        ],\n        "out": ['))
        values = port_values(path, "top")
        self.assertTrue(values["input_alias"]["in"])
        self.assertFalse(values["input_alias"]["out"])
        self.assertFalse(values["first"]["in"])
        self.assertTrue(values["first"]["out"])

    def test_observation_preserves_state_and_operations(self):
        source = self.checkpoint()
        original = source.read_bytes()
        destination = self.args.output / "observed.json"
        report = observe_register_data_checkpoint(source, destination,
            [{"reg_symbol": "r", "sv_port": "observed", "firrtl_port": "io__DOT__observed", "width": 1}], top="top")
        before, after = json.loads(original)["graphs"][0], json.loads(destination.read_text())["graphs"][0]
        self.assertEqual(before["ops"], after["ops"])
        self.assertEqual(after["ports"]["out"][1:], before["ports"]["out"])
        self.assertEqual(after["ports"]["out"][0], {"name": "observed", "val": 1})
        self.assertEqual(after["vals"], [{**before["vals"][0], "out": True}, before["vals"][1]])
        self.assertEqual(source.read_bytes(), original)
        self.assertEqual(report["observations"][0]["operand_index"], 1)
        self.assertFalse(report["observations"][0]["source_geometry"]["out"])

    def test_observation_rejects_ambiguous_register_writes(self):
        with self.assertRaisesRegex(ValueError, "requires one register write"):
            observe_register_data_checkpoint(self.checkpoint(duplicate_write=True),
                self.args.output / "observed.json", [{"reg_symbol": "r", "sv_port": "observed", "width": 1}], top="top")

    def test_observation_source_expression_must_match(self):
        firrtl, sv = self.args.output / "T.fir", self.args.output / "T.sv"
        firrtl.write_text("circuit T :\n  module T :\n    connect io.foo, foo\n")
        sv.write_text("always @(posedge clock) begin\n  r <=\n    a & b;\nend\n")
        specs = [{"reg_symbol": "r", "firrtl_statements": ["connect io.foo, foo"],
                  "sv_statement": "r <= a & b;"}]
        result = observation_source_evidence(firrtl, sv, "T", specs)
        self.assertEqual(result["sv"]["r"][0]["line"], 2)
        sv.write_text("r <= a | b;\n")
        with self.assertRaisesRegex(ValueError, "expression changed"):
            observation_source_evidence(firrtl, sv, "T", specs)

    def test_attribute_rename_binds_real_native_output(self):
        member = "io__DOT__out__DOT__attribute__DOT__rasAction"
        result, extra = bindings({member: {"w": 2, "out": True}},
            {"io_out_attribute_0_rasAction": ("output", SimpleNamespace(width=2))})
        self.assertEqual(result["io_out_attribute_0_rasAction"], (member, 0, 2, "output"))
        self.assertEqual(extra, [])

    def test_live_extra_input_requires_context_evidence(self):
        name = "io__DOT__unaccounted"
        with self.assertRaisesRegex(ValueError, "requires source context proof"):
            audit_retained_inputs(self.args, "Rob", {name: {"users": [{"op": "consumer", "idx": 0}]}},
                [{"name": name, "width": 1, "shape": [], "matched": 0, "direction": "input"}])


if __name__ == "__main__":
    unittest.main()

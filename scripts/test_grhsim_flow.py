"""Execute the ordinary Python API and every completed checkpoint restart."""

import json
import os
import shutil
import unittest
from pathlib import Path
from unittest import mock

import wolvrix

from grhsim_flow import (FlowOptions, STAGES, checked, emit_cpp, finish_simulation_graph,
                         record_stage_event, run_pass, store_checkpoint)
from grhsim_supernode_origin_stats import build_grh_manifest
from grhsim_provenance import generated_identity
from wolvrix_xs_grhsim import GRH_PIPELINE, firrtl_grh_pipeline, grh_pipeline


ROOT = Path(__file__).resolve().parents[1]
WORK = Path(os.environ.get("GRHSIM_FLOW_TEST_WORK", ROOT / "ptmp/remove-grhsim-ir/r6-flow-tests"))


class FlowTest(unittest.TestCase):
    def test_stage_journal_records_lifecycle_events(self):
        path = WORK / "stage-journal-test.jsonl"
        path.unlink(missing_ok=True)
        with mock.patch.dict(os.environ, {"XS_FIRRTL_STAGE_LOG": str(path)}):
            record_stage_event("expr-opt", "start")
            record_stage_event("expr-opt", "done", elapsed_s=0.125)
        rows = [json.loads(line) for line in path.read_text().splitlines()]
        self.assertEqual([(row["stage"], row["event"]) for row in rows],
                         [("expr-opt", "start"), ("expr-opt", "done")])
        self.assertEqual(rows[1]["elapsed_s"], 0.125)

    def test_firrtl_node_annotations_compiled(self):
        work = WORK / "firrtl-node-annotations"
        work.mkdir(parents=True, exist_ok=True)
        fixtures = ROOT / "wolvrix/tests/ingest/data/firrtl/state"
        driver = r'''#include "model/grhsim_top.hpp"
#include "workload.hpp"
#include <fstream>
int main() {
    std::ofstream output("outputs.txt");
    output.exceptions(std::ios::badbit | std::ios::failbit);
    GrhSIM_top model;
    for (unsigned epoch=0; epoch<3; ++epoch) {
        model.init();
        firrtl_state_test::renameTrace([&](const auto& in, const auto& expected) {
            model.clk=in.at("clk"); model.reset=in.at("reset");
            model.en0=in.at("en0"); model.en1=in.at("en1"); model.copy=in.at("copy");
            model.addr0=in.at("addr0"); model.addr1=in.at("addr1");
            model.data0=in.at("data0"); model.data1=in.at("data1");
            for (unsigned i=0; i<4; ++i) model.initialValue[i]=(in.at("initialValue")>>(8*i))&255;
            model.eval();
            uint64_t packed=0;
            for (unsigned i=0; i<4; ++i) packed |= uint64_t(model.tableOut[i])<<(8*i);
            if (packed!=expected.at("tableOut") || model.readOut!=expected.at("readOut"))
                throw std::runtime_error("node annotation compiled rename scoreboard mismatch");
            output << packed << ' ' << uint64_t(model.readOut) << '\n';
        });
    }
}
'''
        cases = {"annotations-on": True, "annotations-off": False}
        for name, annotations in cases.items():
            case = work / name
            case.mkdir(parents=True, exist_ok=True)
            with self.subTest(node_annotations=annotations), wolvrix.Session() as session:
                session.diagnostics_raise_min_level = "none"
                checked(session.read_firrtl(str(fixtures / "rename.fir"), tops=["top"],
                    firrtl_options={"node_annotations": annotations, "init_policy": "zero",
                                    "invalid_policy": "zero"}), "read FIRRTL annotation fixture")
                metadata = session.graph_metadata(design="design.main", top="top")["metadata"]
                # The removed whole-node optimization no longer emits FIRRTL
                # node-scope metadata; annotation input is accepted but does
                # not create a backend policy record.
                self.assertNotIn("firrtl.nodeInventory", metadata)
                with mock.patch.dict(os.environ, {"XS_GRHSIM_PIPELINE_PROFILE": "bringup"}):
                    for name, pass_options in firrtl_grh_pipeline(grh_pipeline()):
                        checked(session.run_pass(name, design="design.main", **pass_options), name)
                options = FlowOptions(max_supernode_nodes=4)
                with mock.patch("grhsim_flow.run_pass", wraps=run_pass) as passes:
                    finish_simulation_graph(session, design="design.main", top="top", options=options)
                executed = [call.args[1] for call in passes.call_args_list]
                self.assertEqual(executed[-4:], ["grh-to-grhsim", "split-event-output",
                                                 "activity-partition", "split-compute-commit"])
                for name in ("dead-code-elim", "expr-opt", "used-bits", "split-nodes", "constant-analysis",
                             "alias-analysis", "pattern-detect", "common-expr"):
                    self.assertIn(name, executed)
                self.assertEqual(executed.count("dead-code-elim"), 4)
                for call in passes.call_args_list:
                    if call.args[1] in ("expr-opt", "used-bits", "split-nodes", "constant-analysis"):
                        self.assertEqual(call.kwargs["semantics"], "2state")
                self.assertLess(executed.index("dead-code-elim"), executed.index("expr-opt"))
                self.assertLess(executed.index("expr-opt"), executed.index("used-bits"))
                self.assertLess(executed.index("used-bits"), executed.index("split-nodes"))
                self.assertLess(executed.index("split-nodes"), executed.index("constant-analysis"))
                self.assertLess(executed.index("constant-analysis"), executed.index("grh-to-grhsim"))
                self.assertLess(executed.index("constant-analysis"), executed.index("alias-analysis"))
                self.assertLess(executed.index("alias-analysis"), executed.index("pattern-detect"))
                self.assertLess(executed.index("pattern-detect"), executed.index("common-expr"))
                self.assertLess(executed.index("common-expr"), executed.index("grh-to-grhsim"))
                self.assertLess(executed.index("split-nodes"), executed.index("grh-to-grhsim"))
                f22_start = executed.index("dead-code-elim")
                f22_end = executed.index("grh-to-grhsim")
                self.assertEqual(executed[f22_start:f22_end],
                                 ["dead-code-elim", "expr-opt", "used-bits", "split-nodes",
                                  "dead-code-elim", "constant-analysis", "dead-code-elim",
                                  "alias-analysis", "pattern-detect", "common-expr", "dead-code-elim"])
                emit_cpp(session, design="design.main", top="top", output=case / "model",
                         overwrite=True, waveform=False)
            shutil.copyfile(fixtures / "workload.hpp", case / "workload.hpp")
            self.write_driver(case, driver_text=driver, top="top")
        (work / "run.mk").write_text(""".PHONY: run annotations-on annotations-off
run: annotations-on annotations-off
\tcmp annotations-on/outputs.txt annotations-off/outputs.txt
annotations-on annotations-off:
\t$(MAKE) -C $@ -f run.mk run
""")

    def test_compute_trace_option(self):
        self.assertEqual(FlowOptions(max_supernode_nodes=4, merge_when_size=0,
                                     merge_trace="merge.tsv").compute_options(),
                         {"max_supernode_nodes": 4, "merge_when_size": 0, "merge_trace": "merge.tsv"})

    def test_emit_without_inspection_artifacts(self):
        work = WORK / "inspection-artifacts"
        fixture = ROOT / "wolvrix/tests/ingest/data/firrtl/state/rename.fir"
        with wolvrix.Session() as session:
            checked(session.read_firrtl(str(fixture), tops=["top"]), "read inspection artifact fixture")
            finish_simulation_graph(session, design="design.main", top="top")
            for name, inspection in (("default", True), ("lean", False)):
                emit_cpp(session, design="design.main", top="top", output=work / name, overwrite=True,
                         inspection_artifacts=inspection)
        complete, lean = work / "default", work / "lean"
        manifest = json.loads((lean / "manifest.json").read_text())
        for name in ("grhsim.txt", "code-map.json"):
            self.assertTrue((complete / name).is_file())
            self.assertFalse((lean / name).exists())
        self.assertNotIn("code_map", manifest)
        for name in (*manifest["sources"], "grhsim_top.hpp", "Makefile",
                     "activation-stats.json", "commit-stats.json", "private-mux-stats.json"):
            self.assertEqual((complete / name).read_bytes(), (lean / name).read_bytes(), name)

    def test_retired_api_is_absent(self):
        for name in ("lower_grhsim", "run_grhsim_pass", "run_grhsim_pipeline", "load_grhsim", "store_grhsim"):
            self.assertFalse(hasattr(wolvrix.Session, name), name)
        self.assertFalse(hasattr(wolvrix, "list_grhsim_passes"))
        for name in ("session_lower_grhsim", "session_run_grhsim_pass", "session_load_grhsim",
                     "session_store_grhsim", "list_grhsim_passes"):
            self.assertFalse(hasattr(wolvrix._native, name), name)

    def test_real_frontend_and_checkpoint_restarts(self):
        WORK.mkdir(parents=True, exist_ok=True)
        source = WORK / "fixture.sv"
        source.write_text("""module flow_top(input logic clk, reset_n, gate, en,
    input logic [2:0] addr, input logic [7:0] data,
    output logic [7:0] qout, mout, shadowout);
logic [7:0] q = 8'd5;
logic [7:0] mem [0:3];
logic [7:0] shadow [0:3];
initial begin
    for (integer i=0; i<4; i=i+1) begin mem[i]=8'd1; shadow[i]=8'd0; end
end
wire gated = clk & gate;
always @(posedge gated or negedge reset_n)
    if (!reset_n) q <= 8'd18; else if (en) q <= data;
always @(posedge clk) if (en) begin
    mem[addr] <= data;
    shadow[addr] <= mem[addr];
end
assign qout = q;
assign mout = mem[addr];
assign shadowout = shadow[addr];
endmodule
""")
        options = FlowOptions(max_supernode_nodes=4)
        checkpoints = {}
        checkpoint_stages = []
        with wolvrix.Session() as session:
            session.diagnostics_raise_min_level = "none"
            checked(session.read_sv(str(source), out_design="design.main", slang_args=["--top", "flow_top"]), "ingest fixture")
            for name, pass_options in GRH_PIPELINE:
                checked(session.run_pass(name, design="design.main", **pass_options), name)
            self.assertNotIn("grhsim.stage", session.graph_metadata(design="design.main")["metadata"])

            def checkpoint(stage):
                checkpoint_stages.append(stage)
                path = WORK / f"{stage}.json"
                store_checkpoint(session, path, design="design.main", top="flow_top")
                checkpoints[stage] = path

            finish_simulation_graph(session, design="design.main", top="flow_top", options=options, checkpoint=checkpoint)
            self.assertEqual(checkpoint_stages, list(STAGES))
            self.assertEqual(session.kind("design.main"), "design")
            self.assertFalse(any(session.kind(key) == "grhsim-model" for key in session.keys()))

        final = checkpoints["commit-partitioned"].read_bytes()
        # The old pre-Compute stage stored writers under a singleton Commit
        # owner. Those writers still take part in Activity partitioning on replay.
        legacy = json.loads(checkpoints["event-output-split"].read_bytes())
        graph = legacy["graphs"][0]
        graph["metadata"]["grhsim.computeCommitSplit"] = {"t": "bool", "v": True}
        writers = [op for op in graph["ops"] if op["kind"].startswith("grhsim.registerWrite")]
        self.assertTrue(writers)
        for op in writers:
            op["attrs"]["grhsim.partition"]["vs"] = ["commit"]
        legacy_path = WORK / "legacy-compute-commit-split.json"
        legacy_path.write_text(json.dumps(legacy))
        with wolvrix.Session() as session:
            checked(session.read_json_file(str(legacy_path), out_design="design.main"),
                    "load legacy compute/commit checkpoint")
            with mock.patch("grhsim_flow.run_pass", wraps=run_pass) as passes:
                finish_simulation_graph(session, design="design.main", top="flow_top", options=options)
            self.assertEqual([call.args[1] for call in passes.call_args_list],
                             ["activity-partition", "split-compute-commit"])
            rewritten = WORK / "legacy-compute-commit-split-resumed.json"
            store_checkpoint(session, rewritten, design="design.main", top="flow_top")
            self.assertEqual(rewritten.read_bytes(), final)

        for stage, path in checkpoints.items():
            graph = json.loads(path.read_bytes())["graphs"][0]
            self.assertNotIn("grhsim.stage", graph.get("metadata", {}))
            if stage == "converted":
                self.assertFalse(any("grhsim.partition" in op.get("attrs", {}) for op in graph["ops"]))
            if stage == "event-output-split":
                self.assertTrue(all(op["attrs"]["grhsim.partition"]["vs"][0] in ("event", "compute", "output")
                                    for op in graph["ops"] if "grhsim.partition" in op.get("attrs", {})))
            with wolvrix.Session() as session:
                session.diagnostics_raise_min_level = "none"
                checked(session.read_json_file(str(path), out_design="design.main"), "reload checkpoint")
                bad = WORK / "missing-schedule"
                if bad.exists():
                    shutil.rmtree(bad)
                diagnostics = session.emit_grhsim_cpu_st_cpp(design="design.main", output=str(bad))
                self.assertTrue(any(entry.get("kind") == "error" for entry in diagnostics))
                self.assertFalse(bad.exists())
                resume_options = options if stage != "commit-partitioned" else None
                resumed_stages = []
                finish_simulation_graph(session, design="design.main", top="flow_top", options=resume_options,
                                        checkpoint=resumed_stages.append)
                if stage == "converted":
                    self.assertEqual(resumed_stages, list(STAGES))
                rewritten = WORK / f"{stage}-resumed.json"
                store_checkpoint(session, rewritten, design="design.main", top="flow_top")
                if stage in ("activity-partitioned", "commit-partitioned"):
                    self.assertEqual(rewritten.read_bytes(), final)
                for budget in (16, 1024):
                    case = WORK / f"{stage}-b{budget}"
                    case.mkdir(exist_ok=True)
                    emit_cpp(session, design="design.main", top="flow_top", output=case / "model", overwrite=True,
                             max_function_lines=budget, max_tu_bytes=4096)
                    self.write_driver(case)
                    manifest = json.loads((case / "model/manifest.json").read_bytes())
                    identity = json.loads((case / "model/generation-identity.json").read_bytes())
                    self.assertEqual(identity["kind"], "api-emit")
                    self.assertTrue(identity["loaded_libraries"])
                    self.assertEqual(identity["emit"]["options"]["max_function_lines"], budget)
                    self.assertEqual(identity["generated"], generated_identity(case / "model"))
                    self.assertLessEqual(max(fn["lines"] for fn in manifest["functions"]), budget)
                    graph_ops = json.loads(rewritten.read_bytes())["graphs"][0]["ops"]
                    supernodes = {tuple(op["attrs"]["grhsim.partition"]["vs"][:2]) for op in graph_ops
                                  if op.get("attrs", {}).get("grhsim.partition", {}).get("vs", [])[:1] == ["compute"]}
                    leaves = {tuple(op["attrs"]["grhsim.partition"]["vs"]) for op in graph_ops
                              if "grhsim.partition" in op.get("attrs", {})}
                    self.assertEqual({tuple(fn["partition"]) for fn in manifest["compute_functions"]}, supernodes)
                    self.assertEqual(manifest["virtual_partition_count"], len(leaves))
                    origin = build_grh_manifest(rewritten, json.loads(rewritten.read_bytes()),
                                                case / "model/manifest.json", op_level=True)
                    self.assertEqual(len(origin["supernodes"]), len(manifest["compute_functions"]))
                    self.assertTrue(all(entry["partition"] == manifest["compute_functions"][entry["ordinal"]]["partition"]
                                        for entry in origin["supernodes"]))
                    if manifest["compute_functions"]:
                        manifest["compute_functions"][0]["operation_symbols"].append("missing-operation")
                        corrupted = case / "stale-manifest.json"
                        corrupted.write_text(json.dumps(manifest))
                        with self.assertRaisesRegex(ValueError, "Unknown/duplicate"):
                            build_grh_manifest(rewritten, json.loads(rewritten.read_bytes()), corrupted)
                # Failed replacement must preserve a reviewable previous model.
                destination = WORK / f"{stage}-b16/model"
                header = (destination / "grhsim_flow_top.hpp").read_bytes()
                identity = (destination / "generation-identity.json").read_bytes()
                with self.assertRaises(RuntimeError):
                    emit_cpp(session, design="design.main", top="flow_top", output=destination, overwrite=True,
                             max_function_lines=4)
                self.assertEqual((destination / "grhsim_flow_top.hpp").read_bytes(), header)
                self.assertEqual((destination / "generation-identity.json").read_bytes(), identity)

        cases = [f"{stage}-b{budget}" for stage in STAGES for budget in (16, 1024)]
        cases.append("firrtl-node-annotations")
        make = ".PHONY: run " + " ".join(cases) + "\nrun: " + " ".join(cases) + "\n"
        for case in cases:
            make += f"{case}:\n\t$(MAKE) -C {case} -f run.mk run\n"
        (WORK / "Makefile").write_text(make)

    @staticmethod
    def write_driver(case, *, driver_text=None, top="flow_top"):
        (case / "driver.cpp").write_text(driver_text if driver_text is not None else r'''#include "model/grhsim_flow_top.hpp"
#include <array>
#include <cassert>
#include <cstdio>
int main() {
    GrhSIM_flow_top model;
    for (unsigned epoch=0; epoch<3; ++epoch) {
        model.init();
        std::array<unsigned,4> mem{1,1,1,1}, shadow{};
        unsigned q=5;
        bool oldClk=false, oldGated=false, oldReset=false;
        for (unsigned step=0; step<80; ++step) {
            const bool clk=step%2, gate=(step/7)%2, reset=step%13!=5, en=step%5!=3;
            const unsigned addr=step%7, data=step*17%256;
            const bool gated=clk && gate;
            if ((!oldGated && gated) || (oldReset && !reset)) {
                if (!reset) q=18; else if(en) q=data;
            }
            if (!oldClk && clk && en && addr<4) { shadow[addr]=mem[addr]; mem[addr]=data; }
            model.clk=clk; model.gate=gate; model.reset_n=reset; model.en=en; model.addr=addr; model.data=data;
            model.eval();
            if (model.qout!=q || model.mout!=(addr<4?mem[addr]:0) || model.shadowout!=(addr<4?shadow[addr]:0)) {
                std::fprintf(stderr,"epoch=%u step=%u actual=%u,%u,%u expected=%u,%u,%u\n",epoch,step,
                    model.qout,model.mout,model.shadowout,q,addr<4?mem[addr]:0,addr<4?shadow[addr]:0); return 1;
            }
            const auto before=model.perf_counters().totalRoundCount;
            model.eval();
            assert(model.qout==q && model.mout==(addr<4?mem[addr]:0));
            assert(model.perf_counters().totalRoundCount==before+1);
            oldClk=clk; oldGated=gated; oldReset=reset;
        }
    }
}
''')
        (case / "run.mk").write_text("""CXX := clang++
CXXFLAGS := -std=c++20 -O1 -fno-strict-aliasing -DWOLVRIX_GRHSIM_PERF=1
model/libgrhsim_flow_top.a: model/Makefile
	$(MAKE) -C model CXX='$(CXX)' CXXFLAGS='$(CXXFLAGS)'
driver: driver.cpp model/libgrhsim_flow_top.a
	$(CXX) $(CXXFLAGS) $< model/libgrhsim_flow_top.a -o $@
run: driver
	./driver
.PHONY: run
""".replace("grhsim_flow_top", f"grhsim_{top}"))


if __name__ == "__main__":
    unittest.main()

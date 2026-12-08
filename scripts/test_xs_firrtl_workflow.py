"""Validate the explicit mixed input route and its dependency boundary."""

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from xs_firrtl_inputs import create_manifest, read_source_manifest
from xs_grh import GRH_PIPELINE, firrtl_canonical_pipeline, firrtl_grh_pipeline

ROOT = Path(__file__).resolve().parents[1]


class XsFirrtlWorkflowTests(unittest.TestCase):
    def setUp(self):
        (ROOT / "ptmp").mkdir(exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(prefix="xs-firrtl-", dir=ROOT / "ptmp")
        self.addCleanup(self.temp.cleanup)
        self.work = Path(self.temp.name)
        self.firrtl = self.work / "SimTop.fir"
        self.firrtl.write_text("FIRRTL version 6.0.0\ncircuit SimTop :\n  public module SimTop :\n    skip\n")

    def test_firrtl_pipeline_inserts_array_passes(self):
        names = [name for name, _ in firrtl_grh_pipeline(GRH_PIPELINE)]
        self.assertEqual(names.count("remove-singleton-state-axis"), 1)
        self.assertEqual(names.count("split-static-array"), 1)
        self.assertEqual(names[names.index("hier-flatten") + 1], "remove-singleton-state-axis")
        self.assertEqual(names[names.index("comb-loop-elim") + 1], "split-static-array")
        with self.assertRaisesRegex(ValueError, "no comb-loop-elim"):
            firrtl_grh_pipeline([("hier-flatten", {})])
        with self.assertRaisesRegex(ValueError, "no hier-flatten"):
            firrtl_grh_pipeline([("comb-loop-elim", {})])

    def test_explicit_sources_and_policies(self):
        sv = self.work / "Helper.sv"
        sv.write_text("module Helper; endmodule\n")
        manifest = create_manifest(self.firrtl, top="SimTop", sv_sources=[sv],
            include_dirs=[self.work], defines=["DIFFTEST"], init_policy="zero")
        path = self.work / "sources.json"
        path.write_text(json.dumps(manifest))
        request = read_source_manifest(path, "SimTop")
        self.assertEqual([s["language"] for s in request["sources"]], ["firrtl", "sv"])
        self.assertEqual(request["firrtl_options"]["init_policy"], "zero")
        self.assertTrue(request["firrtl_options"]["node_annotations"])
        self.assertEqual(request["slang_args"], ["-I", str(self.work), "-D", "DIFFTEST"])
        with self.assertRaisesRegex(ValueError, "top differs"):
            read_source_manifest(path, "Other")
        with self.assertRaisesRegex(ValueError, "duplicate"):
            create_manifest(self.firrtl, top="SimTop", sv_sources=[sv, sv])

    def test_disabled_node_annotations_round_trip(self):
        manifest = create_manifest(self.firrtl, top="SimTop", node_annotations=False)
        path = self.work / "sources.json"
        path.write_text(json.dumps(manifest))
        request = read_source_manifest(path, "SimTop")
        self.assertIs(request["firrtl_options"]["node_annotations"], False)
        self.assertEqual(request["firrtl_options"]["init_policy"], "unknown")
        self.assertEqual(request["firrtl_options"]["invalid_policy"], "unknown")

    def test_lower_threads_is_published_in_manifest(self):
        manifest = create_manifest(self.firrtl, top="SimTop", lower_threads=4)
        self.assertEqual(manifest["firrtl_options"]["lower_threads"], 4)
        with self.assertRaisesRegex(ValueError, "positive integer"):
            create_manifest(self.firrtl, top="SimTop", lower_threads=0)
        with self.assertRaisesRegex(ValueError, "positive integer"):
            create_manifest(self.firrtl, top="SimTop", lower_threads=True)

    def test_prepared_ingest_request_rejects_mismatches_before_generation(self):
        other = self.work / "Other.fir"
        other.write_text(self.firrtl.read_text())
        for name, changes, overrides, expected in (
            ("top", {"tops": ["Other"]}, [], "top differs"),
            ("input", {}, [f"XS_FIRRTL_INPUT={other}"], "source differs"),
            ("missing", {"sources": [{"language": "firrtl", "path": str(self.work / "missing.fir")}]},
             [], "mixed input not found"),
            ("policy", {"firrtl_options": {"invalid_policy": "other"}}, [],
             "invalid_policy must be unknown or zero"),
        ):
            with self.subTest(name=name):
                request = self.work / f"request-{name}.json"
                request.write_text(json.dumps({**create_manifest(self.firrtl, top="SimTop"), **changes}))
                flow = self.work / name
                flow.mkdir()
                stale = flow / "sources.json"
                stale.write_text("stale output must not permit generation\n")
                environment = {**os.environ, "WOLF_ENV_SOURCED": "1", "MAKEFLAGS": ""}
                environment.pop("XS_FIRRTL_INPUT", None)
                result = subprocess.run(["make", "--no-print-directory", "xs_firrtl_inputs",
                    "SKIP_PY_INSTALL=1", f"PYTHON={sys.executable}",
                    f"XS_FIRRTL_SOURCES_MANIFEST={request}", f"XS_FIRRTL_BUILD={flow}",
                    *overrides], cwd=ROOT, env=environment,
                    text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=30)
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn(expected, result.stdout)
                self.assertEqual(stale.read_text(), "stale output must not permit generation\n")

    def test_legacy_ingest_policy_defaults_and_override_remain_supported(self):
        for policy in (None, "zero"):
            with self.subTest(policy=policy):
                environment = {**os.environ, "WOLF_ENV_SOURCED": "1", "MAKEFLAGS": ""}
                environment.pop("XS_FIRRTL_INVALID_POLICY", None)
                environment.pop("XS_FIRRTL_SOURCES_MANIFEST", None)
                if policy:
                    environment["XS_FIRRTL_INVALID_POLICY"] = policy
                output = self.work / (policy or "default") / "sources.json"
                result = subprocess.run(["make", "--no-print-directory", "xs_firrtl_inputs",
                    f"XS_FIRRTL_INPUT={self.firrtl}", f"XS_FIRRTL_MANIFEST={output}",
                    "XS_FIRRTL_SV_SOURCES=", f"PYTHON={sys.executable}"],
                    cwd=ROOT, env=environment, text=True, stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT, timeout=30)
                self.assertEqual(result.returncode, 0, result.stdout)
                self.assertEqual(read_source_manifest(output, "SimTop")
                                 ["firrtl_options"]["invalid_policy"], policy or "unknown")

    def test_prepared_ingest_request_selects_harness_firrtl(self):
        request = self.work / "request.json"
        request.write_text(json.dumps(create_manifest(self.firrtl, top="SimTop",
                                                      invalid_policy="zero")))
        xs = self.work / "xiangshan"
        (xs / "difftest").mkdir(parents=True)
        (xs / "difftest/Makefile").write_text("# mock harness\n")
        generated = self.work / "generated-src"
        generated.mkdir()
        (generated / "difftest-state.h").write_text("// mock state\n")
        flow = self.work / "flow"
        environment = {**os.environ, "WOLF_ENV_SOURCED": "1", "MAKEFLAGS": ""}
        environment.pop("XS_FIRRTL_INPUT", None)
        result = subprocess.run(["make", "--no-print-directory", "xs_firrtl_harness_inputs",
            f"PYTHON={sys.executable}", f"XS_ROOT={xs}", f"XS_FIRRTL_BUILD={flow}",
            f"XS_FIRRTL_SOURCES_MANIFEST={request}",
            f"XS_FIRRTL_RTL_BUILD={self.work / 'must-not-generate'}",
            f"XS_FIRRTL_HARNESS_SOURCE={generated}"], cwd=ROOT, env=environment,
            text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout)
        identity = json.loads((flow / "harness-inputs/build-identity.json").read_text())
        self.assertEqual(identity["firrtl"]["path"], str(self.firrtl))
        self.assertEqual(identity["firrtl"]["identity"]["sha256"],
                         hashlib.sha256(self.firrtl.read_bytes()).hexdigest())
        self.assertFalse((self.work / "must-not-generate").exists())

    def test_prebuilt_firrtl_needs_no_generated_sv(self):
        unused = self.work / "unused-rtl"
        result = subprocess.run(["make", "--no-print-directory", "xs_firrtl_inputs",
            f"XS_FIRRTL_INPUT={self.firrtl}", f"XS_FIRRTL_BUILD={self.work / 'flow'}",
            f"XS_RTL_BUILD={unused}", f"PYTHON={sys.executable}"], cwd=ROOT,
            env={**os.environ, "WOLF_ENV_SOURCED": "1", "MAKEFLAGS": ""},
            text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertFalse(unused.exists())
        manifest = json.loads((self.work / "flow/sources.json").read_text())
        self.assertEqual(len(manifest["sources"]), 2)
        self.assertEqual(manifest["sources"][0]["path"], str(self.firrtl))
        self.assertEqual(manifest["sources"][1], {"language": "sv", "unit": "helpers",
            "path": str(ROOT / "testcase/xiangshan/difftest/src/test/vsrc/common/SimJTAG.v")})
        self.assertIs(manifest["firrtl_options"]["node_annotations"], True)
        self.assertEqual(manifest["firrtl_options"]["lower_threads"], 1)
        result = subprocess.run(["make", "--no-print-directory", "xs_firrtl_inputs",
            f"XS_FIRRTL_INPUT={self.firrtl}", f"XS_FIRRTL_BUILD={self.work / 'flow-off'}",
            f"XS_RTL_BUILD={unused}", "XS_FIRRTL_NODE_ANNOTATIONS=off",
            "XS_FIRRTL_LOWER_THREADS=4",
            f"PYTHON={sys.executable}"], cwd=ROOT,
            env={**os.environ, "WOLF_ENV_SOURCED": "1", "MAKEFLAGS": ""},
            text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.assertEqual(result.returncode, 0, result.stdout)
        disabled = json.loads((self.work / "flow-off/sources.json").read_text())
        self.assertIs(disabled["firrtl_options"]["node_annotations"], False)
        self.assertEqual(disabled["firrtl_options"]["lower_threads"], 4)

    def test_chisel_generation_uses_firrtl_target(self):
        xs = self.work / "xiangshan"
        xs.mkdir()
        (xs / "Makefile").write_text(""".PHONY: sim-verilog
sim-verilog:
	test '$(CHISEL_TARGET)' = chirrtl
	test '$(RTL_SUFFIX)' = fir
	test -z '$(FIRTOOL)'
	test -z '$(PRESERVE_AGGREGATE)'
	mkdir -p '$(BUILD_DIR)/rtl'
	printf 'FIRRTL version 6.0.0\\ncircuit SimTop :\\n  public module SimTop :\\n    skip\\n' > '$(BUILD_DIR)/rtl/SimTop.fir'
""")
        generated = self.work / "chisel"
        command = ["make", "--no-print-directory", "xs_firrtl_inputs",
            f"XS_ROOT={xs}", f"XS_FIRRTL_RTL_BUILD={generated}",
            f"XS_FIRRTL_BUILD={self.work / 'flow'}", f"XS_LOG_DIR={self.work / 'logs'}",
            "XS_FIRRTL_SV_SOURCES=", f"PYTHON={sys.executable}"]
        result = subprocess.run(command, cwd=ROOT,
            env={**os.environ, "WOLF_ENV_SOURCED": "1", "MAKEFLAGS": ""},
            text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertTrue((generated / "rtl/SimTop.fir").is_file())
        self.assertFalse(list(generated.rglob("*.sv")))
        self.assertFalse(list(generated.rglob("*.v")))
        result = subprocess.run(command, cwd=ROOT,
            env={**os.environ, "WOLF_ENV_SOURCED": "1", "MAKEFLAGS": ""},
            text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("test 'chirrtl' = chirrtl", result.stdout)

    def test_missing_default_helper_rejects_manifest(self):
        xs = self.work / "xiangshan"
        xs.mkdir()
        result = subprocess.run(["make", "--no-print-directory", "xs_firrtl_inputs",
            f"XS_ROOT={xs}", f"XS_FIRRTL_INPUT={self.firrtl}",
            f"XS_FIRRTL_BUILD={self.work / 'flow'}", f"PYTHON={sys.executable}"], cwd=ROOT,
            env={**os.environ, "WOLF_ENV_SOURCED": "1", "MAKEFLAGS": ""},
            text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("SV resource not found:", result.stdout)
        self.assertIn("SimJTAG.v", result.stdout)
        self.assertFalse((self.work / "flow/sources.json").exists())

    def test_reference_build_propagates_failure(self):
        xs = self.work / "xiangshan"
        harness = xs / "difftest"
        harness.mkdir(parents=True)
        (harness / "Makefile").write_text(".PHONY: emu\nemu:\n\t@echo mock-reference-build-failure\n\t@false\n")
        generated = xs / "build/generated-src"
        generated.mkdir(parents=True)
        (generated / "DifftestMacros.svh").write_text("// mock macros\n")
        rtl = self.work / "rtl"
        (rtl / "rtl").mkdir(parents=True)
        (rtl / "rtl/SimTop.sv").write_text("module SimTop; endmodule\n")
        (rtl / "time.log").write_text("firtool -O=release\nExit status: 0\n")
        result = subprocess.run(["make", "--no-print-directory", "xs_ref_emu",
            f"XS_ROOT={xs}", f"XS_REF_RTL_BUILD={rtl}", f"XS_REF_BUILD={self.work / 'ref'}",
            f"XS_LOG_DIR={self.work / 'logs'}"], cwd=ROOT,
            env={**os.environ, "WOLF_ENV_SOURCED": "1", "MAKEFLAGS": ""},
            text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.assertIn("mock-reference-build-failure", result.stdout)
        self.assertNotEqual(result.returncode, 0, result.stdout)

    def test_pipeline_manifest_matches_retained_grh_stages(self):
        flow = self.work / "flow"
        result = subprocess.run(["make", "--no-print-directory", "xs_firrtl_pipeline_manifest",
            f"XS_FIRRTL_INPUT={self.firrtl}", f"XS_FIRRTL_BUILD={flow}",
            "XS_FIRRTL_SV_SOURCES=", f"PYTHON={sys.executable}"], cwd=ROOT,
            env={**os.environ, "WOLF_ENV_SOURCED": "1", "MAKEFLAGS": ""},
            text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout)
        pipeline = json.loads((flow / "pipeline-manifest.json").read_text())
        self.assertEqual(pipeline["stages"],
                         ["ingest-firrtl", *(name for name, _ in firrtl_canonical_pipeline())])


if __name__ == "__main__":
    unittest.main()

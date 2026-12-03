import json
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

from grhsim_cpu_profile import phase_category, read_profile, symbols, validate_model


class ProfileReaderTests(unittest.TestCase):
    def profile(self):
        # Two stacks with distinct leaf PCs: parent PCs must not add flat samples.
        words = (0, 3, 0, 5025, 0, 7, 2, 0x8123, 0x8456, 11, 1, 0x8567, 0, 1, 0)
        return struct.pack("<15Q", *words) + b"8000-9000 r-xp 00000000 00:01 1 /model\n"

    def test_flat_weight_and_mapping(self):
        period, records, maps = read_profile(self.profile())
        self.assertEqual(period, 5025)
        self.assertEqual(records, [(7, 0x8123), (11, 0x8567)])
        self.assertEqual(sum(count for count, _ in records), 18)
        self.assertEqual(maps, [(0x8000, 0x9000, "r-xp", 0, "/model")])
        _, stacks, _ = read_profile(self.profile(), keep_stacks=True)
        self.assertEqual(stacks, [(7, (0x8123, 0x8456)), (11, (0x8567,))])

    def test_reject_incomplete_or_unsupported(self):
        data = self.profile()
        for bad in (data[:20], data[:80], data[:120], b"bad!!!!!" + data[8:],
                    data[:120] + b"not a mapping\n"):
            with self.subTest(size=len(bad)), self.assertRaises(ValueError):
                read_profile(bad)

    def test_five_phase_function_categories(self):
        cases = {
            "GrhSIM_SimTop::p_input()": "input",
            "GrhSIM_SimTop::p_event_chunk3(GrhSIM_SimTop::Frame&)": "event",
            "GrhSIM_SimTop::p_compute()": "compute_schedule",
            "GrhSIM_SimTop::compute_active_batch_9_chunk1(GrhSIM_SimTop::Frame&)": "compute_schedule",
            "GrhSIM_SimTop::sn_42()": "compute_supernode",
            "GrhSIM_SimTop::sn_42_chunk1(GrhSIM_SimTop::Frame&)": "compute_supernode",
            "GrhSIM_SimTop::p_commit()": "commit_schedule",
            "GrhSIM_SimTop::commit_block_8(bool*)": "commit_block",
            "GrhSIM_SimTop::commit_block_8_chunk2(GrhSIM_SimTop::Frame&)": "commit_block",
            "GrhSIM_SimTop::p_nba_chunk1(GrhSIM_SimTop::Frame&)": "nba_schedule",
            "GrhSIM_SimTop::nba_block_8_chunk2(GrhSIM_SimTop::Frame&)": "nba_block",
            "GrhSIM_SimTop::p_output()": "output",
            "GrhSIM_SimTop::output_task_10()": "output",
            "GrhSIM_SimTop::init_chunk9()": "initialization",
            "GrhSIM_SimTop::eval()": "evaluator",
            "grhsim_helper()": "main_other",
        }
        for name, expected in cases.items():
            with self.subTest(name=name):
                self.assertEqual(phase_category(name), expected)

    def test_data_segment_offset_does_not_invalidate_code_mapping(self):
        headers = ("  LOAD 0x000000 0x000000 0x000000 0x010000 0x010000 R 0x1000\n"
                   "  LOAD 0x018000 0x018000 0x018000 0x010000 0x010000 R E 0x1000\n"
                   "  LOAD 0x033c18 0x034c18 0x034c18 0x001000 0x001000 RW 0x1000\n")
        with patch("grhsim_cpu_profile.subprocess.check_output", side_effect=[
                headers, "0000000000018000 0000000000000020 T GrhSIM_top::eval()\n"]):
            self.assertEqual(symbols(Path("/model")), {0x18000: (0x20, "GrhSIM_top::eval()")})
        with patch("grhsim_cpu_profile.subprocess.check_output", return_value=headers.replace(
                "0x018000 0x018000", "0x018000 0x019000", 1)):
            with self.assertRaisesRegex(ValueError, "unsupported ELF"):
                symbols(Path("/model"))

    def test_model_manifest_replaces_single_source_assumption(self):
        work = Path(__file__).resolve().parents[1] / "ptmp/remove-grhsim-ir/profile-tests"
        work.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=work) as directory:
            path = Path(directory)
            manifest = path / "manifest.json"
            for publish_phase in ("p_commit", "p_nba"):
                with self.subTest(publish_phase=publish_phase):
                    phases = ("p_input", "p_event", "p_compute", publish_phase, "p_output")
                    manifest.write_text(json.dumps({"emitter": "grhsim-cpu-st-cpp",
                                                    "functions": [{"name": name} for name in phases],
                                                    "compute_functions": []}))
                    validate_model(path)
                    validate_model(path / "grhsim_SimTop_tu0.cpp")
            manifest.write_text(json.dumps({"emitter": "grhsim-cpu-st-cpp"}))
            with self.assertRaisesRegex(ValueError, "incomplete"):
                validate_model(path)


if __name__ == "__main__":
    unittest.main()

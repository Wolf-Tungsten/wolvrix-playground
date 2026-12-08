import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tools.bpu import compare_unit


class ResumeUnitTimingTests(unittest.TestCase):
    def test_incomplete_pair_preserves_both_sides_and_complete_pairs_stay_put(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            for mode in ('rtl', 'cpp'):
                for label in ('pair01', 'pair02'):
                    sample = work / mode / label
                    sample.mkdir(parents=True)
                    (sample / 'command.json').touch()
                    if mode == 'rtl' or label == 'pair01':
                        (sample / 'result.json').touch()
            for label in ('pair01', 'pair02'):
                compare_unit.preserve_partial_pair(work, label, 'resume-123')
            for mode in ('rtl', 'cpp'):
                self.assertTrue((work/mode/'pair01/result.json').exists())
                self.assertFalse((work/mode/'pair02').exists())
                self.assertTrue((work/mode/'pair02-before-resume-123/command.json').exists())
            self.assertTrue((work/'rtl/pair02-before-resume-123/result.json').exists())

    def test_missing_previous_cpp_sample_restarts_the_whole_group(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            for mode in ('rtl', 'cpp'):
                sample = work/mode/'pair01'
                sample.mkdir(parents=True)
                (sample/'result.json').touch()
            compare_unit.preserve_partial_pair(work, 'pair01', 'retry', ('rtl', 'cpp-before', 'cpp'))
            for mode in ('rtl', 'cpp'):
                self.assertFalse((work/mode/'pair01').exists())
                self.assertTrue((work/mode/'pair01-before-retry/result.json').exists())

    def test_resume_creates_a_new_pinned_prefault(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            first = work / 'runtime'
            first.mkdir()
            old = first/'manifest.json'
            old.write_text('old evidence')
            def generate_plan(binary, ref, image, runtime, cpu, node, env):
                self.assertEqual((cpu, node), (96, 1))
                return {'directory': str(runtime)}

            def prefault(command, **kwargs):
                self.assertEqual(command[:len(compare_unit.PIN)], compare_unit.PIN)
                runtime = Path(json.loads(command[-1].read_text())['directory'])
                runtime.mkdir()
                (runtime/'manifest.json').write_text('{"status":"pass"}')

            with patch.object(compare_unit, 'runtime_plan', side_effect=generate_plan), \
                 patch.object(compare_unit.subprocess, 'run', side_effect=prefault):
                runtime, plan, _ = compare_unit.stage(work, work/'binary', work/'image', 'resume-123')
            self.assertEqual(plan['status'], 'pass')
            self.assertNotEqual(runtime, first)
            self.assertEqual(old.read_text(), 'old evidence')

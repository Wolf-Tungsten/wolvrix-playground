import unittest

from tools.bpu.compare_system import native_statistics


class NativeStatisticsTests(unittest.TestCase):
    def test_host_and_external_wall_medians_use_seconds(self):
        baseline = [
            {'host_ms': 90000, 'external_wall_s': 90.25},
            {'host_ms': 92000, 'external_wall_s': 92.25},
        ]
        candidate = [
            {'host_ms': 80000, 'external_wall_s': 80.75},
            {'host_ms': 82000, 'external_wall_s': 82.75},
        ]
        stats = native_statistics({'rtl-no-probes': baseline, 'cpp': candidate})['rtl-no-probes']
        self.assertEqual(stats['host_ms']['baseline_s_median'], 91)
        self.assertEqual(stats['host_ms']['candidate_s_median'], 81)
        self.assertEqual(stats['external_wall_s']['baseline_s_median'], 91.25)
        self.assertEqual(stats['external_wall_s']['candidate_s_median'], 81.75)

    def test_incomplete_pairs_are_rejected(self):
        with self.assertRaises(ValueError):
            native_statistics({'rtl': [{'host_ms': 90000, 'external_wall_s': 90.25}], 'cpp': []})

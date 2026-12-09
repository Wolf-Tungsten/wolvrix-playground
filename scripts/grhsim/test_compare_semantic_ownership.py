import contextlib
import io
from pathlib import Path
import tempfile
import unittest

from compare_semantic_ownership import HEADER, main


class CompareSemanticOwnershipTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.directory = Path(work.name)
        self.rows = (
            b"2\t2\texpression\ta3\texpression\t0",
            b"4\t2\texpression\ta3\texpression\t0",
            b"7\t7\texpression\ta3\texpression\t0",
            b"8\t0\tunscheduled\t-\tunscheduled\t0",
        )

    def run_compare(self, right_rows, *args):
        left = self.directory / "left.tsv"
        right = self.directory / "right.tsv"
        left.write_bytes(b"\n".join((HEADER, *self.rows, b"")))
        right.write_bytes(b"\n".join((HEADER, *right_rows, b"")))
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            status = main([str(left), str(right), *args])
        return status, output.getvalue()

    def test_identical_sidecars_report_zero_differences(self):
        status, output = self.run_compare(self.rows)
        self.assertEqual(status, 0)
        self.assertEqual(output, "compared_operations=4\nmismatching_operations=0\n")

    def test_changed_owner_reports_one_difference(self):
        changed = (*self.rows[:1], self.rows[1].replace(b"4\t2\t", b"4\t7\t"), *self.rows[2:])
        status, output = self.run_compare(changed)
        self.assertEqual(status, 1)
        self.assertIn("compared_operations=4\nmismatching_operations=1\n", output)
        self.assertIn("4\t2\texpression\t7\texpression\n", output)

    def test_missing_operations_are_counted_once_and_examples_are_capped(self):
        added = b"3\t2\texpression\ta3\texpression\t0"
        changed = (self.rows[0], added, *self.rows[2:])
        status, output = self.run_compare(changed, "--examples", "1")
        self.assertEqual(status, 1)
        self.assertIn("compared_operations=5\nmismatching_operations=2\n", output)
        self.assertTrue(output.endswith("3\t-\tmissing\t2\texpression\n"))


if __name__ == "__main__":
    unittest.main()

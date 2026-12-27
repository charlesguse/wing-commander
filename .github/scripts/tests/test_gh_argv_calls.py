"""gh_argv_calls rejects a truncated or interleaved $GHLOG (Gate 12 harness)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import wc_shell_harness as harness  # noqa: E402


class GhArgvCalls(unittest.TestCase):
    def test_well_formed(self):
        self.assertEqual(harness.gh_argv_calls("2\0issue\0close\0" "1\0api\0"),
                         [["issue", "close"], ["api"]])

    def test_non_numeric_count(self):
        with self.assertRaises(ValueError):
            harness.gh_argv_calls("x\0issue\0")

    def test_negative_count(self):
        with self.assertRaises(ValueError):
            harness.gh_argv_calls("-1\0issue\0")

    def test_count_beyond_remaining(self):
        with self.assertRaises(ValueError):
            harness.gh_argv_calls("3\0issue\0")


if __name__ == "__main__":
    unittest.main()

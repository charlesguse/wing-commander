"""The audit's window log keeps a commit whose name holds a tab or U+2028 (Maintenance backlog bl-615e2b70)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import wc_merge_evidence as wme  # noqa: E402


class WindowLogNames(unittest.TestCase):
    def test_tab_and_line_separator_names_survive(self):
        text = "\0".join(["a" * 40, "a\tb c", "d\te", "2026-01-01T00:00:00+00:00",
                          "b" * 40, "x", "y", "2026-01-02T00:00:00+00:00"]) + "\0"
        commits = wme.parse_window_log(text)
        self.assertEqual(len(commits), 2)
        self.assertEqual(commits[0]["author"], "a\tb c")
        self.assertEqual(commits[0]["committer"], "d\te")
        self.assertEqual(commits[1]["sha"], "b" * 40)

    def test_empty(self):
        self.assertEqual(wme.parse_window_log(""), [])


if __name__ == "__main__":
    unittest.main()

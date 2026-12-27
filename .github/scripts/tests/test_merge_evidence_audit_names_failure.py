"""The audit command names any failure with an ::error:: line before it
fails, so the run page says what broke (Maintenance backlog bl-27532ca5)."""
import contextlib
import io
import os
import sys
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
import wc_merge_evidence as wme  # noqa: E402


class AuditNamesFailure(unittest.TestCase):
    def test_failure_prints_error_line_and_still_raises(self):
        out = io.StringIO()
        with mock.patch.object(wme, "run_audit", side_effect=RuntimeError("git log of the window failed: boom")), \
                contextlib.redirect_stdout(out):
            with self.assertRaises(RuntimeError):
                wme.main(["audit", "--repo", "o/r", "--default-branch", "main"])
        self.assertIn("::error title=merge evidence audit failed::RuntimeError: git log of the window failed: boom",
                      out.getvalue())


if __name__ == "__main__":
    unittest.main()

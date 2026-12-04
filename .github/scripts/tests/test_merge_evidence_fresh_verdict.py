"""fresh_verdict() outcomes (specs/147-merge-verdict-check, data-model.md
"FreshVerdict result", FR-003, FR-012)."""
import os
import subprocess
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import wc_merge_evidence as wme  # noqa: E402

HEAD = "a" * 40
MOVED = "b" * 40


def verdict(head=HEAD, complete=True, first_unmet=None, not_read=None):
    return {"pr": 7, "head": head, "complete": complete, "first_unmet": first_unmet,
            "not_read": [] if complete else (not_read or ["something"])}


def run(record=None, current=HEAD, head=None, collect_error=None):
    def collect_pr(*_args):
        if collect_error:
            raise collect_error
        return {"number": 7, "read_at": "2026-12-04T00:00:00Z"}

    with mock.patch.object(wme, "evaluate", return_value=record), \
            mock.patch.object(wme, "validate_record", side_effect=lambda r: r), \
            mock.patch.object(wme, "_gh_json", return_value={"number": 7}):
        return wme.fresh_verdict("o/r", 7, "bot", head=head, collect_pr=collect_pr, head_now=lambda *_: current)


class FreshVerdict(unittest.TestCase):
    def test_pass(self):
        self.assertEqual(run(verdict())["outcome"], "pass")

    def test_unmet_names_first_unmet(self):
        result = run(verdict(first_unmet="round_clean"))
        self.assertEqual((result["outcome"], result["reason"]), ("unmet", "round_clean"))

    def test_incomplete_is_no_verdict(self):
        self.assertEqual(run(verdict(complete=False))["outcome"], "no-verdict")

    def test_unreadable_is_no_verdict(self):
        err = subprocess.CalledProcessError(1, "gh", "", "HTTP 502")
        self.assertEqual(run(collect_error=err)["outcome"], "no-verdict")

    def test_head_moved_is_no_verdict(self):
        result = run(verdict(), current=MOVED)
        self.assertEqual(result["outcome"], "no-verdict")
        self.assertIn("moved", result["reason"])

    def test_head_unreadable_is_no_verdict(self):
        self.assertEqual(run(verdict(), current=None)["outcome"], "no-verdict")

    def test_head_argument_mismatch_is_no_verdict(self):
        self.assertEqual(run(verdict(), head=MOVED)["outcome"], "no-verdict")

    def test_head_argument_match_passes(self):
        self.assertEqual(run(verdict(), head=HEAD)["outcome"], "pass")

    def test_own_status_never_counted_in_checks(self):
        rollup = [{"name": "lint", "status": "COMPLETED", "conclusion": "SUCCESS", "workflowName": "lint"},
                  {"context": wme.STATUS_CONTEXT, "state": "FAILURE", "startedAt": "2026-12-04T00:00:00Z"}]
        cond = wme._checks_condition(rollup, wme.RULE_ALL)
        self.assertNotIn("merge-evidence", cond["reason"])


if __name__ == "__main__":
    unittest.main()

"""The deterministic approval-point finding of a `final` round
(specs/151-gate-shared-reviewer-memory, FR-014, FR-007).
Run: python3 -I -m unittest discover -s .github/scripts/tests -p 'test_final_approval_point_finding.py'
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import wc_shared_review as sr  # noqa: E402


class ApprovalPointFinding(unittest.TestCase):
    def test_stable_id_and_open_while_failing(self):
        for round_no in (1, 2, 3):
            out = sr.apply_approval_point([], {"ok": False, "detail": "unrecoverable text"}, round_no)
            self.assertEqual([f["id"] for f in out], [sr.APPROVAL_POINT_ID])
            self.assertEqual(out[0]["status"], "upheld")
            self.assertTrue(out[0]["in_scope"])
            self.assertIn("unrecoverable text", out[0]["reason"])

    def test_passing_check_resolves(self):
        out = sr.apply_approval_point([], {"ok": True}, 2)
        self.assertEqual(out[0]["status"], "resolved")
        self.assertEqual(sr.open_set(out), [])

    def test_check_not_run_adds_nothing(self):
        self.assertEqual(sr.apply_approval_point([], None, 1), [])

    def test_agent_written_finding_under_the_id_is_discarded(self):
        agent = {"id": sr.APPROVAL_POINT_ID, "status": "dismissed", "title": "x"}
        out = sr.apply_approval_point([agent], {"ok": False}, 1)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["status"], "upheld")

    def test_text_unreadable_is_a_failure_not_a_pass(self):
        out = sr.apply_approval_point([], {"ok": None, "detail": "unreadable"}, 1)
        self.assertEqual(out[0]["status"], "upheld")


if __name__ == "__main__":
    unittest.main()

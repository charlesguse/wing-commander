"""Old-gate round records are a count, never memory
(specs/151-gate-shared-reviewer-memory, FR-010).
Run: python3 -I -m unittest discover -s .github/scripts/tests -p 'test_final_premove_records.py'
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import wc_convergence as cv  # noqa: E402
import wc_shared_review as sr  # noqa: E402

BOT = "app[bot]"


def old_comment(round_no, diff_fp=None):
    payload = {"round": round_no, "head_sha": "a" * 40,
               "findings": [{"fingerprint": "f", "title": "old", "file": "x.py"}]}
    if diff_fp:
        payload["diff_fp"] = diff_fp
    return {"body": cv.render_marker(cv.ROUND_MARKER, payload) if hasattr(cv, "render_marker")
            else "", "user": {"type": "Bot", "login": BOT}, "created_at": "2026-01-0%dT00:00:00Z" % round_no}


class PremoveRecords(unittest.TestCase):
    def test_old_records_count_but_are_not_memory(self):
        state = sr.premove_state([old_comment(1), old_comment(2)], BOT, [])
        self.assertEqual(state["premove_rounds"], 2)
        self.assertTrue(state["fresh_memory"])
        self.assertEqual(set(state), {"fresh_memory", "premove_rounds", "premove_stop_fp"})

    def test_count_stays_readable_after_first_moved_round(self):
        moved = [{"round": 1, "premove_rounds": 2, "fresh_memory": True}]
        state = sr.premove_state([old_comment(1)], BOT, moved)
        self.assertEqual(state["premove_rounds"], 2)
        self.assertEqual(sr.final_budget_used(moved), 3)

    def test_stopped_pr_carries_stop_fingerprint_for_rearm_only(self):
        state = sr.premove_state([old_comment(1, "fp1")], BOT, [], stopped=True)
        self.assertEqual(state["premove_stop_fp"], "fp1")
        self.assertIsNone(sr.premove_state([old_comment(1, "fp1")], BOT, [])["premove_stop_fp"])

    def test_no_old_records(self):
        self.assertEqual(sr.premove_state([], BOT, [])["premove_rounds"], 0)


if __name__ == "__main__":
    unittest.main()

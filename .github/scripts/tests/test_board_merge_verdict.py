"""board_merge.decide() reads the fresh verdict (specs/147-merge-verdict-check,
FR-001, FR-006)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import board_merge  # noqa: E402

HEAD = "a" * 40


def fresh(outcome="pass", kind="board-fix", reason="", head=HEAD):
    return {"outcome": outcome, "reason": reason, "read_at": "2026-12-04T00:00:00Z",
            "verdict": {"head": head, "kind": kind} if outcome != "no-verdict" or head else None}


def decide(klass="fix", switch_on=True, paused=False, **kwargs):
    return board_merge.decide({"class": klass, "switch_on": switch_on, "paused": paused,
                               "fresh": fresh(**kwargs)})


class DecideFromVerdict(unittest.TestCase):
    def test_pass_merges_the_verdict_head(self):
        got = decide()
        self.assertTrue(got["may_merge"])
        self.assertEqual((got["head_sha"], got["unmet_reason"], got["verdict_outcome"]), (HEAD, None, "pass"))

    def test_bump_class_is_not_a_merge_class(self):
        # Spec Kit bump PRs are merged only by the owner (#1484).
        with self.assertRaises(ValueError):
            decide("bump", kind="bump")

    def test_unmet_reports_the_first_unmet_condition(self):
        got = decide(outcome="unmet", reason="round_clean")
        self.assertEqual((got["may_merge"], got["unmet_reason"]), (False, "round_clean"))

    def test_stale_head_is_no_verdict(self):
        got = decide(outcome="no-verdict", reason="the head moved from aaa to bbb")
        self.assertEqual((got["may_merge"], got["unmet_reason"]), (False, "no_verdict"))

    def test_read_failure_is_no_verdict(self):
        got = board_merge.decide({"class": "fix", "switch_on": True, "paused": False, "fresh": None})
        self.assertEqual((got["may_merge"], got["unmet_reason"], got["head_sha"]), (False, "no_verdict", None))

    def test_a_verdict_of_another_kind_never_merges(self):
        got = decide("fix", kind="final")
        self.assertEqual((got["may_merge"], got["unmet_reason"]), (False, "wrong_kind"))

    def test_switches_still_gate_a_passing_verdict(self):
        self.assertEqual(decide(switch_on=False)["unmet_reason"], "switch_on")
        self.assertEqual(decide(paused=True)["unmet_reason"], "kill_switch_clear")

    def test_decision_lists_only_the_switches_and_the_verdict(self):
        self.assertEqual(list(decide()["conditions"]), ["switch_on", "kill_switch_clear", "merge_verdict"])

    def test_no_condition_code_of_its_own_remains(self):
        for name in ("evaluate_fix", "evaluate_bump", "CONDITIONS_FIX", "CONDITIONS_BUMP"):
            self.assertFalse(hasattr(board_merge, name), name)


if __name__ == "__main__":
    unittest.main()

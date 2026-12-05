"""lifecycle_merge_preconditions.evaluate() reads the fresh verdict
(specs/147-merge-verdict-check, FR-002, FR-006)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import lifecycle_merge_preconditions as lmp  # noqa: E402
import wc_merge_evidence as wme  # noqa: E402

HEAD = "a" * 40


def fresh(outcome="pass", kind="final", reason="", conditions=()):
    verdict = {"head": HEAD, "kind": kind, "conditions": list(conditions)}
    return {"outcome": outcome, "reason": reason, "read_at": "2026-12-04T00:00:00Z",
            "verdict": None if outcome == "no-verdict" else verdict}


def evaluate(paused=False, **kwargs):
    result = fresh(**kwargs)
    return lmp.evaluate(7, paused, "bot", repo="o/r", fresh_verdict=lambda *_a, **_k: result)


class EvaluateFromVerdict(unittest.TestCase):
    def test_pass(self):
        got = evaluate()
        self.assertEqual((got["may_merge"], got["head_sha"], got["unmet_reason"], got["pending"]),
                         (True, HEAD, None, False))

    def test_unmet_names_the_first_unmet_condition(self):
        got = evaluate(outcome="unmet", reason="round_clean")
        self.assertEqual((got["may_merge"], got["unmet_reason"], got["pending"]), (False, "round_clean", False))

    def test_stale_head_and_read_failure_are_no_verdict(self):
        got = evaluate(outcome="no-verdict", reason="the head moved")
        self.assertEqual((got["may_merge"], got["unmet_reason"]), (False, "no_verdict"))

    def test_kill_switch_stays_in_the_merger(self):
        got = evaluate(paused=True)
        self.assertEqual((got["may_merge"], got["unmet_reason"]), (False, "kill_switch_clear"))

    def test_only_the_gate_suite_missing_is_pending(self):
        cond = [{"name": "checks_green_with_gate_suite", "result": "unmet",
                 "reason": wme.GATE_SUITE_MISSING_REASON}]
        got = evaluate(outcome="unmet", reason="checks_green_with_gate_suite", conditions=cond)
        self.assertTrue(got["pending"])
        cond[0]["reason"] = "lint is failure"
        self.assertFalse(evaluate(outcome="unmet", reason="checks_green_with_gate_suite", conditions=cond)["pending"])

    def test_a_verdict_of_another_kind_never_merges(self):
        self.assertEqual(evaluate(kind="spec")["unmet_reason"], "wrong_kind")


if __name__ == "__main__":
    unittest.main()

"""The fixed `final` budget and the pause refusal
(specs/151-gate-shared-reviewer-memory, FR-011, FR-016).
Run: python3 -I -m unittest discover -s .github/scripts/tests -p 'test_final_budget_and_pause.py'
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import wc_shared_review as sr  # noqa: E402

MAIN = "main"
REF = "refs/heads/main"


def rounds(n, premove=None):
    out = [{"round": i + 1} for i in range(n)]
    if premove is not None and out:
        out[0]["premove_rounds"] = premove
    return out


class FinalBudget(unittest.TestCase):
    def test_premove_plus_confirmed_reaches_five(self):
        self.assertEqual(sr.final_budget_spent(rounds(3, premove=2)), (True, 5))
        self.assertEqual(sr.final_budget_spent(rounds(2, premove=2)), (False, 5))

    def test_two_premove_rounds_scenario(self):
        # Round numbers count shared rounds only; the budget counts both.
        self.assertEqual(sr.final_budget_used([], premove_rounds=2), 2)
        self.assertEqual(sr.final_budget_used(rounds(1, premove=2)), 3)
        self.assertEqual(sr.final_budget_used(rounds(2, premove=2)), 4)
        self.assertEqual(sr.next_round(rounds(1, premove=2)), 2)

    def test_fix_variable_does_not_move_the_final_budget(self):
        # MF-010: each value reaches the place the budget is read, so a
        # final round honouring the fix variable fails here.
        for value in ("2", "9", "junk"):
            state = sr.round_state(rounds(4, premove=0), kind="final", budget=value)
            self.assertEqual((state["spent"], state["budget"]), (False, 5), value)
            state = sr.round_state(rounds(5, premove=0), kind="final", budget=value)
            self.assertEqual((state["spent"], state["budget"]), (True, 5), value)
        self.assertEqual(sr.budget_spent(rounds(3), budget=3), (True, 3))


class PauseRefusal(unittest.TestCase):
    def test_either_switch_refuses_a_final_round(self):
        ok, why = sr.guard(REF, MAIN, "final", "", gate_paused="true")
        self.assertFalse(ok)
        self.assertIn("WING_COMMANDER_LIFECYCLE_REVIEW_GATE_PAUSED", why)
        ok, why = sr.guard(REF, MAIN, "final", "true")
        self.assertFalse(ok)
        self.assertIn("WING_COMMANDER_SHARED_REVIEWER_PAUSED", why)

    def test_gate_switch_does_not_stop_a_fix_round(self):
        self.assertEqual(sr.guard(REF, MAIN, "fix", "", gate_paused="true"), (True, None))

    def test_unpaused_final_proceeds(self):
        self.assertEqual(sr.guard(REF, MAIN, "final", ""), (True, None))


if __name__ == "__main__":
    unittest.main()

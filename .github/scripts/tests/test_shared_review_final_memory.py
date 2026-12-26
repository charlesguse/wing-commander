"""Memory of the shared reviewer on a `final` PR (specs/151-gate-shared-reviewer-memory,
FR-002, FR-006, FR-011, FR-016, SC-001, SC-004).
Run: python3 -I -m unittest discover -s .github/scripts/tests -p 'test_shared_review_final_memory.py'
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import wc_shared_review as sr  # noqa: E402


def cand(key, title, line, line_end=None, cites=None, file="a.py"):
    return {"key": key, "title": title, "file": file, "line": line, "line_end": line_end,
            "failing_case": {"input": "x"}, "cites": cites}


def upheld(key, **kw):
    return dict({"key": key, "outcome": "upheld", "reason": "r", "in_scope": True, "reachable": True}, **kw)


def run(round_no, prior, cands, checks, purpose="upheld"):
    return sr.finalize_round(
        {"round": round_no, "prior": prior}, {"answers": {}, "candidates": cands},
        {"answers": {"purpose": purpose}, "checks": checks}, {"status": "staged"}, {"type": "issue"},
        "a" * 40, [], "1", "b" * 40, "open", pr_kind="final", final_extra={"approval_point": {"ok": True}})


def carried(rec):
    return [f for f in rec["open_set"] + rec["findings"] if f["id"] != sr.APPROVAL_POINT_ID]


class Replay(unittest.TestCase):
    def test_reworded_finding_with_citation_keeps_one_identity_over_three_rounds(self):
        r1 = run(1, [], [cand("a", "Fingerprint drifts on reword", 10, 12)], [upheld("a")])
        fid = r1["open_set"][0]["id"]
        prior = carried(r1)
        checks = [{"id": fid, "outcome": "confirmed"}, upheld("b")]
        r2 = run(2, prior, [cand("b", "Title reworded entirely", 10, 12, cites=fid)],
                 [{"id": fid, "outcome": "confirmed"}])
        r3 = run(3, carried(r2), [cand("c", "Another wording", 11, cites=fid)],
                 [{"id": fid, "outcome": "confirmed"}])
        self.assertEqual({f["id"] for f in carried(r3)}, {fid})
        del checks

    def test_uncited_overlapping_range_is_new_with_possible_repeat(self):
        r1 = run(1, [], [cand("a", "t", 10, 12)], [upheld("a")])
        fid = r1["open_set"][0]["id"]
        r2 = run(2, carried(r1), [cand("b", "other words", 11, 13)],
                 [{"id": fid, "outcome": "confirmed"}, upheld("b")])
        new = [f for f in carried(r2) if f["id"] != fid]
        self.assertEqual(len(new), 1)
        self.assertEqual(new[0]["possible_repeat_of"], fid)


class Dismissals(unittest.TestCase):
    def test_dismissed_stays_dismissed_without_an_upheld_showing(self):
        r1 = run(1, [], [cand("a", "t", 10)], [{"key": "a", "outcome": "dismissed", "reason": "not real"}])
        fid = carried(r1)[0]["id"]
        r2 = run(2, carried(r1), [cand("b", "t", 10, cites=fid)], [{"key": "b", "outcome": "dismissed"}])
        self.assertEqual([f["status"] for f in carried(r2)], ["dismissed"])
        self.assertEqual(r2["open_set"], [])

    def test_resolved_is_not_dropped_and_reopens_on_an_upheld_showing(self):
        r1 = run(1, [], [cand("a", "t", 10)], [upheld("a")])
        fid = r1["open_set"][0]["id"]
        r2 = run(2, carried(r1), [], [{"id": fid, "outcome": "resolved", "reason": "fixed"}])
        self.assertEqual([f["status"] for f in carried(r2)], ["resolved"])
        r3 = run(3, carried(r2), [cand("b", "t", 10, cites=fid)], [upheld("b")])
        self.assertEqual(carried(r3)[0]["status"], "reopened")

    def test_spec_document_only_finding_is_dismissed(self):
        r = run(1, [], [cand("a", "t", 10, file="specs/151-x/spec.md")],
                [upheld("a", files=["specs/151-x/spec.md"])])
        self.assertEqual(r["open_set"], [])
        r = run(1, [], [cand("a", "t", 10, file="specs/151-x/contracts/c.md")],
                [upheld("a", files=["specs/151-x/contracts/c.md"])])
        self.assertEqual(len(r["open_set"]), 1)


class Requests(unittest.TestCase):
    def test_final_is_runnable_and_refuses_requester_dismissals(self):
        self.assertTrue(sr.validate_request("5", "final", [])[0])
        ok, why = sr.validate_request("5", "final", [{"id": "F1-1", "reason": "x"}])
        self.assertFalse(ok)
        self.assertIn("no requester dismissals", why)
        self.assertTrue(sr.validate_request("5", "fix", [{"id": "F1-1", "reason": "x"}])[0])
        self.assertFalse(sr.validate_request("5", "spec", [])[0])

    def test_either_pause_switch_refuses_a_final_round_naming_it(self):
        args = ("refs/heads/main", "main", "final")
        self.assertIn("SHARED_REVIEWER_PAUSED", sr.guard(*args, "true", None, "")[1])
        self.assertIn("LIFECYCLE_REVIEW_GATE_PAUSED", sr.guard(*args, "", None, "true")[1])
        self.assertEqual(sr.guard(*args, "", None, "")[0], True)

    def test_gate_switch_does_not_stop_a_fix_round(self):
        self.assertTrue(sr.guard("refs/heads/main", "main", "fix", "", None, "true")[0])


class Budget(unittest.TestCase):
    def rounds(self, n, **extra):
        return [dict({"round": i + 1}, **(extra if i == 0 else {})) for i in range(n)]

    def test_fixed_budget_of_five_counts_premove_plus_confirmed(self):
        self.assertEqual(sr.final_budget_spent(self.rounds(3), premove_rounds=2), (True, 5))
        self.assertEqual(sr.final_budget_spent(self.rounds(2), premove_rounds=2), (False, 5))

    def test_premove_count_stays_readable_from_the_first_moved_record(self):
        spent = sr.final_budget_spent(self.rounds(3, premove_rounds=2))
        self.assertEqual(spent, (True, 5))
        self.assertEqual(sr.final_budget_used(self.rounds(2, premove_rounds=2)), 4)

    def test_fix_variable_is_not_read(self):
        self.assertEqual(sr.final_budget_spent(self.rounds(1))[1], sr.FINAL_BUDGET)
        self.assertEqual(sr.FINAL_BUDGET, 5)


if __name__ == "__main__":
    unittest.main()

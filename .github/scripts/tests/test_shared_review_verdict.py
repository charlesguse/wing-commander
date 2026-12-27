"""Verdict order and the `final` clean rule (specs/151-gate-shared-reviewer-memory,
FR-004, FR-005, FR-015, SC-002).
Run: python3 -I -m unittest discover -s .github/scripts/tests -p 'test_shared_review_verdict.py'
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import wc_shared_review as sr  # noqa: E402


def finding(fid="F1-1", status="upheld", in_scope=True, reachable=True):
    return {"id": fid, "status": status, "in_scope": in_scope, "reachable": reachable}


FIX_OK = {k: sr.POSITIVE for k in sr.ANSWER_KEYS}
FINAL_OK = {"purpose": "upheld"}


class VerdictOrder(unittest.TestCase):
    def test_every_kind_findings_before_missing_code_run(self):
        for kind, answers in (("fix", FIX_OK), ("final", FINAL_OK)):
            with self.subTest(kind=kind):
                self.assertEqual(sr.compute_verdict(True, [finding()], answers, "missing", kind=kind), "findings")
                self.assertEqual(sr.compute_verdict(True, [], answers, "missing", kind=kind, unmet=["FR-003"]),
                                 "findings")
                self.assertEqual(sr.compute_verdict(True, [], answers, "missing", kind=kind), "incomplete")

    def test_failed_agent_job_is_incomplete_first(self):
        for kind, answers in (("fix", FIX_OK), ("final", FINAL_OK)):
            self.assertEqual(sr.compute_verdict(False, [finding()], answers, "staged", kind=kind,
                                                unmet=["FR-001"]), "incomplete")


class FinalClean(unittest.TestCase):
    def test_clean_needs_purpose_upheld_and_no_open(self):
        self.assertEqual(sr.compute_verdict(True, [], FINAL_OK, "staged", kind="final"), "clean")

    def test_open_upheld_or_reopened_is_findings(self):
        for status in ("upheld", "reopened"):
            self.assertEqual(sr.compute_verdict(True, [finding(status=status)], FINAL_OK, "staged", kind="final"),
                             "findings")

    def test_open_in_scope_unreachable_still_blocks_a_final(self):
        self.assertEqual(sr.compute_verdict(True, [finding(reachable=False)], FINAL_OK, "staged", kind="final"),
                         "findings")

    def test_undeterminable_or_no_source_is_undetermined_never_clean(self):
        self.assertEqual(sr.compute_verdict(True, [], {"purpose": "undeterminable"}, "staged", kind="final"),
                         "undetermined")
        self.assertEqual(sr.compute_verdict(True, [], FINAL_OK, "staged", kind="final", has_purpose=False),
                         "undetermined")

    def test_negative_purpose_is_findings(self):
        self.assertEqual(sr.compute_verdict(True, [], {"purpose": "negative"}, "staged", kind="final"), "findings")


class FinalRound(unittest.TestCase):
    CHECK = {"answers": {"purpose": "upheld"}, "checks": []}
    FIND = {"answers": {}, "candidates": []}

    def run_round(self, approval=None, prior=None, extra=None):
        extra = dict(extra or {}, approval_point=approval)
        return sr.finalize_round({"round": 2, "prior": prior or []}, self.FIND, self.CHECK,
                                 {"status": "staged", "gate_suite": {"exit": 0}}, {"type": "issue"}, "a" * 40,
                                 [], "9", "b" * 40, "open", pr_kind="final", final_extra=extra)

    def test_clean_round_records_final_fields(self):
        r = self.run_round(approval={"ok": True}, extra={"gate_suite": {"exit": 0}, "purpose_version": "main-merge-base:abc",
                                                         "premove_rounds": 2, "fresh_memory": True,
                                                         "deferred": ["FR-004"]})
        self.assertEqual(r["verdict"], "clean")
        self.assertEqual(r["premove_rounds"], 2)
        self.assertTrue(r["fresh_memory"])
        self.assertEqual(r["purpose"]["deferred"], ["FR-004"])
        self.assertEqual(r["kind"], "final")

    def test_failing_approval_point_blocks_and_is_not_agent_changeable(self):
        r = self.run_round(approval={"ok": False, "detail": "unrecoverable text"})
        self.assertEqual(r["verdict"], "findings")
        ids = [f["id"] for f in r["open_set"]]
        self.assertEqual(ids, [sr.APPROVAL_POINT_ID])
        # A prior open approval-point finding, a dismissal and a resolving check
        # from an agent: code still decides from the check.
        prior = [dict(r["open_set"][0])]
        check = {"answers": {"purpose": "upheld"},
                 "checks": [{"id": sr.APPROVAL_POINT_ID, "outcome": "resolved", "reason": "x"}]}
        again = sr.finalize_round({"round": 3, "prior": prior}, self.FIND, check, {"status": "staged"},
                                  {"type": "issue"}, "a" * 40, [{"id": sr.APPROVAL_POINT_ID, "reason": "no"}],
                                  "9", "b" * 40, "open", pr_kind="final",
                                  final_extra={"approval_point": {"ok": False, "detail": "still"}})
        self.assertEqual(again["verdict"], "findings")
        self.assertEqual([f["id"] for f in again["open_set"]], [sr.APPROVAL_POINT_ID])
        self.assertTrue(any("only code changes it" in n for n in again["notes"]))

    def test_passing_approval_point_resolves(self):
        failing = self.run_round(approval={"ok": False})
        r = self.run_round(approval={"ok": True}, prior=failing["open_set"])
        self.assertEqual(r["verdict"], "clean")

    def test_unmet_requirement_is_findings(self):
        self.assertEqual(self.run_round(approval={"ok": True}, extra={"unmet": ["FR-002"]})["verdict"], "findings")


class Deferral(unittest.TestCase):
    TASKS = "- [ ] T035 [maintainer] prove FR-004 after merge\n- [ ] T036 other FR-005\n- [x] T037 [maintainer] FR-006\n"

    def test_named_by_maintainer_task_and_checker_agrees_is_deferred(self):
        self.assertEqual(sr.classify_requirements(["FR-004"], self.TASKS, {"FR-004"}), (["FR-004"], []))

    def test_tag_alone_or_unnamed_or_checked_task_is_unmet(self):
        self.assertEqual(sr.classify_requirements(["FR-004"], self.TASKS, set()), ([], ["FR-004"]))
        self.assertEqual(sr.classify_requirements(["FR-005"], self.TASKS, {"FR-005"}), ([], ["FR-005"]))
        self.assertEqual(sr.classify_requirements(["FR-006"], self.TASKS, {"FR-006"}), ([], ["FR-006"]))
        self.assertEqual(sr.classify_requirements(["FR-0041"], self.TASKS, {"FR-0041"}), ([], ["FR-0041"]))


if __name__ == "__main__":
    unittest.main()

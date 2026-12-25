"""A `final` round's inputs and record extras
(specs/151-gate-shared-reviewer-memory, FR-003, FR-004, FR-005, FR-008,
FR-010, FR-011, FR-014).
Run: python3 -I -m unittest discover -s .github/scripts/tests -p 'test_final_round_inputs.py'
"""
import argparse
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import wc_shared_review as sr  # noqa: E402

SPEC = b"# Spec\n\n- **FR-001**: one.\n- **FR-002**: two.\n  see FR-001 again\n- **FR-001**: dup.\n"
MC = "a" * 40
MB = "b" * 40


class PurposeSource(unittest.TestCase):
    def test_series_reads_the_verified_approved_spec(self):
        got = sr.recover_final_purpose(True, ({"state": "unchanged"}, SPEC, MC))
        self.assertEqual(got["purpose_version"], "series-approved-merge:" + MC)
        self.assertEqual(got["requirements"], ["FR-001", "FR-002"])
        # A changed spec still asks about the approved text (the
        # approval-point finding reports the change).
        self.assertIsNotNone(sr.recover_final_purpose(True, ({"state": "changed-open"}, SPEC, MC)))

    def test_series_unrecoverable_is_no_source(self):
        for approval in (({"state": "unreadable"}, None, None), ({"state": "disagrees"}, SPEC, MC),
                         ({"state": "unchanged"}, SPEC, None), None):
            self.assertIsNone(sr.recover_final_purpose(True, approval), approval)

    def test_series_never_falls_back_to_the_merge_base(self):
        self.assertIsNone(sr.recover_final_purpose(True, None, base_spec=SPEC, merge_base=MB))

    def test_main_layout_reads_the_merge_base(self):
        got = sr.recover_final_purpose(False, base_spec=SPEC, merge_base=MB)
        self.assertEqual(got["purpose_version"], "main-merge-base:" + MB)
        self.assertIsNone(sr.recover_final_purpose(False, base_spec=None, merge_base=MB))
        self.assertIsNone(sr.recover_final_purpose(False, base_spec=b"  \n", merge_base=MB))

    def test_no_source_forbids_clean(self):
        verdict = sr.compute_verdict(True, [], {"purpose": "upheld"}, "staged", has_purpose=False, kind="final")
        self.assertEqual(verdict, "undetermined")

    def test_spec_dir_of_head_branch(self):
        self.assertEqual(sr.spec_dir_of("spec/151-gate-shared-reviewer-memory"),
                         "specs/151-gate-shared-reviewer-memory")
        for branch in ("fix/1-x", "spec-draft/151-x", "spec/../x", ""):
            self.assertIsNone(sr.spec_dir_of(branch), branch)


class FinalExtra(unittest.TestCase):
    BASE = {"purpose_version": "main-merge-base:" + MB, "approval_point": None,
            "requirements": ["FR-001", "FR-002", "FR-003"], "diff_lines": 12, "diff_fp": "empty"}
    TASKS = "- [ ] T9 [maintainer] re-drive a run (FR-003)\n- [ ] T8 build FR-002\n"

    def extra(self, answers, code_run=None, state=None):
        return sr.build_final_extra(self.BASE, state or {}, {"answers": answers, "checks": []},
                                    code_run, self.TASKS)

    def test_deferred_needs_the_tag_and_the_checker(self):
        got = self.extra({"purpose": "upheld", "unmet": ["FR-002", "FR-003"],
                          "cannot_meet_before_merge": ["FR-002", "FR-003"]})
        self.assertEqual(got["deferred"], ["FR-003"])
        self.assertEqual(got["unmet"], ["FR-002"])
        got = self.extra({"purpose": "upheld", "unmet": ["FR-003"], "cannot_meet_before_merge": []})
        self.assertEqual((got["deferred"], got["unmet"]), ([], ["FR-003"]))

    def test_unknown_requirement_ids_are_ignored(self):
        got = self.extra({"purpose": "upheld", "unmet": ["FR-999"]})
        self.assertEqual(got["unmet"], [])

    def test_gate_suite_result_is_recorded(self):
        staged = {"status": "staged", "gate_suite": {"exit": 0}}
        self.assertEqual(self.extra({}, staged)["gate_suite"], {"result": "passed", "exit": 0})
        staged["gate_suite"] = {"exit": 3}
        self.assertEqual(self.extra({}, staged)["gate_suite"]["result"], "failed")
        self.assertEqual(self.extra({}, {"status": "missing"})["gate_suite"]["result"], "missing")

    def test_measure_and_premove_carried(self):
        state = {"premove": {"fresh_memory": True, "premove_rounds": 2, "premove_stop_fp": "c" * 40}}
        got = self.extra({}, state=state)
        self.assertEqual((got["diff_lines"], got["diff_fp"]), (12, "empty"))
        self.assertEqual((got["fresh_memory"], got["premove_rounds"], got["premove_stop_fp"]),
                         (True, 2, "c" * 40))

    def test_unmet_makes_findings_even_with_a_missing_code_run(self):
        extra = self.extra({"purpose": "upheld", "unmet": ["FR-002"]}, {"status": "missing"})
        record = sr.finalize_round({"round": 1, "prior": []}, {"answers": {}, "candidates": []},
                                   {"answers": {"purpose": "upheld", "unmet": ["FR-002"]}, "checks": []},
                                   {"status": "missing"}, {"type": "spec"}, "d" * 40, [], "1", "e" * 40,
                                   "open", pr_kind="final", final_extra=extra)
        self.assertEqual(record["verdict"], "findings")
        self.assertEqual(record["purpose"]["unmet"], ["FR-002"])
        self.assertEqual(record["gate_suite"]["result"], "missing")
        self.assertEqual(record["purpose_version"], self.BASE["purpose_version"])

    def finalize_negative(self, answers):
        staged = {"status": "staged", "gate_suite": {"exit": 0}}
        extra = self.extra(answers, staged)
        return sr.finalize_round({"round": 1, "prior": []}, {"answers": {}, "candidates": []},
                                 {"answers": answers, "checks": []}, staged, {"type": "spec"}, "d" * 40, [],
                                 "1", "e" * 40, "open", pr_kind="final", final_extra=extra)

    def test_negative_with_every_named_requirement_deferred_is_upheld(self):
        # MF-005: FR-003 is deferred to an unchecked [maintainer] task and
        # the checker agrees, so no implement cycle could fix it.
        record = self.finalize_negative({"purpose": "negative", "unmet": ["FR-003"],
                                         "cannot_meet_before_merge": ["FR-003"]})
        self.assertEqual(record["purpose"]["deferred"], ["FR-003"])
        self.assertEqual(record["verdict"], "clean")
        self.assertTrue(any("read as upheld" in n for n in record["notes"]))

    def test_negative_naming_no_requirement_stays_findings(self):
        record = self.finalize_negative({"purpose": "negative"})
        self.assertEqual(record["verdict"], "findings")
        self.assertFalse(any("read as upheld" in n for n in record["notes"]))

    def test_negative_naming_an_undeferred_requirement_stays_findings(self):
        record = self.finalize_negative({"purpose": "negative", "unmet": ["FR-002", "FR-003"],
                                         "cannot_meet_before_merge": ["FR-003"]})
        self.assertEqual(record["verdict"], "findings")

    def test_validate_output_checks_the_requirement_lists(self):
        bad = {"answers": {"purpose": "upheld", "unmet": "FR-001"}, "checks": []}
        self.assertTrue(sr.validate_output(bad, "check", kind="final"))
        good = {"answers": {"purpose": "upheld", "unmet": ["FR-001"]}, "checks": []}
        self.assertEqual(sr.validate_output(good, "check", kind="final"), [])


class RoundState(unittest.TestCase):
    def test_final_uses_the_fixed_budget_and_the_premove_count(self):
        premove = {"fresh_memory": True, "premove_rounds": 2, "premove_stop_fp": None}
        got = sr.round_state([{"round": 1}, {"round": 2}, {"round": 3}], "final", "2", premove)
        self.assertEqual((got["spent"], got["budget"], got["rounds_used"], got["round"]), (True, 5, 5, 4))
        got = sr.round_state([], "final", "2", premove)
        self.assertEqual((got["spent"], got["rounds_used"], got["premove"]["fresh_memory"]), (False, 2, True))

    def test_fix_keeps_the_variable_budget(self):
        got = sr.round_state([{"round": 1}, {"round": 2}], "fix", "2")
        self.assertEqual((got["spent"], got["budget"]), (True, 2))
        self.assertNotIn("premove", got)

    def test_handoff_reports_rounds_used(self):
        got = sr.round_state([{"round": 1}], "final", "5", {"premove_rounds": 4})
        self.assertEqual((got["spent"], got["rounds_used"]), (True, 5))


class FinalPrepare(unittest.TestCase):
    def run_prepare(self, view):
        with tempfile.TemporaryDirectory() as tmp:
            tree = os.path.join(tmp, "pr-tree")
            os.makedirs(os.path.join(tree, "specs", "151-x"))
            with open(os.path.join(tree, "specs", "151-x", "tasks.md"), "w") as fh:
                fh.write("- [ ] T1 [maintainer] FR-002\n")
            out = os.path.join(tmp, "out")
            os.makedirs(out)
            args = argparse.Namespace(head_branch="spec/151-x", pr_tree=tree, git_dir=tmp, merge_base=MB,
                                      base_ref="origin/main", head_sha="f" * 40, out_dir=out)
            self.assertEqual(sr.final_prepare(args, view=view), 0)
            got = {}
            for name in ("final-base.json", "purpose.json", "requirements.json"):
                with open(os.path.join(out, name)) as fh:
                    got[name] = json.load(fh)
            for name in ("purpose.md", "final-tasks.md"):
                with open(os.path.join(out, name)) as fh:
                    got[name] = fh.read()
            return got

    def test_series_purpose_and_approval_check(self):
        got = self.run_prepare(lambda d, t: (True, ({"state": "unchanged"}, SPEC, MC),
                                             {"ok": True, "detail": "fine"}))
        self.assertEqual(got["purpose.json"]["version_used"], "series-approved-merge:" + MC)
        self.assertEqual(got["requirements.json"], ["FR-001", "FR-002"])
        self.assertIn("FR-002", got["purpose.md"])
        self.assertEqual(got["final-base.json"]["approval_point"], {"ok": True, "detail": "fine"})
        self.assertIn("[maintainer]", got["final-tasks.md"])
        # Not a git repository: the measure is omitted, never guessed.
        self.assertNotIn("diff_lines", got["final-base.json"])

    def test_unrecoverable_series_spec_is_no_source(self):
        got = self.run_prepare(lambda d, t: (True, None, {"ok": False, "detail": "unreadable"}))
        self.assertIsNone(got["purpose.json"])
        self.assertEqual(got["purpose.md"], "no source of purpose\n")
        self.assertFalse(got["final-base.json"]["approval_point"]["ok"])


if __name__ == "__main__":
    unittest.main()

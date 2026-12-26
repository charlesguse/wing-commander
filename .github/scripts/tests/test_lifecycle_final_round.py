"""The gate's disposition of a confirmed shared `final` round
(specs/151-gate-shared-reviewer-memory, FR-007, FR-011, FR-012).
Run: python3 -I -m unittest discover -s .github/scripts/tests -p 'test_lifecycle_final_round.py'
"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import wc_lifecycle_final_round as lf  # noqa: E402

HEAD = "a" * 40


def finding(fid, status="upheld", in_scope=True, title="t", file="x.py"):
    return {"id": fid, "status": status, "in_scope": in_scope, "reachable": True, "title": title,
            "file": file, "claim": "it breaks"}


def record(round_=1, verdict="findings", opened=(), unmet=(), head=HEAD):
    return {"round": round_, "head_sha": head, "verdict": verdict, "open_set": list(opened),
            "findings": [], "purpose": {"unmet": list(unmet)}}


def data(rec, confirmed=None):
    confirmed = confirmed if confirmed is not None else [rec]
    return lf.read_round(confirmed, HEAD)


REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", ".."))


def dispose(d, tasks=""):
    # A git checkout: the not-converging rules measure the rounds' heads
    # there (these fixture heads resolve to nothing, as after a rebase).
    return lf.dispose(d, tasks, "12", "origin/main", REPO)


class Read(unittest.TestCase):
    def test_no_round_at_head_is_parse_failed(self):
        out = dict(lf.read_outputs(lf.read_round([record(head="b" * 40)], HEAD)))
        self.assertEqual((out["found"], out["parse-failed"]), ("false", "true"))

    def test_incomplete_is_parse_failed_never_clean(self):
        out = dict(lf.read_outputs(data(record(verdict="incomplete"))))
        self.assertEqual(out["parse-failed"], "true")

    def test_incomplete_round_at_head_is_not_reused(self):
        # T039: an incomplete round is never found, so the review job
        # dispatches a new round instead of retrying the same one forever.
        out = dict(lf.read_outputs(lf.read_round([record(verdict="incomplete")], HEAD)))
        self.assertNotEqual((out["found"], out["parse-failed"]), ("true", "true"))
        self.assertEqual(out["found"], "false")

    def test_verdict_rounds_at_head_are_reused(self):
        for verdict in ("clean", "findings", "undetermined"):
            out = dict(lf.read_outputs(lf.read_round([record(verdict=verdict)], HEAD)))
            self.assertEqual(out["found"], "true", verdict)

    def test_incomplete_round_at_head_with_spent_budget_is_budget_exhausted(self):
        # T040: the fifth round was incomplete -- hand the PR to a person.
        confirmed = [dict(record(round_=i + 1, head="c" * 40), premove_rounds=0) for i in range(4)]
        confirmed.append(record(round_=5, verdict="incomplete"))
        data_ = lf.read_round(confirmed, HEAD)
        self.assertEqual(data_["verdict"], "budget-exhausted")
        self.assertIsNone(data_["record"])
        out, _, _ = dispose(data_)
        self.assertEqual(out["outcome"], "budget-exhausted")

    def test_budget_hand_off_counts_the_newest_reviewed_round(self):
        # T052: round 5 is incomplete and round 4 left two findings open:
        # the hand-off reports round 4's open count, not round 5's empty 0.
        confirmed = [dict(record(round_=i + 1, head="c" * 40), premove_rounds=0) for i in range(3)]
        confirmed.append(record(round_=4, head="c" * 40, opened=[finding("F4-1"), finding("F4-2")],
                                unmet=["FR-011"]))
        confirmed.append(record(round_=5, verdict="incomplete"))
        data_ = lf.read_round(confirmed, HEAD)
        self.assertEqual(data_["verdict"], "budget-exhausted")
        out, _, _ = dispose(data_)
        self.assertEqual((out["outcome"], out["findings-open"]), ("budget-exhausted", "3"))

    def test_counts_in_scope_findings_and_unmet(self):
        rec = record(opened=[finding("F1-1"), finding("F1-2", in_scope=False)], unmet=["FR-004"])
        out = dict(lf.read_outputs(data(rec)))
        self.assertEqual((out["in-scope-count"], out["out-of-scope-count"]), ("2", "1"))

    def test_spent_budget_with_no_round_at_head_is_budget_exhausted(self):
        confirmed = [dict(record(round_=i + 1, head="c" * 40), premove_rounds=0) for i in range(5)]
        self.assertEqual(lf.read_round(confirmed, HEAD)["verdict"], "budget-exhausted")

    def test_old_gate_rounds_count_toward_the_spent_budget(self):
        # FR-011: pre-move + confirmed >= 5, before any shared round exists.
        premove = {"fresh_memory": True, "premove_rounds": 5, "premove_stop_fp": None}
        self.assertEqual(lf.read_round([], HEAD, premove)["verdict"], "budget-exhausted")
        premove["premove_rounds"] = 4
        self.assertIsNone(lf.read_round([], HEAD, premove)["verdict"])


class Dispose(unittest.TestCase):
    def test_clean(self):
        out, section, filed = dispose(data(record(verdict="clean")))
        self.assertEqual((out["outcome"], section, filed), ("clean", [], []))

    def test_unmet_requirement_is_folded_by_its_id(self):
        out, section, _ = dispose(data(record(unmet=["FR-007"])))
        self.assertEqual(out["outcome"], "findings")
        self.assertIn("- [ ] Unmet requirement [FR-007]: FR-007 is not met by this change", section)

    def test_pending_fold_is_not_folded_again_but_stays_open(self):
        tasks = "- [ ] Review finding [F1-1]: old words\n- [ ] Unmet requirement [FR-007]: x\n"
        out, section, _ = dispose(data(record(opened=[finding("F1-1", title="new words")],
                                              unmet=["FR-007"])), tasks)
        self.assertEqual((out["outcome"], out["pending-open"], out["findings-open"]), ("findings", "2", "2"))
        self.assertEqual(section, [])

    def test_not_converging_stops_even_when_every_open_finding_is_pending_fold(self):
        # Round 3 trips count-not-falling while every open key already has
        # an unchecked fold task: the PR is handed off, not given a round.
        r1 = record(round_=1, head="b" * 40, opened=[finding("F1-1")])
        r2 = record(round_=2, head="c" * 40, opened=[finding("F1-1"), finding("F2-1")])
        r3 = record(round_=3, opened=[finding("F1-1"), finding("F2-1"), finding("F3-1")])
        tasks = "".join("- [ ] Review finding [{0}]: t\n".format(k) for k in ("F1-1", "F2-1", "F3-1"))
        out, section, _ = dispose(data(r3, [r1, r2, r3]), tasks)
        self.assertEqual((out["outcome"], out["pending-open"], section), ("not-converging", "3", []))

    def test_checked_fold_still_open_is_a_recurrence(self):
        tasks = "- [x] Review finding [F1-1]: words\n"
        out, section, _ = dispose(data(record(round_=2, opened=[finding("F1-1")])), tasks)
        self.assertEqual(out["recurrences"], "F1-1")
        self.assertTrue(any(s.startswith("- [ ] Recurring review finding [F1-1]") for s in section))

    def test_reworded_finding_keeps_its_id(self):
        tasks = "- [ ] Review finding [F1-1]: Totally different title\n"
        out, section, _ = dispose(data(record(round_=3, opened=[finding("F1-1", title="Reworded")])), tasks)
        self.assertEqual((out["pending-open"], section), ("1", []))

    def test_approval_point_is_folded_by_its_fixed_id(self):
        rec = record(opened=[finding("approval-point", file="spec-meta.json")])
        _, section, _ = dispose(data(rec))
        self.assertTrue(any("[approval-point]" in s for s in section))

    def test_out_of_scope_filed_once_never_again_by_a_later_round(self):
        r1 = record(round_=1, head="b" * 40, opened=[finding("F1-3", in_scope=False)])
        rec = record(round_=2, opened=[finding("F2-1", in_scope=False), finding("F1-3", in_scope=False),
                                       finding("F2-2")])
        _, _, filed = dispose(data(rec, [r1, rec]))
        self.assertEqual(len(filed), 1)
        self.assertIn("pr=12 id=F2-1", filed[0][2])

    def test_budget_exhausted(self):
        confirmed = [record(round_=i + 1, head="c" * 40, opened=[finding("F1-1")]) for i in range(5)]
        out, section, _ = dispose(lf.read_round(confirmed, HEAD))
        self.assertEqual((out["outcome"], out["findings-open"], section), ("budget-exhausted", "1", []))

    def test_undetermined_folds_nothing(self):
        out, section, _ = dispose(data(record(verdict="undetermined")))
        self.assertEqual((out["outcome"], section), ("undetermined", []))

    def test_negative_purpose_with_nothing_named_still_folds(self):
        out, section, _ = dispose(data(record()))
        self.assertEqual(out["outcome"], "findings")
        self.assertTrue(any("[purpose]" in s for s in section))


class FoldState(unittest.TestCase):
    def test_newest_task_for_a_key_decides(self):
        pending, checked = lf.fold_state("- [x] Review finding [F1-1]: a\n"
                                         "- [ ] Recurring review finding [F1-1]: a\n"
                                         "- [X] Unmet requirement [FR-002]: b\n")
        self.assertEqual((pending, checked), ({"F1-1"}, {"FR-002"}))


class Select(unittest.TestCase):
    def test_spent_budget_is_never_reselected(self):
        confirmed = [record(round_=i + 1) for i in range(5)]
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(lf.select_check(confirmed, "budget-exhausted", "origin/main", HEAD, tmp),
                             {"spent": True, "rearmed": False})

    def test_not_converging_without_a_stored_fingerprint_rearms_on_a_moved_head(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(lf.select_check([record()], "not-converging", "origin/main", HEAD, tmp),
                             {"spent": False, "rearmed": True})

    def test_not_converging_with_unmeasurable_diff_rearms(self):
        rec = dict(record(), diff_fp="e" * 40)
        with tempfile.TemporaryDirectory() as tmp:
            self.assertTrue(lf.select_check([rec], "not-converging", "origin/main", HEAD, tmp)["rearmed"])


class PausedRefusal(unittest.TestCase):
    """Spec 151 FR-016: a final round refused because a switch was set
    after the review job's own pause check is paused, never failed."""

    def test_refused_round_under_either_switch_is_paused(self):
        self.assertEqual(lf.paused_refusal("false", "success", "true", ""), lf.SHARED_SWITCH)
        self.assertEqual(lf.paused_refusal("false", "success", "", "TRUE"), lf.GATE_SWITCH)

    def test_no_switch_on_is_a_failure_not_a_pause(self):
        self.assertEqual(lf.paused_refusal("false", "success", "", ""), "")
        self.assertEqual(lf.paused_refusal("false", "success", " true", "1"), "")

    def test_failed_or_missing_run_is_never_a_pause(self):
        for conclusion in ("failure", "timeout", "", "cancelled"):
            self.assertEqual(lf.paused_refusal("false", conclusion, "true", "true"), "", conclusion)

    def test_a_confirmed_round_at_the_head_is_never_a_pause(self):
        self.assertEqual(lf.paused_refusal("true", "success", "true", "true"), "")

    def test_cli_prints_the_switch(self):
        import contextlib
        import io
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = lf.main(["refusal", "--found", "false", "--conclusion", "success",
                          "--shared-paused", "", "--gate-paused", "true"])
        self.assertEqual((rc, buf.getvalue().strip()), (0, lf.GATE_SWITCH))


if __name__ == "__main__":
    unittest.main()

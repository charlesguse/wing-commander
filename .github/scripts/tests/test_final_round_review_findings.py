"""Review gate round 1 findings on spec 151's final-round gate
(specs/151-gate-shared-reviewer-memory, tasks.md "Review Gate Round 1
Findings"): out-of-scope filing on every outcome and across rounds, the
fold state read per round, no dispatch on a spent budget, and the
approval-point read failing as a check, never as a step.
Run: python3 -I -m unittest discover -s .github/scripts/tests -p 'test_final_round_review_findings.py'
"""
import os
import re
import subprocess
import sys
import tempfile
import types
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
import wc_convergence as wc  # noqa: E402
import wc_lifecycle_final_round as lf  # noqa: E402
import wc_shared_review as sr  # noqa: E402

REPO = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
HEAD = "a" * 40


def oos(fid, status="upheld"):
    return {"id": fid, "status": status, "in_scope": False, "reachable": True, "title": "t " + fid,
            "file": "x.py", "claim": "it breaks"}


def inscope(fid, status="upheld"):
    return {"id": fid, "status": status, "in_scope": True, "reachable": True, "title": "t", "file": "x.py",
            "claim": "it breaks"}


def record(round_, verdict="findings", opened=(), head=HEAD):
    return {"round": round_, "head_sha": head, "verdict": verdict, "open_set": list(opened),
            "findings": [], "purpose": {"unmet": []}}


def filed_ids(confirmed, head=HEAD):
    _, _, filed = lf.dispose(lf.read_round(confirmed, head), "", "12", "origin/main", REPO)
    return [re.search(r"id=(\S+) -->", m).group(1) for _, _, m in filed]


class OutOfScopeFiling(unittest.TestCase):
    def test_clean_round_files_its_new_out_of_scope_finding(self):
        self.assertEqual(filed_ids([record(1, verdict="clean", opened=[oos("F1-1")])]), ["F1-1"])

    def test_undetermined_round_files_too(self):
        self.assertEqual(filed_ids([record(1, verdict="undetermined", opened=[oos("F1-1")])]), ["F1-1"])

    def test_overflow_past_the_cap_is_filed_by_the_next_round(self):
        four = [oos("F1-{0}".format(i)) for i in range(1, 5)]
        r1 = record(1, opened=four, head="b" * 40)
        self.assertEqual(filed_ids([r1], head="b" * 40), ["F1-1", "F1-2", "F1-3"])
        r2 = record(2, verdict="clean", opened=four)
        self.assertEqual(filed_ids([r1, r2]), ["F1-4"])

    def test_a_finding_an_earlier_round_filed_is_not_filed_again(self):
        r1 = record(1, opened=[oos("F1-1")], head="b" * 40)
        r2 = record(2, opened=[oos("F1-1"), oos("F2-1"), inscope("F2-2")])
        self.assertEqual(filed_ids([r1, r2]), ["F2-1"])

    def test_spent_budget_files_the_last_rounds_overflow(self):
        four = [oos("F5-{0}".format(i)) for i in range(1, 5)]
        confirmed = [record(i + 1, head="c" * 40) for i in range(4)]
        confirmed.append(record(5, opened=four, head="c" * 40))
        data = lf.read_round(confirmed, HEAD)
        self.assertEqual(data["verdict"], "budget-exhausted")
        _, _, filed = lf.dispose(data, "", "12", "origin/main", REPO)
        self.assertEqual([re.search(r"id=(\S+) -->", m).group(1) for _, _, m in filed], ["F5-4"])


def _git(cwd, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                    "-c", "commit.gpgsign=false"] + list(args),
                   cwd=cwd, check=True, capture_output=True)
    if args[0] != "commit":
        return None
    return subprocess.run(["git", "rev-parse", "HEAD"], cwd=cwd, check=True,
                          capture_output=True).stdout.decode().strip()


class FoldStatePerRound(unittest.TestCase):
    def test_a_fold_checked_later_is_no_recurrence_in_an_earlier_round(self):
        records = [record(1, opened=[inscope("F1-1")], head="1" * 40),
                   record(2, opened=[inscope("F1-1")], head="2" * 40),
                   record(3, opened=[inscope("F1-1")], head="3" * 40)]
        checked_only_now = lambda head: {"F1-1"} if head == "3" * 40 else set()  # noqa: E731
        _, recur = wc.shared_final_rounds(records, fold_checked=checked_only_now)
        self.assertEqual(recur, [[], [], ["F1-1"]])

    def test_a_plain_set_still_applies_to_every_round(self):
        records = [record(1, opened=[inscope("F1-1")]), record(2, opened=[inscope("F1-1")])]
        _, recur = wc.shared_final_rounds(records, fold_checked={"F1-1"})
        self.assertEqual(recur, [[], ["F1-1"]])

    def test_earlier_heads_read_tasks_md_at_that_head(self):
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run(["git", "init", "-q", tmp], check=True, capture_output=True)
            path = os.path.join(tmp, "tasks.md")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("- [ ] Review finding [F1-1]: x\n")
            _git(tmp, "add", "tasks.md")
            first = _git(tmp, "commit", "-q", "-m", "fold")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("- [x] Review finding [F1-1]: x\n- [x] Review finding [F1-2]: y\n")
            _git(tmp, "add", "tasks.md")
            second = _git(tmp, "commit", "-q", "-m", "fix")
            at = lf.fold_checked_at("f" * 40, {"F1-1", "F1-2"}, tmp, "tasks.md")
            self.assertEqual(at(first), set())
            self.assertEqual(at(second), {"F1-1", "F1-2"})
            self.assertEqual(at("f" * 40), {"F1-1", "F1-2"})
            self.assertIsNone(at("0" * 40))
            self.assertEqual(at.unread, ["0" * 40])


class NoDispatchOnSpentBudget(unittest.TestCase):
    def test_dispatch_is_skipped_when_the_read_reports_budget_exhausted(self):
        path = os.path.join(REPO, ".github", "workflows", "lifecycle-review-gate.yml")
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        m = re.search(r"- name: Dispatch the shared reviewer's final round and wait\n"
                      r"\s+id: dispatch\n\s+if: (?:>-\n)?(?P<cond>(?:.*\n)+?)\s+uses:", text)
        self.assertIsNotNone(m)
        self.assertIn("steps.prior.outputs.verdict != 'budget-exhausted'", m.group("cond"))


class ApprovalViewFailsAsACheck(unittest.TestCase):
    def _module(self, compute=None, review_finding=None):
        def boom(*_a):
            raise RuntimeError("git exploded")
        return types.SimpleNamespace(
            SPEC_PREFIX="spec/", DRAFT_PREFIX="draft/", read_meta=lambda _d: {"layout": "series"},
            slug_of=lambda d: d, find_merged_draft=lambda *_a: None,
            compute=compute or boom, review_finding=review_finding or boom)

    def test_compute_raising_is_a_failing_check(self):
        with tempfile.TemporaryDirectory() as tmp:
            series, source, check = sr.approval_view("specs/151-x", tmp, approval_point=self._module())
        self.assertEqual((series, source, check["ok"]), (True, None, False))
        self.assertIn("git exploded", check["detail"])

    def test_review_finding_raising_is_a_failing_check(self):
        ap = self._module(compute=lambda _a: ("unchanged", b"", None))
        with tempfile.TemporaryDirectory() as tmp:
            series, source, check = sr.approval_view("specs/151-x", tmp, approval_point=ap)
        self.assertEqual((series, source, check["ok"]), (True, None, False))

    def test_cwd_is_restored(self):
        before = os.getcwd()
        with tempfile.TemporaryDirectory() as tmp:
            sr.approval_view("specs/151-x", tmp, approval_point=self._module())
        self.assertEqual(os.getcwd(), before)


if __name__ == "__main__":
    unittest.main()

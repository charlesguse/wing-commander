"""Review gate round 2 findings on spec 151's final-round gate
(specs/151-gate-shared-reviewer-memory, tasks.md "Review Gate Round 2
Findings"): an unreadable earlier head's fold state carried and reported,
filed state read from the filed issues' markers, a finding absent from a
round no longer read as open, an open in-scope finding never hidden as
undetermined, and the `..` path check.
Run: python3 -I -m unittest discover -s .github/scripts/tests -p 'test_final_round_review_findings_r2.py'
"""
import os
import re
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
import wc_convergence as wc  # noqa: E402
import wc_lifecycle_final_round as lf  # noqa: E402
import wc_shared_review as sr  # noqa: E402

REPO = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
HEAD = "a" * 40
BOT = "wc-app[bot]"


def oos(fid):
    return {"id": fid, "status": "upheld", "in_scope": False, "reachable": True, "title": "t " + fid,
            "file": "x.py", "claim": "it breaks"}


def inscope(fid, status="upheld", reachable=True):
    return {"id": fid, "status": status, "in_scope": True, "reachable": reachable, "title": "t",
            "file": "x.py", "claim": "it breaks"}


def record(round_, verdict="findings", opened=(), head=HEAD):
    return {"round": round_, "head_sha": head, "verdict": verdict, "open_set": list(opened),
            "findings": [], "purpose": {"unmet": []}}


def ids_of(filed):
    return [re.search(r"id=(\S+) -->", m).group(1) for _, _, m in filed]


class UnreadableEarlierHead(unittest.TestCase):
    def test_unreadable_head_carries_the_round_befores_fold_state(self):
        records = [record(1, opened=[inscope("F1-1")], head="1" * 40),
                   record(2, opened=[inscope("F1-1")], head="2" * 40),
                   record(3, opened=[inscope("F1-1")], head="3" * 40)]
        # Round 2's fold was checked at its head; round 3's head is gone.
        state = {"1" * 40: set(), "2" * 40: {"F1-1"}, "3" * 40: None}
        _, recur = wc.shared_final_rounds(records, fold_checked=lambda h: state[h])
        self.assertEqual(recur, [[], ["F1-1"], ["F1-1"]])

    def test_dispose_reports_the_unread_heads(self):
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run(["git", "init", "-q", tmp], check=True, capture_output=True)
            confirmed = [record(1, opened=[inscope("F1-1")], head="1" * 40),
                         record(2, opened=[inscope("F1-1")], head="2" * 40)]
            out, _, _ = lf.dispose(lf.read_round(confirmed, "2" * 40), "", "12", "origin/main", tmp,
                                   tasks_path="tasks.md", already_filed=set())
        self.assertEqual(out.get("fold-state-unread"), "1" * 40)


class FiledStateFromMarkers(unittest.TestCase):
    def test_a_failed_earlier_filing_is_filed_by_the_next_round(self):
        r1 = record(1, opened=[oos("F1-1")], head="b" * 40)
        r2 = record(2, opened=[oos("F1-1")])
        data = lf.read_round([r1, r2], HEAD)
        # Replay alone thinks round 1 filed F1-1; no issue carries its marker.
        self.assertEqual(ids_of(lf.dispose(data, "", "12", "origin/main", REPO)[2]), [])
        self.assertEqual(ids_of(lf.dispose(data, "", "12", "origin/main", REPO, already_filed=set())[2]),
                         ["F1-1"])

    def test_filed_ids_reads_markers_of_the_bots_issues_for_this_pr_only(self):
        issues = [{"user": {"login": BOT}, "body": "x\n<!-- wing-commander-lifecycle-review-finding: pr=12 id=F1-1 -->\n"},
                  {"user": {"login": BOT}, "body": "<!-- wing-commander-lifecycle-review-finding: pr=123 id=F1-2 -->"},
                  {"user": {"login": "someone"}, "body": "<!-- wing-commander-lifecycle-review-finding: pr=12 id=F1-3 -->"}]
        self.assertEqual(lf.filed_ids(issues, "12", BOT), {"F1-1"})

    def test_a_failed_read_raises(self):
        with self.assertRaises(sr.GhReadError):
            lf.filed_from_github("12", "o/r", BOT, gh=lambda _a: None)

    def test_read_flattens_pages(self):
        page = [{"user": {"login": BOT}, "body": "<!-- wing-commander-lifecycle-review-finding: pr=12 id=F2-1 -->"}]
        self.assertEqual(lf.filed_from_github("12", "o/r", BOT, gh=lambda _a: [page]), {"F2-1"})


class AbsentFromARound(unittest.TestCase):
    def test_open_absent_open_again_is_new_not_a_repeat(self):
        records = [record(1, opened=[inscope("F1-1")]), record(2), record(3, opened=[inscope("F1-1")])]
        rounds, _ = wc.shared_final_rounds(records)
        self.assertEqual([r["count"] for r in rounds], [1, 0, 1])


class OpenInScopeNotHidden(unittest.TestCase):
    def test_unreachable_open_in_scope_with_unknown_purpose_is_findings(self):
        open_set = [inscope("F1-1", reachable=False)]
        self.assertFalse(any(sr.is_blocking(f) for f in open_set))
        self.assertEqual(sr.compute_verdict(True, open_set, {"purpose": "undeterminable"}, "staged",
                                            kind="final"), "findings")

    def test_unknown_purpose_alone_stays_undetermined(self):
        self.assertEqual(sr.compute_verdict(True, [], {"purpose": "undeterminable"}, "staged", kind="final"),
                         "undetermined")


class DotDotPath(unittest.TestCase):
    def test_a_directory_starting_with_two_dots_is_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run(["git", "init", "-q", tmp], check=True, capture_output=True)
            os.makedirs(os.path.join(tmp, "..hidden"))
            with open(os.path.join(tmp, "..hidden", "tasks.md"), "w", encoding="utf-8") as fh:
                fh.write("- [x] Review finding [F1-1]: x\n")
            for args in (["add", "..hidden/tasks.md"], ["commit", "-q", "-m", "x"]):
                subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                                "-c", "commit.gpgsign=false"] + args, cwd=tmp, check=True, capture_output=True)
            head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=tmp, check=True,
                                  capture_output=True).stdout.decode().strip()
            self.assertIsNotNone(lf._tasks_at(tmp, head, "..hidden/tasks.md"))
            self.assertIsNone(lf._tasks_at(tmp, head, "../tasks.md"))


if __name__ == "__main__":
    unittest.main()

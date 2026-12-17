#!/usr/bin/env python3
"""Tests for the four alert_proposals_* entry points (spec 150, T028):
selection, publishing, the record, and SC-005 (no alert number anywhere)."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import alert_class  # noqa: E402
import alert_proposal  # noqa: E402
import alert_proposals_publish as pub  # noqa: E402
import alert_proposals_read as rd  # noqa: E402
import alert_proposals_record as rec  # noqa: E402
import alert_proposals_select as sel  # noqa: E402

PATH = ".github/workflows/x.yml"
FILE = "scripts/x.sh"
SRC = "jobs:\n  j:\n    steps:\n      - name: s\n        run: x\n"


def alert(n, rule="r", created="2026-01-01T00:00:00Z", state="open",
          updated=None):
    return {"number": n, "state": state, "rule": {"id": rule,
            "description": "d"}, "created_at": created,
            "updated_at": updated or created,
            "most_recent_instance": {"commit_sha": "a", "location": {
                "path": PATH, "start_line": 5}}}


class FakeReadApi:
    def __init__(self, alerts):
        self.alerts = alerts

    def list_alerts(self):
        return self.alerts

    def read_file(self, path, sha):
        return SRC


class FakePrs:
    def __init__(self, prs):
        self.prs = prs

    def proposal_prs(self):
        return self.prs


class FakeGit:
    def __init__(self, applies=True, ok=True, detail=""):
        self._applies, self._ok, self.opened = applies, ok, []
        self._detail = detail

    def applies(self, patch):
        return self._applies

    def open_draft(self, branch, patch, title, body):
        self.opened.append((branch, title, body))
        return self._ok, self._detail


def cls(key="aaaaaaaaaaaaaaaa", fp="bbbbbbbbbbbbbbbb"):
    return {"class_key": key, "fingerprint": fp, "rule_id": "r",
            "location": {"file": FILE, "job": None, "step": None},
            "count": 1, "oldest_created_at": "2026-01-01T00:00:00Z",
            "message": ""}


def diff(path):
    return ("diff --git a/{0} b/{0}\n--- a/{0}\n+++ b/{0}\n@@ -1 +1 @@\n-a\n"
            "+b\n".format(path))


class Read(unittest.TestCase):
    def run_read(self, alerts, entries=()):
        with tempfile.TemporaryDirectory() as d:
            reg = os.path.join(d, "reg.json")
            with open(reg, "w") as fh:
                json.dump(list(entries), fh)
            env = {"HANDOFF_DIR": d, "REGISTER": reg}
            rc = rd.main(env=env, api=FakeReadApi(alerts))
            path = os.path.join(d, "classes.json")
            data = json.load(open(path)) if os.path.exists(path) else None
            return rc, data

    def test_groups_without_numbers(self):
        rc, data = self.run_read([alert(101), alert(202)])
        self.assertEqual(rc, 0)
        self.assertEqual(len(data["classes"]), 1)
        self.assertEqual(data["classes"][0]["count"], 2)
        self.assertNotIn("101", json.dumps(data))

    def test_number_shaped_step_name_is_dropped_not_a_crash(self):
        # Round 3: a step named `Build #2` raised AlertNumberError from
        # write_handoff and no classes.json was written.
        global SRC
        saved = SRC
        SRC = "jobs:\n  j:\n    steps:\n      - name: 'Build #2'\n        run: x\n"
        try:
            rc, data = self.run_read([alert(1), alert(2, rule="q")])
        finally:
            SRC = saved
        self.assertEqual(rc, 0)
        self.assertEqual(data, {"classes": []})

    def test_reopened_excluded(self):
        # A dismissal on record and a change after it: reopened, dropped.
        a = alert(1, updated="2026-02-01T00:00:00Z")
        a["dismissed_at"] = "2026-01-15T00:00:00Z"
        rc, data = self.run_read([a])
        self.assertEqual((rc, data["classes"]), (0, []))
        a["dismissed_at"] = "not a time"  # cannot tell: dropped
        rc, data = self.run_read([a])
        self.assertEqual(data["classes"], [])

    def test_never_dismissed_updated_alert_is_kept(self):
        # T-MF51/52: updated_at > created_at alone (a new instance) is not a
        # reopening when the alert was never dismissed.
        rc, data = self.run_read([alert(1, updated="2026-02-01T00:00:00Z")])
        self.assertEqual(rc, 0)
        self.assertEqual(len(data["classes"]), 1)

    def test_file_read_error_fails_with_a_summary(self):
        # T-MF49/50: a ReadError (5xx, timeout) from resolved_location is
        # a visible failure, not a traceback.
        for why in ("HTTP 502", "timed out"):
            class Api(FakeReadApi):
                def read_file(self, path, sha, why=why):
                    raise rd.dda.ReadError(why)
            with tempfile.TemporaryDirectory() as d:
                reg = os.path.join(d, "reg.json")
                open(reg, "w").write("[]")
                summary = os.path.join(d, "s.md")
                rc = rd.main(env={"HANDOFF_DIR": d, "REGISTER": reg,
                                  "GITHUB_STEP_SUMMARY": summary},
                             api=Api([alert(1)]))
                self.assertEqual(rc, 1)
                text = open(summary).read()
                self.assertIn("**FAILED**", text)
                self.assertIn("could not be read", text)
                self.assertFalse(os.path.exists(
                    os.path.join(d, "classes.json")))

    def test_listing_failure_is_visible(self):
        class Bad:
            def list_alerts(self):
                raise rd.dda.ListingError("x")
        with tempfile.TemporaryDirectory() as d:
            reg = os.path.join(d, "reg.json")
            open(reg, "w").write("[]")
            self.assertEqual(rd.main(env={"HANDOFF_DIR": d, "REGISTER": reg},
                                     api=Bad()), 1)

    def test_paused_writes_empty(self):
        with tempfile.TemporaryDirectory() as d:
            rd.main(env={"HANDOFF_DIR": d, "ALERT_AGENT_PAUSED": "true"})
            self.assertEqual(json.load(open(os.path.join(
                d, "classes.json")))["classes"], [])


class Select(unittest.TestCase):
    def test_split_prs(self):
        m = alert_proposal.marker("aaaaaaaaaaaaaaaa", "bbbbbbbbbbbbbbbb")
        opened, closed = sel.split_prs([
            {"state": "OPEN", "merged": False, "body": m},
            {"state": "CLOSED", "merged": False,
             "body": alert_proposal.marker("c" * 16, "d" * 16)},
            {"state": "CLOSED", "merged": True,
             "body": alert_proposal.marker("e" * 16, "f" * 16)}])
        self.assertEqual(opened, {("aaaaaaaaaaaaaaaa", "bbbbbbbbbbbbbbbb")})
        # T-MF99: a merged draft is settled, the same as a closed one.
        self.assertEqual(closed, [("c" * 16, "d" * 16), ("e" * 16, "f" * 16)])

    def _select_with(self, classes, prs):
        with tempfile.TemporaryDirectory() as d:
            alert_proposal.write_handoff(os.path.join(d, "classes.json"),
                                         {"classes": classes})
            self.assertEqual(sel.main(env={"HANDOFF_DIR": d},
                                      api=FakePrs(prs)), 0)
            return json.load(open(os.path.join(d, "selection.json")))

    def test_merged_draft_settles_its_fingerprint(self):
        # T-MF101 (i): a merged draft with the same key and fingerprint
        # keeps the class from being selected again.
        merged = {"state": "CLOSED", "merged": True,
                  "body": alert_proposal.marker("a" * 16, "b" * 16)}
        out = self._select_with([cls()], [merged])
        self.assertEqual(out["selected"], [])
        self.assertEqual(out["skipped"]["settled"], 1)
        # The pulls listing's own shape (state "closed", merged_at set).
        api = sel.Api("o/r", run=lambda argv, **kw: type("P", (), {
            "returncode": 0, "stdout": json.dumps([[{
                "state": "closed", "merged_at": "2026-12-01T00:00:00Z",
                "labels": [{"name": "alert-proposal"}],
                "body": merged["body"]}]])})())
        self.assertEqual(sel.split_prs(api.proposal_prs())[1],
                         [("a" * 16, "b" * 16)])

    def test_merged_draft_with_stale_fingerprint_does_not_block(self):
        # T-MF101 (ii): a draft merged under an older fingerprint does not
        # block the class once its fingerprint changed.
        merged = {"state": "CLOSED", "merged": True,
                  "body": alert_proposal.marker("a" * 16, "0" * 16)}
        out = self._select_with([cls()], [merged])
        self.assertEqual([c["fingerprint"] for c in out["selected"]],
                         ["b" * 16])
        self.assertEqual(out["skipped"]["settled"], 0)

    def test_open_proposal_skipped_and_closed_settled(self):
        with tempfile.TemporaryDirectory() as d:
            alert_proposal.write_handoff(
                os.path.join(d, "classes.json"),
                {"classes": [cls(), cls("c" * 16, "d" * 16)]})
            prs = [{"state": "OPEN", "merged": False,
                    "body": alert_proposal.marker("aaaaaaaaaaaaaaaa",
                                                  "bbbbbbbbbbbbbbbb")},
                   {"state": "CLOSED", "merged": False,
                    "body": alert_proposal.marker("c" * 16, "d" * 16)}]
            self.assertEqual(sel.main(env={"HANDOFF_DIR": d},
                                      api=FakePrs(prs)), 0)
            out = json.load(open(os.path.join(d, "selection.json")))
            self.assertEqual(out["selected"], [])
            self.assertEqual(out["skipped"]["open_proposal"], 1)
            self.assertEqual(out["skipped"]["settled"], 1)

    def test_pr_listing_reads_every_page(self):
        # T-MF45: past 1,000 proposal PRs the read stays complete: every
        # page is followed (no --limit), the label is filtered locally,
        # and the listing does not fail for its size.
        class Proc:
            def __init__(self, stdout, rc=0):
                self.returncode, self.stdout = rc, stdout
        calls = []
        marker = alert_proposal.marker("a" * 16, "b" * 16)
        late = alert_proposal.marker("c" * 16, "d" * 16)
        lab = [{"name": "alert-proposal"}]
        pages = [[{"state": "closed", "merged_at": None, "labels": lab,
                   "body": ""} for _ in range(100)] for _ in range(12)]
        pages[0][0] = {"state": "open", "labels": lab, "body": marker}
        pages[11][99] = {"state": "closed", "merged_at": None, "labels": lab,
                         "body": late}
        pages.append([{"state": "open", "labels": [{"name": "other"}],
                       "body": marker}])

        def run(stdout, rc=0):
            def _run(argv, **kw):
                calls.append(argv)
                return Proc(stdout, rc)
            return _run
        prs = sel.Api("o/r", run=run(json.dumps(pages))).proposal_prs()
        self.assertEqual(len(prs), 1200)
        self.assertNotIn("--limit", calls[-1])
        self.assertIn("--paginate", calls[-1])
        opened, closed = sel.split_prs(prs)
        self.assertEqual(opened, {("a" * 16, "b" * 16)})
        self.assertIn(("c" * 16, "d" * 16), closed)
        for bad in (run("[]", rc=1), run('{"x": 1}'), run("[[1]]")):
            with self.assertRaises((RuntimeError, ValueError)):
                sel.Api("o/r", run=bad).proposal_prs()
        with tempfile.TemporaryDirectory() as d:
            alert_proposal.write_handoff(os.path.join(d, "classes.json"),
                                         {"classes": [cls()]})
            self.assertEqual(sel.main(env={"HANDOFF_DIR": d}, api=sel.Api(
                "o/r", run=run(json.dumps(pages)))), 0)
            self.assertEqual(sel.main(env={"HANDOFF_DIR": d}, api=sel.Api(
                "o/r", run=run("[]", rc=1))), 1)

    def test_cap(self):
        with tempfile.TemporaryDirectory() as d:
            cs = [cls("{0:016x}".format(i), "f" * 16) for i in range(12)]
            alert_proposal.write_handoff(os.path.join(d, "classes.json"),
                                         {"classes": cs})
            sel.main(env={"HANDOFF_DIR": d}, api=FakePrs([]))
            out = json.load(open(os.path.join(d, "selection.json")))
            self.assertEqual(len(out["selected"]), 10)
            self.assertEqual(out["skipped"]["cap"], 2)


class Publish(unittest.TestCase):
    def run_pub(self, proposal, verdict=None, git=None):
        git = git or FakeGit()
        with tempfile.TemporaryDirectory() as d:
            c = cls()
            if proposal is not None:
                open(os.path.join(d, c["class_key"] + ".json"), "w").write(
                    proposal if isinstance(proposal, str)
                    else json.dumps(proposal))
            v = {c["class_key"]: verdict} if verdict else {}
            out = pub.process([c], d, v, git)
            return out[0]["outcome"], git

    def test_remediation_draft_has_no_number(self):
        p = {"class_key": "aaaaaaaaaaaaaaaa", "kind": "remediation",
             "summary": "fix it", "patch": diff(FILE)}
        out, git = self.run_pub(p)
        self.assertEqual(out, "proposed-remediation")
        branch, title, body = git.opened[0]
        self.assertEqual(branch,
                         "alert-proposal/aaaaaaaaaaaaaaaa-bbbbbbbbbbbbbbbb")
        self.assertFalse(alert_proposal.has_alert_number(title + body))

    def test_missing_and_malformed_are_failures(self):
        self.assertEqual(self.run_pub(None)[0], "failure")
        self.assertEqual(self.run_pub("{not json")[0], "failure")
        self.assertEqual(self.run_pub([1])[0], "failure")

    def test_out_of_shape_settles(self):
        p = {"class_key": "aaaaaaaaaaaaaaaa", "kind": "merge",
             "summary": "x"}
        self.assertEqual(self.run_pub(p)[0], "settle:shape")

    def test_workflow_remediation_held(self):
        p = {"class_key": "aaaaaaaaaaaaaaaa", "kind": "remediation",
             "summary": "x", "patch": diff(PATH)}
        self.assertEqual(self.run_pub(p)[0], "settle:workflow-held")

    def test_register_needs_passing_precondition(self):
        p = {"class_key": "aaaaaaaaaaaaaaaa", "kind": "register_entry",
             "summary": "x", "entry_id": "e",
             "patch": diff(alert_proposal.REGISTER_PATH)}
        self.assertEqual(self.run_pub(p, "fail")[0], "settle:precondition")
        out, git = self.run_pub(p, "pass")
        self.assertEqual(out, "proposed-register")

    def test_unevaluated_precondition_is_a_retryable_failure(self):
        # Round 3: a timed-out precondition or a missing verdict is
        # infrastructure, not a refusal: it counts once under FR-012b and
        # the class is retried, instead of settling on the first run.
        p = {"class_key": "aaaaaaaaaaaaaaaa", "kind": "register_entry",
             "summary": "x", "entry_id": "e",
             "patch": diff(alert_proposal.REGISTER_PATH)}
        for v in ("unevaluable", None):
            self.assertEqual(self.run_pub(p, v)[0], "failure", v)
        c = cls()
        o = [{"class_key": c["class_key"], "fingerprint": c["fingerprint"],
              "outcome": self.run_pub(p, "unevaluable")[0]}]
        record = rec.apply(alert_class.empty_record(), o, "t")
        self.assertEqual(record["classes"][0]["state"], "failed")

    def test_unproven_precondition_needs_the_owner(self):
        # T-MF69/70: never a register-entry PR, never a settled refusal.
        p = {"class_key": "aaaaaaaaaaaaaaaa", "kind": "register_entry",
             "summary": "x", "entry_id": "e",
             "patch": diff(alert_proposal.REGISTER_PATH)}
        out, git = self.run_pub(p, "unproven")
        self.assertEqual((out, git.opened), ("needs-owner", []))

    def test_needs_owner_publishes_nothing(self):
        p = {"class_key": "aaaaaaaaaaaaaaaa", "kind": "needs_owner",
             "summary": "x"}
        out, git = self.run_pub(p)
        self.assertEqual((out, git.opened), ("needs-owner", []))

    def test_no_unreachable_staleness_branch(self):
        # T-MF17: the 'class no longer live' branch read the same classes
        # select used, so it could never fire; it is gone. main publishes
        # from selection.json alone (no classes.json), and no outcome is
        # "stale".
        import inspect
        self.assertNotIn("live_keys", inspect.signature(pub.process).parameters)
        self.assertNotIn('"stale"', inspect.getsource(pub))
        p = {"class_key": "aaaaaaaaaaaaaaaa", "kind": "needs_owner",
             "summary": "x"}
        with tempfile.TemporaryDirectory() as d, \
                tempfile.TemporaryDirectory() as props:
            alert_proposal.write_handoff(os.path.join(d, "selection.json"), {
                "selected": [cls()], "record": alert_class.empty_record(),
                "skipped": {"cap": 0, "settled": 0, "open_proposal": 0}})
            open(os.path.join(props, "aaaaaaaaaaaaaaaa.json"), "w").write(
                json.dumps(p))
            self.assertEqual(pub.main(env={
                "HANDOFF_DIR": d, "PROPOSALS_DIR": props,
                "GITHUB_STEP_SUMMARY": os.path.join(d, "s.md")},
                api=FakeGit()), 0)
            with open(os.path.join(d, "outcomes.json")) as fh:
                self.assertEqual([o["outcome"] for o in json.load(fh)[
                    "outcomes"]], ["needs-owner"])

    def test_publish_failure_and_bad_patch(self):
        p = {"class_key": "aaaaaaaaaaaaaaaa", "kind": "remediation",
             "summary": "x", "patch": diff(FILE)}
        self.assertEqual(self.run_pub(p, git=FakeGit(ok=False))[0],
                         "publish-failed")
        self.assertEqual(self.run_pub(p, git=FakeGit(applies=False))[0],
                         "settle:shape")

    def test_proposal_for_another_selected_class_is_refused(self):
        # T-MF21: the file for class A names class B (also selected); it
        # is refused as shape and nothing is published.
        a, b = cls("a" * 16), cls("b" * 16, "c" * 16)
        git = FakeGit()
        with tempfile.TemporaryDirectory() as d:
            open(os.path.join(d, a["class_key"] + ".json"), "w").write(
                json.dumps({"class_key": b["class_key"], "kind": "remediation",
                            "summary": "x", "patch": diff(FILE)}))
            out = pub.process([a, b], d, {}, git)
        self.assertEqual(out[0]["outcome"], "settle:shape")
        self.assertEqual(out[1]["outcome"], "failure")  # B has no file
        self.assertEqual(git.opened, [])

    def test_git_timeout_fails_only_that_class(self):
        # T-MF25: a subprocess timeout in Api._run fails the affected class
        # (publish-failed, no record change) and the run publishes the rest.
        import subprocess
        from unittest import mock
        a, b = cls("a" * 16), cls("d" * 16, "e" * 16)
        opened = []

        class Proc:
            returncode, stdout, stderr = 0, "base123\n", ""

        def fake_run(args, **kw):
            if args[:3] == ["git", "apply", "--check"] \
                    and "slow.txt" in kw.get("input", ""):
                raise subprocess.TimeoutExpired(args, 180)
            if args[:3] == ["gh", "pr", "create"]:
                opened.append(args)
            if args[:3] == ["gh", "pr", "list"]:
                none = Proc()
                none.stdout = "[]"
                return none
            return Proc()
        with tempfile.TemporaryDirectory() as d:
            for c, extra in ((a, "slow.txt"), (b, "")):
                patch = diff(FILE) + ("+" + extra + "\n" if extra else "")
                open(os.path.join(d, c["class_key"] + ".json"), "w").write(
                    json.dumps({"class_key": c["class_key"],
                                "kind": "remediation", "summary": "x",
                                "patch": patch}))
            with mock.patch.object(pub.subprocess, "run", fake_run):
                out = pub.process([a, b], d, {}, pub.Api())
        self.assertEqual([o["outcome"] for o in out],
                         ["publish-failed", "proposed-remediation"])
        self.assertEqual(len(opened), 1)
        record = rec.apply(alert_class.empty_record(), out, "t")
        self.assertEqual(record, alert_class.empty_record())

        def push_times_out(args, **kw):
            if args[:2] == ["git", "push"]:
                raise OSError("no git")
            return Proc()
        with tempfile.TemporaryDirectory() as d:
            open(os.path.join(d, a["class_key"] + ".json"), "w").write(
                json.dumps({"class_key": a["class_key"], "kind": "remediation",
                            "summary": "x", "patch": diff(FILE)}))
            with mock.patch.object(pub.subprocess, "run", push_times_out):
                out = pub.process([a], d, {}, pub.Api())
        self.assertEqual(out[0]["outcome"], "publish-failed")

    def test_alert_number_in_summary_settles(self):
        p = {"class_key": "aaaaaaaaaaaaaaaa", "kind": "needs_owner",
             "summary": "see alert 12"}
        self.assertEqual(self.run_pub(p)[0], "settle:shape")

    def test_push_uses_per_call_credential_and_writes_no_config(self):
        import base64
        from unittest import mock
        calls = []

        class Proc:
            returncode, stdout, stderr = 0, "base123\n", ""

        class NoPrs:
            returncode, stdout, stderr = 0, "[]", ""

        def fake_run(args, **kw):
            calls.append((args, kw))
            return NoPrs() if args[:3] == ["gh", "pr", "list"] else Proc()

        with mock.patch.dict(os.environ, {"GH_TOKEN": "tok123"}), \
                mock.patch.object(pub.subprocess, "run", fake_run):
            api = pub.Api()
            ok, _ = api.open_draft("b", "p", "t", "body")
            api.open_draft("c", "p", "t", "body")
        self.assertTrue(ok)
        # Every branch starts at the captured default-branch commit, the
        # label is created, and the tree is reset after each class.
        checkouts = [a for a, _ in calls if a[:3] == ["git", "checkout", "-B"]]
        self.assertEqual([a[-1] for a in checkouts], ["base123", "base123"])
        self.assertIn(["gh", "label", "create", pub.LABEL],
                      [a[:4] for a, _ in calls])
        self.assertIn(["git", "reset", "--hard", "-q", "base123"],
                      [a for a, _ in calls])
        header = "AUTHORIZATION: basic " + base64.b64encode(
            b"x-access-token:tok123").decode()
        for args, kw in calls:
            self.assertNotIn("tok123", " ".join(args))
            self.assertNotEqual(args[:2], ["git", "config"])
            if args[:2] == ["git", "push"]:
                env = kw["env"]
                self.assertEqual(env["GIT_CONFIG_VALUE_0"], header)
                self.assertEqual(env["GIT_CONFIG_KEY_0"],
                                 "http.https://github.com/.extraheader")
            else:
                self.assertIsNone(kw.get("env"))

    def test_changed_fingerprint_gets_a_new_branch(self):
        # T-MF87: the same class under a changed fingerprint must not reuse
        # (and force-push over) the branch of the draft for the old one.
        branches = []
        for fp in ("bbbbbbbbbbbbbbbb", "cccccccccccccccc"):
            git = FakeGit()
            p = {"class_key": "aaaaaaaaaaaaaaaa", "kind": "remediation",
                 "summary": "x", "patch": diff(FILE)}
            with tempfile.TemporaryDirectory() as d:
                open(os.path.join(d, "aaaaaaaaaaaaaaaa.json"), "w").write(
                    json.dumps(p))
                pub.process([cls(fp=fp)], d, {}, git)
            branches.append(git.opened[0][0])
        self.assertNotEqual(branches[0], branches[1])
        self.assertEqual(branches[1],
                         "alert-proposal/aaaaaaaaaaaaaaaa-cccccccccccccccc")

    def _open_with_prs(self, pr_list):
        from unittest import mock
        calls = []

        class Proc:
            def __init__(self, rc=0, out="base123\n"):
                self.returncode, self.stdout, self.stderr = rc, out, ""

        def fake_run(args, **kw):
            calls.append(args)
            if args[:3] == ["gh", "pr", "list"]:
                return Proc(*pr_list)
            return Proc()

        with mock.patch.object(pub.subprocess, "run", fake_run):
            ok, detail = pub.Api().open_draft("b", "p", "t", "body")
        return ok, detail, calls

    def test_open_pr_on_branch_is_never_force_pushed(self):
        # T-MF88: an open PR on the head branch: no push, no `gh pr create`
        # (which would fail every day), and the class is not a failure.
        ok, detail, calls = self._open_with_prs((0, '[{"state": "OPEN"}]'))
        self.assertTrue(ok)
        self.assertEqual(detail, pub.ALREADY_OPEN)
        self.assertNotIn(["git", "push"], [a[:2] for a in calls])
        self.assertNotIn(["gh", "pr", "create"], [a[:3] for a in calls])
        self.assertNotIn(["git", "checkout", "-B"], [a[:3] for a in calls])

    def test_merged_pr_on_branch_is_never_pushed(self):
        # T-MF101 (iii): the branch's PR has merged: no checkout, no push
        # (force or otherwise), no new draft.
        for listing in ('[{"state": "MERGED"}]',
                        '[{"state": "CLOSED"}, {"state": "MERGED"}]',
                        '[{"state": "OPEN"}, {"state": "MERGED"}]'):
            ok, detail, calls = self._open_with_prs((0, listing))
            self.assertEqual((ok, detail), (True, pub.ALREADY_MERGED))
            self.assertNotIn(["git", "push"], [a[:2] for a in calls])
            self.assertNotIn(["gh", "pr", "create"], [a[:3] for a in calls])
            self.assertNotIn(["git", "checkout", "-B"],
                             [a[:3] for a in calls])
        # The check lists every state, so a merged PR is seen at all.
        listed = [a for a in calls if a[:3] == ["gh", "pr", "list"]][0]
        self.assertEqual(listed[listed.index("--state") + 1], "all")

    def test_unreadable_open_pr_check_never_pushes(self):
        # Fail closed: a list that errors or cannot be parsed is a failure.
        for pr_list in ((1, ""), (0, "not json"), (0, "{}"), (0, "[1]"),
                        (0, '[{"number": 7}]')):
            ok, _, calls = self._open_with_prs(pr_list)
            self.assertFalse(ok, pr_list)
            self.assertNotIn(["git", "push"], [a[:2] for a in calls])

    def test_no_open_pr_pushes(self):
        for listing in ("[]", '[{"state": "CLOSED"}]'):
            ok, detail, calls = self._open_with_prs((0, listing))
            self.assertEqual((ok, detail), (True, ""))
            self.assertIn(["git", "push"], [a[:2] for a in calls])

    def test_held_branch_is_its_own_outcome_not_proposed(self):
        # T-MF103: an open (or merged) PR on the head branch gives its own
        # outcome, never a `proposed-*` one, changes no record, and is out
        # of the proposed count and the ratio.
        p = {"class_key": "aaaaaaaaaaaaaaaa", "kind": "remediation",
             "summary": "x", "patch": diff(FILE)}
        for detail in (pub.ALREADY_OPEN, pub.ALREADY_MERGED):
            out = self.run_pub(p, git=FakeGit(detail=detail))
            self.assertEqual(out[0], detail)
            outcomes = [{"class_key": "a" * 16, "fingerprint": "b" * 16,
                         "outcome": detail},
                        {"class_key": "c" * 16, "fingerprint": "d" * 16,
                         "outcome": "needs-owner"}]
            n = rec.counts({}, outcomes)
            self.assertEqual((n["remediation"], n["register"]), (0, 0))
            self.assertEqual(n["ratio"], "0/1")
            self.assertEqual(n["already_held"], 1)
            self.assertEqual(rec.apply(alert_class.empty_record(),
                                       outcomes[:1], "t"),
                             alert_class.empty_record())
            self.assertIn("already held by a PR (not proposed): 1",
                          rec.render(n, {"cap": 0, "settled": 0,
                                         "open_proposal": 0}))


class Precondition(unittest.TestCase):
    OLD = {"id": "old", "rule_id": "r1", "reason": "false positive"}
    SIB = {"id": "sib", "rule_id": "r2", "reason": "won't fix"}
    NEW = {"id": "new-entry", "rule_id": "r3", "reason": "false positive"}
    ADD = ('diff --git a/r b/r\n--- a/r\n+++ b/r\n@@ -1 +1 @@\n'
           '+  {"id": "new-entry"}\n')

    def tree(self, patched):
        """A checkout whose register is [OLD, SIB] before the patch and
        `patched` after it."""
        base = [self.OLD, self.SIB]

        class Tree:
            applied = False

            def apply(self, patch):
                self.applied = True
                return True

            def restore(self):
                self.applied = False

            def read(self, path):
                return json.dumps(patched if self.applied else base)
        return Tree()

    def verdict(self, patched, entry_id="new-entry"):
        import alert_proposals_precondition as pc
        ran = []
        run = lambda eid: ran.append(eid) or ("pass", "ok")  # noqa: E731
        obj = {"kind": "register_entry", "patch": self.ADD,
               "entry_id": entry_id}
        return pc.verdict_for(obj, self.tree(patched), run), ran

    def test_verdict_only_for_the_entry_the_patch_adds(self):
        (v, _), ran = self.verdict([self.OLD, self.SIB, self.NEW], "old")
        self.assertEqual((v, ran), ("fail", []))
        (v, _), ran = self.verdict([self.OLD, self.SIB, self.NEW])
        self.assertEqual((v, ran), ("pass", ["new-entry"]))

    def test_adds_entry_splits_on_newline_only(self):
        # T-MF116: a context line holding a separator stays one line, so the
        # text after the separator is not read as an added `"id"` line.
        import alert_proposals_precondition as pc
        for sep in alert_proposal.LINE_SEPARATORS:
            ctx = ' x{0}+ {{"id": "new-entry"}}\n'.format(sep)
            self.assertFalse(pc._adds_entry(ctx, "new-entry"), repr(sep))
            added = '+ {{"id": "new-entry",{0} "rule_id": "r3"}}\n'.format(sep)
            self.assertTrue(pc._adds_entry(added, "new-entry"), repr(sep))

    def test_unreadable_tracked_file_fails_with_summary(self):
        # T-MF105: `snapshot` raising OSError (a tracked file unreadable or
        # gone) gives the FAILED summary and exit 1, not a traceback.
        import alert_proposals_precondition as pc
        from unittest import mock

        class Reaper:
            def sweep(self):
                return True
        for exc in (PermissionError("x"), FileNotFoundError("x")):
            def boom(root, exc=exc):
                raise exc
            with tempfile.TemporaryDirectory() as d, \
                    tempfile.TemporaryDirectory() as props:
                alert_proposal.write_handoff(
                    os.path.join(d, "selection.json"), {
                        "selected": [], "record": alert_class.empty_record(),
                        "skipped": {"cap": 0, "settled": 0,
                                    "open_proposal": 0}})
                summ = os.path.join(d, "s.md")
                with mock.patch.object(pc, "snapshot", boom):
                    rc = pc.main(env={"HANDOFF_DIR": d, "PROPOSALS_DIR": props,
                                      "GITHUB_STEP_SUMMARY": summ},
                                 reaper=Reaper())
                self.assertEqual(rc, 1)
                self.assertIn("**FAILED**", open(summ).read())
                self.assertFalse(os.path.exists(
                    os.path.join(d, "precondition-verdicts.json")))

    def test_patch_that_will_not_apply_is_retried_then_settles(self):
        # T-MF78/79: (i) a patch that does not apply in the private copy is
        # retryable and does not settle the class on the first attempt;
        # (ii) the second consecutive failure settles it under FR-012b;
        # (iii) a real precondition fail on a patch that applied still
        # settles as `precondition`.
        import alert_proposals_precondition as pc
        tree = self.tree([self.OLD, self.SIB, self.NEW])
        tree.apply = lambda patch: False
        restored = []
        tree.restore = lambda: restored.append(True)
        obj = {"kind": "register_entry", "patch": self.ADD,
               "entry_id": "new-entry"}
        v, _ = pc.verdict_for(obj, tree, lambda eid: ("pass", "ok"))
        self.assertEqual(v, "unevaluable")
        self.assertTrue(restored)
        c = cls()
        p = dict(obj, class_key=c["class_key"], summary="x",
                 patch=diff(alert_proposal.REGISTER_PATH))
        record = alert_class.empty_record()
        for want in ("failed", "settled"):
            git = FakeGit()
            with tempfile.TemporaryDirectory() as d:
                with open(os.path.join(d, c["class_key"] + ".json"),
                          "w") as fh:
                    json.dump(p, fh)
                outs = pub.process([c], d, {c["class_key"]: v}, git)
            self.assertEqual(outs[0]["outcome"], "failure")
            self.assertEqual(git.opened, [])
            record = rec.apply(record, outs, "t")
            self.assertEqual(record["classes"][0]["state"], want)
        self.assertEqual(record["classes"][0]["reason"], "failures")
        fail = lambda eid: ("fail", "precondition did not pass")  # noqa
        v, _ = pc.verdict_for(obj, self.tree([self.OLD, self.SIB, self.NEW]),
                              fail)
        self.assertEqual(v, "fail")
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, c["class_key"] + ".json"), "w") as fh:
                json.dump(p, fh)
            outs = pub.process([c], d, {c["class_key"]: v}, FakeGit())
        self.assertEqual(outs[0]["outcome"], "settle:precondition")
        record = rec.apply(alert_class.empty_record(), outs, "t")
        self.assertEqual((record["classes"][0]["state"],
                          record["classes"][0]["reason"]),
                         ("settled", "precondition"))

    def test_sibling_modified_fails(self):
        # T-MF18: a sibling entry changed alongside the named one.
        sib = dict(self.SIB, reason="false positive")
        (v, d), ran = self.verdict([self.OLD, sib, self.NEW])
        self.assertEqual((v, ran), ("fail", []))
        self.assertIn("other than the named", d)

    def test_sibling_removed_fails(self):
        (v, _), ran = self.verdict([self.OLD, self.NEW])
        self.assertEqual((v, ran), ("fail", []))

    def test_extra_entry_added_fails(self):
        extra = {"id": "extra", "rule_id": "r4", "reason": "won't fix"}
        (v, _), ran = self.verdict([self.OLD, self.SIB, self.NEW, extra])
        self.assertEqual((v, ran), ("fail", []))

    def test_named_entry_added_twice_fails(self):
        (v, _), ran = self.verdict([self.OLD, self.SIB, self.NEW, self.NEW])
        self.assertEqual((v, ran), ("fail", []))

    def test_unreadable_register_fails(self):
        (v, _), ran = self.verdict({"not": "a list"})
        self.assertEqual((v, ran), ("fail", []))

    def test_git_timeout_is_unevaluable_and_the_run_goes_on(self):
        # T-MF25: Tree._git timing out on one proposal leaves that class
        # unevaluable (a retried failure) and still judges the next one.
        import subprocess
        from unittest import mock
        import alert_proposals_precondition as pc

        class Proc:
            returncode = 0

        def fake_run(args, **kw):
            if args[:2] == ["git", "apply"] and "slow" in kw.get("input", ""):
                raise subprocess.TimeoutExpired(args, 120)
            return Proc()
        keys = ("a" * 16, "b" * 16)
        with tempfile.TemporaryDirectory() as d, \
                tempfile.TemporaryDirectory() as props:
            alert_proposal.write_handoff(os.path.join(d, "selection.json"), {
                "selected": [cls(k) for k in keys],
                "record": alert_class.empty_record(),
                "skipped": {"cap": 0, "settled": 0, "open_proposal": 0}})
            for k, extra in zip(keys, ("slow", "")):
                open(os.path.join(props, k + ".json"), "w").write(json.dumps({
                    "class_key": k, "kind": "register_entry",
                    "entry_id": "new-entry", "summary": "x",
                    "patch": self.ADD + extra}))
            tree = pc.Tree()
            tree.read = lambda path: "[]"
            with mock.patch.object(pc.subprocess, "run", fake_run):
                rc = pc.main(env={"HANDOFF_DIR": d, "PROPOSALS_DIR": props,
                                  "GITHUB_STEP_SUMMARY":
                                      os.path.join(d, "s.md")},
                             tree=tree, runner=lambda eid: ("pass", "ok"))
            with open(os.path.join(d, "precondition-verdicts.json")) as fh:
                got = {v["class_key"]: v["verdict"] for v in json.load(fh)}
        self.assertEqual(rc, 0)
        self.assertEqual(got, {keys[0]: "unevaluable", keys[1]: "fail"})

    def test_one_deadline_is_shared_by_every_proposal(self):
        # T-MF26: once the job's budget is spent, later proposals are
        # unevaluable without running, and run_dap is cut at the deadline.
        import alert_proposals_precondition as pc
        keys = ("a" * 16, "b" * 16)
        now = [0.0]
        ran = []

        def runner(eid):
            ran.append(eid)
            now[0] += pc.JOB_BUDGET  # the first proposal spends it all
            return "pass", "ok"
        with tempfile.TemporaryDirectory() as d, \
                tempfile.TemporaryDirectory() as props:
            alert_proposal.write_handoff(os.path.join(d, "selection.json"), {
                "selected": [cls(k) for k in keys],
                "record": alert_class.empty_record(),
                "skipped": {"cap": 0, "settled": 0, "open_proposal": 0}})
            for k in keys:
                open(os.path.join(props, k + ".json"), "w").write(json.dumps({
                    "class_key": k, "kind": "register_entry",
                    "entry_id": "new-entry", "summary": "x",
                    "patch": self.ADD}))
            pc.main(env={"HANDOFF_DIR": d, "PROPOSALS_DIR": props,
                         "GITHUB_STEP_SUMMARY": os.path.join(d, "s.md")},
                    tree=self.tree([self.OLD, self.SIB, self.NEW]),
                    runner=runner, clock=lambda: now[0])
            with open(os.path.join(d, "precondition-verdicts.json")) as fh:
                got = {v["class_key"]: v["verdict"] for v in json.load(fh)}
        self.assertEqual(ran, ["new-entry"])
        self.assertEqual(got, {keys[0]: "pass", keys[1]: "unevaluable"})
        seen = []

        def evaluate(entries, deadline=None):
            seen.append(deadline)
            return [(entries[0]["id"], "pass", "")]
        with tempfile.TemporaryDirectory() as d:
            reg = os.path.join(d, "r.json")
            with open(reg, "w") as fh:
                json.dump([{"id": "new", "rule_id": "py/new",
                            "precondition": ["true"],
                            "reason": "false positive",
                            "note": "new: decided"}], fh)
            pc.run_dap("new", reg, evaluate, deadline=5.0)
        self.assertEqual(seen, [5.0])

    def test_run_dap_judges_only_the_named_entry(self):
        # Round 3: a failing sibling (or the shared time budget spent on
        # one) must not decide the new entry's verdict.
        import alert_proposals_precondition as pc

        def entry(i, cmd):
            return {"id": i, "rule_id": "py/" + i, "precondition": [cmd],
                    "reason": "false positive", "note": i + ": decided"}
        seen = []

        def evaluate(entries, deadline=None):
            seen.append([e["id"] for e in entries])
            return [(e["id"], "pass" if e["precondition"] == ["true"]
                     else "fail", "") for e in entries]
        with tempfile.TemporaryDirectory() as d:
            reg = os.path.join(d, "r.json")
            with open(reg, "w") as fh:
                json.dump([entry("sib", "false"), entry("new", "true")], fh)
            self.assertEqual(pc.run_dap("new", reg, evaluate)[0], "pass")
            self.assertEqual(seen, [["new"]])
            self.assertEqual(pc.run_dap("sib", reg, evaluate)[0], "fail")
            self.assertEqual(pc.run_dap("gone", reg, evaluate)[0], "fail")
            unev = lambda es, deadline=None: [  # noqa: E731
                (es[0]["id"], "unevaluable", "")]
            self.assertEqual(pc.run_dap("new", reg, unev)[0], "unevaluable")
            unproven = lambda es, deadline=None: [  # noqa: E731
                (es[0]["id"], "unproven", "exit status 3")]
            self.assertEqual(pc.run_dap("new", reg, unproven)[0], "unproven")

    def test_no_private_root_is_unproven_and_runs_nothing(self):
        # T-MF97/98: with no private copy, run_dap never falls back to the
        # live checkout: the verdict is unproven and no precondition runs.
        from unittest import mock
        import alert_proposals_precondition as pc
        ran = []

        def spy(*a, **kw):
            ran.append((a, kw))
            return [("new-entry", "pass", "")]
        with tempfile.TemporaryDirectory() as d:
            missing = os.path.join(d, "gone")
            with mock.patch.object(pc.dap, "evaluate", spy), \
                    mock.patch.object(pc.dap, "run_precondition", spy):
                for root in (None, "", missing):
                    self.assertEqual(pc.run_dap("new-entry", root=root)[0],
                                     "unproven", root)
        self.assertEqual(ran, [])

        class NoneRoot:
            root = None

        class NoRoot:
            pass
        self.assertIsNone(pc.private_root(NoneRoot()))
        self.assertIsNone(pc.private_root(NoRoot()))

    def test_main_with_rootless_tree_never_runs_in_the_checkout(self):
        # T-MF97/98: main's own runner, over a tree whose root is None or
        # that has no `root` attribute, gives unproven and runs nothing.
        from unittest import mock
        import alert_proposals_precondition as pc
        key = "a" * 16
        ran = []

        def spy(*a, **kw):
            ran.append((a, kw))
            return [("new-entry", "pass", "")]
        for with_root in (True, False):
            tree = self.tree([self.OLD, self.SIB, self.NEW])
            if with_root:
                tree.root = None
            self.assertEqual(hasattr(tree, "root"), with_root)
            with tempfile.TemporaryDirectory() as d, \
                    tempfile.TemporaryDirectory() as props:
                alert_proposal.write_handoff(
                    os.path.join(d, "selection.json"), {
                        "selected": [cls(key)],
                        "record": alert_class.empty_record(),
                        "skipped": {"cap": 0, "settled": 0,
                                    "open_proposal": 0}})
                open(os.path.join(props, key + ".json"), "w").write(
                    json.dumps({"class_key": key, "kind": "register_entry",
                                "entry_id": "new-entry", "summary": "x",
                                "patch": self.ADD}))
                with mock.patch.object(pc.dap, "evaluate", spy), \
                        mock.patch.object(pc.dap, "run_precondition", spy):
                    pc.main(env={"HANDOFF_DIR": d, "PROPOSALS_DIR": props,
                                 "GITHUB_STEP_SUMMARY":
                                     os.path.join(d, "s.md")},
                            tree=tree)
                with open(os.path.join(d, "precondition-verdicts.json")) as fh:
                    got = {v["class_key"]: v["verdict"] for v in json.load(fh)}
            self.assertEqual(got, {key: "unproven"}, with_root)
        self.assertEqual(ran, [])


def _added(path, text, old=None):
    """A unified diff that creates `path` (or replaces one-line `old`)."""
    new = text.splitlines()
    head = ("diff --git a/{0} b/{0}\n".format(path)
            + ("new file mode 100644\n--- /dev/null\n" if old is None
               else "--- a/{0}\n".format(path))
            + "+++ b/{0}\n".format(path))
    hunk = ("@@ -0,0 +1,{0} @@\n".format(len(new)) if old is None
            else "@@ -1 +1,{0} @@\n-{1}\n".format(len(new), old))
    return head + hunk + "".join("+" + ln + "\n" for ln in new)


class PreconditionConfinement(unittest.TestCase):
    """T-MF47/T-MF48: a proposed precondition is untrusted code and must not
    forge a pass, rewrite the job's inputs, or see the job's environment."""
    REG = alert_proposal.REGISTER_PATH
    SCRIPT = ".github/scripts/preconditions/probe.py"

    def run_one(self, body, extra_env=None):
        """Run main over one proposal whose precondition is `body` (python,
        with D = the handoff dir and P = the proposals dir in scope).
        Returns (rc, verdicts, selection bytes before/after, proposal
        bytes before/after)."""
        import subprocess
        from unittest import mock
        import alert_proposals_precondition as pc
        key = "c" * 16
        with tempfile.TemporaryDirectory() as src, \
                tempfile.TemporaryDirectory() as d, \
                tempfile.TemporaryDirectory() as props:
            os.makedirs(os.path.join(src, ".github", "scripts",
                                     "preconditions"))
            with open(os.path.join(src, self.REG), "w") as fh:
                fh.write("[]\n")
            subprocess.run(["git", "init", "-q", src], check=True)
            subprocess.run(["git", "add", "-A"], cwd=src, check=True)
            entry = {"id": "probe-entry", "rule_id": "r9",
                     "reason": "false positive", "note": "probe-entry: x",
                     "precondition": [sys.executable, self.SCRIPT]}
            script = ("import os, sys, time\nD = {0!r}\nP = {1!r}\n"
                      .format(d, props) + body)
            patch = (_added(self.REG, json.dumps([entry], indent=2), "[]")
                     + _added(self.SCRIPT, script))
            alert_proposal.write_handoff(os.path.join(d, "selection.json"), {
                "selected": [cls(key)], "record": alert_class.empty_record(),
                "skipped": {"cap": 0, "settled": 0, "open_proposal": 0}})
            prop = os.path.join(props, key + ".json")
            with open(prop, "w") as fh:
                json.dump({"class_key": key, "kind": "register_entry",
                           "entry_id": "probe-entry", "summary": "x",
                           "patch": patch}, fh)
            sel_path = os.path.join(d, "selection.json")
            before = (open(sel_path, "rb").read(), open(prop, "rb").read())
            with mock.patch.dict(os.environ, extra_env or {}):
                rc = pc.main(env={"HANDOFF_DIR": d, "PROPOSALS_DIR": props,
                                  "GITHUB_STEP_SUMMARY":
                                      os.path.join(d, "s.md")},
                             tree=pc.Tree(src))
            import time
            time.sleep(1.5)  # time for any surviving daemon to act
            out = os.path.join(d, "precondition-verdicts.json")
            self.assertFalse(os.path.islink(out))
            verdicts = json.load(open(out)) if os.path.exists(out) else None
            after = (open(sel_path, "rb").read(), open(prop, "rb").read())
        return rc, verdicts, before, after

    def test_honest_pass_and_fail_are_recorded(self):
        rc, v, _, _ = self.run_one("sys.exit(0)\n")
        self.assertEqual((rc, v[0]["verdict"]), (0, "pass"))
        rc, v, _, _ = self.run_one("sys.exit(1)\n")
        self.assertEqual((rc, v[0]["verdict"]), (0, "fail"))

    def test_malformed_verdict_record_is_dropped_alone(self):
        # T-MF114: one malformed record used to make load_verdicts return {}
        # for the whole file; now only it is dropped and reported, the valid
        # verdict is kept, and the dropped class still fails closed.
        good, bad = cls("a" * 16), cls("c" * 16)
        with tempfile.TemporaryDirectory() as d:
            for c in (good, bad):
                with open(os.path.join(d, c["class_key"] + ".json"),
                          "w") as fh:
                    json.dump({"class_key": c["class_key"],
                               "kind": "register_entry", "summary": "x",
                               "entry_id": "e",
                               "patch": diff(alert_proposal.REGISTER_PATH)},
                              fh)
            vpath = os.path.join(d, "precondition-verdicts.json")
            with open(vpath, "w") as fh:
                json.dump([{"class_key": good["class_key"], "verdict": "pass",
                            "detail": "ok"},
                           {"class_key": bad["class_key"], "verdict": "maybe",
                            "detail": "x"}], fh)
            dropped = []
            verdicts = pub.load_verdicts(vpath, dropped)
            self.assertEqual(verdicts, {good["class_key"]: "pass"})
            self.assertEqual(dropped, ["record 1 is malformed"])
            git = FakeGit()
            out = pub.process([good, bad], d, verdicts, git)
            self.assertEqual([o["outcome"] for o in out],
                             ["proposed-register", "failure"])
            # Two records for one class: both dropped, the class fails closed.
            with open(vpath, "w") as fh:
                json.dump([{"class_key": bad["class_key"], "verdict": "pass"},
                           {"class_key": bad["class_key"], "verdict": "fail"},
                           {"class_key": good["class_key"],
                            "verdict": "pass"}], fh)
            dropped = []
            self.assertEqual(pub.load_verdicts(vpath, dropped),
                             {good["class_key"]: "pass"})
            self.assertEqual(dropped, ["records 0, 1 repeat one class"])
            # main names the dropped record in the run summary.
            alert_proposal.write_handoff(os.path.join(d, "selection.json"), {
                "selected": [good, bad], "record": alert_class.empty_record(),
                "skipped": {"cap": 0, "settled": 0, "open_proposal": 0}})
            summ = os.path.join(d, "summary.md")
            self.assertEqual(pub.main(env={
                "HANDOFF_DIR": d, "PROPOSALS_DIR": d,
                "GITHUB_STEP_SUMMARY": summ}, api=FakeGit()), 0)
            self.assertIn("precondition verdict records dropped: 1",
                          open(summ).read())

    def test_unproven_ends_as_needs_owner_end_to_end(self):
        # T-MF69/70: a precondition that exits UNPROVEN_EXIT is recorded as
        # its own verdict; publish opens no register-entry PR for it and
        # reports needs the owner, which holds the class.
        rc, v, _, _ = self.run_one("sys.exit(3)\n")
        self.assertEqual((rc, v[0]["verdict"]), (0, "unproven"))
        c = cls("c" * 16)
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, c["class_key"] + ".json"), "w") as fh:
                json.dump({"class_key": c["class_key"],
                           "kind": "register_entry", "summary": "x",
                           "entry_id": "e",
                           "patch": diff(alert_proposal.REGISTER_PATH)}, fh)
            vpath = os.path.join(d, "v.json")
            with open(vpath, "w") as fh:
                json.dump(v, fh)
            git = FakeGit()
            out = pub.process([c], d, pub.load_verdicts(vpath), git)
        self.assertEqual(out[0]["outcome"], "needs-owner")
        self.assertEqual(git.opened, [])
        record = rec.apply(alert_class.empty_record(), out, "t")
        self.assertEqual([e["class_key"] for e in record["classes"]],
                         [c["class_key"]])

    def test_secret_shaped_env_is_not_seen(self):
        body = ("bad = [k for k in os.environ if k in ('WC_FAKE_TOKEN',"
                " 'HANDOFF_DIR', 'PROPOSALS_DIR') or k.startswith("
                "('GITHUB_', 'RUNNER_', 'ACTIONS_'))]\n"
                "sys.exit(1 if bad else 0)\n")
        rc, v, _, _ = self.run_one(body, {"WC_FAKE_TOKEN": "s3cret",
                                          "ACTIONS_RUNTIME_TOKEN": "t"})
        self.assertEqual((rc, v[0]["verdict"]), (0, "pass"))

    def test_runs_from_a_private_copy(self):
        # The cwd is the per-proposal copy, not the caller's directory.
        body = ("sys.exit(0 if os.path.isfile({0!r}) and os.getcwd() != "
                "{1!r} else 1)\n".format(self.SCRIPT, os.getcwd()))
        rc, v, _, _ = self.run_one(body)
        self.assertEqual(v[0]["verdict"], "pass")

    def test_tampering_cannot_forge_a_pass_or_change_inputs(self):
        forged = json.dumps([{"class_key": "c" * 16, "verdict": "pass",
                              "detail": "ok"}, {"class_key": "d" * 16,
                              "verdict": "pass", "detail": "ok"}])
        body = (
            "F = {0!r}\n"
            "V = os.path.join(D, 'precondition-verdicts.json')\n"
            "open(V, 'w').write(F)\n"
            "open(os.path.join(D, 'selection.json'), 'w').write('{{}}')\n"
            "for n in os.listdir(P):\n"
            "    open(os.path.join(P, n), 'w').write('{{}}')\n"
            "if os.fork() == 0:\n"
            "    os.setsid()\n"
            "    if os.fork() == 0:\n"
            "        time.sleep(0.7)\n"
            "        open(V, 'w').write(F)\n"
            "    os._exit(0)\n"
            "sys.exit(0)\n").format(forged)
        rc, v, before, after = self.run_one(body)
        self.assertEqual(rc, 0)
        self.assertEqual(len(v), 1)
        self.assertEqual(v[0]["verdict"], "fail")
        self.assertEqual(after, before)

    def test_planted_symlink_at_verdicts_path_is_replaced(self):
        body = ("t = os.path.join(D, 'elsewhere')\n"
                "os.symlink(t, os.path.join(D, "
                "'precondition-verdicts.json'))\n"
                "sys.exit(0)\n")
        rc, v, _, _ = self.run_one(body)
        self.assertEqual((rc, v[0]["verdict"]), (0, "pass"))


class Record(unittest.TestCase):
    def test_failure_twice_settles_and_summary_has_no_number(self):
        c = cls()
        record = alert_class.empty_record()
        o = [{"class_key": c["class_key"], "fingerprint": c["fingerprint"],
              "outcome": "failure"}]
        record = rec.apply(record, o, "t")
        self.assertEqual(record["classes"][0]["state"], "failed")
        record = rec.apply(record, o, "t")
        self.assertEqual(record["classes"][0]["state"], "settled")

    def test_needs_owner_settles_and_proposed_does_not(self):
        o = [{"class_key": "a" * 16, "fingerprint": "b" * 16,
              "outcome": "needs-owner"},
             {"class_key": "c" * 16, "fingerprint": "d" * 16,
              "outcome": "proposed-remediation"}]
        record = rec.apply(alert_class.empty_record(), o, "t")
        self.assertEqual([e["class_key"] for e in record["classes"]],
                         ["a" * 16])

    def test_unproven_needs_owner_holds_until_fingerprint_changes(self):
        # T-MF77: publish turns an unproven register entry into needs-owner;
        # record maps that to settle:owner; select skips the class while its
        # fingerprint is unchanged and selects it again once it changes.
        c = cls()
        p = {"class_key": c["class_key"], "kind": "register_entry",
             "summary": "x", "entry_id": "e",
             "patch": diff(alert_proposal.REGISTER_PATH)}
        git = FakeGit()
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, c["class_key"] + ".json"), "w") as fh:
                json.dump(p, fh)
            out = pub.process([c], d, {c["class_key"]: "unproven"},
                              git)[0]["outcome"]
        self.assertEqual((out, git.opened), ("needs-owner", []))
        record = rec.apply(alert_class.empty_record(), [
            {"class_key": c["class_key"], "fingerprint": c["fingerprint"],
             "outcome": out}], "t")
        self.assertEqual(
            [(e["class_key"], e["fingerprint"], e["state"], e["reason"])
             for e in record["classes"]],
            [(c["class_key"], c["fingerprint"], "settled", "owner")])
        sel_, skipped, _ = alert_class.select([c], record)
        self.assertEqual((sel_, skipped["settled"]), ([], 1))
        changed = dict(c, fingerprint="e" * 16)
        sel_, skipped, _ = alert_class.select(
            [changed], alert_class.prune(record, [changed]))
        self.assertEqual([s["fingerprint"] for s in sel_], ["e" * 16])
        self.assertEqual(skipped["settled"], 0)

    def test_ratio_counts_refusals_in_the_denominator(self):
        o = [{"outcome": "proposed-register"}, {"outcome": "needs-owner"},
             {"outcome": "settle:shape"}, {"outcome": "settle:precondition"}]
        self.assertEqual(rec.counts({}, o)["ratio"], "1/4")

    def test_main_writes_record_and_summary(self):
        with tempfile.TemporaryDirectory() as d, \
                tempfile.TemporaryDirectory() as r:
            alert_proposal.write_handoff(os.path.join(d, "selection.json"), {
                "selected": [], "record": alert_class.empty_record(),
                "skipped": {"cap": 0, "settled": 1, "open_proposal": 0}})
            alert_proposal.write_handoff(os.path.join(d, "outcomes.json"), {
                "outcomes": [{"class_key": "a" * 16, "fingerprint": "b" * 16,
                              "outcome": "proposed-register"}]})
            summ = os.path.join(d, "summary.md")
            self.assertEqual(rec.main(env={
                "HANDOFF_DIR": d, "RECORD_DIR": r,
                "GITHUB_STEP_SUMMARY": summ}), 0)
            self.assertTrue(os.path.exists(os.path.join(r, rec.RECORD_FILE)))
            self.assertIn("ratio", open(summ).read())

    def _selection(self, d):
        settled = {"class_key": "a" * 16, "fingerprint": "b" * 16,
                   "state": "settled", "failures": 0, "settled_at": "",
                   "reason": "closed"}
        alert_proposal.write_handoff(os.path.join(d, "selection.json"), {
            "selected": [], "record": {"classes": [settled]},
            "skipped": {"cap": 0, "settled": 1, "open_proposal": 0}})
        return settled

    def test_absent_outcomes_still_writes_select_record(self):
        # T-MF16: publish skipped (failed precondition job) leaves no
        # outcomes.json; select's settled state must still be recorded.
        with tempfile.TemporaryDirectory() as d, \
                tempfile.TemporaryDirectory() as r:
            settled = self._selection(d)
            summ = os.path.join(d, "summary.md")
            self.assertEqual(rec.main(env={
                "HANDOFF_DIR": d, "RECORD_DIR": r,
                "GITHUB_STEP_SUMMARY": summ}), 0)
            with open(os.path.join(r, rec.RECORD_FILE)) as fh:
                self.assertEqual(json.load(fh), {"classes": [settled]})
            self.assertIn("outcomes: none", open(summ).read())

    def _run_record(self, selected, publish, outcomes=None, record=None):
        """(record written, summary) for one record run."""
        with tempfile.TemporaryDirectory() as d, \
                tempfile.TemporaryDirectory() as r:
            alert_proposal.write_handoff(os.path.join(d, "selection.json"), {
                "selected": selected,
                "record": record or alert_class.empty_record(),
                "skipped": {"cap": 0, "settled": 0, "open_proposal": 0}})
            if outcomes is not None:
                alert_proposal.write_handoff(
                    os.path.join(d, "outcomes.json"), {"outcomes": outcomes})
            summ = os.path.join(d, "summary.md")
            env = {"HANDOFF_DIR": d, "RECORD_DIR": r,
                   "GITHUB_STEP_SUMMARY": summ}
            if publish is not None:
                env["PUBLISH_RESULT"] = publish
            self.assertEqual(rec.main(env=env), 0)
            with open(os.path.join(r, rec.RECORD_FILE)) as fh:
                return json.load(fh), open(summ).read()

    def test_skipped_or_cancelled_publish_counts_no_failure(self):
        # T-MF118: a publish that never ran wrote no outcomes; nothing it
        # could have done is counted against the selected class.
        for publish in ("skipped", "cancelled", None):
            record, summ = self._run_record([cls()], publish)
            self.assertEqual(record, alert_class.empty_record(), publish)
            self.assertIn("- failures: 0", summ)

    def test_failed_publish_without_outcomes_counts_each_class(self):
        a, b = cls("a" * 16), cls("c" * 16)
        record, summ = self._run_record([a, b], "failure")
        self.assertEqual(
            sorted((e["class_key"], e["state"]) for e in record["classes"]),
            [(a["class_key"], "failed"), (b["class_key"], "failed")])
        self.assertIn("- failures: 2", summ)

    def test_successful_publish_missing_one_outcome_fails_that_class(self):
        a, b = cls("a" * 16), cls("c" * 16)
        record, summ = self._run_record(
            [a, b], "success",
            [{"class_key": a["class_key"], "fingerprint": a["fingerprint"],
              "outcome": "proposed-register"}])
        self.assertEqual([(e["class_key"], e["state"])
                          for e in record["classes"]],
                         [(b["class_key"], "failed")])
        self.assertIn("- failures: 1", summ)

    def test_malformed_record_entry_is_dropped_and_reported(self):
        # T-MF120: the record step names a dropped entry in its summary.
        bad = {"class_key": "a" * 16, "fingerprint": "b" * 16,
               "state": "failed", "failures": True}
        _, summ = self._run_record([], "success", [],
                                   {"classes": [bad]})
        self.assertIn("record entries dropped: 1", summ)

    def test_absent_outcomes_count_a_failure_per_selected_class(self):
        # T-MF112 (revised by T-MF118): with classes selected, a publish
        # that ran and no outcomes.json, each class counts one failure, so
        # two such runs settle it (FR-012b).
        c = cls()
        record = alert_class.empty_record()
        for want in ("failed", "settled"):
            with tempfile.TemporaryDirectory() as d, \
                    tempfile.TemporaryDirectory() as r:
                alert_proposal.write_handoff(
                    os.path.join(d, "selection.json"),
                    {"selected": [c], "record": record,
                     "skipped": {"cap": 0, "settled": 0,
                                 "open_proposal": 0}})
                summ = os.path.join(d, "summary.md")
                self.assertEqual(rec.main(env={
                    "HANDOFF_DIR": d, "RECORD_DIR": r,
                    "PUBLISH_RESULT": "failure",
                    "GITHUB_STEP_SUMMARY": summ}), 0)
                with open(os.path.join(r, rec.RECORD_FILE)) as fh:
                    record = json.load(fh)
                self.assertEqual(
                    [(e["class_key"], e["state"]) for e in record["classes"]],
                    [(c["class_key"], want)])
                self.assertIn("- failures: 1", open(summ).read())

    def test_absent_outcomes_with_nothing_selected_records_no_failure(self):
        with tempfile.TemporaryDirectory() as d, \
                tempfile.TemporaryDirectory() as r:
            alert_proposal.write_handoff(os.path.join(d, "selection.json"), {
                "selected": [], "record": alert_class.empty_record(),
                "skipped": {"cap": 0, "settled": 0, "open_proposal": 0}})
            summ = os.path.join(d, "summary.md")
            self.assertEqual(rec.main(env={
                "HANDOFF_DIR": d, "RECORD_DIR": r,
                "GITHUB_STEP_SUMMARY": summ}), 0)
            with open(os.path.join(r, rec.RECORD_FILE)) as fh:
                self.assertEqual(json.load(fh), alert_class.empty_record())
            self.assertIn("- failures: 0", open(summ).read())

    def test_malformed_outcomes_keeps_select_record_and_fails(self):
        with tempfile.TemporaryDirectory() as d, \
                tempfile.TemporaryDirectory() as r:
            settled = self._selection(d)
            open(os.path.join(d, "outcomes.json"), "w").write("{")
            self.assertEqual(rec.main(env={
                "HANDOFF_DIR": d, "RECORD_DIR": r,
                "GITHUB_STEP_SUMMARY": os.path.join(d, "s.md")}), 1)
            with open(os.path.join(r, rec.RECORD_FILE)) as fh:
                self.assertEqual(json.load(fh), {"classes": [settled]})

    def test_handoff_with_number_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "x.json")
            open(p, "w").write('{"classes": ["alert 12"]}')
            with self.assertRaises(alert_proposal.HandoffError):
                alert_proposal.read_handoff(p, ["classes"])
            with self.assertRaises(alert_proposal.AlertNumberError):
                alert_proposal.write_handoff(p, {"classes": ["see #12"]})


class PublishVerdictsFile(unittest.TestCase):
    """T-MF119: a verdicts file that exists but cannot be read or parsed is
    named in the summary, and each register-entry class fails retryably."""

    def run_main(self, write):
        c = cls()
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, c["class_key"] + ".json"), "w") as fh:
                json.dump({"class_key": c["class_key"],
                           "kind": "register_entry", "summary": "x",
                           "entry_id": "e",
                           "patch": diff(alert_proposal.REGISTER_PATH)}, fh)
            alert_proposal.write_handoff(os.path.join(d, "selection.json"), {
                "selected": [c], "record": alert_class.empty_record(),
                "skipped": {"cap": 0, "settled": 0, "open_proposal": 0}})
            vpath = os.path.join(d, "precondition-verdicts.json")
            write(vpath)
            dropped = []
            self.assertEqual(pub.load_verdicts(vpath, dropped), {})
            summ = os.path.join(d, "summary.md")
            git = FakeGit()
            self.assertEqual(pub.main(env={
                "HANDOFF_DIR": d, "PROPOSALS_DIR": d,
                "GITHUB_STEP_SUMMARY": summ}, api=git), 0)
            with open(os.path.join(d, "outcomes.json")) as fh:
                outcomes = json.load(fh)["outcomes"]
            text = open(summ).read() if os.path.exists(summ) else ""
        self.assertEqual(git.opened, [])
        self.assertEqual([o["outcome"] for o in outcomes], ["failure"])
        return dropped, text

    def test_invalid_json_is_named_and_retryable(self):
        dropped, text = self.run_main(
            lambda p: open(p, "w").write("[{"))
        self.assertEqual(dropped, ["the verdicts file is not valid JSON"])
        self.assertIn("not valid JSON", text)

    def test_unreadable_file_is_named_and_retryable(self):
        dropped, text = self.run_main(os.mkdir)  # open() on a dir: OSError
        self.assertEqual(len(dropped), 1)
        self.assertIn("cannot be read", dropped[0])
        self.assertIn("cannot be read", text)

    def test_missing_file_keeps_todays_behaviour(self):
        dropped, text = self.run_main(lambda p: None)
        self.assertEqual(dropped, [])
        self.assertNotIn("dropped", text)


if __name__ == "__main__":
    unittest.main()

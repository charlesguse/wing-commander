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
import alert_artifact_digest as dg  # noqa: E402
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

    def list_alerts(self, pull_requests=True):
        return self.alerts

    def read_file(self, path, sha):
        return SRC


class FakePrs:
    def __init__(self, prs):
        self.prs = prs

    def proposal_prs(self):
        return self.prs


BASE = "0123456789abcdef0123456789abcdef01234567"


class FakeGit:
    def __init__(self, applies=True, ok=True, detail="", head=BASE):
        self._applies, self._ok, self.opened = applies, ok, []
        self._detail, self._head = detail, head

    def applies(self, patch):
        return self._applies

    def head(self):
        return self._head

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


def agent_outputs(props_dir, keys):
    """`toJSON(needs.agent.outputs)` for the proposals now in `props_dir`:
    `d<slot>` = `<key>:<sha256>` (T-MF148)."""
    return json.dumps({"d{0}".format(n): "{0}:{1}".format(
        k, dg.sha256(os.path.join(props_dir, k + ".json")) or dg.ABSENT)
        for n, k in enumerate(keys)})


def handoff_env(d, props_dir=None, keys=()):
    """The digest env a consumer gets: selection (and outcomes) as they are
    in `d` now, and the proposals' digests."""
    env = {"SELECTION_SHA256": dg.sha256(os.path.join(d, "selection.json"))
           or ""}
    out = dg.sha256(os.path.join(d, "outcomes.json"))
    if out:
        env["OUTCOMES_SHA256"] = out
    if props_dir is not None:
        env["PROPOSAL_DIGESTS"] = agent_outputs(props_dir, keys)
    return env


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

    def test_a_pull_requests_alert_never_becomes_a_class(self):
        # The dismissal lists each open pull request's refs too; here the
        # agent would work on code main does not have, and an outsider's
        # pull request would choose the classes. Main's own still count.
        on_pr = dict(alert(2), rule={"id": "only-on-pr", "description": "d"})

        class Gh(rd.dda.Api):
            def _gh(self, args):
                path = args[-1]
                if "pulls?" in path:
                    body = [{"number": 7}]
                elif "ref=refs/pull/7/" in path:
                    body = [on_pr]
                else:
                    body = [alert(1)]
                return 0, json.dumps([body]), ""

            def read_file(self, path, sha):
                return SRC
        with tempfile.TemporaryDirectory() as d:
            reg = os.path.join(d, "reg.json")
            with open(reg, "w") as fh:
                fh.write("[]")
            self.assertEqual(rd.main(env={"HANDOFF_DIR": d, "REGISTER": reg},
                                     api=Gh("o/r")), 0)
            with open(os.path.join(d, "classes.json")) as fh:
                classes = json.load(fh)["classes"]
        self.assertEqual([c["rule_id"] for c in classes], ["r"])

    def test_listing_failure_is_visible(self):
        class Bad:
            def list_alerts(self, pull_requests=True):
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

    ENTRY = {"id": "e-one", "rule_id": "r", "reason": "false positive",
             "note": "e-one: generated values only", "precondition": ["true"]}
    COMMIT = "c" * 40

    def run_judged(self, alerts, entries, verdict=None, commit=None,
                   verdicts=True):
        """T-MF162: read with a verdicts file as the preconditions step
        writes it; (rc, classes, summary)."""
        from wc_decided_alert_register import read_register, \
            verdicts_document
        with tempfile.TemporaryDirectory() as d:
            reg = os.path.join(d, "reg.json")
            with open(reg, "w") as fh:
                json.dump(list(entries), fh)
            _, digest = read_register(reg)
            vdir = os.path.join(d, "v")
            os.mkdir(vdir)
            if verdicts:
                records = [] if verdict is None else [
                    ("e-one", verdict, "exit status 0")]
                with open(os.path.join(vdir, "verdicts.json"), "w") as fh:
                    json.dump(verdicts_document(
                        digest, commit or self.COMMIT, records), fh)
            summ = os.path.join(d, "s.md")
            env = {"HANDOFF_DIR": d, "REGISTER": reg, "VERDICTS_DIR": vdir,
                   "CHECKOUT_COMMIT": self.COMMIT,
                   "GITHUB_STEP_SUMMARY": summ}
            rc = rd.main(env=env, api=FakeReadApi(alerts))
            data = json.load(open(os.path.join(d, "classes.json")))
            return rc, data["classes"], open(summ).read()

    def test_matched_alert_dropped_only_on_a_passing_verdict(self):
        # (i) pass: the dismissal will dismiss it, so it is dropped.
        rc, classes, summ = self.run_judged([alert(4242)], [self.ENTRY],
                                            "pass")
        self.assertEqual((rc, classes), (0, []))
        self.assertIn("matched by a register entry: 1", summ)
        self.assertIn("kept in classes): 0", summ)

    def test_matched_possibly_reopened_alert_is_kept_not_dropped(self):
        # The dismissal layer leaves an open, never-dismissed alert with
        # updated_at > created_at open (left-open:possibly-reopened), so a
        # passing verdict must not drop it as matched.
        rc, classes, summ = self.run_judged(
            [alert(4242, updated="2026-02-01T00:00:00Z")], [self.ENTRY],
            "pass")
        self.assertEqual((rc, len(classes)), (0, 1))
        self.assertIn("matched by a register entry: 0", summ)
        self.assertIn("kept in classes): 1", summ)

    def test_matched_alert_held_unless_the_verdict_passed(self):
        # (ii) fail, unproven, unevaluable, no record, a rejected verdicts
        # file (another commit), no file at all, or a malformed sibling
        # entry of the rule: the dismissal will not dismiss it, so it stays
        # in its class and is listed as held by class key and entry id.
        bad = {"id": "e-two", "rule_id": "r"}
        cases = [dict(verdict="fail"), dict(verdict="unproven"),
                 dict(verdict="unevaluable"), dict(verdict=None),
                 dict(verdict="pass", commit="d" * 40),
                 dict(verdict="pass", verdicts=False)]
        for kw in cases:
            rc, classes, summ = self.run_judged(
                [alert(4242), alert(4243)], [self.ENTRY], **kw)
            self.assertEqual((rc, len(classes)), (0, 1), kw)
            self.assertEqual(classes[0]["count"], 2, kw)
            self.assertIn("class `{0}`, entry `e-one`".format(
                classes[0]["class_key"]), summ, kw)
            self.assertIn("kept in classes): 1", summ, kw)
            self.assertIn("matched by a register entry: 0", summ, kw)
            # (iii) no alert number in the summary.
            self.assertNotIn("4242", summ)
            self.assertFalse(alert_proposal.has_alert_number(summ))
        rc, classes, summ = self.run_judged([alert(4242)], [self.ENTRY, bad],
                                            "pass")
        self.assertEqual(len(classes), 1)
        self.assertIn("entry `e-one`", summ)
        # The rejected or missing file is said so.
        _, _, summ = self.run_judged([alert(1)], [self.ENTRY], "pass",
                                     verdicts=False)
        self.assertIn("register verdicts unavailable", summ)

    def test_verdict_logic_is_the_dismissal_layers(self):
        # The one home of the verdict read is dismiss_decided_alerts.
        import inspect
        src = inspect.getsource(rd)
        self.assertIn("dda.entry_verdict(", src)
        self.assertIn("dda.load_verdicts(", src)
        self.assertNotIn("def entry_verdict", src)
        self.assertNotIn("read_verdicts(", src)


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
            self.assertEqual(sel.main(env={"HANDOFF_DIR": d, "PREVIOUS_FETCH": "none"},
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
            self.assertEqual(sel.main(env={"HANDOFF_DIR": d, "PREVIOUS_FETCH": "none"},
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
            self.assertEqual(sel.main(env={"HANDOFF_DIR": d, "PREVIOUS_FETCH": "none"}, api=sel.Api(
                "o/r", run=run(json.dumps(pages)))), 0)
            self.assertEqual(sel.main(env={"HANDOFF_DIR": d, "PREVIOUS_FETCH": "none"}, api=sel.Api(
                "o/r", run=run("[]", rc=1))), 1)

    def test_cap(self):
        with tempfile.TemporaryDirectory() as d:
            cs = [cls("{0:016x}".format(i), "f" * 16) for i in range(12)]
            alert_proposal.write_handoff(os.path.join(d, "classes.json"),
                                         {"classes": cs})
            sel.main(env={"HANDOFF_DIR": d, "PREVIOUS_FETCH": "none"}, api=FakePrs([]))
            out = json.load(open(os.path.join(d, "selection.json")))
            self.assertEqual(len(out["selected"]), 10)
            self.assertEqual(out["skipped"]["cap"], 2)


class SelectDamagedRecord(unittest.TestCase):
    """T-MF129: a previous record that cannot be read, is not JSON or has
    the wrong top level is reported and selects nothing, so a settled class
    is not selected again."""

    def run_sel(self, write, fetch="found"):
        c = cls()
        with tempfile.TemporaryDirectory() as d:
            alert_proposal.write_handoff(os.path.join(d, "classes.json"),
                                         {"classes": [c]})
            prev = os.path.join(d, "prev.json")
            write(prev)
            summ = os.path.join(d, "s.md")
            env = {"HANDOFF_DIR": d, "PREVIOUS_RECORD": prev,
                   "GITHUB_STEP_SUMMARY": summ}
            if fetch is not None:
                env["PREVIOUS_FETCH"] = fetch
            rc = sel.main(env=env, api=FakePrs([]))
            with open(os.path.join(d, "selection.json")) as fh:
                out = json.load(fh)
            return rc, out, open(summ).read()

    def test_damaged_record_selects_nothing_and_is_reported(self):
        for write, why in (
                (os.mkdir, "cannot be read"),
                (lambda p: open(p, "w").write("{not json"), "not valid JSON"),
                (lambda p: open(p, "w").write("[]"), "`classes` array"),
                (lambda p: open(p, "w").write('{"classes": {}}'),
                 "`classes` array")):
            rc, out, summ = self.run_sel(write)
            self.assertEqual(rc, 1, why)
            self.assertEqual(out["selected"], [], why)
            self.assertIn("**FAILED**", summ)
            self.assertIn(why, summ)

    def test_readable_record_still_settles_and_missing_is_first_run(self):
        c = cls()
        settled = {"classes": [{"class_key": c["class_key"],
                                "fingerprint": c["fingerprint"],
                                "state": "settled", "failures": 0,
                                "settled_at": "t", "reason": "owner"}]}
        rc, out, _ = self.run_sel(
            lambda p: open(p, "w").write(json.dumps(settled)))
        self.assertEqual((rc, out["selected"]), (0, []))
        rc, out, _ = self.run_sel(lambda p: None, fetch="none")
        self.assertEqual((rc, len(out["selected"])), (0, 1))

    def _settled_writer(self):
        c = cls()
        settled = {"classes": [{"class_key": c["class_key"],
                                "fingerprint": c["fingerprint"],
                                "state": "settled", "failures": 0,
                                "settled_at": "t", "reason": "owner"}]}
        return lambda p: open(p, "w").write(json.dumps(settled))

    def test_failed_fetch_selects_no_settled_class(self):
        # T-MF151: a failed fetch (or no status at all) selects nothing and
        # says so; it is never read as a first run, which would select the
        # settled class again.
        for fetch in ("failed", "", None, "bogus"):
            for write in (lambda p: None, self._settled_writer()):
                rc, out, summ = self.run_sel(write, fetch=fetch)
                self.assertEqual((rc, out["selected"]), (1, []), fetch)
                self.assertIn("could not be fetched", summ)
        # "found" with no file is a failure too.
        rc, out, summ = self.run_sel(lambda p: None, fetch="found")
        self.assertEqual((rc, out["selected"]), (1, []))
        self.assertIn("missing", summ)

    def test_fetch_previous_tells_none_from_failed(self):
        class Proc:
            def __init__(self, rc, out=""):
                self.returncode, self.stdout = rc, out

        def runner(runs, arts=None, list_rc=0, art_rc=0, dl_rc=0,
                   write=True, pages=None):
            def run(argv, **kw):
                if argv[1] == "api" and "/workflows/" in argv[2]:
                    if pages is not None:
                        pages.append(argv[2])
                    page = int(argv[2].rsplit("page=", 1)[1])
                    size = sel.FETCH_RUNS
                    chunk = runs[(page - 1) * size:page * size]
                    return Proc(list_rc, json.dumps(
                        {"workflow_runs": [{"id": i} for i in chunk]}))
                if argv[1] == "api":
                    rid = int(argv[2].split("/")[5])
                    return Proc(art_rc, json.dumps(
                        {"artifacts": (arts or {}).get(rid, [])}))
                if argv[1:3] == ["run", "download"]:
                    if write and dl_rc == 0:
                        dest = argv[argv.index("--dir") + 1]
                        open(os.path.join(dest, "settled-classes.json"),
                             "w").write("{}")
                    return Proc(dl_rc)
                raise AssertionError(argv)
            return run
        art = [{"name": sel.RECORD_ARTIFACT, "expired": False}]
        expired = [{"name": sel.RECORD_ARTIFACT, "expired": True}]
        cases = [
            (runner([]), sel.NONE),                      # first run
            (runner([3, 2], {}), sel.NONE),              # none holds one
            (runner([3, 2], {2: art}), sel.FOUND),       # walk back
            (runner([3], list_rc=1), sel.FAILED),        # list failed
            (runner([3], {3: art}, art_rc=1), sel.FAILED),
            (runner([3], {3: art}, dl_rc=1), sel.FAILED),  # download failed
            (runner([3], {3: expired}), sel.EXPIRED),    # expired
            (runner([3], {3: art}, write=False), sel.FAILED),
        ]
        for n, (run, want) in enumerate(cases):
            with tempfile.TemporaryDirectory() as d:
                self.assertEqual(sel.fetch_previous("o/r", d, run), want, n)
        # T-MF159 (ii): more than FETCH_RUNS newest runs hold no record (they
        # failed), and an older one does: the walk pages back and finds it.
        many = list(range(1000, 1000 - 3 * sel.FETCH_RUNS, -1))
        old = many[2 * sel.FETCH_RUNS + 4]
        seen = []
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(sel.fetch_previous(
                "o/r", d, runner(many, {old: art}, pages=seen)), sel.FOUND)
            self.assertTrue(os.path.isfile(
                os.path.join(d, "settled-classes.json")))
        self.assertEqual(len(seen), 3)
        # Exactly FETCH_RUNS (or a multiple) with none anywhere is still a
        # walk to the end, so NONE: no run ever recorded.
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(sel.fetch_previous(
                "o/r", d, runner(list(range(2 * sel.FETCH_RUNS)), {})),
                sel.NONE)
        # (iii) a listing that fails on a later page is FAILED, never NONE.
        def late_fail(argv, **kw):
            if "page=2" in argv[2]:
                return Proc(1)
            return runner(many, {})(argv, **kw)
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(sel.fetch_previous("o/r", d, late_fail),
                             sel.FAILED)
        # A walk cut short at FETCH_PAGES full pages fails closed.
        endless = [{"id": i} for i in range(sel.FETCH_RUNS)]
        def full(argv, **kw):
            if "/workflows/" in argv[2]:
                return Proc(0, json.dumps({"workflow_runs": endless}))
            return Proc(0, json.dumps({"artifacts": []}))
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(sel.fetch_previous("o/r", d, full), sel.FAILED)
        # (iii) a failed fetch writes status=failed, and select then fails.
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "o")
            self.assertEqual(sel.main_fetch(
                {"PREVIOUS_DIR": os.path.join(d, "p"), "GITHUB_OUTPUT": out,
                 "GITHUB_REPOSITORY": "o/r"}, runner([3], list_rc=1)), 0)
            self.assertEqual(open(out).read(), "status=failed\n")
        rc, out, _ = self.run_sel(lambda p: None, fetch="failed")
        self.assertEqual((rc, out["selected"]), (1, []))

    def test_expired_record_starts_empty_and_says_so(self):
        rc, out, summ = self.run_sel(lambda p: None, fetch="expired")
        self.assertEqual((rc, len(out["selected"])), (0, 1))
        self.assertIn("expired", summ)

    def test_first_rollout_is_none_with_empty_record_and_summary(self):
        # T-MF159 (i): no select run ever recorded -> none, an empty record
        # and a summary line saying so.
        rc, out, summ = self.run_sel(lambda p: None, fetch="none")
        self.assertEqual((rc, len(out["selected"])), (0, 1))
        self.assertIn("previous settled-class record: none", summ)
        self.assertIn("starting from an empty record", summ)
        rc, _, summ = self.run_sel(self._settled_writer(), fetch="found")
        self.assertNotIn("starting from an empty record", summ)

    def test_load_record_notes(self):
        with tempfile.TemporaryDirectory() as d:
            dropped = []
            rec_, ok = sel.load_record(os.path.join(d, "absent"), dropped)
            self.assertEqual((rec_, ok, dropped),
                             (alert_class.empty_record(), True, []))
            p = os.path.join(d, "r.json")
            open(p, "w").write('"x"')
            rec_, ok = sel.load_record(p, dropped)
            self.assertFalse(ok)
            self.assertEqual(dropped, [alert_class.RECORD_UNREADABLE])


class Publish(unittest.TestCase):
    def run_pub(self, proposal, verdict=None, git=None, base=BASE):
        git = git or FakeGit()
        with tempfile.TemporaryDirectory() as d:
            c = cls()
            if proposal is not None:
                open(os.path.join(d, c["class_key"] + ".json"), "w").write(
                    proposal if isinstance(proposal, str)
                    else json.dumps(proposal))
            v = {c["class_key"]: verdict} if verdict else {}
            out = pub.process([c], d, v, git, base)
            return out[0]["outcome"], git

    REGISTER = {"class_key": "aaaaaaaaaaaaaaaa", "kind": "register_entry",
                "summary": "x", "entry_id": "e",
                "patch": diff(alert_proposal.REGISTER_PATH)}

    def test_register_base_mismatch_is_retryable_no_draft(self):
        # T-MF142: the verdict holds only for the sandbox's base commit.
        for git, base in ((FakeGit(head="f" * 40), BASE),
                          (FakeGit(head=""), BASE),
                          (FakeGit(), ""), (FakeGit(), "main")):
            out, git = self.run_pub(self.REGISTER, "e", git, base)
            self.assertEqual((out, git.opened), ("failure", []), base)
        record = rec.apply(alert_class.empty_record(), [
            {"class_key": "k", "fingerprint": "f", "outcome": "failure"}],
            "t")
        self.assertEqual(record["classes"][0]["state"], "failed")

    def test_register_patch_not_applying_is_retryable_no_draft(self):
        # T-MF142: a failing `git apply --check` on the sandbox's base.
        out, git = self.run_pub(self.REGISTER, "e", FakeGit(applies=False))
        self.assertEqual((out, git.opened), ("failure", []))

    def test_api_head_reads_rev_parse(self):
        from unittest import mock

        class Proc:
            returncode, stdout, stderr = 0, BASE + "\n", ""
        with mock.patch.object(pub.subprocess, "run",
                               lambda args, **kw: Proc()):
            self.assertEqual(pub.Api().head(), BASE)
            self.assertTrue(pub.base_matches(pub.Api(), BASE))

    def test_main_runs_git_in_base_dir(self):
        # T-MF145a: main hands BASE_DIR to Api, which runs every git and gh
        # call there; the script itself stays in the trusted tree.
        from unittest import mock
        seen = []

        class Proc:
            returncode, stdout, stderr = 0, BASE + "\n", ""

        def fake_run(args, **kw):
            seen.append(kw.get("cwd"))
            return Proc()
        with mock.patch.object(pub.subprocess, "run", fake_run):
            self.assertEqual(pub.Api("/w/base").head(), BASE)
            pub.Api().head()
        self.assertEqual(seen, ["/w/base", None])
        made = []

        def fake_process(selected, proposals, verdicts, api, base="",
                         *rest):
            made.append(api._cwd)
            return []
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(pub, "process", fake_process):
            alert_proposal.write_handoff(
                os.path.join(d, "selection.json"),
                {"selected": [], "skipped": [], "record": {}})
            pub.main(env=dict(handoff_env(d), HANDOFF_DIR=d,
                              PROPOSALS_DIR=d, BASE_DIR="/w/base"))
        self.assertEqual(made, ["/w/base"])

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

    def test_bad_kind_settles_and_is_reported_refused(self):
        # Spec 150 US3 scenario 5: settled AND a visibly unsuccessful run
        # (main exits 1 on a "a proposal was refused" entry).
        c = cls()
        dropped = []
        with tempfile.TemporaryDirectory() as d:
            open(os.path.join(d, c["class_key"] + ".json"), "w").write(
                json.dumps({"class_key": c["class_key"], "kind": "merge",
                            "summary": "x"}))
            out = pub.judge(c, d, {}, FakeGit(), BASE, dropped=dropped)
        self.assertEqual(out, "settle:shape")
        self.assertTrue(any(x.startswith("a proposal was refused")
                            for x in dropped))

    def test_workflow_remediation_held(self):
        p = {"class_key": "aaaaaaaaaaaaaaaa", "kind": "remediation",
             "summary": "x", "patch": diff(PATH)}
        self.assertEqual(self.run_pub(p)[0], "settle:workflow-held")

    def test_register_needs_passing_precondition(self):
        # T-MF126: the verdict is the entry id a sandbox leg passed for this
        # class; no pass (or a pass for another entry) opens no PR.
        p = {"class_key": "aaaaaaaaaaaaaaaa", "kind": "register_entry",
             "summary": "x", "entry_id": "e",
             "patch": diff(alert_proposal.REGISTER_PATH)}
        out, git = self.run_pub(p)
        self.assertEqual((out, git.opened), ("failure", []))
        out, git = self.run_pub(p, "other-entry")
        self.assertEqual((out, git.opened), ("failure", []))
        out, git = self.run_pub(p, "e")
        self.assertEqual(out, "proposed-register")

    def test_unevaluated_precondition_is_a_retryable_failure(self):
        # T-MF125: anything but a sandbox `success` is not proven: a
        # retryable failure under FR-012b, never a settled refusal.
        p = {"class_key": "aaaaaaaaaaaaaaaa", "kind": "register_entry",
             "summary": "x", "entry_id": "e",
             "patch": diff(alert_proposal.REGISTER_PATH)}
        c = cls()
        o = [{"class_key": c["class_key"], "fingerprint": c["fingerprint"],
              "outcome": self.run_pub(p)[0]}]
        self.assertEqual(o[0]["outcome"], "failure")
        record = rec.apply(alert_class.empty_record(), o, "t")
        self.assertEqual(record["classes"][0]["state"], "failed")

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
            self.assertEqual(pub.main(env=dict(
                handoff_env(d, props, ["a" * 16]),
                HANDOFF_DIR=d, PROPOSALS_DIR=props,
                GITHUB_STEP_SUMMARY=os.path.join(d, "s.md")),
                api=FakeGit()), 0)
            with open(os.path.join(d, "outcomes.json")) as fh:
                self.assertEqual([o["outcome"] for o in json.load(fh)[
                    "outcomes"]], ["needs-owner"])

    def _main(self, d, props, env, selected, api=None):
        return pub.main(env=dict(
            {"HANDOFF_DIR": d, "PROPOSALS_DIR": props,
             "GITHUB_STEP_SUMMARY": os.path.join(d, "s.md")}, **env),
            api=api or FakeGit())

    def _setup(self, d, props, keys):
        alert_proposal.write_handoff(os.path.join(d, "selection.json"), {
            "selected": [cls(k) for k in keys],
            "record": alert_class.empty_record(),
            "skipped": {"cap": 0, "settled": 0, "open_proposal": 0}})
        for k in keys:
            with open(os.path.join(props, k + ".json"), "w") as fh:
                json.dump({"class_key": k, "kind": "remediation",
                           "summary": "x", "patch": diff(FILE)}, fh)

    def test_tampered_or_undigested_proposal_is_refused(self):
        # T-MF149: a proposal whose digest differs from the agent job's
        # output, or has none, is a retryable failure and opens no PR; the
        # job fails visibly. A matching one still publishes.
        a, b = "a" * 16, "c" * 16
        for tamper in ("rewrite", "no-digest", "absent-digest"):
            with tempfile.TemporaryDirectory() as d, \
                    tempfile.TemporaryDirectory() as props:
                self._setup(d, props, [a, b])
                env = handoff_env(d, props, [a, b])
                digests = json.loads(env["PROPOSAL_DIGESTS"])
                if tamper == "rewrite":
                    with open(os.path.join(props, a + ".json"), "w") as fh:
                        json.dump({"class_key": a, "kind": "remediation",
                                   "summary": "evil", "patch": diff(FILE)},
                                  fh)
                elif tamper == "no-digest":
                    del digests["d0"]
                else:
                    digests["d0"] = a + ":" + dg.ABSENT
                env["PROPOSAL_DIGESTS"] = json.dumps(digests)
                git = FakeGit()
                self.assertEqual(self._main(d, props, env, None, git), 1,
                                 tamper)
                got = {o["class_key"]: o["outcome"] for o in json.load(
                    open(os.path.join(d, "outcomes.json")))["outcomes"]}
                self.assertEqual(got, {a: "failure",
                                       b: "proposed-remediation"}, tamper)
                self.assertEqual(len(git.opened), 1)

    def test_proposal_withheld_by_an_unhealthy_run_is_a_failure(self):
        # FR-012b: the agent job records the file's digest but uploads
        # nothing after a run that errored or hit the hard stop. That class
        # is a retryable failure with no PR; the other still publishes.
        a, b = "a" * 16, "c" * 16
        with tempfile.TemporaryDirectory() as d, \
                tempfile.TemporaryDirectory() as props:
            self._setup(d, props, [a, b])
            env = handoff_env(d, props, [a, b])
            os.remove(os.path.join(props, a + ".json"))
            git = FakeGit()
            self.assertEqual(self._main(d, props, env, None, git), 0)
            got = {o["class_key"]: o["outcome"] for o in json.load(
                open(os.path.join(d, "outcomes.json")))["outcomes"]}
            self.assertEqual(got, {a: "failure", b: "proposed-remediation"})
            self.assertEqual(len(git.opened), 1)

    def test_tampered_or_undigested_selection_publishes_nothing(self):
        # T-MF149: the selection must match select's digest; otherwise no
        # class is attempted and no outcomes.json is written.
        for bad in ("", "0" * 64, "absent"):
            with tempfile.TemporaryDirectory() as d, \
                    tempfile.TemporaryDirectory() as props:
                self._setup(d, props, ["a" * 16])
                env = dict(handoff_env(d, props, ["a" * 16]),
                           SELECTION_SHA256=bad)
                git = FakeGit()
                self.assertEqual(self._main(d, props, env, None, git), 1)
                self.assertEqual(git.opened, [])
                self.assertFalse(os.path.exists(
                    os.path.join(d, "outcomes.json")))

    def test_exception_on_class_n_keeps_earlier_outcomes(self):
        # T-MF153: outcomes.json is written as publish goes; an exception
        # on class N keeps classes 1..N-1 and marks N attempted.
        keys = ["a" * 16, "c" * 16, "e" * 16, "1" * 16]

        class Boom(FakeGit):
            def open_draft(self, branch, patch, title, body):
                if branch.startswith("alert-proposal/" + "e" * 16):
                    raise KeyError("unexpected")
                return super().open_draft(branch, patch, title, body)
        with tempfile.TemporaryDirectory() as d, \
                tempfile.TemporaryDirectory() as props:
            self._setup(d, props, keys)
            with self.assertRaises(KeyError):
                self._main(d, props, handoff_env(d, props, keys), None,
                           Boom())
            data = alert_proposal.read_handoff(
                os.path.join(d, "outcomes.json"), ["outcomes", "attempted"])
        self.assertEqual([o["class_key"] for o in data["outcomes"]],
                         keys[:2])
        self.assertEqual([a["class_key"] for a in data["attempted"]],
                         keys[:3])
        # The record counts a failure for class N alone.
        missing = rec.missing_outcomes([cls(k) for k in keys],
                                       data["outcomes"], data["attempted"])
        self.assertEqual([m["class_key"] for m in missing], [keys[2]])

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
            if args[:3] == ["gh", "pr", "list"] or args[:2] == [
                    "git", "ls-remote"]:
                none = Proc()
                none.stdout = "[]" if args[0] == "gh" else ""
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
            if args[:2] == ["git", "ls-remote"]:
                absent = Proc()
                absent.stdout = ""
                return absent
            return fake_run(args, **kw)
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

        class NoBranch:
            returncode, stdout, stderr = 0, "", ""

        def fake_run(args, **kw):
            calls.append((args, kw))
            if args[:2] == ["git", "ls-remote"]:
                return NoBranch()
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
            if args[:2] in (["git", "push"], ["git", "ls-remote"]):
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

    def _open_with_prs(self, pr_list, remote="", compare=None, push=(0, ""),
                       environ=None):
        from unittest import mock
        calls = []

        class Proc:
            def __init__(self, rc=0, out="base123\n", err=""):
                self.returncode, self.stdout, self.stderr = rc, out, err

        def fake_run(args, **kw):
            calls.append(args)
            if args[:3] == ["gh", "pr", "list"]:
                return Proc(*pr_list)
            if args[:2] == ["git", "ls-remote"]:
                return Proc(0, remote)
            if args[:2] == ["gh", "api"] and "/compare/" in args[2]:
                return Proc(0, json.dumps(compare)) if compare is not None \
                    else Proc(1, "")
            if args[:2] == ["git", "push"]:
                return Proc(push[0], "", push[1])
            return Proc()

        ident = {"GIT_AUTHOR_NAME": "wing-commander",
                 "GIT_AUTHOR_EMAIL": "wc@example.invalid",
                 "GIT_COMMITTER_NAME": "wing-commander",
                 "GIT_COMMITTER_EMAIL": "wc@example.invalid"}
        with mock.patch.object(pub.subprocess, "run", fake_run), \
                mock.patch.dict(os.environ, ident if environ is None
                                else environ):
            ok, detail = pub.Api().open_draft("b", "p", "t", "body")
        return ok, detail, calls

    @staticmethod
    def _commit(name="wing-commander", email="wc@example.invalid"):
        who = {"name": name, "email": email}
        return {"commit": {"author": dict(who), "committer": dict(who)}}

    REMOTE_SHA = "f" * 40

    def test_branch_with_a_foreign_commit_is_refused_retryable(self):
        # T-MF161 (i): a maintainer commit on the leftover branch: nothing
        # is pushed, no PR is opened, and the class is a retryable failure.
        remote = "{0}\trefs/heads/b\n".format(self.REMOTE_SHA)
        for commits in ([self._commit(), self._commit("Owner", "o@x.y")],
                        [self._commit(email="other@x.y")]):
            ok, detail, calls = self._open_with_prs(
                (0, "[]"), remote, {"total_commits": len(commits),
                                    "commits": commits})
            self.assertEqual((ok, detail), (False, pub.RETRYABLE))
            self.assertNotIn(["git", "push"], [a[:2] for a in calls])
            self.assertNotIn(["gh", "pr", "create"], [a[:3] for a in calls])
        # A comparison cut short, or one that cannot be read, never pushes.
        for compare in ({"total_commits": 300, "commits": [self._commit()]},
                        None, {"commits": "x"}):
            ok, _, calls = self._open_with_prs((0, "[]"), remote, compare)
            self.assertFalse(ok)
            self.assertNotIn(["git", "push"], [a[:2] for a in calls])
        # With no git identity set, no existing commit counts as ours.
        ok, detail, _ = self._open_with_prs(
            (0, "[]"), remote, {"total_commits": 1,
                                "commits": [self._commit()]}, environ={
                "GIT_AUTHOR_NAME": "", "GIT_AUTHOR_EMAIL": "",
                "GIT_COMMITTER_NAME": "", "GIT_COMMITTER_EMAIL": ""})
        self.assertEqual((ok, detail), (False, pub.RETRYABLE))
        # judge maps the refusal to a retryable `failure`.
        p = {"class_key": "aaaaaaaaaaaaaaaa", "kind": "remediation",
             "summary": "x", "patch": diff(FILE)}
        self.assertEqual(
            self.run_pub(p, git=FakeGit(detail=pub.RETRYABLE, ok=False))[0],
            "failure")

    def test_moved_branch_loses_the_lease_retryable(self):
        # T-MF161 (ii): the ref moved between the read and the push.
        remote = "{0}\trefs/heads/b\n".format(self.REMOTE_SHA)
        ok, detail, calls = self._open_with_prs(
            (0, "[]"), remote, {"total_commits": 1,
                                "commits": [self._commit()]},
            push=(1, " ! [rejected]        b -> b (stale info)\n"))
        self.assertEqual((ok, detail), (False, pub.RETRYABLE))
        self.assertNotIn(["gh", "pr", "create"], [a[:3] for a in calls])
        # Any other push failure stays publish-failed.
        ok, detail, _ = self._open_with_prs(
            (0, "[]"), "", push=(128, "fatal: unable to access\n"))
        self.assertFalse(ok)
        self.assertNotEqual(detail, pub.RETRYABLE)

    def test_leftover_workflow_branch_is_updated_under_the_lease(self):
        # T-MF161 (iii): only workflow-authored commits: pushed, leased on
        # the observed sha, and the draft is opened.
        remote = "{0}\trefs/heads/b\n".format(self.REMOTE_SHA)
        ok, detail, calls = self._open_with_prs(
            (0, "[]"), remote, {"total_commits": 1,
                                "commits": [self._commit()]})
        self.assertEqual((ok, detail), (True, ""))
        push = [a for a in calls if a[:2] == ["git", "push"]]
        self.assertEqual(len(push), 1)
        self.assertIn("--force-with-lease=refs/heads/b:" + self.REMOTE_SHA,
                      push[0])
        self.assertNotIn("--force", push[0])
        self.assertIn(["gh", "pr", "create"], [a[:3] for a in calls])
        # No branch yet: the lease expects it absent.
        ok, _, calls = self._open_with_prs((0, "[]"), "")
        push = [a for a in calls if a[:2] == ["git", "push"]]
        self.assertTrue(ok)
        self.assertIn("--force-with-lease=refs/heads/b:", push[0])
        # An unreadable or failed ls-remote pushes nothing.
        ok, _, calls = self._open_with_prs((0, "[]"), "garbage\n")
        self.assertFalse(ok)
        self.assertNotIn(["git", "push"], [a[:2] for a in calls])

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
    NEW = {"id": "new-entry", "rule_id": "r3", "reason": "false positive",
           "note": "new-entry: decided", "precondition": ["true"]}
    ADD = ('diff --git a/r b/r\n--- a/r\n+++ b/r\n@@ -1 +1 @@\n'
           '+  {"id": "new-entry"}\n')

    def tree(self, patched):
        """A checkout whose register is [OLD, SIB] before the patch and
        `patched` after it."""
        base = [self.OLD, self.SIB]

        class Tree:
            applied = False
            root = None

            def apply(self, patch):
                self.applied = True
                return True

            def restore(self):
                self.applied = False

            def read(self, path):
                return json.dumps(patched if self.applied else base)
        return Tree()

    def verdict(self, patched, entry_id="new-entry"):
        """((pass|fail, detail), [entry sent to the sandbox]) from the
        plan's trusted checks (entry_argv): only an entry that passes them
        gets a sandbox leg."""
        import alert_proposals_precondition as pc
        obj = {"kind": "register_entry", "patch": self.ADD,
               "entry_id": entry_id}
        argv, why = pc.entry_argv(obj, self.tree(patched))
        if argv is None:
            return ("fail", why), []
        return ("pass", "ok"), [entry_id]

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
                summ, gho = os.path.join(d, "s.md"), os.path.join(d, "o")
                with mock.patch.object(pc, "snapshot", boom):
                    rc = pc.main_plan({"HANDOFF_DIR": d,
                                       "PROPOSALS_DIR": props,
                                       "GITHUB_STEP_SUMMARY": summ,
                                       "GITHUB_OUTPUT": gho})
                self.assertEqual(rc, 1)
                self.assertIn("**FAILED**", open(summ).read())
                self.assertFalse(os.path.exists(gho))

    def test_patch_that_will_not_apply_is_retried_then_settles(self):
        # T-MF78/79: a patch that does not apply in the private copy gets
        # no sandbox leg, so publish has no verdict for it: a retryable
        # failure, and the second consecutive one settles it (FR-012b).
        import alert_proposals_precondition as pc
        tree = self.tree([self.OLD, self.SIB, self.NEW])
        tree.apply = lambda patch: False
        restored = []
        tree.restore = lambda: restored.append(True)
        obj = {"kind": "register_entry", "patch": self.ADD,
               "entry_id": "new-entry"}
        argv, why = pc.entry_argv(obj, tree)
        self.assertEqual((argv, why),
                         (None, "patch does not apply in the private copy"))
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
                outs = pub.process([c], d, {}, git)
            self.assertEqual(outs[0]["outcome"], "failure")
            self.assertEqual(git.opened, [])
            record = rec.apply(record, outs, "t")
            self.assertEqual(record["classes"][0]["state"], want)
        self.assertEqual(record["classes"][0]["reason"], "failures")

    def test_named_entry_must_be_a_valid_register_entry(self):
        (v, d), ran = self.verdict([self.OLD, self.SIB,
                                    dict(self.NEW, precondition=[])])
        self.assertEqual((v, ran), ("fail", []))
        self.assertIn("not a valid register entry", d)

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

    def plan_main(self, proposals, tree, digests=None):
        """Run main_plan over `{key: proposal}`; (rc, matrix, summary).
        `digests(outputs_dict)` may alter the agent job's digest outputs."""
        import alert_proposals_precondition as pc
        with tempfile.TemporaryDirectory() as d, \
                tempfile.TemporaryDirectory() as props:
            alert_proposal.write_handoff(os.path.join(d, "selection.json"), {
                "selected": [dict(cls(k), location={"file": FILE, "job": None,
                                                    "step": None})
                             for k in proposals],
                "record": alert_class.empty_record(),
                "skipped": {"cap": 0, "settled": 0, "open_proposal": 0}})
            for k, p in proposals.items():
                with open(os.path.join(props, k + ".json"), "w") as fh:
                    json.dump(p, fh)
            outs = json.loads(agent_outputs(props, list(proposals)))
            if digests:
                outs = digests(outs)
            self.shas = {k: dg.sha256(os.path.join(props, k + ".json"))
                         for k in proposals}
            gho = os.path.join(d, "o")
            rc = pc.main_plan({"HANDOFF_DIR": d, "PROPOSALS_DIR": props,
                               "GITHUB_STEP_SUMMARY": os.path.join(d, "s.md"),
                               "GITHUB_OUTPUT": gho,
                               "PROPOSAL_DIGESTS": json.dumps(outs)},
                              tree=tree)
            out = open(gho).read() if os.path.exists(gho) else ""
            summ = open(os.path.join(d, "s.md")).read()
        matrix = None
        for line in out.splitlines():
            if line.startswith("matrix="):
                matrix = json.loads(line[len("matrix="):])
        return rc, matrix, summ

    def register_proposal(self, key):
        return {"class_key": key, "kind": "register_entry",
                "entry_id": "new-entry", "summary": "x",
                "patch": ("diff --git a/{0} b/{0}\n--- a/{0}\n+++ b/{0}\n"
                          "@@ -1 +1 @@\n-[]\n+  {{\"id\": \"new-entry\"}}\n"
                          .format(alert_proposal.REGISTER_PATH))}

    def test_plan_gives_one_leg_per_passing_register_proposal(self):
        # T-MF123: the plan's matrix holds one leg per register proposal
        # that passes the trusted checks, slot = its index; a remediation
        # and a needs-owner proposal get none.
        keys = ("a" * 16, "b" * 16, "c" * 16, "d" * 16)
        props = {keys[0]: self.register_proposal(keys[0]),
                 keys[1]: {"class_key": keys[1], "kind": "needs_owner",
                           "summary": "x"},
                 keys[2]: {"class_key": keys[2], "kind": "remediation",
                           "summary": "x", "patch": diff(FILE)},
                 keys[3]: self.register_proposal(keys[3])}
        rc, matrix, summ = self.plan_main(
            props, self.tree([self.OLD, self.SIB, self.NEW]))
        self.assertEqual(rc, 0)
        self.assertEqual(matrix, [
            {"slot": 0, "key": keys[0], "entry": "new-entry",
             "sha": self.shas[keys[0]]},
            {"slot": 1, "key": keys[3], "entry": "new-entry",
             "sha": self.shas[keys[3]]}])
        self.assertIn("sent to the sandbox: 2", summ)

    def test_plan_refuses_a_proposal_without_its_digest(self):
        # T-MF149: a register proposal whose digest is missing or differs
        # from the agent job's output gets no sandbox leg.
        keys = ("a" * 16, "d" * 16)
        props = {k: self.register_proposal(k) for k in keys}

        def drop(outs):
            del outs["d0"]
            return outs

        def wrong(outs):
            outs["d0"] = keys[0] + ":" + "0" * 64
            return outs
        for alter in (drop, wrong):
            rc, matrix, summ = self.plan_main(
                props, self.tree([self.OLD, self.SIB, self.NEW]), alter)
            self.assertEqual(rc, 0)
            self.assertEqual([leg["key"] for leg in matrix], [keys[1]])
            self.assertIn("proposal refused", summ)

    def test_git_timeout_gives_no_leg_and_the_run_goes_on(self):
        # T-MF25: a git call timing out on one proposal leaves that class
        # with no leg (no verdict: a retried failure); the next is planned.
        import alert_proposals_precondition as pc
        keys = ("a" * 16, "b" * 16)
        tree = self.tree([self.OLD, self.SIB, self.NEW])
        calls = []

        def apply(patch):
            calls.append(patch)
            if len(calls) == 1:  # the first proposal's apply times out
                raise pc.TreeError("git apply did not finish")
            tree.applied = True
            return True
        tree.apply = apply
        rc, matrix, summ = self.plan_main(
            {keys[0]: self.register_proposal(keys[0]),
             keys[1]: self.register_proposal(keys[1])}, tree)
        self.assertEqual(rc, 0)
        self.assertEqual(matrix, [{"slot": 0, "key": keys[1],
                                   "entry": "new-entry",
                                   "sha": self.shas[keys[1]]}])
        self.assertIn("a git command did not finish", summ)

    def test_plan_runs_nothing_a_proposal_wrote(self):
        # T-MF123: the precondition job only plans; no precondition runs.
        from unittest import mock
        import alert_proposals_precondition as pc
        ran = []

        def spy(*a, **kw):
            ran.append(a)
            return "pass", "exit status 0"
        with mock.patch.object(pc.dap, "run_precondition", spy):
            rc, matrix, _ = self.plan_main(
                {"a" * 16: self.register_proposal("a" * 16)},
                self.tree([self.OLD, self.SIB, self.NEW]))
        self.assertEqual((rc, len(matrix), ran), (0, 1, []))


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


class Sandbox(unittest.TestCase):
    """T-MF123/T-MF124: the sandbox leg's trusted `prepare` applies only the
    proposed precondition and fixtures; its one untrusted step, `run`,
    exits 0 only on a pass and sees a scrubbed environment."""
    REG = alert_proposal.REGISTER_PATH
    SCRIPT = ".github/scripts/preconditions/probe.py"
    FIXTURE = ".github/scripts/fixtures/alert-location/probe.yml"
    KEY = "c" * 16

    def checkout(self, src):
        import subprocess
        os.makedirs(os.path.join(src, ".github", "scripts", "preconditions"))
        with open(os.path.join(src, self.REG), "w") as fh:
            fh.write("[]\n")
        with open(os.path.join(src, "other.txt"), "w") as fh:
            fh.write("base\n")
        subprocess.run(["git", "init", "-q", src], check=True)
        subprocess.run(["git", "add", "-A"], cwd=src, check=True)

    def proposal(self, body, key=None, entry="probe-entry"):
        rec_ = {"id": "probe-entry", "rule_id": "r9",
                "reason": "false positive", "note": "probe-entry: x",
                "precondition": [sys.executable, self.SCRIPT]}
        patch = (_added(self.REG, json.dumps([rec_], indent=2), "[]")
                 + _added(self.SCRIPT, "import os, sys\n" + body)
                 + _added(self.FIXTURE, "on: push"))
        return {"class_key": key or self.KEY, "kind": "register_entry",
                "entry_id": entry, "summary": "x", "patch": patch}

    def prepare(self, src, tmp, obj, key=None, entry="probe-entry",
                sha=None):
        import alert_proposals_precondition as pc
        prop, argv = os.path.join(tmp, "p.json"), os.path.join(tmp, "a.json")
        with open(prop, "w") as fh:
            json.dump(obj, fh)
        rc = pc.main_prepare({"CLASS_KEY": key or self.KEY,
                              "ENTRY_ID": entry, "PROPOSAL": prop,
                              "ARGV_FILE": argv,
                              "PROPOSAL_SHA256": dg.sha256(prop)
                              if sha is None else sha,
                              "GITHUB_STEP_SUMMARY":
                                  os.path.join(tmp, "s.md")}, root=src)
        return rc, argv

    def test_prepare_refuses_a_re_uploaded_proposal(self):
        # T-MF149: another leg's re-upload of this leg's proposal does not
        # match the digest the plan bound to the leg; nothing is applied.
        with tempfile.TemporaryDirectory() as src, \
                tempfile.TemporaryDirectory() as tmp:
            self.checkout(src)
            obj = self.proposal("sys.exit(0)\n")
            for sha in ("", "0" * 64):
                rc, argv = self.prepare(src, tmp, obj, sha=sha)
                self.assertEqual(rc, 1, sha)
                self.assertFalse(os.path.exists(argv))
                self.assertFalse(os.path.exists(os.path.join(src,
                                                             self.SCRIPT)))

    def run_one(self, body, extra_env=None):
        """(prepare rc, run rc) for one proposal whose precondition is
        `body`, run as the sandbox's untrusted step would."""
        from unittest import mock
        import alert_proposals_precondition as pc
        with tempfile.TemporaryDirectory() as src, \
                tempfile.TemporaryDirectory() as tmp:
            self.checkout(src)
            rc, argv = self.prepare(src, tmp, self.proposal(body))
            with mock.patch.dict(os.environ, extra_env or {}):
                run_rc = pc.main_run({"ARGV_FILE": argv}, root=src)
        return rc, run_rc

    def test_prepare_applies_only_the_precondition_and_fixtures(self):
        with tempfile.TemporaryDirectory() as src, \
                tempfile.TemporaryDirectory() as tmp:
            self.checkout(src)
            obj = self.proposal("sys.exit(0)\n")
            obj["patch"] += _added("other.txt", "changed", "base")
            rc, argv = self.prepare(src, tmp, obj)
            self.assertEqual(rc, 0)
            self.assertTrue(os.path.isfile(os.path.join(src, self.SCRIPT)))
            self.assertTrue(os.path.isfile(os.path.join(src, self.FIXTURE)))
            # The register and every other file stay at the base commit.
            self.assertEqual(open(os.path.join(src, self.REG)).read(), "[]\n")
            self.assertEqual(open(os.path.join(src, "other.txt")).read(),
                             "base\n")
            self.assertEqual(json.load(open(argv)),
                             [sys.executable, self.SCRIPT])

    def test_prepare_refuses_another_leg_s_proposal(self):
        with tempfile.TemporaryDirectory() as src, \
                tempfile.TemporaryDirectory() as tmp:
            self.checkout(src)
            obj = self.proposal("sys.exit(0)\n")
            for key, entry in (("d" * 16, "probe-entry"),
                               (self.KEY, "other-entry"),
                               ("not-a-key", "probe-entry")):
                rc, argv = self.prepare(src, tmp, obj, key, entry)
                self.assertEqual(rc, 1, (key, entry))
                self.assertFalse(os.path.exists(argv))
                self.assertFalse(os.path.exists(os.path.join(src,
                                                             self.SCRIPT)))

    def test_only_a_pass_exits_zero(self):
        # T-MF125: a fail, an unproven (exit 3) or any other status is a
        # failed step, so the leg's outcome is not `success`.
        self.assertEqual(self.run_one("sys.exit(0)\n"), (0, 0))
        for code in (1, 3, 2):
            self.assertEqual(self.run_one("sys.exit({0})\n".format(code)),
                             (0, 1), code)

    def test_missing_or_malformed_argv_fails(self):
        import alert_proposals_precondition as pc
        with tempfile.TemporaryDirectory() as tmp:
            argv = os.path.join(tmp, "a.json")
            self.assertEqual(pc.main_run({"ARGV_FILE": argv}, root=tmp), 1)
            for bad in ("[]", "{}", "[1]", '[""]', "not json"):
                with open(argv, "w") as fh:
                    fh.write(bad)
                self.assertEqual(pc.main_run({"ARGV_FILE": argv}, root=tmp),
                                 1, bad)

    def test_run_reads_the_argv_file_from_the_command_line(self):
        # T-MF146: in the container no env reaches the script, so `run`
        # takes the argv file as its argument; a missing one fails.
        import alert_proposals_precondition as pc
        with tempfile.TemporaryDirectory() as tmp:
            argv = os.path.join(tmp, "a.json")
            with open(argv, "w") as fh:
                json.dump([sys.executable, "-c", "pass"], fh)
            seen = []
            fake = lambda a: (seen.append(a), ("pass", ""))[1]  # noqa
            self.assertEqual(pc.main_run({}, root=tmp, run=fake,
                                         argv_file=argv), 0)
            self.assertEqual(seen, [[sys.executable, "-c", "pass"]])
            self.assertEqual(pc.main(["run", os.path.join(tmp, "none")],
                                     env={"ARGV_FILE": argv}), 1)
            self.assertEqual(pc.main(["run", argv], env={}), 0)

    def test_failed_or_absent_container_run_is_not_success(self):
        # T-MF147: the verdict is the run step's recorded outcome. A
        # container run that failed (docker's or the script's non-zero
        # exit), was cancelled, or never ran passes nothing.
        import alert_proposals_publish as pub
        key = "c" * 16
        plan = json.dumps([{"slot": 0, "key": key, "entry": "e",
                            "sha": "f" * 64}])
        ok = "{0}:e:success".format(key)
        self.assertEqual(pub.sandbox_passes(plan, json.dumps({"v0": ok})),
                         {key: "e"})
        for outcome in ("failure", "cancelled", "skipped", ""):
            outs = {"v0": "{0}:e:{1}".format(key, outcome)}
            self.assertEqual(pub.sandbox_passes(plan, json.dumps(outs)), {},
                             outcome)
        for outs in ("", json.dumps({}), json.dumps({"v0": ""})):
            self.assertEqual(pub.sandbox_passes(plan, outs), {}, outs)

    def test_secret_shaped_env_is_not_seen(self):
        body = ("bad = [k for k in os.environ if k in ('WC_FAKE_TOKEN',"
                " 'ARGV_FILE') or k.startswith("
                "('GITHUB_', 'RUNNER_', 'ACTIONS_'))]\n"
                "sys.exit(1 if bad else 0)\n")
        self.assertEqual(self.run_one(body, {"WC_FAKE_TOKEN": "s3cret",
                                             "ACTIONS_RUNTIME_TOKEN": "t"}),
                         (0, 0))

    def test_no_new_privileges(self):
        body = ("st = open('/proc/self/status').read()\n"
                "sys.exit(0 if 'NoNewPrivs:\\t1' in st else 1)\n")
        self.assertEqual(self.run_one(body), (0, 0))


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

    def test_needs_owner_holds_until_fingerprint_changes(self):
        # T-MF77: record maps needs-owner to settle:owner; select skips the
        # class while its fingerprint is unchanged and selects it again
        # once it changes.
        c = cls()
        p = {"class_key": c["class_key"], "kind": "needs_owner",
             "summary": "x"}
        git = FakeGit()
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, c["class_key"] + ".json"), "w") as fh:
                json.dump(p, fh)
            out = pub.process([c], d, {}, git)[0]["outcome"]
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
                              "outcome": "proposed-register"}],
                "attempted": [{"class_key": "a" * 16,
                               "fingerprint": "b" * 16}]})
            summ = os.path.join(d, "summary.md")
            self.assertEqual(rec.main(env=dict(
                handoff_env(d), HANDOFF_DIR=d, RECORD_DIR=r,
                GITHUB_STEP_SUMMARY=summ)), 0)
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
        # T-MF16: with nothing selected and no outcomes.json, select's
        # settled state is still recorded.
        with tempfile.TemporaryDirectory() as d, \
                tempfile.TemporaryDirectory() as r:
            settled = self._selection(d)
            summ = os.path.join(d, "summary.md")
            self.assertEqual(rec.main(env=dict(
                handoff_env(d), HANDOFF_DIR=d, RECORD_DIR=r,
                GITHUB_STEP_SUMMARY=summ)), 0)
            with open(os.path.join(r, rec.RECORD_FILE)) as fh:
                self.assertEqual(json.load(fh), {"classes": [settled]})
            self.assertIn("outcomes: none", open(summ).read())

    def _run_record(self, selected, outcomes=None, attempted=None,
                    record=None, rc=0, env_extra=None):
        """(record written, summary) for one record run. `attempted`
        defaults to every selected class when outcomes are given."""
        with tempfile.TemporaryDirectory() as d, \
                tempfile.TemporaryDirectory() as r:
            alert_proposal.write_handoff(os.path.join(d, "selection.json"), {
                "selected": selected,
                "record": record or alert_class.empty_record(),
                "skipped": {"cap": 0, "settled": 0, "open_proposal": 0}})
            if outcomes is not None:
                if attempted is None:
                    attempted = [{"class_key": c["class_key"],
                                  "fingerprint": c["fingerprint"]}
                                 for c in selected]
                alert_proposal.write_handoff(
                    os.path.join(d, "outcomes.json"),
                    {"outcomes": outcomes, "attempted": attempted})
            summ = os.path.join(d, "summary.md")
            env = dict(handoff_env(d), HANDOFF_DIR=d, RECORD_DIR=r,
                       GITHUB_STEP_SUMMARY=summ, **(env_extra or {}))
            self.assertEqual(rec.main(env=env), rc)
            path = os.path.join(r, rec.RECORD_FILE)
            if not os.path.exists(path):
                return None, open(summ).read()
            with open(path) as fh:
                return json.load(fh), open(summ).read()

    def test_no_outcomes_counts_nothing_and_fails_visibly(self):
        # T-MF152: no outcomes.json means publish began no class: nothing
        # is counted, and with classes selected the step fails.
        a, b = cls("a" * 16), cls("c" * 16)
        record, summ = self._run_record([a, b], rc=1)
        self.assertEqual(record, alert_class.empty_record())
        self.assertIn("- failures: 0", summ)
        self.assertIn("**FAILED**", summ)

    def test_two_early_exit_runs_settle_no_class(self):
        # T-MF152: two runs in which publish exits before any class (no
        # outcomes.json, or one with nothing attempted) settle nothing.
        c = cls()
        for outcomes in (None, []):
            record = alert_class.empty_record()
            for _ in range(2):
                got, _ = self._run_record(
                    [c], outcomes, attempted=[], record=record,
                    rc=1 if outcomes is None else 0)
                record = got
            self.assertEqual(record, alert_class.empty_record(), outcomes)

    def test_only_attempted_classes_without_outcome_fail(self):
        # T-MF152: of three selected classes, publish finished one, began
        # the second (crashed) and never reached the third: one failure.
        a, b, c = cls("a" * 16), cls("c" * 16), cls("e" * 16)
        record, summ = self._run_record(
            [a, b, c],
            [{"class_key": a["class_key"], "fingerprint": a["fingerprint"],
              "outcome": "proposed-register"}],
            attempted=[{"class_key": k["class_key"],
                        "fingerprint": k["fingerprint"]} for k in (a, b)],
            rc=1)
        self.assertEqual([(e["class_key"], e["state"])
                          for e in record["classes"]],
                         [(b["class_key"], "failed")])
        self.assertIn("- failures: 1", summ)

    def test_a_failed_class_ends_the_run_unsuccessful(self):
        # FR-012b: one failed class turns the run red, with the record
        # still written; the other outcomes leave it green.
        a, b = cls("a" * 16), cls("c" * 16)

        def outcome(c, out):
            return {"class_key": c["class_key"],
                    "fingerprint": c["fingerprint"], "outcome": out}
        # A `failure` is counted in the record; a `publish-failed` is not.
        for bad, states in (
                ("failure",
                 {a["class_key"]: "settled", b["class_key"]: "failed"}),
                ("publish-failed", {a["class_key"]: "settled"})):
            record, summ = self._run_record(
                [a, b], [outcome(a, "needs-owner"), outcome(b, bad)], rc=1)
            self.assertEqual({e["class_key"]: e["state"]
                              for e in record["classes"]}, states)
            self.assertIn("**FAILED**: 1 class(es) failed", summ)
        for good in ("needs-owner", "settle:shape", "proposed-remediation",
                     "proposed-register", "already-open"):
            _, summ = self._run_record([a], [outcome(a, good)])
            self.assertNotIn("**FAILED**", summ)

    def test_attempted_without_outcome_twice_settles(self):
        # A class publish began twice and never finished still settles
        # after two runs (FR-012b).
        c = cls()
        record = alert_class.empty_record()
        for want in ("failed", "settled"):
            record, summ = self._run_record([c], [], record=record,
                                            rc=1)
            self.assertEqual([(e["class_key"], e["state"])
                              for e in record["classes"]],
                             [(c["class_key"], want)])
            self.assertIn("- failures: 1", summ)

    def test_malformed_record_entry_is_dropped_and_reported(self):
        # T-MF120: the record step names a dropped entry in its summary.
        bad = {"class_key": "a" * 16, "fingerprint": "b" * 16,
               "state": "failed", "failures": True}
        _, summ = self._run_record([], [], record={"classes": [bad]})
        self.assertIn("record entries dropped: 1", summ)

    def test_absent_outcomes_with_nothing_selected_records_no_failure(self):
        record, summ = self._run_record([])
        self.assertEqual(record, alert_class.empty_record())
        self.assertIn("- failures: 0", summ)

    def test_malformed_outcomes_keeps_select_record_and_fails(self):
        with tempfile.TemporaryDirectory() as d, \
                tempfile.TemporaryDirectory() as r:
            settled = self._selection(d)
            open(os.path.join(d, "outcomes.json"), "w").write("{")
            self.assertEqual(rec.main(env=dict(
                handoff_env(d), HANDOFF_DIR=d, RECORD_DIR=r,
                GITHUB_STEP_SUMMARY=os.path.join(d, "s.md"))), 1)
            with open(os.path.join(r, rec.RECORD_FILE)) as fh:
                self.assertEqual(json.load(fh), {"classes": [settled]})

    def test_tampered_outcomes_count_nothing_and_fail(self):
        # T-MF149: outcomes.json that does not match publish's digest (or
        # has none) is refused: select's record is kept, nothing counted.
        c = cls()
        fail = [{"class_key": c["class_key"], "fingerprint": c["fingerprint"],
                 "outcome": "failure"}]
        for bad in ("", "0" * 64):
            record, summ = self._run_record(
                [c], fail, rc=1, env_extra={"OUTCOMES_SHA256": bad})
            self.assertEqual(record, alert_class.empty_record(), bad)
            self.assertIn("refused", summ)

    def test_tampered_selection_writes_no_record(self):
        # T-MF149: a selection that does not match select's digest is
        # never read; no record is written, so the upload fails visibly.
        for bad in ("", "0" * 64):
            record, summ = self._run_record(
                [cls()], [], rc=1, env_extra={"SELECTION_SHA256": bad})
            self.assertIsNone(record, bad)
            self.assertIn("selection was refused", summ)

    def test_handoff_with_number_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "x.json")
            open(p, "w").write('{"classes": ["alert 12"]}')
            with self.assertRaises(alert_proposal.HandoffError):
                alert_proposal.read_handoff(p, ["classes"])
            with self.assertRaises(alert_proposal.AlertNumberError):
                alert_proposal.write_handoff(p, {"classes": ["see #12"]})


class SandboxVerdicts(unittest.TestCase):
    """T-MF124 to T-MF126, T-MF130: publish's only verdict source is the
    sandbox job's outputs, bound to the plan's slot, key and entry."""
    A, B = "a" * 16, "b" * 16

    def plan(self, *legs):
        return json.dumps([{"slot": n, "key": k, "entry": e, "sha": "f" * 64}
                           for n, (k, e) in enumerate(legs)])

    def test_only_success_in_its_own_slot_passes(self):
        plan = self.plan((self.A, "e"), (self.B, "f"))
        outs = {"v0": self.A + ":e:success", "v1": self.B + ":f:success"}
        self.assertEqual(pub.sandbox_passes(plan, json.dumps(outs)),
                         {self.A: "e", self.B: "f"})
        # (iv) failure, cancelled, skipped, an empty or a missing output.
        for bad in ("failure", "cancelled", "skipped", ""):
            o = dict(outs, v0=self.A + ":e:" + bad if bad else "")
            self.assertEqual(pub.sandbox_passes(plan, json.dumps(o)),
                             {self.B: "f"}, bad)
        o = dict(outs)
        del o["v0"]
        self.assertEqual(pub.sandbox_passes(plan, json.dumps(o)),
                         {self.B: "f"})
        # A sandbox job that never ran: no outputs at all.
        self.assertEqual(pub.sandbox_passes(plan, json.dumps({})), {})
        self.assertEqual(pub.sandbox_passes(plan, ""), {})

    def test_binding_to_slot_key_and_entry(self):
        plan = self.plan((self.A, "e"), (self.B, "f"))
        for o in ({"v1": self.A + ":e:success"},   # another leg's slot
                  {"v0": self.B + ":e:success"},   # another class
                  {"v0": self.A + ":x:success"},   # another entry
                  {"v0": " " + self.A + ":e:success"}):
            self.assertNotIn(self.A, pub.sandbox_passes(plan, json.dumps(o)),
                             o)

    def test_malformed_plan_or_outputs_pass_nothing_and_are_named(self):
        good = json.dumps({"v0": self.A + ":e:success"})
        for plan, outs in (("not json", good), ("[]", "not json"),
                           ("{}", good), (self.plan((self.A, "e")), "[]")):
            dropped = []
            self.assertEqual(pub.sandbox_passes(plan, outs, dropped), {})
            self.assertEqual(len(dropped), 1, (plan, outs))
        sha = "f" * 64
        for leg in ({"slot": 1, "key": self.A, "entry": "e", "sha": sha},
                    {"slot": True, "key": self.A, "entry": "e", "sha": sha},
                    {"slot": 0, "key": "x", "entry": "e", "sha": sha},
                    {"slot": 0, "key": self.A, "entry": "E!", "sha": sha},
                    {"slot": 0, "key": self.A, "entry": "e"},
                    {"slot": 0, "key": self.A, "entry": "e", "sha": sha,
                     "x": 1}):
            dropped = []
            self.assertEqual(pub.sandbox_passes(json.dumps([leg]), good,
                                                dropped), {}, leg)
            self.assertEqual(dropped, ["sandbox leg 0 is malformed"])
        dropped = []
        plan = self.plan((self.A, "e"), (self.A, "e"))
        outs = json.dumps({"v0": self.A + ":e:success",
                           "v1": self.A + ":e:success"})
        self.assertEqual(pub.sandbox_passes(plan, outs, dropped), {})
        self.assertEqual(dropped, ["sandbox legs 0, 1 repeat one class"])

    def run_main(self, env_extra, forged=False):
        """publish main over a register class A and a remediation class B."""
        a = cls(self.A)
        b = dict(cls(self.B), location={"file": FILE, "job": None,
                                        "step": None})
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, self.A + ".json"), "w") as fh:
                json.dump({"class_key": self.A, "kind": "register_entry",
                           "summary": "x", "entry_id": "e",
                           "patch": diff(alert_proposal.REGISTER_PATH)}, fh)
            with open(os.path.join(d, self.B + ".json"), "w") as fh:
                json.dump({"class_key": self.B, "kind": "remediation",
                           "summary": "x", "patch": diff(FILE)}, fh)
            alert_proposal.write_handoff(os.path.join(d, "selection.json"), {
                "selected": [a, b], "record": alert_class.empty_record(),
                "skipped": {"cap": 0, "settled": 0, "open_proposal": 0}})
            if forged:
                with open(os.path.join(d, "precondition-verdicts.json"),
                          "w") as fh:
                    json.dump([{"class_key": self.A, "verdict": "pass",
                                "detail": "ok"}], fh)
            git = FakeGit()
            env = dict(handoff_env(d, d, [self.A, self.B]),
                       **{"HANDOFF_DIR": d, "PROPOSALS_DIR": d,
                          "GITHUB_STEP_SUMMARY": os.path.join(d, "s.md")},
                       **env_extra)
            self.assertEqual(pub.main(env=env, api=git), 0)
            with open(os.path.join(d, "outcomes.json")) as fh:
                got = {o["class_key"]: o["outcome"]
                       for o in json.load(fh)["outcomes"]}
        return got, git

    def test_forged_verdicts_file_is_ignored(self):
        # (iii) a verdicts file in the handoff directory is never a source.
        got, git = self.run_main({}, forged=True)
        self.assertEqual(got[self.A], "failure")
        self.assertEqual([o[0] for o in git.opened],
                         ["alert-proposal/{0}-bbbbbbbbbbbbbbbb".format(
                             self.B)])

    def test_sandbox_fault_still_publishes_an_independent_class(self):
        # T-MF130: with no sandbox outputs (the job faulted or was skipped)
        # the remediation class still publishes and the register class is a
        # retryable failure, never a PR.
        for extra in ({}, {"SANDBOX_PLAN": self.plan((self.A, "e")),
                           "SANDBOX_OUTPUTS": "{}"},
                      {"SANDBOX_PLAN": self.plan((self.A, "e")),
                       "SANDBOX_OUTPUTS": json.dumps(
                           {"v0": self.A + ":e:failure"})}):
            got, git = self.run_main(extra)
            self.assertEqual(got, {self.A: "failure",
                                   self.B: "proposed-remediation"}, extra)
            self.assertEqual(len(git.opened), 1)

    def test_sandbox_success_publishes_the_register_class(self):
        env = {"SANDBOX_PLAN": self.plan((self.A, "e")),
               "SANDBOX_OUTPUTS": json.dumps({"v0": self.A + ":e:success"}),
               "SANDBOX_BASE": BASE}
        got, _ = self.run_main(env)
        self.assertEqual(got[self.A], "proposed-register")
        # T-MF142: with no base (or another one) the same pass is no draft.
        for base in ("", "f" * 40):
            got, git = self.run_main(dict(env, SANDBOX_BASE=base))
            self.assertEqual(got[self.A], "failure", base)
            self.assertEqual(len(git.opened), 1)


if __name__ == "__main__":
    unittest.main()

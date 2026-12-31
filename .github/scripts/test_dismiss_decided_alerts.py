#!/usr/bin/env python3
"""Fixture tests for the decided-alert dismissal (spec 138, FR-015):
decided_alert_preconditions.py (the preconditions half),
dismiss_decided_alerts.py (the dismissal half) and the register format and
verdicts file in wc_decided_alert_register.py.

Run: python .github/scripts/test_dismiss_decided_alerts.py
"""
import hashlib
import json
import re
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import decided_alert_preconditions as pc  # noqa: E402
import dismiss_decided_alerts as d  # noqa: E402
import wc_decided_alert_register as reg_mod  # noqa: E402

RULE = "py/example"
COMMIT = "c" * 40  # the commit both jobs checked out
OLD = "2026-01-01T00:00:00Z"


def entry(**kw):
    base = {"id": "ex", "rule_id": RULE, "precondition": ["true"],
            "reason": "false positive", "note": "ex: decided by owner"}
    base.update(kw)
    return base


def alert(n, rule=RULE, state="open", created=OLD, updated=OLD,
          dismissed_at=None, ref="refs/heads/main", path=None, line=None):
    inst = {"ref": ref, "commit_sha": "a" * 40}
    if path:
        inst["location"] = {"path": path, "start_line": line}
    return {"number": n, "state": state, "rule": {"id": rule},
            "created_at": created, "updated_at": updated,
            "dismissed_at": dismissed_at,
            "most_recent_instance": inst}


class FakeApi:
    """Has only the methods the script may call: a call to anything else
    (a re-run, any other write) raises AttributeError and fails the test."""

    def __init__(self, alerts=None, list_error=None, refuse=(),
                 check="success", files=None):
        self.files = files or {}
        self.alerts = alerts or []
        self.list_error = list_error
        self.refuse = set(refuse)
        self.patches = []
        self.check = check
        self.check_reads = []
        self.current = {}
        self.list_calls = 0

    def list_alerts(self):
        self.list_calls += 1
        if self.list_error:
            raise d.ListingError(self.list_error)
        return self.alerts

    def read_file(self, path, sha):
        return self.files.get(path)

    def get_alert(self, n):
        if n in self.current:
            return self.current[n]
        return next((a for a in self.alerts if a["number"] == n), None)

    def dismiss(self, n, reason, note):
        self.patches.append((n, reason, note))
        return (n not in self.refuse), "refused"

    def pr_check_conclusion(self, pr):
        self.check_reads.append(pr)
        return self.check


def digest_of(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class Base(unittest.TestCase):
    """Runs the dismissal half. Its verdicts file is, by default, what the
    preconditions job would write for the register if every precondition
    passed; `verdicts` replaces the records ({rule_id: verdict} or a list of
    raw records), `doc` the whole file (a dict, or text)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.summary = Path(self.tmp.name) / "summary.md"
        self.verdicts_path = Path(self.tmp.name) / "verdicts.json"

    def write_register(self, register):
        reg = Path(self.tmp.name) / "register.json"
        if isinstance(register, str):
            reg.write_text(register, encoding="utf-8")
        else:
            reg.write_text(json.dumps(register), encoding="utf-8")
        return reg

    def write_verdicts(self, reg, register, verdicts=None, doc=None,
                       digest=None, commit=COMMIT):
        if doc is None:
            if isinstance(verdicts, list):
                records = verdicts
            else:
                valid = reg_mod.validate_register(register)[0] \
                    if isinstance(register, list) else []
                given = verdicts or {}
                records = [{"entry_id": e["id"],
                            "verdict": given.get(e["rule_id"], "pass"),
                            "detail": "exit status 0"}
                           for e in valid if given.get(e["rule_id"]) != "-"]
            try:
                real = digest_of(reg)
            except OSError:
                real = "0" * 64
            doc = {"register_sha256": digest or real, "commit": commit,
                   "verdicts": records}
        self.verdicts_path.write_text(
            doc if isinstance(doc, str) else json.dumps(doc), encoding="utf-8")

    def run_main(self, register, api, env=None, extra=(), verdicts=None,
                 doc=None, digest=None, write=True, commit=COMMIT):
        reg = self.write_register(register)
        if write:
            self.write_verdicts(reg, register, verdicts, doc, digest, commit)
        self.summary.unlink(missing_ok=True)  # emit() appends
        e = {"GITHUB_STEP_SUMMARY": str(self.summary),
             "VERDICTS_DIR": self.tmp.name, "CHECKOUT_COMMIT": COMMIT}
        e.update(env or {})
        rc = d.main(["--register", str(reg), *extra], env=e, api=api)
        text = self.summary.read_text() if self.summary.exists() else ""
        return rc, text


class RegisterValidation(unittest.TestCase):
    def check(self, data):
        return reg_mod.validate_register(data)

    def test_valid(self):
        valid, problems = self.check([entry()])
        self.assertEqual(len(valid), 1)
        self.assertEqual(problems, [])

    def test_missing_and_wrong_type(self):
        for bad in ({"id": "x"}, entry(precondition="true"),
                    entry(note=5), entry(rule_id=None)):
            valid, problems = self.check([bad])
            self.assertEqual(valid, [], bad)
            self.assertTrue(problems, bad)

    def test_bad_reason(self):
        self.assertEqual(self.check([entry(reason="whatever")])[0], [])

    def test_note_without_id(self):
        self.assertEqual(self.check([entry(note="no name here")])[0], [])

    def test_note_too_long(self):
        self.assertEqual(
            self.check([entry(note="ex " + "x" * 300)])[0], [])

    def test_duplicate_id_invalidates_both(self):
        valid, problems = self.check([entry(), entry(rule_id="py/other")])
        self.assertEqual(valid, [])
        self.assertEqual(len(problems), 2)

    def test_duplicate_rule_invalidates_both(self):
        valid, problems = self.check([entry(), entry(id="two",
                                                     note="two ok")])
        self.assertEqual(valid, [])
        self.assertEqual(len(problems), 2)

    def test_not_an_object(self):
        self.assertEqual(self.check(["x"])[0], [])


WF = ".github/workflows/w.yml"
WF_TEXT = """name: w
on: push
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - name: First
        run: echo one
      - name: Second
        run: echo two
  other:
    runs-on: ubuntu-latest
    steps:
      - name: Third
        run: echo three
"""


class RegisterLocation(unittest.TestCase):
    """Spec 150 FR-001, FR-003: the register's `location`."""

    def check(self, data):
        return reg_mod.validate_register(data)

    def test_valid_locations(self):
        for loc in ({"file": WF}, {"file": WF, "job": "build"},
                    {"file": WF, "job": "build", "step": "First"}):
            valid, problems = self.check([entry(location=loc)])
            self.assertEqual((len(valid), problems), (1, []), loc)

    def test_invalid_locations(self):
        for loc in ("x", {}, {"file": ""}, {"file": WF, "step": "First"},
                    {"file": WF, "extra": "x"}, {"file": WF, "job": 1}):
            valid, _ = self.check([entry(location=loc)])
            self.assertEqual(valid, [], loc)

    def test_overlapping_entries_both_invalid(self):
        valid, problems = self.check([
            entry(location={"file": WF}),
            entry(id="b", note="b ok",
                  location={"file": WF, "job": "build"})])
        self.assertEqual(valid, [])
        self.assertEqual(len(problems), 2)

    def test_disjoint_entries_of_one_rule_are_valid(self):
        valid, problems = self.check([
            entry(location={"file": WF, "job": "build"}),
            entry(id="b", note="b ok", location={"file": WF, "job": "other"})])
        self.assertEqual((len(valid), problems), (2, []))

    def test_overlap_check_skips_entries_already_invalid(self):
        # T-MF28: a non-dict entry neither crashes the check nor touches
        # the valid ones, and an entry already invalid (here a duplicate
        # `id`) is not counted against a sibling it overlaps.
        good = entry(location={"file": WF, "job": "build"})
        valid, _ = self.check(["junk", good, 7])
        self.assertEqual(valid, [good])
        b = entry(id="b", note="b ok", location={"file": WF})
        valid, problems = self.check([
            entry(id="dup", note="dup ok",
                  location={"file": WF, "job": "build"}),
            entry(id="dup", note="dup ok",
                  location={"file": WF, "job": "other"}), b])
        self.assertEqual(valid, [b])
        self.assertFalse([p for p in problems if p["entry"] == "b"])

    def test_located_entry_beside_unlocated_one_overlaps(self):
        valid, _ = self.check([
            entry(), entry(id="b", note="b ok", location={"file": WF})])
        self.assertEqual(valid, [])

    def test_resolver(self):
        import wc_alert_location as loc
        self.assertEqual(loc.resolve(WF_TEXT, 8),
                         {"job": "build", "step": "First"})
        self.assertEqual(loc.resolve(WF_TEXT, 10),
                         {"job": "build", "step": "Second"})
        self.assertEqual(loc.resolve(WF_TEXT, 15),
                         {"job": "other", "step": "Third"})
        self.assertEqual(loc.resolve(WF_TEXT, 5),
                         {"job": "build", "step": None})
        self.assertEqual(loc.resolve(WF_TEXT, 1),
                         {"job": None, "step": None})
        self.assertEqual(loc.resolve(WF_TEXT, 999),
                         {"job": None, "step": None})

    def test_step_name_scalar_drops_comment_and_resolves_escapes(self):
        # Round 3: a trailing YAML comment is not part of the name, and a
        # quoted name's escapes are resolved, as YAML reads them.
        import wc_alert_location as loc
        text = ("jobs:\n  build:\n    steps:\n"
                "      - name: Build # pinned\n        run: a\n"
                "      - name: \"Say \\\"hi\\\"\"  # c\n        run: b\n"
                "      - name: 'It''s'\n        run: c\n"
                "      - name: a#b\n        run: d\n")
        self.assertEqual(loc.resolve(text, 5)["step"], "Build")
        self.assertEqual(loc.resolve(text, 7)["step"], 'Say "hi"')
        self.assertEqual(loc.resolve(text, 9)["step"], "It's")
        self.assertEqual(loc.resolve(text, 11)["step"], "a#b")
        self.assertTrue(loc.match(
            {"file": "f", "job": "build", "step": "Build"},
            {"file": "f", "job": "build", "step": loc.resolve(text, 5)["step"]}))


class LocationDismissal(Base):
    """Spec 150 US1: an entry decides one location, judged per entry."""

    def files(self):
        return {WF: WF_TEXT}

    def test_only_the_alert_inside_the_location_is_dismissed(self):
        api = FakeApi([alert(1, path=WF, line=8), alert(2, path=WF, line=15)],
                      files=self.files())
        reg = [entry(location={"file": WF, "job": "build"})]
        rc, text = self.run_main(reg, api)
        self.assertEqual([p[0] for p in api.patches], [1])
        self.assertIn("unmatched by location: 1", text)
        self.assertEqual(rc, 0)

    def test_step_location(self):
        api = FakeApi([alert(1, path=WF, line=8), alert(2, path=WF, line=10)],
                      files=self.files())
        reg = [entry(location={"file": WF, "job": "build", "step": "Second"})]
        self.run_main(reg, api)
        self.assertEqual([p[0] for p in api.patches], [2])

    def test_not_open_count_is_scoped_to_the_location(self):
        # Round 3: not-open alerts elsewhere (another job, another file)
        # must not be counted in the located entry's row.
        api = FakeApi([alert(1, path=WF, line=8),
                       alert(2, path=WF, line=15, state="dismissed"),
                       alert(3, path="other.yml", line=1, state="fixed"),
                       alert(4, path=WF, line=10, state="fixed")],
                      files=self.files())
        rc, text = self.run_main(
            [entry(location={"file": WF, "job": "build"})], api)
        self.assertEqual([p[0] for p in api.patches], [1])
        self.assertIn("- 1 non-open alert(s) of this rule", text)

    def test_unreadable_file_falls_back_to_file_level(self):
        api = FakeApi([alert(1, path=WF, line=8)], files={})
        self.run_main([entry(location={"file": WF})], api)
        self.assertEqual([p[0] for p in api.patches], [1])
        api = FakeApi([alert(1, path=WF, line=8)], files={})
        self.run_main([entry(location={"file": WF, "job": "build"})], api)
        self.assertEqual(api.patches, [])

    def test_a_byte_that_is_not_utf8_does_not_end_the_run(self):
        # The file comes from a commit a pull request's author chose. One
        # Latin-1 byte in it ended the run in a UnicodeDecodeError, with no
        # summary and every later alert, main's included, left open.
        raw = {"b" * 40: WF_TEXT.encode() + b"# caf\xe9\n",
               "a" * 40: WF_TEXT.encode()}
        on_pr = alert(1, path=WF, line=8, ref="refs/pull/7/head")
        on_pr["most_recent_instance"]["commit_sha"] = "b" * 40
        real_run = d.subprocess.run

        def run(args, **kw):
            # a real child writing the file's bytes: `_gh`'s own decoding
            data = raw[args[-1].rsplit("=", 1)[1]]
            return real_run([sys.executable, "-c",
                             "import sys; sys.stdout.buffer.write("
                             f"{data!r})"], **kw)

        class Gh(FakeApi):
            read_file = d.Api.read_file
            _gh = d.Api._gh
            repo, deadline = "o/r", None
        api = Gh([on_pr, alert(2, path=WF, line=8)])
        with mock.patch.object(d.subprocess, "run", run):
            rc, _ = self.run_main(
                [entry(location={"file": WF, "job": "build"})], api)
        self.assertEqual([p[0] for p in api.patches], [1, 2])
        self.assertEqual(rc, 0)

    def test_read_file_encodes_the_path(self):
        # T-MF39: the contents path is percent-encoded.
        seen = []

        class Gh(d.Api):
            def _gh(self, args):
                seen.append(args[-1])
                return 0, "text", ""
        Gh("o/r").read_file(".github/workflows/a b#c?d.yml", "a" * 40)
        self.assertEqual(seen, [
            "repos/o/r/contents/.github/workflows/a%20b%23c%3Fd.yml?ref="
            + "a" * 40])

    def test_read_file_404_is_absent_other_failure_raises(self):
        # T-MF40: only gh's HTTP 404 marker means the file is absent.
        def api(rc, err):
            class Gh(d.Api):
                def _gh(self, args):
                    return rc, "", err
            return Gh("o/r")
        self.assertIsNone(api(1, "gh: Not Found (HTTP 404)").read_file(
            WF, "a" * 40))
        for err in ("gh: Server Error (HTTP 502)", "timed out after 120",
                    "not called: the run's time budget is spent"):
            with self.assertRaises(d.ReadError, msg=err):
                api(1, err).read_file(WF, "a" * 40)

    def test_failed_read_dismisses_nothing_at_file_level(self):
        # T-MF41: a non-404 read failure fails the run visibly and never
        # takes the file-level fallback.
        class Failing(FakeApi):
            def read_file(self, path, sha):
                raise d.ReadError("HTTP 502")
        for loc in ({"file": WF}, {"file": WF, "job": "build"}):
            api = Failing([alert(1, path=WF, line=8)])
            rc, text = self.run_main([entry(location=loc)], api)
            self.assertEqual(api.patches, [], loc)
            self.assertEqual(rc, 1, loc)
            self.assertIn("left-open:location-unreadable", text)
            self.assertIn("unmatched by location: 0", text)

    def test_failing_entry_does_not_block_its_sibling(self):
        api = FakeApi([alert(1, path=WF, line=8), alert(2, path=WF, line=15)],
                      files=self.files())
        reg = [entry(location={"file": WF, "job": "build"}),
               entry(id="b", note="b ok",
                     location={"file": WF, "job": "other"})]
        rc, text = self.run_main(reg, api, verdicts=[
            {"entry_id": "ex", "verdict": "fail", "detail": "exit status 1"},
            {"entry_id": "b", "verdict": "pass", "detail": "exit status 0"}])
        self.assertEqual([p[0] for p in api.patches], [2])
        self.assertIn("left-open:precondition-failed", text)
        self.assertEqual(rc, 1)

    def test_malformed_sibling_reports_only_unclaimed_alerts(self):
        # T-MF140: alert 1 is claimed by the valid located entry, so it is
        # not the malformed entry's; spec 138 FR-013 still forbids any
        # dismissal for the rule, and the summary says so. Alert 2, which
        # no valid entry claims, is the malformed entry's and is counted
        # as unmatched by location.
        api = FakeApi([alert(1, path=WF, line=8), alert(2, path=WF, line=15)],
                      files=self.files())
        reg = [entry(location={"file": WF, "job": "build"}),
               entry(id="bad", note="bad ok", reason="nope",
                     location={"file": WF, "job": "other"})]
        rc, text = self.run_main(reg, api)
        self.assertEqual(api.patches, [])
        self.assertEqual(rc, 1)
        self.assertIn("alert #1: left-open:rule-has-malformed-entry", text)
        self.assertNotIn("alert #1: left-open:malformed-entry", text)
        self.assertIn("alert #2: left-open:malformed-entry", text)
        self.assertIn("spec 138 FR-013", text)
        self.assertIn("unmatched by location: 1", text)

    def test_overlap_invalid_rule_dismisses_nothing(self):
        api = FakeApi([alert(1, path=WF, line=8)], files=self.files())
        reg = [entry(location={"file": WF}),
               entry(id="b", note="b ok", location={"file": WF, "job": "build"})]
        rc, text = self.run_main(reg, api)
        self.assertEqual(api.patches, [])
        self.assertIn("left-open:malformed-entry", text)
        self.assertEqual(rc, 1)


class FailedFlag(unittest.TestCase):
    """T-MF92/93: every non-pass outcome and every unreadable alert sets
    `failed` (fail-closed), and every statement in `process` that sets it
    is reachable."""

    @staticmethod
    def run_process(alerts, verdict, api=None, files=None, location=None,
                    dry_run=False):
        e = entry(location=location) if location else entry()
        api = api or FakeApi(alerts, files=files or {})
        verdicts = {} if verdict is None else {e["id"]: verdict}
        return d.process([e], [], alerts, api, dry_run, verdicts)

    class Unreadable(FakeApi):
        def read_file(self, path, sha):
            raise d.ReadError("HTTP 502")

    class RereadFails(FakeApi):
        def get_alert(self, n):
            raise d.ReadError("HTTP 502")

    def scenarios(self):
        """(name, thunk) pairs; each must end with `failed` true."""
        unreadable = alert(1, path=WF, line=8)
        loc = {"file": WF, "job": "build"}
        out = []
        # (i) a non-pass outcome, no opened alert, no unreadable alert
        # (an unproven outcome is held for the owner, not failed: T-MF106)
        for v in (("fail", "exit 1"), None):
            out.append(("non-pass {0} no alert".format(v), lambda v=v:
                        self.run_process([], v)))
        # (ii) a non-pass outcome, no opened alert, an unreadable alert
        for v in (("fail", "exit 1"), ("unproven", "exit 3"), None):
            out.append(("non-pass {0} unreadable".format(v), lambda v=v:
                        self.run_process([unreadable], v,
                                         api=self.Unreadable([unreadable]),
                                         location=loc)))
        # (iii) an unreadable alert alongside a pass outcome
        out.append(("pass unreadable", lambda: self.run_process(
            [unreadable], ("pass", "exit 0"),
            api=self.Unreadable([unreadable]), location=loc)))
        # a fail or unevaluable outcome with an opened alert
        for v in (("fail", "exit 1"), None):
            out.append(("non-pass {0} opened".format(v), lambda v=v:
                        self.run_process([alert(2)], v)))
        # a pass outcome whose re-read or dismissal fails
        out.append(("reread fails", lambda: self.run_process(
            [alert(3)], ("pass", "exit 0"),
            api=self.RereadFails([alert(3)]))))
        out.append(("dismissal refused", lambda: self.run_process(
            [alert(4)], ("pass", "exit 0"),
            api=FakeApi([alert(4)], refuse=[4]))))
        return out

    def test_every_failing_shape_sets_failed(self):
        for name, run in self.scenarios():
            self.assertTrue(run()["failed"], name)

    def test_pass_with_nothing_wrong_does_not_fail(self):
        self.assertFalse(self.run_process([alert(5)], ("pass", "exit 0"))
                         ["failed"])
        self.assertFalse(self.run_process([], ("pass", "exit 0"))["failed"])

    def test_unproven_is_held_for_the_owner_not_failed(self):
        # T-MF107 (i): an unproven outcome is held for the owner in the
        # summary, `failed` stays false, and nothing is dismissed; with or
        # without an open alert of its rule.
        for alerts in ([alert(6)], []):
            api = FakeApi(alerts)
            res = self.run_process(alerts, ("unproven", "exit 3"), api=api)
            self.assertFalse(res["failed"], alerts)
            self.assertEqual(api.patches, [])
            self.assertEqual(res["held"], ["ex"])
            text = d.render(res)
            self.assertIn("held for the owner", text)
            self.assertIn("Outcome: ok", text)
        self.assertIn("left-open:precondition-unproven", d.render(
            self.run_process([alert(6)], ("unproven", "exit 3"))))

    def test_fail_and_unreadable_still_fail_beside_unproven(self):
        # T-MF107 (ii) a precondition `fail` still sets `failed`; (iii) an
        # unreadable alert still sets `failed`, even under an unproven one.
        self.assertTrue(self.run_process([alert(7)], ("fail", "exit 1"))
                        ["failed"])
        bad = alert(1, path=WF, line=8)
        res = self.run_process([bad], ("unproven", "exit 3"),
                               api=self.Unreadable([bad]),
                               location={"file": WF, "job": "build"})
        self.assertTrue(res["failed"])

    def test_every_failed_assignment_in_process_is_reached(self):
        # A branch that sets `failed` and can never run is dead code that
        # reads as a guarantee; each assignment must run in some scenario.
        import inspect
        lines, start = inspect.getsourcelines(d.process)
        sets = {start + i for i, ln in enumerate(lines)
                if re.search(r'result\["failed"\]\s*=\s*True', ln)}
        self.assertTrue(sets)
        code = d.process.__code__
        hit = set()

        def tracer(frame, event, arg):
            if frame.f_code is code:
                if event == "line":
                    hit.add(frame.f_lineno)
                return tracer
            return None

        old = sys.gettrace()
        sys.settrace(tracer)
        try:
            for _, run in self.scenarios():
                run()
        finally:
            sys.settrace(old)
        self.assertEqual(sorted(sets - hit), [],
                         "result['failed'] = True never reached")


class Foundations(Base):
    def test_unreadable_register_fails_and_dismisses_nothing(self):
        api = FakeApi([alert(1)])
        rc, text = self.run_main("{not json", api)
        self.assertEqual(rc, 1)
        self.assertEqual(api.patches, [])
        self.assertIn("FAILED", text)

    def test_register_not_array_fails(self):
        rc, _ = self.run_main({"a": 1}, FakeApi())
        self.assertEqual(rc, 1)

    def test_listing_failure_is_not_nothing_to_dismiss(self):
        api = FakeApi(list_error="boom")
        rc, text = self.run_main([entry()], api)
        self.assertEqual(rc, 1)
        self.assertNotIn("Nothing to dismiss", text)
        self.assertIn("alert listing failed", text)

    def test_paused(self):
        api = FakeApi([alert(1)])
        rc, text = self.run_main(
            [entry()], api,
            env={"DECIDED_ALERTS_PAUSED": "true"})
        self.assertEqual(rc, 0)
        self.assertIn("paused", text)
        self.assertEqual(api.patches, [])

    def test_empty_register(self):
        api = FakeApi([alert(1)])
        rc, text = self.run_main([], api)
        self.assertEqual(rc, 0)
        self.assertIn("register is empty", text)
        # no GitHub call at all, so no write either
        self.assertEqual(api.list_calls, 0)
        self.assertEqual(api.patches, [])

    def check_shipped(self, path):
        """The shipped register validates; while it is `[]` it is an ok,
        empty run. An owner-merged entry must not turn this test red."""
        data = json.loads(Path(path).read_text())
        self.assertEqual(reg_mod.validate_register(data)[1], [])
        if data == []:
            self.write_verdicts(path, data)
            rc = d.main(["--register", str(path),
                         "--verdicts", str(self.verdicts_path)],
                        env={"GITHUB_STEP_SUMMARY": str(self.summary),
                             "CHECKOUT_COMMIT": COMMIT},
                        api=FakeApi([alert(1)]))
            self.assertEqual(rc, 0)
            text = self.summary.read_text()
            self.assertIn("register is empty", text)
            self.assertIn("left untouched: not listed", text)
            self.assertNotIn("left untouched: 0", text)

    def test_shipped_register_validates(self):
        self.check_shipped(d.DEFAULT_REGISTER)

    def test_shipped_check_accepts_a_valid_entry(self):
        reg = Path(self.tmp.name) / "owner-added.json"
        reg.write_text(json.dumps([entry()]), encoding="utf-8")
        self.check_shipped(reg)

    def test_summary_lists_rule_alerts_and_unregistered_count(self):
        api = FakeApi([alert(1), alert(2, rule="py/else")])
        rc, text = self.run_main([entry()], api)
        self.assertEqual(rc, 0)
        self.assertIn("alert #1: dismissed", text)
        self.assertIn("precondition pass", text)
        self.assertIn("Unregistered open alerts left untouched: 1", text)

    def test_alerts_json_replaces_listing(self):
        path = Path(self.tmp.name) / "alerts.json"
        path.write_text(json.dumps([alert(1)]))
        api = d.Api("o/r", str(path))
        self.assertEqual(api.list_alerts()[0]["number"], 1)
        rc, text = self.run_main([entry()], api, extra=["--dry-run"])
        self.assertEqual(rc, 0)
        self.assertIn("dry-run", text)


class Dismissal(Base):
    def test_passing_precondition_dismisses_all_open_with_entry_fields(self):
        api = FakeApi([alert(1), alert(2), alert(3, state="dismissed")])
        rc, _ = self.run_main([entry()], api)
        self.assertEqual(rc, 0)
        self.assertEqual(api.patches, [
            (1, "false positive", "ex: decided by owner"),
            (2, "false positive", "ex: decided by owner")])

    def test_dry_run_writes_nothing(self):
        api = FakeApi([alert(1)])
        rc, text = self.run_main([entry()], api, extra=["--dry-run"])
        self.assertEqual(rc, 0)
        self.assertEqual(api.patches, [])
        self.assertIn("dry-run", text)

    def test_concurrently_dismissed_alert_is_not_overwritten(self):
        api = FakeApi([alert(1)])
        api.current[1] = alert(1, state="dismissed")
        rc, text = self.run_main([entry()], api)
        self.assertEqual(rc, 0)
        self.assertEqual(api.patches, [])
        self.assertIn("untouched:not-open", text)

    def test_red_pr_check_is_reported_and_nothing_else_happens(self):
        api = FakeApi([alert(1, ref="refs/pull/7/merge")], check="failure")
        rc, text = self.run_main([entry()], api)
        self.assertEqual(rc, 0)
        self.assertEqual(api.check_reads, [7])
        self.assertIn("PR #7: `Code scanning results` check was failing "
                      "when read at the time of the run", text)
        self.assertNotIn("rerun", text.lower())

    def test_green_pr_check_is_reported(self):
        api = FakeApi([alert(1, ref="refs/pull/7/merge")])
        rc, text = self.run_main([entry()], api)
        self.assertEqual(rc, 0)
        self.assertIn("PR #7: `Code scanning results` check is success", text)

    def test_unreadable_pr_check_is_reported_not_failed(self):
        api = FakeApi([alert(1, ref="refs/pull/7/merge")], check=None)
        rc, text = self.run_main([entry()], api)
        self.assertEqual(rc, 0)
        self.assertIn("check is not readable", text)

    def test_non_pr_ref_not_checked(self):
        api = FakeApi([alert(1)], check="failure")
        rc, text = self.run_main([entry()], api)
        self.assertEqual(rc, 0)
        self.assertEqual(api.check_reads, [])
        self.assertNotIn("PR #", text)

    def test_no_check_read_without_a_dismissal(self):
        api = FakeApi([alert(1, ref="refs/pull/7/merge")], check="failure")
        self.run_main([entry()], api, verdicts={RULE: "fail"})
        self.assertEqual(api.check_reads, [])

    def test_check_report_reads_the_code_scanning_app_runs(self):
        # The check runs are named after the tool ("CodeQL"), never
        # "Code scanning results"; that is only the checks-list heading.
        runs = [{"name": "Analyze (python)", "conclusion": "success",
                 "app": {"slug": "github-actions"}},
                {"name": "CodeQL", "conclusion": "failure",
                 "app": {"slug": "github-advanced-security"}}]

        class Gh(d.Api):
            def _gh(self, args):
                path = next(a for a in args if a.startswith("repos/"))
                if path.endswith("/pulls/7"):
                    return 0, "abc\n", ""
                m = re.search(r"check_name=([^&]+)", path)
                mine = [r for r in runs if not m or
                        r["name"] == m.group(1).replace("%20", " ")]
                if "--slurp" in args:
                    return 0, json.dumps([{"check_runs": mine}]), ""
                first = mine[0]["conclusion"] if mine else None
                return 0, json.dumps(first), ""
        self.assertEqual(Gh("o/r").pr_check_conclusion(7), "failure")
        self.assertIsNone(d.check_state(runs[:1]))
        self.assertEqual(d.check_state(
            [dict(runs[1], conclusion=None)]), "in progress")

    def test_reopened_between_listing_and_reread_is_not_dismissed(self):
        api = FakeApi([alert(1)])
        api.current[1] = alert(1, updated="2026-02-01T00:00:00Z")
        rc, text = self.run_main([entry()], api)
        self.assertEqual(rc, 0)
        self.assertEqual(api.patches, [])
        self.assertIn("alert #1: left-open:possibly-reopened", text)

    def test_script_has_no_rerun_path(self):
        # The job holds no actions: write (owner decision, 2026-12-02), so
        # the script must not carry a re-run call or its switch.
        source = Path(d.__file__).read_text(encoding="utf-8")
        for needle in ('"rerun"', "/rerun", "/actions/runs", "RERUN_ON",
                       "def rerun"):
            self.assertFalse(needle in source, needle)


class Failures(Base):
    def assert_left_open(self, label, **kw):
        api = FakeApi([alert(1), alert(2)])
        rc, text = self.run_main([entry()], api, **kw)
        self.assertEqual(rc, 1)
        self.assertEqual(api.patches, [])
        self.assertIn(label, text)
        self.assertIn(RULE, text)
        self.assertIn("alert #1", text)
        return text

    def test_verdict_fail(self):
        self.assert_left_open("left-open:precondition-failed",
                              verdicts={RULE: "fail"})

    def test_verdict_unevaluable(self):
        text = self.assert_left_open("left-open:precondition-unevaluable",
                                     verdicts=[{"entry_id": "ex",
                                                "verdict": "unevaluable",
                                                "detail": "timed out"}])
        self.assertIn("precondition unevaluable (timed out)", text)

    def test_verdict_unproven_is_never_dismissed(self):
        # spec 150 T-MF69/70: an unproven verdict dismisses nothing; its
        # alerts are left open for the owner. T-MF106: it is held for the
        # owner and no longer fails the run.
        api = FakeApi([alert(1), alert(2)])
        rc, text = self.run_main([entry()], api, verdicts=[{
            "entry_id": "ex", "verdict": "unproven",
            "detail": "exit status 3"}])
        self.assertEqual(rc, 0, text)
        self.assertEqual(api.patches, [])
        self.assertIn("left-open:precondition-unproven", text)
        self.assertIn("alert #1", text)
        self.assertIn("precondition unproven (exit status 3); held for the "
                      "owner", text)
        self.assertIn("Outcome: ok", text)

    def test_failing_verdict_fails_the_run_with_no_open_alert(self):
        # SC-004: a precondition that stops passing is seen on the first
        # run after, not only once an alert of its rule appears.
        for verdicts, shown in (
                ({RULE: "fail"}, "precondition fail (exit status 0)"),
                ([{"entry_id": "ex", "verdict": "unevaluable",
                   "detail": "could not start"}],
                 "precondition unevaluable (could not start)"),
                ({RULE: "-"},
                 "precondition unevaluable (no verdict for this entry)")):
            with self.subTest(verdicts=verdicts):
                api = FakeApi([alert(1, state="dismissed"),
                               alert(2, rule="py/other")])
                rc, text = self.run_main([entry()], api, verdicts=verdicts)
                self.assertEqual(rc, 1, text)
                self.assertEqual(api.patches, [])
                self.assertIn(f"`ex` rule `{RULE}`: {shown}", text)
                self.assertIn("Outcome: failed", text)
                self.assertNotIn("Nothing to dismiss", text)

    def test_passing_verdict_with_no_open_alert_is_ok(self):
        api = FakeApi([alert(1, state="dismissed")])
        rc, text = self.run_main([entry()], api)
        self.assertEqual(rc, 0, text)
        self.assertIn("Outcome: ok", text)

    def test_missing_record_is_unevaluable_and_others_proceed(self):
        api = FakeApi([alert(1), alert(2, rule="py/b")])
        reg = [entry(), entry(id="b", rule_id="py/b", note="b ok")]
        rc, text = self.run_main(reg, api, verdicts={RULE: "-"})
        self.assertEqual(rc, 1)
        self.assertEqual([p[0] for p in api.patches], [2])
        self.assertIn("unevaluable (no verdict for this entry)", text)

    def test_other_rules_still_processed_after_failure(self):
        api = FakeApi([alert(1), alert(2, rule="py/b")])
        reg = [entry(), entry(id="b", rule_id="py/b", note="b ok")]
        rc, _ = self.run_main(reg, api, verdicts={RULE: "fail"})
        self.assertEqual(rc, 1)
        self.assertEqual([p[0] for p in api.patches], [2])

    def test_refused_dismissal_fails_and_continues(self):
        api = FakeApi([alert(1), alert(2)], refuse=[1])
        rc, text = self.run_main([entry()], api)
        self.assertEqual(rc, 1)
        self.assertEqual([p[0] for p in api.patches], [1, 2])
        self.assertIn("alert #1: left-open:dismissal-refused", text)
        self.assertIn("alert #2: dismissed", text)

    def test_malformed_entry_dismisses_nothing_for_its_rule(self):
        api = FakeApi([alert(1), alert(2, rule="py/b")])
        reg = [entry(reason="nope"),
               entry(id="b", rule_id="py/b", note="b ok")]
        rc, text = self.run_main(reg, api)
        self.assertEqual(rc, 1)
        self.assertEqual([p[0] for p in api.patches], [2])
        self.assertIn("left-open:malformed-entry", text)

    def test_duplicate_entries_dismiss_nothing(self):
        api = FakeApi([alert(1)])
        reg = [entry(), entry(id="two", note="two ok")]
        rc, _ = self.run_main(reg, api)
        self.assertEqual(rc, 1)
        self.assertEqual(api.patches, [])


class Untouched(Base):
    def test_unregistered_open_alert_untouched_and_counted(self):
        api = FakeApi([alert(1, rule="py/other")])
        rc, text = self.run_main([entry()], api)
        self.assertEqual(rc, 0)
        self.assertEqual(api.patches, [])
        self.assertIn("untouched: 1", text)

    def test_non_open_alerts_never_written(self):
        api = FakeApi([alert(1), alert(2, state="dismissed"),
                       alert(3, state="fixed")])
        self.run_main([entry()], api)
        self.assertEqual([p[0] for p in api.patches], [1])

    def test_possibly_reopened_is_skipped_and_not_a_failure(self):
        api = FakeApi([alert(1, updated="2026-02-01T00:00:00Z")])
        rc, text = self.run_main([entry()], api)
        self.assertEqual(rc, 0)
        self.assertEqual(api.patches, [])
        self.assertIn("left-open:possibly-reopened", text)

    def test_trailing_newline_id_is_invalid(self):
        valid, _ = reg_mod.validate_register([entry(id="ex\n", note="ex\n ok")])
        self.assertEqual(valid, [])

    def test_failed_reread_is_a_failure_not_not_open(self):
        class Broken(FakeApi):
            def get_alert(self, n):
                raise d.ReadError("boom")
        api = Broken([alert(1)])
        rc, text = self.run_main([entry()], api)
        self.assertEqual(rc, 1)
        self.assertIn("left-open:reread-failed", text)
        self.assertEqual(api.patches, [])

    def test_non_open_alerts_are_counted_not_listed(self):
        api = FakeApi([alert(1)] + [alert(n, state="dismissed")
                                    for n in range(10, 15)])
        rc, text = self.run_main([entry()], api)
        self.assertEqual(rc, 0)
        self.assertIn("5 non-open alert(s)", text)
        self.assertNotIn("alert #10", text)

    def test_empty_repository_fails_fast(self):
        rc, text = self.run_main([entry()], None)
        self.assertEqual(rc, 1)
        self.assertIn("GITHUB_REPOSITORY is empty", text)

    def test_timeout_kills_grandchild_holding_pipes(self):
        import time
        code = ("import subprocess,sys,time;"
                "subprocess.Popen([sys.executable,'-c','import time;"
                "time.sleep(30)']);time.sleep(30)")
        start = time.time()
        self.assertEqual(pc.run_precondition([sys.executable, "-c", code],
                                             timeout=0.5),
                         ("unevaluable", "timed out"))
        self.assertLess(time.time() - start, 10)

    def test_listing_includes_pull_request_refs(self):
        calls = []

        class Gh(d.Api):
            def _gh(self, args):
                calls.append(args[-1])
                path = args[-1]
                if "pulls?" in path:
                    body = [{"number": 7}]
                elif "ref=refs/pull/7/merge" in path:
                    body = [{"number": 2}, {"number": 1}]
                else:
                    body = [{"number": 1}]
                return 0, json.dumps([body]), ""
        got = Gh("o/r").list_alerts()
        self.assertEqual(sorted(a["number"] for a in got), [1, 2])
        self.assertTrue(any("ref=refs/pull/7/merge" in c for c in calls))

    def test_alert_only_on_the_head_ref_is_dismissed(self):
        # PR #1707, 2026-12-31: the default setup analyses refs/pull/N/head,
        # so the merge listing was empty and the run said "Nothing to
        # dismiss" while four alerts of a registered rule kept the check red.
        found = alert(1, ref="refs/pull/7/head")

        class Gh(d.Api):
            def _gh(self, args):
                path = args[-1]
                if "pulls?" in path:
                    return 0, json.dumps([[{"number": 7}]]), ""
                body = [found] if "ref=refs/pull/7/head" in path else []
                return 0, json.dumps([body]), ""
        listed = Gh("o/r").list_alerts()
        self.assertEqual([a["number"] for a in listed], [1])
        api = FakeApi(listed, check="success")
        rc, text = self.run_main([entry()], api)
        self.assertEqual(rc, 0)
        self.assertEqual(len(api.patches), 1)
        self.assertEqual(api.check_reads, [7])
        self.assertIn("PR #7: `Code scanning results` check is success", text)

    def reread_as(self, **changes):
        """The numbers dismissed when a pull request's alert is listed as
        open and its re-read by number (no ref) differs by `changes`."""
        patched = []
        listed = alert(1, ref="refs/pull/7/head")
        listed["most_recent_instance"]["state"] = "open"
        fresh = json.loads(json.dumps(listed))
        fresh["most_recent_instance"]["state"] = changes.pop(
            "instance", "open")
        fresh.update(changes)

        class Gh(d.Api):
            def _gh(self, args):
                path = next(a for a in args if a.startswith("repos/"))
                if "PATCH" in args:
                    patched.append(int(path.rsplit("/", 1)[1]))
                    return 0, "{}", ""
                if path.endswith("/alerts/1"):
                    return 0, json.dumps(fresh), ""
                if "pulls?" in path:
                    return 0, json.dumps([[{"number": 7}]]), ""
                body = [listed] if "ref=refs/pull/7/head" in path else []
                return 0, json.dumps([body]), ""
        self.run_main([entry()], Gh("o/r"))
        return patched

    def test_null_state_on_the_reread_is_read_from_the_instance(self):
        # What GitHub returned for PR #1707's alerts, 2026-12-31: "open" in
        # the ref's listing, null by number.
        self.assertEqual(self.reread_as(state=None), [1])

    def test_null_state_that_is_not_provably_open_is_untouched(self):
        self.assertEqual(self.reread_as(state=None, instance="fixed"), [])
        self.assertEqual(self.reread_as(state=None, instance=None), [])
        self.assertEqual(self.reread_as(state=None, dismissed_at=OLD), [])
        self.assertEqual(self.reread_as(state="fixed"), [])
        self.assertEqual(self.reread_as(state="dismissed"), [])

    def test_pr_listing_404_is_empty_not_a_failure(self):
        class Gh(d.Api):
            def _gh(self, args):
                path = args[-1]
                if "pulls?" in path:
                    return 0, json.dumps([[{"number": 7}, {"number": 8}]]), ""
                if "ref=refs/pull/7/merge" in path:
                    return 1, "", "gh: Not Found (HTTP 404)"
                if "ref=refs/pull/8/merge" in path:
                    return 0, json.dumps([[{"number": 1}]]), ""
                return 0, json.dumps([[{"number": 1}]]), ""
        got = Gh("o/r").list_alerts()
        self.assertEqual([a["number"] for a in got], [1])

    def test_pr_listing_failure_quoting_404_is_a_failure(self):
        # A timed-out listing's message quotes its path, and pull request
        # #1404's path contains "404": that is a failed listing (FR-003),
        # not a pull request with no analysis.
        class Gh(d.Api):
            def _gh(self, args):
                path = args[-1]
                if "pulls?" in path:
                    return 0, json.dumps([[{"number": 1404}]]), ""
                if "ref=refs/pull/1404/merge" in path:
                    return 1, "", (f"Command '['gh', 'api', '{path}']' "
                                   "timed out after 120 seconds")
                return 0, json.dumps([[{"number": 1}]]), ""
        with self.assertRaises(d.ListingError):
            Gh("o/r").list_alerts()

    def test_main_branch_copy_keeps_pr_ref_for_check_report(self):
        class Gh(d.Api):
            def _gh(self, args):
                path = args[-1]
                if "pulls?" in path:
                    return 0, json.dumps([[{"number": 7}]]), ""
                body = [{"number": 1, "most_recent_instance":
                         {"ref": "refs/heads/main"}}]
                return 0, json.dumps([body]), ""
        got = Gh("o/r").list_alerts()
        notes = []
        api = FakeApi([])
        d.check_report_step(api, got, notes)
        self.assertEqual(api.check_reads, [7])

    def test_gh_call_timeout_is_an_error_not_a_hang(self):
        import subprocess
        from unittest import mock
        with mock.patch.object(
                subprocess, "run",
                side_effect=subprocess.TimeoutExpired("gh", 1)):
            rc, _, _ = d.Api("o/r")._gh(["api", "x"])
        self.assertEqual(rc, 1)

    def test_unproven_exit_is_its_own_verdict(self):
        # spec 150 T-MF69/70: exit 3 is "unproven", neither pass nor fail,
        # and the verdicts file accepts it.
        self.assertEqual(pc.run_precondition(
            [sys.executable, "-c", "import sys; sys.exit(3)"]),
            ("unproven", "exit status 3"))
        self.assertIn("unproven", reg_mod.VERDICTS)
        self.assertEqual(reg_mod.UNPROVEN_EXIT, 3)

    def test_normal_exit_reaps_leftover_grandchild(self):
        import os
        import time
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        pidfile = Path(tmp.name) / "pid"
        code = ("import subprocess,sys;"
                "p=subprocess.Popen([sys.executable,'-c','import time;"
                "time.sleep(30)']);"
                f"open({str(pidfile)!r},'w').write(str(p.pid))")
        self.assertEqual(pc.run_precondition([sys.executable, "-c", code]),
                         ("pass", "exit status 0"))
        pid = int(pidfile.read_text())
        self.addCleanup(lambda: _kill_quietly(pid))
        for _ in range(50):
            try:
                os.kill(pid, 0)
                # a killed orphan can linger as a zombie without a reaper
                stat = Path(f"/proc/{pid}/stat").read_text()
                if stat.rsplit(")", 1)[1].split()[0] == "Z":
                    return
            except OSError:
                return
            time.sleep(0.1)
        self.fail("grandchild still running")

    def test_lost_exit_status_is_unevaluable_not_pass(self):
        import signal
        old = signal.signal(signal.SIGCHLD, signal.SIG_IGN)
        try:
            got = pc.run_precondition(["false"])
        finally:
            signal.signal(signal.SIGCHLD, old)
        self.assertEqual(got, ("unevaluable", "exit status lost"))

    def test_lost_exit_status_sends_no_group_kill(self):
        # The leader's pid may already be reused when its status is lost.
        import os
        import signal
        from unittest import mock
        old = signal.signal(signal.SIGCHLD, signal.SIG_IGN)
        try:
            with mock.patch.object(os, "killpg") as killpg:
                got = pc.run_precondition(["false"])
        finally:
            signal.signal(signal.SIGCHLD, old)
        self.assertEqual(got, ("unevaluable", "exit status lost"))
        killpg.assert_not_called()

    def test_gh_calls_stop_when_the_run_budget_is_spent(self):
        import subprocess
        from unittest import mock
        with mock.patch.object(subprocess, "run") as run:
            rc, _, err = d.Api("o/r", deadline=time.monotonic() - 1)._gh(
                ["api", "x"])
            self.assertEqual(rc, 1)
            self.assertIn("time budget is spent", err)
            run.assert_not_called()
            run.return_value = subprocess.CompletedProcess([], 0, "", "")
            d.Api("o/r", deadline=time.monotonic() + 5)._gh(["api", "x"])
            self.assertLessEqual(run.call_args.kwargs["timeout"], 5)

    def test_main_bounds_the_listing_by_the_run_budget(self):
        import subprocess
        from unittest import mock
        reg = self.write_register([entry()])
        self.write_verdicts(reg, [entry()])
        with mock.patch.object(d, "DISMISS_BUDGET", -1), \
                mock.patch.object(subprocess, "run") as run:
            rc = d.main(["--register", str(reg),
                         "--verdicts", str(self.verdicts_path)],
                        env={"GITHUB_REPOSITORY": "o/r",
                             "GITHUB_STEP_SUMMARY": str(self.summary)})
        self.assertEqual(rc, 1)
        run.assert_not_called()
        self.assertIn("time budget is spent", self.summary.read_text())

    def test_fresh_alert_is_dismissable(self):
        self.assertFalse(d.possibly_reopened(alert(1)))


class TamperedVerdicts(Base):
    """A verdicts file that is missing, unreadable, malformed or not for
    this register: every entry is unevaluable, nothing is dismissed and the
    run fails, with the rejection in the summary."""

    def assert_rejected(self, why, register=None, **kw):
        register = register or [entry()]
        api = FakeApi([alert(1)])
        rc, text = self.run_main(register, api, **kw)
        self.assertEqual(rc, 1, text)
        self.assertEqual(api.patches, [])
        self.assertIn("verdicts file rejected", text)
        self.assertIn(why, text)
        self.assertIn("alert #1: left-open:precondition-unevaluable", text)
        self.assertIn("precondition unevaluable (verdicts file rejected)", text)
        self.assertIn("Outcome: failed", text)

    def record(self, **kw):
        base = {"entry_id": "ex", "verdict": "pass", "detail": "exit status 0"}
        base.update(kw)
        return base

    def test_hash_mismatch(self):
        self.assert_rejected("computed from another register",
                             digest="a" * 64)

    def test_stale_verdicts_from_an_older_register(self):
        reg = self.write_register([entry(note="ex: an older note")])
        self.write_verdicts(reg, [entry(note="ex: an older note")])
        self.assert_rejected("computed from another register",
                             write=False)

    def test_missing_file(self):
        self.assert_rejected("verdicts file unreadable", write=False)

    def test_not_json(self):
        self.assert_rejected("verdicts file unreadable", doc="{nope")

    def test_no_verdicts_path(self):
        api = FakeApi([alert(1)])
        reg = self.write_register([entry()])
        rc = d.main(["--register", str(reg)],
                    env={"GITHUB_STEP_SUMMARY": str(self.summary),
                         "CHECKOUT_COMMIT": COMMIT}, api=api)
        self.assertEqual(rc, 1)
        self.assertEqual(api.patches, [])
        self.assertIn("VERDICTS_DIR is empty", self.summary.read_text())

    def test_unknown_rule(self):
        self.assert_rejected("names no valid register entry", verdicts=[
            self.record(), self.record(entry_id="not-registered")])

    def test_record_for_a_malformed_entry_is_unknown(self):
        # Valid only in the dismissal half's own read counts.
        reg = [entry(), entry(id="b", rule_id="py/b", note="b ok",
                              reason="nope")]
        self.assert_rejected("names no valid register entry", register=reg,
                             verdicts=[self.record(),
                                       self.record(entry_id="b")])

    def test_extra_top_level_field(self):
        reg = self.write_register([entry()])
        self.assert_rejected("exactly `register_sha256`, `commit` and "
                             "`verdicts`", doc={
            "register_sha256": digest_of(reg), "commit": COMMIT,
            "verdicts": [self.record()], "dismiss": [1]})

    def test_extra_record_field(self):
        self.assert_rejected("exactly `entry_id`", verdicts=[
            self.record(reason="won't fix")])

    def test_wrong_types(self):
        for rec, why in ((self.record(verdict=True), "verdict is not one of"),
                         (self.record(verdict="PASS"), "verdict is not one of"),
                         (self.record(entry_id=5), "names no valid register entry"),
                         (self.record(detail=0), "detail is not one"),
                         (self.record(detail="`rm -rf /`"), "detail is not one"),
                         ("pass", "exactly `entry_id`")):
            with self.subTest(rec=rec):
                self.assert_rejected(why, verdicts=[rec])

    def test_verdicts_not_a_list(self):
        reg = self.write_register([entry()])
        self.assert_rejected("`verdicts` is not an array", doc={
            "register_sha256": digest_of(reg), "commit": COMMIT,
            "verdicts": {RULE: "pass"}})

    def test_digest_not_hex(self):
        self.assert_rejected("not a sha256 hex digest", doc={
            "register_sha256": "x", "commit": COMMIT,
            "verdicts": [self.record()]})

    def test_verdicts_from_another_commit_of_main(self):
        # main moved between the jobs, or "Re-run failed jobs" handed the
        # dismiss job an earlier attempt's artifact: same register, other
        # commit. The pass it records is not about the code this job read.
        self.assert_rejected("computed at another commit", commit="d" * 40)

    def test_verdicts_without_a_commit(self):
        reg = self.write_register([entry()])
        self.assert_rejected("exactly `register_sha256`, `commit` and "
                             "`verdicts`", doc={
            "register_sha256": digest_of(reg), "verdicts": [self.record()]})

    def test_commit_not_a_sha(self):
        for bad in ("main", "C" * 40, 40, None):
            with self.subTest(commit=bad):
                self.assert_rejected("`commit` is not a commit SHA",
                                     commit=bad)

    def test_own_checkout_commit_unknown(self):
        for own in ("", "main"):
            with self.subTest(own=own):
                self.assert_rejected("checkout commit is unknown",
                                     env={"CHECKOUT_COMMIT": own})

    def test_duplicate_record(self):
        self.assert_rejected("repeats an entry",
                             verdicts=[self.record(), self.record()])

    def test_rejected_file_fails_the_run_with_no_registered_alert_open(self):
        api = FakeApi([alert(1, rule="py/other")])
        rc, text = self.run_main([entry()], api, digest="a" * 64)
        self.assertEqual(rc, 1)
        self.assertIn("verdicts file rejected", text)
        self.assertEqual(api.patches, [])

    def test_empty_register_with_a_rejected_file_fails(self):
        api = FakeApi([alert(1)])
        rc, text = self.run_main([], api, write=False)
        self.assertEqual(rc, 1)
        self.assertIn("verdicts file rejected", text)
        self.assertEqual(api.list_calls, 0)


class DismissalLaunchesNothing(Base):
    def test_register_command_never_runs_in_the_dismissal_half(self):
        # The register names a precondition; the dismissal half reads its
        # verdict from the file and never runs it.
        import os
        import subprocess
        from unittest import mock
        marker = Path(self.tmp.name) / "ran"
        pre = [sys.executable, "-c",
               f"open({str(marker)!r}, 'w').write('x')"]
        api = FakeApi([alert(1)])
        boom = AssertionError("the dismissal half launched a process")
        with mock.patch.object(subprocess, "Popen", side_effect=boom), \
                mock.patch.object(subprocess, "run", side_effect=boom), \
                mock.patch.object(os, "system", side_effect=boom):
            rc, text = self.run_main([entry(precondition=pre)], api)
        self.assertEqual(rc, 0, text)
        self.assertFalse(marker.exists())
        self.assertEqual([p[0] for p in api.patches], [1])

    def test_failing_precondition_on_disk_does_not_override_a_verdict(self):
        # A pass in the verdicts file is what counts here, never a re-run.
        api = FakeApi([alert(1)])
        rc, _ = self.run_main([entry(precondition=["false"])], api)
        self.assertEqual(rc, 0)
        self.assertEqual([p[0] for p in api.patches], [1])

    def test_dismissal_module_has_no_precondition_runner(self):
        self.assertFalse(hasattr(d, "run_precondition"))
        self.assertFalse(hasattr(d, "precondition_env"))


class Preconditions(unittest.TestCase):
    """The preconditions half: runs every valid entry's precondition and
    writes the verdicts file tied to the register's sha256."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.summary = Path(self.tmp.name) / "summary.md"
        self.out = Path(self.tmp.name) / "out" / reg_mod.VERDICTS_FILE

    def run_pc(self, register, env=None, timeout=5):
        reg = Path(self.tmp.name) / "register.json"
        reg.write_text(register if isinstance(register, str)
                       else json.dumps(register), encoding="utf-8")
        e = {"GITHUB_STEP_SUMMARY": str(self.summary),
             "VERDICTS_DIR": str(self.out.parent), "CHECKOUT_COMMIT": COMMIT}
        e.update(env or {})
        self.summary.unlink(missing_ok=True)  # emit() appends
        self.out.unlink(missing_ok=True)
        rc = pc.main(["--register", str(reg)], env=e, timeout=timeout)
        text = self.summary.read_text() if self.summary.exists() else ""
        doc = json.loads(self.out.read_text()) if self.out.exists() else None
        return rc, text, doc, reg

    def test_one_record_per_valid_entry_and_exit_0_whatever_the_verdicts(self):
        crash = [sys.executable, "-c", "import os; os._exit(70)"]
        register = [entry(),
                    entry(id="b", rule_id="py/b", note="b", precondition=["false"]),
                    entry(id="c", rule_id="py/c", note="c", precondition=crash),
                    entry(id="e", rule_id="py/e", note="e",
                          precondition=["/nonexistent/prog"])]
        rc, text, doc, reg = self.run_pc(register)
        self.assertEqual(rc, 0, text)
        self.assertEqual(doc["register_sha256"], digest_of(reg))
        self.assertEqual(doc["commit"], COMMIT)
        self.assertEqual(doc["verdicts"], [
            {"entry_id": "ex", "verdict": "pass", "detail": "exit status 0"},
            {"entry_id": "b", "verdict": "fail", "detail": "exit status 1"},
            {"entry_id": "c", "verdict": "unevaluable",
             "detail": "exit status 70"},
            {"entry_id": "e", "verdict": "unevaluable",
             "detail": "could not start"}])
        # what it writes, the dismissal half accepts
        got = reg_mod.read_verdicts(str(self.out), digest_of(reg), COMMIT,
                                    reg_mod.validate_register(register)[0])
        self.assertEqual(got["ex"], ("pass", "exit status 0"))

    def test_timeout_is_unevaluable(self):
        slow = [sys.executable, "-c", "import time; time.sleep(30)"]
        rc, _, doc, _ = self.run_pc([entry(precondition=slow)], timeout=0.3)
        self.assertEqual(rc, 0)
        self.assertEqual(doc["verdicts"][0]["verdict"], "unevaluable")
        self.assertEqual(doc["verdicts"][0]["detail"], "timed out")

    def test_empty_register_writes_an_empty_verdicts_file(self):
        rc, text, doc, reg = self.run_pc([])
        self.assertEqual(rc, 0)
        self.assertEqual(doc, {"register_sha256": digest_of(reg),
                               "commit": COMMIT, "verdicts": []})

    def test_malformed_entry_is_not_run(self):
        marker = Path(self.tmp.name) / "ran"
        pre = [sys.executable, "-c", f"open({str(marker)!r}, 'w')"]
        rc, text, doc, _ = self.run_pc([entry(precondition=pre, reason="no")])
        self.assertEqual(rc, 0)
        self.assertFalse(marker.exists())
        self.assertEqual(doc["verdicts"], [])
        self.assertIn("malformed entry", text)

    def test_paused_runs_nothing_and_writes_empty_verdicts(self):
        marker = Path(self.tmp.name) / "ran"
        pre = [sys.executable, "-c", f"open({str(marker)!r}, 'w')"]
        rc, text, doc, reg = self.run_pc([entry(precondition=pre)],
                                         env={"DECIDED_ALERTS_PAUSED": "true"})
        self.assertEqual(rc, 0)
        self.assertFalse(marker.exists())
        self.assertIn("paused", text)
        self.assertEqual(doc, {"register_sha256": digest_of(reg),
                               "commit": COMMIT, "verdicts": []})

    def test_unreadable_register_fails_and_writes_nothing(self):
        rc, text, doc, _ = self.run_pc("{not json")
        self.assertEqual(rc, 1)
        self.assertIsNone(doc)
        self.assertIn("FAILED", text)

    def test_unreadable_register_while_paused_matches_no_register(self):
        rc, _, doc, _ = self.run_pc("{not json",
                                    env={"DECIDED_ALERTS_PAUSED": "true"})
        self.assertEqual(rc, 0)
        self.assertEqual(doc["register_sha256"], pc.NO_DIGEST)

    def test_no_checkout_commit_fails_and_writes_nothing(self):
        for bad in ("", "main", "c" * 39):
            with self.subTest(commit=bad):
                rc, text, doc, _ = self.run_pc(
                    [entry()], env={"CHECKOUT_COMMIT": bad})
                self.assertEqual(rc, 1)
                self.assertIsNone(doc)
                self.assertIn("CHECKOUT_COMMIT is not a commit SHA", text)

    def test_paused_without_a_commit_matches_no_commit(self):
        rc, _, doc, _ = self.run_pc([entry()], env={
            "DECIDED_ALERTS_PAUSED": "true", "CHECKOUT_COMMIT": ""})
        self.assertEqual(rc, 0)
        self.assertEqual(doc["commit"], pc.NO_COMMIT)

    def test_no_verdicts_path_fails(self):
        rc, text, _, _ = self.run_pc([], env={"VERDICTS_DIR": ""})
        self.assertEqual(rc, 1)
        self.assertIn("VERDICTS_DIR is empty", text)

    def test_unwritable_verdicts_fails(self):
        blocker = Path(self.tmp.name) / "file"
        blocker.write_text("x")
        rc, text, _, _ = self.run_pc([], env={"VERDICTS_DIR": str(blocker)})
        self.assertEqual(rc, 1)
        self.assertIn("verdicts file not written", text)

    def test_hanging_preconditions_stay_within_the_budget(self):
        from unittest import mock
        slow = [sys.executable, "-c", "import time; time.sleep(30)"]
        register = [entry(precondition=slow),
                    entry(id="two", rule_id="py/two", note="two: x",
                          precondition=slow)]
        start = time.monotonic()
        with mock.patch.object(pc, "PRECONDITION_BUDGET", 1):
            rc, text, doc, _ = self.run_pc(register, timeout=4)
        self.assertLess(time.monotonic() - start, 3.5)
        self.assertEqual(rc, 0)
        self.assertEqual([r["verdict"] for r in doc["verdicts"]],
                         ["unevaluable", "unevaluable"])
        self.assertIn(reg_mod.BUDGET_SPENT, [r["detail"] for r in doc["verdicts"]])

    def test_every_detail_it_writes_is_one_the_reader_accepts(self):
        for detail in ("exit status 0", "exit status 1", "exit status -9",
                       "exit status 255", "timed out", "could not start",
                       "exit status lost", reg_mod.BUDGET_SPENT):
            self.assertTrue(reg_mod.DETAIL_RE.fullmatch(detail), detail)


def _kill_quietly(pid):
    import os
    import signal
    try:
        os.kill(pid, signal.SIGKILL)
    except OSError:
        pass


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/env python3
"""Fixture tests for dismiss_decided_alerts.py (spec 138, FR-015).

Run: python .github/scripts/test_dismiss_decided_alerts.py
"""
import json
import re
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dismiss_decided_alerts as d  # noqa: E402

RULE = "py/example"
OLD = "2026-01-01T00:00:00Z"


def entry(**kw):
    base = {"id": "ex", "rule_id": RULE, "precondition": ["true"],
            "reason": "false positive", "note": "ex: decided by owner"}
    base.update(kw)
    return base


def alert(n, rule=RULE, state="open", created=OLD, updated=OLD,
          dismissed_at=None, ref="refs/heads/main"):
    return {"number": n, "state": state, "rule": {"id": rule},
            "created_at": created, "updated_at": updated,
            "dismissed_at": dismissed_at,
            "most_recent_instance": {"ref": ref}}


class FakeApi:
    """Has only the methods the script may call: a call to anything else
    (a re-run, any other write) raises AttributeError and fails the test."""

    def __init__(self, alerts=None, list_error=None, refuse=(),
                 check="success"):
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


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.summary = Path(self.tmp.name) / "summary.md"

    def run_main(self, register, api, env=None, timeout=5, extra=()):
        reg = Path(self.tmp.name) / "register.json"
        if isinstance(register, str):
            reg.write_text(register, encoding="utf-8")
        else:
            reg.write_text(json.dumps(register), encoding="utf-8")
        e = {"GITHUB_STEP_SUMMARY": str(self.summary)}
        e.update(env or {})
        rc = d.main(["--register", str(reg), *extra], env=e, api=api,
                    timeout=timeout)
        text = self.summary.read_text() if self.summary.exists() else ""
        return rc, text


class RegisterValidation(unittest.TestCase):
    def check(self, data):
        return d.validate_register(data)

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
        self.assertEqual(d.validate_register(data)[1], [])
        if data == []:
            rc = d.main(["--register", str(path)],
                        env={"GITHUB_STEP_SUMMARY": str(self.summary)},
                        api=FakeApi([alert(1)]))
            self.assertEqual(rc, 0)
            self.assertIn("register is empty", self.summary.read_text())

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
        self.run_main([entry(precondition=["false"])], api)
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
    def assert_left_open(self, pre, label, **kw):
        api = FakeApi([alert(1), alert(2)])
        rc, text = self.run_main([entry(precondition=pre)], api, **kw)
        self.assertEqual(rc, 1)
        self.assertEqual(api.patches, [])
        self.assertIn(label, text)
        self.assertIn(RULE, text)
        self.assertIn("alert #1", text)

    def test_precondition_fails(self):
        self.assert_left_open(["false"], "left-open:precondition-failed")

    def test_precondition_missing_program(self):
        self.assert_left_open(["/nonexistent/prog"],
                              "left-open:precondition-unevaluable")

    def test_precondition_crashes(self):
        self.assert_left_open(
            [sys.executable, "-c", "import os; os._exit(70)"],
            "left-open:precondition-unevaluable")

    def test_precondition_times_out(self):
        self.assert_left_open(
            [sys.executable, "-c", "import time; time.sleep(30)"],
            "left-open:precondition-unevaluable", timeout=0.3)

    def test_other_rules_still_processed_after_failure(self):
        api = FakeApi([alert(1), alert(2, rule="py/b")])
        reg = [entry(precondition=["false"]),
               entry(id="b", rule_id="py/b", note="b ok")]
        rc, _ = self.run_main(reg, api)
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
        valid, _ = d.validate_register([entry(id="ex\n", note="ex\n ok")])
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
        self.assertEqual(d.run_precondition([sys.executable, "-c", code],
                                            timeout=0.5), "unevaluable")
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
        self.assertEqual(d.run_precondition([sys.executable, "-c", code]),
                         "pass")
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
            got = d.run_precondition(["false"])
        finally:
            signal.signal(signal.SIGCHLD, old)
        self.assertEqual(got, "unevaluable")

    def test_lost_exit_status_sends_no_group_kill(self):
        # The leader's pid may already be reused when its status is lost.
        import os
        import signal
        from unittest import mock
        old = signal.signal(signal.SIGCHLD, signal.SIG_IGN)
        try:
            with mock.patch.object(os, "killpg") as killpg:
                got = d.run_precondition(["false"])
        finally:
            signal.signal(signal.SIGCHLD, old)
        self.assertEqual(got, "unevaluable")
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
        reg = Path(self.tmp.name) / "register.json"
        reg.write_text(json.dumps([entry()]))
        with mock.patch.object(d, "RUN_BUDGET", -1), \
                mock.patch.object(subprocess, "run") as run:
            rc = d.main(["--register", str(reg)],
                        env={"GITHUB_REPOSITORY": "o/r",
                             "GITHUB_STEP_SUMMARY": str(self.summary)})
        self.assertEqual(rc, 1)
        run.assert_not_called()
        self.assertIn("time budget is spent", self.summary.read_text())

    def test_hanging_preconditions_stay_within_the_run_budget(self):
        from unittest import mock
        slow = [sys.executable, "-c", "import time; time.sleep(30)"]
        reg = [entry(precondition=slow),
               entry(id="two", rule_id="py/two", note="two: x",
                     precondition=slow)]
        api = FakeApi([alert(1), alert(2, rule="py/two")])
        start = time.monotonic()
        with mock.patch.object(d, "RUN_BUDGET", 1):
            rc, text = self.run_main(reg, api, timeout=4)
        self.assertLess(time.monotonic() - start, 3.5)
        self.assertEqual(rc, 1)
        self.assertEqual(api.patches, [])
        self.assertIn("time budget is spent", text)
        self.assertEqual(text.count("left-open:precondition-unevaluable"), 2)

    def test_precondition_gets_no_token_while_the_script_keeps_it(self):
        # Owner decision, 2026-12-02: the precondition's environment does
        # not carry the job's token; the script's own gh calls still do.
        import os
        import subprocess
        from unittest import mock
        seen = Path(self.tmp.name) / "precondition-env.json"
        pre = [sys.executable, "-c",
               "import json,os,sys; json.dump(dict(os.environ),"
               f" open({str(seen)!r}, 'w'))"]
        reg = Path(self.tmp.name) / "register.json"
        reg.write_text(json.dumps([entry(precondition=pre)]))
        gh_tokens = []
        listing = json.dumps([[alert(1)]])

        def fake_run(args, **kw):
            env = kw.get("env")
            env = os.environ if env is None else env
            gh_tokens.append((env.get("GH_TOKEN"), env.get("GITHUB_TOKEN")))
            path = next(a for a in args if a.startswith("repos/"))
            if "pulls?" in path:
                out = json.dumps([[]])
            elif path.endswith("/alerts/1"):
                out = json.dumps(alert(1))
            else:
                out = listing
            return subprocess.CompletedProcess(args, 0, out, "")
        tokens = {"GH_TOKEN": "t-gh", "GITHUB_TOKEN": "t-github",
                  "GH_ENTERPRISE_TOKEN": "t-e1",
                  "GITHUB_ENTERPRISE_TOKEN": "t-e2"}
        with mock.patch.dict(os.environ, tokens), \
                mock.patch.object(subprocess, "run", side_effect=fake_run):
            rc = d.main(["--register", str(reg)],
                        env={"GITHUB_REPOSITORY": "o/r",
                             "GITHUB_STEP_SUMMARY": str(self.summary)})
        self.assertEqual(rc, 0, self.summary.read_text())
        got = json.loads(seen.read_text())
        for name in tokens:
            self.assertNotIn(name, got)
        self.assertIn("PATH", got)
        # listing, PR listing, re-read and the dismissal all had the token
        self.assertGreaterEqual(len(gh_tokens), 4)
        self.assertTrue(all(t == ("t-gh", "t-github") for t in gh_tokens),
                        gh_tokens)
        self.assertIn("alert #1: dismissed", self.summary.read_text())

    def test_precondition_env_strips_only_the_token(self):
        got = d.precondition_env({"GH_TOKEN": "a", "GITHUB_TOKEN": "b",
                                  "PATH": "/bin", "HOME": "/h"})
        self.assertEqual(got, {"PATH": "/bin", "HOME": "/h"})

    def test_fresh_alert_is_dismissable(self):
        self.assertFalse(d.possibly_reopened(alert(1)))


def _kill_quietly(pid):
    import os
    import signal
    try:
        os.kill(pid, signal.SIGKILL)
    except OSError:
        pass


if __name__ == "__main__":
    unittest.main()

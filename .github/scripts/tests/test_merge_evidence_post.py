"""The merge-evidence poster (specs/147-merge-verdict-check, FR-008, FR-010,
FR-011, SC-003): a passing status only on a passing verdict, never
pending/error, a head that moved is dropped."""
import copy
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
import wc_merge_evidence as wme  # noqa: E402
import wc_merge_evidence_post as post  # noqa: E402

FIXTURES = os.path.join(HERE, "..", "fixtures", "merge-evidence", "post-plan")


def _load(name):
    with open(os.path.join(FIXTURES, name), encoding="utf-8") as fh:
        return json.load(fh)


def _fill(value, head):
    return json.loads(json.dumps(value).replace('"H"', json.dumps(head)))


class Table(unittest.TestCase):
    def test_every_row(self):
        table = _load("table.json")
        for case in table["cases"]:
            calls = []
            entry = {"pr": 7, "head": table["head"], "outcome": case["outcome"], "first_unmet": "round_clean"}
            post.run_post([entry], table["slug"], lambda _pr: table["head"], lambda _sha: case["statuses"],
                          lambda sha, state, text: calls.append((sha, state, text)), log=lambda *_a: None)
            self.assertEqual([c[1] for c in calls], [case["post"]] if case["post"] else [], case["name"])

    def test_passing_status_only_on_the_pass_outcome(self):
        for outcome in ("unmet", "no-verdict"):
            for prior in ({"state": "success"}, {"state": "failure"}, None):
                statuses = [dict(prior, context=wme.STATUS_CONTEXT, creator={"login": "app[bot]"})] if prior else []
                self.assertNotEqual(post.action_for(post.prior_state(statuses, "app"), outcome), "success")

    def test_no_verdict_revokes_a_posted_success(self):
        # Round-3 review: a verdict that stays unreadable never leaves a
        # passing status on the head (FR-010).
        statuses = [{"context": wme.STATUS_CONTEXT, "state": "success", "creator": {"login": "app[bot]"}}]
        self.assertEqual(post.action_for(post.prior_state(statuses, "app"), "no-verdict"), "failure")

    def test_states_are_success_or_failure_only(self):
        self.assertEqual(post.STATES, ("success", "failure"))

    def test_description_fits_and_names_the_first_unmet(self):
        self.assertIn("round_clean", post.describe("failure", "round_clean"))
        self.assertLessEqual(len(post.describe("failure", "x" * 500)), 140)

    def test_a_moved_head_is_dropped(self):
        table = _load("table.json")
        calls = []
        entry = {"pr": 7, "head": table["head"], "outcome": "pass", "first_unmet": None}
        post.run_post([entry], table["slug"], lambda _pr: "b" * 40, lambda _sha: [],
                      lambda *args: calls.append(args), log=lambda *_a: None)
        self.assertEqual(calls, [])

    def test_an_unreadable_head_or_statuses_is_dropped(self):
        calls = []
        entry = {"pr": 7, "head": "a" * 40, "outcome": "pass", "first_unmet": None}
        post.run_post([entry], "app", lambda _pr: None, lambda _sha: [], lambda *a: calls.append(a),
                      log=lambda *_a: None)
        self.assertEqual(calls, [])


HEAD = "a" * 40


def _refuse(*_a):
    raise subprocess.CalledProcessError(1, "gh", stderr="HTTP 403: Resource not accessible by integration\n")


class FailsLoudly(unittest.TestCase):
    """Charlie's ask (2026-12-11): what the poster could not do fails the run."""

    def _one(self, read_head, read_statuses=lambda _sha: [], post_status=lambda *a: None, outcome="pass"):
        entry = {"pr": 7, "head": HEAD, "outcome": outcome, "first_unmet": None}
        return post.run_post([entry], "app", read_head, read_statuses, post_status, log=lambda *_a: None)[0]

    def test_unreadable_head_is_a_problem(self):
        self.assertEqual(self._one(lambda _pr: None)["action"], "problem")

    def test_moved_head_is_skipped_not_a_problem(self):
        self.assertEqual(self._one(lambda _pr: "b" * 40)["action"], "skipped: head moved")

    def test_unreadable_statuses_is_a_problem(self):
        self.assertEqual(self._one(lambda _pr: HEAD, read_statuses=_refuse)["action"], "problem")

    def test_refused_post_is_a_problem_and_the_next_entry_still_posts(self):
        calls = []

        def send(sha, state, text):
            calls.append(sha)
            if len(calls) == 1:
                _refuse()
        entries = [{"pr": 7, "head": HEAD, "outcome": "pass", "first_unmet": None},
                   {"pr": 8, "head": "c" * 40, "outcome": "pass", "first_unmet": None}]
        heads = {7: HEAD, 8: "c" * 40}
        results = post.run_post(entries, "app", heads.get, lambda _sha: [], send, log=lambda *_a: None)
        self.assertEqual([r["action"] for r in results], ["problem", "posted success"])

    def test_no_change_is_recorded(self):
        statuses = [{"context": wme.STATUS_CONTEXT, "state": "success", "creator": {"login": "app[bot]"}}]
        result = self._one(lambda _pr: HEAD, read_statuses=lambda _sha: statuses)
        self.assertEqual((result["prior"], result["action"]), ("success", "no change"))


class Main(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.summary = os.path.join(self.tmp, "summary.md")
        self.report = os.path.join(self.tmp, "post-report.json")
        self.env = {"GH_TOKEN": "t", "GITHUB_STEP_SUMMARY": self.summary, "GITHUB_REPOSITORY": "o/r"}

    def _plan(self, plan):
        path = os.path.join(self.tmp, "post-plan.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(plan, fh)
        return path

    def _run(self, plan, gh, slug="app", env=None, command=()):
        args = list(command) + ["--plan", self._plan(plan), "--app-slug", slug, "--report", self.report]
        with mock.patch.dict(os.environ, env if env is not None else self.env, clear=True), \
                mock.patch("builtins.print"):
            return post.main(args, gh=gh)

    def _gh(self, heads, refuse_post=False):
        calls = []

        def gh(args):
            calls.append(args)
            if "-X" in args:
                if refuse_post:
                    _refuse()
                return "{}"
            if "/statuses" in args[1]:
                return "[]"
            return json.dumps({"head": {"sha": heads.get(int(args[1].rsplit("/", 1)[1]))}})
        return gh, calls

    PLAN = {"schema": 1, "computed_at": "2026-12-11T00:00:00Z", "default_branch": "main",
            "entries": [{"pr": 7, "head": HEAD, "outcome": "pass", "first_unmet": None}]}

    def test_clean_run_exits_0_and_writes_the_report_and_summary(self):
        gh, calls = self._gh({7: HEAD})
        self.assertEqual(self._run(self.PLAN, gh), 0)
        with open(self.report, encoding="utf-8") as fh:
            report = json.load(fh)
        self.assertEqual([r["action"] for r in report["results"]], ["posted success"])
        self.assertEqual(report["problems"], [])
        self.assertTrue(os.path.exists(os.path.join(self.tmp, "post-report.md")))
        with open(self.summary, encoding="utf-8") as fh:
            self.assertIn("| #7 |", fh.read())

    def test_a_refused_post_fails_the_run(self):
        gh, _calls = self._gh({7: HEAD}, refuse_post=True)
        self.assertEqual(self._run(self.PLAN, gh), 1)
        with open(self.summary, encoding="utf-8") as fh:
            self.assertIn("**Failed:**", fh.read())

    def test_a_moved_head_does_not_fail_the_run(self):
        gh, _calls = self._gh({7: "b" * 40})
        self.assertEqual(self._run(self.PLAN, gh), 0)

    def test_a_malformed_plan_fails_the_run(self):
        gh, calls = self._gh({})
        self.assertEqual(self._run({"schema": 2, "entries": []}, gh), 1)

    def test_a_malformed_entry_fails_the_run_after_posting_the_rest(self):
        plan = copy.deepcopy(self.PLAN)
        plan["entries"].append({"pr": 0, "head": HEAD, "outcome": "pass", "first_unmet": None})
        gh, calls = self._gh({7: HEAD})
        self.assertEqual(self._run(plan, gh), 1)
        self.assertTrue(any("-X" in c for c in calls))

    def test_an_empty_slug_refuses_before_any_call(self):
        gh, calls = self._gh({7: HEAD})
        self.assertEqual(self._run(self.PLAN, gh, slug=""), 1)
        self.assertEqual(calls, [])

    def test_an_empty_token_refuses_before_any_call(self):
        gh, calls = self._gh({7: HEAD})
        self.assertEqual(self._run(self.PLAN, gh, env=dict(self.env, GH_TOKEN="")), 1)
        self.assertEqual(calls, [])

    def test_summarize_plan(self):
        gh, calls = self._gh({})
        with mock.patch.dict(os.environ, self.env, clear=True), mock.patch("builtins.print"):
            self.assertEqual(post.main(["summarize-plan", "--plan", self._plan(self.PLAN)], gh=gh), 0)
        with open(self.summary, encoding="utf-8") as fh:
            self.assertIn("1 pass", fh.read())
        self.assertEqual(calls, [])

    def test_a_malformed_entry_does_not_fail_the_verdicts_job(self):
        # Review pass 1: a failed `verdicts` job skips `post` (needs:
        # verdicts), so one bad entry would stop every other PR's status.
        plan = copy.deepcopy(self.PLAN)
        plan["entries"].append({"pr": 0, "head": HEAD, "outcome": "pass", "first_unmet": None})
        with mock.patch.dict(os.environ, self.env, clear=True), mock.patch("builtins.print") as printed:
            self.assertEqual(post.main(["summarize-plan", "--plan", self._plan(plan)], gh=self._gh({})[0]), 0)
        self.assertTrue(any("::error::" in str(c) for c in printed.call_args_list))
        with open(self.summary, encoding="utf-8") as fh:
            self.assertIn("Plan problems", fh.read())

    def test_an_unreadable_plan_is_not_summarized_as_no_open_pr(self):
        path = os.path.join(self.tmp, "post-plan.json")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("{not json")
        with mock.patch.dict(os.environ, self.env, clear=True), mock.patch("builtins.print"):
            post.main(["summarize-plan", "--plan", path], gh=self._gh({})[0])
        with open(self.summary, encoding="utf-8") as fh:
            text = fh.read()
        self.assertNotIn("No open pull request", text)
        self.assertIn("could not be read", text)

    def test_a_refusal_does_not_claim_entries_were_acted_on(self):
        gh, _calls = self._gh({7: HEAD})
        self.assertEqual(self._run(self.PLAN, gh, env=dict(self.env, GH_TOKEN="")), 1)
        with open(self.summary, encoding="utf-8") as fh:
            text = fh.read()
        self.assertNotIn("still acted on", text)
        self.assertIn("nothing was read or posted", text)

    def test_a_malformed_statuses_response_is_a_problem_for_that_entry_only(self):
        plan = copy.deepcopy(self.PLAN)
        plan["entries"].append({"pr": 8, "head": "c" * 40, "outcome": "pass", "first_unmet": None})
        base, calls = self._gh({7: HEAD, 8: "c" * 40})

        def gh(args):
            if "/statuses" in args[1] and HEAD in args[1]:
                calls.append(args)
                return '{"message": "Server Error"}'
            return base(args)
        self.assertEqual(self._run(plan, gh), 1)
        with open(self.report, encoding="utf-8") as fh:
            self.assertEqual([r["action"] for r in json.load(fh)["results"]], ["problem", "posted success"])

    def test_a_posted_row_does_not_read_as_a_crash(self):
        gh, _calls = self._gh({7: HEAD})
        self.assertEqual(self._run(self.PLAN, gh), 0)
        with open(self.report, encoding="utf-8") as fh:
            row = json.load(fh)["results"][0]
        self.assertEqual((row["action"], row["detail"]), ("posted success", ""))
        with open(self.summary, encoding="utf-8") as fh:
            self.assertNotIn(post.STOPPED_HERE, fh.read())

    def test_a_head_that_is_not_a_sha_is_a_problem_not_a_moved_head(self):
        for sha in ("", "B" * 40, "b" * 39):
            with self.subTest(sha=sha):
                def gh(args, sha=sha):
                    return json.dumps({"head": {"sha": sha}})
                self.assertEqual(self._run(self.PLAN, gh), 1)
                with open(self.report, encoding="utf-8") as fh:
                    self.assertEqual([r["action"] for r in json.load(fh)["results"]], ["problem"])

    def test_a_malformed_pull_request_response_is_a_problem(self):
        def gh(args):
            return "[]"
        self.assertEqual(self._run(self.PLAN, gh), 1)
        with open(self.report, encoding="utf-8") as fh:
            self.assertEqual([r["action"] for r in json.load(fh)["results"]], ["problem"])

    def test_an_unexpected_error_still_writes_the_report(self):
        gh, _calls = self._gh({7: HEAD})
        with mock.patch.object(post, "run_post", side_effect=RuntimeError("boom")), \
                mock.patch("traceback.print_exc"):
            self.assertEqual(self._run(self.PLAN, gh), 1)
        with open(self.report, encoding="utf-8") as fh:
            self.assertIn("RuntimeError: boom", " ".join(json.load(fh)["problems"]))
        self.assertTrue(os.path.exists(os.path.join(self.tmp, "post-report.md")))

    def test_an_unexpected_error_keeps_the_rows_already_acted_on(self):
        # Review pass 2: a crash mid-loop reported no rows and "0 posted"
        # while earlier entries had been posted.
        plan = copy.deepcopy(self.PLAN)
        plan["entries"].append({"pr": 8, "head": "c" * 40, "outcome": "pass", "first_unmet": None})
        base, _calls = self._gh({7: HEAD})

        def gh(args):
            if args[1].endswith("/pulls/8"):
                raise RuntimeError("boom")
            return base(args)
        with mock.patch("traceback.print_exc"):
            self.assertEqual(self._run(plan, gh), 1)
        with open(self.report, encoding="utf-8") as fh:
            report = json.load(fh)
        self.assertEqual([(r["pr"], r["action"]) for r in report["results"]],
                         [(7, "posted success"), (8, "problem")])
        self.assertIn("RuntimeError: boom", " ".join(report["problems"]))

    def test_a_summary_that_cannot_be_written_does_not_fail_the_verdicts_job(self):
        # Review pass 2: any exit 1 from summarize-plan skips `post`.
        with mock.patch.dict(os.environ, self.env, clear=True), mock.patch("builtins.print"), \
                mock.patch.object(post, "plan_markdown", side_effect=RuntimeError("boom")):
            self.assertEqual(post.main(["summarize-plan", "--plan", self._plan(self.PLAN)], gh=self._gh({})[0]), 0)

    def test_a_rejected_plan_is_not_summarized_as_no_open_pr(self):
        # Review pass 3: a plan that parses but is not schema 1 read as
        # "0 open pull request(s) ... No open pull request".
        with mock.patch.dict(os.environ, self.env, clear=True), mock.patch("builtins.print"):
            post.main(["summarize-plan", "--plan", self._plan({"schema": 2, "entries": []})], gh=self._gh({})[0])
        with open(self.summary, encoding="utf-8") as fh:
            text = fh.read()
        self.assertNotIn("No open pull request", text)
        self.assertIn("not a schema 1 plan", text)

    def test_a_rejected_plan_does_not_claim_entries_were_acted_on(self):
        # Review pass 3: the post summary said "Every entry that could be
        # read was still acted on" for a plan rejected whole.
        gh, calls = self._gh({7: HEAD})
        self.assertEqual(self._run({"schema": 2, "entries": []}, gh), 1)
        with open(self.summary, encoding="utf-8") as fh:
            text = fh.read()
        self.assertNotIn("still acted on", text)
        self.assertIn("nothing was read or posted", text)
        self.assertEqual(calls, [])

    def test_an_unexpected_error_is_counted_once(self):
        # Review pass 3: the row a crash stopped at and the crash line were
        # both listed, so one fault read "2 problem(s)".
        base, _calls = self._gh({7: HEAD})

        def gh(args):
            if args[1].endswith("/pulls/7"):
                raise RuntimeError("boom")
            return base(args)
        with mock.patch("traceback.print_exc"):
            self.assertEqual(self._run(self.PLAN, gh), 1)
        with open(self.report, encoding="utf-8") as fh:
            report = json.load(fh)
        self.assertEqual(len(report["problems"]), 1, report["problems"])
        self.assertIn("RuntimeError: boom", report["problems"][0])
        self.assertEqual([r["action"] for r in report["results"]], ["problem"])

    def test_a_crash_does_not_claim_every_entry_was_acted_on(self):
        # Review pass 4: after a crash the headline said "Every entry that
        # could be read was still acted on" though later entries never were.
        plan = copy.deepcopy(self.PLAN)
        plan["entries"] += [{"pr": 8, "head": "c" * 40, "outcome": "pass", "first_unmet": None},
                            {"pr": 9, "head": "d" * 40, "outcome": "pass", "first_unmet": None}]
        base, _calls = self._gh({7: HEAD, 9: "d" * 40})

        def gh(args):
            if args[1].endswith("/pulls/8"):
                raise RuntimeError("boom")
            return base(args)
        with mock.patch("traceback.print_exc"):
            self.assertEqual(self._run(plan, gh), 1)
        with open(self.summary, encoding="utf-8") as fh:
            text = fh.read()
        self.assertNotIn("still acted on", text)
        self.assertIn("were not acted on", text)

    def test_the_post_summary_counts_the_plan_entries_not_the_rows(self):
        # Review pass 4: "N plan entries" was the rows acted on, so a
        # refusal read "0 plan entries" for a plan that had some.
        plan = copy.deepcopy(self.PLAN)
        plan["entries"].append({"pr": 0, "head": HEAD, "outcome": "pass", "first_unmet": None})
        gh, _calls = self._gh({7: HEAD})
        self.assertEqual(self._run(plan, gh, env=dict(self.env, GH_TOKEN="")), 1)
        with open(self.summary, encoding="utf-8") as fh:
            self.assertIn("; 2 plan entries, 0 status(es) posted", fh.read())

    def test_an_all_malformed_plan_is_not_summarized_as_no_open_pr(self):
        # Review pass 4: a schema 1 plan whose every entry is malformed read
        # "0 open pull request(s) ... No open pull request".
        plan = dict(self.PLAN, entries=[{"pr": 0, "head": HEAD, "outcome": "pass", "first_unmet": None}])
        with mock.patch.dict(os.environ, self.env, clear=True), mock.patch("builtins.print"):
            self.assertEqual(post.main(["summarize-plan", "--plan", self._plan(plan)], gh=self._gh({})[0]), 0)
        with open(self.summary, encoding="utf-8") as fh:
            text = fh.read()
        self.assertNotIn("No open pull request", text)
        self.assertIn("1 open pull request(s)", text)
        self.assertIn("1 malformed", text)

    def _stopped_early(self, command, env):
        # Review pass 3: a run stopped at the setup check or the token step
        # left no report, so no artifact, though Charlie asked for one on runs.
        plan = self._plan(self.PLAN)
        with mock.patch.dict(os.environ, dict(env, GITHUB_STEP_SUMMARY=self.summary), clear=True), \
                mock.patch("builtins.print"):
            code = post.main([command, "--plan", plan, "--report", self.report])
        with open(self.report, encoding="utf-8") as fh:
            report = json.load(fh)
        with open(os.path.join(self.tmp, "post-report.md"), encoding="utf-8") as fh:
            text = fh.read()
        self.assertTrue(report["refused"])
        self.assertEqual(report["results"], [])
        self.assertEqual(report["plan_computed_at"], self.PLAN["computed_at"])
        self.assertIn("nothing was read or posted", text)
        with open(self.summary, encoding="utf-8") as fh:
            self.assertEqual(fh.read().count("## Merge-evidence status"), 1)
        return code, report, text

    def test_a_failed_setup_check_writes_the_report(self):
        code, report, text = self._stopped_early("check-setup", {"APP_PRIVATE_KEY_SET": "true"})
        self.assertEqual(code, 1)
        self.assertIn("APP_CLIENT_ID", report["problems"][0])
        self.assertIn(post.SETUP_DOC, text)

    def test_a_token_that_was_not_minted_writes_the_report(self):
        code, report, text = self._stopped_early("explain-mint-failure", {})
        self.assertEqual(code, 0)
        self.assertIn("could not be minted", report["problems"][0])
        self.assertIn("GitHub's API failed", text)

    def test_a_passing_setup_check_writes_no_report(self):
        with mock.patch.dict(os.environ, {"APP_CLIENT_ID": "Iv23", "APP_PRIVATE_KEY_SET": "true"}, clear=True), \
                mock.patch("builtins.print"):
            self.assertEqual(post.main(["check-setup", "--plan", self._plan(self.PLAN), "--report", self.report]), 0)
        self.assertFalse(os.path.exists(self.report))

    def test_problem_lines_are_escaped_in_markdown(self):
        report = {"results": [], "problems": ["a | b\nc"], "app_slug": "app"}
        self.assertIn("- a \\| b c", post.report_markdown(report))


class ExplainMintFailure(unittest.TestCase):
    def test_names_a_transient_github_failure_too(self):
        # Review pass 1: the step runs on any token-step failure, an API
        # outage included, so it must not only blame the credential.
        self.assertIn("GitHub's API failed", post.MINT_FAILURE)
        self.assertNotIn("refused the posting App's credential", post.MINT_FAILURE)


class CheckSetup(unittest.TestCase):
    def test_both_set(self):
        self.assertEqual(post.check_setup({"APP_CLIENT_ID": "Iv23", "APP_PRIVATE_KEY_SET": "true"}), [])

    def test_each_missing_setting_is_named(self):
        problems = post.check_setup({"APP_CLIENT_ID": " ", "APP_PRIVATE_KEY_SET": "false"})
        self.assertEqual(len(problems), 2)
        self.assertIn("APP_CLIENT_ID", problems[0])
        self.assertIn("APP_PRIVATE_KEY", problems[1])

    def test_the_command_fails(self):
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.dict(os.environ, {"GITHUB_STEP_SUMMARY": os.path.join(tmp, "s")}, clear=True), \
                mock.patch("builtins.print"):
            self.assertEqual(post.main(["check-setup"]), 1)
            with open(os.path.join(tmp, "s"), encoding="utf-8") as fh:
                self.assertIn("not set up", fh.read())


class Validation(unittest.TestCase):
    def test_every_case(self):
        fixture = _load("validation.json")
        for case in fixture["cases"]:
            plan = _fill(copy.deepcopy(case["plan"]), fixture["head"])
            entries, problems = post.validate_plan(plan)
            self.assertEqual((len(entries), len(problems)), (case["kept"], case["skipped"]), case["name"])


if __name__ == "__main__":
    unittest.main()

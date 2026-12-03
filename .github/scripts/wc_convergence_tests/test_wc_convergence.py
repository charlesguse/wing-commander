"""Unit tests for wc_convergence (spec 116). Run: python3 -I -m unittest discover -s .github/scripts/wc_convergence_tests"""
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import wc_convergence as wc  # noqa: E402


def rnd(n, count, attributable=None, self_inflicted=0, churn=0, growth=0.0,
        recurrences=(), unattributable=0):
    return {"round": n, "count": count,
            "attributable": count - unattributable if attributable is None else attributable,
            "self_inflicted": self_inflicted, "unattributable": unattributable,
            "churn": churn, "growth": growth, "recurrences": list(recurrences)}


def fixture(name):
    with open(os.path.join(HERE, "fixtures", name), encoding="utf-8") as fh:
        return json.load(fh)


class DecideRules(unittest.TestCase):
    def test_empty_before_round_three(self):
        d = wc.decide([rnd(1, 4), rnd(2, 4, self_inflicted=4, churn=3, growth=2.0)])
        self.assertEqual(d["tripped"], [])
        self.assertFalse(d["stop"])
        self.assertEqual(len(d["signals"]), 2)

    def test_round_one_signals_zero(self):
        s = wc.decide([rnd(1, 3, self_inflicted=3, churn=5, growth=9.0)])["signals"][0]
        self.assertEqual((s["self_inflicted_share"], s["churn"], s["growth"]), (0.0, 0, 0.0))

    def test_count_not_falling(self):
        d = wc.decide([rnd(1, 3), rnd(2, 2), rnd(3, 2)])
        self.assertEqual(d["tripped"], ["count-not-falling"])
        self.assertEqual(d["reason"], "not-converging")

    def test_falling_count_clean(self):
        self.assertFalse(wc.decide([rnd(1, 4), rnd(2, 3), rnd(3, 2)])["stop"])

    def test_self_inflicted_half(self):
        d = wc.decide([rnd(1, 4), rnd(2, 3), rnd(3, 2, self_inflicted=1)])
        self.assertEqual(d["tripped"], ["self-inflicted"])

    def test_self_inflicted_below_half(self):
        d = wc.decide([rnd(1, 5), rnd(2, 4), rnd(3, 3, self_inflicted=1)])
        self.assertFalse(d["stop"])

    def test_unattributable_excluded_from_share(self):
        # 1 attributable, 0 self-inflicted, 2 unattributable: share 0, not tripped.
        d = wc.decide([rnd(1, 5), rnd(2, 4), rnd(3, 3, attributable=1, unattributable=2)])
        self.assertEqual(d["signals"][-1]["self_inflicted_share"], 0.0)
        self.assertFalse(d["stop"])
        self.assertEqual(d["signals"][-1]["unattributable"], 2)

    def test_no_attributable_share_is_none(self):
        d = wc.decide([rnd(1, 5), rnd(2, 4), rnd(3, 3, attributable=0, unattributable=3)])
        self.assertIsNone(d["signals"][-1]["self_inflicted_share"])
        self.assertFalse(d["stop"])

    def test_recurrence(self):
        d = wc.decide([rnd(1, 3), rnd(2, 2), rnd(3, 1, recurrences=["fp"])])
        self.assertEqual(d["tripped"], ["recurrence"])

    def test_churn_streak_needs_two_rounds(self):
        self.assertEqual(wc.decide([rnd(1, 4), rnd(2, 3, churn=1), rnd(3, 2, churn=2)])["tripped"],
                         ["churn-streak"])
        self.assertFalse(wc.decide([rnd(1, 4), rnd(2, 3), rnd(3, 2, churn=2)])["stop"])

    def test_churn_streak_needs_adjacent_rounds(self):
        # Round 4 left no record: rounds 3 and 5 are not two in a row.
        self.assertFalse(wc.decide([rnd(1, 9), rnd(2, 8), rnd(3, 7, churn=1),
                                    rnd(5, 2, churn=2)])["stop"])

    def test_growth_over_half(self):
        self.assertEqual(wc.decide([rnd(1, 4), rnd(2, 3), rnd(3, 2, growth=0.51)])["tripped"],
                         ["growth"])
        self.assertFalse(wc.decide([rnd(1, 4), rnd(2, 3), rnd(3, 2, growth=0.5)])["stop"])

    def test_flat_count_with_fewer_important_findings_is_falling(self):
        # bl-f52fe462: 8 -> 5 -> 5 on #998 tripped although the findings
        # were shrinking. A count that did not fall, with fewer important
        # findings than the round before, is still converging.
        def sev(r, important):
            return dict(r, important=important)
        self.assertFalse(wc.decide([sev(rnd(1, 8), 4), sev(rnd(2, 5), 2), sev(rnd(3, 5), 0)])["stop"])
        self.assertFalse(wc.decide([sev(rnd(1, 8), 4), sev(rnd(2, 5), 2), sev(rnd(3, 6), 1)])["stop"])
        # As many important findings, or more: the count alone decides.
        self.assertEqual(wc.decide([sev(rnd(1, 8), 4), sev(rnd(2, 5), 2),
                                    sev(rnd(3, 5), 2)])["tripped"], ["count-not-falling"])
        self.assertEqual(wc.decide([sev(rnd(1, 8), 4), sev(rnd(2, 5), 0),
                                    sev(rnd(3, 5), 1)])["tripped"], ["count-not-falling"])
        # A round that does not say how many were important compares on
        # the count alone, as before rounds carried it.
        self.assertEqual(wc.decide([rnd(1, 8), sev(rnd(2, 5), None), sev(rnd(3, 5), 0)])["tripped"],
                         ["count-not-falling"])
        self.assertEqual(wc.decide([rnd(1, 8), sev(rnd(2, 5), 2), rnd(3, 5)])["tripped"],
                         ["count-not-falling"])

    def test_a_count_after_a_capped_round_is_not_read_as_not_falling(self):
        # bl-54f473fc (b): a round whose reviewer hit its findings cap has
        # a floor, not a count, so the next round cannot be compared to it.
        self.assertFalse(wc.decide([rnd(1, 8), dict(rnd(2, 8), capped=True),
                                    dict(rnd(3, 8), capped=True)])["stop"])
        self.assertFalse(wc.decide([rnd(1, 8), dict(rnd(2, 8), capped=True), rnd(3, 6)])["stop"])
        # A count that rose to the cap did not fall: its true count is at
        # least the cap, above the round before.
        self.assertEqual(wc.decide([rnd(1, 9), rnd(2, 5), dict(rnd(3, 8), capped=True)])["tripped"],
                         ["count-not-falling"])

    def test_zero_findings_round_converged(self):
        self.assertFalse(wc.decide([rnd(1, 3), rnd(2, 1), rnd(3, 0)])["stop"])

    def test_handoff_marker_and_table(self):
        d = wc.decide([rnd(1, 3), rnd(2, 3), rnd(3, 3, unattributable=1)])
        d["open_findings"] = [{"file": "a.py", "line": 2, "fingerprint": "fp"}]
        text = wc.render_handoff(d)
        self.assertIn("<!-- wing-commander-not-converging: round=3 -->", text)
        self.assertIn("count-not-falling", text)
        self.assertIn("Unattributable findings: 1", text)
        self.assertIn("``` a.py:2 ```", text)

    def test_handoff_path_cannot_close_its_code_span(self):
        # The path is the reviewer's: a backtick in it would close a
        # one-backtick span and render the rest (a mention, a link) as live
        # Markdown under the App's identity; a blank line would end the item.
        d = wc.decide([rnd(1, 3), rnd(2, 3), rnd(3, 3)])
        d["open_findings"] = [{"file": "a`@owner [x](https://e)`\n\n@owner", "line": 2,
                               "fingerprint": "fp"}]
        line = next(l for l in wc.render_handoff(d).splitlines() if "@owner" in l)
        self.assertEqual(line, "- ``` a`@owner [x](https://e)` @owner:2 ``` fp")


class RuleFixtures(unittest.TestCase):
    """One checked-in history per FR-006 rule and acceptance scenario
    (fixtures/rules/), each with the decision it must produce."""

    def test_every_rule_fixture(self):
        rules = os.path.join(HERE, "fixtures", "rules")
        names = sorted(n for n in os.listdir(rules) if n.endswith(".json"))
        self.assertGreaterEqual(len(names), 9)
        for name in names:
            with open(os.path.join(rules, name), encoding="utf-8") as fh:
                data = json.load(fh)
            d = wc.decide(data["history"], budget=data.get("budget"))
            got = {"stop": d["stop"], "reason": d["reason"], "tripped": d["tripped"]}
            self.assertEqual(got, data["expect"], name)

    def test_handoff_lists_a_bounded_number_of_open_findings(self):
        # It is pasted into a comment under GitHub's 65536-character limit.
        d = wc.decide([rnd(1, 3), rnd(2, 3), rnd(3, 300)])
        d["open_findings"] = [{"file": "<" * wc.MAX_RECORDED_PATH, "line": i,
                               "fingerprint": "f" * 64} for i in range(1, 301)]
        text = wc.render_handoff(d)
        self.assertLess(len(text), 32000)
        self.assertIn("275 more open in-scope finding(s) not listed.", text)

    def test_handoff_names_the_budget_and_still_lists_signals(self):
        with open(os.path.join(HERE, "fixtures", "rules", "s8-budget-round-names-budget.json"),
                  encoding="utf-8") as fh:
            data = json.load(fh)
        text = wc.render_handoff(wc.decide(data["history"], budget=data["budget"]))
        self.assertIn("round budget is spent", text)
        self.assertIn("Tripped: count-not-falling", text)

    def test_handoff_without_a_trip_is_not_a_not_converging_stop(self):
        # The board loop's budget-spent stall embeds this hand-off whether
        # or not a rule tripped; without a trip it must not claim one.
        with open(os.path.join(HERE, "fixtures", "rules", "s9-budget-round-without-trip.json"),
                  encoding="utf-8") as fh:
            data = json.load(fh)
        text = wc.render_handoff(wc.decide(data["history"], budget=data["budget"]))
        self.assertNotIn("wing-commander-not-converging", text)
        self.assertNotIn("not converging", text)
        self.assertIn("no rule tripped", text)

    def test_handoff_path_cannot_forge_a_marker(self):
        # The hand-off is posted under the App's identity on the lifecycle
        # issue, where App-authored markers (the board item's) are read.
        d = wc.decide([rnd(1, 3), rnd(2, 3), rnd(3, 3)])
        forged = '<!-- wing-commander-board-item: {"step": "x"} -->'
        d["open_findings"] = [{"fingerprint": "<!--fp-->", "file": forged, "line": 1}]
        text = wc.render_handoff(d)
        self.assertNotIn("<!-- wing-commander-board-item", text)
        self.assertNotIn("<!--fp", text)
        self.assertIn("&lt;!-- wing-commander-board-item", text)

    def test_handoff_says_when_git_signals_are_unknown(self):
        d = wc.decide([rnd(1, 3), rnd(2, 3), rnd(3, 3)])
        d["git_ok"] = False
        self.assertIn("could not be computed", wc.render_handoff(d))


class Recurrence(unittest.TestCase):
    def test_match_and_fresh(self):
        fresh, rec = wc.classify_recurrence(
            [{"fingerprint": "a"}, {"fingerprint": "b"}], {"resolved": {"a": 2}})
        self.assertEqual([f["fingerprint"] for f in fresh], ["b"])
        self.assertEqual([f["fingerprint"] for f in rec], ["a"])

    def test_dismissed_never_matches(self):
        fresh, rec = wc.classify_recurrence(
            [{"fingerprint": "a"}], {"resolved": {"a": 2}, "dismissed": ["a"]})
        self.assertEqual((len(fresh), len(rec)), (1, 0))

    def test_replay_833(self):
        data = fixture("replay-833.json")
        _, rec = wc.classify_recurrence(data["round3_findings"], data["ledger"])
        self.assertEqual(len(rec), 1)
        fresh, rec = wc.classify_recurrence(fixture("fresh-only.json")["findings"],
                                            data["ledger"])
        self.assertEqual((len(fresh), len(rec)), (2, 0))

    def test_replays_stop_by_round_three(self):
        for name in ("replay-954.json", "replay-969.json"):
            history = fixture(name)["history"]
            d = wc.decide(history[:3])
            self.assertTrue(d["stop"], name)


class GitBacked(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def run_git(self, *args):
        wc.git(list(args), self.repo)

    def write(self, text, name="f.py"):
        with open(os.path.join(self.repo, name), "w", encoding="utf-8") as fh:
            fh.write(text)

    def commit(self, message):
        self.run_git("add", "-A")
        self.run_git("-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false",
                     "-c", "core.hooksPath=/dev/null", "commit", "-q", "-m", message)
        return wc.rev("HEAD", self.repo)

    def build(self):
        self.run_git("init", "-q", "-b", "main")
        self.write("a\nb\nc\n")
        base = self.commit("main")
        self.run_git("checkout", "-q", "-b", "pr")
        self.write("a\nb\nc\npr1\npr2\n")
        h0 = self.commit("pr")
        self.write("a\nb\nc\npr1-fixed\npr2\nfix1\n")
        h1 = self.commit("pass 1")
        self.write("a\nb\nc\npr1-fixed\npr2\nfix1-refixed\nfix2\n")
        h2 = self.commit("pass 2")
        return base, h0, h1, h2

    def test_validate_line(self):
        _, h0, _, _ = self.build()
        self.assertTrue(wc.validate_line("f.py", 5, h0, self.repo))
        self.assertFalse(wc.validate_line("f.py", 6, h0, self.repo))
        self.assertFalse(wc.validate_line("f.py", 0, h0, self.repo))
        self.assertFalse(wc.validate_line("f.py", None, h0, self.repo))
        self.assertFalse(wc.validate_line("f.py", True, h0, self.repo))
        self.assertFalse(wc.validate_line("nope.py", 1, h0, self.repo))

    def test_bytes_that_are_not_utf8_or_split_oddly_keep_lines_on_their_commits(self):
        # A Latin-1 file must not crash evaluate, and a form feed (or \x1c,
        # U+2028) inside a line must not shift later lines onto another
        # commit: git output is split on \n alone.
        def latin1(data):
            with open(os.path.join(self.repo, "l.txt"), "wb") as fh:
                fh.write(data)
        self.run_git("init", "-q", "-b", "main")
        self.write("a\n\x0c\x1c\u2028b\nc\n")
        base = self.commit("main")
        self.run_git("checkout", "-q", "-b", "pr")
        latin1(b"caf\xe9\n")
        h0 = self.commit("pr")
        latin1(b"caf\xe9\nfix\xe9\n")
        self.write("a\n\x0c\x1c\u2028b\nc\nfix1\n")
        h1 = self.commit("pass 1")
        latin1(b"caf\xe9\nfix\xe9 bis\n")
        h2 = self.commit("pass 2")
        self.assertTrue(wc.validate_line("l.txt", 2, h1, self.repo))
        self.assertFalse(wc.validate_line("f.py", 5, h1, self.repo))
        self.assertEqual(len(wc.blame_file(h1, "f.py", self.repo)), 4)
        self.assertEqual(wc.blame_file(h1, "f.py", self.repo)[3], h1)
        # The root commit blames as a boundary: ^ and 39 characters.
        self.assertEqual([c[:39] for c in wc.blame_commits(h1, "f.py", 2, 3, self.repo)],
                         [base[:39], base[:39], h1[:39]])
        self.assertEqual(wc.removed_ranges(h1, h2, self.repo), [("l.txt", 2, 1)])
        history = wc.compute_history(base, [
            {"round": 1, "head_sha": h0, "findings": []},
            {"round": 2, "head_sha": h1, "findings": [
                {"fingerprint": "x", "file": "f.py", "line": 4},
                {"fingerprint": "y", "file": "l.txt", "line": 2}]},
            {"round": 3, "head_sha": h2, "findings": []}], None, self.repo)
        self.assertEqual((history[1]["attributable"], history[1]["self_inflicted"]), (2, 2))
        self.assertEqual(history[2]["churn"], 1)

    def test_measure_matches_skill_self_test(self):
        # Line 4 (pr1-fixed) is the PR's pr1 rewritten by pass 1: it goes
        # to the PR, the line's origin; line 6 (fix1) pass 1 added.
        base, h0, h1, h2 = self.build()
        report = wc.measure(base, [h0, h1, h2], ["f.py:4", "f.py:6", "f.py:5", "f.py:2"],
                            self.repo, [2, 1])
        self.assertEqual([f["origin"] for f in report["findings"]],
                         ["pr", "pass1", "pr", "main"])
        self.assertEqual(report["self_inflicted"], {"count": 1, "of": 4})
        self.assertEqual([c["total"] for c in report["churn"]], [0, 1])
        self.assertEqual([g["lines"] for g in report["growth"]], [2, 3, 4])
        self.assertEqual(report["warnings"], [])

    def test_measure_leaves_a_missing_line_out_of_the_share(self):
        # FR-005/SC-003: the skill's share has compute_history's
        # denominator -- a line not at the reviewed head is unattributable.
        base, h0, h1, h2 = self.build()
        report = wc.measure(base, [h0, h1, h2], ["f.py:4", "f.py:6", "f.py:5", "f.py:2",
                                                 "f.py:99", "gone.py:1"], self.repo, [2, 1])
        self.assertEqual(report["self_inflicted"], {"count": 1, "of": 4})
        self.assertEqual(report["unattributable"], 2)

    def rewrite_998(self):
        """#998's shape: the PR as submitted carries a defect on one line
        (R computed and never used); pass 1 rewrites that line for another
        finding (gh repo view -> git remote), leaving the defect, and adds
        a line of its own; pass 2 rewrites pass 1's added line."""
        self.run_git("init", "-q", "-b", "main")
        self.write("a\nb\n")
        base = self.commit("main")
        self.run_git("checkout", "-q", "-b", "pr")
        self.write("a\nb\nR=$(gh repo view --json nameWithOwner -q .nameWithOwner)\n"
                   "gh run list\n")
        h0 = self.commit("the PR as submitted")
        self.write("a\nb\nR=$(git remote get-url origin | sed -E 's#.*github.com[:/]##')\n"
                   "gh run list\nfor i in 1 2 3; do gh run list && break; done\n")
        h1 = self.commit("pass 1 rewrites the R= line and adds a retry")
        self.write("a\nb\nR=$(git remote get-url origin | sed -E 's#.*github.com[:/]##')\n"
                   "gh run list\nfor i in 1 2 3 4 5 6; do gh run list -R \"$R\" && break; done\n")
        h2 = self.commit("pass 2 rewrites pass 1's retry")
        return base, h0, h1, h2

    def test_a_pass_that_rewrote_a_line_carrying_an_older_defect_is_not_its_cause(self):
        # The R= line pass 1 rewrote (3) is the PR's; the retry pass 1 added
        # (5) is pass 1's, and stays pass 1's after pass 2 rewrites it.
        base, h0, h1, h2 = self.rewrite_998()
        h3 = self.commit_text("a\nb\nR=$(git remote get-url origin)\ngh run list\n"
                              "for i in 1 2 3 4 5 6; do gh run list -R \"$R\" && break; done\n",
                              "pass 3")
        report = wc.measure(base, [h0, h1, h2, h3], ["f.py:3", "f.py:5", "f.py:4"], self.repo)
        self.assertEqual([f["origin"] for f in report["findings"]], ["pr", "pass1", "pr"])
        self.assertEqual(report["self_inflicted"], {"count": 1, "of": 3})
        history = wc.compute_history(base, [
            {"round": 1, "head_sha": h0, "findings": []},
            {"round": 2, "head_sha": h1, "findings": []},
            {"round": 3, "head_sha": h2, "findings": [
                {"fingerprint": "unused-R", "file": "f.py", "line": 3},
                {"fingerprint": "retry", "file": "f.py", "line": 5},
                {"fingerprint": "list", "file": "f.py", "line": 4}]}], None, self.repo)
        self.assertEqual((history[2]["attributable"], history[2]["self_inflicted"]), (3, 1))
        # Churn still reads who last wrote a rewritten line: pass 2
        # rewrote pass 1's retry.
        self.assertEqual(history[2]["churn"], 1)

    def test_a_rewrite_pairs_lines_in_order_and_the_rest_are_added(self):
        self.run_git("init", "-q", "-b", "main")
        self.write("a\nold\nz\n")
        self.commit("main")
        self.write("a\nnew1\nnew2\nnew3\nz\nend\n")
        h = self.commit("rewrite one line into three, add one at the end")
        self.assertEqual([wc.rewritten_from(h, "f.py", n, self.repo) for n in range(1, 7)],
                         [None, 2, None, None, None, None])

    def commit_text(self, text, message):
        self.write(text)
        return self.commit(message)

    def test_main_merge_is_not_loop_written(self):
        base, h0, _, _ = self.build()
        self.run_git("checkout", "-q", "-b", "newer", base)
        self.write("m1\n", "m.py")
        newer = self.commit("main moves")
        self.run_git("checkout", "-q", "-b", "merged", h0)
        self.run_git("-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false",
                     "merge", "-q", "--no-edit", newer)
        merged = wc.rev("HEAD", self.repo)
        history = wc.compute_history(newer, [
            {"round": 1, "head_sha": h0, "findings": []},
            {"round": 2, "head_sha": merged,
             "findings": [{"fingerprint": "x", "file": "m.py", "line": 1}]}], None, self.repo)
        self.assertEqual(history[1]["self_inflicted"], 0)
        self.assertEqual(history[1]["attributable"], 1)

    def test_compute_history_unattributable_and_recurrence(self):
        base, h0, h1, h2 = self.build()
        rounds = [
            {"round": 1, "head_sha": h0, "findings": [{"fingerprint": "a", "file": "f.py", "line": 4}]},
            {"round": 2, "head_sha": h1, "findings": [
                {"fingerprint": "b", "file": "f.py", "line": 6},
                {"fingerprint": "c", "file": "f.py", "line": 99},
                {"fingerprint": "d", "file": "f.py"}]},
            {"round": 3, "head_sha": h2, "findings": [{"fingerprint": "a", "file": "f.py", "line": 6}]},
        ]
        history = wc.compute_history(base, rounds, {"resolved": {"a": 1}}, self.repo)
        self.assertEqual(history[0]["recurrences"], [])
        self.assertEqual((history[1]["attributable"], history[1]["unattributable"]), (1, 2))
        self.assertEqual(history[1]["self_inflicted"], 1)
        self.assertEqual(history[2]["recurrences"], ["a"])
        self.assertEqual(history[1]["churn"], 0)
        self.assertEqual(history[2]["churn"], 1)
        self.assertTrue(wc.decide(history)["stop"])


class SyncCommit(GitBacked):
    """Merge sync (spec 118): a sync commit between two review rounds."""

    GIT = ["-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]

    def merge(self, ref, message="sync: merge main into pr"):
        self.run_git(*self.GIT, "merge", "-q", "--no-ff", "-m", message, ref)
        return wc.rev("HEAD", self.repo)

    def test_a_human_merge_of_another_branch_is_not_main_side(self):
        old, _new, h0, _h1, _h2 = self.sync_repo()
        self.run_git("checkout", "-q", "-b", "other", old)
        self.write("o\n", "o.py")
        other = self.commit("other work")
        self.run_git("checkout", "-q", "pr")
        self.merge(other, "Merge branch other into pr")
        origins = wc.Origins(old, [h0, wc.rev("HEAD", self.repo)], self.repo)
        self.assertNotEqual(origins.of(other), "main")

    def test_a_merge_of_another_remote_tracking_branch_is_not_main_side(self):
        old, _new, h0, _h1, _h2 = self.sync_repo()
        self.run_git("checkout", "-q", "-b", "other", old)
        self.write("o\n", "o.py")
        other = self.commit("other work")
        self.run_git("checkout", "-q", "pr")
        self.merge(other, "Merge remote-tracking branch 'origin/feature-x' into pr")
        origins = wc.Origins("origin/main", [h0, wc.rev("HEAD", self.repo)], self.repo)
        self.run_git("update-ref", "refs/remotes/origin/main", old)
        self.assertNotEqual(origins.of(other), "main")

    def test_a_forged_sync_subject_on_another_branch_is_not_main_side(self):
        # The subject is not evidence: only ancestry against the base is.
        old, _new, h0, _h1, _h2 = self.sync_repo()
        self.run_git("checkout", "-q", "-b", "other", old)
        self.write("o\n", "o.py")
        other = self.commit("other work")
        self.run_git("checkout", "-q", "pr")
        h = self.merge(other, "sync: merge feature into pr")
        origins = wc.Origins("main", [h0, h], self.repo)
        self.assertNotEqual(origins.of(other), "main")

    def test_a_sync_is_recognised_whatever_the_base_spelling_or_subject(self):
        # `git merge --continue` after a conflict writes git's own subject,
        # which quotes whatever ref the merge named.
        _old, new, h0, _h1, _h2 = self.sync_repo()
        self.run_git("reset", "-q", "--hard", h0)
        h1 = self.merge(new, "Merge remote-tracking branch 'upstream/trunk' into spec/118-x")
        self.run_git("update-ref", "refs/remotes/origin/main", new)
        for base in ("origin/main", "main", "refs/remotes/origin/main", new):
            origins = wc.Origins(wc.rev(base, self.repo), [h0, h1], self.repo)
            self.assertEqual(origins.of(new), "main", base)

    def test_a_stale_base_recognises_no_later_sync_and_warns(self):
        old, new, h0, h1, h2 = self.sync_repo()
        self.assertNotEqual(wc.Origins(old, [h0, h1], self.repo).of(new), "main")
        report = wc.measure(old, [h0, h1, h2], [], self.repo)
        self.assertTrue([w for w in report["warnings"] if "merged commits" in w])

    def test_default_merge_subject_matches_when_callers_resolve_the_base(self):
        # measure() and compute_history() resolve --base to a SHA.
        _old, new, h0, _h1, _h2 = self.sync_repo()
        self.run_git("reset", "-q", "--hard", h0)
        h1 = self.merge(new, "Merge remote-tracking branch 'origin/main' into spec/118-x")
        self.write("a\nb\nc\npr1\npr2\nfix\n")
        h2 = self.commit("pass 2")
        self.run_git("update-ref", "refs/remotes/origin/main", new)
        history = wc.compute_history("origin/main", [
            {"round": 1, "head_sha": h0, "findings": []},
            {"round": 2, "head_sha": h1,
             "findings": [{"fingerprint": "x", "file": "m.py", "line": 1}]},
            {"round": 3, "head_sha": h2, "findings": []}], None, self.repo)
        self.assertTrue(history[1]["git_ok"])
        self.assertEqual((history[1]["attributable"], history[1]["self_inflicted"]), (1, 0))
        report = wc.measure("origin/main", [h0, h1, h2], ["m.py:1"], self.repo)
        self.assertEqual(report["findings"][0]["origin"], "main")

    def test_measure_does_not_warn_about_a_sync_commits_main_side(self):
        _old, new, h0, h1, h2 = self.sync_repo()
        report = wc.measure(new, [h0, h1, h2], [], self.repo)
        self.assertEqual([w for w in report["warnings"] if "merged commits" in w], [])

    def test_a_sync_commits_main_side_is_labelled_by_ancestry_alone(self):
        # A sync's second parent is an ancestor of the base, so its whole
        # main side already is: no walk of the head's merges is needed, and
        # a second label source would be dead logic (#889).
        old, new, h0, h1, h2 = self.sync_repo()
        seen = []
        real = wc.git

        def spy(args, cwd=None, check=True, input=None):
            seen.append(list(args))
            return real(args, cwd, check=check, input=input)
        for base in (old, new):
            origins = wc.Origins(base, [h0, h1, h2], self.repo)
            wc.git = spy
            try:
                labels = {c: origins.of(c) for c in (old, new, h0, h1, h2)}
            finally:
                wc.git = real
            for c, label in labels.items():
                self.assertEqual(label == "main", origins._is_ancestor(c, base), (base, c, label))
        self.assertEqual([a for a in seen if a[:1] != ["merge-base"]], [], seen)

    def test_unreachable_head_does_not_raise(self):
        old, new, h0, _h1, _h2 = self.sync_repo()
        origins = wc.Origins(old, [h0, "0" * 40], self.repo)
        origins.of(new)

    def test_main_side_excludes_history_the_branch_already_had(self):
        old, new, h0, h1, _h2 = self.sync_repo()
        origins = wc.Origins(new, [h0, h1], self.repo)
        self.assertEqual(origins.of(new), "main")
        self.assertEqual(origins.of(h0), "pr")

    def sync_repo(self, conflict=False):
        """base <- pr (h0) ; main moves ; sync commit (h1) ; pr fix (h2).
        Returns the OLD base, main's new tip and the three heads."""
        self.run_git("init", "-q", "-b", "main")
        self.write("a\nb\nc\n")
        old = self.commit("main")
        self.run_git("checkout", "-q", "-b", "pr")
        self.write("a\nb\nc\npr1\npr2\n")
        h0 = self.commit("pr")
        self.run_git("checkout", "-q", "main")
        self.write("m1\nm2\n", "m.py")
        if conflict:
            self.write("a\nMAIN\nc\n")
        new = self.commit("main moves")
        self.run_git("checkout", "-q", "pr")
        if conflict:
            self.write("a\nPR\nc\npr1\npr2\n")
            h0 = self.commit("pr edits b")
        if conflict:
            wc.git(self.GIT + ["merge", "--no-commit", "--no-ff", new], self.repo, check=False)
            self.write("a\nRESOLVED\nc\npr1\npr2\n")
            self.run_git("add", "-A")
            self.run_git(*self.GIT, "commit", "-q", "-m", "sync: merge main into pr")
            h1 = wc.rev("HEAD", self.repo)
        else:
            h1 = self.merge(new)
        self.write("a\nb\nc\npr1\npr2\nfix\n" if not conflict else "a\nRESOLVED\nc\npr1\npr2\nfix\n")
        h2 = self.commit("pass 2")
        return old, new, h0, h1, h2

    def test_main_side_of_a_sync_commit_is_attributed_to_main_not_the_pass(self):
        _old, new, h0, h1, h2 = self.sync_repo()
        # main's m.py arrived through the sync commit's second parent and
        # is the default branch's.
        history = wc.compute_history(new, [
            {"round": 1, "head_sha": h0, "findings": []},
            {"round": 2, "head_sha": h1,
             "findings": [{"fingerprint": "x", "file": "m.py", "line": 1}]},
            {"round": 3, "head_sha": h2, "findings": []}], None, self.repo)
        self.assertTrue(history[1]["git_ok"])
        self.assertEqual((history[1]["attributable"], history[1]["self_inflicted"]), (1, 0))

    def test_share_and_churn_are_values_across_a_sync_commit(self):
        _old, new, h0, h1, h2 = self.sync_repo()
        history = wc.compute_history(new, [
            {"round": 1, "head_sha": h0, "findings": []},
            {"round": 2, "head_sha": h1,
             "findings": [{"fingerprint": "x", "file": "f.py", "line": 4}]},
            {"round": 3, "head_sha": h2,
             "findings": [{"fingerprint": "y", "file": "f.py", "line": 6}]}], None, self.repo)
        signals = wc.decide(history)["signals"]
        self.assertTrue(all(h["git_ok"] for h in history))
        self.assertEqual([s["self_inflicted_share"] for s in signals], [0.0, 0.0, 1.0])
        self.assertEqual([s["churn"] for s in signals], [0, 0, 0])
        self.assertNotIn("n/a", wc.render_handoff(wc.decide(history)))

    def test_conflict_resolution_is_lifecycle_work_and_main_lines_are_not(self):
        old, new, h0, h1, _h2 = self.sync_repo(conflict=True)
        origins = wc.Origins(new, [h0, h1], self.repo)
        blame = wc.blame_file(h1, "f.py", self.repo)
        self.assertEqual(origins.of(blame[1]), "pass1")   # the resolution line
        self.assertEqual(origins.of(wc.blame_file(h1, "m.py", self.repo)[0]), "main")
        # Against the fresh main tip the merge base advances to it, so main's
        # own changes drop out of the size and only the PR's lines remain.
        self.assertEqual(wc.diff_size(new, h1, self.repo)["files"], 1)
        self.assertEqual(wc.diff_size(old, h1, self.repo)["files"], 2)

    def test_rebase_cells_say_why_they_are_n_a(self):
        decision = {"stop": False, "git_ok": False, "tripped": [], "growth_recorded": True,
                    "signals": [
                        {"round": 1, "count": 3, "self_inflicted_share": 0.0, "unattributable": 0,
                         "churn": 0, "growth": 0.0, "recurrences": []},
                        {"round": 2, "count": 2, "self_inflicted_share": None, "unattributable": 2,
                         "churn": None, "growth": 0.5, "recurrences": []}]}
        text = wc.render_handoff(decision)
        self.assertIn("(usually a rebase or force-push rewrote history; merge sync avoids it)", text)
        self.assertNotIn("force-pushed", text)
        row = next(l for l in text.splitlines() if l.startswith("| 2 |"))
        self.assertEqual(row.count("n/a — usually a rebase or force-push rewrote history; merge sync avoids it"), 2)
        self.assertIn("+50%", row)

    def test_fold_range_resolves_across_a_sync_commit(self):
        # finalize lists fold commits as `git log --grep '^fold(' range_start..tip`.
        self.run_git("init", "-q", "-b", "main")
        self.write("a\n")
        self.commit("main")
        self.run_git("checkout", "-q", "-b", "pr")
        self.write("a\nx\n")
        start = self.commit("fold(leg-0): first")
        self.run_git("checkout", "-q", "main")
        self.write("m\n", "m.py")
        newer = self.commit("main moves")
        self.run_git("checkout", "-q", "pr")
        self.merge(newer)
        self.write("a\nx\ny\n")
        self.commit("fold(leg-1): second")
        tip = wc.rev("HEAD", self.repo)
        subjects = wc.git(["log", "--grep", "^fold(", "--format=%s", start + ".." + tip],
                          self.repo).stdout.split("\n")
        self.assertEqual([s for s in subjects if s], ["fold(leg-1): second"])
        self.assertEqual(len(wc.git(["rev-list", "--merges", start + ".." + tip],
                                    self.repo).stdout.split()), 1)


class RoundRecords(unittest.TestCase):
    BOT = "wing-commander-bot[bot]"

    def review(self, body, stamp, login=None, kind="Bot"):
        return {"body": body, "submitted_at": stamp,
                "user": {"login": login or self.BOT, "type": kind}}

    def finding(self, title, path, line=None, in_scope=True):
        f = {"title": title, "what": "w", "evidence": {"file_paths": [path]},
             "in_scope": in_scope,
             "fingerprint_basis": {"file_path": path, "gate_or_artifact": "g"}}
        if line is not None:
            f["line"] = line
        return f

    def test_the_record_carries_important_findings_and_the_cap(self):
        findings = [dict(self.finding("a", "x.py", 3), severity="important"),
                    dict(self.finding("b", "y.py"), severity="nit", security=True),
                    dict(self.finding("c", "z.py", 1), severity="nit"),
                    dict(self.finding("d", "w.py", 1, in_scope=False), severity="important")]
        entries = wc.round_findings(findings, "42")
        self.assertEqual([e["important"] for e in entries], [True, True, False])
        for capped in (True, False):
            rec = wc.read_round_records([self.review(
                wc.round_record_marker(2, "h", entries, capped=capped), "t1")], self.BOT)[0]
            self.assertEqual(rec["important"], 2)
            self.assertEqual(rec.get("capped", False), capped)
            self.assertNotIn("important", rec["findings"][0])
        self.assertEqual(json.loads(wc.ROUND_MARKER_RE.search(
            wc.round_record_marker(1, "h", [])).group(1))["important"], 0)
        # Entries that do not say (an older caller's) leave it out.
        self.assertNotIn("important", wc.round_record_marker(
            1, "h", [{"fingerprint": "f", "file": "x", "line": 1}]))

    def test_important_counts_reach_the_decision_from_records_and_the_current_round(self):
        # The lifecycle gate's path: earlier rounds read back off the PR,
        # the current one built from round_findings. The heads do not
        # resolve, so only the count and recurrence signals are computed.
        def entries(n, important):
            return wc.round_findings([dict(self.finding("t%d" % i, "x.py", 1),
                                           severity="important" if i < important else "nit")
                                      for i in range(n)], "42")
        records = wc.read_round_records([
            self.review(wc.round_record_marker(1, "h1", entries(8, 4)), "t1"),
            self.review(wc.round_record_marker(2, "h2", entries(5, 2)), "t2")], self.BOT)
        flat = wc.evaluate(records, {"round": 3, "head_sha": "h3", "findings": entries(5, 0)},
                           "nope", HERE)
        self.assertNotIn("count-not-falling", flat["tripped"])
        still = wc.evaluate(records, {"round": 3, "head_sha": "h3", "findings": entries(5, 2)},
                            "nope", HERE)
        self.assertIn("count-not-falling", still["tripped"])
        # A record written before rounds carried the number: count alone.
        old = [dict(r) for r in records]
        del old[1]["important"]
        self.assertIn("count-not-falling", wc.evaluate(
            old, {"round": 3, "head_sha": "h3", "findings": entries(5, 0)}, "nope",
            HERE)["tripped"])
        # A dismissal leaves which were important unknown: count alone
        # (4 -> 4 once the dismissed finding leaves both rounds' counts).
        dismissed = [records[1]["findings"][0]["fingerprint"]]
        self.assertIn("count-not-falling", wc.evaluate(
            records, {"round": 3, "head_sha": "h3", "findings": entries(5, 0)}, "nope",
            HERE, dismissed=dismissed)["tripped"])

    def test_round_findings_keep_in_scope_and_line(self):
        entries = wc.round_findings([self.finding("a", "x.py", 3),
                                     self.finding("b", "y.py"),
                                     self.finding("c", "z.py", 1, in_scope=False),
                                     self.finding("d", "w.py", True)], "42")
        self.assertEqual([(e["file"], e["line"]) for e in entries],
                         [("x.py", 3), ("y.py", None), ("w.py", None)])
        self.assertEqual(entries[0]["fingerprint"],
                         wc.round_findings([self.finding("a", "x.py")], "42")[0]["fingerprint"])

    def test_a_full_record_of_overlong_paths_stays_bounded(self):
        # The review body reserves the record out of a 57000-unit budget: a
        # reviewer path with no schema bound must not grow it past that.
        entries = wc.round_findings([self.finding("t%d" % i, "p/" * 1500, 1)
                                     for i in range(wc.MAX_RECORDED_FINDINGS)], "42")
        self.assertTrue(all(len(e["file"]) <= wc.MAX_RECORDED_PATH for e in entries))
        self.assertLess(len(wc.round_record_marker(5, "a" * 40, entries)), 20000)

    def test_a_full_record_of_escaped_paths_stays_bounded(self):
        # marker_json writes `<` and non-ASCII as \uXXXX: a path within
        # MAX_RECORDED_PATH can still be 12x longer once encoded.
        for char in ("<", "\U0001F600"):
            entries = wc.round_findings([self.finding("t%d" % i, char * 300, 1)
                                         for i in range(wc.MAX_RECORDED_FINDINGS)], "42")
            marker = wc.round_record_marker(5, "a" * 40, entries)
            self.assertLessEqual(len(marker), wc.MAX_RECORD_CHARS)
            self.assertEqual(len(marker.encode("utf-16-le")) // 2, len(marker))
            rec = wc.read_round_records([self.review(marker, "t1")], self.BOT)[0]
            self.assertEqual(rec["count"], wc.MAX_RECORDED_FINDINGS)
            self.assertTrue(rec["findings"])

    def test_a_full_record_with_its_diff_size_stays_bounded(self):
        # F2 (b): the stored diff size is inside the MAX_RECORD_CHARS bound.
        entries = wc.round_findings([self.finding("t%d" % i, "<" * 300, 1)
                                     for i in range(wc.MAX_RECORDED_FINDINGS)], "42")
        marker = wc.round_record_marker(5, "a" * 40, entries, 10 ** 12)
        self.assertLessEqual(len(marker), wc.MAX_RECORD_CHARS)
        rec = wc.read_round_records([self.review(marker, "t1")], self.BOT)[0]
        self.assertEqual(rec["diff_lines"], 10 ** 12)
        for bad in (None, -1, True, "9"):
            self.assertNotIn("diff_lines", wc.round_record_marker(1, "h", [], bad))

    def test_the_record_keeps_a_diff_fingerprint_and_drops_a_malformed_one(self):
        fp = "a" * 40
        rec = json.loads(wc.ROUND_MARKER_RE.search(wc.round_record_marker(1, "h", [], 3, fp)).group(1))
        self.assertEqual(rec["diff_fp"], fp)
        for bad in (None, "", "-->" + fp, "A" * 40, 7):
            rec = json.loads(wc.ROUND_MARKER_RE.search(wc.round_record_marker(1, "h", [], 3, bad)).group(1))
            self.assertNotIn("diff_fp", rec)
        entries = wc.round_findings([self.finding("t%d" % i, "<" * 300, 1)
                                     for i in range(wc.MAX_RECORDED_FINDINGS)], "42")
        marker = wc.round_record_marker(5, "a" * 40, entries, 10 ** 12, "b" * 64)
        self.assertLessEqual(len(marker), wc.MAX_RECORD_CHARS)
        self.assertEqual(wc.read_round_records([self.review(marker, "t1")], self.BOT)[0]["diff_fp"],
                         "b" * 64)

    def test_marker_round_trip_newest_per_round(self):
        r1 = wc.round_record_marker(1, "aaa", wc.round_findings([self.finding("a", "x.py", 3)], "42"))
        r1b = wc.round_record_marker(1, "bbb", [])
        r2 = wc.round_record_marker(2, "ccc", [])
        records = wc.read_round_records([
            self.review("review\n\n" + r2, "2026-01-03T00:00:00Z"),
            self.review("review\n\n" + r1, "2026-01-01T00:00:00Z"),
            self.review("retried\n\n" + r1b, "2026-01-02T00:00:00Z")], self.BOT)
        self.assertEqual([(r["round"], r["head_sha"]) for r in records], [(1, "bbb"), (2, "ccc")])
        self.assertNotIn("title", json.dumps(records))

    def test_marker_keeps_the_whole_count_past_its_entry_cap(self):
        entries = [{"fingerprint": "fp{0}".format(i), "file": "x.py", "line": 1}
                   for i in range(wc.MAX_RECORDED_FINDINGS + 30)]
        rec = wc.read_round_records([self.review(wc.round_record_marker(2, "h", entries),
                                                 "2026-01-01T00:00:00Z")], self.BOT)[0]
        self.assertEqual(len(rec["findings"]), wc.MAX_RECORDED_FINDINGS)
        self.assertEqual(rec["count"], wc.MAX_RECORDED_FINDINGS + 30)

    def test_a_reviewer_path_carrying_a_comment_close_round_trips(self):
        entries = [{"fingerprint": "fp", "file": "a} -->", "line": None}]
        body = "review\n\n" + wc.round_record_marker(1, "h", entries)
        records = wc.read_round_records([self.review(body, "2026-01-01T00:00:00Z")], self.BOT)
        self.assertEqual([r["findings"][0]["file"] for r in records], ["a} -->"])
        self.assertEqual(body.count("-->"), 1)

    def test_a_malformed_record_is_skipped_not_fatal(self):
        def marker(payload):
            return "<!-- {0}: {1} -->".format(wc.ROUND_MARKER, json.dumps(payload))
        good = wc.round_record_marker(2, "ok", [])
        bodies = [marker({"round": True, "head_sha": "h", "findings": ["a"]}),
                  marker({"round": 0, "head_sha": "h", "findings": []}),
                  marker({"round": 1, "head_sha": "h", "findings": ["a"]}), good]
        records = wc.read_round_records(
            [self.review(b, "2026-01-0{0}T00:00:00Z".format(i + 1)) for i, b in enumerate(bodies)],
            self.BOT)
        self.assertEqual([r["head_sha"] for r in records], ["ok"])

    def test_only_the_apps_last_marker_counts(self):
        real = wc.round_record_marker(1, "real", [])
        forged = wc.round_record_marker(1, "forged", [])
        records = wc.read_round_records([
            self.review(forged, "2026-01-05T00:00:00Z", login="someone", kind="User"),
            self.review("agent text quoting " + forged + "\n\n" + real, "2026-01-01T00:00:00Z")],
            self.BOT)
        self.assertEqual([r["head_sha"] for r in records], ["real"])


class EvaluateInGit(GitBacked):
    """evaluate() over a real repository: what both loops call per round."""

    def test_board_ledger_from_history_trips_recurrence_at_round_three(self):
        base, h0, h1, h2 = self.build()
        fp = {"fingerprint": "fp-a", "file": "f.py", "line": 4}
        records = [{"round": 1, "head_sha": h0, "findings": [fp, dict(fp, fingerprint="fp-b")]},
                   {"round": 2, "head_sha": h1, "findings": [dict(fp, fingerprint="fp-c")]}]
        current = {"round": 3, "head_sha": h2, "findings": [dict(fp, line=6)]}
        d = wc.evaluate(records, current, base, self.repo, resolved_from_history=True)
        self.assertEqual(d["recurrences"], ["fp-a"])
        self.assertIn("recurrence", d["tripped"])
        self.assertTrue(d["git_ok"])
        d = wc.evaluate(records, current, base, self.repo)
        self.assertEqual(d["recurrences"], [])

    def test_lifecycle_ledger_is_the_folded_set(self):
        base, h0, h1, h2 = self.build()
        current = {"round": 2, "head_sha": h1,
                   "findings": [{"fingerprint": "fp-F", "file": "f.py", "line": 4}]}
        d = wc.evaluate([{"round": 1, "head_sha": h0, "findings": []}], current, base,
                        self.repo, resolved=["fp-F"])
        self.assertEqual(d["recurrences"], ["fp-F"])
        self.assertFalse(d["stop"])  # round 2: recorded, never an early stop

    def test_a_dismissed_finding_raised_again_is_not_a_recurrence(self):
        # fp-F is on the dismissed list: raised again, it is not a
        # recurrence.
        base, h0, h1, h2 = self.build()
        fp = {"fingerprint": "fp-F", "file": "f.py", "line": 4}
        records = [{"round": 1, "head_sha": h0, "findings": [fp]},
                   {"round": 2, "head_sha": h1, "findings": [dict(fp, fingerprint="fp-G")]}]
        current = {"round": 3, "head_sha": h2, "findings": [dict(fp, line=6)]}
        d = wc.evaluate(records, current, base, self.repo, resolved=["fp-F"], dismissed=["fp-F"])
        self.assertEqual(d["recurrences"], [])
        self.assertNotIn("recurrence", d["tripped"])

    def test_dismissed_findings_leave_every_rounds_count_and_the_handoff(self):
        # Owner decision on pass 7's R8 (b): dismissed findings are
        # subtracted from every round's count, current and recorded alike,
        # and are not open findings; re-raised with one new finding they
        # must not trip count-not-falling.
        base, h0, h1, h2 = self.build()
        fp = {"fingerprint": "fp-F", "file": "f.py", "line": 4}
        reviews = [{"body": wc.round_record_marker(r, h, es), "submitted_at": "t{0}".format(r),
                    "user": {"login": "bot[bot]", "type": "Bot"}}
                   for r, h, es in ((1, h0, [fp, dict(fp, fingerprint="fp-D")]),
                                    (2, h1, [dict(fp, fingerprint="fp-G"),
                                             dict(fp, fingerprint="fp-H")]))]
        records = wc.read_round_records(reviews, "bot[bot]")
        current = {"round": 3, "head_sha": h2,
                   "findings": [fp, dict(fp, fingerprint="fp-D"), dict(fp, fingerprint="fp-N")]}
        d = wc.evaluate(records, current, base, self.repo, resolved=["fp-F", "fp-D"],
                        dismissed=["fp-F", "fp-D"])
        self.assertEqual([s["count"] for s in d["signals"]], [0, 2, 1])
        self.assertNotIn("count-not-falling", d["tripped"])
        self.assertEqual([f["fingerprint"] for f in d["open_findings"]], ["fp-N"])
        self.assertNotIn("fp-F", wc.render_handoff(d))
        # Pending findings stay counted.
        d = wc.evaluate(records, current, base, self.repo, resolved=["fp-F", "fp-D"],
                        pending=["fp-F", "fp-D"])
        self.assertEqual([s["count"] for s in d["signals"]], [2, 2, 3])
        self.assertIn("count-not-falling", d["tripped"])

    def test_a_folded_finding_recurs_only_after_the_round_that_raised_it(self):
        base, h0, h1, h2 = self.build()
        fp = {"fingerprint": "fp-F", "file": "f.py", "line": 4}
        records = [{"round": 1, "head_sha": h0, "findings": [fp]},
                   {"round": 2, "head_sha": h1, "findings": []}]
        current = {"round": 3, "head_sha": h2, "findings": [dict(fp, line=6)]}
        d = wc.evaluate(records, current, base, self.repo, resolved=["fp-F"])
        self.assertEqual([s["recurrences"] for s in d["signals"]], [[], [], ["fp-F"]])

    def test_a_falling_count_past_the_entry_cap_is_falling(self):
        base, h0, h1, h2 = self.build()
        many = [{"fingerprint": "fp{0}".format(i), "file": "f.py", "line": 1}
                for i in range(wc.MAX_RECORDED_FINDINGS + 30)]
        reviews = [{"body": wc.round_record_marker(r, h, es), "submitted_at": "t{0}".format(r),
                    "user": {"login": "bot[bot]", "type": "Bot"}}
                   for r, h, es in ((1, h0, many), (2, h1, many[:-10]))]
        records = wc.read_round_records(reviews, "bot[bot]")
        current = {"round": 3, "head_sha": h2, "findings": many[:-20]}
        d = wc.evaluate(records, current, base, self.repo)
        self.assertNotIn("count-not-falling", d["tripped"])

    def test_open_findings_carry_identifiers_only(self):
        base, h0, h1, h2 = self.build()
        current = {"round": 2, "head_sha": h1,
                   "findings": [{"fingerprint": "x", "file": "f.py", "line": 4,
                                 "title": "agent text"}]}
        d = wc.evaluate([{"round": 1, "head_sha": h0, "findings": []}], current, base, self.repo)
        self.assertEqual(d["open_findings"], [{"fingerprint": "x", "file": "f.py", "line": 4}])

    def test_later_records_are_ignored_and_unreachable_heads_degrade(self):
        base, h0, h1, h2 = self.build()
        records = [{"round": 1, "head_sha": "0" * 40, "findings": []},
                   {"round": 5, "head_sha": h2, "findings": []}]
        current = {"round": 2, "head_sha": h1,
                   "findings": [{"fingerprint": "x", "file": "f.py", "line": 4}]}
        d = wc.evaluate(records, current, base, self.repo)
        self.assertFalse(d["git_ok"])
        self.assertEqual([s["round"] for s in d["signals"]], [1, 2])
        self.assertIsNone(d["signals"][-1]["growth"])

    def test_recorded_diff_lines_measures_the_head_or_says_none(self):
        base, h0, h1, h2 = self.build()
        self.assertEqual(wc.recorded_diff_lines(base, h2, self.repo), 4)
        self.assertIsNone(wc.recorded_diff_lines(base, "0" * 40, self.repo))
        outside = tempfile.mkdtemp(dir=self.repo)
        self.assertIsNone(wc.recorded_diff_lines("origin/main", "HEAD", os.path.join(outside)))

    def test_stored_sizes_carry_growth_past_a_rebase(self):
        # F2 (b), #994: rounds 1-2's heads were rebased away. Their stored
        # sizes (1 and 2 lines) against h2's measured 4 trip growth at round
        # 3; a malformed stored size is ignored, never read as a size.
        base, h0, h1, h2 = self.build()
        records = [{"round": 1, "head_sha": "1" * 40, "findings": [], "diff_lines": 1},
                   {"round": 2, "head_sha": "2" * 40, "findings": [], "diff_lines": True}]
        current = {"round": 3, "head_sha": h2, "findings": []}
        d = wc.evaluate(records, current, base, self.repo)
        self.assertFalse(d["git_ok"])
        self.assertTrue(d["growth_recorded"])
        self.assertEqual([s["growth"] for s in d["signals"]], [0.0, None, 3.0])
        self.assertEqual(d["tripped"], ["growth"])
        self.assertIsNone(d["signals"][-1]["churn"])
        # A round 1 record without the field (an older round): n/a, as today.
        del records[0]["diff_lines"]
        d = wc.evaluate(records, current, base, self.repo)
        self.assertFalse(d["growth_recorded"])
        self.assertIsNone(d["signals"][-1]["growth"])
        self.assertEqual(d["tripped"], [])

    def test_rewritten_history_with_reachable_old_heads_is_not_attributed(self):
        # Round 1's head is still in the clone, but round 2's head was
        # rebuilt on main without it: the PR's own lines must not read as
        # self-inflicted (their commit is not an ancestor of round 1's head).
        base, h0, h1, h2 = self.build()
        self.run_git("checkout", "-q", "-b", "rebased", base)
        self.write("a\nb\nc\npr1\npr2\n")
        r0 = self.commit("pr, rebased")
        self.write("a\nb\nc\npr1\npr2\nfix\n")
        r1 = self.commit("pass 1, rebased")
        records = [{"round": 1, "head_sha": h0, "findings": [], "diff_lines": 2},
                   {"round": 2, "head_sha": r0, "findings": []}]
        current = {"round": 3, "head_sha": r1,
                   "findings": [{"fingerprint": "x", "file": "f.py", "line": 4}]}
        d = wc.evaluate(records, current, base, self.repo)
        self.assertFalse(d["git_ok"])
        self.assertNotIn("self-inflicted", d["tripped"])
        self.assertIsNone(d["signals"][-1]["self_inflicted_share"])
        self.assertEqual(d["signals"][-1]["growth"], 0.5)

    def test_a_missing_round_one_record_leaves_growth_and_first_churn_unknown(self):
        base, h0, h1, h2 = self.build()
        records = [{"round": 3, "head_sha": h1, "findings": []}]
        current = {"round": 4, "head_sha": h2, "findings": []}
        d = wc.evaluate(records, current, base, self.repo)
        self.assertTrue(d["baseline_missing"])
        self.assertEqual([s["growth"] for s in d["signals"][1:]], [None])
        self.assertIsNone(d["signals"][0]["churn"])
        self.assertIn("Round 1's record is missing", wc.render_handoff(d))
        d = wc.evaluate([{"round": 1, "head_sha": h0, "findings": []}],
                        {"round": 2, "head_sha": h1, "findings": []}, base, self.repo)
        self.assertFalse(d["baseline_missing"])

    def rebase_onto_new_main(self, base):
        """main gains a line above the PR's, and the PR is replayed onto it
        as rebase.yml does (rebased); pushed also changes the PR's own
        lines, as a human push would. Returns (main2, rebased, pushed)."""
        self.run_git("checkout", "-q", "-b", "main2", base)
        self.write("main-only\na\nb\nc\n")
        main2 = self.commit("main moves")
        pr = "main-only\na\nb\nc\npr1-fixed\npr2\nfix1-refixed\nfix2\n"
        self.write(pr)
        rebased = self.commit("pr, rebased")
        self.write(pr + "human\n")
        pushed = self.commit("a human push")
        return main2, rebased, pushed

    def test_diff_fingerprint_survives_a_rebase_and_moves_with_the_diff(self):
        # The owner's decision on #994 (post-split pass 2, candidate #2 (a)).
        base, h0, h1, h2 = self.build()
        before = wc.diff_fingerprint(base, h2, self.repo)
        self.assertRegex(before, r"^[0-9a-f]{40}$")
        main2, rebased, pushed = self.rebase_onto_new_main(base)
        self.assertNotEqual(rebased, h2)
        self.assertEqual(wc.diff_fingerprint(main2, rebased, self.repo), before)
        self.assertNotEqual(wc.diff_fingerprint(main2, pushed, self.repo), before)
        # Whitespace is part of the change: a push that only re-indents
        # the PR's own lines changes the diff, so it re-arms the loop.
        self.run_git("checkout", "-q", "-b", "reindent", rebased)
        self.write("main-only\na\nb\nc\n  pr1-fixed\npr2\nfix1-refixed\nfix2\n")
        reindented = self.commit("re-indent")
        self.assertNotEqual(wc.diff_fingerprint(main2, reindented, self.repo), before)
        # So are line endings: the diff reaches patch-id as bytes.
        self.write("main-only\na\nb\nc\npr1-fixed\r\npr2\r\nfix1-refixed\r\nfix2\r\n")
        crlf = self.commit("crlf")
        self.assertNotEqual(wc.diff_fingerprint(main2, crlf, self.repo), before)
        self.assertEqual(wc.diff_fingerprint(base, base, self.repo), "empty")
        self.assertIsNone(wc.diff_fingerprint(base, "0" * 40, self.repo))

    def test_a_not_converging_stop_rearms_only_when_the_diff_moves(self):
        base, h0, h1, h2 = self.build()
        stopped = [{"round": 3, "head_sha": h2, "findings": [],
                    "diff_fp": wc.diff_fingerprint(base, h2, self.repo)}]
        main2, rebased, pushed = self.rebase_onto_new_main(base)
        self.assertFalse(wc.rearmed_after_stop(stopped, 3, main2, rebased, self.repo))
        self.assertTrue(wc.rearmed_after_stop(stopped, 3, main2, pushed, self.repo))
        # No fingerprint (an older record, or none recorded for that round),
        # a malformed one, or a diff git cannot fingerprint: the moved head.
        self.assertTrue(wc.rearmed_after_stop(stopped, 2, main2, rebased, self.repo))
        self.assertTrue(wc.rearmed_after_stop([dict(stopped[0], diff_fp=None)], 3,
                                              main2, rebased, self.repo))
        self.assertTrue(wc.rearmed_after_stop([dict(stopped[0], diff_fp="x" * 40)], 3,
                                              main2, rebased, self.repo))
        self.assertTrue(wc.rearmed_after_stop(stopped, 3, main2, "0" * 40, self.repo))

    def test_cli_rearmed_reads_the_stopped_rounds_record(self):
        base, h0, h1, h2 = self.build()
        reviews = os.path.join(self.repo, "reviews.json")
        with open(reviews, "w", encoding="utf-8") as fh:
            json.dump([{"body": wc.round_record_marker(
                3, h2, [], 4, wc.diff_fingerprint(base, h2, self.repo)),
                "submitted_at": "t3", "user": {"login": "bot[bot]", "type": "Bot"}}], fh)
        main2, rebased, _ = self.rebase_onto_new_main(base)
        import subprocess
        out = subprocess.run([sys.executable, os.path.join(os.path.dirname(HERE), "wc_convergence.py"),
                              "rearmed", "--reviews", reviews, "--bot-login", "bot[bot]",
                              "--round", "3", "--head-sha", rebased, "--base", main2],
                             cwd=self.repo, capture_output=True, text=True, check=True)
        self.assertEqual(out.stdout.strip(), "false")

    def test_cli_evaluate_writes_outputs_and_handoff(self):
        base, h0, h1, h2 = self.build()
        tmp = self.repo
        reviews = [{"body": wc.round_record_marker(r, h, []), "submitted_at": "t{0}".format(r),
                    "user": {"login": "bot[bot]", "type": "Bot"}}
                   for r, h in ((1, h0), (2, h1))]
        reviews[0]["body"] = wc.round_record_marker(1, h0, [
            {"fingerprint": "a", "file": "f.py", "line": 1},
            {"fingerprint": "b", "file": "f.py", "line": 2}])
        reviews[1]["body"] = wc.round_record_marker(2, h1, [
            {"fingerprint": "c", "file": "f.py", "line": 1}])
        findings = [{"title": "t", "what": "w", "evidence": {"file_paths": ["f.py"]},
                     "in_scope": True, "line": 2,
                     "fingerprint_basis": {"file_path": "f.py", "gate_or_artifact": "g"}}]
        paths = {}
        for name, obj in (("reviews", reviews), ("findings", findings)):
            paths[name] = os.path.join(tmp, name + ".json")
            with open(paths[name], "w", encoding="utf-8") as fh:
                json.dump(obj, fh)
        out = os.path.join(tmp, "out.txt")
        handoff = os.path.join(tmp, "handoff.md")
        import subprocess
        proc = subprocess.run(
            [sys.executable, "-I", os.path.join(os.path.dirname(HERE), "wc_convergence.py"),
             "evaluate", "--reviews", paths["reviews"], "--bot-login", "bot[bot]",
             "--round", "3", "--head-sha", h2, "--issue", "7", "--findings", paths["findings"],
             "--base", base, "--resolved-from-history", "--handoff-out", handoff,
             "--github-output", out], cwd=self.repo, capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        with open(out, encoding="utf-8") as fh:
            outputs = dict(l.split("=", 1) for l in fh.read().splitlines())
        self.assertEqual((outputs["stop"], outputs["reason"]), ("true", "not-converging"))
        self.assertIn("count-not-falling", outputs["tripped"])
        with open(handoff, encoding="utf-8") as fh:
            self.assertIn("<!-- wing-commander-not-converging: round=3 -->", fh.read())


if __name__ == "__main__":
    unittest.main()

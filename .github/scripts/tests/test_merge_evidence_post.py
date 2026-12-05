"""The merge-evidence poster (specs/147-merge-verdict-check, FR-008, FR-010,
FR-011, SC-003): a passing status only on a passing verdict, never
pending/error, a head that moved is dropped."""
import copy
import json
import os
import sys
import unittest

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


class Validation(unittest.TestCase):
    def test_every_case(self):
        fixture = _load("validation.json")
        for case in fixture["cases"]:
            plan = _fill(copy.deepcopy(case["plan"]), fixture["head"])
            entries, problems = post.validate_plan(plan)
            self.assertEqual((len(entries), len(problems)), (case["kept"], case["skipped"]), case["name"])


if __name__ == "__main__":
    unittest.main()

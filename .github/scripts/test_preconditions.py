#!/usr/bin/env python3
"""Tests for the register preconditions under .github/scripts/preconditions/
(spec 150, T013-T016): each passes on a good tree and fails on its fixture."""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "preconditions"))
import expression_is_generated as expr  # noqa: E402
import no_actions_cache as cache  # noqa: E402
import ref_written_by_maintainers as refs  # noqa: E402
import step_before_agent as order  # noqa: E402

FIX = HERE / "fixtures" / "alert-location"
REPO = HERE.parents[1]


def _text(name):
    return (FIX / name).read_text(encoding="utf-8")


class NoActionsCache(unittest.TestCase):
    def test_passes_on_this_repository(self):
        self.assertEqual(cache.main(["--root", str(REPO)]), 0)

    def test_fails_on_fixture(self):
        self.assertEqual(cache.main(["--root", str(FIX / "cache-root")]), 1)

    def test_unreadable_root_is_unevaluable(self):
        self.assertEqual(cache.main(["--root", str(FIX / "missing")]), 2)

    def test_setup_action_cache_input_fails(self):
        # T-MF22: actions/setup-python with `cache: pip` saves an Actions
        # cache without naming actions/cache.
        self.assertEqual(cache.main(["--root", str(FIX / "cache-setup-root")]),
                         1)

    def test_cache_keys_fail_closed(self):
        for line in ("          cache: pip", "          cache: ''",
                     "          cache-dependency-path: req.txt",
                     "      - cache: npm",
                     "          enable-cache: true",
                     "          enable-cache: auto"):
            self.assertTrue(cache._hit(line), line)
        for line in ("          enable-cache: false",
                     "          enable-cache: 'false'  # off",
                     "          cached: 1", "          no-cache: true"):
            self.assertFalse(cache._hit(line), line)

    def test_setup_uv_enable_cache_fails(self):
        self.assertEqual(cache.main(["--root", str(FIX / "cache-uv-root")]), 1)


class RefWrittenByMaintainers(unittest.TestCase):
    def test_fails_on_outsider_trigger(self):
        self.assertEqual(refs.verdict(_text("precond-pr-target.yml")), 1)

    def test_passes_on_dispatch_only(self):
        self.assertEqual(refs.verdict(_text("precond-agent-ok.yml")), 0)

    def test_no_triggers_unevaluable(self):
        self.assertEqual(refs.verdict("jobs: {}\n"), 2)

    def test_workflow_run_and_call_are_not_safe_events(self):
        # T-MF15: workflow_run carries a fork PR's head_sha and workflow_call
        # inherits its caller's event; neither proves who wrote the ref.
        self.assertNotIn("workflow_run", refs.SAFE_EVENTS)
        self.assertNotIn("workflow_call", refs.SAFE_EVENTS)
        for event in ("workflow_run", "workflow_call"):
            text = ("on:\n  {0}:\n  workflow_dispatch:\njobs:\n  run:\n"
                    "    runs-on: ubuntu-latest\n    steps: []\n").format(event)
            self.assertEqual(refs.verdict(text), 1, event)
            text = ("on: [{0}]\njobs:\n  run:\n    runs-on: ubuntu-latest\n"
                    "    steps: []\n").format(event)
            self.assertEqual(refs.verdict(text), 1, event)


class StepBeforeAgent(unittest.TestCase):
    def test_fails_when_agent_follows_checkout(self):
        self.assertEqual(
            order.verdict(_text("precond-agent-order.yml"), "run",
                          "Check out head"), 1)

    def test_passes_when_agent_precedes(self):
        self.assertEqual(
            order.verdict(_text("precond-agent-ok.yml"), "late",
                          "Check out head"), 0)

    def test_passes_after_remove_and_redo(self):
        self.assertEqual(
            order.verdict(_text("precond-agent-ok.yml"), "redo",
                          "Check out head"), 0)

    def test_passes_after_workspace_remove_and_redo(self):
        self.assertEqual(
            order.verdict(_text("precond-agent-ok.yml"), "redo-workspace",
                          "Check out head"), 0)

    def _evasion(self, job):
        return order.verdict(_text("precond-agent-evasions.yml"), job,
                             "Check out head")

    def test_commented_removal_does_not_count(self):
        # T-MF23 (a): comment lines are dropped before matching.
        self.assertEqual(self._evasion("commented"), 1)

    def test_removal_of_another_path_does_not_count(self):
        # T-MF23 (b): the removal must target the checkout.
        self.assertEqual(self._evasion("other-path"), 1)
        wanted = order.targets("- uses: actions/checkout@v5\n  with:\n"
                               "    path: ./work/  # here")
        self.assertEqual(wanted, {"$GITHUB_WORKSPACE", "work",
                                  "$GITHUB_WORKSPACE/work"})
        self.assertFalse(order.removes("- run: rm -rf work-old", wanted))
        self.assertFalse(order.removes("- run: rm -r work", wanted))
        self.assertTrue(order.removes("- run: rm -rf ./work", wanted))
        self.assertTrue(order.removes(
            '- run: |\n    rm -fr "${GITHUB_WORKSPACE}/work"', wanted))

    def test_uses_text_in_a_string_is_not_a_checkout(self):
        # T-MF23 (c): only a real `uses:` key at the step's key column.
        self.assertEqual(self._evasion("string-uses"), 1)
        self.assertFalse(order.is_checkout(
            "- name: x\n  run: |\n    uses: actions/checkout@v5"))
        self.assertTrue(order.is_checkout(
            "- name: x\n  uses: actions/checkout@v5 # pinned"))

    def test_local_composite_is_a_possible_agent(self):
        # T-MF23 (d): `uses: ./...` can wrap an agent.
        self.assertEqual(self._evasion("local-agent"), 1)
        self.assertTrue(order.is_agent("- uses: ./.github/actions/x"))

    def test_missing_step_unevaluable(self):
        self.assertEqual(
            order.verdict(_text("precond-agent-ok.yml"), "late", "nope"), 2)


class ExpressionIsGenerated(unittest.TestCase):
    def test_passes_on_generated_values(self):
        self.assertEqual(
            expr.verdict(_text("precond-expr-title.yml"), "run", "Generated"),
            0)

    def test_fails_on_user_text(self):
        self.assertEqual(
            expr.verdict(_text("precond-expr-title.yml"), "run", "Title"), 1)

    def test_missing_job_unevaluable(self):
        self.assertEqual(
            expr.verdict(_text("precond-expr-title.yml"), "x", "Title"), 2)


if __name__ == "__main__":
    unittest.main()

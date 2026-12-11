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

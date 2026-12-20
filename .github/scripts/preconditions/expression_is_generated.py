#!/usr/bin/env python3
"""Precondition of register entry `injection-generated-value` (spec 150).

Proves the source of every `${{ ... }}` expression inside the named step's
`run:` script: each must be a number or SHA GitHub generates (run id, run
number, attempt, commit SHA, an event's numeric id or SHA), never text a
user writes (a title, body, branch name, label, message).

    expression_is_generated.py --workflow F --job J --step S [--root DIR]

Exit 0 when proven, 1 when any expression is not on the list, 2 when the job
or step cannot be found or the step has no readable `run:` script (a `uses:`
step, or a `run:` that is missing or empty).
"""
from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _workflow  # noqa: E402

EXPR = re.compile(r"\$\{\{\s*(.*?)\s*\}\}", re.S)
GENERATED = {
    "github.run_id", "github.run_number", "github.run_attempt", "github.sha",
    "github.event.number", "github.event.pull_request.number",
    "github.event.issue.number", "github.event.pull_request.head.sha",
    "github.event.pull_request.base.sha", "github.event.before",
    "github.event.after", "github.event.workflow_run.id",
    "github.event.workflow_run.head_sha", "github.event.check_run.id",
    "github.repository_id", "github.event.repository.id",
}


def verdict(text, job, step):
    steps = _workflow.job_steps(text, job)
    if steps is None:
        return 2
    at = _workflow.find_step(steps, step)
    if at is None:
        return 2
    # Only the step's own `run:` script is scanned (T-MF111): an expression
    # in `name:`, `if:` or `with:` never reaches the shell. The step's own
    # `env:` map feeds the script, so every expression in it must be
    # generated too; one that is not leaves the proof unmet.
    lines = steps[at]["text"].splitlines()
    script = "\n".join(_workflow.key_lines(lines, "run"))
    if not script.strip().strip("'\"").strip():
        # A `uses:` step, or a `run:` that is missing or empty, has no
        # script to read: the claim cannot be evaluated (T-MF163).
        return 2
    exprs = EXPR.findall(script)
    if not exprs:
        return 1  # nothing to prove the alert against
    exprs += EXPR.findall("\n".join(_workflow.key_lines(lines, "env")))
    return 0 if all(e in GENERATED for e in exprs) else 1


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--workflow", required=True)
    ap.add_argument("--job", required=True)
    ap.add_argument("--step", required=True)
    ap.add_argument("--root", default=str(Path(__file__).resolve().parents[3]))
    args = ap.parse_args(argv)
    try:
        text = (Path(args.root) / args.workflow).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return 2
    return verdict(text, args.job, args.step)


if __name__ == "__main__":
    sys.exit(main())

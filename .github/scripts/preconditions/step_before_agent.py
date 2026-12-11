#!/usr/bin/env python3
"""Precondition of register entry `toctou-before-agent` (spec 150).

Proves the step order that makes an untrusted-checkout TOCTOU alert
harmless: in the named job, the named step comes before every agent step
(a step that uses an `anthropics/` action or a `claude-code` action), or a
step after it removes the checkout (`rm -rf`) and a later checkout redoes it
before the first agent step.

    step_before_agent.py --workflow F --job J --step S [--root DIR]

Exit 0 when proven, 1 when not, 2 when the job or step cannot be found.
"""
from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _workflow  # noqa: E402

AGENT = re.compile(r"uses\s*:\s*['\"]?[^\s'\"]*(?:anthropics/|claude-code)",
                   re.I)
CHECKOUT = re.compile(r"uses\s*:\s*['\"]?actions/checkout@", re.I)
REMOVE = re.compile(r"\brm\s+-[a-zA-Z]*r[a-zA-Z]*f?\b|\brm\s+-[a-zA-Z]*f[a-zA-Z]*r")


def verdict(text, job, step):
    steps = _workflow.job_steps(text, job)
    if steps is None:
        return 2
    at = _workflow.find_step(steps, step)
    if at is None:
        return 2
    agents = [i for i, s in enumerate(steps) if AGENT.search(s["text"])]
    after = [i for i in agents if i > at]
    if not after:
        return 0  # no agent step follows the checkout
    first = after[0]
    # remove-and-redo between the step and the first agent step
    for i in range(at + 1, first):
        if REMOVE.search(steps[i]["text"]):
            if any(CHECKOUT.search(steps[j]["text"])
                   for j in range(i + 1, first)):
                return 0
    return 1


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

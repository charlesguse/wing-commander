#!/usr/bin/env python3
"""Precondition of register entry `ref-written-by-automation` (spec 150).

Proves who can write the ref a workflow checks out: the workflow runs only on
events an outsider cannot fire at all (`schedule`, `workflow_dispatch`,
`push`, `release`), so the ref it checks out is written by repository
automation or a maintainer. A workflow with any other trigger fails,
including `issues` and `issue_comment`, which anyone who can open an issue
or comment can fire (T-MF57), and `pull_request`, `pull_request_target`,
`fork` and review events.

    ref_written_by_maintainers.py --workflow .github/workflows/x.yml [--root DIR]

Exit 0 when proven, 1 when not, 2 when the workflow cannot be read.
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _workflow  # noqa: E402

# `workflow_run` exposes a fork PR's head_sha and `workflow_call` inherits its
# caller's event, so neither proves who wrote the ref; `issues` and
# `issue_comment` are fired by outsiders, so they stay out too (T-MF57).
SAFE_EVENTS = {"schedule", "workflow_dispatch", "push", "release"}


def verdict(text):
    events = _workflow.triggers(text)
    if not events:
        return 2
    return 0 if all(e in SAFE_EVENTS for e in events) else 1


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--workflow", required=True)
    ap.add_argument("--root", default=str(Path(__file__).resolve().parents[3]))
    args = ap.parse_args(argv)
    try:
        text = (Path(args.root) / args.workflow).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return 2
    return verdict(text)


if __name__ == "__main__":
    sys.exit(main())

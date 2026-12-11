#!/usr/bin/env python3
"""The `select` job's entry point (spec 150, FR-007, FR-012a).

Reads `classes.json` (from `read`) and the previous settled-class record
(optional, $PREVIOUS_RECORD), finds open and owner-closed alert-proposal
draft PRs, and writes `selection.json` into $HANDOFF_DIR: the selected
classes (at most CAP), skipped counts and the updated record. Stdlib only;
GitHub I/O is `Api.proposal_prs`. No alert number in any value.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import alert_class  # noqa: E402
import alert_proposal  # noqa: E402
from wc_decided_alert_register import emit  # noqa: E402

MARKER_RE = re.compile(
    r"<!-- alert-class: ([0-9a-f]{16}) fingerprint: ([0-9a-f]{16}) -->")


LIST_LIMIT = 1000


class Api:
    def __init__(self, repo, run=subprocess.run, limit=LIST_LIMIT):
        self.repo, self._run, self.limit = repo, run, limit

    def proposal_prs(self):
        """[{state, merged, body}] of every alert-proposal PR. A listing
        that fills the limit may have been cut short, so it fails the run
        (an unseen open or owner-closed draft would be proposed again)."""
        proc = self._run(
            ["gh", "pr", "list", "--repo", self.repo, "--label",
             "alert-proposal", "--state", "all", "--limit", str(self.limit),
             "--json", "state,mergedAt,body"], capture_output=True, text=True,
            check=False, timeout=120)
        if proc.returncode != 0:
            raise RuntimeError("pr listing failed")
        prs = json.loads(proc.stdout)
        if not isinstance(prs, list):
            raise ValueError("pr listing is not a list")
        if len(prs) >= self.limit:
            raise RuntimeError("pr listing may be truncated")
        return [{"state": p.get("state"), "merged": bool(p.get("mergedAt")),
                 "body": p.get("body") or ""} for p in prs]


def split_prs(prs):
    """(open class keys, owner-closed (class_key, fingerprint))."""
    opened, closed = set(), []
    for p in prs:
        m = MARKER_RE.search(p["body"])
        if not m:
            continue
        if p["state"] == "OPEN":
            opened.add(m.group(1))
        elif p["state"] == "CLOSED" and not p["merged"]:
            closed.append((m.group(1), m.group(2)))
    return opened, closed


def load_record(path):
    if not path or not os.path.exists(path):
        return alert_class.empty_record()
    try:
        with open(path, encoding="utf-8") as fh:
            return alert_class.read_record(json.load(fh))
    except (OSError, ValueError):
        return alert_class.empty_record()


def main(argv=None, env=None, api=None):
    env = os.environ if env is None else env
    out_dir = env.get("HANDOFF_DIR", "")
    if not out_dir:
        emit("**FAILED**: HANDOFF_DIR is empty\n", env)
        return 1
    try:
        classes = alert_proposal.read_handoff(
            os.path.join(out_dir, "classes.json"), ["classes"])["classes"]
    except alert_proposal.HandoffError as exc:
        emit("**FAILED**: {0}\n".format(exc), env)
        return 1
    api = api or Api(env.get("GITHUB_REPOSITORY", ""))
    try:
        opened, closed = split_prs(api.proposal_prs())
    except (RuntimeError, ValueError, OSError, subprocess.SubprocessError):
        emit("**FAILED**: proposal PR listing failed or may be truncated\n",
             env)
        return 1
    record = load_record(env.get("PREVIOUS_RECORD", ""))
    if classes:
        # No classes (kill switch, or nothing open) must not wipe the record.
        record = alert_class.prune(record, classes)
    selected, skipped, record = alert_class.select(
        classes, record, opened, closed)
    alert_proposal.write_handoff(os.path.join(out_dir, "selection.json"), {
        "selected": selected, "skipped": skipped, "record": record})
    emit("## Alert proposals: select\n\n- selected: {0}\n- skipped (cap): {1}"
         "\n- skipped (settled): {2}\n- skipped (open proposal): {3}\n".format(
             len(selected), skipped["cap"], skipped["settled"],
             skipped["open_proposal"]), env)
    return 0


if __name__ == "__main__":
    sys.exit(main())

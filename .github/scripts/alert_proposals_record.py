#!/usr/bin/env python3
"""The `record` job's entry point (spec 150, FR-012a, SC-006).

Applies each class's outcome to the settled-class record from `select`,
writes it as `settled-classes.json` (the `alert-settled-classes` artifact)
into $RECORD_DIR, and writes the run summary: counts only, never an alert
number. Stdlib only.
"""
from __future__ import annotations

import datetime
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import alert_class  # noqa: E402
import alert_proposal  # noqa: E402
from wc_decided_alert_register import emit  # noqa: E402

RECORD_FILE = "settled-classes.json"


def apply(record, outcomes, now):
    for o in outcomes:
        out = o["outcome"]
        if out == "needs-owner":
            out = "settle:owner"
        elif not (out == "failure" or out.startswith("settle:")):
            continue
        record = alert_class.apply_outcome(
            record, o["class_key"], o["fingerprint"], out, now)
    return record


def missing_outcomes(selected):
    """One `failure` outcome per selected class, for a run whose publish
    wrote no outcomes file (T-MF112)."""
    return [{"class_key": c["class_key"], "fingerprint": c["fingerprint"],
             "outcome": "failure"} for c in selected or []]


def counts(skipped, outcomes):
    n = {"remediation": 0, "register": 0, "needs_owner": 0, "failures": 0,
         "settled_by_shape": 0, "already_held": 0}
    for o in outcomes:
        out = o["outcome"]
        if out in ("already-open", "already-merged"):
            # T-MF102: a PR already held the branch; nothing was proposed
            # this run, so it is out of the proposed count and the ratio.
            n["already_held"] += 1
        elif out == "proposed-remediation":
            n["remediation"] += 1
        elif out == "proposed-register":
            n["register"] += 1
        elif out == "needs-owner":
            n["needs_owner"] += 1
        elif out in ("failure", "publish-failed"):
            n["failures"] += 1
        elif out.startswith("settle:"):
            n["settled_by_shape"] += 1
    proposed = n["remediation"] + n["register"]
    total = proposed + n["needs_owner"] + n["settled_by_shape"]
    n["ratio"] = "{0}/{1}".format(proposed, total)
    return n


def render(n, skipped):
    return ("## Alert proposals\n\n"
            "- proposed (remediation): {remediation}\n"
            "- proposed (register entry): {register}\n"
            "- needs owner: {needs_owner}\n"
            "- settled by refusal: {settled_by_shape}\n"
            "- failures: {failures}\n"
            "- already held by a PR (not proposed): {already_held}\n"
            "- skipped: cap {cap}, settled {settled}, open proposal {op}\n"
            "- ratio proposed/(proposed+needs owner+refused): {ratio}\n").format(
                cap=skipped["cap"], settled=skipped["settled"],
                op=skipped["open_proposal"], **n)


def main(argv=None, env=None):
    env = os.environ if env is None else env
    out_dir, rec_dir = env.get("HANDOFF_DIR", ""), env.get("RECORD_DIR", "")
    if not out_dir or not rec_dir:
        emit("**FAILED**: HANDOFF_DIR or RECORD_DIR is empty\n", env)
        return 1
    try:
        sel = alert_proposal.read_handoff(
            os.path.join(out_dir, "selection.json"),
            ["selected", "skipped", "record"])
    except alert_proposal.HandoffError as exc:
        emit("**FAILED**: {0}\n".format(exc), env)
        return 1
    record = alert_class.read_record(sel["record"])
    outcomes_path = os.path.join(out_dir, "outcomes.json")
    note, status = "", 0
    if not os.path.exists(outcomes_path):
        # publish failed early or was skipped (a failed agent or
        # precondition job). Each class select chose got no outcome, so each
        # counts one failure (T-MF112): two such runs settle it (FR-012b)
        # rather than retrying it every day. With nothing selected, nothing
        # is counted.
        outcomes = missing_outcomes(sel["selected"])
        note = ("- outcomes: none written (publish did not finish); each "
                "selected class counted as a failure\n" if outcomes else
                "- outcomes: none (nothing was selected)\n")
    else:
        try:
            outcomes = alert_proposal.read_handoff(
                outcomes_path, ["outcomes"])["outcomes"]
        except alert_proposal.HandoffError as exc:
            outcomes, status = [], 1
            note = "**FAILED**: outcomes {0}; select's record is kept\n".format(
                exc)
    now = datetime.datetime.now(datetime.timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ")
    record = apply(record, outcomes, now)
    alert_proposal.write_handoff(os.path.join(rec_dir, RECORD_FILE), record)
    emit(alert_proposal.assert_no_alert_numbers(
        render(counts(sel["skipped"], outcomes), sel["skipped"]) + note), env)
    return status


if __name__ == "__main__":
    sys.exit(main())

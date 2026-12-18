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


PUBLISH_RAN = ("success", "failure")


def missing_outcomes(selected, outcomes, publish_result):
    """One `failure` outcome for each selected class publish wrote no
    outcome for -- but only when the publish job ran (its result is
    `success` or `failure`). A `skipped` or `cancelled` publish, or an
    unknown result, counts nothing (T-MF118, revising T-MF112)."""
    if publish_result not in PUBLISH_RAN:
        return []
    have = {(o.get("class_key"), o.get("fingerprint")) for o in outcomes
            if isinstance(o, dict)}
    return [{"class_key": c["class_key"], "fingerprint": c["fingerprint"],
             "outcome": "failure"} for c in selected or []
            if (c["class_key"], c["fingerprint"]) not in have]


def absent_outcomes(selected, publish_result, reached):
    """The failures counted when there is no `outcomes.json` at all: one per
    selected class, but only when publish reached its "Open draft pull
    requests" step (`reached` is "true", the publish job's `reached`
    output, T-MF139). A publish that failed before that step -- token mint,
    checkout, a lost runner -- counts nothing against any class."""
    if reached != "true":
        return []
    return missing_outcomes(selected, [], publish_result)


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
    dropped = []
    record = alert_class.read_record(sel["record"], dropped)
    outcomes_path = os.path.join(out_dir, "outcomes.json")
    publish = env.get("PUBLISH_RESULT", "")
    note, status = "", 0
    if not os.path.exists(outcomes_path):
        # No outcomes file. Only a publish job that ran (success or
        # failure) AND reached its "Open draft pull requests" step, yet
        # wrote none, counts a failure for each class select chose
        # (T-MF118, T-MF139): two such runs settle it (FR-012b). A skipped
        # or cancelled publish, or one that failed before that step, counts
        # nothing, and the class is retried next run.
        outcomes = []
        reached = env.get("PUBLISH_REACHED", "")
        missing = absent_outcomes(sel["selected"], publish, reached)
        note = ("- outcomes: none written by a publish job that reached its "
                "draft step; each selected class counted as a failure\n"
                if missing else
                "- outcomes: none (publish {0}, draft step {1}; no failure "
                "counted)\n".format(publish or "result unknown",
                                    "reached" if reached == "true"
                                    else "not reached"))
    else:
        try:
            outcomes = alert_proposal.read_handoff(
                outcomes_path, ["outcomes"])["outcomes"]
        except alert_proposal.HandoffError as exc:
            outcomes, status = [], 1
            note = "**FAILED**: outcomes {0}; select's record is kept\n".format(
                exc)
            missing = []
        else:
            missing = missing_outcomes(sel["selected"], outcomes, publish)
            if missing:
                note = ("- outcomes: {0} selected class(es) had no outcome "
                        "and were counted as failures\n".format(len(missing)))
    outcomes = outcomes + missing
    if dropped:
        note += "- settled-class record entries dropped: {0} ({1})\n".format(
            len(dropped), "; ".join(dropped))
    now = datetime.datetime.now(datetime.timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ")
    record = apply(record, outcomes, now)
    alert_proposal.write_handoff(os.path.join(rec_dir, RECORD_FILE), record)
    emit(alert_proposal.assert_no_alert_numbers(
        render(counts(sel["skipped"], outcomes), sel["skipped"]) + note), env)
    return status


if __name__ == "__main__":
    sys.exit(main())

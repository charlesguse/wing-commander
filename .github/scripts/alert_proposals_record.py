#!/usr/bin/env python3
"""The `record` job's entry point (spec 150, FR-012a, SC-006).

Applies each class's outcome to the settled-class record from `select`,
writes it as `settled-classes.json` (the `alert-settled-classes` artifact)
into $RECORD_DIR, and writes the run summary: counts only, never an alert
number. Exits 1, after writing the record, when any class failed: such a run
is visibly unsuccessful (FR-012b). Stdlib only.
"""
from __future__ import annotations

import datetime
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import alert_artifact_digest as digest  # noqa: E402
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


def missing_outcomes(selected, outcomes, attempted):
    """One `failure` outcome for each selected class that publish began
    (`attempted`, written before each class is judged) yet wrote no
    outcome for (T-MF152, replacing T-MF118 and T-MF139). A class publish
    never began -- an early exit, a crash on an earlier class, a lost runner
    -- counts nothing, so runs that exit early settle no class."""
    began = {(a.get("class_key"), a.get("fingerprint")) for a in attempted
             if isinstance(a, dict)}
    have = {(o.get("class_key"), o.get("fingerprint")) for o in outcomes
            if isinstance(o, dict)}
    return [{"class_key": c["class_key"], "fingerprint": c["fingerprint"],
             "outcome": "failure"} for c in selected or []
            if (c["class_key"], c["fingerprint"]) in began
            and (c["class_key"], c["fingerprint"]) not in have]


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
    selection = os.path.join(out_dir, "selection.json")
    # T-MF149: both handoffs are read only when they are the files select
    # and publish uploaded (their digests in those jobs' outputs).
    why = digest.mismatch(selection, env.get("SELECTION_SHA256", ""))
    if why:
        emit("**FAILED**: the selection was refused ({0}); no record is "
             "written\n".format(why), env)
        return 1
    try:
        sel = alert_proposal.read_handoff(
            selection, ["selected", "skipped", "record"])
    except alert_proposal.HandoffError as exc:
        emit("**FAILED**: {0}\n".format(exc), env)
        return 1
    dropped = []
    record = alert_class.read_record(sel["record"], dropped)
    outcomes_path = os.path.join(out_dir, "outcomes.json")
    note, status, missing = "", 0, []
    if not os.path.exists(outcomes_path):
        # No outcomes file: publish exited before it began any class (bad
        # input, a refused selection, a failed checkout, a lost runner).
        # Nothing is counted against any class (T-MF152), and with classes
        # selected the run fails visibly here as well.
        outcomes = []
        if sel["selected"]:
            status = 1
            note = ("**FAILED**: publish wrote no outcomes; no class was "
                    "attempted and no failure is counted\n")
        else:
            note = "- outcomes: none (nothing selected)\n"
    else:
        why = digest.mismatch(outcomes_path, env.get("OUTCOMES_SHA256", ""))
        try:
            if why:
                raise alert_proposal.HandoffError(
                    "refused ({0})".format(why))
            data = alert_proposal.read_handoff(
                outcomes_path, ["outcomes", "attempted"])
        except alert_proposal.HandoffError as exc:
            outcomes, status = [], 1
            note = "**FAILED**: outcomes {0}; select's record is kept\n".format(
                exc)
        else:
            outcomes = data["outcomes"]
            missing = missing_outcomes(sel["selected"], outcomes,
                                       data["attempted"])
            if missing:
                note = ("- outcomes: {0} attempted class(es) had no outcome "
                        "and were counted as failures\n".format(len(missing)))
    outcomes = outcomes + missing
    if dropped:
        note += "- settled-class record entries dropped: {0} ({1})\n".format(
            len(dropped), "; ".join(dropped))
    now = datetime.datetime.now(datetime.timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ")
    record = apply(record, outcomes, now)
    alert_proposal.write_handoff(os.path.join(rec_dir, RECORD_FILE), record)
    n = counts(sel["skipped"], outcomes)
    if n["failures"]:
        # FR-012b: the record above is kept, so the retry count survives.
        # A publish-failed class changes no record, so it never settles.
        status = 1
        unpublished = sum(o["outcome"] == "publish-failed" for o in outcomes)
        if n["failures"] > unpublished:
            # `failure` also covers a branch publish may not push (T-MF161)
            # and a publish that never finished (missing_outcomes).
            # A second failure has settled the class above: no retry follows.
            failed = {(o["class_key"], o["fingerprint"]) for o in outcomes
                      if o["outcome"] == "failure"}
            spent = sum(e["state"] == "settled" for e in record["classes"]
                        if (e["class_key"], e["fingerprint"]) in failed)
            note += ("**FAILED**: {0} class(es) counted as failed (no usable "
                     "or proven proposal, a branch that moved or holds "
                     "another commit, or an unfinished publish): {1} on a "
                     "first failure, to be retried once; {2} on a second, "
                     "now settled as needs the owner and not "
                     "retried\n".format(n["failures"] - unpublished,
                                        len(failed) - spent, spent))
        if unpublished:
            note += ("**FAILED**: {0} class(es) could not be published (a "
                     "git or gh call failed); no failure is counted and "
                     "each is retried on the next run\n".format(unpublished))
    emit(alert_proposal.assert_no_alert_numbers(
        render(n, sel["skipped"]) + note), env)
    return status


if __name__ == "__main__":
    sys.exit(main())

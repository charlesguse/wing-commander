#!/usr/bin/env python3
"""The `read` job's entry point (spec 150, FR-001, FR-012b, FR-015).

Lists the open code-scanning alerts (a failed or partial listing fails the
run visibly), drops alerts a register entry already matches and alerts
possibly reopened after a dismissal, groups the rest into classes and writes
`classes.json` into $HANDOFF_DIR. No alert number reaches the file or the
summary. Stdlib only; all GitHub I/O is dismiss_decided_alerts.Api.
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import alert_class  # noqa: E402
import alert_proposal  # noqa: E402
import dismiss_decided_alerts as dda  # noqa: E402
import wc_alert_location  # noqa: E402
from wc_decided_alert_register import (  # noqa: E402
    REGISTER_PATH, RegisterError, emit, read_register, validate_register)

PAUSED_VAR = "ALERT_AGENT_PAUSED"


def paused(env):
    return env.get(PAUSED_VAR, "") == "true"


def reopened_after_dismissal(alert):
    """True only for an alert with a dismissal on record (a non-null
    `dismissed_at`) that changed after it, or whose times cannot be read
    (T-MF51). An open alert never dismissed is kept, however recently it
    was updated: a new instance alone moves `updated_at`."""
    dismissed = alert.get("dismissed_at")
    if not dismissed:
        return False
    at, updated = dda._parse_ts(dismissed), dda._parse_ts(
        alert.get("updated_at"))
    if at is None or updated is None:
        return True  # cannot tell: leave it to a human
    return updated > at


def build_classes(alerts, entries, api):
    """(classes, counts). Open alerts only; matched and possibly-reopened
    alerts are dropped; no number in the result."""
    cache = {}
    rows, matched, reopened, unnamable = [], 0, 0, 0
    for a in alerts:
        if not dda._is_open(a):
            continue
        rule = dda._rule(a)
        res = dda.resolved_location(a, api, cache)
        if any(e["rule_id"] == rule and wc_alert_location.match(
                e.get("location"), res) for e in entries):
            matched += 1
            continue
        if reopened_after_dismissal(a):
            reopened += 1
            continue
        msg = ((a.get("rule") or {}).get("description") or "")[:200]
        if alert_proposal.has_alert_number(msg):
            msg = ""
        if any(alert_proposal.has_alert_number(v) for v in (
                rule, res.get("file"), res.get("job"), res.get("step"))
                if isinstance(v, str)):
            # A class named by a number-shaped string (a step `Build #2`)
            # cannot reach the handoff without carrying that shape: it is
            # counted and left for a human, not allowed to crash the run.
            unnamable += 1
            continue
        rows.append({"rule_id": rule, "location": res,
                     "created_at": a.get("created_at") or "",
                     "message": msg})
    return alert_class.group(rows), {"matched": matched,
                                     "reopened": reopened,
                                     "unnamable": unnamable}


def main(argv=None, env=None, api=None):
    env = os.environ if env is None else env
    out_dir = env.get("HANDOFF_DIR", "")
    if paused(env):
        emit("## Alert proposals\n\npaused: "
             "`WING_COMMANDER_ALERT_AGENT_PAUSED` is set; nothing proposed.\n",
             env)
        if out_dir:
            alert_proposal.write_handoff(
                os.path.join(out_dir, "classes.json"), {"classes": []})
        return 0
    if not out_dir:
        emit("**FAILED**: HANDOFF_DIR is empty\n", env)
        return 1
    try:
        data, _ = read_register(env.get("REGISTER", REGISTER_PATH))
    except RegisterError as exc:
        emit("**FAILED**: register unreadable: {0}\n".format(exc), env)
        return 1
    entries, _problems = validate_register(data)
    repo = env.get("GITHUB_REPOSITORY", "")
    if api is None:
        if not repo:
            emit("**FAILED**: GITHUB_REPOSITORY is empty\n", env)
            return 1
        api = dda.Api(repo)
    try:
        alerts = api.list_alerts()
    except dda.ListingError as exc:
        emit("**FAILED**: alert listing failed: {0}\n".format(
            str(exc)[:200]), env)
        return 1
    try:
        classes, counts = build_classes(alerts, entries, api)
    except dda.ReadError:
        # T-MF49: a file read that failed other than by absence (5xx,
        # timeout). The detail can name a path or commit, so it stays out.
        emit("**FAILED**: an alert's workflow file could not be read at "
             "its commit; no classes were written\n", env)
        return 1
    alert_proposal.write_handoff(os.path.join(out_dir, "classes.json"),
                                 {"classes": classes})
    emit("## Alert proposals: read\n\n- classes: {0}\n- matched by a register "
         "entry: {1}\n- possibly reopened (dropped): {2}\n- location or rule "
         "carries a number-shaped name (dropped, left for a human): {3}\n"
         .format(len(classes), counts["matched"], counts["reopened"],
                 counts["unnamable"]), env)
    return 0


if __name__ == "__main__":
    sys.exit(main())

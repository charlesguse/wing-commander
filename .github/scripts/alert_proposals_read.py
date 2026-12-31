#!/usr/bin/env python3
"""The `read` job's entry point (spec 150, FR-001, FR-012b, FR-015).

Lists main's open code-scanning alerts, never a pull request's (a failed or
partial listing fails the run visibly), drops alerts a register entry
matches when the dismissal will dismiss them (the entry's precondition verdict, from $VERDICTS_DIR, is
`pass`; any other verdict holds the alert in its class, T-MF162) and alerts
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
    REGISTER_PATH, VERDICTS_FILE, RegisterError, emit, read_register,
    validate_register)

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


NO_VERDICTS = "no verdicts file"


def dismissed_by(hits, verdicts, verdicts_error, malformed_rules, rule):
    """True when the dismissal layer will dismiss an alert these matching
    entries claim (T-MF162): some entry's verdict, read through the
    dismissal layer's own dismiss_decided_alerts.entry_verdict, is `pass`,
    and the rule has no malformed entry (spec 138 FR-013). A fail,
    unproven or unevaluable verdict, or a rejected verdicts file, is not."""
    if rule in malformed_rules:
        return False
    return any(dda.entry_verdict(e, verdicts, verdicts_error)[0] == "pass"
               for e in hits)


def build_classes(alerts, entries, api, verdicts=None, verdicts_error=None,
                  malformed_rules=()):
    """(classes, counts). Open alerts only. An alert a register entry
    matches is dropped only when the dismissal will dismiss it
    (`dismissed_by`); otherwise it stays in its class and (class key, entry
    id) is listed in counts["held"] (T-MF162). Possibly-reopened alerts are
    dropped; no number in the result. With no verdicts at all, nothing a
    register entry matches is dropped."""
    if verdicts is None:
        verdicts, verdicts_error = {}, verdicts_error or NO_VERDICTS
    cache = {}
    rows, matched, reopened, unnamable = [], 0, 0, 0
    held = set()
    for a in alerts:
        if not dda._is_open(a):
            continue
        rule = dda._rule(a)
        res = dda.resolved_location(a, api, cache)
        hits = [e for e in entries if e["rule_id"] == rule
                and wc_alert_location.match(e.get("location"), res)]
        if hits and not dda.possibly_reopened(a) and dismissed_by(
                hits, verdicts, verdicts_error, malformed_rules, rule):
            # The dismissal layer leaves an open, never-dismissed alert with
            # `updated_at > created_at` open (`left-open:possibly-reopened`),
            # so it is not dropped here: it stays in its class (held).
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
        if hits:
            key = alert_class.class_key(rule, alert_class.class_location(res))
            held.update((key, e["id"]) for e in hits)
    return alert_class.group(rows), {"matched": matched,
                                     "reopened": reopened,
                                     "unnamable": unnamable,
                                     "held": sorted(held)}


def held_lines(held):
    """The summary's held list, by class key and entry id only."""
    if not held:
        return "- held (a register entry matches, its precondition did not " \
               "pass; kept in classes): 0\n"
    text = "- held (a register entry matches, its precondition did not " \
           "pass; kept in classes): {0}\n".format(len(held)) + "".join(
               "  - class `{0}`, entry `{1}`\n".format(k, i) for k, i in held)
    return text if not alert_proposal.has_alert_number(text) else (
        "- held (a register entry matches, its precondition did not pass; "
        "kept in classes): {0} (not listed: a name is number-shaped)\n"
        .format(len(held)))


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
        data, register_sha = read_register(env.get("REGISTER", REGISTER_PATH))
    except RegisterError as exc:
        emit("**FAILED**: register unreadable: {0}\n".format(exc), env)
        return 1
    entries, problems = validate_register(data)
    malformed_rules = {p["rule_id"] for p in problems if p["rule_id"]}
    # T-MF162: the verdicts the register's preconditions step wrote, read
    # through the dismissal layer's own reader (bound to this register and
    # this checkout's commit). A missing or rejected file holds every
    # matched alert.
    vdir = env.get("VERDICTS_DIR", "")
    verdicts, verdicts_error = dda.load_verdicts(
        os.path.join(vdir, VERDICTS_FILE) if vdir else "", register_sha,
        env.get("CHECKOUT_COMMIT", ""), entries)
    repo = env.get("GITHUB_REPOSITORY", "")
    if api is None:
        if not repo:
            emit("**FAILED**: GITHUB_REPOSITORY is empty\n", env)
            return 1
        api = dda.Api(repo)
    try:
        # Main's alerts only: a proposal is a draft against main, the agent
        # reads main's checkout, and anyone who can open a pull request
        # chooses what an alert on it says and how many there are.
        alerts = api.list_alerts(pull_requests=False)
    except dda.ListingError as exc:
        emit("**FAILED**: alert listing failed: {0}\n".format(
            str(exc)[:200]), env)
        return 1
    try:
        classes, counts = build_classes(alerts, entries, api, verdicts,
                                        verdicts_error, malformed_rules)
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
                 counts["unnamable"]) + held_lines(counts["held"]), env)
    if verdicts_error:
        emit("- register verdicts unavailable (the verdicts file is missing "
             "or was rejected): every matched alert is held\n", env)
    return 0


if __name__ == "__main__":
    sys.exit(main())

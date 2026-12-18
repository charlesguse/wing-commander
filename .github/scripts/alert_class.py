#!/usr/bin/env python3
"""Alert classes, selection and the settled-class record (spec 150, FR-007,
FR-012a, FR-012b; data-model.md "Alert class", "Settled-class record";
research R5). Stdlib only. No alert number is in any value built here: a
class is `(rule, file, job, step)` plus a count and two timestamps.
"""
from __future__ import annotations

import hashlib

CAP = 10
FAILURE_LIMIT = 2  # the second failure settles the class (FR-012b)
STATES = ("settled", "failed")
REASONS = ("owner", "closed", "failures", "shape", "workflow-held",
           "precondition")


def _h(*parts):
    return hashlib.sha256("\0".join(str(p) for p in parts).encode("utf-8")
                          ).hexdigest()[:16]


def class_location(resolved):
    """The class's location: the step when resolved, else the job, else the
    file. A step without a job is never kept (it is not a valid location)."""
    file_ = resolved.get("file")
    job = resolved.get("job")
    step = resolved.get("step") if job else None
    return {"file": file_, "job": job, "step": step}


def class_key(rule_id, location):
    return _h(rule_id, location.get("file") or "", location.get("job") or "",
              location.get("step") or "")


def fingerprint(count, newest, oldest):
    return _h(count, newest, oldest)


def group(alerts):
    """Classes from `[{rule_id, location, created_at, message}]` (one per
    open, unmatched alert; no number). Sorted by class_key."""
    by_key = {}
    for a in alerts:
        loc = class_location(a["location"])
        key = class_key(a["rule_id"], loc)
        c = by_key.setdefault(key, {"class_key": key, "rule_id": a["rule_id"],
                                    "location": loc, "count": 0,
                                    "message": a.get("message", ""),
                                    "_times": []})
        c["count"] += 1
        c["_times"].append(a["created_at"])
    out = []
    for key in sorted(by_key):
        c = by_key[key]
        times = sorted(c.pop("_times"))
        c["oldest_created_at"] = times[0]
        c["fingerprint"] = fingerprint(c["count"], times[-1], times[0])
        out.append(c)
    return out


RECORD_UNREADABLE = "the record is not an object with a `classes` array"


def empty_record():
    return {"classes": []}


def _entry_ok(e):
    """One record entry's shape (T-MF120): `failures` a real non-negative
    int (never a bool, float or string), and `settled_at` and `reason`,
    when present, strings."""
    return (isinstance(e, dict)
            and {"class_key", "fingerprint", "state", "failures",
                 "settled_at", "reason"} >= set(e)
            and {"class_key", "fingerprint", "state", "failures"} <= set(e)
            and e["state"] in STATES
            and type(e["failures"]) is int and e["failures"] >= 0
            and all(type(e[k]) is str for k in ("settled_at", "reason")
                    if k in e))


def read_record(data, dropped=None):
    """A valid record, or empty_record() when `data` is not one (a damaged
    record settles nothing). An entry of the wrong shape is dropped and
    named in `dropped` (a list the caller reports, T-MF120); so is a record
    whose top level is not `{"classes": [...]}` (T-MF129), which the caller
    must treat as unreadable (RECORD_UNREADABLE is then in `dropped`)."""
    dropped = [] if dropped is None else dropped
    if not isinstance(data, dict) or set(data) != {"classes"} \
            or not isinstance(data["classes"], list):
        dropped.append(RECORD_UNREADABLE)
        return empty_record()
    keep = []
    for n, e in enumerate(data["classes"]):
        if _entry_ok(e):
            keep.append(e)
        else:
            dropped.append("record entry {0} is malformed".format(n))
    return {"classes": keep}


def _entry(record, key, fp):
    """The record entry for the class under this fingerprint, else None
    (an entry under another fingerprint no longer applies)."""
    for e in record["classes"]:
        if e["class_key"] == key and e["fingerprint"] == fp:
            return e
    return None


def select(classes, record, open_proposals=(), closed_drafts=(), cap=CAP):
    """(selected, skipped, record). `open_proposals` are (class_key,
    fingerprint) of open drafts: one skips its class only while the class's
    fingerprint is still the one the draft was written for, so a draft left
    open on a class that has since changed does not block the changed class
    (T-MF84). `closed_drafts` are (class_key, fingerprint) of owner-closed
    drafts, recorded settled (reason `closed`). Order: never-seen first,
    then classes with one recorded failure, each by oldest alert
    ascending."""
    record = {"classes": [dict(e) for e in record["classes"]]}
    live = {(c["class_key"], c["fingerprint"]) for c in classes}
    for key, fp in closed_drafts:
        # A draft closed under an older fingerprint no longer applies: the
        # class changed, and its newer entry must stay. Under the live
        # fingerprint the close settles the class, keeping the entry's
        # failure count (a retry draft closed after one failure still
        # settles); only entries of this class under this fingerprint go.
        if (key, fp) not in live:
            continue
        cur = _entry(record, key, fp)
        if cur is not None and cur["state"] == "settled":
            continue
        record["classes"] = [e for e in record["classes"] if e is not cur]
        record["classes"].append({
            "class_key": key, "fingerprint": fp, "state": "settled",
            "failures": cur["failures"] if cur else 0, "settled_at": "",
            "reason": "closed"})
    skipped = {"cap": 0, "settled": 0, "open_proposal": 0}
    fresh, retry = [], []
    opened = {(key, fp) for key, fp in open_proposals}  # once (T-MF85)
    for c in classes:
        e = _entry(record, c["class_key"], c["fingerprint"])
        if (c["class_key"], c["fingerprint"]) in opened:
            skipped["open_proposal"] += 1
        elif e is not None and e["state"] == "settled":
            skipped["settled"] += 1
        elif e is not None:
            retry.append(c)
        else:
            fresh.append(c)
    order = lambda c: (c["oldest_created_at"], c["class_key"])  # noqa: E731
    ranked = sorted(fresh, key=order) + sorted(retry, key=order)
    selected = ranked[:cap]
    skipped["cap"] = len(ranked) - len(selected)
    return selected, skipped, record


def apply_outcome(record, key, fp, outcome, now=""):
    """The record after one class's outcome. `outcome` is "failure" (model
    call failed or output unparseable: first -> failed, second -> settled),
    or "settle:<reason>" (shape refusal, workflow-held, precondition,
    needs-owner: settled at once). Any other outcome changes nothing, and
    no outcome changes a class already settled under this fingerprint."""
    out = {"classes": [dict(e) for e in record["classes"]
                       if not (e["class_key"] == key
                               and e["fingerprint"] != fp)]}
    cur = _entry(out, key, fp)
    rest = [e for e in out["classes"] if e is not cur]
    if cur is not None and cur["state"] == "settled":
        # T-MF121/T-MF131: no outcome (a failure or a settle:<reason>)
        # reopens, re-dates or re-reasons a settled class; its reason and
        # settled_at stay as they were.
        return {"classes": [dict(e) for e in record["classes"]]}
    if outcome == "failure":
        failures = (cur["failures"] if cur else 0) + 1
        state = "settled" if failures >= FAILURE_LIMIT else "failed"
        entry = {"class_key": key, "fingerprint": fp, "state": state,
                 "failures": failures, "settled_at": now if state ==
                 "settled" else "", "reason": "failures" if state ==
                 "settled" else ""}
    elif outcome.startswith("settle:") and outcome[7:] in REASONS:
        entry = {"class_key": key, "fingerprint": fp, "state": "settled",
                 "failures": cur["failures"] if cur else 0,
                 "settled_at": now, "reason": outcome[7:]}
    else:
        return out
    return {"classes": rest + [entry]}


def prune(record, classes):
    """Drop entries for a class that no longer exists or whose fingerprint
    changed, so a changed class is diagnosed again (FR-012a)."""
    live = {(c["class_key"], c["fingerprint"]) for c in classes}
    return {"classes": [e for e in record["classes"]
                        if (e["class_key"], e["fingerprint"]) in live]}

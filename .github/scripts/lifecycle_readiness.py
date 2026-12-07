#!/usr/bin/env python3
"""Lifecycle review gate readiness (specs/062-lifecycle-review-gate,
contracts/readiness-and-merge.md, data-model.md "Readiness Decision").

WHY THIS EXISTS
---------------
A lifecycle PR may sit at `stage: "review"` while it is not actually safe
to review yet — a check still running, a merge conflict, or a round that
already reviewed this exact head SHA. Every condition is re-derived
against the PR's exact head SHA, fetched fresh at evaluation time — never
a value an earlier step captured, mirroring board_readiness.py's own
freshness guarantee.

`evaluate_from_snapshot()` is the pure decision, fixturable without a live
`gh` call; `evaluate()` is the runtime wrapper that fetches the snapshot.
"""
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import board_readiness  # noqa: E402

CONDITIONS = ("checks_green", "gate_suite_green", "mergeable",
              "not_yet_reviewed", "kill_switch_clear")


# The commit-status context this gate itself posts on the PR head
# (lifecycle-review-gate.yml's `-f context=` writes). It is this gate's
# own output from an earlier round, never an input to whether a round
# may start: counting it made an inconclusive round's `error` status
# stand every later run down on that head for good.
OWN_STATUS_CONTEXT = "lifecycle-review-gate"


def _checks_green(rollup):
    """board_readiness.py's own _checks_green, called rather than copied
    (#889): an empty rollup is not green, and every check's newest result
    must have reached a terminal, non-failing state. This gate's own
    status (OWN_STATUS_CONTEXT) is left out before either test, so it can
    neither block a round nor stand in for a real check on an otherwise
    empty rollup."""
    return board_readiness.checks_green(
        [e for e in rollup if e.get("context") != OWN_STATUS_CONTEXT])


def _gate_suite_green(rollup):
    """board_readiness.py's own _gate_suite_green, called rather than
    copied (T006, #889): a CheckRun's own `name` is its job id ("lint"),
    never the workflow's display name, which only ever shows up in
    `workflowName`, and only the lint job's newest result counts."""
    return board_readiness.gate_suite_green(rollup)


def _gate_suite_pending(rollup, now=None):
    """board_readiness.py's own _gate_suite_pending, called rather than
    copied (code review of #1233): lint-workflows' units are in the rollup
    but its `lint` aggregate has not reported yet, which GitHub clears on
    its own once it queues the aggregate -- bounded by
    board_readiness.AGGREGATE_PENDING_MAX_SECONDS."""
    return board_readiness.gate_suite_pending(rollup, now)


def _pending(decision, conditions):
    """True when the lint aggregate not having reported yet is the only
    unmet condition among `conditions`: the not-ready verdict clears on its
    own, so a caller waits for a later run rather than record it as a
    stand-down (code review of #1233). Any other unmet condition makes the
    verdict durable, as board_readiness.py's unmet_class does."""
    return (decision["gate_suite_pending"] and not decision["gate_suite_green"]
            and all(decision[c] for c in conditions if c != "gate_suite_green"))


def evaluate_from_snapshot(snapshot, review_gate, kill_switch_paused, now=None):
    """snapshot: {"headRefOid": str, "statusCheckRollup": [...],
    "mergeable": str} -- the `gh pr view --json
    headRefOid,statusCheckRollup,mergeable,mergeStateStatus` shape, fetched
    fresh by the caller. review_gate: the spec-meta.json review_gate
    object (or None/{} before any round has run). Returns the
    ReadinessDecision dict (data-model.md), five conditions evaluated in
    order, unmet_reason naming the first failing condition's own name.
    "pending" is true when the only unmet condition is the lint aggregate
    not having reported yet (_pending): self-clearing, never a stand-down.
    `now` (ISO 8601, default the current time) bounds that hold."""
    head_sha = snapshot.get("headRefOid")
    rollup = snapshot.get("statusCheckRollup") or []
    review_gate = review_gate or {}

    checks_green = _checks_green(rollup)
    gate_suite_green = _gate_suite_green(rollup)
    gate_suite_pending = (checks_green and not gate_suite_green
                          and _gate_suite_pending(rollup, now))
    mergeable = snapshot.get("mergeable") == "MERGEABLE"
    not_yet_reviewed = review_gate.get("head_sha") != head_sha
    kill_switch_clear = not kill_switch_paused

    ready = (checks_green and gate_suite_green and mergeable
             and not_yet_reviewed and kill_switch_clear)

    unmet_reason = None
    if not checks_green:
        unmet_reason = "checks_green"
    elif not gate_suite_green:
        unmet_reason = "gate_suite_green"
    elif not mergeable:
        unmet_reason = "mergeable"
    elif not not_yet_reviewed:
        unmet_reason = "not_yet_reviewed"
    elif not kill_switch_clear:
        unmet_reason = "kill_switch_clear"

    decision = {
        "head_sha": head_sha,
        "checks_green": checks_green,
        "gate_suite_green": gate_suite_green,
        "gate_suite_pending": gate_suite_pending,
        "mergeable": mergeable,
        "not_yet_reviewed": not_yet_reviewed,
        "kill_switch_clear": kill_switch_clear,
        "ready": ready,
        "unmet_reason": unmet_reason,
    }
    decision["pending"] = _pending(decision, CONDITIONS)
    return decision


# The conditions the workflow's `select` job applies to each candidate,
# oldest first, so an older PR that is not ready yet does not stand the
# whole run down while a younger, ready one waits (#889). Only the
# conditions that are facts about the PR's current head are here:
# not_yet_reviewed is select's own marker filter already (with the
# not-converging re-arm rule this module does not know), and
# kill_switch_clear is every job's own `if:`. The `readiness` job still
# evaluates all five on a fresh snapshot, and stays the last word before a
# review, so a PR whose checks change between select and readiness is
# still stood down there.
SELECT_CONDITIONS = ("checks_green", "gate_suite_green", "mergeable")


def select_prefilter(snapshot, now=None):
    """select's per-candidate check: evaluate_from_snapshot() restricted to
    SELECT_CONDITIONS, so the rules keep one home. Returns {"ready": bool,
    "unmet_reason": the first unmet SELECT_CONDITIONS name or None,
    "pending": the lint aggregate not having reported yet is the only unmet
    SELECT_CONDITIONS condition (_pending)}."""
    decision = evaluate_from_snapshot(snapshot, None, False, now)
    unmet = next((c for c in SELECT_CONDITIONS if not decision[c]), None)
    return {"ready": unmet is None, "unmet_reason": unmet,
            "pending": _pending(decision, SELECT_CONDITIONS)}


# Owner decision, 2026-12-04: the gate reviews up to this many ready PRs
# per scheduled run, each in its own per-PR run (lifecycle-review-gate.yml's
# `fan-out` job). The workflow's LIFECYCLE_REVIEW_BATCH_SIZE picks the
# count; this is the cap it may not exceed, since every extra PR is one
# more concurrent reviewer agent in the shared usage window.
MAX_BATCH_SIZE = 3


def select_batch(candidates, limit, now=None, in_flight=0):
    """select's whole choice, given every candidate that passed its marker,
    buildable-task and re-arm filters. candidates: [{"number": int,
    "created": ISO 8601, "snapshot": the `gh pr view --json
    headRefOid,statusCheckRollup,mergeable,mergeStateStatus` shape, or None
    when it could not be read, "active": true when a per-PR run of this
    gate is already queued or running for it}]. limit: 1..MAX_BATCH_SIZE.
    in_flight: how many per-PR runs of this gate are queued or running,
    for any PR -- a PR whose round is in flight can still be filtered out
    before it becomes a candidate (its fold commit adds unchecked tasks,
    or its marker already names its head), and its run still takes a
    place (code review of #1551); select passes `limit` itself when it
    could not list the runs, so nothing is dispatched blind.

    Oldest first (created, then number), each PR at most once: the first
    candidates select_prefilter() accepts are selected, up to `limit` less
    the number of active candidates, so `limit` bounds the per-PR rounds in
    flight at once, not only the ones this run adds (a round outlasts the
    schedule's interval). An active candidate is skipped (its run will
    record the round; picking it again would only queue a duplicate behind
    it). A ready candidate past the free slots is skipped as "over-batch"
    and is never the fallback. A candidate whose snapshot
    could not be read, or that is not ready, is skipped and may become the
    fallback; one whose only unmet condition is the pending lint aggregate
    is skipped and never the fallback (code review of #1233). When nothing
    is ready and a slot is free, the oldest fallback alone is selected, so
    `readiness` posts its unmet condition (spec 062 US1 scenario 4, #889);
    with every slot taken by active runs nothing is, since a fallback PR
    that turns green before its per-PR run re-selects it would start one
    reviewer more than `limit` (code review of #1551).

    Returns {"selected": [numbers, oldest first], "fallback": bool,
    "passed_over": [{"number": int, "reason": str}]}."""
    if isinstance(limit, bool) or not isinstance(limit, int) \
            or not 1 <= limit <= MAX_BATCH_SIZE:
        raise ValueError("batch size must be an integer from 1 to {0}, got {1!r}".format(
            MAX_BATCH_SIZE, limit))
    seen = set()
    ordered = []
    for cand in sorted(candidates, key=lambda c: (c.get("created") or "", int(c["number"]))):
        number = int(cand["number"])
        if number in seen:
            continue
        seen.add(number)
        ordered.append(dict(cand, number=number))

    if isinstance(in_flight, bool) or not isinstance(in_flight, int) or in_flight < 0:
        raise ValueError("in_flight must be a non-negative integer, got {0!r}".format(in_flight))
    slots = limit - max(in_flight, sum(1 for cand in ordered if cand.get("active")))
    selected, passed_over, fallback, ready_seen = [], [], None, False
    for cand in ordered:
        number = cand["number"]
        if cand.get("active"):
            passed_over.append({"number": number, "reason": "active"})
            continue
        if cand.get("snapshot") is None:
            passed_over.append({"number": number, "reason": "unreadable"})
            fallback = number if fallback is None else fallback
            continue
        prefilter = select_prefilter(cand["snapshot"], now)
        if not prefilter["ready"]:
            if prefilter["pending"]:
                passed_over.append({"number": number, "reason": "pending"})
                continue
            passed_over.append({"number": number,
                            "reason": "unmet:" + (prefilter["unmet_reason"] or "unknown")})
            fallback = number if fallback is None else fallback
            continue
        ready_seen = True
        if len(selected) < slots:
            selected.append(number)
        else:
            passed_over.append({"number": number, "reason": "over-batch"})
    if not ready_seen and fallback is not None and slots > 0:
        return {"selected": [fallback], "fallback": True, "passed_over": passed_over}
    return {"selected": selected, "fallback": False, "passed_over": passed_over}


def evaluate(pr_number, review_gate, kill_switch_paused):
    """Runtime entry point: `gh pr view <pr_number> --json
    headRefOid,statusCheckRollup,mergeable,mergeStateStatus`, fresh at this
    exact moment."""
    proc = subprocess.run(
        ["gh", "pr", "view", str(pr_number), "--json",
         "headRefOid,statusCheckRollup,mergeable,mergeStateStatus"],
        capture_output=True, text=True, check=True)
    snapshot = json.loads(proc.stdout)
    return evaluate_from_snapshot(snapshot, review_gate, kill_switch_paused)


def main():
    """With --select, reads a bare `gh pr view --json
    headRefOid,statusCheckRollup,mergeable,mergeStateStatus` snapshot from
    stdin and prints select_prefilter() as JSON. With --select-batch, reads
    {"candidates": [...], "limit": int, "now": ISO 8601 (optional),
    "in_flight": int (optional, default 0)} and
    prints select_batch() as JSON. Otherwise reads
    {"snapshot": {...}, "review_gate": {...}|null, "kill_switch_paused":
    bool, "now": ISO 8601 (optional)} from stdin, prints the
    ReadinessDecision as JSON."""
    if sys.argv[1:] == ["--select"]:
        print(json.dumps(select_prefilter(json.load(sys.stdin))))
        return
    if sys.argv[1:] == ["--select-batch"]:
        payload = json.load(sys.stdin)
        try:
            print(json.dumps(select_batch(payload["candidates"], payload["limit"],
                                          payload.get("now"),
                                          payload.get("in_flight", 0))))
        except ValueError as exc:
            sys.exit("lifecycle_readiness.py --select-batch: {0}".format(exc))
        return
    if sys.argv[1:]:
        sys.exit("usage: lifecycle_readiness.py [--select | --select-batch] < payload.json")
    payload = json.load(sys.stdin)
    decision = evaluate_from_snapshot(
        payload["snapshot"], payload.get("review_gate"),
        payload["kill_switch_paused"], payload.get("now"))
    print(json.dumps(decision))


if __name__ == "__main__":
    main()

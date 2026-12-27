#!/usr/bin/env python3
"""Board loop readiness (specs/057-autonomous-board-loop,
contracts/readiness-report.md, data-model.md "Readiness Decision").

WHY THIS EXISTS
---------------
Readiness may report a PR ready, but the readiness job never merges,
approves, or enables auto-merge (FR-068) -- readiness is a report, not an
action; the loop's own merge, if any, is board-loop.yml's separate `merge`
job (spec 115). Every condition is re-derived against the PR's exact head
SHA, fetched fresh at evaluation time (FR-036) -- never a value this run
captured earlier, since a check that completed against an earlier push
must never be read as covering a later one (FR-037).

`evaluate_from_snapshot()` is the pure decision, fixturable without a live
`gh` call; board-loop.yml's readiness job fetches the snapshot and calls it
(there is no other runtime entry point; specs/130 MF007).
"""
import json
import re
import sys

CONDITIONS = ("checks_green", "gate_suite_green", "reviewed_head_matches",
              "zero_open_findings", "backstop_holds", "kill_switch_clear")

# A commit SHA as the marker records it: the full 40 hex.
_HEX40_RE = re.compile(r"[0-9a-fA-F]{40}")


GREEN_STATES = ("SUCCESS", "NEUTRAL", "SKIPPED")


# A GitHub Actions check run's `detailsUrl`: .../actions/runs/<run id>/job/<job id>.
_RUN_ID_RE = re.compile(r"/actions/runs/(\d+)(?:/|$)")


def _check_key(entry):
    """One check's identity within a rollup: a commit status by its
    context, a check run by its workflow run (the run id in its
    `detailsUrl`) and job name. Every attempt of one workflow run shares
    the run id, so a re-run supersedes the attempt it re-ran. A separate
    run of the same workflow on the same head is a different check (code
    review of #1226, pass 3): wing-commander-9-pr-conversation.yml runs
    once per review and once per review comment on the PR's head, and a
    bot review's skipped run must never hide a human review's failed one.
    None for an entry that names neither, or a check run with no workflow
    or no run id (another app's check, where a shared job name proves
    nothing): it is never merged with another."""
    if entry.get("context"):
        return ("status", entry["context"])
    run = _RUN_ID_RE.search(entry.get("detailsUrl") or "")
    if entry.get("name") and entry.get("workflowName") and run:
        return ("check", entry["workflowName"], run.group(1), entry["name"])
    return None


def _real_time(value):
    """A timestamp, or None for a missing one or gh's zero time
    ("0001-01-01T00:00:00Z": gh writes an unset time as Go's zero value
    rather than leaving the key out)."""
    if not value or str(value).startswith("0001-"):
        return None
    return value


def _started(entry):
    """When an entry's result began: its `startedAt`, or None while it has
    not started (a run still queued). An entry that concluded without ever
    starting -- a job cancelled while it was still queued -- takes its
    `completedAt` instead, so a re-run that started after it can still set
    it aside (code review of #1226, pass 3)."""
    started = _real_time(entry.get("startedAt"))
    if started is None and _entry_state(entry) not in NOT_CONCLUDED_STATES:
        started = _real_time(entry.get("completedAt"))
    return started


def latest_per_check(rollup):
    """The rollup without each check's superseded results (#889, found by
    the code review of #1196). One check can report more than once on the
    same head when a run is re-run: only the newest attempt describes the
    head, so an entry is dropped when another entry of the same check
    (_check_key: the same workflow run and job) started strictly later. An
    entry that has not started (no `startedAt`, or gh's zero time: a run
    still queued) is never dropped and never drops another, so a result is
    only ever set aside for one that provably came after it. The order of
    what is kept is unchanged."""
    rollup = list(rollup or [])
    newest = {}
    for entry in rollup:
        key, started = _check_key(entry), _started(entry)
        if key is not None and started and started > newest.get(key, ""):
            newest[key] = started
    return [entry for entry in rollup
            if (_check_key(entry) is None or not _started(entry)
                or _started(entry) >= newest[_check_key(entry)])
            and not _cancelled_by_later_run(entry, rollup)]


# contracts/lint-workflow-layout.md item 1 (specs/129-parallel-pr-lint):
# the workflow's name, pinned there and by Gate 174.
LINT_WORKFLOW_NAME = "lint · workflows"


def is_gate_suite_workflow(workflow_name):
    """The one matcher for "this is the gate suite's workflow"
    (lint-workflows.yml, LINT_WORKFLOW_NAME), so no two readers can
    disagree on a name variant (code review of #1233): a loose
    substring match read `lint-workflows` as green where an exact one
    read it as never-ran. Every reader of the gate suite in a rollup --
    this module's green, pending and cancelled-run readers,
    lifecycle_readiness, lifecycle_merge_preconditions, board_merge and
    wc_merge_evidence -- reaches it through this function;
    verify-board-readiness.py fails on a second matcher."""
    return (workflow_name or "").strip().lower() == LINT_WORKFLOW_NAME.lower()


def _cancelled_by_later_run(entry, rollup):
    """A cancelled check run whose job a later, separate run of the same
    workflow ran again on the head (code review of #1226, pass 4): a PR
    closed and reopened while lint-workflows runs has its in-flight run
    cancelled by its cancel-in-progress group, and the reopened run on
    the same head decides the check. Only a stopped entry is set aside
    this way -- a failure still needs a later attempt of its own run
    (_check_key) -- and never for a skipped run, which did not run the
    job and so decides nothing. Only the gate suite's workflow
    (is_gate_suite_workflow) qualifies (code review of #1226, pass 5):
    its every run on a head checks that same head, so a later run redoes
    the cancelled one's work. A run of another workflow carries its own
    event -- wing-commander-9-pr-conversation.yml's per-PR group cancels a
    pending run's classify-and-announce when a third review arrives, and
    the later run answers a different request, never the dropped one."""
    if entry.get("context"):
        return False
    if not is_gate_suite_workflow(entry.get("workflowName")):
        return False
    key, started = _check_key(entry), _started(entry)
    if key is None or not started:
        return False
    if _entry_state(entry) not in STOPPED_STATES:
        # The always() `lint` aggregate of a run that was cancelled
        # concludes FAILURE, not CANCELLED (#889, found by the code review
        # of #1233, round 7). It is set aside only when it is that: the
        # aggregate job, with a cancelled unit of its own run beside it.
        if not (_entry_state(entry) == "FAILURE" and key[3] == "lint"
                and any(_check_key(o) is not None and _check_key(o)[:3] == key[:3]
                        and _entry_state(o) in STOPPED_STATES for o in rollup)):
            return False
    for other in rollup:
        other_key, other_started = _check_key(other), _started(other)
        if (other_key is not None and other_key[1] == key[1]
                and other_key[3] == key[3] and other_key[2] != key[2]
                and other_started and other_started > started
                and _entry_state(other) != "SKIPPED"):
            return True
    return False


def _checks_green(rollup):
    """FR-036/FR-037: an empty rollup is not green (a docs-only PR with no
    triggered checks is never reported ready), and every check's newest
    result (latest_per_check) must have reached a terminal, non-failing
    state. Freshness (FR-036) comes from
    the caller fetching `headRefOid` and `statusCheckRollup` together in
    one `gh pr view` call, never a value this run captured earlier --
    `gh` does not expose a per-entry commit SHA to re-check here
    (confirmed against both CheckRun and legacy StatusContext shapes,
    neither of which carries one), so there is nothing for this function
    itself to re-verify per entry; a caller that assembles a snapshot from
    more than one fetch breaks that guarantee with no code-level check to
    catch it."""
    rollup = latest_per_check(rollup)
    if not rollup:
        return False
    return all(_entry_state(entry) in GREEN_STATES for entry in rollup)


def _gate_suite_green(rollup):
    """research.md D13: read from the lint-workflows entry within the same
    fresh rollup, never a second local re-run. A CheckRun's own `name` is
    its job id ("lint"), never the workflow's name -- lint-workflows.yml's
    display name ("lint · workflows") only ever shows up in
    `workflowName` -- so both are checked together to find the right job
    among any repository's same-named jobs, rather than a `name` guess
    that never matches a real rollup entry. Only the lint job's newest
    result counts (latest_per_check)."""
    # specs/144-exact-head-evidence C2: a SKIPPED `lint` aggregate did not
    # run the suite, so it is passed over, never read as green. Green needs
    # every remaining lint entry SUCCESS or NEUTRAL; with none remaining,
    # the suite's own units decide (below).
    # SKIPPED entries are dropped BEFORE latest_per_check, so a newer
    # SKIPPED re-run never supersedes an earlier real result.
    # Only SKIPPED `lint` entries are dropped; every other unit stays in the
    # rollup so latest_per_check still sees a cancelled unit beside an
    # aggregate FAILURE (round 3).
    unskipped = [entry for entry in rollup
                 if not (_entry_state(entry) == "SKIPPED"
                         and (entry.get("name") or entry.get("context") or "") == "lint")]
    newest = latest_per_check(unskipped)
    lint = [entry for entry in newest
            if (entry.get("name") or entry.get("context") or "") == "lint"
            and is_gate_suite_workflow(entry.get("workflowName"))]
    if lint:
        return all(_entry_state(e) in ("SUCCESS", "NEUTRAL") for e in lint)
    if not any(_entry_state(e) == "SKIPPED"
               and (e.get("name") or e.get("context") or "") == "lint"
               and is_gate_suite_workflow(e.get("workflowName")) for e in rollup):
        # No `lint` entry at all: never green (a missing or not-yet-queued
        # aggregate is _gate_suite_pending's to tell apart).
        return False
    # Only SKIPPED `lint` entries were there: the units the aggregate `needs`
    # (lint-shard-*, harness tests) decide, as their real results, never as
    # a SKIPPED one (round 5: a SKIPPED-only aggregate beside green shards
    # was green before C2 and must stay so). A SKIPPED unit ran nothing and
    # is passed over; `names & release tags` is not a unit -- it runs on the
    # off-default dispatch whose SKIPPED aggregate and units C2 ignores, so
    # counting it would re-admit that run. At least one shard must have run.
    # SKIPPED units are dropped before latest_per_check, as `lint` is above,
    # so a newer SKIPPED attempt never supersedes a unit's real failure.
    units = [entry for entry in latest_per_check(
                 [e for e in unskipped
                  if not (_entry_state(e) == "SKIPPED"
                          and _is_suite_unit(e.get("name") or e.get("context") or ""))])
             if is_gate_suite_workflow(entry.get("workflowName"))
             and _is_suite_unit(entry.get("name") or entry.get("context") or "")]
    return (any((e.get("name") or e.get("context") or "").startswith(SUITE_SHARD_PREFIX)
                for e in units)
            and all(_entry_state(e) in ("SUCCESS", "NEUTRAL") for e in units))


# lint-workflows.yml's `lint` aggregate `needs`: its lint-shard-N jobs and
# its harness tests job (job id harness-tests, check name "harness tests").
SUITE_SHARD_PREFIX = "lint-shard-"
SUITE_OTHER_UNITS = ("harness tests", "harness-tests")


def _is_suite_unit(name):
    return name.startswith(SUITE_SHARD_PREFIX) or name in SUITE_OTHER_UNITS


# How long after its last unit concluded a missing `lint` aggregate still
# counts as GitHub being slow to queue it. Past this the run was cancelled
# or lost, and the verdict is a durable not-ready (code review of #1233).
AGGREGATE_PENDING_MAX_SECONDS = 15 * 60


def _parse_ts(value):
    import datetime
    try:
        parsed = datetime.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=datetime.timezone.utc)
    return parsed


def _pending_expired(lint_entries, now):
    """True when the newest `completedAt` among the lint entries is older
    than AGGREGATE_PENDING_MAX_SECONDS. An entry with no usable timestamp
    gives no evidence of age, so the hold stays (the pre-bound behaviour)."""
    import datetime
    stamps = [_parse_ts(e.get("completedAt")) for e in lint_entries]
    stamps = [s for s in stamps if s is not None]
    if not stamps:
        return False
    current = _parse_ts(now) if now else datetime.datetime.now(datetime.timezone.utc)
    if current is None:
        return False
    return (current - max(stamps)).total_seconds() > AGGREGATE_PENDING_MAX_SECONDS


def _gate_suite_pending(rollup, now=None):
    """specs/129-parallel-pr-lint: lint-workflows ran on this head (one of
    its units is in the rollup) but its `lint` aggregate has not reported.
    GitHub creates a job's check run only once every job it `needs` has
    finished, so between the last unit concluding and the aggregate being
    queued the rollup holds green units and no `lint` at all. That clears
    on its own within seconds. A rollup with no lint-workflows entry at all
    is the workflow never running (a PR outside its paths: code review of
    #1010), which does not."""
    lint_entries = [e for e in rollup if is_gate_suite_workflow(e.get("workflowName"))]
    return (bool(lint_entries)
            and not any((e.get("name") or e.get("context") or "") == "lint"
                        for e in lint_entries)
            and not _pending_expired(lint_entries, now))


# Public names for the merge-evidence audit (specs/125-merge-evidence-audit,
# FR-008): it calls the "every status counts" rule, never copies it.
checks_green = _checks_green
gate_suite_green = _gate_suite_green
# lifecycle_readiness.py's pending state calls this one (code review of #1233).
gate_suite_pending = _gate_suite_pending

# A legacy StatusContext carries `state` (PENDING/EXPECTED); an Actions
# CheckRun that has not concluded carries `status` (QUEUED/IN_PROGRESS/
# WAITING/REQUESTED/PENDING) with an empty `conclusion` and no `state`.
NOT_CONCLUDED_STATES = ("QUEUED", "IN_PROGRESS", "WAITING", "REQUESTED", "PENDING", "EXPECTED")

# A check whose run was stopped before it reached a result on the head
# being judged: a re-run of an older head's run in a cancel-in-progress
# group (lint-workflows.yml's since #1196), or a person. (A newer push
# cancels the older head's run, which is never in the new head's rollup.)
# It is not green, so nothing is ready or merges on it, but it is not a
# failure either: a re-run, or the run a newer push starts, decides the
# check. So it makes a not-ready record self-clearing, never durable (#889).
STOPPED_STATES = ("CANCELLED",)


def _entry_state(entry):
    """A rollup entry's state: a concluded CheckRun's `conclusion`, a
    StatusContext's `state`, else a not-yet-concluded CheckRun's `status`."""
    return (entry.get("state") or entry.get("conclusion") or entry.get("status") or "").upper()


def _unmet_class(rollup, checks_green):
    """specs/093-not-ready-board-release contracts/not-ready-hold.md,
    research.md D2: "self-clearing" when every check's newest result
    (latest_per_check) is either green (SUCCESS/NEUTRAL/SKIPPED), not yet
    concluded, or stopped before it concluded (STOPPED_STATES: CANCELLED),
    and at least one is not green (checks_green false because something has
    not finished, not because anything failed) -- "durable"
    otherwise (a terminal failing check state, an empty rollup, or an
    unmet reason that is not about checks_green at all: gate_suite_green,
    zero_open_findings, backstop_holds, kill_switch_clear). FR-005: derived
    only from the rollup's own per-entry states, never from an agent's
    reading of them. The class of the checks alone: evaluate_from_snapshot()
    makes the record durable whenever a non-check condition (open findings,
    a breached backstop, the kill switch) is also unmet. (A paused loop
    writes no record at all -- FR-006 is the workflow's kill-switch gating,
    research.md D9.)"""
    if checks_green:
        return "durable"
    full = list(rollup or [])
    rollup = latest_per_check(full)
    if not rollup:
        return "durable"
    for entry in rollup:
        state = _entry_state(entry)
        if (state not in GREEN_STATES and state not in NOT_CONCLUDED_STATES
                and state not in STOPPED_STATES):
            # A failure whose re-run (same _check_key) is still queued or
            # running will be decided by that re-run: self-clearing (#889,
            # found by the code review of #1226).
            key = _check_key(entry)
            if key is not None and any(
                    other is not entry and _check_key(other) == key
                    and _entry_state(other) in NOT_CONCLUDED_STATES
                    for other in full):
                continue
            return "durable"
    return "self-clearing"


def evaluate_from_snapshot(snapshot, open_in_scope_findings, backstop_holds,
                            kill_switch_paused, now=None, reviewed_head=None):
    """snapshot: {"headRefOid": str, "statusCheckRollup": [{"state"|
    "conclusion": str, "name"|"context": str, "workflowName": str}, ...]}
    -- the `gh pr view --json headRefOid,statusCheckRollup` shape, fetched
    fresh by the caller. Returns the ReadinessDecision dict
    (data-model.md), now including "unmet_class" (specs/093-not-ready-board-release):
    "self-clearing" | "durable" | None (when ready)."""
    head_sha = snapshot.get("headRefOid")
    rollup = snapshot.get("statusCheckRollup") or []

    checks_green = _checks_green(rollup)
    gate_suite_green = checks_green and _gate_suite_green(rollup)
    zero_open_findings = open_in_scope_findings == 0
    kill_switch_clear = not kill_switch_paused

    # Contract C1: only a review that covered this exact head counts. A
    # malformed or empty reviewed head reads as none found.
    reviewed = reviewed_head if (isinstance(reviewed_head, str)
                                 and _HEX40_RE.fullmatch(reviewed_head)) else None
    reviewed_head_matches = bool(
        reviewed and head_sha and reviewed.lower() == str(head_sha).lower())

    ready = (checks_green and gate_suite_green and reviewed_head_matches
             and zero_open_findings and backstop_holds and kill_switch_clear)

    unmet_reason = None
    unmet_class = None
    others_met = (checks_green and gate_suite_green and zero_open_findings
                  and backstop_holds and kill_switch_clear)
    if not ready and others_met:
        unmet_class = "head-moved"
        if reviewed:
            unmet_reason = ("the last converged review covered {0}, not head_sha {1}".format(
                reviewed, head_sha))
        else:
            unmet_reason = "no converged review found for head_sha {0}".format(head_sha)
    elif not ready:
        # Open findings, a breached backstop or the kill switch stay unmet
        # when the checks finish, so they are durable whatever the rollup
        # says.
        # The checks' own class, then the record's: the reason text below
        # reads the first, the record carries the second.
        checks_class = _unmet_class(rollup, checks_green)
        aggregate_pending = checks_green and _gate_suite_pending(rollup, now)
        if aggregate_pending:
            checks_class = "self-clearing"
        other_unmet = not (zero_open_findings and backstop_holds and kill_switch_clear)
        unmet_class = "durable" if other_unmet else checks_class
        if not checks_green or aggregate_pending:
            if aggregate_pending:
                unmet_reason = ("the lint-workflows units finished but the `lint` "
                                "aggregate has not reported yet on head_sha {0}".format(head_sha))
            elif not rollup:
                unmet_reason = "no checks reported on head_sha {0}".format(head_sha)
            elif checks_class == "self-clearing" and any(
                    _entry_state(entry) in STOPPED_STATES
                    for entry in latest_per_check(rollup)) and not any(
                    _entry_state(entry) in NOT_CONCLUDED_STATES
                    for entry in latest_per_check(rollup)):
                # A check's newest run was cancelled and nothing is still
                # running: nothing failed, but it will not finish on its
                # own. Say so, so nr_reason tells it from a run still going
                # (#889). A queued or running re-run reads as running.
                unmet_reason = ("a check was cancelled on head_sha {0} and has not been "
                                "re-run".format(head_sha))
            elif checks_class == "self-clearing":
                # Only running checks: say so, so FR-009's nr_reason tells a
                # pending outcome from a failed one on the same head.
                unmet_reason = "checks still running on head_sha {0}".format(head_sha)
            else:
                unmet_reason = "checks not green on head_sha {0} (stale or failing)".format(head_sha)
            # A condition no later run clears on its own is named too, so a
            # durable record never blames only a check that is still running.
            if not zero_open_findings:
                unmet_reason += "; {0} open in-scope finding(s)".format(open_in_scope_findings)
            if not backstop_holds:
                unmet_reason += "; the size-and-path backstop does not hold on the final diff"
            if not kill_switch_clear:
                unmet_reason += "; the kill switch is set"
        elif not gate_suite_green:
            unmet_reason = "the lint-workflows check is not green on head_sha {0}".format(head_sha)
        elif not zero_open_findings:
            unmet_reason = "{0} open in-scope finding(s)".format(open_in_scope_findings)
        elif not backstop_holds:
            unmet_reason = "the size-and-path backstop does not hold on the final diff"
        elif not kill_switch_clear:
            unmet_reason = "the kill switch is set"

    return {
        "head_sha": head_sha,
        "checks_green": checks_green,
        "gate_suite_green": gate_suite_green,
        "reviewed_head": reviewed,
        "reviewed_head_matches": reviewed_head_matches,
        "open_findings": open_in_scope_findings,
        "backstop_holds": backstop_holds,
        "ready": ready,
        "unmet_reason": unmet_reason,
        "unmet_class": unmet_class,
    }


def next_step_note(auto_merge_on, kill_switch_paused):
    """What happens to a PR the readiness report calls ready (specs/130
    FR-009, Story 3 scenarios 1, 2 and 4): the loop merges it, a human must,
    or the loop is stopped. Registered in board-fixed-messages.json as
    readiness-next-step; verify-board-message-parts.py checks each claim
    against the switch settings it is posted under."""
    # fixed-message: readiness-next-step (board-fixed-messages.json)
    if kill_switch_paused:
        return ("Next: the board loop is stopped by the kill switch, so "
                "nothing merges this PR until the switch is cleared; a "
                "maintainer may merge it.")
    if not auto_merge_on:
        return ("Next: the board loop's auto-merge is off, so this PR waits "
                "for a maintainer to merge it.")
    return ("Next: the board loop's merge job takes only the PR its own run "
            "readied, so no later run picks this one up; a maintainer may "
            "merge it.")


def main():
    """Reads {"snapshot": {...}, "open_in_scope_findings": int,
    "backstop_holds": bool, "kill_switch_paused": bool} from stdin, prints
    the ReadinessDecision as JSON."""
    payload = json.load(sys.stdin)
    decision = evaluate_from_snapshot(
        payload["snapshot"], payload["open_in_scope_findings"],
        payload["backstop_holds"], payload["kill_switch_paused"],
        reviewed_head=payload.get("reviewed_head"))
    print(json.dumps(decision))


if __name__ == "__main__":
    main()

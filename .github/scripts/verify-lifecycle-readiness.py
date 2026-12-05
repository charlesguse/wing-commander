#!/usr/bin/env python3
"""Gate — lifecycle_readiness.py's evaluate_from_snapshot() resolves every
FR-001/data-model.md "Readiness Decision" branch correctly
(specs/062-lifecycle-review-gate, contracts/readiness-and-merge.md).

WHY THIS EXISTS
---------------
Five conditions gate whether a lifecycle PR is reviewed at all: a check
that ran on a stale push, a merge conflict, or a round that already
reviewed this exact head SHA must never read as "ready" — that would
either waste a review on a PR nobody can merge yet, or skip re-review
after a genuine new push. This gate pins all six documented branches,
plus two cases for the gate's own commit status, which is never an
input to readiness; context_pin_problems() ties that status's name to
the workflow's own status writes
(mirroring verify-board-readiness.py's own EXPECTED_CASES shape).

Fixtures, each a checked-in snapshot under
.github/scripts/tests/lifecycle-readiness/<case>/case.json. Fails loudly,
not vacuously, if any fixture file is missing.

    python3 .github/scripts/verify-lifecycle-readiness.py
    python3 .github/scripts/verify-lifecycle-readiness.py --self-test
"""
import ast
import glob
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from lifecycle_readiness import (  # noqa: E402
    MAX_BATCH_SIZE, OWN_STATUS_CONTEXT, SELECT_CONDITIONS, evaluate_from_snapshot,
    select_batch, select_prefilter)
from wc_lifecycle_review_marker import self_test as _marker_self_test  # noqa: E402

FIXTURES_DIR = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "tests", "lifecycle-readiness")

WORKFLOW = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "..", "workflows",
    "lifecycle-review-gate.yml")
CONTEXT_WRITE_RE = re.compile(r'-f\s+context=["\']?([^"\'\s\\]+)')


def context_pin_problems(workflow_text):
    """Every commit status the workflow writes must use the context
    lifecycle_readiness.py filters out as the gate's own. A rename on one
    side only would silently bring back the deadlock the filter exists to
    prevent, with every snapshot fixture still green."""
    found = CONTEXT_WRITE_RE.findall(workflow_text)
    if not found:
        return ["no `-f context=` status write found in lifecycle-review-gate.yml"]
    return ["status write uses context {0!r}, but lifecycle_readiness."
            "OWN_STATUS_CONTEXT is {1!r}".format(c, OWN_STATUS_CONTEXT)
            for c in found if c != OWN_STATUS_CONTEXT]


# Code review of #1233: the workflow reads lifecycle_readiness's and
# lifecycle_merge_preconditions' `pending`, so a lint aggregate that has
# not reported yet is never posted as a stand-down.
_STAND_DOWN_IF = "steps.decide.outputs.ready == 'false'"
_PENDING_GUARD = "steps.decide.outputs.pending != 'true'"
_PENDING_READS = (
    ("select hands its choice to select_batch(), which reads `pending`",
     "lifecycle_readiness.py --select-batch"),
    ("readiness exposes `pending`", 'echo "pending=$pending" >> "$GITHUB_OUTPUT"'),
    ("the merge announcement reads the preconditions' `pending`",
     "PENDING: ${{ steps.preconditions.outputs.pending }}"),
)


def pending_wiring_problems(workflow_text):
    """Every step that posts readiness's not-ready verdict skips a pending
    one, and each caller reads `pending` at all."""
    problems = ["a step gated on `{0}` lacks `{1}`: a pending lint aggregate "
                "would be posted as a stand-down".format(_STAND_DOWN_IF, _PENDING_GUARD)
                for line in workflow_text.splitlines()
                if line.strip().startswith("if:") and _STAND_DOWN_IF in line
                and _PENDING_GUARD not in line]
    if not any(_STAND_DOWN_IF in line for line in workflow_text.splitlines()):
        problems.append("no step is gated on `{0}`".format(_STAND_DOWN_IF))
    problems += ["lifecycle-review-gate.yml: {0} is missing".format(what)
                 for what, text in _PENDING_READS if text not in workflow_text]
    return problems


# Owner decision, 2026-12-04 (review 2 or 3 PRs per run): one selecting
# run fans out one per-PR run per selected PR. Each fact below is what
# keeps two runs off the same PR, or keeps the batch inside its cap.
BATCH_SIZE_RE = re.compile(r"^\s+LIFECYCLE_REVIEW_BATCH_SIZE:\s*(\S+)\s*$", re.MULTILINE)
CONCURRENCY_GROUP_RE = re.compile(r"^concurrency:\n(?:\s*#.*\n)*\s+group:\s*(.+)$", re.MULTILINE)
RUN_NAME_RE = re.compile(r"^run-name:\s*(.+)$", re.MULTILINE)
PER_PR_TITLE = "lifecycle-review-gate PR #"
_BATCH_WIRING = (
    ("select parses per-PR run titles with the prefix run-name writes",
     '"{0}"*)'.format(PER_PR_TITLE)),
    ("select lists this workflow's own runs to find active per-PR runs",
     "actions/workflows/lifecycle-review-gate.yml/runs"),
    ("fan-out dispatches this workflow with the pr-number input",
     "gh workflow run lifecycle-review-gate.yml"),
    ("a per-PR run's select looks only at its own PR",
     '[ -z "$ONLY_PR" ] || [ "$number" = "$ONLY_PR" ] || continue'),
)


def batch_wiring_problems(workflow_text):
    """The fan-out's guarantees, read off the workflow: the batch size is an
    integer within MAX_BATCH_SIZE, the workflow-level concurrency group is
    keyed by the pr-number input (one round per PR, never a shared group
    that serialises every PR, nor none at all), run-name writes the title
    select parses back, and the select/fan-out wiring is present."""
    problems = []
    sizes = BATCH_SIZE_RE.findall(workflow_text)
    if len(sizes) != 1:
        problems.append("expected one LIFECYCLE_REVIEW_BATCH_SIZE, found {0}".format(len(sizes)))
    elif not sizes[0].isdigit() or not 1 <= int(sizes[0]) <= MAX_BATCH_SIZE:
        problems.append("LIFECYCLE_REVIEW_BATCH_SIZE is {0!r}, outside 1..{1} "
                        "(lifecycle_readiness.MAX_BATCH_SIZE)".format(sizes[0], MAX_BATCH_SIZE))
    group = CONCURRENCY_GROUP_RE.search(workflow_text)
    if not group or "inputs.pr-number" not in group.group(1) \
            or "wing-commander-lifecycle-review-gate-pr-{0}" not in group.group(1):
        problems.append("the workflow-level concurrency group is not keyed by "
                        "inputs.pr-number: two runs could review one PR at once, "
                        "or every PR would wait on one group")
    run_name = RUN_NAME_RE.search(workflow_text)
    if not run_name or "'{0}{{0}}'".format(PER_PR_TITLE) not in run_name.group(1) \
            or "inputs.pr-number" not in run_name.group(1):
        problems.append("run-name does not write {0!r} + the pr-number input, the "
                        "title select reads back to skip a PR already in a round".format(PER_PR_TITLE))
    problems += ["lifecycle-review-gate.yml: {0} is missing".format(what)
                 for what, text in _BATCH_WIRING if text not in workflow_text]
    return problems


LIFECYCLE_READINESS = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "lifecycle_readiness.py")
# The checks rules have one home, board_readiness.py (#889); a pasted copy
# brings these literals back (CLAUDE.md "Shared logic has exactly one home").
# Read from the module's syntax tree, so quote style or an `in` instead of
# `==` cannot hide one (code review of #1226, pass 3).
COPIED_RULE_LITERALS = ("SUCCESS", "NEUTRAL", "SKIPPED", "lint")
# Each wrapper's body is its docstring and one `return board_readiness.<fn>(...)`.
DELEGATES = {"_checks_green": "checks_green", "_gate_suite_green": "gate_suite_green",
             "_gate_suite_pending": "gate_suite_pending"}


def _docstring_nodes(tree):
    nodes = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            body = node.body
            if body and isinstance(body[0], ast.Expr) and isinstance(
                    getattr(body[0], "value", None), ast.Constant) and isinstance(
                    body[0].value.value, str):
                nodes.add(id(body[0].value))
    return nodes


def _delegates_only(func, target):
    body = list(func.body)
    if body and isinstance(body[0], ast.Expr) and isinstance(
            getattr(body[0], "value", None), ast.Constant):
        body = body[1:]
    if len(body) != 1 or not isinstance(body[0], ast.Return):
        return False
    call = body[0].value
    return (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
            and call.func.attr == target and isinstance(call.func.value, ast.Name)
            and call.func.value.id == "board_readiness")


def single_home_problems(source):
    """lifecycle_readiness.py calls board_readiness.py's checks rules
    rather than re-typing them (code review of #1226, passes 1 and 3)."""
    tree = ast.parse(source)
    docstrings = _docstring_nodes(tree)
    problems = ["lifecycle_readiness.py contains {0!r} (line {1}), a copy of a "
                "board_readiness.py checks rule".format(node.value, node.lineno)
                for node in ast.walk(tree)
                if isinstance(node, ast.Constant) and isinstance(node.value, str)
                and id(node) not in docstrings and node.value in COPIED_RULE_LITERALS]
    funcs = {node.name: node for node in tree.body if isinstance(node, ast.FunctionDef)}
    for name, target in sorted(DELEGATES.items()):
        if name not in funcs or not _delegates_only(funcs[name], target):
            problems.append("lifecycle_readiness.py's {0} is not just `return "
                            "board_readiness.{1}(...)`".format(name, target))
    return problems


EXPECTED_CASES = {
    "stale-check-summary", "no-checks", "not-mergeable",
    "already-reviewed-at-this-sha", "kill-switch-set", "all-clear",
    "own-status-error-ignored", "own-status-only",
    # specs/129-parallel-pr-lint: a cancelled run, and a failed shard under
    # a skipped aggregate, are both not-ready (see verify-board-readiness.py).
    "cancelled-run", "failed-unit-skipped-aggregate",
    # #889 (found by the code review of #1196): only each check's newest
    # result counts, for select_prefilter as for the full decision.
    "cancelled-superseded-ready", "cancelled-newest-not-ready",
    "cancelled-by-reopened-run-ready",
    # Code review of #1233: every unit green and no `lint` entry yet is
    # pending (self-clearing) only when it is the sole unmet condition and
    # inside board_readiness's hold bound.
    "aggregate-pending", "aggregate-pending-not-mergeable",
    "aggregate-pending-expired",
    # Code review of #1233: one matcher (board_readiness.is_gate_suite_workflow)
    # decides which entry is the gate suite; a name variant is not it.
    "lint-workflow-name-variant",
}


def _load(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def run():
    failures = 0

    if not os.path.isdir(FIXTURES_DIR):
        print("::error::verify-lifecycle-readiness: fixtures directory "
              "{0} does not exist.".format(FIXTURES_DIR))
        return 1

    cases_found = {
        os.path.basename(path)
        for path in glob.glob(os.path.join(FIXTURES_DIR, "*"))
        if os.path.isdir(path)
    }
    missing_cases = sorted(EXPECTED_CASES - cases_found)
    if missing_cases:
        print("::error::verify-lifecycle-readiness: missing fixture "
              "case(s): {0}".format(", ".join(missing_cases)))
        return 1

    for case in sorted(EXPECTED_CASES):
        case_path = os.path.join(FIXTURES_DIR, case, "case.json")
        if not os.path.isfile(case_path):
            failures += 1
            print("::error::verify-lifecycle-readiness: {0} is missing "
                  "case.json.".format(case_path))
            continue
        spec = _load(case_path)
        got = evaluate_from_snapshot(
            spec["snapshot"], spec.get("review_gate"),
            spec["kill_switch_paused"], spec.get("now"))
        expected = spec["expected"]

        ok = (got["ready"] == expected["ready"]
              and got.get("unmet_reason") == expected.get("unmet_reason")
              and got.get("pending") == expected.get("pending", False))
        if not ok:
            failures += 1
            print("::error::verify-lifecycle-readiness: {0}: expected "
                  "{1!r}, got {2!r}.".format(case, expected, got))
        else:
            print("[ok] {0}: ready={1!r} unmet_reason={2!r}".format(
                case, got["ready"], got.get("unmet_reason")))

    # #889: select_prefilter() agrees with the full decision on every
    # fixture whose unmet condition is one select applies, and accepts the
    # ones that fail only a condition select leaves to its own filters.
    for case in sorted(EXPECTED_CASES):
        spec = _load(os.path.join(FIXTURES_DIR, case, "case.json"))
        full = evaluate_from_snapshot(spec["snapshot"], spec.get("review_gate"),
                                      spec["kill_switch_paused"], spec.get("now"))
        want = full["unmet_reason"] if full["unmet_reason"] in SELECT_CONDITIONS else None
        # Every fixture's not-ready conditions beyond SELECT_CONDITIONS
        # hold, so select's `pending` agrees with the full decision's.
        got = select_prefilter(spec["snapshot"], spec.get("now"))
        if got != {"ready": want is None, "unmet_reason": want,
                   "pending": full["pending"]}:
            failures += 1
            print("::error::verify-lifecycle-readiness: {0}: select_prefilter "
                  "returned {1!r}, expected unmet_reason {2!r}.".format(case, got, want))
        else:
            print("[ok] {0}: select_prefilter unmet_reason={1!r}".format(case, want))

    with open(WORKFLOW, encoding="utf-8") as fh:
        workflow_text = fh.read()
    for problem in pending_wiring_problems(workflow_text):
        failures += 1
        print("::error::verify-lifecycle-readiness: {0}".format(problem))
    for problem in batch_wiring_problems(workflow_text):
        failures += 1
        print("::error::verify-lifecycle-readiness: {0}".format(problem))
    problems = context_pin_problems(workflow_text)
    for problem in problems:
        failures += 1
        print("::error::verify-lifecycle-readiness: {0}".format(problem))
    if not problems:
        print("[ok] every status write uses context {0!r}".format(
            OWN_STATUS_CONTEXT))

    with open(LIFECYCLE_READINESS, encoding="utf-8") as fh:
        problems = single_home_problems(fh.read())
    for problem in problems:
        failures += 1
        print("::error::verify-lifecycle-readiness: {0}".format(problem))
    if not problems:
        print("[ok] lifecycle_readiness.py calls board_readiness.py's checks rules")

    print("verify-lifecycle-readiness: {0} failure(s).".format(failures))
    return 1 if failures else 0


def self_test():
    """The five conditions are evaluated in order, and unmet_reason names
    only the first one that fails — the plain-lookup shape constitution IX
    requires, never narrated prose."""
    failures = 0

    def check(name, cond, detail=""):
        nonlocal failures
        if cond:
            print("PASS {0}".format(name))
        else:
            failures += 1
            print("FAIL {0} {1}".format(name, detail))

    # Every condition fails at once: unmet_reason names only the first
    # (checks_green), not gate_suite_green/mergeable/etc.
    got = evaluate_from_snapshot(
        {"headRefOid": "x", "statusCheckRollup": [], "mergeable": "CONFLICTING"},
        {"round": 1, "head_sha": "x", "outcome": "clean", "findings_open": 0,
         "folded_fingerprints": [], "filed_fingerprints": [], "updated_at": None},
        True)
    check("first-failing-condition-only", got["unmet_reason"] == "checks_green",
          "got {0!r}".format(got))
    check("not-ready-when-any-condition-fails", got["ready"] is False)

    # A review_gate of None (no round has ever run) is treated as
    # not-yet-reviewed, never a crash.
    got = evaluate_from_snapshot(
        {"headRefOid": "y", "statusCheckRollup": [
            {"name": "lint", "workflowName": "lint · workflows", "conclusion": "SUCCESS"}],
         "mergeable": "MERGEABLE"},
        None, False)
    check("null-review-gate-is-not-yet-reviewed", got["ready"] is True,
          "got {0!r}".format(got))

    # T074: wc_lifecycle_review_marker.py -- review_gate's actual storage
    # now that it no longer lives in spec-meta.json (F3). Folded in here
    # (this repository's gate suite is discovered from verify-*.py/.sh
    # invocations, wc_gate_registry.py) rather than its own standalone
    # `--self-test` workflow step, which would never actually run at PR
    # time -- the same idiom T069 established for the module this one
    # replaces (wc_review_gate_settled_head.py, deleted by T075).
    check("lifecycle-review-marker", _marker_self_test() == 0)

    # The own-status pin: a renamed status write, or none at all, fails.
    good = '            -f context="{0}" \\\n'.format(OWN_STATUS_CONTEXT)
    check("context-pin-clean", context_pin_problems(good * 3) == [])
    check("context-pin-renamed-write-caught",
          len(context_pin_problems(good + good.replace(
              OWN_STATUS_CONTEXT, "lifecycle-review")))== 1)
    check("context-pin-no-write-caught", len(context_pin_problems("")) == 1)

    # The pending wiring: the real workflow is clean, and a post step that
    # lost its pending guard, or a caller that stopped reading `pending`,
    # is caught (code review of #1233).
    with open(WORKFLOW, encoding="utf-8") as fh:
        wf = fh.read()
    check("pending-wiring-clean", pending_wiring_problems(wf) == [],
          repr(pending_wiring_problems(wf)))
    check("pending-wiring-unguarded-post-caught",
          len(pending_wiring_problems(wf.replace(" && " + _PENDING_GUARD, ""))) >= 2,
          repr(pending_wiring_problems(wf.replace(" && " + _PENDING_GUARD, ""))))
    for what, text in _PENDING_READS:
        check("pending-wiring-caught: " + what,
              len(pending_wiring_problems(wf.replace(text, ""))) >= 1)

    # Owner decision, 2026-12-04: select_batch() picks up to `limit` ready
    # PRs, oldest first, each once, skipping red, pending and active ones.
    ready = {"headRefOid": "h", "statusCheckRollup": [
        {"name": "lint", "workflowName": "lint · workflows", "conclusion": "SUCCESS"}],
        "mergeable": "MERGEABLE"}
    red = {"headRefOid": "h", "statusCheckRollup": [
        {"name": "lint", "workflowName": "lint · workflows", "conclusion": "FAILURE"}],
        "mergeable": "MERGEABLE"}
    conflicting = dict(ready, mergeable="CONFLICTING")

    def cand(number, day, snapshot=ready, active=False):
        return {"number": number, "created": "2026-12-{0:02d}T00:00:00Z".format(day),
                "snapshot": snapshot, "active": active}

    five = [cand(15, 5), cand(11, 1), cand(14, 4), cand(12, 2), cand(13, 3)]
    got = select_batch(five, 3)
    check("batch-takes-up-to-limit-oldest-first", got["selected"] == [11, 12, 13]
          and got["fallback"] is False, repr(got))
    check("batch-of-one-is-the-old-single-pick", select_batch(five, 1)["selected"] == [11])
    got = select_batch([cand(11, 1), cand(12, 2, red), cand(13, 3, conflicting),
                        cand(14, 4), cand(15, 5)], 3)
    check("batch-skips-red-and-unmergeable", got["selected"] == [11, 14, 15], repr(got))
    check("batch-names-each-skip", got["passed_over"] == [
        {"number": 12, "reason": "unmet:checks_green"},
        {"number": 13, "reason": "unmet:mergeable"}], repr(got["passed_over"]))
    got = select_batch([cand(11, 1), cand(11, 1), cand(12, 2), cand(12, 2)], 3)
    check("batch-selects-each-pr-once", got["selected"] == [11, 12], repr(got))
    got = select_batch([cand(11, 1, active=True), cand(12, 2), cand(13, 3)], 3)
    check("batch-skips-pr-with-an-active-run", got["selected"] == [12, 13]
          and {"number": 11, "reason": "active"} in got["passed_over"], repr(got))
    # The batch size bounds the rounds in flight, not only the ones one
    # selecting run adds: a round outlasts the 10-minute schedule, so a
    # run that ignored the active ones would add 3 more every interval.
    got = select_batch([cand(11, 1, active=True), cand(12, 2, active=True),
                        cand(13, 3), cand(14, 4)], 3)
    check("batch-counts-active-runs-against-the-limit", got["selected"] == [13]
          and {"number": 14, "reason": "over-batch"} in got["passed_over"]
          and got["fallback"] is False, repr(got))
    got = select_batch([cand(11, 1, active=True), cand(12, 2, active=True),
                        cand(13, 3, active=True), cand(14, 4), cand(15, 5, red)], 3)
    check("batch-full-of-active-runs-has-no-fallback-while-one-is-ready",
          got["selected"] == [] and got["fallback"] is False, repr(got))
    # With every slot taken there is no fallback either: the fallback PR's
    # own per-PR run re-selects it, and green by then it would be a fourth
    # reviewer (code review of #1551).
    got = select_batch([cand(11, 1, active=True), cand(12, 2, active=True),
                        cand(13, 3, active=True), cand(14, 4, red)], 3)
    check("batch-full-of-active-runs-has-no-fallback",
          got["selected"] == [] and got["fallback"] is False, repr(got))
    # A per-PR run whose PR is no longer a candidate (its fold commit added
    # unchecked tasks, or its marker names its head) still takes a place:
    # `in_flight` counts every run, not only the candidates' (code review
    # of #1551).
    got = select_batch([cand(11, 1, active=True), cand(13, 3), cand(14, 4)], 3,
                       in_flight=2)
    check("batch-counts-in-flight-runs-that-are-not-candidates",
          got["selected"] == [13]
          and {"number": 14, "reason": "over-batch"} in got["passed_over"], repr(got))
    got = select_batch([cand(14, 4, red)], 3, in_flight=3)
    check("batch-in-flight-full-has-no-fallback",
          got["selected"] == [] and got["fallback"] is False, repr(got))
    for bad in (-1, "2", True, None):
        try:
            select_batch(five, 3, in_flight=bad)
            check("batch-in-flight-{0!r}-refused".format(bad), False)
        except ValueError:
            check("batch-in-flight-{0!r}-refused".format(bad), True)
    got = select_batch([cand(11, 1, None), cand(12, 2, red), cand(13, 3)], 3)
    check("batch-unreadable-skipped-not-fallback-when-one-is-ready",
          got["selected"] == [13] and got["fallback"] is False, repr(got))
    got = select_batch([cand(12, 2, red), cand(11, 1, conflicting), cand(13, 3, active=True)], 3)
    check("batch-falls-back-to-oldest-not-ready-alone",
          got["selected"] == [11] and got["fallback"] is True, repr(got))
    pending_snapshot = _load(os.path.join(FIXTURES_DIR, "aggregate-pending", "case.json"))
    got = select_batch([cand(11, 1, pending_snapshot["snapshot"])], 3,
                       pending_snapshot.get("now"))
    check("batch-pending-is-never-the-fallback",
          got["selected"] == [] and got["passed_over"] == [{"number": 11, "reason": "pending"}],
          repr(got))
    check("batch-empty-selects-nothing", select_batch([], 3)["selected"] == [])
    for bad in (0, MAX_BATCH_SIZE + 1, "3", True, None):
        try:
            select_batch(five, bad)
            check("batch-size-{0!r}-refused".format(bad), False)
        except ValueError:
            check("batch-size-{0!r}-refused".format(bad), True)

    # The fan-out wiring: the real workflow is clean, and each way back to
    # a shared group, an uncapped batch or a lost title parse is caught.
    check("batch-wiring-clean", batch_wiring_problems(wf) == [],
          repr(batch_wiring_problems(wf)))
    group_line = CONCURRENCY_GROUP_RE.search(wf).group(0)
    for name, mutated in (
            ("shared-group", wf.replace(group_line, group_line.split("group:")[0]
                                        + "group: wing-commander-lifecycle-review-gate")),
            ("batch-over-cap", BATCH_SIZE_RE.sub("  LIFECYCLE_REVIEW_BATCH_SIZE: {0}".format(
                MAX_BATCH_SIZE + 1), wf)),
            ("plain-run-name", RUN_NAME_RE.sub("run-name: lifecycle-review-gate", wf)),
            ("no-own-pr-filter", wf.replace(_BATCH_WIRING[3][1], "true")),
            ("no-dispatch", wf.replace(_BATCH_WIRING[2][1], "true"))):
        check("batch-wiring-caught: " + name, len(batch_wiring_problems(mutated)) >= 1,
              repr(batch_wiring_problems(mutated)))

    # The single-home check: the real module is clean, and the copy this
    # module carried before #889 is caught.
    with open(LIFECYCLE_READINESS, encoding="utf-8") as fh:
        real = fh.read()
    check("single-home-clean", single_home_problems(real) == [],
          repr(single_home_problems(real)))
    pasted = real.replace(
        "board_readiness.checks_green(", "_old_checks_green(").replace(
        "return board_readiness.gate_suite_green(rollup)",
        'return any(e.get("name") == "lint" and (e.get("conclusion") or "").upper() '
        'in ("SUCCESS", "NEUTRAL", "SKIPPED") for e in rollup)')
    check("single-home-copy-caught", len(single_home_problems(pasted)) >= 4,
          repr(single_home_problems(pasted)))
    # A copy in single quotes, beside the delegating calls, is caught too.
    beside = real.replace(
        "    return board_readiness.gate_suite_green(rollup)",
        "    for e in rollup:\n"
        "        if e.get('name') in ('lint',) and e.get('conclusion') in ('SUCCESS',):\n"
        "            return True\n"
        "    return board_readiness.gate_suite_green(rollup)")
    check("single-home-single-quoted-copy-caught", len(single_home_problems(beside)) >= 3,
          repr(single_home_problems(beside)))

    print("{0} failure(s).".format(failures))
    return 1 if failures else 0


def main(argv):
    if argv == ["--self-test"]:
        return self_test()
    if argv:
        sys.exit("unknown arguments {0!r}; takes --self-test or nothing.".format(argv))
    return run()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

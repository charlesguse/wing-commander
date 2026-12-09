#!/usr/bin/env python3
"""Gate — board_readiness.py's evaluate_from_snapshot() resolves every
FR-064 bullet-4 branch correctly, and board-loop.yml never calls a merge
API outside its `merge` job, nor an approve or auto-merge API anywhere
(specs/057-autonomous-board-loop, contracts/readiness-report.md;
specs/115-board-loop-self-merge).

WHY THIS EXISTS
---------------
FR-068 is a hard invariant for every board-loop job except `merge`: none
of them merges, approves, or enables auto-merge. The `merge` job
(specs/115-board-loop-self-merge) is verify-board-merge.py's to check;
approvals and auto-merge stay forbidden there too. The one thing
standing between "ready" and a merge of stale evidence is this
decision — a regression that reported ready against a check that ran on
an earlier push, or against unresolved findings, would look identical to
correct behavior on every fixture except the one it broke. This gate pins
every documented branch (EXPECTED_CASES).

`check_no_merge_invariant()` (T066, SC-004) is the second, structural half
of that same invariant: the snapshot fixtures below (EXPECTED_CASES)
prove the decision logic never *reports* ready on stale/absent/failing
evidence, but nothing before T066 read board-loop.yml's own text to
prove no job but `merge` *acts* on readiness with a merge, approval, or
auto-merge call. Textual, line-based, in the shape
verify-correlated-release-dispatch.py's Gate 59 already uses for the same
kind of raw-YAML invariant.

Fixtures (FR-064 bullet 4), each a checked-in `gh pr view` JSON snapshot
under .github/scripts/tests/board-readiness/<case>/. Fails loudly, not
vacuously, if any fixture file is missing.

    python3 .github/scripts/verify-board-readiness.py
    python3 .github/scripts/verify-board-readiness.py --self-test
"""
import ast
import glob
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from board_readiness import evaluate_from_snapshot  # noqa: E402

FIXTURES_DIR = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "tests", "board-readiness")

EXPECTED_CASES = {
    # specs/144-exact-head-evidence: the reviewed-head condition and the
    # SKIPPED-aggregate reading of the shared gate-suite reader.
    "exact-head-moved", "exact-head-none", "exact-head-malformed",
    "exact-head-skipped-lint-only", "exact-head-skipped-beside-success",
    "exact-head-success-then-skipped",
    "exact-head-failure-then-later-success-durable",
    # Round 5: a SKIPPED-only aggregate beside green shards stays green
    # (the units decide); an off-default dispatch's all-SKIPPED run, whose
    # only real result is `names & release tags`, never does.
    "exact-head-skipped-lint-green-shards",
    "exact-head-skipped-dispatch-run-durable",
    "stale-check-summary", "no-checks", "open-findings",
    "backstop-breach", "kill-switch-set", "all-clear",
    # specs/093-not-ready-board-release FR-005: the unmet condition's
    # class (expected.unmet_class) -- a CheckRun still running is
    # self-clearing (stale-check-summary); a failed check, or open findings
    # behind a still-running check, is durable.
    "failed-check", "pending-check-open-findings",
    # The kill switch is never self-clearing, even behind a pending check.
    "pending-check-kill-switch",
    # Every check green but no lint-workflows entry: durable, since that
    # check may never run for a PR outside its paths (code review of #1010).
    "lint-missing-durable",
    # specs/129-parallel-pr-lint: a run a newer push cancelled (units
    # cancelled, the always() aggregate failed) is durable not-ready; and a
    # failed shard under a skipped aggregate is not-ready too, through
    # checks_green (gate_suite_green passes a SKIPPED `lint` over, per
    # specs/144-exact-head-evidence C2).
    "cancelled-run", "failed-unit-skipped-aggregate",
    # Every unit green and no `lint` entry yet: GitHub has not queued the
    # aggregate, which clears on its own (self-clearing) -- unless another
    # condition is unmet too (durable, and named). Code review of #1233.
    "aggregate-pending-self-clearing", "aggregate-pending-open-findings",
    # The same shape, but the last unit concluded long before `now`: the
    # hold is bounded, so the verdict is durable (code review of #1233).
    "aggregate-pending-expired",
    # Code review of #1233: a name variant (`lint-workflows`) is not the
    # gate suite for any reader -- one matcher, is_gate_suite_workflow.
    "lint-workflow-name-variant-durable",
    # #889 (found by the code review of #1196): only each check's newest
    # result counts, and a cancelled one is "not ready yet" (self-clearing),
    # never a failure -- but it never hides a real failure either.
    "cancelled-superseded-ready", "cancelled-newest-self-clearing",
    "cancelled-queued-rerun-self-clearing", "cancelled-beside-failure-durable",
    "failure-newer-than-success-durable",
    # Code review of #1226, pass 1: gh writes a queued run's unset
    # `startedAt` as Go's zero time, which must not read as the oldest
    # result; and a check run with no workflow is never merged with
    # another of the same name.
    "queued-zero-time-rerun-self-clearing", "no-workflow-failure-durable",
    # Code review of #1226, pass 3: a separate run of the same workflow on
    # the head (a review and a review comment) never hides a failure, and
    # a job cancelled before it started is set aside by its re-run.
    "separate-runs-failure-durable", "cancelled-before-start-superseded-ready",
    # Code review of #1226, pass 4: a run cancel-in-progress stopped on the
    # head (a PR closed and reopened mid-run) is decided by the reopened
    # run of the same job; a later skipped run decides nothing.
    "cancelled-by-reopened-run-ready", "cancelled-then-skipped-run-self-clearing",
    # Code review of #1226, pass 5: only the gate suite's workflow re-runs
    # the same work in a later run; another workflow's later run (a third
    # review after pr-conversation's group cancelled a pending one) never
    # sets aside the cancelled run's dropped request.
    "cancelled-pending-other-workflow-run-self-clearing",
    # #889 (found by the code review of #1233, round 7): a cancelled run's
    # always() `lint` aggregate concludes FAILURE; a later run's result
    # supersedes it, but only beside a cancelled unit of that run.
    "cancelled-run-aggregate-superseded-ready",
    "failed-aggregate-no-cancelled-unit-durable",
    # #889 (found by the code review of #1226): a failure whose re-run of
    # the same run and job is still queued is self-clearing, not durable.
    "failure-queued-rerun-self-clearing",
}

BOARD_LOOP_FILE = ".github/workflows/board-loop.yml"

# FR-068: none of these API shapes may appear anywhere in board-loop.yml,
# except the two in MERGE_JOB_ALLOWED_LABELS below inside its `merge` job.
# Matched as regexes against the raw line text so a merge call split across
# `gh pr merge "$PR" \` / `  --squash` is still caught on whichever line
# carries the flag.
FORBIDDEN_PATTERNS = [
    (re.compile(r"gh\s+pr\s+merge\b"), "a `gh pr merge` call"),
    (re.compile(r"--auto\b"), "a `--auto` (auto-merge) flag"),
    (re.compile(r"--(merge|squash|rebase)\b"), "a merge-strategy flag"),
    (re.compile(r"event=APPROVE\b"), "an `event=APPROVE` review call"),
    (re.compile(r"event=REQUEST_CHANGES\b"), "an `event=REQUEST_CHANGES` review call"),
]


# specs/115-board-loop-self-merge: the `merge` job is the one place a merge
# call may live, and only the merge call and its strategy flag. Everything
# else stays forbidden even there (--auto, approvals), and
# verify-board-merge.py pins that job's own shape (head-pinned, one method,
# both switches).
MERGE_JOB_HEADER = "  merge:"
MERGE_JOB_ALLOWED_LABELS = ("a `gh pr merge` call", "a merge-strategy flag")
_JOB_HEADER_RE = re.compile(r"  [A-Za-z0-9_-]+:")


def _invariant_error(path, label):
    """The ::error line for one forbidden shape. Only a merge call and its
    strategy flag have the `merge` job carve-out; --auto and approvals are
    forbidden in every job, `merge` included, so their message must not
    point at a job boundary (code review of #1237)."""
    if label in MERGE_JOB_ALLOWED_LABELS:
        return ("::error::{0} contains {1} -- outside its `merge` job, "
                "board-loop.yml must never merge a PR (FR-068; spec "
                "115).".format(path, label))
    return ("::error::{0} contains {1} -- no board-loop.yml job, the "
            "`merge` job included, may approve, request changes on, or "
            "enable auto-merge on any PR (FR-068).".format(path, label))


def check_no_merge_invariant(lines, path=BOARD_LOOP_FILE):
    """FR-068/SC-004 (T066): fails if any forbidden merge/approve shape
    appears anywhere in `lines`, except a merge call and its strategy flag
    inside the `merge` job (spec 115). Returns a list of ::error lines,
    empty on a clean file."""
    errors = []
    in_merge_job = False
    for i, line in enumerate(lines):
        if _JOB_HEADER_RE.fullmatch(line):
            in_merge_job = line == MERGE_JOB_HEADER
        for pattern, label in FORBIDDEN_PATTERNS:
            if in_merge_job and label in MERGE_JOB_ALLOWED_LABELS:
                continue
            if pattern.search(line):
                errors.append(
                    "{0}:{1}:{2}".format(path, i + 1, line))
                errors.append(_invariant_error(path, label))
    return errors


# Code review of #1233: "is this rollup entry the gate suite
# (lint-workflows)" has one home, board_readiness.is_gate_suite_workflow;
# every reader of the gate suite in a rollup calls it (CLAUDE.md "Shared
# logic has exactly one home"). A loose copy read `lint-workflows` as green
# in one reader and never-ran in another.
SCRIPTS_DIR = os.path.dirname(os.path.abspath(__file__))
MATCHER_HOME = "board_readiness.py"
MATCHER_FUNC = "is_gate_suite_workflow"
MATCHER_READERS = ("board_readiness.py", "lifecycle_readiness.py",
                   "lifecycle_merge_preconditions.py", "board_merge.py",
                   "board_prove.py", "wc_merge_evidence.py")
# A literal a second matcher would need: the workflow's name, a variant of
# it, or the bare substring the pre-#1233 loose matcher tested.
_MATCHER_LITERALS = ("workflow", "workflows", "lint · workflows",
                     "lint-workflows", "lint workflows", "lint-workflows.yml")


def _docstring_ids(tree):
    ids = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            body = node.body
            if body and isinstance(body[0], ast.Expr) and isinstance(
                    getattr(body[0], "value", None), ast.Constant):
                ids.add(id(body[0].value))
    return ids


def matcher_single_home_problems(sources):
    """sources: {reader file name: its text}. Outside MATCHER_HOME's one
    LINT_WORKFLOW_NAME assignment, no reader holds a gate-suite name
    literal, and inside MATCHER_HOME only MATCHER_FUNC reads
    LINT_WORKFLOW_NAME."""
    problems = []
    for name in sorted(sources):
        tree = ast.parse(sources[name])
        docstrings = _docstring_ids(tree)
        allowed = set()
        if name == MATCHER_HOME:
            for node in tree.body:
                if (isinstance(node, ast.Assign) and len(node.targets) == 1
                        and isinstance(node.targets[0], ast.Name)
                        and node.targets[0].id == "LINT_WORKFLOW_NAME"):
                    allowed.add(id(node.value))
        # Every load of LINT_WORKFLOW_NAME (a name, a module attribute, an
        # import) in any reader, at module level, in an async def or a
        # lambda included, is outside MATCHER_FUNC unless it sits in it.
        def visit(node, in_matcher):
            if (isinstance(node, ast.FunctionDef) and node.name == MATCHER_FUNC
                    and name == MATCHER_HOME):
                in_matcher = True
            hit = ((isinstance(node, ast.Name) and node.id == "LINT_WORKFLOW_NAME"
                    and isinstance(node.ctx, ast.Load))
                   or (isinstance(node, ast.Attribute)
                       and node.attr == "LINT_WORKFLOW_NAME")
                   or (isinstance(node, ast.alias)
                       and node.name == "LINT_WORKFLOW_NAME"))
            if hit and not in_matcher:
                problems.append("{0}: line {1} reads LINT_WORKFLOW_NAME outside {2}; "
                                "only {2} may".format(name, getattr(node, "lineno", 0),
                                                      MATCHER_FUNC))
            for child in ast.iter_child_nodes(node):
                visit(child, in_matcher)
        visit(tree, False)
        for node in ast.walk(tree):
            if (isinstance(node, ast.Constant) and isinstance(node.value, str)
                    and id(node) not in docstrings and id(node) not in allowed
                    and node.value.strip().lower() in _MATCHER_LITERALS):
                problems.append("{0}: {1!r} (line {2}) is a second gate-suite matcher; "
                                "call board_readiness.{3}".format(
                                    name, node.value, node.lineno, MATCHER_FUNC))
            # specs/144 FR-004: how a SKIPPED entry reads has one home too.
            if (name != MATCHER_HOME and isinstance(node, ast.Constant)
                    and isinstance(node.value, str) and id(node) not in docstrings
                    and node.value.strip().upper() == "SKIPPED"):
                problems.append("{0}: {1!r} (line {2}) is a second SKIPPED reading; "
                                "call board_readiness.{3}".format(
                                    name, node.value, node.lineno, MATCHER_FUNC))
    return problems


def _reader_sources():
    sources = {}
    for name in MATCHER_READERS:
        with open(os.path.join(SCRIPTS_DIR, name), encoding="utf-8") as fh:
            sources[name] = fh.read()
    return sources


def _load(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def run():
    failures = 0

    # specs/130 MF007: the dead `evaluate()` entry point (no caller, wrong
    # bot-login handling) must not come back; evaluate_from_snapshot is the
    # one entry point.
    import board_readiness
    if hasattr(board_readiness, "evaluate"):
        failures += 1
        print("::error::verify-board-readiness: board_readiness.evaluate() is back; "
              "it has no caller. Use evaluate_from_snapshot().")

    if not os.path.isdir(FIXTURES_DIR):
        print("::error::verify-board-readiness: fixtures directory {0} "
              "does not exist.".format(FIXTURES_DIR))
        return 1

    cases_found = {
        os.path.basename(path)
        for path in glob.glob(os.path.join(FIXTURES_DIR, "*"))
        if os.path.isdir(path)
    }
    missing_cases = sorted(EXPECTED_CASES - cases_found)
    if missing_cases:
        print("::error::verify-board-readiness: missing fixture case(s): "
              "{0}".format(", ".join(missing_cases)))
        return 1

    for case in sorted(EXPECTED_CASES):
        case_path = os.path.join(FIXTURES_DIR, case, "case.json")
        if not os.path.isfile(case_path):
            failures += 1
            print("::error::verify-board-readiness: {0} is missing "
                  "case.json.".format(case_path))
            continue
        spec = _load(case_path)
        # The fixtures name heads by 7 hex chars; readiness reads only a full
        # 40-hex SHA, so expand each short head (and the text that quotes it).
        def _full(sha):
            return sha.ljust(40, "0") if isinstance(sha, str) and re.fullmatch(r"[0-9a-f]{7}", sha) else sha
        snap = dict(spec["snapshot"])
        snap["headRefOid"] = _full(snap.get("headRefOid"))
        reviewed = _full(spec.get("reviewed_head", spec["snapshot"].get("headRefOid")))
        got = evaluate_from_snapshot(
            snap, spec["open_in_scope_findings"],
            spec["backstop_holds"], spec["kill_switch_paused"],
            now=spec.get("now"), reviewed_head=reviewed)
        expected = dict(spec["expected"])
        if expected.get("reason_contains"):
            expected["reason_contains"] = re.sub(
                r"\b[0-9a-f]{7}\b", lambda m: _full(m.group(0)), expected["reason_contains"])

        ok = got["ready"] == expected["ready"]
        if expected.get("reason_contains"):
            ok = ok and expected["reason_contains"] in (got.get("unmet_reason") or "")
        if "unmet_class" in expected:
            ok = ok and got.get("unmet_class") == expected["unmet_class"]
        if not ok:
            failures += 1
            print("::error::verify-board-readiness: {0}: expected {1!r}, "
                  "got {2!r}.".format(case, expected, got))
        else:
            print("[ok] {0}: ready={1!r} unmet_reason={2!r}".format(
                case, got["ready"], got.get("unmet_reason")))

    if not os.path.isfile(BOARD_LOOP_FILE):
        failures += 1
        print("::error::verify-board-readiness: {0} does not exist -- run "
              "this gate from the repository root.".format(BOARD_LOOP_FILE))
    else:
        with open(BOARD_LOOP_FILE, encoding="utf-8") as fh:
            board_loop_lines = fh.read().splitlines()
        merge_errors = check_no_merge_invariant(board_loop_lines)
        if merge_errors:
            failures += 1
            for line in merge_errors:
                print(line)
        else:
            print("[ok] no-merge-invariant: {0} contains no merge/approve/"
                  "auto-merge call.".format(BOARD_LOOP_FILE))

    matcher_problems = matcher_single_home_problems(_reader_sources())
    for problem in matcher_problems:
        failures += 1
        print("::error::verify-board-readiness: {0}".format(problem))
    if not matcher_problems:
        print("[ok] every gate-suite reader calls board_readiness.{0}".format(MATCHER_FUNC))

    print("verify-board-readiness: {0} failure(s).".format(failures))
    return 1 if failures else 0


# One isolated line per forbidden shape, for check_no_merge_invariant()'s
# --self-test (SC-004: a fixture in both directions). Each line is written
# so it trips exactly one FORBIDDEN_PATTERNS entry; `gh api` calls carry an
# explicit `-X POST` so Gate 28 (verify-gh-api-explicit-method.py) does not
# also flag these fixture strings.
_DIRTY_SINGLE_MATCH_LINES = [
    '        run: gh pr merge "$PR_NUMBER"',
    "        run: some-other-command --auto",
    "        run: some-other-command --squash",
    "        run: some-other-command --rebase",
    '        run: gh api -X POST "repos/:owner/:repo/pulls/:number/reviews" -f event=APPROVE',
    '        run: gh api -X POST "repos/:owner/:repo/pulls/:number/reviews" -f event=REQUEST_CHANGES',
]

_CLEAN_LINES = [
    "      - name: Post the readiness report",
    '        run: gh issue comment "$ISSUE_NUMBER" --body "Ready -- awaiting a human merge."',
    "      - name: Post the review",
    '        run: gh api -X POST "repos/:owner/:repo/pulls/:number/reviews" -f event=COMMENT',
]


def self_test():
    """check_no_merge_invariant() catches each forbidden shape in isolation
    and stays silent on a clean fixture (SC-004: both directions)."""
    failures = 0

    def check(name, cond, detail=""):
        nonlocal failures
        if cond:
            print("PASS {0}".format(name))
        else:
            failures += 1
            print("FAIL {0} {1}".format(name, detail))

    clean_errors = check_no_merge_invariant(_CLEAN_LINES, path="fixture.yml")
    check("a clean fixture (report + COMMENT review) passes", not clean_errors,
          "got {0!r}".format(clean_errors))

    for dirty_line in _DIRTY_SINGLE_MATCH_LINES:
        errors = check_no_merge_invariant([dirty_line], path="fixture.yml")
        check("line {0!r} is caught, naming only itself".format(dirty_line.strip()),
              len(errors) == 2, "got {0!r}".format(errors))

    all_errors = check_no_merge_invariant(_DIRTY_SINGLE_MATCH_LINES, path="fixture.yml")
    check("every forbidden line in the dirty fixture is caught",
          len(all_errors) == 2 * len(_DIRTY_SINGLE_MATCH_LINES),
          "got {0} error line(s) for {1} dirty line(s)".format(
              len(all_errors), len(_DIRTY_SINGLE_MATCH_LINES)))

    in_job = [MERGE_JOB_HEADER, '        run: gh pr merge --squash "$PR" --match-head-commit "$SHA"']
    check("a merge call inside the merge job is allowed",
          not check_no_merge_invariant(in_job, path="fixture.yml"))
    check("the same call under another job is caught",
          len(check_no_merge_invariant(["  readiness:", in_job[1]], path="fixture.yml")) == 4)
    check("the allowance ends with the merge job",
          len(check_no_merge_invariant(in_job + ["  prove:", in_job[1]], path="fixture.yml")) == 4)
    check("--auto stays forbidden inside the merge job",
          len(check_no_merge_invariant([MERGE_JOB_HEADER, "        run: gh pr merge --auto"],
                                       path="fixture.yml")) == 2)
    # The `merge` job may merge (spec 115), so the error must not claim the
    # whole workflow never merges (code review of #1227).
    readiness_errors = check_no_merge_invariant(["  readiness:", in_job[1]], path="fixture.yml")
    readiness_annotations = [e for e in readiness_errors if e.startswith("::error::")]
    check("the error names the `merge` job carve-out",
          bool(readiness_annotations)
          and all("outside its `merge` job" in e for e in readiness_annotations),
          "got {0!r}".format(readiness_errors))
    # --auto and approvals have no carve-out, so their error must not send
    # the reader looking for a job boundary (code review of #1237).
    for shape in ("gh pr merge --auto", "-f event=APPROVE"):
        merge_job_errors = check_no_merge_invariant(
            [MERGE_JOB_HEADER, "        run: " + shape], path="fixture.yml")
        merge_job_annotations = [e for e in merge_job_errors if e.startswith("::error::")]
        check("{0!r} inside the merge job is reported as forbidden in every job".format(shape),
              bool(merge_job_annotations)
              and all("outside its `merge` job" not in e
                      and "the `merge` job included" in e for e in merge_job_annotations),
              "got {0!r}".format(merge_job_errors))

    # The gate-suite matcher's single home (code review of #1233): the real
    # readers are clean; the pre-#1233 loose matcher, a reader with its own
    # exact match, and a second function reading LINT_WORKFLOW_NAME are each
    # caught.
    sources = _reader_sources()
    check("matcher-single-home-clean", matcher_single_home_problems(sources) == [],
          repr(matcher_single_home_problems(sources)))
    loose = dict(sources)
    loose["lifecycle_readiness.py"] += (
        '\n\ndef _loose(e):\n    return "workflow" in (e.get("workflowName") or "").lower()\n')
    check("matcher-loose-copy-caught", len(matcher_single_home_problems(loose)) == 1,
          repr(matcher_single_home_problems(loose)))
    exact = dict(sources)
    exact["board_merge.py"] += (
        '\n\ndef _exact(e):\n    return e.get("workflowName") == "lint · workflows"\n')
    check("matcher-exact-copy-caught", len(matcher_single_home_problems(exact)) == 1,
          repr(matcher_single_home_problems(exact)))
    second = dict(sources)
    second[MATCHER_HOME] += (
        "\n\ndef _is_lint_workflow_entry(entry):\n"
        "    return entry.get('workflowName') == LINT_WORKFLOW_NAME\n")
    check("matcher-second-function-in-home-caught",
          len(matcher_single_home_problems(second)) == 1,
          repr(matcher_single_home_problems(second)))

    for label, snippet in (
            ("module-level", "\n\nX = LINT_WORKFLOW_NAME.startswith('l')\n"),
            ("async-def", "\n\nasync def _a(e):\n    return e == LINT_WORKFLOW_NAME\n"),
            ("lambda", "\n\n_f = lambda e: e == LINT_WORKFLOW_NAME\n")):
        extra = dict(sources)
        extra[MATCHER_HOME] += snippet
        check("matcher-{0}-read-caught".format(label),
              len(matcher_single_home_problems(extra)) == 1,
              repr(matcher_single_home_problems(extra)))
    attr = dict(sources)
    attr["board_merge.py"] += (
        "\n\ndef _m(e):\n    return e == board_readiness.LINT_WORKFLOW_NAME\n")
    check("matcher-attribute-read-caught",
          len(matcher_single_home_problems(attr)) == 1,
          repr(matcher_single_home_problems(attr)))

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

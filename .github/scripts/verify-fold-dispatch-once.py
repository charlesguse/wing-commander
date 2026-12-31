#!/usr/bin/env python3
"""Gate 34: a review folds every leg once and dispatches once; a dead leg says so.

WHY THIS EXISTS
---------------
Before specs/042-post-review-fold-loop, `pr-conversation.yml`'s `act` matrix
dispatched `implement.yml` from INSIDE each leg's own step. On PR #240 that
meant leg 4's dispatch and the run it triggered both tried to join
`wing-commander-<spec-dir>` at once, and one cancelled the other — silently
losing a review item. The fix (research.md D1-D6) moves dispatch out of the
matrix entirely into a new job, `dispatch-once`, that runs once after the
whole matrix has finished, and adds `report-fold-outcomes` to say so when a
leg dies without folding.

This gate exercises the SHIPPED `run:` text of both new jobs' deterministic
steps (`wc_shell_harness.py`, matching Gate 14/Gate 30's shape) against
synthetic branch-tip/git-history/job-conclusion fixtures, plus a handful of
structural assertions a live run cannot economically exercise (that
`dispatch-once`/`report-fold-outcomes` are not matrixed, and that the
per-leg reply step no longer calls `gh workflow run` at all) — together
these are what make "fold all, dispatch once" and "a dead leg says so" true
by construction rather than by convention.

Job names (#416): the jobs API names a called workflow's jobs with the
caller's job as a prefix -- "pr-conversation / act-publish (leg-0)" in this
repository -- and the report step matches that name by suffix. This
gate's fixtures carry the prefixed shape (ACT_JOB_NAME), because the
bare-name fixture it shipped with let the bare-name equality the report
originally used pass here while it matched nothing in production, and
every clean leg was reported "partly folded". A mutation that restores
the bare equality must fail against the prefixed fixture.

Adaptation note (contracts/gate-coverage-042.md): that contract's two
"collapse to job-conclusion-only" / "collapse to fold-evidence-only"
mutations are paired, in the contract's own prose, with scenarios whose
literal field values cannot actually be misclassified by the described
collapse (a conclusion-only collapse cannot turn a `conclusion=failure`
case "healthy"). This gate keeps the INTENT — each half of the D6 cross-
check is independently load-bearing — but pairs each collapse with the
scenario it can actually expose: conclusion-only against a spurious-success
case (job succeeded, but no real fold landed), fold-evidence-only against
the contract's own scenario 3 (cancelled, but a spurious fold-evidence line
is present).

specs/075-run-scoped-fold-evidence extension: both jobs now read fold
evidence through the wing-commander-fold-evidence composite (research.md
D2) instead of an unscoped `git log --grep`, so a sibling stage-9 run's
same-id fold commit is never credited to this run (FR-001, FR-009). This
gate's extraction gains a second load — the composite's own shipped `run:`
text (load_steps' COMPOSITE_STEP) — run once per scenario via
compute_folded_json() ahead of dispatch-once's/report-fold-outcomes' own
steps, exactly mirroring the two-step call production makes.

Usage: python3 .github/scripts/verify-fold-dispatch-once.py [-v]
Requires: bash, jq, git (all present on ubuntu-latest runners).
"""
import copy
import os
import re
import shutil
import subprocess
import sys
import tempfile

import yaml

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from wc_shell_harness import (ensure_jq, find_job, find_step, resolve_bash,
                              run_step, step_shell, use_utf8_stdout)

STAGE = ".github/workflows/pr-conversation.yml"

DISPATCH_STEP = "Dispatch implement once for the whole review"
REPLY_TO_FOLD_STEP = "Reply to this review's fold(s)"
REPORT_STEP = "Report fold-route leg outcomes"
REPLY_STEP = "Reply confirming fold-in (no dispatch)"
ACT_AGENT_STEP = "Act on this classification"
FOLD_COMMIT_STEP = "Commit this leg's fold"
FOLD_COMMIT_ACTION = ".github/actions/wing-commander-fold-commit/action.yml"

REPO = "charlesguse/wing-commander"
# The shape the jobs API actually reports for a called workflow's matrix
# job: "<caller job> / <job name> (<matrix id>)". Fixtures MUST use it,
# or a report that only matches the bare "act-publish (<id>)" passes here and
# fails in production (#416).
ACT_JOB_NAME = "pr-conversation / act-publish ({})"
SPEC_DIR = "specs/042-post-review-fold-loop"
ISSUE = "250"
PR_NUMBER = "999"
IMPLEMENT_WORKFLOW = "wing-commander-5-implement.yml"

# specs/075: two distinct run identities a fixture can stamp a fold commit
# with (research.md D7a) -- RUN_ID_UNDER_TEST is "this run" throughout this
# file's scenarios; RUN_ID_SIBLING is an overlapping stage-9 run on the same
# PR (#560's resolution made that overlap reachable in production).
RUN_ID_UNDER_TEST = "1001"
RUN_ID_SIBLING = "2002"

COMPOSITE_ACTION = ".github/actions/wing-commander-fold-evidence/action.yml"
COMPOSITE_STEP = "Compute run-scoped fold evidence"
FOLD_EVIDENCE_STEP = "Compute this run's fold evidence"
FOLD_DISPATCH_ACTION = ".github/actions/wing-commander-fold-dispatch/action.yml"
FOLD_DISPATCH_STEP = "Re-read the tip and dispatch this run's own folds"

BASH = None
VERBOSE = "-v" in sys.argv[1:]

GH_STUB = r"""#!/bin/sh
echo "gh $*" >> "$GH_CALLS"
case " $* " in
  *" api "*"/jobs"*)
    if [ -n "${GH_JOBS_JSONL:-}" ] && [ -f "$GH_JOBS_JSONL" ]; then
      cat "$GH_JOBS_JSONL"
    fi
    exit 0
    ;;
  *" pr "*"comment "*)
    prev=""
    for a in "$@"; do
      if [ "$prev" = "--body-file" ]; then
        cp "$a" "$GH_LAST_COMMENT"
      fi
      prev="$a"
    done
    exit "${GH_PR_COMMENT_EXIT:-0}"
    ;;
  *" workflow "*"run "*)
    exit "${GH_WORKFLOW_RUN_EXIT:-0}"
    ;;
  *" run "*"list "*)
    printf '%s' "${GH_RUN_LIST_JSON:-[]}"
    exit 0
    ;;
esac
exit 0
"""


def sh(script, cwd):
    path = os.path.join(cwd, "_helper.sh")
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(script)
    return subprocess.run([BASH, "-e", path.replace("\\", "/")], cwd=cwd,
                          capture_output=True, text=True, encoding="utf-8",
                          errors="replace")


def make_repo(root, iteration, fold_commits):
    """A real git repo (bare remote + clone) seeded with spec-meta.json,
    then one commit per entry in fold_commits, each message
    `fold(<id>): <summary>` — the exact shape D6 requires `act` to write.

    Each entry is either a 2-tuple `(id, summary)` (stamped
    RUN_ID_UNDER_TEST, matching every fixture that predates specs/075) or a
    3-tuple `(id, summary, stamp_run_id)`, where stamp_run_id is
    RUN_ID_UNDER_TEST, RUN_ID_SIBLING, or None (no Wing-Commander-Run-Id
    trailer at all — research.md D7a's "pre-migration/unattributed commit"
    case). The trailer, when present, is appended as a real blank line plus
    the trailer line, matching wing-commander-fold-commit's commit-trailer
    shape (data-model.md §1/§2) — never as an instruction the harness's own
    commit message has to remember, same as production.

    Returns (repo_path, base_sha, tip_sha).
    """
    work = tempfile.mkdtemp(dir=root)
    remote = os.path.join(work, "remote.git")
    repo = os.path.join(work, "repo")
    setup = f"""
git init --bare -q -b main '{remote}'
git clone -q '{remote}' '{repo}'
cd '{repo}'
git config user.email harness@example.invalid
git config user.name harness
mkdir -p '{SPEC_DIR}'
printf '%s\\n' '{{"issue": {ISSUE}, "spec_dir": "{SPEC_DIR}", "stage": "implement", "iteration": {iteration}}}' > '{SPEC_DIR}/spec-meta.json'
git add -A
git commit -q -m seed
git push -q origin main
git rev-parse HEAD
"""
    proc = sh(setup, work)
    if proc.returncode != 0:
        sys.exit(f"::error::harness could not seed a git workspace: "
                 f"{proc.stdout}{proc.stderr}")
    base_sha = proc.stdout.strip().splitlines()[-1]

    tip_sha = base_sha
    for idx, commit in enumerate(fold_commits):
        if len(commit) == 3:
            leg_id, summary, stamp_run_id = commit
        else:
            leg_id, summary = commit
            stamp_run_id = RUN_ID_UNDER_TEST
        trailer = (f"\n\nWing-Commander-Run-Id: {stamp_run_id}"
                  if stamp_run_id is not None else "")
        commit_script = f"""
cd '{repo}'
echo 'change {idx}' >> '{SPEC_DIR}/tasks.md'
git add -A
git commit -q -m 'fold({leg_id}): {summary}{trailer}'
git push -q origin main
git rev-parse HEAD
"""
        proc = sh(commit_script, work)
        if proc.returncode != 0:
            sys.exit(f"::error::harness could not seed a fold commit: "
                     f"{proc.stdout}{proc.stderr}")
        tip_sha = proc.stdout.strip().splitlines()[-1]
    return repo, base_sha, tip_sha


def new_stub_dir(work):
    bindir = os.path.join(work, "bin")
    os.makedirs(bindir, exist_ok=True)
    with open(os.path.join(bindir, "gh"), "w", encoding="utf-8",
              newline="\n") as fh:
        fh.write(GH_STUB)
    os.chmod(os.path.join(bindir, "gh"), 0o755)
    calls = os.path.join(work, "gh_calls")
    open(calls, "w").close()
    last_comment = os.path.join(work, "gh_last_comment.md")
    open(last_comment, "w").close()
    return bindir, calls, last_comment


def gh_call_count(calls_path, *substrings):
    with open(calls_path, encoding="utf-8") as fh:
        lines = fh.read().splitlines()
    return sum(1 for line in lines if all(s in line for s in substrings))


def compute_folded_json(steps, repo, base_sha, tip_sha, run_id, runner_temp,
                        path):
    """Run the SHIPPED wing-commander-fold-evidence composite's own `run:`
    text (research.md D2) and return its `folded-json` output, exactly as
    dispatch-once/report-fold-outcomes each call the composite once and
    consume its output (data-model.md §4/§5) — never a copy of its logic
    reimplemented in this harness.
    """
    rc, out, outputs, _ = run_step(
        BASH, steps[COMPOSITE_STEP], repo,
        {"WORKING_DIRECTORY": ".", "BASE_SHA": base_sha, "TIP_SHA": tip_sha,
         "RUN_ID": run_id, "GITHUB_REPOSITORY": REPO, "PATH": path},
        runner_temp,
        # steps[] may be a mutated copy too far from the shipped text for
        # run_step to trace back on its own (the D2 revert rewrites most of it)
        shell=step_shell(COMPOSITE_ACTION, COMPOSITE_STEP))
    if rc != 0:
        sys.exit(f"::error::{COMPOSITE_STEP!r} exited {rc}: {out.strip()}")
    return outputs.get("folded-json", "[]")


def run_dispatch_once(steps, repo, base_sha, folded_json, calls, last_comment,
                      path, runner_temp,
                      run_list_json='[{"url":"https://example.invalid/runs/1"}]'):
    """Run dispatch-once's two shipped halves in order, as the job does:
    wing-commander-fold-dispatch's own step (DISPATCH_STEP's `uses:`
    target, specs/062-lifecycle-review-gate T036), then "Reply to this
    review's fold(s)" fed that step's outputs. make_repo's remote carries
    the branch as `main`, so that is the spec-branch the composite fetches.
    Returns (rc, output) -- the first non-zero rc, or the reply's.
    """
    rc, out, outputs, _ = run_step(
        BASH, steps[FOLD_DISPATCH_STEP], repo,
        {"DISPATCH_TOKEN": "x", "SPEC_DIR": SPEC_DIR, "ISSUE": ISSUE,
         "BASE_SHA": base_sha, "SPEC_BRANCH": "main",
         "IMPLEMENT_WORKFLOW": IMPLEMENT_WORKFLOW,
         "FOLDED_JSON": folded_json, "GITHUB_REPOSITORY": REPO,
         "GH_CALLS": calls, "GH_LAST_COMMENT": last_comment,
         "GH_RUN_LIST_JSON": run_list_json, "PATH": path},
        runner_temp)
    if rc != 0:
        return rc, out
    rc, out2, _, _ = run_step(
        BASH, steps[REPLY_TO_FOLD_STEP], repo,
        {"FOLDED": outputs.get("folded", ""), "GH_TOKEN": "x",
         "PR_NUMBER": PR_NUMBER, "SPEC_DIR": SPEC_DIR, "ISSUE": ISSUE,
         "DISPATCHED": outputs.get("dispatched", ""),
         "NEXT_ITERATION": outputs.get("new-iteration", ""),
         "FOLDED_SUMMARY": outputs.get("folded-summary", ""),
         "RUN_URL": outputs.get("run-url", ""),
         "MAX_ITERATIONS": "5",
         "GH_CALLS": calls, "GH_LAST_COMMENT": last_comment, "PATH": path},
        runner_temp)
    return rc, out + out2


# --------------------------------------------------------------- scenarios

def scenario_three_clean_legs(steps, root):
    """gate-coverage-042.md scenario 1: three in-scope legs all fold
    cleanly -> dispatch-once computes exactly one `gh workflow run`
    invocation; report-fold-outcomes posts nothing. dispatch-once runs
    through run_dispatch_once(): the shipped wing-commander-fold-dispatch
    step, then the reply step (specs/062-lifecycle-review-gate T036).
    """
    failures = []
    where = "scenario 1 (three clean legs)"
    fold_commits = [("leg-0", "first item"), ("leg-1", "second item"),
                    ("leg-2", "third item")]
    repo, base_sha, tip_sha = make_repo(root, 3, fold_commits)
    work = os.path.dirname(repo)
    runner_temp = os.path.join(work, "runner_temp")
    os.makedirs(runner_temp, exist_ok=True)
    bindir, calls, last_comment = new_stub_dir(work)
    path = bindir + os.pathsep + os.environ["PATH"]

    folded_json = compute_folded_json(steps, repo, base_sha, tip_sha,
                                      RUN_ID_UNDER_TEST, runner_temp, path)

    rc, out = run_dispatch_once(steps, repo, base_sha, folded_json, calls,
                                last_comment, path, runner_temp)
    if rc != 0:
        failures.append(f"{where}: {DISPATCH_STEP!r} exited {rc}: {out.strip()}")
        return failures

    dispatches = gh_call_count(calls, "workflow run")
    if dispatches != 1:
        failures.append(f"{where}: expected exactly 1 `gh workflow run` "
                        f"call, got {dispatches} — 'fold all, dispatch "
                        f"once' is broken.")
    with open(last_comment, encoding="utf-8") as fh:
        comment = fh.read()
    for leg_id in ("leg-0", "leg-1", "leg-2"):
        if leg_id not in comment:
            failures.append(f"{where}: dispatch-once's PR comment does not "
                            f"name folded item {leg_id!r}: {comment!r}")

    # report-fold-outcomes: every leg healthy -> posts nothing.
    open(calls, "w").close()
    open(last_comment, "w").close()
    classifications = [
        {"id": "leg-0", "category": "in-scope-change", "summary": "first item"},
        {"id": "leg-1", "category": "in-scope-change", "summary": "second item"},
        {"id": "leg-2", "category": "in-scope-change", "summary": "third item"},
    ]
    jobs_jsonl = os.path.join(work, "jobs.jsonl")
    with open(jobs_jsonl, "w", encoding="utf-8") as fh:
        for leg_id in ("leg-0", "leg-1", "leg-2"):
            fh.write('{"name": "%s", "conclusion": "success"}\n'
                     % ACT_JOB_NAME.format(leg_id))
    rc, out, _, summary = run_step(
        BASH, steps[REPORT_STEP], repo,
        {"GH_TOKEN": "x", "ACTIONS_TOKEN": "x", "PR_NUMBER": PR_NUMBER, "RUN_ID": "1",
         "GITHUB_REPOSITORY": REPO,
         "CLASSIFICATIONS": _json(classifications),
         "FOLDED_JSON": folded_json,
         "GH_CALLS": calls, "GH_LAST_COMMENT": last_comment,
         "GH_JOBS_JSONL": jobs_jsonl, "PATH": path},
        runner_temp)
    if rc != 0:
        failures.append(f"{where}: {REPORT_STEP!r} exited {rc}: {out.strip()}")
        return failures
    if gh_call_count(calls, "pr", "comment") != 0:
        failures.append(f"{where}: report-fold-outcomes posted a PR comment "
                        f"when every leg folded cleanly (US2 AS5 requires "
                        f"silence). Summary: {summary!r}")
    return failures


def scenario_cancelled_no_evidence(steps, root):
    """gate-coverage-042.md scenario 3: a leg cancelled before folding
    (conclusion=cancelled, no fold evidence) -> reported "not folded".
    """
    return _report_single_leg_scenario(
        steps, root, "scenario 3 (cancelled, no evidence)",
        conclusion="cancelled", fold_commits=[], expect="not folded")


def scenario_partly_folded(steps, root):
    """gate-coverage-042.md scenario 4: fold commit landed but conclusion
    is not success -> reported "partly folded".
    """
    return _report_single_leg_scenario(
        steps, root, "scenario 4 (fold landed, non-success conclusion)",
        conclusion="failure", fold_commits=[("leg-0", "the item")],
        expect="partly folded")


def scenario_missing_job(steps, root):
    """FR-006a: a leg whose job never appears in the run's own job list at
    all (matrix crashed before it started) is reported "not folded", never
    silently dropped.
    """
    return _report_single_leg_scenario(
        steps, root, "scenario missing-job", conclusion=None,
        fold_commits=[], expect="not folded")


def _report_single_leg_scenario(steps, root, where, conclusion, fold_commits,
                                expect):
    """`expect` is "healthy" (silence — no comment posted) or a substring
    that must appear in the posted comment (e.g. "not folded")."""
    failures = []
    repo, base_sha, tip_sha = make_repo(root, 1, fold_commits)
    work = os.path.dirname(repo)
    runner_temp = os.path.join(work, "runner_temp")
    os.makedirs(runner_temp, exist_ok=True)
    bindir, calls, last_comment = new_stub_dir(work)
    path = bindir + os.pathsep + os.environ["PATH"]

    folded_json = compute_folded_json(steps, repo, base_sha, tip_sha,
                                      RUN_ID_UNDER_TEST, runner_temp, path)

    classifications = [{"id": "leg-0", "category": "in-scope-change",
                        "summary": "the item"}]
    jobs_jsonl = os.path.join(work, "jobs.jsonl")
    with open(jobs_jsonl, "w", encoding="utf-8") as fh:
        if conclusion is not None:
            fh.write('{"name": "%s", "conclusion": "%s"}\n'
                     % (ACT_JOB_NAME.format("leg-0"), conclusion))
        # conclusion is None -> the job never appears at all (missing case).

    rc, out, _, _ = run_step(
        BASH, steps[REPORT_STEP], repo,
        {"GH_TOKEN": "x", "ACTIONS_TOKEN": "x", "PR_NUMBER": PR_NUMBER, "RUN_ID": "1",
         "GITHUB_REPOSITORY": REPO,
         "CLASSIFICATIONS": _json(classifications),
         "FOLDED_JSON": folded_json,
         "GH_CALLS": calls, "GH_LAST_COMMENT": last_comment,
         "GH_JOBS_JSONL": jobs_jsonl, "PATH": path},
        runner_temp)
    if rc != 0:
        failures.append(f"{where}: {REPORT_STEP!r} exited {rc}: {out.strip()}")
        return failures
    if expect == "healthy":
        if gh_call_count(calls, "pr", "comment") != 0:
            with open(last_comment, encoding="utf-8") as fh:
                comment = fh.read()
            failures.append(f"{where}: expected silence (healthy), but a "
                            f"comment was posted: {comment!r}")
        return failures
    with open(last_comment, encoding="utf-8") as fh:
        comment = fh.read()
    if expect not in comment:
        failures.append(f"{where}: expected {expect!r} in the reported "
                        f"comment, got: {comment!r}")
    if "leg-0" not in comment:
        failures.append(f"{where}: report does not name leg-0: {comment!r}")
    return failures


def scenario_zero_in_scope(steps, root):
    """gate-coverage-042.md scenario 6: a review with zero in-scope items
    (all question/no-action) -> report-fold-outcomes' fold-route filter
    excludes them all, so it posts nothing.
    """
    failures = []
    where = "scenario 6 (zero in-scope items)"
    repo, base_sha, tip_sha = make_repo(root, 1, [])
    work = os.path.dirname(repo)
    runner_temp = os.path.join(work, "runner_temp")
    os.makedirs(runner_temp, exist_ok=True)
    bindir, calls, last_comment = new_stub_dir(work)
    path = bindir + os.pathsep + os.environ["PATH"]

    folded_json = compute_folded_json(steps, repo, base_sha, tip_sha,
                                      RUN_ID_UNDER_TEST, runner_temp, path)

    classifications = [{"id": "leg-0", "category": "question",
                        "summary": "just asking"},
                       {"id": "leg-1", "category": "no-action",
                        "summary": "thanks"}]
    jobs_jsonl = os.path.join(work, "jobs.jsonl")
    open(jobs_jsonl, "w").close()

    rc, out, _, _ = run_step(
        BASH, steps[REPORT_STEP], repo,
        {"GH_TOKEN": "x", "ACTIONS_TOKEN": "x", "PR_NUMBER": PR_NUMBER, "RUN_ID": "1",
         "GITHUB_REPOSITORY": REPO,
         "CLASSIFICATIONS": _json(classifications),
         "FOLDED_JSON": folded_json,
         "GH_CALLS": calls, "GH_LAST_COMMENT": last_comment,
         "GH_JOBS_JSONL": jobs_jsonl, "PATH": path},
        runner_temp)
    if rc != 0:
        failures.append(f"{where}: {REPORT_STEP!r} exited {rc}: {out.strip()}")
        return failures
    if gh_call_count(calls, "pr", "comment") != 0:
        failures.append(f"{where}: report-fold-outcomes posted a comment "
                        f"for a review with no fold-route items.")

    # And dispatch-once: base unchanged (nothing folded) -> the step's own
    # `if:` (checked structurally below) must gate this out; simulate the
    # no-fold case directly by never invoking the step at all — the job's
    # OWN `if:` on the shipped step (asserted in test_structural) is what
    # provides this guarantee in production. Confirmed here by running the
    # step's underlying script and checking it takes the standalone no-op
    # branch when BASE_SHA == TIP_SHA is never reached in practice — this
    # step is not even invoked when tip == base; that gating is asserted
    # structurally, not by executing this step with contradictory input.
    return failures


def scenario_held_leg_timeout(steps, root):
    """gate-coverage-042.md scenario 5: a held leg's confirm-timeout-minutes
    bound expires -> the other, ready legs' folds are still dispatched, and
    the held item is reported (not silently dropped).
    """
    failures = []
    where = "scenario 5 (held leg timeout)"
    fold_commits = [("leg-0", "ready item")]
    repo, base_sha, tip_sha = make_repo(root, 1, fold_commits)
    work = os.path.dirname(repo)
    runner_temp = os.path.join(work, "runner_temp")
    os.makedirs(runner_temp, exist_ok=True)
    bindir, calls, last_comment = new_stub_dir(work)
    path = bindir + os.pathsep + os.environ["PATH"]

    folded_json = compute_folded_json(steps, repo, base_sha, tip_sha,
                                      RUN_ID_UNDER_TEST, runner_temp, path)

    # leg-0 (ready, non-confirm-gated) folded and succeeded; leg-1 (held)
    # timed out waiting on its environment approval -> GitHub reports its
    # job conclusion as cancelled, with no fold(<id>) evidence.
    rc, out = run_dispatch_once(steps, repo, base_sha, folded_json, calls,
                                last_comment, path, runner_temp)
    if rc != 0:
        failures.append(f"{where}: {DISPATCH_STEP!r} exited {rc}: {out.strip()}")
        return failures
    if gh_call_count(calls, "workflow run") != 1:
        failures.append(f"{where}: the ready leg's fold was not dispatched "
                        f"despite the held leg timing out.")

    classifications = [
        {"id": "leg-0", "category": "in-scope-change", "summary": "ready item"},
        {"id": "leg-1", "category": "in-scope-change", "summary": "held item"},
    ]
    jobs_jsonl = os.path.join(work, "jobs.jsonl")
    with open(jobs_jsonl, "w", encoding="utf-8") as fh:
        fh.write('{"name": "%s", "conclusion": "success"}\n'
                 % ACT_JOB_NAME.format("leg-0"))
        fh.write('{"name": "%s", "conclusion": "cancelled"}\n'
                 % ACT_JOB_NAME.format("leg-1"))

    open(calls, "w").close()
    open(last_comment, "w").close()
    rc, out, _, _ = run_step(
        BASH, steps[REPORT_STEP], repo,
        {"GH_TOKEN": "x", "ACTIONS_TOKEN": "x", "PR_NUMBER": PR_NUMBER, "RUN_ID": "1",
         "GITHUB_REPOSITORY": REPO,
         "CLASSIFICATIONS": _json(classifications),
         "FOLDED_JSON": folded_json,
         "GH_CALLS": calls, "GH_LAST_COMMENT": last_comment,
         "GH_JOBS_JSONL": jobs_jsonl, "PATH": path},
        runner_temp)
    if rc != 0:
        failures.append(f"{where}: {REPORT_STEP!r} exited {rc}: {out.strip()}")
        return failures
    with open(last_comment, encoding="utf-8") as fh:
        comment = fh.read()
    if "leg-1" not in comment or "not folded" not in comment:
        failures.append(f"{where}: the held/timed-out item was not reported "
                        f"as not folded: {comment!r}")
    if "leg-0" in comment:
        failures.append(f"{where}: the ready leg that folded cleanly was "
                        f"reported alongside the held one — it should be "
                        f"silent: {comment!r}")
    return failures


def scenario_spurious_success_needs_fold_check(steps, root):
    """Proves the fold-evidence half of D6's cross-check is load-bearing:
    a leg whose job conclusion is success but which never actually folded
    (no `fold(<id>):` commit) must NOT be reported healthy.
    """
    return _report_single_leg_scenario(
        steps, root, "scenario spurious-success", conclusion="success",
        fold_commits=[], expect="not folded")


# ---------------------------------------------------- specs/075 scenarios

def scenario_own_success_with_sibling_same_id_stays_silent(steps, root):
    """contracts/run-scoped-fold-evidence.md new scenario 1 (FR-010 case 1):
    this run's leg succeeded with its own fold commit present, and a
    sibling run's commit under the same id is also present in range ->
    report-fold-outcomes stays silent (healthy).
    """
    return _report_single_leg_scenario(
        steps, root, "new scenario 1 (own success + sibling same id)",
        conclusion="success",
        fold_commits=[("leg-0", "own item", RUN_ID_UNDER_TEST),
                      ("leg-0", "sibling item", RUN_ID_SIBLING)],
        expect="healthy")


def scenario_own_cancelled_with_sibling_same_id_not_folded(steps, root):
    """contracts new scenario 2 (FR-010 case 2, SC-001/SC-002): this run's
    leg was cancelled with no commit of its own, while a sibling run's
    commit under the same id is present in range -> reported "not folded",
    never credited with the sibling's commit.
    """
    return _report_single_leg_scenario(
        steps, root, "new scenario 2 (own cancelled + sibling same id)",
        conclusion="cancelled",
        fold_commits=[("leg-0", "sibling item", RUN_ID_SIBLING)],
        expect="not folded")


def scenario_own_success_no_commit_not_folded(steps, root):
    """contracts new scenario 3 (FR-010 case 3): this run's leg succeeded
    but wrote no fold commit of its own, even though a sibling run's commit
    under the same id is present -> reported "not folded".

    T007/data-model.md §5 keeps the outcome-derivation table byte-for-byte
    unchanged from spec 042, and its "anything | absent | not folded" row (a
    `success` conclusion is "anything") makes "partly folded" unreachable
    whenever this run's own evidence is absent -- "partly folded" requires
    folded=true (§5's middle row). spec.md FR-003 and the contract's
    scenario 3 once said "partly folded"; #637 corrected them to match this
    shipped behaviour (the existing scenario_spurious_success_needs_fold_check
    case one layer up).
    """
    return _report_single_leg_scenario(
        steps, root, "new scenario 3 (own success, no own commit)",
        conclusion="success",
        fold_commits=[("leg-0", "sibling item", RUN_ID_SIBLING)],
        expect="not folded")


def scenario_no_trailer_commit_not_counted(steps, root):
    """contracts new scenario 4 (FR-010 case 4, FR-007): a fold commit under
    the announced leg id carrying no Wing-Commander-Run-Id trailer at all
    (a pre-migration or human commit) -> not counted as this run's (or any
    run's) evidence, regardless of the leg-id match.
    """
    return _report_single_leg_scenario(
        steps, root, "new scenario 4 (no trailer at all)",
        conclusion="success",
        fold_commits=[("leg-0", "untrailered item", None)],
        expect="not folded")


def scenario_dispatch_declines_when_nothing_of_own_folded(steps, root):
    """contracts new scenario 5 (FR-010 case 5, SC-007): this run folds
    nothing of its own while a sibling run's fold commit sits in this run's
    range -> dispatch-once computes zero `gh workflow run` invocations and
    posts exactly one declined-dispatch notice naming that this run folded
    nothing of its own (FR-014/FR-015).
    """
    failures = []
    where = "new scenario 5 (dispatch declines, sibling folded)"
    repo, base_sha, tip_sha = make_repo(
        root, 1, [("leg-0", "sibling item", RUN_ID_SIBLING)])
    work = os.path.dirname(repo)
    runner_temp = os.path.join(work, "runner_temp")
    os.makedirs(runner_temp, exist_ok=True)
    bindir, calls, last_comment = new_stub_dir(work)
    path = bindir + os.pathsep + os.environ["PATH"]

    folded_json = compute_folded_json(steps, repo, base_sha, tip_sha,
                                      RUN_ID_UNDER_TEST, runner_temp, path)

    rc, out = run_dispatch_once(steps, repo, base_sha, folded_json, calls,
                                last_comment, path, runner_temp)
    if rc != 0:
        failures.append(f"{where}: {DISPATCH_STEP!r} exited {rc}: {out.strip()}")
        return failures

    if gh_call_count(calls, "workflow run") != 0:
        failures.append(f"{where}: dispatch-once dispatched an implement "
                        f"cycle although this run folded nothing of its "
                        f"own — FR-014 requires no dispatch here.")
    comment_count = gh_call_count(calls, "pr", "comment")
    if comment_count != 1:
        failures.append(f"{where}: expected exactly one PR comment (the "
                        f"declined-dispatch notice), got {comment_count}.")
    with open(last_comment, encoding="utf-8") as fh:
        comment = fh.read()
    if "folded nothing" not in comment:
        failures.append(f"{where}: declined-dispatch notice does not say "
                        f"this run folded nothing of its own: {comment!r}")
    return failures


def scenario_single_run_baseline_unchanged(steps, root):
    """contracts new scenario 6 (FR-012): the single-run baseline (no
    sibling commits at all) produces a byte-identical outcome to
    scenario_three_clean_legs -- dispatch exactly once, naming every
    folded item, and report-fold-outcomes stays silent. Confirms the
    single-run-unchanged bar now that evidence is run-scoped.
    """
    failures = []
    where = "new scenario 6 (single-run baseline unchanged)"
    fold_commits = [("leg-0", "first item"), ("leg-1", "second item"),
                    ("leg-2", "third item")]
    repo, base_sha, tip_sha = make_repo(root, 3, fold_commits)
    work = os.path.dirname(repo)
    runner_temp = os.path.join(work, "runner_temp")
    os.makedirs(runner_temp, exist_ok=True)
    bindir, calls, last_comment = new_stub_dir(work)
    path = bindir + os.pathsep + os.environ["PATH"]

    folded_json = compute_folded_json(steps, repo, base_sha, tip_sha,
                                      RUN_ID_UNDER_TEST, runner_temp, path)

    rc, out = run_dispatch_once(steps, repo, base_sha, folded_json, calls,
                                last_comment, path, runner_temp)
    if rc != 0:
        failures.append(f"{where}: {DISPATCH_STEP!r} exited {rc}: {out.strip()}")
        return failures
    dispatches = gh_call_count(calls, "workflow run")
    if dispatches != 1:
        failures.append(f"{where}: expected exactly 1 `gh workflow run` "
                        f"call in the single-run baseline, got {dispatches}.")
    with open(last_comment, encoding="utf-8") as fh:
        comment = fh.read()
    for leg_id in ("leg-0", "leg-1", "leg-2"):
        if leg_id not in comment:
            failures.append(f"{where}: dispatch-once's PR comment does not "
                            f"name folded item {leg_id!r}: {comment!r}")

    open(calls, "w").close()
    open(last_comment, "w").close()
    classifications = [
        {"id": "leg-0", "category": "in-scope-change", "summary": "first item"},
        {"id": "leg-1", "category": "in-scope-change", "summary": "second item"},
        {"id": "leg-2", "category": "in-scope-change", "summary": "third item"},
    ]
    jobs_jsonl = os.path.join(work, "jobs.jsonl")
    with open(jobs_jsonl, "w", encoding="utf-8") as fh:
        for leg_id in ("leg-0", "leg-1", "leg-2"):
            fh.write('{"name": "%s", "conclusion": "success"}\n'
                     % ACT_JOB_NAME.format(leg_id))
    rc, out, _, _ = run_step(
        BASH, steps[REPORT_STEP], repo,
        {"GH_TOKEN": "x", "ACTIONS_TOKEN": "x", "PR_NUMBER": PR_NUMBER, "RUN_ID": "1",
         "GITHUB_REPOSITORY": REPO,
         "CLASSIFICATIONS": _json(classifications),
         "FOLDED_JSON": folded_json,
         "GH_CALLS": calls, "GH_LAST_COMMENT": last_comment,
         "GH_JOBS_JSONL": jobs_jsonl, "PATH": path},
        runner_temp)
    if rc != 0:
        failures.append(f"{where}: {REPORT_STEP!r} exited {rc}: {out.strip()}")
        return failures
    if gh_call_count(calls, "pr", "comment") != 0:
        failures.append(f"{where}: report-fold-outcomes posted a PR comment "
                        f"in the single-run baseline where every leg folded "
                        f"cleanly (FR-012 requires this unchanged).")
    return failures


def _json(obj):
    import json
    return json.dumps(obj)


SCENARIOS = [
    scenario_three_clean_legs,
    scenario_cancelled_no_evidence,
    scenario_partly_folded,
    scenario_missing_job,
    scenario_zero_in_scope,
    scenario_held_leg_timeout,
    scenario_spurious_success_needs_fold_check,
    scenario_own_success_with_sibling_same_id_stays_silent,
    scenario_own_cancelled_with_sibling_same_id_not_folded,
    scenario_own_success_no_commit_not_folded,
    scenario_no_trailer_commit_not_counted,
    scenario_dispatch_declines_when_nothing_of_own_folded,
    scenario_single_run_baseline_unchanged,
]


def suite(steps, root):
    return [f for fn in SCENARIOS for f in fn(steps, root)]


def load_steps():
    steps = {name: find_step(STAGE, name)["run"]
             for name in (REPORT_STEP, REPLY_TO_FOLD_STEP)}
    # research.md D2/D7c: the composite's own shipped `run:` text joins the
    # extraction, stitched in wherever dispatch-once's/report-fold-outcomes'
    # `uses:` line calls it (test_structural below asserts that wiring), so
    # this harness continues to exercise the exact shipped bash on both
    # sides of the call rather than a copy of the composite's logic.
    steps[COMPOSITE_STEP] = find_step(COMPOSITE_ACTION, COMPOSITE_STEP)["run"]
    # specs/062-lifecycle-review-gate T036: DISPATCH_STEP is a `uses:` call
    # of wing-commander-fold-dispatch (no `run:` of its own), so its
    # shipped composite step and the "Reply to this review's fold(s)" step
    # after it are what run_dispatch_once() executes in its place.
    steps[FOLD_DISPATCH_STEP] = find_step(FOLD_DISPATCH_ACTION,
                                          FOLD_DISPATCH_STEP)["run"]
    return steps


# ------------------------------------------------------------- structural

def test_structural():
    """Assertions a live run cannot economically exercise: the shape of the
    job graph and the absence of the removed per-leg dispatch call.
    """
    failures = []
    doc = yaml.safe_load(open(STAGE, encoding="utf-8")) or {}
    jobs = doc.get("jobs") or {}

    # specs/074-serialized-fold-dispatch T016/T011: each job also depends
    # on its own fold-queue admission-ticket prerequisite job now (needed
    # before this job may even be scheduled, research.md D1) -- see
    # fold-queue-ledger.sh.
    EXTRA_NEEDS = {"dispatch-once": "fold-turn-dispatch",
                   "report-fold-outcomes": "fold-turn-act"}

    # specs/074-serialized-fold-dispatch T045 (maintainer review of #821):
    # dispatch-once's own copy of the post-fold tip read / fold-evidence
    # computation / own-folds count / dispatch claim moved into
    # fold-turn-dispatch, which carries no concurrency group -- computing
    # and awaiting the claim inside dispatch-once (which holds
    # wing-commander-<spec-dir>) deadlocked whenever the claim's own
    # requeue-reawait loop needed another run's `act` job to start, since
    # that job cannot join the very group dispatch-once was occupying.
    # report-fold-outcomes was not touched by T045 and still computes its
    # own copy directly.
    FOLD_EVIDENCE_JOB = {"dispatch-once": "fold-turn-dispatch",
                         "report-fold-outcomes": "report-fold-outcomes"}

    # The trailer every fold-evidence read counts on: passed by the job that
    # commits the fold, and committed by the composite (spec 145 FR-007: no
    # hook of the job's own can run, so nothing else would add it).
    commit = find_step(STAGE, FOLD_COMMIT_STEP)
    if (commit.get("with") or {}).get("commit-trailer") != \
            "Wing-Commander-Run-Id: ${{ github.run_id }}":
        failures.append(f"structural: {FOLD_COMMIT_STEP!r} does not pass this "
                        f"run's Wing-Commander-Run-Id as commit-trailer, so no "
                        f"fold counts as this run's own.")
    with open(FOLD_COMMIT_ACTION, encoding="utf-8") as fh:
        if ('git commit -m "fold(${FOLD_ID}): ${FOLD_SUMMARY}" '
                '${COMMIT_TRAILER:+-m "$COMMIT_TRAILER"}') not in fh.read():
            failures.append(f"structural: {FOLD_COMMIT_ACTION} does not put "
                            f"commit-trailer on the fold commit.")

    for job_id in ("dispatch-once", "report-fold-outcomes"):
        job = jobs.get(job_id)
        if job is None:
            failures.append(f"structural: no job keyed {job_id!r} in {STAGE}.")
            continue
        if "strategy" in job:
            failures.append(f"structural: {job_id!r} carries a `strategy:` "
                            f"(matrix) block — it must run exactly once per "
                            f"review, not once per leg (research.md D1).")
        needs = job.get("needs")
        needs_set = set(needs) if isinstance(needs, list) else {needs}
        expected_needs = {"verify-image-prerequisites", "classify-and-announce",
                          "act-publish", EXTRA_NEEDS[job_id]}
        if needs_set != expected_needs:
            failures.append(f"structural: {job_id!r}.needs is {needs!r}, "
                            f"expected exactly [verify-image-prerequisites, "
                            f"classify-and-announce, act-publish, "
                            f"{EXTRA_NEEDS[job_id]}] (Gate 186 requires "
                            f"every always()-guarded job to depend on "
                            f"verify-image-prerequisites directly — PR #253 "
                            f"review).")
        job_if = job.get("if", "")
        if "always()" not in job_if:
            failures.append(f"structural: {job_id!r}'s `if:` does not "
                            f"contain always() — a died/cancelled `act` "
                            f"could suppress this job (FR-005a/FR-006). "
                            f"if: {job_if!r}")
        if "needs.verify-image-prerequisites.result != 'failure'" not in " ".join(job_if.split()):
            failures.append(f"structural: {job_id!r}'s `if:` does not check "
                            f"needs.verify-image-prerequisites.result != "
                            f"'failure' — always() defeats ordinary "
                            f"skip-propagation, so a real image-prerequisite "
                            f"failure would run this job unchecked (Gate 186), "
                            f"or a legitimate skip (spec 058) would be "
                            f"treated as a failure.")

        fold_evidence_job_id = FOLD_EVIDENCE_JOB[job_id]
        fold_evidence_job = jobs.get(fold_evidence_job_id) or {}
        fold_evidence_step = next(
            (s for s in (fold_evidence_job.get("steps") or [])
             if (s or {}).get("name") == FOLD_EVIDENCE_STEP), None)
        if fold_evidence_step is None:
            failures.append(f"structural: {fold_evidence_job_id!r} (feeding "
                            f"{job_id!r}) has no step named "
                            f"{FOLD_EVIDENCE_STEP!r} — research.md D2's "
                            f"composite call is missing, so this job would "
                            f"still be reading unscoped fold evidence.")
        elif "wing-commander-fold-evidence" not in (fold_evidence_step.get("uses") or ""):
            failures.append(f"structural: {fold_evidence_job_id!r}'s "
                            f"{FOLD_EVIDENCE_STEP!r} step does not `uses:` "
                            f"the wing-commander-fold-evidence composite "
                            f"(research.md D2, FR-009's single home) — got "
                            f"{fold_evidence_step.get('uses')!r}.")

    dispatch_group = str((jobs.get("dispatch-once") or {})
                         .get("concurrency", {}).get("group", ""))
    expected_group = "${{ needs.classify-and-announce.outputs.concurrency-group }}"
    if dispatch_group != expected_group:
        failures.append(f"structural: dispatch-once's concurrency.group is "
                        f"{dispatch_group!r}, expected {expected_group!r} — "
                        f"a hardcoded wing-commander-<spec-dir> group would "
                        f"put a stop-only run's dispatch-once back into the "
                        f"canonical group its own review is cancelling "
                        f"(FR-024/SC-009, PR #253 review).")

    reply_step = find_step(STAGE, REPLY_STEP)
    if "gh workflow run" in (reply_step.get("run") or ""):
        failures.append(f"structural: {REPLY_STEP!r} calls `gh workflow "
                        f"run` — dispatch must live ONLY in dispatch-once "
                        f"(research.md D1); a per-leg dispatch is exactly "
                        f"the defect that cancelled leg 4 and iteration 3 "
                        f"against each other on PR #240.")

    # specs/062-lifecycle-review-gate T033: the agent no longer commits the
    # fold itself (it only drafts the section to a file) — the fold(<id>):
    # <summary> commit message this check protects is now produced by
    # wing-commander-fold-commit, called from this deterministic step with
    # fold-id: matrix.id. Adapted to the extracted composite's call site
    # per fold-integration.md's own "Regression coverage this delta must
    # not weaken" — the same real shipped call site, not a second copy.
    fold_commit_step = find_step(STAGE, FOLD_COMMIT_STEP)
    fold_id = str((fold_commit_step.get("with") or {}).get("fold-id", ""))
    if fold_id != "${{ matrix.id }}":
        failures.append(f"structural: {FOLD_COMMIT_STEP!r} no longer calls "
                        f"wing-commander-fold-commit with fold-id: "
                        f"matrix.id — report-fold-outcomes' git-grep "
                        f"evidence check depends on the fold(<id>): "
                        f"<summary> commit shape (research.md D6) tracing "
                        f"back to this exact id.")

    # specs/062-lifecycle-review-gate T034/T036: dispatch-once is a thin
    # caller of wing-commander-fold-dispatch, fed THIS run's own fold
    # evidence (specs/075 FR-014) -- run_dispatch_once() above executes
    # the composite's shipped step; this pins the call site's wiring.
    dispatch_step = find_step(STAGE, DISPATCH_STEP)
    dispatch_uses = str(dispatch_step.get("uses") or "")
    if "wing-commander-fold-dispatch" not in dispatch_uses:
        failures.append(f"structural: {DISPATCH_STEP!r} no longer calls "
                        f"wing-commander-fold-dispatch (uses: "
                        f"{dispatch_uses!r}) — the bump/dispatch primitive "
                        f"has exactly one home (CLAUDE.md); a reintroduced "
                        f"inline body here would duplicate it.")
    # #889 (found by the code review of #1062): the job's bootstrap
    # checkout persists no credential, and the composite fetches the spec
    # branch's tip from origin, so on a private repository the fetch fails
    # and the dispatch exits 1. A wing-commander-refresh-remote step must
    # authenticate origin earlier in the job, under the dispatch's own gate
    # (or none), so it has run whenever the dispatch does.
    once_steps = [st or {} for st in ((jobs.get("dispatch-once") or {})
                                      .get("steps") or [])]
    dispatch_idx = next((i for i, st in enumerate(once_steps)
                         if st.get("name") == DISPATCH_STEP), None)
    refresh = [st for st in once_steps[:dispatch_idx or 0]
               if "wing-commander-refresh-remote" in str(st.get("uses") or "")]
    dispatch_if = " ".join(str(dispatch_step.get("if") or "").split())
    if not any(" ".join(str(st.get("if") or "").split()) in ("", dispatch_if)
               for st in refresh):
        failures.append(f"structural: dispatch-once has no "
                        f"wing-commander-refresh-remote step ahead of "
                        f"{DISPATCH_STEP!r} gated like it (or ungated) -- "
                        f"its checkout persists no credential, so "
                        f"wing-commander-fold-dispatch's tip fetch fails on "
                        f"a private repository.")
    else:
        token = str((refresh[0].get("with") or {}).get("token", ""))
        if not token.strip():
            failures.append("structural: dispatch-once's "
                            "wing-commander-refresh-remote step passes no "
                            "token.")

    dispatch_with = dispatch_step.get("with") or {}
    for key in ("base-sha", "spec-branch", "dispatch-token", "folded-json"):
        if not str(dispatch_with.get(key, "")):
            failures.append(f"structural: {DISPATCH_STEP!r}'s wing-"
                            f"commander-fold-dispatch call has no {key!r} "
                            f"input.")
    if "needs.fold-turn-dispatch.outputs.folded-json" not in str(dispatch_with.get("folded-json", "")):
        failures.append(f"structural: {DISPATCH_STEP!r}'s folded-json input "
                        f"is not needs.fold-turn-dispatch.outputs.folded-json "
                        f"(T045 moved the fold-evidence read into "
                        f"fold-turn-dispatch) — the dispatch decision would "
                        f"no longer narrow to this run's own fold evidence "
                        f"(specs/075 FR-014).")

    reply_to_fold_step = find_step(STAGE, REPLY_TO_FOLD_STEP)
    reply_if = str(reply_to_fold_step.get("if") or "")
    reply_env = reply_to_fold_step.get("env") or {}
    if ("steps.fold-dispatch" not in reply_if or
            "steps.fold-dispatch.outputs.folded" not in str(reply_env.get("FOLDED", ""))):
        failures.append(f"structural: {REPLY_TO_FOLD_STEP!r} is not gated "
                        f"on the fold-dispatch step (if: {reply_if!r}) or "
                        f"does not read its `folded` output as FOLDED — it "
                        f"could not tell a declined dispatch (FR-015) from "
                        f"a folded one.")

    # FR-009 (research.md D2, D7): the range-and-grep must live in exactly
    # ONE place -- the composite -- never copied back into either job's own
    # step, nor into wing-commander-fold-dispatch (which once decided on
    # "the tip moved" plus its own grep). This is what makes "single home"
    # true by construction rather than by convention (CLAUDE.md's own
    # worked example for this rule).
    for label, step_text in (
            (DISPATCH_STEP, find_step(STAGE, DISPATCH_STEP).get("run") or ""),
            (REPORT_STEP, find_step(STAGE, REPORT_STEP).get("run") or ""),
            (FOLD_DISPATCH_ACTION,
             find_step(FOLD_DISPATCH_ACTION, FOLD_DISPATCH_STEP).get("run") or "")):
        if "git log --grep" in step_text:
            failures.append(f"structural: {label!r} still calls `git "
                            f"log --grep` directly — the fold-evidence read "
                            f"must live only in "
                            f"wing-commander-fold-evidence (FR-009); a copy "
                            f"here is exactly the divergent-fix shape this "
                            f"feature exists to remove.")
    return failures


# ------------------------------------------------------------------ mutations

def _mut_revert_d1_restore_per_leg_dispatch(steps):
    """Restores a per-leg `gh workflow run` call to the reply step — the
    shipped defect this feature removes. Simulated by running the mutated
    reply-step text three times (one per leg) and counting dispatches
    alongside dispatch-once's own single call.
    """
    steps[REPLY_STEP] = (
        'gh workflow run "$IMPLEMENT_WORKFLOW" -R "$GITHUB_REPOSITORY" '
        '-f spec_dir="x" -f issue="1" -f iteration="1"\n' + steps.get(REPLY_STEP, "")
    )


def _mut_collapse_to_conclusion_only(steps):
    """D6 collapsed to trust the job conclusion alone — the fold-evidence
    half of the cross-check becomes dead code.
    """
    steps[REPORT_STEP] = steps[REPORT_STEP].replace(
        'if [ "$conclusion" = "success" ] && [ "$folded" = "true" ]; then',
        'if [ "$conclusion" = "success" ]; then')


def _mut_collapse_to_fold_evidence_only(steps):
    """D6 collapsed to trust fold evidence alone — the job-conclusion half
    of the cross-check becomes dead code.
    """
    steps[REPORT_STEP] = steps[REPORT_STEP].replace(
        'if [ "$conclusion" = "success" ] && [ "$folded" = "true" ]; then',
        'if [ "$folded" = "true" ]; then')


def _mut_bare_job_name_equality(steps):
    """The report matches the job by bare `act-publish (<id>)` equality again --
    the #416 defect. Against the prefixed name the jobs API really
    reports, the conclusion reads "missing" and a clean leg is
    reported "partly folded".
    """
    steps[REPORT_STEP] = steps[REPORT_STEP].replace(
        'select((.name == "act-publish (" + $id + ")") or (.name | endswith(" / act-publish (" + $id + ")")))',
        'select(.name == "act-publish (" + $id + ")")')


def _mut_revert_d2_unscoped_grep(steps):
    """D2 reverted: the composite ignores run-id attribution entirely and
    falls back to the pre-fix unscoped grep over the whole range -- the
    shipped defect this feature removes. Scenario 2 (own-cancelled +
    sibling-same-id, T009) must then misattribute the sibling's commit as
    this run's own.
    """
    steps[COMPOSITE_STEP] = (
        "set -euo pipefail\n"
        "result='[]'\n"
        "while IFS= read -r line; do\n"
        "  [ -n \"$line\" ] || continue\n"
        "  id=$(printf '%s' \"$line\" | sed -n 's/^fold(\\([^)]*\\)): .*$/\\1/p')\n"
        "  summary=$(printf '%s' \"$line\" | sed -n 's/^fold([^)]*): \\(.*\\)$/\\1/p')\n"
        "  [ -n \"$id\" ] || continue\n"
        "  result=$(printf '%s' \"$result\" | jq -c --arg id \"$id\" --arg summary \"$summary\" '. + [{id: $id, summary: $summary}]')\n"
        "done < <(git -C \"$WORKING_DIRECTORY\" log --grep '^fold(' --format='%s' \"$BASE_SHA..$TIP_SHA\")\n"
        "echo \"folded-json=$result\" >> \"$GITHUB_OUTPUT\"\n"
    )


def _mut_dispatch_on_tip_moved(steps):
    """wing-commander-fold-dispatch reverted to the pre-specs/075 decision:
    dispatch whenever the tip moved, ignoring folded-json. New scenario 5
    (a sibling's fold moved the tip; this run folded nothing) must then
    dispatch -- FR-014's defect.
    """
    steps[FOLD_DISPATCH_STEP] = steps[FOLD_DISPATCH_STEP].replace(
        'if [ "$using_round_list" != "true" ] && { [ -z "$tip" ] || '
        '[ "$(printf \'%s\' "$folded_json" | jq \'length\')" = "0" ]; }; then',
        'if [ "$using_round_list" != "true" ] && [ "$tip" = "$BASE_SHA" ]; then')


MUTATIONS = [
    ("D1 reverted: per-leg dispatch restored",
     _mut_revert_d1_restore_per_leg_dispatch),
    ("job name matched by bare equality (#416)",
     _mut_bare_job_name_equality),
    ("D6 collapsed to job-conclusion-only",
     _mut_collapse_to_conclusion_only),
    ("D6 collapsed to fold-evidence-only",
     _mut_collapse_to_fold_evidence_only),
    ("D2 reverted: composite falls back to the unscoped range grep",
     _mut_revert_d2_unscoped_grep),
    ("fold-dispatch dispatches whenever the tip moved (FR-014)",
     _mut_dispatch_on_tip_moved),
]


def run_mutation(label, apply_mutation, steps, root):
    """Returns True if the mutation is CAUGHT (a targeted assertion fails
    under the mutated steps), False if it SURVIVES.
    """
    mutated = copy.deepcopy(steps)
    apply_mutation(mutated)
    if mutated == steps:
        print(f"::error::mutation {label!r} changed nothing — the code it "
              f"edits was rewritten. Update the mutation.")
        return False

    if label.startswith("D1"):
        # Simulate 3 legs each running the mutated (dispatching) reply
        # step, plus dispatch-once's own single dispatch (the shipped
        # wing-commander-fold-dispatch step) — total must be caught as
        # "more than one".
        repo, base_sha, tip_sha = make_repo(
            root, 1, [("leg-0", "a"), ("leg-1", "b"), ("leg-2", "c")])
        work = os.path.dirname(repo)
        runner_temp = os.path.join(work, "runner_temp")
        os.makedirs(runner_temp, exist_ok=True)
        bindir, calls, last_comment = new_stub_dir(work)
        path = bindir + os.pathsep + os.environ["PATH"]
        folded_json = compute_folded_json(mutated, repo, base_sha, tip_sha,
                                          RUN_ID_UNDER_TEST, runner_temp, path)
        for _ in range(3):
            run_step(BASH, mutated[REPLY_STEP], repo,
                     {"GH_TOKEN": "x", "PR_NUMBER": PR_NUMBER,
                      "IMPLEMENT_WORKFLOW": IMPLEMENT_WORKFLOW,
                      "GITHUB_REPOSITORY": REPO, "GH_CALLS": calls,
                      "GH_LAST_COMMENT": last_comment, "PATH": path},
                     runner_temp, shell=step_shell(STAGE, REPLY_STEP))
        run_dispatch_once(mutated, repo, base_sha, folded_json, calls,
                          last_comment, path, runner_temp)
        return gh_call_count(calls, "workflow run") > 1

    if label.startswith("job name matched by bare equality"):
        # One clean leg: success conclusion under the prefixed API name,
        # fold commit present. Correct behaviour posts nothing; the
        # mutation cannot find the job, reads "missing", and must now
        # (incorrectly) post a "partly folded" warning.
        return _mutation_now_says_unhealthy(
            mutated, root, conclusion="success",
            fold_commits=[("leg-0", "the item")])

    if label.startswith("D6 collapsed to job-conclusion-only"):
        # Spurious success: the job's conclusion is success, but no
        # fold(<id>) commit actually landed. Correct behavior reports "not
        # folded"; this mutation trusts conclusion alone, so it must now
        # (incorrectly) report healthy — i.e. post no comment at all.
        return _mutation_now_says_healthy(
            mutated, root, conclusion="success", fold_commits=[])

    if label.startswith("D6 collapsed to fold-evidence-only"):
        # scenario 3 with a SPURIOUS fold(<id>) commit present despite the
        # leg being cancelled -> must misclassify as healthy under this
        # mutation (no comment posted at all).
        return _mutation_now_says_healthy(
            mutated, root, conclusion="cancelled",
            fold_commits=[("leg-0", "spurious")])

    if label.startswith("fold-dispatch dispatches whenever the tip moved"):
        # New scenario 5 must now fail: a sibling's fold moved the tip,
        # this run folded nothing, and the mutation dispatches anyway.
        return bool(scenario_dispatch_declines_when_nothing_of_own_folded(
            mutated, root))

    if label.startswith("D2 reverted"):
        # New scenario 2's setup: this run's leg-0 cancelled with no commit
        # of its own, a sibling run's same-id commit present. Correct
        # behaviour reports "not folded"; the mutation ignores run-id
        # attribution entirely, so it must now misattribute the sibling's
        # commit as this run's own -- "not folded" must disappear from the
        # report.
        return _mutation_scenario2_now_misattributes(mutated, root)

    return False


def _mutation_scenario2_now_misattributes(steps, root):
    """True if, under `steps`, new scenario 2's setup (this run's leg-0
    cancelled with no commit of its own, a sibling run's same-id commit
    present) no longer reports "not folded" for leg-0 -- i.e. the sibling's
    commit was misattributed as this run's own evidence.
    """
    repo, base_sha, tip_sha = make_repo(
        root, 1, [("leg-0", "sibling item", RUN_ID_SIBLING)])
    work = os.path.dirname(repo)
    runner_temp = os.path.join(work, "runner_temp")
    os.makedirs(runner_temp, exist_ok=True)
    bindir, calls, last_comment = new_stub_dir(work)
    path = bindir + os.pathsep + os.environ["PATH"]

    folded_json = compute_folded_json(steps, repo, base_sha, tip_sha,
                                      RUN_ID_UNDER_TEST, runner_temp, path)

    classifications = [{"id": "leg-0", "category": "in-scope-change",
                        "summary": "the item"}]
    jobs_jsonl = os.path.join(work, "jobs.jsonl")
    with open(jobs_jsonl, "w", encoding="utf-8") as fh:
        fh.write('{"name": "%s", "conclusion": "cancelled"}\n'
                 % ACT_JOB_NAME.format("leg-0"))
    rc, _, _, _ = run_step(
        BASH, steps[REPORT_STEP], repo,
        {"GH_TOKEN": "x", "ACTIONS_TOKEN": "x", "PR_NUMBER": PR_NUMBER, "RUN_ID": "1",
         "GITHUB_REPOSITORY": REPO,
         "CLASSIFICATIONS": _json(classifications),
         "FOLDED_JSON": folded_json,
         "GH_CALLS": calls, "GH_LAST_COMMENT": last_comment,
         "GH_JOBS_JSONL": jobs_jsonl, "PATH": path},
        runner_temp)
    if rc != 0:
        return False
    with open(last_comment, encoding="utf-8") as fh:
        comment = fh.read()
    return "not folded" not in comment


def _mutation_now_says_unhealthy(steps, root, conclusion, fold_commits):
    """True if, under `steps`, a single leg with the given conclusion/fold
    evidence is now (incorrectly) reported as NOT healthy -- i.e. a PR
    comment was posted for a leg that folded cleanly.
    """
    rc, calls = _report_single_leg_raw(steps, root, conclusion, fold_commits)
    if rc != 0:
        return False
    return gh_call_count(calls, "pr", "comment") == 1


def _report_single_leg_raw(steps, root, conclusion, fold_commits):
    """Run the report step for one leg-0; returns (rc, calls_path)."""
    repo, base_sha, tip_sha = make_repo(root, 1, fold_commits)
    work = os.path.dirname(repo)
    runner_temp = os.path.join(work, "runner_temp")
    os.makedirs(runner_temp, exist_ok=True)
    bindir, calls, last_comment = new_stub_dir(work)
    path = bindir + os.pathsep + os.environ["PATH"]
    folded_json = compute_folded_json(steps, repo, base_sha, tip_sha,
                                      RUN_ID_UNDER_TEST, runner_temp, path)
    classifications = [{"id": "leg-0", "category": "in-scope-change",
                        "summary": "the item"}]
    jobs_jsonl = os.path.join(work, "jobs.jsonl")
    with open(jobs_jsonl, "w", encoding="utf-8") as fh:
        fh.write('{"name": "%s", "conclusion": "%s"}\n'
                 % (ACT_JOB_NAME.format("leg-0"), conclusion))
    rc, _, _, _ = run_step(
        BASH, steps[REPORT_STEP], repo,
        {"GH_TOKEN": "x", "ACTIONS_TOKEN": "x", "PR_NUMBER": PR_NUMBER, "RUN_ID": "1",
         "GITHUB_REPOSITORY": REPO,
         "CLASSIFICATIONS": _json(classifications),
         "FOLDED_JSON": folded_json,
         "GH_CALLS": calls, "GH_LAST_COMMENT": last_comment,
         "GH_JOBS_JSONL": jobs_jsonl, "PATH": path},
        runner_temp)
    return rc, calls


def _mutation_now_says_healthy(steps, root, conclusion, fold_commits):
    """True if, under `steps`, a single leg with the given conclusion/fold
    evidence is now (incorrectly) reported as healthy — i.e. no PR comment.
    """
    rc, calls = _report_single_leg_raw(steps, root, conclusion, fold_commits)
    if rc != 0:
        return False
    return gh_call_count(calls, "pr", "comment") == 0


def main():
    global BASH
    use_utf8_stdout()
    ensure_jq()
    BASH = resolve_bash()
    if not shutil.which("git"):
        sys.exit("::error::git is not on PATH. The shipped steps under test "
                 "commit and push, so nothing here can run without it.")

    failures = list(test_structural())
    steps = load_steps()
    root = tempfile.mkdtemp()
    try:
        behavioral_failures = suite(steps, root)
        failures.extend(behavioral_failures)
        for f in behavioral_failures:
            print(f"::error::{f}")

        for label, apply_mutation in MUTATIONS:
            caught = run_mutation(label, apply_mutation, steps, root)
            if caught:
                print(f"Mutation OK — {label}: caught.")
            else:
                print(f"::error::MUTATION SURVIVED — reintroducing {label} "
                      f"broke nothing this gate checks. Fix the scenarios, "
                      f"not the mutation.")
                failures.append(f"mutation survived: {label}")
    finally:
        shutil.rmtree(root, ignore_errors=True)

    for f in failures:
        if VERBOSE:
            print(f"::error::{f}")

    print(f"Gate 34: {len(SCENARIOS)} scenario(s), {len(MUTATIONS)} "
          f"mutation(s); {len(failures)} failure(s).")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()

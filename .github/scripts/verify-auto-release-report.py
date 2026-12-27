#!/usr/bin/env python3
"""auto-release.yml's `report` job says what actually happened (Gate 52).

WHY THIS EXISTS
---------------
`report` runs under `always()` and reads every earlier job's outputs. A job
that crashed before writing its outputs hands it empty strings, and before
#325 every branch of the step was written for a different situation: a
`detect` crash printed "no release tag exists yet -- nothing to compare
against" (an infrastructure failure reported as a normal quiet day, every
day, filing nothing); a `decide-version` crash after a passing verdict fell
through to "release dispatch failed for ." and told the maintainer to look
at release.yml's run, which was never dispatched; the stale-head guard's
own failed read of main's tip set `release-outcome=failed` before any
dispatch and pointed at the same non-existent run.

This harness EXECUTES the shipped step (read out of auto-release.yml at run
time, so there is no second copy to drift) against synthetic `needs.*`
values -- each job's `result` and outputs -- with `gh`/`git` stubbed for the
two live reads the step still makes. Every attribution path the step has is
a scenario: the two quiet days, each verdict class, each job-result crash,
the collision, released (correlated and uncorrelated), branch-advanced, and
a real release failure (with and without a correlated run).

specs/048-correlated-release-dispatch (FR-007/FR-007a/FR-013) replaced the
step's `RELEASE_OUTCOME`/`RELEASE_RUN_ID` reads (a run's own conclusion)
with `TAG_MATCHES`/`CORRELATION`/`CORRELATED_RUN_ID`/`CORRELATED_RUN_URL`
(tag state, decided independently of any run) -- this harness's scenarios
and mutations were updated alongside that rewrite so the release-time
answer and this self-test cannot drift apart.

specs/049-single-home-release-idioms then moved the dedup-by-label
lookup/create/comment/close mechanics that used to live inline in this step
(shared, byte-for-byte, with auto-update-spec-kit.yml's four report sites)
into `.github/actions/_shared/durable-failure-issue`, a `uses:` step this
step's own script can no longer perform (a `run:` block cannot invoke a
composite action). The step under test here -- renamed "Determine this
run's outcome" -- now only DECIDES what happened and writes that decision
to `$GITHUB_OUTPUT` (`action`: report | close | empty, plus `title` and
`close-comment`) and to the failure-body file; the two follow-up `uses:`
steps in the real workflow read those outputs and call the composite. This
harness therefore asserts on the decision (action/title/close-comment/
body/summary), not on `gh` issue calls -- the composite's own
report/close/dedup mechanics are its own concern, not re-tested here.

#966 made the close decision mode-aware: a default-runner pass closed a
container-mode failure that was never fixed, and nothing re-checked it.
`detect` now hands this step the open failure issue's OUTSTANDING modes
(FAILURE_ISSUE_MODES, read off its body and every failure the bot
appended as a comment by _shared/auto-release-outstanding-modes.sh) and
whether it re-verified an already-released head (RUN_VERIFICATION); the
scenarios marked #966 below cover a pass in the other mode (left open),
in the same mode (closed), a pass that clears one of two outstanding
modes (a pass note, left open), a quiet day beside a mode-owned failure
(left open), a paused container leg, no issue open when detect looked
(nothing closed), and a re-verification's pass and failure.

The writer and the reader of that record are tied together here: every
failure body this step writes (`record_modes`) and every pass note
(`note_record`) is run through the shipped reader script, so a reworded
`**Mode**:` or `**Passed mode**:` line fails this gate instead of
silently reading as `unrecorded`.

verify-e2e's failures from before the stages ran, which fail the same way
on either turn, are chained in too (bl-5d622748): each shipped verify-e2e
step that writes one runs on both turns, its verdict goes through this
step, and the body must read as `pre-stage`, which a pass in either mode
clears and a day that verified nothing does not. A static check holds
every verdict call in verify-e2e to "$MODE" only where only that mode's
turn runs the check, and mutations of the shared reader and verdict
helper put each rule back one at a time.

It ends with MUTATION checks that put each defect back and assert the
suite then fails. A test that cannot fail is not a test.

Usage: python3 .github/scripts/verify-auto-release-report.py
Requires: bash, jq. See wc_shell_harness.py for running this on Windows.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from wc_shell_harness import (  # noqa: E402
    ensure_jq, find_job, find_step, resolve_bash, run_step, step_shell,
    use_utf8_stdout)

WORKFLOW = ".github/workflows/auto-release.yml"
STEP = "Determine this run's outcome"

BASH = None

# Since specs/049 moved the issue mechanics into the durable-failure-issue
# composite, the step's only remaining `gh` call is the branch-advanced/
# release-failed classifier's default-branch read. Any other invocation is
# a regression -- a report/close site that crept back inline, where Gate 60
# would also fail -- so the stub refuses it loudly instead of no-op'ing.
STUB_GH = r'''#!/usr/bin/env bash
if [ "$1 $2" = "repo view" ]; then
  printf '%s\n' "${GH_STUB_DEFAULT_BRANCH:-main}"
  exit 0
fi
echo "unexpected gh invocation: $*" >&2
exit 1
'''

# The report step's only `git` call is the branch-advanced/release-failed
# classifier's `git ls-remote ... refs/heads/main` (T012) -- a live read
# this harness answers with a scripted tip rather than the network.
STUB_GIT = r'''#!/usr/bin/env bash
if [ "$1" = "ls-remote" ]; then
  printf '%s\trefs/heads/main\n' "${GIT_STUB_CURRENT_TIP:-0000000000000000000000000000000000000000}"
  exit 0
fi
echo "unexpected git invocation: $*" >&2
exit 1
'''

RUN_URL = "https://github.com/charlesguse/wing-commander/actions/runs/777"
CORRELATED_RUN_URL = "https://github.com/charlesguse/wing-commander/actions/runs/4242"
HEAD = "0123456789abcdef0123456789abcdef01234567"
OTHER_SHA = "abcdefabcdefabcdefabcdefabcdefabcdefabcd"
PASS = json.dumps({"outcome": "pass", "verified_head": HEAD,
                   "mode": "container", "container_image_configured": True})
WRONG_OUTPUT = json.dumps({"outcome": "fail-wrong-output", "verified_head": HEAD,
                           "failing_check": "spec.md content",
                           "expected": "the fixture's heading",
                           "observed": "an empty file",
                           "evidence_url": "https://example.invalid/e2e",
                           "mode": "default-runner"})

# specs/055-unattended-e2e-gates: the clarification gate's pass-path
# assertion (research.md D12, T012) ends the poll step with this exact
# fail-wrong-output shape when a question opened with no harness reply
# before stage:done -- unrelated to the new fail-gate-stall outcome, and
# must still render as "pipeline defect" (unchanged classification).
CLARIFICATION_UNANSWERED = json.dumps({
    "outcome": "fail-wrong-output", "verified_head": HEAD,
    "failing_check": "clarification gate answered before stage:done",
    "expected": "a harness reply after every open question",
    "observed": "question opened, never answered",
    "evidence_url": "https://example.invalid/e2e"})


def gate_stall(failing_check, expected, observed):
    return json.dumps({"outcome": "fail-gate-stall", "verified_head": HEAD,
                       "failing_check": failing_check, "expected": expected,
                       "observed": observed,
                       "evidence_url": "https://example.invalid/e2e"})


GATE_STALL_CLARIFICATION = gate_stall(
    "clarification",
    "a reply from the harness resolves the open clarification question within 3 rounds",
    "still asking after 3 rounds")
GATE_STALL_SPEC_DRAFT = gate_stall(
    "spec-draft PR merge", "gh pr merge succeeds", "PR #12: CONFLICTING")
GATE_STALL_PLAN = gate_stall(
    "plan PR merge", "gh pr merge succeeds", "PR #13: required check blocked")
GATE_STALL_FINALIZE = gate_stall(
    "finalize PR merge", "the PR at this branch belongs to the current attempt",
    "PR #14 belongs to a previous attempt")
GATE_STALL_BLOCKED_PENDING = gate_stall(
    "plan PR merge", "gh pr merge succeeds",
    "PR #15: required checks never reported a result")

# Every scenario starts from a run where nothing has happened yet -- every
# result `skipped`, every output empty -- and overrides what its situation
# sets. `action` is the decision the step wrote to $GITHUB_OUTPUT for the
# two follow-up composite steps to act on: "report", "close", or None (it
# decided nothing needed doing). `close_comment_contains` asserts on the
# note a "close" decision carries. `current_tip` feeds the ls-remote stub
# (defaults to HEAD -- the branch has not advanced).
REQUEST_TIME = "2024-01-01T00:00:00Z"

BASE = dict(DETECT_RESULT="skipped", PIN_RESULT="skipped", VERIFY_RESULT="skipped",
            DECIDE_RESULT="skipped", DISPATCH_RESULT="skipped",
            HEAD_SHA="", HAS_NEW_WORK="", TAG_EXISTS="", LATEST_TAG="",
            VERDICT_JSON="", NEXT_VERSION="", COLLISION="",
            TAG_MATCHES="", CORRELATION="", CORRELATED_RUN_ID="",
            CORRELATED_RUN_URL="", REQUEST_TIME=REQUEST_TIME,
            DISPATCH_REJECTED="false", PAUSED="false", RUN_MODE="",
            # #966: an open failure issue no single mode owns unless a
            # scenario says otherwise -- the pre-#966 "any success closes
            # it" situation every older scenario was written against.
            RUN_VERIFICATION="false", FAILURE_ISSUE="966",
            FAILURE_ISSUE_MODES="unrecorded", CONTAINER_PAUSED="",
            # specs/055-unattended-e2e-gates FR-019/FR-025: gate evidence
            # for a pass verdict's summary.
            SPEC_DRAFT_PR="", PLAN_PR="", FINALIZE_PR="",
            CLARIFICATION_ROUNDS_ANSWERED="", CLARIFICATION_COMMENT_IDS="")

# A failure body as report writes it for a pre-stage verdict (bl-5d622748).
PRE_STAGE_FAILURE_BODY = ("**Classification**: infrastructure (fail-infra)\n\n"
                          "**Mode**: pre-stage (failed before the stages ran, the same "
                          "on either turn; this was a container-mode turn)\n")

# The release a passing verdict leads to, reused by the #966 scenarios.
RELEASED = dict(DETECT_RESULT="success", HAS_NEW_WORK="true", RUN_VERIFICATION="true",
                TAG_EXISTS="true", LATEST_TAG="v2.7.6", HEAD_SHA=HEAD,
                VERIFY_RESULT="success", DECIDE_RESULT="success",
                NEXT_VERSION="v2.7.7", COLLISION="false",
                DISPATCH_RESULT="success", TAG_MATCHES="true",
                CORRELATION="found", CORRELATED_RUN_ID="4242",
                CORRELATED_RUN_URL=CORRELATED_RUN_URL)
DEFAULT_RUNNER_PASS = json.dumps({"outcome": "pass", "verified_head": HEAD,
                                  "mode": "default-runner"})
# A quiet day on which detect re-verified the already-released head
# because the open failure issue records this run's mode.
REVERIFIED = dict(DETECT_RESULT="success", HAS_NEW_WORK="false", RUN_VERIFICATION="true",
                  TAG_EXISTS="true", LATEST_TAG="v2.7.7", HEAD_SHA=HEAD,
                  VERIFY_RESULT="success", FAILURE_ISSUE="966",
                  FAILURE_ISSUE_MODES="container")

SCENARIOS = [
    dict(
        name="detect crashed before writing outputs: infrastructure, filed, "
             "naming detect and this run -- not a quiet day (#325 case 1)",
        env=dict(DETECT_RESULT="failure"),
        action="report",
        body_contains=["infrastructure", "`detect`", RUN_URL, "unknown"],
        body_excludes=["release.yml was dispatched"],
        record_modes="unrecorded",
        summary_contains="infrastructure failure",
        summary_excludes="no release tag exists yet",
    ),
    dict(
        name="run cancelled during detect: summarised, nothing filed",
        env=dict(DETECT_RESULT="cancelled"),
        action=None,
        summary_contains="cancelled",
    ),
    dict(
        name="quiet day with a baseline tag (FR-003): nothing filed, and "
             "a standing report from an earlier attempt is closed as stale "
             "-- the latest tag already points at HEAD",
        env=dict(DETECT_RESULT="success", HAS_NEW_WORK="false", TAG_EXISTS="true",
                 LATEST_TAG="v2.7.2", HEAD_SHA=HEAD),
        action="close",
        close_comment_contains="v2.7.2 already released",
        summary_contains="no new work since v2.7.2",
    ),
    dict(
        name="no baseline tag yet (FR-004): nothing filed",
        env=dict(DETECT_RESULT="success", HAS_NEW_WORK="false", TAG_EXISTS="false",
                 HEAD_SHA=HEAD),
        action=None,
        summary_contains="no release tag exists yet",
    ),
    dict(
        name="new work but verify-e2e crashed with no verdict: fail-infra "
             "naming the missing verdict and the job result",
        env=dict(DETECT_RESULT="success", HAS_NEW_WORK="true", TAG_EXISTS="true",
                 LATEST_TAG="v2.7.2", HEAD_SHA=HEAD, VERIFY_RESULT="failure"),
        action="report",
        body_contains=["infrastructure", "verify-e2e produced no verdict",
                       "job result: failure", RUN_URL],
        summary_contains="verification failed",
    ),
    dict(
        name="run cancelled during e2e-pin, so verify-e2e never started: "
             "summarised, nothing filed -- not 'verify-e2e produced no verdict'",
        env=dict(DETECT_RESULT="success", HAS_NEW_WORK="true", TAG_EXISTS="true",
                 LATEST_TAG="v2.7.2", HEAD_SHA=HEAD, PIN_RESULT="cancelled",
                 VERIFY_RESULT="skipped"),
        action=None,
        summary_contains="cancelled during e2e-pin",
        summary_excludes="verification failed",
    ),
    dict(
        name="run cancelled during verify-e2e (a hung poll stopped by hand): "
             "summarised, nothing filed -- not an infrastructure failure",
        env=dict(DETECT_RESULT="success", HAS_NEW_WORK="true", TAG_EXISTS="true",
                 LATEST_TAG="v2.7.2", HEAD_SHA=HEAD, VERIFY_RESULT="cancelled"),
        action=None,
        summary_contains="cancelled",
        summary_excludes="verification failed",
    ),
    dict(
        name="verify-e2e succeeded but its verdict is not a JSON object: "
             "fail-infra whose body says the contract broke, not that the "
             "job stopped",
        env=dict(DETECT_RESULT="success", HAS_NEW_WORK="true", TAG_EXISTS="true",
                 LATEST_TAG="v2.7.2", HEAD_SHA=HEAD, VERIFY_RESULT="success",
                 VERDICT_JSON="pass"),
        action="report",
        body_contains=["infrastructure", "verify-e2e produced no verdict", "contract broken"],
        body_excludes=["the job stopped"],
    ),
    dict(
        name="a fail-infra verdict naming an unresolved container image "
             "(specs/054 MF1): infrastructure, never a pipeline defect, "
             "even though it came from the poll step's own terminal-state "
             "check rather than an earlier job crash",
        env=dict(DETECT_RESULT="success", HAS_NEW_WORK="true", TAG_EXISTS="true",
                 LATEST_TAG="v2.7.2", HEAD_SHA=HEAD, VERIFY_RESULT="success",
                 VERDICT_JSON=json.dumps({
                     "outcome": "fail-infra", "verified_head": HEAD,
                     "failing_check": "container image pulled/authorized for the stage that ran it",
                     "expected": "the reference image resolves and its registry credentials (if any) are accepted",
                     "observed": "verify-image-prerequisites failed: wing-commander verify-image-prerequisites: failed to pull ghcr.io/example/image",
                     "evidence_url": "https://github.com/owner/repo/actions/runs/555",
                     "mode": "container", "container_image_configured": False})),
        action="report",
        body_contains=["infrastructure", "container image pulled/authorized",
                       "https://github.com/owner/repo/actions/runs/555"],
        body_excludes=["pipeline defect"],
    ),
    dict(
        name="a fail-wrong-output verdict: pipeline defect, filed with the "
             "verdict's own fields",
        env=dict(DETECT_RESULT="success", HAS_NEW_WORK="true", TAG_EXISTS="true",
                 LATEST_TAG="v2.7.2", HEAD_SHA=HEAD, VERIFY_RESULT="success",
                 VERDICT_JSON=WRONG_OUTPUT),
        action="report",
        body_contains=["pipeline defect", "spec.md content", "https://example.invalid/e2e"],
        body_excludes=["infrastructure"],
        record_modes="default-runner",
    ),
    dict(
        name="verdict passed but decide-version crashed: infrastructure "
             "naming decide-version -- not 'release dispatch failed for .' "
             "(#325 case 2)",
        env=dict(DETECT_RESULT="success", HAS_NEW_WORK="true", TAG_EXISTS="true",
                 LATEST_TAG="v2.7.2", HEAD_SHA=HEAD, VERIFY_RESULT="success",
                 VERDICT_JSON=PASS, DECIDE_RESULT="failure"),
        action="report",
        body_contains=["infrastructure", "`decide-version`", RUN_URL,
                       "**Mode**: not mode-specific (the job failed after a "
                       "container-mode pass)"],
        body_excludes=["release.yml was dispatched", "release failure"],
        # #966: a crash after the pass is no evidence about either mode, so
        # any later success may clear it -- not only the next container one.
        record_modes="unrecorded",
        summary_excludes="release dispatch failed",
    ),
    dict(
        name="run cancelled during decide-version: summarised, nothing filed",
        env=dict(DETECT_RESULT="success", HAS_NEW_WORK="true", TAG_EXISTS="true",
                 LATEST_TAG="v2.7.2", HEAD_SHA=HEAD, VERIFY_RESULT="success",
                 VERDICT_JSON=PASS, DECIDE_RESULT="cancelled"),
        action=None,
        summary_contains="cancelled",
    ),
    dict(
        name="version collision: filed as a collision, no dispatch attempted",
        env=dict(DETECT_RESULT="success", HAS_NEW_WORK="true", TAG_EXISTS="true",
                 LATEST_TAG="v2.7.2", HEAD_SHA=HEAD, VERIFY_RESULT="success",
                 VERDICT_JSON=PASS, DECIDE_RESULT="success", NEXT_VERSION="v2.8.0",
                 COLLISION="true"),
        action="report",
        body_contains=["version collision", "v2.8.0"],
        summary_contains="version collision",
        record_modes="unrecorded",
    ),
    dict(
        name="released, own run correlated (FR-007): the open failure "
             "issue is closed, nothing filed, the correlated run linked",
        env=dict(DETECT_RESULT="success", HAS_NEW_WORK="true", TAG_EXISTS="true",
                 LATEST_TAG="v2.7.2", HEAD_SHA=HEAD, VERIFY_RESULT="success",
                 VERDICT_JSON=PASS, DECIDE_RESULT="success", NEXT_VERSION="v2.8.0",
                 COLLISION="false", DISPATCH_RESULT="success",
                 TAG_MATCHES="true", CORRELATION="found",
                 CORRELATED_RUN_ID="4242", CORRELATED_RUN_URL=CORRELATED_RUN_URL),
        action="close",
        close_comment_contains="v2.8.0 released",
        summary_contains=f"released v2.8.0 (mode: container) -- [correlated run]({CORRELATED_RUN_URL})",
    ),
    dict(
        name="released, own run never correlated (Edge Case: the release "
             "happened but was never correlated) -- still reports released, "
             "the standing issue still closes (FR-007a)",
        env=dict(DETECT_RESULT="success", HAS_NEW_WORK="true", TAG_EXISTS="true",
                 LATEST_TAG="v2.7.2", HEAD_SHA=HEAD, VERIFY_RESULT="success",
                 VERDICT_JSON=PASS, DECIDE_RESULT="success", NEXT_VERSION="v2.8.0",
                 COLLISION="false", DISPATCH_RESULT="success",
                 TAG_MATCHES="true", CORRELATION="not-observed"),
        action="close",
        close_comment_contains="v2.8.0 released",
        summary_contains="released v2.8.0 (mode: container) -- own run not correlated",
    ),
    dict(
        name="released while a container-mode turn was paused (FR-009): "
             "reports the default-runner mode the run actually exercised, "
             "annotated as paused rather than a plain default-runner pass",
        env=dict(DETECT_RESULT="success", HAS_NEW_WORK="true", TAG_EXISTS="true",
                 LATEST_TAG="v2.7.2", HEAD_SHA=HEAD, VERIFY_RESULT="success",
                 VERDICT_JSON=json.dumps({"outcome": "pass", "verified_head": HEAD,
                                          "mode": "default-runner"}),
                 DECIDE_RESULT="success", NEXT_VERSION="v2.8.0",
                 COLLISION="false", DISPATCH_RESULT="success",
                 TAG_MATCHES="true", CORRELATION="found",
                 CORRELATED_RUN_ID="4242", CORRELATED_RUN_URL=CORRELATED_RUN_URL,
                 PAUSED="true"),
        action="close",
        close_comment_contains="v2.8.0 released",
        summary_contains=f"released v2.8.0 (mode: default-runner (container mode "
                         f"not exercised: paused)) -- [correlated run]({CORRELATED_RUN_URL})",
    ),
    dict(
        name="branch-advanced (FR-013): expected behaviour, nothing filed, "
             "names both the verified head and the observed tip",
        env=dict(DETECT_RESULT="success", HAS_NEW_WORK="true", TAG_EXISTS="true",
                 LATEST_TAG="v2.7.2", HEAD_SHA=HEAD, VERIFY_RESULT="success",
                 VERDICT_JSON=PASS, DECIDE_RESULT="success", NEXT_VERSION="v2.8.0",
                 COLLISION="false", DISPATCH_RESULT="success",
                 TAG_MATCHES="false", CORRELATION="not-observed"),
        current_tip=OTHER_SHA,
        action=None,
        summary_contains=f"the branch advanced past the verified head ({HEAD})",
    ),
    dict(
        name="not-observed correlation names the version and request time "
             "(FR-006)",
        env=dict(DETECT_RESULT="success", HAS_NEW_WORK="true", TAG_EXISTS="true",
                 LATEST_TAG="v2.7.2", HEAD_SHA=HEAD, VERIFY_RESULT="success",
                 VERDICT_JSON=PASS, DECIDE_RESULT="success", NEXT_VERSION="v2.8.0",
                 COLLISION="false", DISPATCH_RESULT="success",
                 TAG_MATCHES="false", CORRELATION="not-observed"),
        current_tip=OTHER_SHA,
        action=None,
        summary_contains=f"not observed within the correlation window for v2.8.0 requested at {REQUEST_TIME}",
    ),
    dict(
        name="dispatch rejected outright: distinguished from both a run "
             "failure and a run simply not being observed (FR-006/SC-004)",
        env=dict(DETECT_RESULT="success", HAS_NEW_WORK="true", TAG_EXISTS="true",
                 LATEST_TAG="v2.7.2", HEAD_SHA=HEAD, VERIFY_RESULT="success",
                 VERDICT_JSON=PASS, DECIDE_RESULT="success", NEXT_VERSION="v2.8.0",
                 COLLISION="false", DISPATCH_RESULT="success",
                 TAG_MATCHES="false", CORRELATION="not-observed",
                 DISPATCH_REJECTED="true"),
        action="report",
        body_contains=[f"the dispatch of v2.8.0 requested at {REQUEST_TIME} was rejected outright"],
        body_excludes=["own run was not observed within the correlation window"],
        summary_contains="release dispatch failed for v2.8.0",
    ),
    dict(
        name="dispatch-release crashed with no outcome: infrastructure "
             "naming dispatch-release",
        env=dict(DETECT_RESULT="success", HAS_NEW_WORK="true", TAG_EXISTS="true",
                 LATEST_TAG="v2.7.2", HEAD_SHA=HEAD, VERIFY_RESULT="success",
                 VERDICT_JSON=PASS, DECIDE_RESULT="success", NEXT_VERSION="v2.8.0",
                 COLLISION="false", DISPATCH_RESULT="failure"),
        action="report",
        body_contains=["infrastructure", "`dispatch-release`", RUN_URL],
        body_excludes=["release failure"],
        record_modes="unrecorded",
    ),
    dict(
        name="dispatch-release skipped after a pass (paused mid-run): "
             "summarised, nothing filed",
        env=dict(DETECT_RESULT="success", HAS_NEW_WORK="true", TAG_EXISTS="true",
                 LATEST_TAG="v2.7.2", HEAD_SHA=HEAD, VERIFY_RESULT="success",
                 VERDICT_JSON=PASS, DECIDE_RESULT="success", NEXT_VERSION="v2.8.0",
                 COLLISION="false", DISPATCH_RESULT="skipped"),
        action=None,
        summary_contains="did not run",
    ),
    dict(
        name="release-failed, own run correlated: branch never moved, no "
             "tag landed -- filed, linking the correlated run",
        env=dict(DETECT_RESULT="success", HAS_NEW_WORK="true", TAG_EXISTS="true",
                 LATEST_TAG="v2.7.2", HEAD_SHA=HEAD, VERIFY_RESULT="success",
                 VERDICT_JSON=PASS, DECIDE_RESULT="success", NEXT_VERSION="v2.8.0",
                 COLLISION="false", DISPATCH_RESULT="success",
                 TAG_MATCHES="false", CORRELATION="found",
                 CORRELATED_RUN_ID="9999", CORRELATED_RUN_URL=CORRELATED_RUN_URL),
        action="report",
        body_contains=["pipeline defect", CORRELATED_RUN_URL],
        body_excludes=["not correlated (see tag state below)"],
        summary_contains="release dispatch failed for v2.8.0",
    ),
    dict(
        name="release-failed, own run not correlated (ambiguous): filed, "
             "the diagnostic gap named honestly rather than pointing at a "
             "run that was never identified (FR-005/FR-006)",
        env=dict(DETECT_RESULT="success", HAS_NEW_WORK="true", TAG_EXISTS="true",
                 LATEST_TAG="v2.7.2", HEAD_SHA=HEAD, VERIFY_RESULT="success",
                 VERDICT_JSON=PASS, DECIDE_RESULT="success", NEXT_VERSION="v2.8.0",
                 COLLISION="false", DISPATCH_RESULT="success",
                 TAG_MATCHES="false", CORRELATION="ambiguous"),
        action="report",
        body_contains=["pipeline defect", "not correlated (see tag state below)",
                       f"could not be uniquely identified among the candidate runs "
                       f"matched for v2.8.0 requested at {REQUEST_TIME}"],
        summary_contains="release dispatch failed for v2.8.0",
    ),
    dict(
        name="specs/055: clarification gate opened with no harness reply "
             "before stage:done (T012's poll-step assertion) -- an "
             "unrelated fail-wrong-output shape, still 'pipeline defect' "
             "(SC-010: never collapsed into 'gate stall')",
        env=dict(DETECT_RESULT="success", HAS_NEW_WORK="true", TAG_EXISTS="true",
                 LATEST_TAG="v2.7.2", HEAD_SHA=HEAD, VERIFY_RESULT="success",
                 VERDICT_JSON=CLARIFICATION_UNANSWERED),
        action="report",
        body_contains=["pipeline defect", "clarification gate answered before stage:done",
                       "question opened, never answered"],
        body_excludes=["gate stall"],
    ),
    dict(
        name="specs/055: fail-gate-stall at the clarification gate "
             "(round bound exhausted) -- classified 'gate stall', never "
             "'infrastructure' or 'pipeline defect' (SC-010, FR-021)",
        env=dict(DETECT_RESULT="success", HAS_NEW_WORK="true", TAG_EXISTS="true",
                 LATEST_TAG="v2.7.2", HEAD_SHA=HEAD, VERIFY_RESULT="success",
                 VERDICT_JSON=GATE_STALL_CLARIFICATION),
        action="report",
        body_contains=["gate stall", "clarification", "still asking after 3 rounds",
                       "the harness attempted to drive this gate and could not"],
        body_excludes=["**Classification**: infrastructure",
                       "**Classification**: pipeline defect"],
    ),
    dict(
        name="specs/055: fail-gate-stall, spec-draft PR merge conflicting",
        env=dict(DETECT_RESULT="success", HAS_NEW_WORK="true", TAG_EXISTS="true",
                 LATEST_TAG="v2.7.2", HEAD_SHA=HEAD, VERIFY_RESULT="success",
                 VERDICT_JSON=GATE_STALL_SPEC_DRAFT),
        action="report",
        body_contains=["gate stall", "spec-draft PR merge", "PR #12: CONFLICTING"],
        body_excludes=["**Classification**: infrastructure",
                       "**Classification**: pipeline defect"],
    ),
    dict(
        name="specs/055: fail-gate-stall, plan PR merge blocked",
        env=dict(DETECT_RESULT="success", HAS_NEW_WORK="true", TAG_EXISTS="true",
                 LATEST_TAG="v2.7.2", HEAD_SHA=HEAD, VERIFY_RESULT="success",
                 VERDICT_JSON=GATE_STALL_PLAN),
        action="report",
        body_contains=["gate stall", "plan PR merge", "PR #13: required check blocked"],
        body_excludes=["**Classification**: infrastructure",
                       "**Classification**: pipeline defect"],
    ),
    dict(
        name="specs/055: fail-gate-stall, finalize PR merge belongs to a "
             "previous attempt (wrong-attempt, FR-009)",
        env=dict(DETECT_RESULT="success", HAS_NEW_WORK="true", TAG_EXISTS="true",
                 LATEST_TAG="v2.7.2", HEAD_SHA=HEAD, VERIFY_RESULT="success",
                 VERDICT_JSON=GATE_STALL_FINALIZE),
        action="report",
        body_contains=["gate stall", "finalize PR merge",
                       "PR #14 belongs to a previous attempt"],
        body_excludes=["**Classification**: infrastructure",
                       "**Classification**: pipeline defect"],
    ),
    dict(
        name="specs/070: fail-gate-stall, plan PR merge blocked-pending "
             "with no resolved check for longer than the waiting allowance",
        env=dict(DETECT_RESULT="success", HAS_NEW_WORK="true", TAG_EXISTS="true",
                 LATEST_TAG="v2.7.2", HEAD_SHA=HEAD, VERIFY_RESULT="success",
                 VERDICT_JSON=GATE_STALL_BLOCKED_PENDING),
        action="report",
        body_contains=["gate stall", "plan PR merge",
                       "PR #15: required checks never reported a result"],
        body_excludes=["**Classification**: infrastructure",
                       "**Classification**: pipeline defect"],
    ),
    dict(
        name="specs/055: a pass verdict names all four gates and their "
             "evidence in the summary (FR-019, FR-025)",
        env=dict(DETECT_RESULT="success", HAS_NEW_WORK="true", TAG_EXISTS="true",
                 LATEST_TAG="v2.7.2", HEAD_SHA=HEAD, VERIFY_RESULT="success",
                 VERDICT_JSON=PASS, DECIDE_RESULT="success", NEXT_VERSION="v2.8.0",
                 COLLISION="false", DISPATCH_RESULT="success",
                 TAG_MATCHES="true", CORRELATION="found",
                 CORRELATED_RUN_ID="4242", CORRELATED_RUN_URL=CORRELATED_RUN_URL,
                 SPEC_DRAFT_PR='{"number":10,"mergedAt":"2026-01-01T00:10:00Z"}',
                 PLAN_PR='{"number":11,"mergedAt":"2026-01-01T00:20:00Z"}',
                 FINALIZE_PR='{"number":12,"mergedAt":"2026-01-01T00:30:00Z"}',
                 CLARIFICATION_ROUNDS_ANSWERED="1",
                 CLARIFICATION_COMMENT_IDS='{"questions":["c1"],"replies":["c2"]}'),
        action="close",
        summary_contains="gates driven:",
    ),
    dict(
        name="specs/055: pass-path clarification line reads 'not opened' "
             "when the gate never opened",
        env=dict(DETECT_RESULT="success", HAS_NEW_WORK="true", TAG_EXISTS="true",
                 LATEST_TAG="v2.7.2", HEAD_SHA=HEAD, VERIFY_RESULT="success",
                 VERDICT_JSON=PASS, DECIDE_RESULT="success", NEXT_VERSION="v2.8.0",
                 COLLISION="false", DISPATCH_RESULT="success",
                 TAG_MATCHES="true", CORRELATION="found",
                 CORRELATED_RUN_ID="4242", CORRELATED_RUN_URL=CORRELATED_RUN_URL,
                 SPEC_DRAFT_PR='{"number":10,"mergedAt":"2026-01-01T00:10:00Z"}',
                 PLAN_PR='{"number":11,"mergedAt":"2026-01-01T00:20:00Z"}',
                 FINALIZE_PR='{"number":12,"mergedAt":"2026-01-01T00:30:00Z"}',
                 CLARIFICATION_ROUNDS_ANSWERED="0",
                 CLARIFICATION_COMMENT_IDS='{"questions":[],"replies":[]}'),
        action="close",
        summary_contains="clarification: not opened",
    ),
    dict(
        name="specs/055: pass-path clarification line names the harness "
             "round count when the harness answered",
        env=dict(DETECT_RESULT="success", HAS_NEW_WORK="true", TAG_EXISTS="true",
                 LATEST_TAG="v2.7.2", HEAD_SHA=HEAD, VERIFY_RESULT="success",
                 VERDICT_JSON=PASS, DECIDE_RESULT="success", NEXT_VERSION="v2.8.0",
                 COLLISION="false", DISPATCH_RESULT="success",
                 TAG_MATCHES="true", CORRELATION="found",
                 CORRELATED_RUN_ID="4242", CORRELATED_RUN_URL=CORRELATED_RUN_URL,
                 SPEC_DRAFT_PR='{"number":10,"mergedAt":"2026-01-01T00:10:00Z"}',
                 PLAN_PR='{"number":11,"mergedAt":"2026-01-01T00:20:00Z"}',
                 FINALIZE_PR='{"number":12,"mergedAt":"2026-01-01T00:30:00Z"}',
                 CLARIFICATION_ROUNDS_ANSWERED="2",
                 CLARIFICATION_COMMENT_IDS='{"questions":["c1"],"replies":["c2","c3"]}'),
        action="close",
        summary_contains="clarification: answered (2 harness round(s)",
    ),
    dict(
        name="specs/055: pass-path clarification line credits a human "
             "answer before the harness's own round counter moved (FR-010); "
             "also a regression guard for the stray '}' in "
             "'${CLARIFICATION_COMMENT_IDS:-{}}' that used to make jq error "
             "and misreport this case as 'not opened'",
        env=dict(DETECT_RESULT="success", HAS_NEW_WORK="true", TAG_EXISTS="true",
                 LATEST_TAG="v2.7.2", HEAD_SHA=HEAD, VERIFY_RESULT="success",
                 VERDICT_JSON=PASS, DECIDE_RESULT="success", NEXT_VERSION="v2.8.0",
                 COLLISION="false", DISPATCH_RESULT="success",
                 TAG_MATCHES="true", CORRELATION="found",
                 CORRELATED_RUN_ID="4242", CORRELATED_RUN_URL=CORRELATED_RUN_URL,
                 SPEC_DRAFT_PR='{"number":10,"mergedAt":"2026-01-01T00:10:00Z"}',
                 PLAN_PR='{"number":11,"mergedAt":"2026-01-01T00:20:00Z"}',
                 FINALIZE_PR='{"number":12,"mergedAt":"2026-01-01T00:30:00Z"}',
                 CLARIFICATION_ROUNDS_ANSWERED="0",
                 CLARIFICATION_COMMENT_IDS='{"questions":["c1"],"replies":["c2"]}'),
        action="close",
        summary_contains="clarification: answered by a human before the harness",
    ),
    dict(
        name="#966: a default-runner pass releases but leaves an open "
             "container-mode failure open -- it says nothing about the image",
        env=dict(RELEASED, VERDICT_JSON=DEFAULT_RUNNER_PASS,
                 FAILURE_ISSUE="966", FAILURE_ISSUE_MODES="container"),
        action=None,
        summary_contains="failure issue #966 left open: it still awaits a passing "
                         "container-mode run, and this run verified default-runner "
                         "-- the next container turn re-checks it",
    ),
    dict(
        name="#966: a paused container turn's default-runner pass leaves a "
             "container failure open too, and says the pause blocks the re-check",
        env=dict(RELEASED, VERDICT_JSON=DEFAULT_RUNNER_PASS, PAUSED="true",
                 CONTAINER_PAUSED="true",
                 FAILURE_ISSUE="966", FAILURE_ISSUE_MODES="container"),
        action=None,
        summary_contains="the container leg is paused "
                         "(WING_COMMANDER_AUTO_RELEASE_E2E_CONTAINER_PAUSED), so no "
                         "container turn re-checks it until the pause is lifted",
        summary_excludes="the next container turn re-checks it",
    ),
    dict(
        name="#966: a same-mode pass that releases closes the failure",
        env=dict(RELEASED, VERDICT_JSON=PASS,
                 FAILURE_ISSUE="966", FAILURE_ISSUE_MODES="container"),
        action="close",
        close_comment_contains="v2.7.7 released",
        summary_excludes="left open",
    ),
    dict(
        name="#966: a failure no single mode owns (unrecorded) is cleared by "
             "any release, as before",
        env=dict(RELEASED, VERDICT_JSON=DEFAULT_RUNNER_PASS,
                 FAILURE_ISSUE="966", FAILURE_ISSUE_MODES="unrecorded"),
        action="close",
        close_comment_contains="v2.7.7 released",
    ),
    dict(
        name="#966: a container failure appended as a comment to a "
             "default-runner issue -- a default-runner pass clears only its "
             "own mode, records that in a pass note, and leaves it open",
        env=dict(RELEASED, VERDICT_JSON=DEFAULT_RUNNER_PASS, FAILURE_ISSUE="966",
                 FAILURE_ISSUE_MODES="container default-runner"),
        action="note",
        note_contains=["**Passed mode**: default-runner", "v2.7.7 released.",
                       "Still outstanding on this issue: container", RUN_URL],
        summary_contains="failure issue #966 left open: it still awaits a passing "
                         "container-mode run, and this run verified default-runner",
        # The record this note is appended to, oldest first, and what the
        # shipped reader must make of it afterwards.
        note_record=(["**Classification**: infrastructure (fail-infra)\n\n"
                      "**Mode**: default-runner\n",
                      "**Classification**: pipeline defect (fail-wrong-output)\n\n"
                      "**Mode**: container\n"], "container"),
    ),
    dict(
        name="#966: both modes outstanding, a container pass releases: "
             "pass note, still awaiting default-runner",
        env=dict(RELEASED, VERDICT_JSON=PASS, FAILURE_ISSUE="966",
                 FAILURE_ISSUE_MODES="container default-runner unrecorded"),
        action="note",
        note_contains=["**Passed mode**: container",
                       "Still outstanding on this issue: default-runner"],
        note_record=(["**Mode**: unknown (this run did not reach verify-e2e)\n",
                      "**Classification**: x\n\n**Mode**: container\n",
                      "**Classification**: y\n\n**Mode**: default-runner\n"],
                     "default-runner"),
    ),
    dict(
        name="#966: a quiet day beside a container failure and an unrecorded "
             "one clears the unrecorded one in a pass note, container stays",
        env=dict(DETECT_RESULT="success", HAS_NEW_WORK="false", TAG_EXISTS="true",
                 LATEST_TAG="v2.7.7", HEAD_SHA=HEAD, FAILURE_ISSUE="966",
                 FAILURE_ISSUE_MODES="container unrecorded"),
        action="note",
        note_contains=["**Passed mode**: none", "v2.7.7 already released."],
        note_record=(["**Classification**: version collision\n",
                      "**Classification**: x\n\n**Mode**: container\n"],
                     "container"),
    ),
    dict(
        name="#966: an open failure whose record detect could not read is "
             "never closed blind",
        env=dict(RELEASED, VERDICT_JSON=PASS, FAILURE_ISSUE="",
                 FAILURE_ISSUE_MODES="unreadable"),
        action=None,
        summary_contains="detect could not read its record",
    ),
    dict(
        name="#966: no failure issue was open when detect looked -- a success "
             "closes nothing, never one filed or reopened mid-run",
        env=dict(RELEASED, VERDICT_JSON=PASS, FAILURE_ISSUE="", FAILURE_ISSUE_MODES=""),
        action=None,
        summary_excludes="left open",
    ),
    dict(
        name="#966: an open issue whose record has nothing left outstanding "
             "closes on any success",
        env=dict(RELEASED, VERDICT_JSON=DEFAULT_RUNNER_PASS, FAILURE_ISSUE="966",
                 FAILURE_ISSUE_MODES=""),
        action="close",
        close_comment_contains="v2.7.7 released",
    ),
    dict(
        name="#966: a quiet day beside an open container failure leaves it "
             "open -- nothing was verified, and nothing cleared, so no note",
        env=dict(DETECT_RESULT="success", HAS_NEW_WORK="false", TAG_EXISTS="true",
                 LATEST_TAG="v2.7.7", HEAD_SHA=HEAD,
                 FAILURE_ISSUE="966", FAILURE_ISSUE_MODES="container"),
        action=None,
        summary_contains="failure issue #966 left open: it still awaits a passing "
                         "container-mode run, and this run verified nothing",
    ),
    dict(
        name="#966: a quiet day still closes an unrecorded failure as stale",
        env=dict(DETECT_RESULT="success", HAS_NEW_WORK="false", TAG_EXISTS="true",
                 LATEST_TAG="v2.7.7", HEAD_SHA=HEAD,
                 FAILURE_ISSUE="966", FAILURE_ISSUE_MODES="unrecorded"),
        action="close",
        close_comment_contains="v2.7.7 already released",
    ),
    dict(
        name="#966: a same-mode re-verification of an already-released head "
             "passes -- the failure closes, nothing is cut",
        env=dict(REVERIFIED, VERDICT_JSON=PASS),
        action="close",
        close_comment_contains=f"container-mode verification passed at {HEAD}",
        summary_contains="nothing unreleased, nothing cut",
        summary_excludes="no new work since",
    ),
    dict(
        name="#966: a same-mode re-verification fails -- reported on the "
             "open issue, never read as a quiet day",
        env=dict(REVERIFIED, VERDICT_JSON=json.dumps({
            "outcome": "fail-infra", "verified_head": HEAD,
            "failing_check": "verify-image-prerequisites",
            "expected": "unzip on PATH", "observed": "missing:unzip",
            "evidence_url": "https://example.invalid/e2e", "mode": "container"})),
        action="report",
        body_contains=["**Mode**: container", "missing:unzip"],
        summary_excludes="no new work since",
        record_modes="container",
    ),
    dict(
        name="#966 review 2: verify-e2e crashed or timed out on a container "
             "turn with no verdict -- the substitute verdict is that mode's "
             "failure, never one any later success (a quiet day) clears",
        env=dict(DETECT_RESULT="success", HAS_NEW_WORK="true", TAG_EXISTS="true",
                 LATEST_TAG="v2.7.2", HEAD_SHA=HEAD, VERIFY_RESULT="failure",
                 RUN_MODE="container"),
        action="report",
        body_contains=["verify-e2e produced no verdict", "**Mode**: container"],
        record_modes="container",
    ),
    dict(
        name="#966: a failure on a paused container turn is recorded under the "
             "default-runner mode that actually ran",
        env=dict(DETECT_RESULT="success", HAS_NEW_WORK="true", TAG_EXISTS="true",
                 LATEST_TAG="v2.7.2", HEAD_SHA=HEAD, VERIFY_RESULT="success",
                 VERDICT_JSON=WRONG_OUTPUT, PAUSED="true", CONTAINER_PAUSED="true"),
        action="report",
        body_contains=["**Mode**: default-runner (container mode not exercised: paused)"],
        record_modes="default-runner",
    ),
    # bl-5d622748: a failure from before the stages ran (`pre-stage`).
    dict(
        name="bl-5d622748: a quiet day leaves a pre-stage failure open -- it "
             "verified nothing, so the variable or credential may still be wrong",
        env=dict(DETECT_RESULT="success", HAS_NEW_WORK="false", TAG_EXISTS="true",
                 LATEST_TAG="v2.7.7", HEAD_SHA=HEAD,
                 FAILURE_ISSUE="966", FAILURE_ISSUE_MODES="pre-stage"),
        action=None,
        summary_contains="failure issue #966 left open: it still awaits a passing "
                         "run in either mode for the failure from before the stages "
                         "ran, and this run verified nothing -- the next run "
                         "re-checks the failure from before the stages ran, "
                         "whichever mode it runs in",
    ),
    dict(
        name="bl-5d622748: a quiet day beside a pre-stage failure and an "
             "unrecorded one clears only the unrecorded one, in a pass note",
        env=dict(DETECT_RESULT="success", HAS_NEW_WORK="false", TAG_EXISTS="true",
                 LATEST_TAG="v2.7.7", HEAD_SHA=HEAD, FAILURE_ISSUE="966",
                 FAILURE_ISSUE_MODES="pre-stage unrecorded"),
        action="note",
        note_contains=["**Passed mode**: none", "v2.7.7 already released.",
                       "Still outstanding on this issue: pre-stage -- it closes "
                       "once a run in either mode passes."],
        note_record=(["**Classification**: version collision\n",
                      PRE_STAGE_FAILURE_BODY], "pre-stage"),
    ),
    dict(
        name="bl-5d622748: a default-runner pass clears a pre-stage failure "
             "filed on a container turn and closes the issue",
        env=dict(RELEASED, VERDICT_JSON=DEFAULT_RUNNER_PASS,
                 FAILURE_ISSUE="966", FAILURE_ISSUE_MODES="pre-stage"),
        action="close",
        close_comment_contains="v2.7.7 released",
        summary_excludes="left open",
    ),
    dict(
        name="bl-5d622748: a container pass clears a pre-stage failure too",
        env=dict(RELEASED, VERDICT_JSON=PASS,
                 FAILURE_ISSUE="966", FAILURE_ISSUE_MODES="pre-stage"),
        action="close",
        close_comment_contains="v2.7.7 released",
    ),
    dict(
        name="bl-5d622748: the other turn's re-verification of an already-"
             "released head passes and closes a pre-stage failure",
        env=dict(REVERIFIED, VERDICT_JSON=DEFAULT_RUNNER_PASS,
                 FAILURE_ISSUE_MODES="pre-stage"),
        action="close",
        close_comment_contains=f"default-runner-mode verification passed at {HEAD}",
    ),
    dict(
        name="bl-5d622748: a default-runner pass clears the pre-stage failure "
             "but not a container one beside it: a pass note",
        env=dict(RELEASED, VERDICT_JSON=DEFAULT_RUNNER_PASS, FAILURE_ISSUE="966",
                 FAILURE_ISSUE_MODES="container pre-stage"),
        action="note",
        note_contains=["**Passed mode**: default-runner",
                       "Still outstanding on this issue: container -- it closes "
                       "once that mode passes too."],
        summary_contains="failure issue #966 left open: it still awaits a passing "
                         "container-mode run, and this run verified default-runner "
                         "-- the next container turn re-checks it",
        note_record=([PRE_STAGE_FAILURE_BODY,
                      "**Classification**: x\n\n**Mode**: container\n"], "container"),
    ),
    dict(
        name="bl-5d622748: a pre-stage verdict on a paused container turn is "
             "still pre-stage",
        env=dict(DETECT_RESULT="success", HAS_NEW_WORK="true", TAG_EXISTS="true",
                 LATEST_TAG="v2.7.2", HEAD_SHA=HEAD, VERIFY_RESULT="success",
                 PAUSED="true", CONTAINER_PAUSED="true", VERDICT_JSON=json.dumps({
                     "outcome": "fail-infra", "verified_head": HEAD,
                     "failing_check": "fixture maintainer identity credential",
                     "expected": "set", "observed": "unset",
                     "evidence_url": "WING_COMMANDER_AUTO_RELEASE_E2E_MAINTAINER_TOKEN",
                     "mode": "pre-stage (failed before the stages ran, the same on "
                             "either turn; this was a default-runner-mode turn)"})),
        action="report",
        body_contains=["(container mode not exercised: paused)"],
        record_modes="pre-stage",
    ),
]


def render_step(step):
    """The step's run: block; its `${{ }}` env values become fixture
    values (GH_TOKEN a dummy, everything else empty for BASE to fill)."""
    script = str(step["run"])
    env = {}
    for k, v in (step.get("env") or {}).items():
        v = str(v)
        if "${{" in v:
            v = "dummy-token" if k == "GH_TOKEN" else ""
        env[k] = v
    if "${{" in script:
        sys.exit(f"::error file={WORKFLOW}::the extracted run: block contains a "
                 f"${{{{ }}}} expression this harness does not resolve.")
    return script, env


VERDICT_SCRIPT_REL = os.path.join(".github", "actions", "_shared", "auto-release-verdict.sh")
OUTSTANDING_SCRIPT_REL = os.path.join(".github", "actions", "_shared",
                                      "auto-release-outstanding-modes.sh")


def _stage_verdict_script(workdir):
    """Copy the real verdict helper -- and the outstanding-modes reader,
    whose --after-pass the close decision calls (#966) -- into workdir at
    their shipped relative paths. The step under test resolves them as
    `.github/actions/_shared/...` -- correct when the real workflow runs
    from a repository checkout, but this harness's workdir is a bare
    tempdir, so the same relative paths have to be staged there for each
    scenario."""
    _stage_shared(workdir)


def run_scenario(script, env, sc, tmproot):
    workdir = tempfile.mkdtemp(dir=tmproot)
    runner_temp = tempfile.mkdtemp(dir=tmproot)
    bindir = tempfile.mkdtemp(dir=tmproot)
    _stage_verdict_script(workdir)

    gh_path = os.path.join(bindir, "gh")
    with open(gh_path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(STUB_GH)
    os.chmod(gh_path, 0o755)

    git_path = os.path.join(bindir, "git")
    with open(git_path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(STUB_GIT)
    os.chmod(git_path, 0o755)

    run_env = dict(env)
    run_env.update(BASE)
    run_env.update(sc["env"])
    run_env["PATH"] = bindir + os.pathsep + os.environ["PATH"]
    run_env["GITHUB_SERVER_URL"] = "https://github.com"
    run_env["GITHUB_REPOSITORY"] = "charlesguse/wing-commander"
    run_env["GITHUB_RUN_ID"] = "777"
    run_env["GIT_STUB_CURRENT_TIP"] = sc.get("current_tip") or run_env.get("HEAD_SHA") or HEAD

    rc, out, outputs, summary = run_step(BASH, script, workdir, run_env, runner_temp)
    body = note = ""
    body_path = os.path.join(runner_temp, "auto-release-failure-body.md")
    if os.path.exists(body_path):
        with open(body_path, encoding="utf-8") as fh:
            body = fh.read()
    note_path = os.path.join(runner_temp, "auto-release-pass-note.md")
    if os.path.exists(note_path):
        with open(note_path, encoding="utf-8") as fh:
            note = fh.read()
    for d in (workdir, runner_temp, bindir):
        shutil.rmtree(d, ignore_errors=True)
    return rc, out, summary, outputs, body, note


# #966: detect's one reader of the failure issue's record. Run here against
# what this step actually writes, so the `**Mode**:`/`**Passed mode**:`
# writer and the reader cannot drift apart with both gates green.


def read_record(entries):
    """The outstanding modes the shipped reader finds in `entries` (the
    issue body, then the bot's comments, oldest first)."""
    return run_outstanding([], json.dumps(entries))


def suite(script, env, tmproot):
    failures = []
    for sc in SCENARIOS:
        tag = f"[{sc['name']}]"
        rc, out, summary, outputs, body, note = run_scenario(script, env, sc, tmproot)
        if rc != 0:
            failures.append(f"{tag} the step exited {rc}:\n{out}")
            continue
        action = outputs.get("action") or None
        if action != sc["action"]:
            failures.append(f"{tag} expected action={sc['action']!r}, got "
                            f"{action!r}; outputs: {outputs}")
        # The composite the decision feeds needs a title to create an issue
        # with and a comment to close one with; an empty one reaches GitHub
        # as a blank title or "Resolved: " with nothing after it.
        if sc["action"] == "report" and not outputs.get("title"):
            failures.append(f"{tag} action=report but no title output was set")
        if sc["action"] == "close" and not outputs.get("close-comment"):
            failures.append(f"{tag} action=close but no close-comment output was set")
        want_note = sc.get("close_comment_contains")
        if want_note and want_note not in (outputs.get("close-comment") or ""):
            failures.append(f"{tag} close-comment lacks {want_note!r}: "
                            f"{outputs.get('close-comment')!r}")
        for needle in sc.get("body_contains", []):
            if needle not in body:
                failures.append(f"{tag} failure body lacks {needle!r}:\n{body}")
        for needle in sc.get("body_excludes", []):
            if needle in body:
                failures.append(f"{tag} failure body wrongly contains {needle!r}:\n{body}")
        for needle in sc.get("note_contains", []):
            if needle not in note:
                failures.append(f"{tag} pass note lacks {needle!r}:\n{note}")
        if sc["action"] != "note" and note:
            failures.append(f"{tag} a pass note was written without action=note:\n{note}")
        if "record_modes" in sc:
            got = read_record([body])
            if got != sc["record_modes"]:
                failures.append(f"{tag} detect's reader makes {got!r} of this failure "
                                f"body, expected {sc['record_modes']!r}:\n{body}")
            # The same body appended as a comment to an issue another mode
            # filed: still a failure entry, still in its own mode.
            got = read_record(["**Classification**: other\n\n**Mode**: unknown\n", body])
            want = " ".join(sorted({"unrecorded", sc["record_modes"]}))
            if got != want:
                failures.append(f"{tag} as an appended comment, detect's reader makes "
                                f"{got!r} of this failure body, expected {want!r}")
        if "note_record" in sc:
            prior, want = sc["note_record"]
            got = read_record(prior + [note])
            if got != want:
                failures.append(f"{tag} after this pass note detect's reader still finds "
                                f"{got!r} outstanding, expected {want!r}:\n{note}")
        if "summary_contains" in sc and sc["summary_contains"] not in summary:
            failures.append(f"{tag} step summary lacks {sc['summary_contains']!r}: "
                            f"{summary!r}")
        if "summary_excludes" in sc and sc["summary_excludes"] in summary:
            failures.append(f"{tag} step summary wrongly contains "
                            f"{sc['summary_excludes']!r}: {summary!r}")
    return failures


# --------------------------------------------------------------------------
# Mutations: each puts one #325 defect back.
# --------------------------------------------------------------------------
def blind_case(script, var_name):
    """Make the `case "$VAR" in` that reads a job result match nothing: the
    subject becomes a string no arm names, so the step behaves as if it
    never read that result -- the pre-#325 shape -- while the script stays
    syntactically whole. (Deleting the block instead left an empty `if`
    body for the one case nested inside an `if`, which failed every
    scenario with a bash parse error rather than for the reason under test.)"""
    old = 'case "$' + var_name + '" in'
    if script.count(old) != 1:
        sys.exit(f"::error::verify-auto-release-report: expected exactly one "
                 f"{old!r} to mutate, found {script.count(old)} — the step text "
                 f"may have changed shape; update this harness alongside it.")
    return script.replace(old, 'case "mutated-$' + var_name + '" in', 1)


def mut_ignore_detect_result(script):
    return blind_case(script, "DETECT_RESULT")


def mut_ignore_verify_result(script):
    return blind_case(script, "VERIFY_RESULT")


def mut_ignore_pin_result(script):
    return blind_case(script, "PIN_RESULT")


def mut_ignore_decide_result(script):
    return blind_case(script, "DECIDE_RESULT")


def mut_ignore_dispatch_result(script):
    old = 'if [ "$DISPATCH_RESULT" = "failure" ]; then'
    if script.count(old) != 1:
        sys.exit(f"::error::verify-auto-release-report: expected exactly one "
                 f"{old!r} to mutate, found {script.count(old)} — the step text "
                 f"may have changed shape; update this harness alongside it.")
    return script.replace(old, 'if [ "mutated-$DISPATCH_RESULT" = "failure" ]; then', 1)


def mut_no_verdict_always_stopped(script):
    old = 'if [ "$VERIFY_RESULT" = "success" ]; then'
    if script.count(old) != 1:
        sys.exit("::error::verify-auto-release-report: could not locate the "
                 "no-verdict wording branch to mutate — the step text may have "
                 "changed shape; update this harness alongside it.")
    return script.replace(old, 'if false; then', 1)


def mut_branch_advanced_reported_as_failure(script):
    """specs/048 FR-013: the branch-advanced/release-failed split must be
    live, not skipped -- put back "the tip never moved" as the only answer."""
    old = 'if [ "$current_tip" != "$HEAD_SHA" ]; then'
    if script.count(old) != 1:
        sys.exit("::error::verify-auto-release-report: could not locate the "
                 "branch-advanced classifier to mutate — the step text may "
                 "have changed shape; update this harness alongside it.")
    return script.replace(old, 'if false; then', 1)


def mut_dispatch_rejected_collapsed_into_not_observed(script):
    """specs/048 FR-006/SC-004: "the request was rejected" must read
    distinctly from "own run was not observed" -- put back the pre-T024
    shape where a rejected dispatch fell through to the same not-observed
    wording."""
    old = 'if [ "$DISPATCH_REJECTED" = "true" ]; then'
    if script.count(old) != 1:
        sys.exit("::error::verify-auto-release-report: could not locate the "
                 "dispatch-rejected branch to mutate — the step text may "
                 "have changed shape; update this harness alongside it.")
    return script.replace(old, 'if false; then', 1)


def mut_released_ignores_tag_matches(script):
    """specs/048 FR-007/FR-007a: `released` must come from TAG_MATCHES
    alone -- put back a correlation-only decision (the pre-048 defect this
    feature exists to close, reworded onto the new variable names)."""
    old = 'if [ "$TAG_MATCHES" = "true" ]; then'
    if script.count(old) != 1:
        sys.exit("::error::verify-auto-release-report: could not locate the "
                 "TAG_MATCHES released branch to mutate — the step text may "
                 "have changed shape; update this harness alongside it.")
    return script.replace(old, 'if [ "$CORRELATION" = "found" ]; then', 1)


def mut_gate_stall_collapsed_into_pipeline_defect(script):
    """specs/055-unattended-e2e-gates SC-010/FR-021: a fail-gate-stall
    outcome must classify as 'gate stall', never fall back into the
    generic 'pipeline defect' bucket the pre-055 binary switch used for
    everything but fail-infra."""
    old = 'fail-gate-stall) classification="gate stall" ;;'
    if script.count(old) != 1:
        sys.exit("::error::verify-auto-release-report: could not locate the "
                 "fail-gate-stall classification arm to mutate — the step "
                 "text may have changed shape; update this harness "
                 "alongside it.")
    return script.replace(old, 'fail-gate-stall) classification="pipeline defect" ;;', 1)


def _swap(script, old, new, what):
    if script.count(old) != 1:
        sys.exit(f"::error::verify-auto-release-report: could not locate {what} "
                 f"to mutate — the step text may have changed shape; update "
                 f"this harness alongside it.")
    return script.replace(old, new, 1)


AFTER_PASS = ('remaining="$(printf \'%s\' "$FAILURE_ISSUE_MODES" | bash '
              '.github/actions/_shared/auto-release-outstanding-modes.sh '
              '--after-pass "${passed_mode:-none}")"')


def mut_mode_blind_close(script):
    """#966: any pass closes the open failure, whatever mode it records."""
    return _swap(script, AFTER_PASS, 'remaining=""', "the same-mode close check")


def mut_pass_mode_dropped(script):
    """#966 review 2: the close decision applies a mode-less pass, so even a
    same-mode pass clears only unrecorded failures and never closes."""
    return _swap(script, '--after-pass "${passed_mode:-none}"', "--after-pass none",
                 "the passed mode handed to the shared clearing rule")


def mut_no_verdict_mode_less(script):
    """#966 review 2: verify-e2e's substitute verdict carries no mode, so a
    container-turn crash or timeout is filed unrecorded and the next quiet
    day closes it."""
    return _swap(script, '"$no_verdict_observed" "$RUN_URL" "$RUN_MODE")',
                 '"$no_verdict_observed" "$RUN_URL")',
                 "the substitute verdict's mode argument")


def mut_no_pass_note(script):
    """#966: a pass that clears one of two outstanding modes records
    nothing, so detect keeps re-verifying a mode that already passed and the
    issue can never close."""
    return _swap(script, 'if [ "$remaining" != "$FAILURE_ISSUE_MODES" ]; then',
                 "if false; then", "the pass-note branch")


def mut_close_without_detect_issue(script):
    """#966 review: close whatever issue the composite finds at report time,
    even one detect never saw (filed or reopened mid-run)."""
    return _swap(script, '[ -n "$FAILURE_ISSUE" ] || return 0', ":",
                 "the no-issue-at-detect guard")


def mut_pause_ignored_in_left_open(script):
    """#966 review: promise a container re-check the pause will never run."""
    return _swap(script, '&& [ "$CONTAINER_PAUSED" = "true" ]; then', "&& false; then",
                 "the paused-container-leg wording")


def mut_post_pass_crash_owned_by_mode(script):
    """#966 review: a decide-version/dispatch-release crash after the pass
    recorded under that pass's mode, so only that mode's next pass clears it."""
    old = '"not mode-specific (the job failed after a ${verified_mode}-mode pass)"'
    if script.count(old) != 2:
        sys.exit("::error::verify-auto-release-report: could not locate the two "
                 "post-pass job-failure mode arguments to mutate -- update this "
                 "harness alongside the step.")
    return script.replace(old, '"$mode"')


def mut_mode_line_reworded(script):
    """#966 review: write_failure_body's Mode line reworded, so detect's
    reader finds no mode and every failure reads as unrecorded."""
    return _swap(script, 'echo "**Mode**: ${mode}"', 'echo "**Mode:** ${mode}"',
                 "write_failure_body's Mode line")


def mut_pass_note_line_reworded(script):
    """#966 review: the pass note's machine line reworded, so detect's
    reader never sees the pass."""
    return _swap(script, 'echo "**Passed mode**: ', 'echo "**Passed**: ',
                 "the pass note's Passed mode line")


def mut_reverification_read_as_quiet_day(script):
    """#966: a re-verification of a released head takes the quiet-day exit."""
    return _swap(script,
                 'if [ "$HAS_NEW_WORK" != "true" ] && [ "$RUN_VERIFICATION" != "true" ]; then',
                 'if [ "$HAS_NEW_WORK" != "true" ]; then', "the quiet-day exit")


def mut_reverification_pass_falls_through(script):
    """#966: a re-verification's pass falls through to the release path,
    where decide-version never ran, and closes nothing."""
    return _swap(script,
                 'if [ "$HAS_NEW_WORK" != "true" ]; then\n'
                 '  echo "re-verified',
                 'if false; then\n  echo "re-verified',
                 "the re-verification pass branch")


def mut_post_pass_crash_pre_stage(script):
    """bl-5d622748 (iv): a decide-version/dispatch-release crash after the
    pass recorded as pre-stage, so a quiet day no longer clears it and
    every later day re-runs the end-to-end verification."""
    old = '"not mode-specific (the job failed after a ${verified_mode}-mode pass)"'
    if script.count(old) != 2:
        return script
    return script.replace(old, '"pre-stage (the job failed after a ${verified_mode}-mode pass)"')


MUTATIONS = [
    ("#966: a pass closes a failure filed in the other mode", mut_mode_blind_close),
    ("#966: a partial pass leaves no pass note", mut_no_pass_note),
    ("#966 review 2: the close decision ignores the mode this run passed in",
     mut_pass_mode_dropped),
    ("#966 review 2: a verify-e2e crash with no verdict filed mode-less",
     mut_no_verdict_mode_less),
    ("#966: a success closes an issue detect never read", mut_close_without_detect_issue),
    ("#966: a paused container leg still promised a re-check",
     mut_pause_ignored_in_left_open),
    ("#966: a post-pass job crash owned by the pass's mode",
     mut_post_pass_crash_owned_by_mode),
    ("bl-5d622748: a post-pass job crash recorded as pre-stage",
     mut_post_pass_crash_pre_stage),
    ("#966: the failure body's Mode line drifts from detect's reader",
     mut_mode_line_reworded),
    ("#966: the pass note's line drifts from detect's reader",
     mut_pass_note_line_reworded),
    ("#966: a re-verification read as a quiet day", mut_reverification_read_as_quiet_day),
    ("#966: a re-verification's pass never closes the failure",
     mut_reverification_pass_falls_through),
    ("report ignoring detect's job result (#325 case 1)", mut_ignore_detect_result),
    ("report filing a cancelled verify-e2e as infrastructure", mut_ignore_verify_result),
    ("report filing a run cancelled during e2e-pin as infrastructure", mut_ignore_pin_result),
    ("a succeeded verify-e2e with no verdict described as 'the job stopped'",
     mut_no_verdict_always_stopped),
    ("report ignoring decide-version's job result (#325 case 2)", mut_ignore_decide_result),
    ("report ignoring dispatch-release's job result", mut_ignore_dispatch_result),
    ("branch-advanced always reported as a release failure (FR-013)",
     mut_branch_advanced_reported_as_failure),
    ("`released` decided from correlation instead of tag state (FR-007/FR-007a)",
     mut_released_ignores_tag_matches),
    ("a rejected dispatch collapsed into 'not observed' wording (FR-006/SC-004)",
     mut_dispatch_rejected_collapsed_into_not_observed),
    ("a fail-gate-stall outcome collapsed into 'pipeline defect' (SC-010/FR-021)",
     mut_gate_stall_collapsed_into_pipeline_defect),
]


# --------------------------------------------------------------------------
# bl-5d622748 (found by the code review of #977): verify-e2e's failures
# from before the stages ran (which steps: see auto-release.yml's comment
# above the configuration step) fail the same way on either
# turn, but were recorded under the turn's mode, so only that mode's next
# pass cleared them. They are now `pre-stage`: a pass in either mode
# clears them, a day that verified nothing does not (review pass 1 of
# #1408), and detect re-checks them on any turn (Gate 64). Each case runs
# the SHIPPED verify-e2e step on both turns, hands its verdict to the
# shipped report step, and runs the body through the shipped reader and
# clearing rule. A static check then holds every verdict call in
# verify-e2e to one rule: "$MODE" only where only that mode's turn runs
# the check, "pre-stage:$MODE" everywhere else.
# --------------------------------------------------------------------------
CONFIG_STEP = "Resolve and validate the end-to-end test repository configuration"
REACHABLE_STEP = "Confirm the test repository is reachable"
CREDENTIAL_STEP = "Confirm the fixture maintainer identity's credential"
EVIDENCE_STEP = "Read container-mode configuration evidence"
CLEANUP_STEP = "Close prior leftovers"
RESET_STEP = "Report the reset outcome"
SPECKIT_STEP = "Resolve this repository's supported Spec Kit version"
PIN_CHECK_STEP = "Confirm the pin tag is an annotated tag on the verified head"
SCAFFOLD_STEP = "Scaffold the fixture and push it to the test repository"
KICKOFF_STEP = "Kick off the trivial end-to-end feature"
POLL_STEP = "Poll the test repository to a verdict"
PRE_STAGE_ARG = '"pre-stage:$MODE"'
MODE_ARG = '"$MODE"'
# Steps whose every verdict is that mode's own: the evidence step exits
# at once on a default-runner turn, and the poll's stages run in the
# turn's mode. Anywhere else, "$MODE" is allowed only inside an
# `if [ "$MODE" = ... ]` block.
MODE_OWNED_STEPS = (EVIDENCE_STEP, POLL_STEP)

# gh, answering the credential step's reads (`GH_STUB_*` picks each
# answer) and the leftover close and kickoff calls (`GH_STUB_FAIL` names
# the call that fails). Anything else is a harness bug, refused loudly.
STUB_GH_UPSTREAM = r"""#!/usr/bin/env bash
case "$*" in
  "repo view "*"--json viewerPermission"*) printf '%s\n' "${GH_STUB_PERMISSION:-WRITE}" ;;
  "api user --jq .login") printf '%s\n' "${GH_STUB_LOGIN:-maintainer}" ;;
  "api -i user")
    printf 'HTTP/2.0 200 OK\r\n'
    [ -z "${GH_STUB_EXPIRY:-}" ] || printf 'github-authentication-token-expiration: %s\r\n' "$GH_STUB_EXPIRY"
    printf '\r\n{"login":"%s"}\n' "${GH_STUB_LOGIN:-maintainer}" ;;
  "api -i -X POST repos/"*|"api -i -X PUT repos/"*) printf 'HTTP/2.0 404 Not Found\r\n' ;;
  "api -i repos/"*"/actions/permissions") printf 'HTTP/2.0 403 Forbidden\r\n' ;;
  "api -i repos/"*"/actions/variables/"*|"api -i repos/"*"/actions/runs"*)
    printf 'HTTP/2.0 %s\r\n' "${GH_STUB_CONTAINER_PROBE:-404 Not Found}" ;;
  "api user/repos"*)
    [ "${GH_STUB_FAIL:-}" != "reachable-repos" ] || exit 1
    printf '%s\n' "${GH_STUB_REPOS:-o/r}" ;;
  "issue list "*) : ;;
  "pr list "*) [ "${GH_STUB_FAIL:-}" != "pr-list" ] || { echo "HTTP 502" >&2; exit 1; }; echo '[]' ;;
  "issue create "*) [ "${GH_STUB_FAIL:-}" != "issue-create" ] || { echo "HTTP 422" >&2; exit 1; }; echo "https://github.com/o/r/issues/5" ;;
  "issue edit "*) [ "${GH_STUB_FAIL:-}" != "issue-edit" ] || { echo "label not found" >&2; exit 1; } ;;
  *) echo "unexpected gh invocation: $*" >&2; exit 1 ;;
esac
"""
# Stands in for uvx so `specify init` fails without the network, or
# succeeds doing nothing when UVX_STUB_OK is set.
STUB_UVX = ("#!/usr/bin/env bash\n[ -z \"${UVX_STUB_OK:-}\" ] || exit 0\n"
            "echo 'specify init: network unreachable' >&2\nexit 1\n")
# Stands in for pin-e2e-wrapper.sh (HARNESS_STUB_PIN_WRAPPER): a pinned
# wrapper carrying the passthrough the default-runner turn blanks, and
# the spec-layout passthrough every turn sets (spec 137 FR-020).
STUB_PIN_WRAPPER = ("#!/usr/bin/env bash\ncat <<'WRAPPER_EOF'\n"
                    "image: ${{ vars.WING_COMMANDER_CONTAINER_IMAGE || '' }}\n"
                    "spec-layout: ${{ vars.WING_COMMANDER_SPEC_LAYOUT || 'main' }}\n"
                    "WRAPPER_EOF\n")

CLASSIC = dict(MAINTAINER_TOKEN="ghp_x", MAINTAINER_USERNAME="maintainer", E2E_REPO="o/r")
FINE = dict(MAINTAINER_TOKEN="github_pat_x", MAINTAINER_USERNAME="maintainer", E2E_REPO="o/r")

# (step, what, env); every case fails before the stages, the same on
# either turn, and must read as `pre-stage` on both.
PRE_STAGE_CASES = [
    (CONFIG_STEP, "the test-repository variable unset", dict(E2E_REPO="")),
    (CONFIG_STEP, "the test-repository variable not OWNER/NAME",
     dict(E2E_REPO="no-slash")),
    (CONFIG_STEP, "the test-repository variable naming this repository",
     dict(E2E_REPO="charlesguse/wing-commander")),
    (REACHABLE_STEP, "the App token could not be minted",
     dict(OK="false", FAILURE_REASON="token-mint-failed", E2E_REPO="o/r")),
    (REACHABLE_STEP, "the test repository unreachable",
     dict(OK="false", FAILURE_REASON="default-branch-unreadable", E2E_REPO="o/r")),
    (CREDENTIAL_STEP, "the maintainer token unset",
     dict(CLASSIC, MAINTAINER_TOKEN="")),
    (CREDENTIAL_STEP, "the maintainer username unset",
     dict(CLASSIC, MAINTAINER_USERNAME="")),
    (CREDENTIAL_STEP, "a maintainer token of neither shape",
     dict(CLASSIC, MAINTAINER_TOKEN="bogus")),
    (CREDENTIAL_STEP, "a classic token for a different login",
     dict(CLASSIC, GH_STUB_LOGIN="someone-else")),
    (CREDENTIAL_STEP, "an expired fine-grained token",
     dict(FINE, GH_STUB_EXPIRY="2020-01-01 00:00:00 UTC")),
    # A warning window that is not a whole number of days made the
    # step's `$(( ))` fail; under the runner's `bash -e` that ended the
    # step with no verdict (review pass 2 of the reworked #1408).
    (CREDENTIAL_STEP, "an expiry warning window that is not a whole number of days",
     dict(FINE, GH_STUB_EXPIRY="2999-01-01 00:00:00 UTC",
          MAINTAINER_TOKEN_EXPIRY_WARNING_DAYS="two weeks",
          HARNESS_WANT_CHECK="fixture maintainer identity expiry warning window")),
    (CREDENTIAL_STEP, "a token reaching more than the test repository",
     dict(CLASSIC, GH_STUB_REPOS="o/r\no/other")),
    (CLEANUP_STEP, "listing the leftover pull requests failed",
     dict(E2E_REPO="o/r", GH_STUB_FAIL="pr-list")),
    (RESET_STEP, "the test repository could not be cloned",
     dict(OK="false", FAILURE_STAGE="clone", E2E_REPO="o/r")),
    (RESET_STEP, "the reset could not be pushed",
     dict(OK="false", FAILURE_STAGE="push", E2E_REPO="o/r")),
    (SPECKIT_STEP, "no SPECKIT_SUPPORTED_VERSION at the verified head",
     dict(HARNESS_WANT_OBSERVED="no such line matched")),
    # The lookup's sed fails outright when the file is gone; under the
    # runner's `bash -e` that ended the step with no verdict, which report
    # then filed under the turn's mode (found by review pass 1 of the
    # reworked #1408).
    (SPECKIT_STEP, "the verified head has no preflight action file",
     dict(HARNESS_NO_PREFLIGHT="1",
          HARNESS_WANT_OBSERVED="the file does not exist at the verified head")),
    (PIN_CHECK_STEP, "e2e-pin crashed and published no tag",
     dict(PIN_TAG="", PIN_FAILURE="", E2E_REPO="o/r")),
    (SCAFFOLD_STEP, "specify init failed",
     dict(E2E_REPO="o/r", PIN_TAG="e2e-verify-1-1", SPECKIT_VERSION="1.0.5",
          DEFAULT_BRANCH="main")),
    # The scaffold's `git add` / `git commit` were unguarded: a failure
    # ended the step under `bash -e` with no verdict (review pass 2 of the
    # reworked #1408).
    (SCAFFOLD_STEP, "committing the scaffold failed",
     dict(E2E_REPO="o/r", PIN_TAG="e2e-verify-1-1", SPECKIT_VERSION="1.0.5",
          DEFAULT_BRANCH="main", UVX_STUB_OK="1", HARNESS_STUB_PIN_WRAPPER="1",
          LAYOUT="series", HARNESS_WANT_CHECK="committing the scaffolded fixture")),
    # Spec 137 (FR-020): a turn with no derived layout cannot set the
    # intake wrapper's spec layout, and says so before the stages run.
    (SCAFFOLD_STEP, "no spec layout derived for this turn",
     dict(E2E_REPO="o/r", PIN_TAG="e2e-verify-1-1", SPECKIT_VERSION="1.0.5",
          DEFAULT_BRANCH="main", UVX_STUB_OK="1", HARNESS_STUB_PIN_WRAPPER="1",
          LAYOUT="", HARNESS_WANT_CHECK="the spec layout this turn exercises")),
    (KICKOFF_STEP, "the kickoff issue could not be created",
     dict(E2E_REPO="o/r", GH_STUB_FAIL="issue-create")),
    (KICKOFF_STEP, "the kickoff issue could not be labelled",
     dict(E2E_REPO="o/r", GH_STUB_FAIL="issue-edit")),
]
# A check only a container turn runs stays that mode's own: a
# default-runner pass never ran it, so it must not clear it.
MODE_OWNED_CASES = [
    (CREDENTIAL_STEP, "the token lacks Variables/Actions read (container-only probe)",
     dict(FINE, GH_STUB_CONTAINER_PROBE="403 Forbidden"), "container"),
]
UPSTREAM_STEPS = sorted({c[0] for c in PRE_STAGE_CASES + MODE_OWNED_CASES})
VERDICT_CALL_STEPS = UPSTREAM_STEPS + [EVIDENCE_STEP, POLL_STEP]

# The shared scripts the chain runs, and an override a mutation swaps in.
SHARED = {}


def shared_text(rel):
    if rel in SHARED:
        return SHARED[rel]
    with open(rel, encoding="utf-8") as fh:
        return fh.read()


def _stage_shared(workdir):
    for rel in (VERDICT_SCRIPT_REL, OUTSTANDING_SCRIPT_REL):
        dst = os.path.join(workdir, rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        with open(dst, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(shared_text(rel))


def run_outstanding(args, stdin):
    """The (mutable) shipped reader, run with `args` on `stdin`."""
    with tempfile.NamedTemporaryFile("w", suffix=".sh", delete=False,
                                     encoding="utf-8", newline="\n") as fh:
        fh.write(shared_text(OUTSTANDING_SCRIPT_REL))
    try:
        proc = subprocess.run([BASH, fh.name] + args, input=stdin,
                              capture_output=True, text=True, encoding="utf-8")
    finally:
        os.unlink(fh.name)
    if proc.returncode != 0:
        return f"<reader exited {proc.returncode}: {proc.stderr.strip()}>"
    return proc.stdout.strip()


def run_upstream(step_name, script, env, extra, tmproot):
    """Run one verify-e2e step; return (rc, output, verdict or '')."""
    workdir = tempfile.mkdtemp(dir=tmproot)
    runner_temp = tempfile.mkdtemp(dir=tmproot)
    bindir = tempfile.mkdtemp(dir=tmproot)
    _stage_shared(workdir)
    os.makedirs(os.path.join(workdir, "e2e-test-repo"))
    # The verified head's preflight action, with no SPECKIT_SUPPORTED_VERSION
    # line, as the Spec Kit version lookup reads it from the checkout (or
    # no file at all, for HARNESS_NO_PREFLIGHT, which the step never sees).
    extra = dict(extra)
    preflight = os.path.join(workdir, "e2e-source", ".github", "actions",
                             "wing-commander-preflight", "action.yml")
    os.makedirs(os.path.dirname(preflight))
    if not extra.pop("HARNESS_NO_PREFLIGHT", ""):
        with open(preflight, "w", encoding="utf-8", newline="\n") as fh:
            fh.write("name: preflight\n")
    if extra.pop("HARNESS_STUB_PIN_WRAPPER", ""):
        stub = os.path.join(workdir, ".github", "actions", "_shared", "pin-e2e-wrapper.sh")
        with open(stub, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(STUB_PIN_WRAPPER)
        # The clone is not a git repository here, so `git add` fails; the
        # ceiling stops git finding any repository above the temp dir.
        extra["GIT_CEILING_DIRECTORIES"] = os.path.dirname(workdir)
    for name, text in (("gh", STUB_GH_UPSTREAM), ("uvx", STUB_UVX)):
        path = os.path.join(bindir, name)
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        os.chmod(path, 0o755)
    run_env = dict(env)
    run_env.update(GITHUB_REPOSITORY="charlesguse/wing-commander", HEAD_SHA=HEAD,
                   GITHUB_WORKSPACE=workdir,
                   PATH=bindir + os.pathsep + os.environ["PATH"])
    run_env.update(extra)
    try:
        rc, out, outputs, _ = run_step(BASH, script, workdir, run_env, runner_temp,
                                       path_prepend=bindir,
                                       shell=step_shell(WORKFLOW, step_name))
    finally:
        for d in (workdir, runner_temp, bindir):
            shutil.rmtree(d, ignore_errors=True)
    return rc, out, outputs.get("verdict") or ""


def chain_body(steps, step_name, extra, mode, report_script, report_env, tmproot, tag):
    """The failure body report writes for this step's verdict on `mode`'s
    turn, or (None, failure)."""
    script, env = steps[step_name]
    extra = dict(extra)
    want_check = extra.pop("HARNESS_WANT_CHECK", "")
    want_observed = extra.pop("HARNESS_WANT_OBSERVED", "")
    rc, out, verdict = run_upstream(step_name, script, env, dict(extra, MODE=mode), tmproot)
    if rc != 0 or not verdict:
        return None, f"{tag} {step_name!r} exited {rc} with no verdict:\n{out}"
    try:
        parsed = json.loads(verdict)
    except ValueError:
        parsed = {}
    if want_check and parsed.get("failing_check") != want_check:
        return None, (f"{tag} {step_name!r} failed at {parsed.get('failing_check')!r}, "
                      f"not the check this case drives ({want_check!r}):\n{verdict}")
    # 045 FR-026: the report states what was observed.
    if want_observed and parsed.get("observed") != want_observed:
        return None, (f"{tag} {step_name!r} reports {parsed.get('observed')!r} as "
                      f"observed, expected {want_observed!r} (045 FR-026):\n{verdict}")
    sc = dict(name=tag, env=dict(
        DETECT_RESULT="success", HAS_NEW_WORK="true", TAG_EXISTS="true",
        LATEST_TAG="v2.7.2", HEAD_SHA=HEAD, VERIFY_RESULT="success",
        VERDICT_JSON=verdict, RUN_MODE=mode))
    rc, out, _, outputs, body, _ = run_scenario(report_script, report_env, sc, tmproot)
    if rc != 0 or outputs.get("action") != "report":
        return None, (f"{tag} report exited {rc}, action "
                      f"{outputs.get('action')!r}:\n{out}")
    return body, None


def upstream_suite(steps, report_script, report_env, tmproot):
    failures = []
    for step_name, what, extra in PRE_STAGE_CASES:
        for mode, other in (("container", "default-runner"),
                            ("default-runner", "container")):
            tag = f"[bl-5d622748: {what}, {mode} turn]"
            body, err = chain_body(steps, step_name, extra, mode, report_script,
                                   report_env, tmproot, tag)
            if err:
                failures.append(err)
                continue
            if f"this was a {mode}-mode turn" not in body:
                failures.append(f"{tag} the failure body no longer names the "
                                f"{mode} turn it ran on (specs/054 FR-020):\n{body}")
            got = run_outstanding([], json.dumps([body]))
            if got != "pre-stage":
                failures.append(f"{tag} detect's reader files this failure as "
                                f"{got!r}; expected 'pre-stage', which either "
                                f"mode's pass clears:\n{body}")
                continue
            for passed, want in ((other, ""), (mode, ""), ("none", "pre-stage")):
                left = run_outstanding(["--after-pass", passed], got)
                if left != want:
                    failures.append(
                        f"{tag} after a {passed} pass, {left!r} is outstanding, "
                        f"expected {want!r}" + (
                            " -- a day that verified nothing must not clear a "
                            "failure whose cause may remain" if passed == "none"
                            else " -- that pass got past the same step"))
            due = run_outstanding(["--recheck", other], got)
            if due != "pre-stage":
                failures.append(f"{tag} the {other} turn re-checks {due!r}, "
                                f"expected 'pre-stage' (detect re-checks it on "
                                f"either turn)")
    for step_name, what, extra, mode in MODE_OWNED_CASES:
        tag = f"[bl-5d622748: {what}, {mode} turn]"
        body, err = chain_body(steps, step_name, extra, mode, report_script,
                               report_env, tmproot, tag)
        if err:
            failures.append(err)
            continue
        got = run_outstanding([], json.dumps([body]))
        if got != mode:
            failures.append(f"{tag} detect's reader files this failure as {got!r}; "
                            f"only a {mode} turn runs this check, so it must stay "
                            f"{mode!r}, or a pass in the other mode would clear "
                            f"it unchecked:\n{body}")
    return failures


def _mode_guarded_lines(script):
    """Line indexes inside an `if [ "$MODE" = "<mode>" ]; then` block."""
    guarded, stack = set(), []
    for i, line in enumerate(script.split("\n")):
        indent = len(line) - len(line.lstrip())
        stripped = line.strip()
        if stack and stripped == "fi" and indent == stack[-1]:
            stack.pop()
            continue
        if stack:
            guarded.add(i)
        if stripped.startswith('if [ "$MODE" = "') and stripped.endswith("then"):
            stack.append(indent)
    return guarded


def site_failures(steps):
    """Every verdict call in verify-e2e passes "$MODE" exactly where only
    that mode's turn runs the check, and "pre-stage:$MODE" everywhere else.
    `steps` holds every verify-e2e step that calls the verdict helper (see
    upstream_steps), so a new or renamed step is held to the same rule."""
    failures = []
    for name in sorted(set(VERDICT_CALL_STEPS) | set(steps)):
        if name not in steps:
            failures.append(f"[bl-5d622748: {name!r}] is no longer a verify-e2e step "
                            f"that calls the verdict helper -- update this harness "
                            f"alongside the step")
            continue
        script = steps[name][0]
        guarded = _mode_guarded_lines(script)
        calls = 0
        for i, line in enumerate(script.split("\n")):
            if "auto-release-verdict.sh" not in line or line.lstrip().startswith("#"):
                continue
            calls += 1
            owned = name in MODE_OWNED_STEPS or i in guarded
            want = MODE_ARG if owned else PRE_STAGE_ARG
            has = (MODE_ARG + " " in line or line.rstrip().endswith(MODE_ARG),
                   PRE_STAGE_ARG in line)
            ok = has[0] and not has[1] if owned else has[1]
            if not ok:
                failures.append(
                    f"[bl-5d622748: {name!r} line {i + 1}] passes the wrong mode; "
                    f"expected {want} because "
                    + ("only this mode's turn runs the check" if owned else
                       "the same failure would occur on the other turn")
                    + f":\n{line.strip()}")
        if not calls:
            failures.append(f"[bl-5d622748: {name!r}] has no verdict call left -- "
                            f"update this harness alongside the step")
    return failures


def upstream_steps():
    """Every verify-e2e step whose run: calls the verdict helper, the named
    cases' steps and any other, so site_failures misses none of them."""
    names = [s.get("name") for s in (find_job(WORKFLOW, "verify-e2e").get("steps") or [])
             if "auto-release-verdict.sh" in str(s.get("run") or "")]
    return {name: render_step(find_step(WORKFLOW, name)) for name in names}


def _step_swap(steps, name, old, new, count=None):
    script, env = steps[name]
    n = script.count(old)
    if not n or (count is not None and n != count):
        return None
    out = dict(steps)
    out[name] = (script.replace(old, new), env)
    return out


def _line_swap(steps, name, needle):
    """Flip the one verdict call whose line holds `needle` from "$MODE" to
    "pre-stage:$MODE"."""
    script, env = steps[name]
    lines = script.split("\n")
    hits = [i for i, l in enumerate(lines)
            if needle in l and l.rstrip().endswith(MODE_ARG)]
    if len(hits) != 1:
        return None
    i = hits[0]
    lines[i] = lines[i].rstrip()[:-len(MODE_ARG)] + PRE_STAGE_ARG
    out = dict(steps)
    out[name] = ("\n".join(lines), env)
    return out


def _shared_swap(rel, old, new):
    text = shared_text(rel)
    return None if text.count(old) != 1 else {rel: text.replace(old, new)}


def upstream_mutations(steps):
    """(label, mutated steps or None, shared-script overrides or None); a
    None where a mutation was meant means it found nothing to change."""
    out = []
    for name in UPSTREAM_STEPS:
        out.append((f"bl-5d622748: {name!r} records its pre-stage failures under "
                    f"the turn's mode", _step_swap(steps, name, PRE_STAGE_ARG, MODE_ARG),
                    {}))
    out.append(("bl-5d622748: the container-only credential probe recorded as "
                "pre-stage, so a default-runner pass clears it unchecked",
                _line_swap(steps, CREDENTIAL_STEP, "Variables and Actions read"), {}))
    out.append(("bl-5d622748: the default-runner-only blanking check recorded as "
                "pre-stage", _line_swap(steps, SCAFFOLD_STEP,
                                        "blanking the container-image passthrough"), {}))
    unnamed = dict(steps)
    unnamed["A verify-e2e step no case names"] = (
        'bash .github/actions/_shared/auto-release-verdict.sh "fail-infra" '
        '"$HEAD_SHA" "a new pre-stage check" "it passes" "it failed" "$E2E_REPO" "$MODE"', {})
    out.append(("bl-5d622748: a verdict call in a verify-e2e step no case names "
                "passes the turn's mode, unchecked", unnamed, {}))
    rel = OUTSTANDING_SCRIPT_REL
    out.append(("bl-5d622748 rule: a day that verified nothing clears a pre-stage "
                "failure", steps, _shared_swap(
                    rel, 'del(.unrecorded)\n    | if',
                    'del(.unrecorded, .["pre-stage"])\n    | if')))
    out.append(("bl-5d622748 rule: a verifying pass in either mode leaves a "
                "pre-stage failure outstanding", steps, _shared_swap(
                    rel, 'del(.[$p], .["pre-stage"])', 'del(.[$p])')))
    out.append(("bl-5d622748 rule: the reader files a pre-stage failure as "
                "unrecorded", steps, _shared_swap(
                    rel, 'or $m == "pre-stage" then $m', 'then $m')))
    out.append(("bl-5d622748: the verdict helper writes `pre-stage:<turn>` "
                "verbatim, which reads as unrecorded", steps, _shared_swap(
                    VERDICT_SCRIPT_REL, "  pre-stage:?*) mode=", "  pre-stage:?*) : || mode=")))
    return out


CLOSE_STEP = "Close the failure issue on success"


def close_site_failures():
    """The close site names the issue detect read (found by the code review
    of #977): the composite's label lookup would close whatever issue
    carries the label at report time, even one opened or reopened after
    detect computed the close decision from another issue's record. The
    composite's own handling of `issue-number` is driven in
    stage-findings-tests/run_fixtures.py."""
    with_ = find_step(WORKFLOW, CLOSE_STEP).get("with") or {}
    got = str(with_.get("issue-number", "")).strip()
    want = "${{ needs.detect.outputs.failure-issue }}"
    if got != want:
        return [f"{CLOSE_STEP!r} must pass issue-number: {want} (got {got!r}), "
                f"so it closes the issue detect read and never one a fresh "
                f"label lookup finds"]
    return []


def main():
    global BASH
    use_utf8_stdout()
    ensure_jq()
    BASH = resolve_bash()
    if not os.path.isfile(WORKFLOW):
        sys.exit(f"::error::run this from the repository root; {WORKFLOW} not found.")

    step = find_step(WORKFLOW, STEP)
    script, env = render_step(step)

    tmproot = tempfile.mkdtemp()
    failures = []
    mutations_run = 0
    try:
        ups = upstream_steps()
        failures = (suite(script, env, tmproot) + close_site_failures()
                    + upstream_suite(ups, script, env, tmproot) + site_failures(ups))
        for f in failures:
            print(f"::error::{f}")
        for label, mutated_steps, overrides in upstream_mutations(ups):
            if mutated_steps is None or overrides is None:
                print(f"::error::mutation {label!r} found nothing to change -- "
                      f"update this harness alongside the step or script.")
                failures.append(f"mutation inapplicable: {label}")
                continue
            mutations_run += 1
            SHARED.clear()
            SHARED.update(overrides)
            try:
                # A step mutation cannot change the report scenarios; a
                # shared-script one can change both.
                broke = ((suite(script, env, tmproot) if overrides else [])
                         + upstream_suite(mutated_steps, script, env, tmproot)
                         + site_failures(mutated_steps))
            finally:
                SHARED.clear()
            if broke:
                print(f"Mutation OK - {label}: {len(broke)} assertion(s) fail.")
            else:
                print(f"::error::MUTATION SURVIVED - {label} broke nothing.")
                failures.append(f"mutation survived: {label}")
        for label, mutate in MUTATIONS:
            mutated = mutate(script)
            if mutated == script:
                print(f"::error::mutation {label!r} changed nothing — the code "
                      f"it edits was rewritten. Update the mutation so this "
                      f"harness keeps proving it can fail.")
                failures.append(f"mutation inapplicable: {label}")
                continue
            mutations_run += 1
            broke = suite(mutated, env, tmproot)
            if broke:
                print(f"Mutation OK - {label}: {len(broke)} assertion(s) fail.")
            else:
                print(f"::error::MUTATION SURVIVED - reintroducing {label} broke "
                      f"nothing in this suite, so the suite is not testing that "
                      f"defect. Fix the scenarios, not the mutation.")
                failures.append(f"mutation survived: {label}")
    finally:
        shutil.rmtree(tmproot, ignore_errors=True)

    print(f"auto-release report: {len(SCENARIOS)} scenario(s), "
          f"{len(PRE_STAGE_CASES) * 2 + len(MODE_OWNED_CASES)} verify-e2e chain "
          f"case(s), {mutations_run} mutation(s) run; {len(failures)} failure(s).")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()

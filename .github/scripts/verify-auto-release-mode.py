#!/usr/bin/env python3
"""Gate 64 -- auto-release.yml's mode derivation never repeats a mode across
a year boundary (specs/054-e2e-container-coverage, SC-009).

WHY THIS EXISTS
---------------
The `mode` step used to derive the container/default-runner alternation from
day-of-year parity (`date -u +%j`). Day-of-year resets to 1 every January
1st, and in a non-leap year day 365 (December 31st) and day 1 (January 1st)
are both odd -- so a scheduled run landing on either side of that boundary
got the SAME mode twice in a row instead of alternating, silently skipping
the default-runner leg for one rotation. A monotonic day count (days since
the Unix epoch) has no such seam: consecutive calendar days always increment
it by exactly one, in any year.

This harness EXECUTES the shipped "Derive this run's execution mode
(container vs default-runner)" step (read out of auto-release.yml at run
time, so there is no second copy to drift) against a stubbed `date`, and
ends with a MUTATION that puts the day-of-year parity check back to prove
the year-boundary scenario actually fails on that defect.

#966 extended this gate to the step right after it in `detect`, "Decide
whether this run verifies (unreleased head, or an open failure in this
run's mode)": a container-mode failure was closed by a default-runner pass
and then never re-checked, because every later quiet day skipped
verification. The step is executed, verbatim, under a stubbed `gh` (the
issue lookup and the issue's comments), for each record an open
auto-release:failed issue can carry -- including a failure in the other
mode appended as a bot comment, which a body-only read missed, and the
pass notes report leaves when a success clears only part of the record;
static checks then pin the job conditions that consume its output
(e2e-pin and verify-e2e on run-verification, decide-version still on
has-new-work), and mutations put the mode-blind shapes back.

bl-5d622748 added `pre-stage`: a verify-e2e failure from before the stages
ran, which fails the same way on either turn. detect re-checks it on ANY
turn, not only the one it landed on, because a pass in either mode clears
it and a quiet day does not; an unrecorded failure still re-checks on no
turn. The decision is the shared reader's `--recheck`, so the scenarios
below also run against mutated copies of that script.

Usage: python3 .github/scripts/verify-auto-release-mode.py
Requires: bash, jq. See wc_shell_harness.py for running this on Windows.
"""
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from wc_shell_harness import (  # noqa: E402
    ensure_jq, find_job, find_step, gh_error_stub_arm, parse_github_output,
    resolve_bash, run_step, use_utf8_stdout)

WORKFLOW = ".github/workflows/auto-release.yml"
STEP = "Derive this run's execution mode (container vs default-runner)"
VERIFY_STEP = ("Decide whether this run verifies (unreleased head, or an "
               "open failure this turn can re-check)")

BASH = None

# The mode step reads the scheduled-run history (spec 137 FR-020): the
# completed scheduled run ids, newest first, then each run's jobs until the
# first whose verify-e2e ran, whose "Verification index N" step name it reads
# back. `date` is a fixed stub so the calendar can never influence the result.
# GH_STUB_RUN_IDS lists the retained ids newest first; GH_STUB_RAN lists
# `id:index` for each run whose verify-e2e ran (`id:` for one that predates
# the marker).
STUB_GH_RUNS = r'''#!/usr/bin/env bash
case "$*" in
  "api --paginate repos/"*"/actions/runs/"*"/jobs"*)
    id="${3##*/runs/}"; id="${id%%/*}"
    for r in $GH_STUB_RAN; do
      if [ "${r%%:*}" = "$id" ]; then
        echo ran
        [ -z "${r#*:}" ] || echo "index ${r#*:}"
        exit 0
      fi
    done
    exit 0
    ;;
  "api --paginate repos/"*"/runs?"*)
    if [ -n "${GH_STUB_FAIL_RUNS:-}" ]; then echo "boom" >&2; exit 1; fi
    for i in $GH_STUB_RUN_IDS; do echo "$i"; done
    exit 0
    ;;
esac
echo "unexpected gh invocation: $*" >&2
exit 1
'''

STUB_DATE = r'''#!/usr/bin/env bash
printf '%s\n' 1781438400
'''


def run_mode_step(script, history, container_paused, tmproot):
    workdir = tempfile.mkdtemp(dir=tmproot)
    runner_temp = tempfile.mkdtemp(dir=tmproot)
    bindir = tempfile.mkdtemp(dir=tmproot)

    gh_path = os.path.join(bindir, "gh")
    with open(gh_path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(STUB_GH_RUNS)
    os.chmod(gh_path, 0o755)
    date_path = os.path.join(bindir, "date")
    with open(date_path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(STUB_DATE)
    os.chmod(date_path, 0o755)

    env = {
        "CONTAINER_PAUSED": container_paused,
        "GITHUB_REPOSITORY": "example/repo",
        # history is oldest first; the API lists newest first.
        "GH_STUB_RUN_IDS": "" if history is None else " ".join(str(h[0]) for h in reversed(history)),
        "GH_STUB_RAN": "" if history is None else " ".join(
            "{0}:{1}".format(h[0], "" if h[2] is None else h[2]) for h in history if h[1]),
        "GH_STUB_FAIL_RUNS": "1" if history is None else "",
        "PATH": bindir + os.pathsep + os.environ["PATH"],
    }
    rc, out, outputs, _summary = run_step(BASH, script, workdir, env,
                                          runner_temp, path_prepend=bindir)
    for d in (workdir, runner_temp, bindir):
        import shutil
        shutil.rmtree(d, ignore_errors=True)
    if rc != 0:
        sys.exit(f"::error::the mode step exited {rc}:\n{out}")
    return outputs.get("mode"), outputs.get("paused"), outputs.get("layout"), outputs.get("index")


# Spec 137 FR-020 / research.md D12: the schedule is a function of this
# run's index among the scheduled verifications that actually ran, carried
# forward from the previous verification's own recorded index. A run is
# (id, ran, index): ran=False models a quiet day whose verification was
# skipped; index is the index that run recorded (None: no marker).
def _runs(*indexes):
    return [(i + 1, True, x) for i, x in enumerate(indexes)]


def _expected(index):
    return ("default-runner" if (index // 2) % 2 == 0 else "container",
            "main" if index % 2 == 0 else "series")


def suite(script, tmproot):
    failures = []
    # Four consecutive verifications cover all four combinations; skipped
    # days in between never shift the pattern.
    for skipped_between in (False, True):
        seen = set()
        history = []
        for index in range(4):
            mode, _p, layout, got = run_mode_step(script, history, "false", tmproot)
            want = _expected(index)
            tag = f"[index {index}, skipped days between: {skipped_between}]"
            if (mode, layout) != want or got != str(index):
                failures.append(f"{tag} got mode={mode!r} layout={layout!r} index={got!r}, "
                                f"expected {want} at index {index}")
            seen.add((mode, layout))
            history.append((len(history) + 1, True, got))
            if skipped_between:
                history.append((len(history) + 1, False, None))
        if len(seen) != 4:
            failures.append(f"four runs covered {len(seen)} combination(s), not 4: {seen}")

    # Round-4 review of #1557: the retained history is a window, not the
    # whole record. Once older runs expire the rotation must keep turning:
    # with only the last two runs retained (the previous verification at
    # index 41, then a quiet day), this run is index 42, whatever the
    # number of retained runs.
    for retained in ([(900, True, "41"), (901, False, None)],
                     [(899, True, "40"), (900, True, "41")]):
        mode, _p, layout, got = run_mode_step(script, retained, "false", tmproot)
        if got != "42" or (mode, layout) != _expected(42):
            failures.append(f"[retention window {retained}] got index={got!r} "
                            f"mode={mode!r} layout={layout!r}, expected index 42 {_expected(42)}")

    # Two consecutive runs always cover both layouts.
    l0 = run_mode_step(script, [], "false", tmproot)[2]
    l1 = run_mode_step(script, _runs("0"), "false", tmproot)[2]
    if l0 == l1:
        failures.append("two consecutive verifications ran the same layout")

    # A previous verification that predates the marker starts at zero.
    got = run_mode_step(script, _runs(None), "false", tmproot)[3]
    if got != "0":
        failures.append(f"[previous verification without a marker] got index {got!r}, expected 0")

    # Pause control: forces default-runner + paused=true on an otherwise-
    # container turn (index 2), keeps the layout alternating, never marks a
    # default-runner turn paused.
    mode, paused, layout, _i = run_mode_step(script, _runs("0", "1"), "true", tmproot)
    if (mode, paused, layout) != ("default-runner", "true", "main"):
        failures.append(
            "[pause control on a container turn] expected default-runner/"
            f"paused=true/main, got {mode!r}/{paused!r}/{layout!r}")
    mode, paused, layout, _i = run_mode_step(script, _runs("0"), "true", tmproot)
    if (mode, paused, layout) != ("default-runner", "false", "series"):
        failures.append(
            "[pause control on a default-runner turn] expected default-runner/"
            f"paused=false/series, got {mode!r}/{paused!r}/{layout!r}")

    # An unreadable history counts zero and never fails the step.
    mode, _p, layout, _i = run_mode_step(script, None, "false", tmproot)
    if (mode, layout) != ("default-runner", "main"):
        failures.append(f"[unreadable history] got {mode!r}/{layout!r}")
    return failures


def mut_retained_count(script):
    """Round-4 review of #1557: count the retained verifications instead of
    carrying the previous one's index forward."""
    old = "verified_index=$(( prev + 1 ))"
    if script.count(old) != 1 or script.count("\n  break\n") != 1:
        sys.exit("::error::verify-auto-release-mode: could not locate the "
                 "carried-forward index to mutate -- update this harness "
                 "alongside the step.")
    return script.replace(old, "verified_index=$(( verified_index + 1 ))", 1).replace(
        "\n  break\n", "\n", 1)


def mut_calendar_days(script):
    """Put calendar-day parity back instead of the verification count."""
    old = "verified_index=0\n"
    new = "verified_index=$(( $(date -u +%s) / 86400 ))\n"
    if script.count(old) != 1:
        sys.exit("::error::verify-auto-release-mode: could not locate the "
                 "verification index to mutate -- update this harness "
                 "alongside the step.")
    return script.replace(old, new, 1).replace(
        "verified_index=$(( verified_index + 1 ))", ":", 1)


# --------------------------------------------------------------------------
# #966: detect's "does this run verify" decision.
# --------------------------------------------------------------------------
# The step makes two `gh` reads: the open auto-release:failed issue (`gh
# issue list ... --json number,body --jq '.[0] // empty'`) and that issue's
# comments (`gh api repos/.../issues/N/comments --paginate --jq ...`). The
# stub answers each from raw API-shaped JSON (GH_STUB_ISSUES, a list of
# issues; GH_STUB_COMMENTS, the REST comment list) and applies the step's
# own --jq filter to it with the real jq, so the bot-only comment filter is
# exercised too. A failed read is gh's real two-stream shape (#497):
# the JSON error body on stdout, the message on stderr, exit 1.
def _stub_gh():
    return r'''#!/usr/bin/env bash
filter=""
args=("$@")
for ((i = 0; i < ${#args[@]}; i++)); do
  if [ "${args[$i]}" = "--jq" ]; then filter="${args[$((i + 1))]}"; fi
done
case "$*" in
  "issue list"*)
    if [ -n "${GH_STUB_FAIL_LIST:-}" ]; then
''' + gh_error_stub_arm("issue list", "502", "Bad Gateway") + r'''    fi
    printf '%s' "${GH_STUB_ISSUES:-[]}" | jq -r "$filter"
    exit $?
    ;;
  "api repos/"*"/issues/"*"/comments --paginate"*)
    if [ -n "${GH_STUB_FAIL_COMMENTS:-}" ]; then
''' + gh_error_stub_arm("api comments", "403", "Resource not accessible by integration") + r'''    fi
    printf '%s' "${GH_STUB_COMMENTS:-[]}" | jq -c "$filter"
    exit $?
    ;;
esac
echo "unexpected gh invocation: $*" >&2
exit 1
'''


BOT = "github-actions[bot]"


def _issues(body, number=966):
    return json.dumps([{"number": number, "body": body}])


def _comments(*entries):
    """REST-shaped comments: (login, body) pairs, oldest first."""
    return json.dumps([{"user": {"login": login}, "body": body}
                       for login, body in entries])


CONTAINER_BODY = ("**Classification**: pipeline defect (fail-wrong-output)\n\n"
                  "**Verified head**: abc\n\n**Mode**: container\n\n"
                  "**Failing check**: verify-image-prerequisites\n")
DEFAULT_RUNNER_BODY = ("**Classification**: infrastructure (fail-infra)\r\n\r\n"
                       "**Mode**: default-runner\r\n\r\n**Failing check**: reset\r\n")
PAUSED_BODY = ("**Classification**: infrastructure (fail-infra)\n\n"
               "**Mode**: default-runner (container mode not exercised: paused)\n")
UNKNOWN_BODY = ("**Classification**: infrastructure (job failure)\n\n"
                "**Mode**: unknown (this run did not reach verify-e2e, or its mode "
                "could not be read)\n")
COLLISION_BODY = "**Classification**: version collision\n\n**Verified head**: abc\n"
CONTAINER_PASS_NOTE = ("**Passed mode**: container\n\nv2.7.7 released. Still "
                       "outstanding on this issue: default-runner\n")
DEFAULT_RUNNER_PASS_NOTE = "**Passed mode**: default-runner\n\nv2.7.7 released.\n"
PRE_STAGE_BODY = ("**Classification**: infrastructure (fail-infra)\n\n"
                  "**Verified head**: abc\n\n**Mode**: pre-stage (failed before the "
                  "stages ran, the same on either turn; this was a container-mode "
                  "turn)\n")
QUIET_DAY_PASS_NOTE = ("**Passed mode**: none (nothing verified, so it clears only "
                       "unrecorded failures: a collision, a release failure, a job "
                       "crash)\n\nv2.7.7 already released. Still outstanding on "
                       "this issue: pre-stage\n")

# (name, HAS_NEW_WORK, MODE, issues JSON (None: the list read fails),
#  comments JSON (None: the comment read fails), expected run-verification,
#  expected failure-issue-modes, expected failure-issue)
NO_COMMENTS = "[]"
VERIFY_SCENARIOS = [
    ("no unreleased head, open container failure, container turn: the "
     "failing mode is re-verified (#966)",
     "false", "container", _issues(CONTAINER_BODY), NO_COMMENTS,
     "true", "container", "966"),
    ("no unreleased head, open container failure, default-runner turn: "
     "nothing to verify -- the container failure waits for its own turn",
     "false", "default-runner", _issues(CONTAINER_BODY), NO_COMMENTS,
     "false", "container", "966"),
    ("no unreleased head, open default-runner failure (CRLF body), "
     "default-runner turn: re-verified",
     "false", "default-runner", _issues(DEFAULT_RUNNER_BODY), NO_COMMENTS,
     "true", "default-runner", "966"),
    ("a failure filed on a paused container turn records the default-runner "
     "mode that actually ran",
     "false", "default-runner", _issues(PAUSED_BODY), NO_COMMENTS,
     "true", "default-runner", "966"),
    ("an open failure no single mode owns is unrecorded and triggers nothing",
     "false", "container", _issues(UNKNOWN_BODY), NO_COMMENTS,
     "false", "unrecorded", "966"),
    ("a collision body carries no Mode line: unrecorded",
     "false", "default-runner", _issues(COLLISION_BODY), NO_COMMENTS,
     "false", "unrecorded", "966"),
    # The known gap this PR closes: failures are deduped by label, so a
    # later failure in the other mode is a COMMENT on the open issue.
    ("a container failure appended as a bot comment to an unrecorded issue: "
     "the container turn re-verifies it",
     "false", "container", _issues(UNKNOWN_BODY),
     _comments((BOT, CONTAINER_BODY)), "true", "container unrecorded", "966"),
    ("a default-runner failure appended to a container issue: both modes "
     "outstanding, and the default-runner turn re-verifies",
     "false", "default-runner", _issues(CONTAINER_BODY),
     _comments((BOT, DEFAULT_RUNNER_BODY)), "true", "container default-runner", "966"),
    ("a container pass note clears container; the appended default-runner "
     "failure is still outstanding, the container turn does nothing",
     "false", "container", _issues(CONTAINER_BODY),
     _comments((BOT, DEFAULT_RUNNER_BODY), (BOT, CONTAINER_PASS_NOTE)),
     "false", "default-runner", "966"),
    ("a failure in a mode AFTER that mode's pass note is outstanding again",
     "false", "container", _issues(CONTAINER_BODY),
     _comments((BOT, DEFAULT_RUNNER_BODY), (BOT, CONTAINER_PASS_NOTE),
               (BOT, CONTAINER_BODY)),
     "true", "container default-runner", "966"),
    ("a pass note clears an unrecorded failure too, whatever its mode",
     "false", "container", _issues(UNKNOWN_BODY),
     _comments((BOT, DEFAULT_RUNNER_PASS_NOTE)), "false", "", "966"),
    ("a human's comment quoting a Mode or Passed mode line is not evidence",
     "false", "default-runner", _issues(CONTAINER_BODY),
     _comments(("a-maintainer", DEFAULT_RUNNER_BODY),
               ("a-maintainer", "**Passed mode**: container\n")),
     "false", "container", "966"),
    ("a bot comment that is neither a failure nor a pass note is ignored",
     "false", "container", _issues(COLLISION_BODY),
     _comments((BOT, "**Mode**: container (quoted in passing)\n")),
     "false", "unrecorded", "966"),
    # bl-5d622748: a failure from before the stages ran.
    ("no unreleased head, open pre-stage failure filed on a container turn, "
     "container turn: re-verified",
     "false", "container", _issues(PRE_STAGE_BODY), NO_COMMENTS,
     "true", "pre-stage", "966"),
    ("no unreleased head, open pre-stage failure filed on a container turn, "
     "default-runner turn: re-verified too -- either mode's pass clears it",
     "false", "default-runner", _issues(PRE_STAGE_BODY), NO_COMMENTS,
     "true", "pre-stage", "966"),
    ("a quiet day's pass note does not clear a pre-stage failure: still "
     "re-verified",
     "false", "default-runner", _issues(PRE_STAGE_BODY),
     _comments((BOT, QUIET_DAY_PASS_NOTE)), "true", "pre-stage", "966"),
    ("a default-runner pass note clears a pre-stage failure filed on a "
     "container turn: nothing left to re-verify",
     "false", "container", _issues(PRE_STAGE_BODY),
     _comments((BOT, DEFAULT_RUNNER_PASS_NOTE)), "false", "", "966"),
    ("a pre-stage failure appended to an unrecorded issue re-verifies; the "
     "unrecorded one alone would not",
     "false", "default-runner", _issues(UNKNOWN_BODY),
     _comments((BOT, PRE_STAGE_BODY)), "true", "pre-stage unrecorded", "966"),
    ("a container failure beside a pre-stage one: the default-runner turn "
     "re-verifies for the pre-stage one",
     "false", "default-runner", _issues(CONTAINER_BODY),
     _comments((BOT, PRE_STAGE_BODY)), "true", "container pre-stage", "966"),
    ("no open failure issue, nothing unreleased: a quiet day",
     "false", "container", "[]", NO_COMMENTS, "false", "", ""),
    ("unreleased head, no open failure: verified, as before",
     "true", "default-runner", "[]", NO_COMMENTS, "true", "", ""),
    ("unreleased head, open failure in the other mode: still verified",
     "true", "default-runner", _issues(CONTAINER_BODY), NO_COMMENTS,
     "true", "container", "966"),
    ("the issue lookup fails: unreadable, and only unreleased work verifies",
     "false", "container", None, NO_COMMENTS, "false", "unreadable", ""),
    ("the issue lookup fails on a day with unreleased work: still verified",
     "true", "container", None, NO_COMMENTS, "true", "unreadable", ""),
    ("the comment read fails: unreadable -- never the body alone, which "
     "would miss a failure appended in the other mode",
     "false", "container", _issues(CONTAINER_BODY), None,
     "false", "unreadable", ""),
    ("the issue lookup returns no usable number: unreadable",
     "false", "container", json.dumps([{"body": CONTAINER_BODY}]), NO_COMMENTS,
     "false", "unreadable", ""),
]

OUTSTANDING_REL = os.path.join(".github", "actions", "_shared",
                               "auto-release-outstanding-modes.sh")


def run_verify_step(script, has_new_work, mode, issues, comments, tmproot,
                    reader=None):
    import shutil
    workdir = tempfile.mkdtemp(dir=tmproot)
    runner_temp = tempfile.mkdtemp(dir=tmproot)
    bindir = tempfile.mkdtemp(dir=tmproot)
    # The step runs the shipped reader repo-relative, as it does from the
    # real checkout; stage it (or a mutated copy) at that path in this bare
    # workdir.
    dst = os.path.join(workdir, OUTSTANDING_REL)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    if reader is None:
        shutil.copyfile(OUTSTANDING_REL, dst)
    else:
        with open(dst, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(reader)
    gh_path = os.path.join(bindir, "gh")
    with open(gh_path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(_stub_gh())
    os.chmod(gh_path, 0o755)
    env = {
        "GH_TOKEN": "dummy-token",
        "GITHUB_REPOSITORY": "charlesguse/wing-commander",
        "HAS_NEW_WORK": has_new_work,
        "MODE": mode,
        "GH_STUB_ISSUES": issues or "",
        "GH_STUB_FAIL_LIST": "1" if issues is None else "",
        "GH_STUB_COMMENTS": comments or "",
        "GH_STUB_FAIL_COMMENTS": "1" if comments is None else "",
        "PATH": bindir + os.pathsep + os.environ["PATH"],
    }
    rc, out, outputs, _summary = run_step(BASH, script, workdir, env,
                                          runner_temp, path_prepend=bindir)
    for d in (workdir, runner_temp, bindir):
        shutil.rmtree(d, ignore_errors=True)
    return rc, out, outputs


def verify_suite(script, tmproot, reader=None):
    failures = []
    for (name, new_work, mode, issues, comments, want_run, want_modes,
         want_issue) in VERIFY_SCENARIOS:
        tag = f"[{name}]"
        rc, out, o = run_verify_step(script, new_work, mode, issues, comments, tmproot,
                                     reader)
        if rc != 0:
            failures.append(f"{tag} the step exited {rc} -- it must never fail "
                            f"detect:\n{out}")
            continue
        if o.get("run-verification") != want_run:
            failures.append(f"{tag} run-verification={o.get('run-verification')!r}, "
                            f"expected {want_run!r}; outputs {o}")
        if (o.get("failure-issue-modes") or "") != want_modes:
            failures.append(f"{tag} failure-issue-modes={o.get('failure-issue-modes')!r}, "
                            f"expected {want_modes!r}")
        if (o.get("failure-issue") or "") != want_issue:
            failures.append(f"{tag} failure-issue={o.get('failure-issue')!r}, "
                            f"expected {want_issue!r}")
    return failures


def job_conditions():
    """The `if:` strings that consume detect's decision."""
    return {job: str(find_job(WORKFLOW, job).get("if", ""))
            for job in ("e2e-pin", "verify-e2e", "decide-version")}


def static_failures(conds):
    failures = []
    for job in ("e2e-pin", "verify-e2e"):
        if "needs.detect.outputs.run-verification == 'true'" not in conds[job]:
            failures.append(
                f"[{job} runs on run-verification] a no-unreleased-head run with an "
                f"open failure in its mode would never re-verify (#966): if={conds[job]!r}")
    if "needs.detect.outputs.has-new-work == 'true'" not in conds["decide-version"]:
        failures.append(
            "[decide-version still gated on has-new-work] a re-verification of an "
            "already-released head would compute and dispatch a release: "
            f"if={conds['decide-version']!r}")
    return failures


RECHECK_ARM = 'elif [ -n "$recheck" ]; then'
# The pre-bl-5d622748 arm: only this run's own mode re-verifies.
SAME_MODE_ARM = 'elif [ -n "$MODE" ] && [[ " $failure_modes " == *" $MODE "* ]]; then'
COMMENTS_READ = ('{ printf \'%s\' "$issue_json" | jq -c \'{body: (.body // "")}\'; '
                 'printf \'%s\\n\' "$comments"; }')


def _swap(script, old, new, what):
    if script.count(old) != 1:
        sys.exit(f"::error::verify-auto-release-mode: could not locate {what} "
                 "to mutate -- update this harness alongside the step.")
    return script.replace(old, new, 1)


def mut_mode_blind_verification(script):
    """Put back "verify only unreleased work" -- the pre-#966 shape."""
    return _swap(script, RECHECK_ARM, "elif false; then",
                 "the re-verification arm")


def mut_any_failure_verifies(script):
    """Re-verify on any open failure, whatever mode it records -- an
    unrecorded one included, which a quiet day already clears (specs/045
    FR-003)."""
    return _swap(script, RECHECK_ARM, 'elif [ -n "$failure_modes" ]; then',
                 "the re-verification arm")


def mut_own_mode_only(script):
    """bl-5d622748: only this run's own mode re-verifies, so a pre-stage
    failure waits for the turn it happened to land on."""
    return _swap(script, RECHECK_ARM, SAME_MODE_ARM, "the re-verification arm")


RECHECK_PROGRAM = '| (clear_on_pass("none") | keys) - (clear_on_pass($mode) | keys)'


def reader_mutations():
    """(label, mutated reader text) for the shared script's --recheck."""
    with open(OUTSTANDING_REL, encoding="utf-8") as fh:
        text = fh.read()
    out = []
    for label, new in (
            ("bl-5d622748: --recheck names only this turn's own mode",
             '| [keys[] | select(. == $mode)]'),
            ("bl-5d622748: --recheck names every outstanding failure, "
             "unrecorded included", '| keys')):
        out.append((label, None if text.count(RECHECK_PROGRAM) != 1
                    else text.replace(RECHECK_PROGRAM, new)))
    return out


def mut_body_only(script):
    """The known gap: read only the body's mode, so a failure appended as a
    comment in the other mode is invisible."""
    return _swap(script, COMMENTS_READ,
                 '{ printf \'%s\' "$issue_json" | jq -c \'{body: (.body // "")}\'; }',
                 "the body-plus-comments record")


def mut_any_author(script):
    """Read every commenter's text as evidence, not only the bot's."""
    return _swap(script, '.[] | select(.user.login == "github-actions[bot]") | {body}',
                 '.[] | {body}', "the bot-only comment filter")


def main():
    global BASH
    use_utf8_stdout()
    ensure_jq()
    BASH = resolve_bash()
    if not os.path.isfile(WORKFLOW):
        sys.exit(f"::error::run this from the repository root; {WORKFLOW} not found.")

    step = find_step(WORKFLOW, STEP)
    script = str(step["run"])
    if "${{" in script:
        sys.exit(f"::error file={WORKFLOW}::the extracted run: block contains a "
                 f"${{{{ }}}} expression this harness does not resolve.")

    tmproot = tempfile.mkdtemp()
    failures = []
    mutations_run = 0
    try:
        failures = suite(script, tmproot)
        for f in failures:
            print(f"::error::{f}")

        mutated = mut_calendar_days(script)
        mutations_run += 1
        broke = suite(mutated, tmproot)
        if broke:
            print(f"Mutation OK -- calendar-day derivation reinstated: "
                  f"{len(broke)} assertion(s) fail.")
        else:
            print("::error::MUTATION SURVIVED -- calendar days instead of "
                  "the verification count broke nothing in this suite.")
            failures.append("mutation survived: calendar-day derivation")

        mutated = mut_retained_count(script)
        mutations_run += 1
        if suite(mutated, tmproot):
            print("Mutation OK -- counting the retained history instead of "
                  "carrying the previous index forward fails the suite.")
        else:
            print("::error::MUTATION SURVIVED -- a count of the retained "
                  "history broke nothing in this suite.")
            failures.append("mutation survived: retained-history count")

        verify_script = str(find_step(WORKFLOW, VERIFY_STEP)["run"])
        if "${{" in verify_script:
            sys.exit(f"::error file={WORKFLOW}::the extracted run: block contains a "
                     f"${{{{ }}}} expression this harness does not resolve.")
        vf = verify_suite(verify_script, tmproot)
        conds = job_conditions()
        vf += static_failures(conds)
        for f in vf:
            print(f"::error::{f}")
        failures += vf
        for label, mutate in (
                ("re-verification blind to the open failure's mode (#966)",
                 mut_mode_blind_verification),
                ("any open failure re-verifies, whatever its mode",
                 mut_any_failure_verifies),
                ("bl-5d622748: a pre-stage failure re-verifies only on its own "
                 "turn", mut_own_mode_only),
                ("only the issue body's mode is read, never a failure appended "
                 "as a comment (#966 review)", mut_body_only),
                ("any commenter's text is read as evidence, not only the bot's",
                 mut_any_author)):
            mutated = mutate(verify_script)
            mutations_run += 1
            if mutated == verify_script or not verify_suite(mutated, tmproot):
                print(f"::error::MUTATION SURVIVED -- {label}")
                failures.append(f"mutation survived: {label}")
            else:
                print(f"Mutation OK -- {label}.")
        for label, reader in reader_mutations():
            mutations_run += 1
            if reader is None:
                print(f"::error::mutation {label!r} found no --recheck program "
                      f"to change -- update this harness alongside the script.")
                failures.append(f"mutation inapplicable: {label}")
            elif not verify_suite(verify_script, tmproot, reader):
                print(f"::error::MUTATION SURVIVED -- {label}")
                failures.append(f"mutation survived: {label}")
            else:
                print(f"Mutation OK -- {label}.")
        for label, job, old, new in (
                ("e2e-pin back on has-new-work", "e2e-pin",
                 "run-verification", "has-new-work"),
                ("verify-e2e back on has-new-work", "verify-e2e",
                 "run-verification", "has-new-work"),
                ("decide-version no longer gated on has-new-work", "decide-version",
                 "needs.detect.outputs.has-new-work == 'true' && ", "")):
            mutations_run += 1
            mutated_conds = dict(conds)
            mutated_conds[job] = conds[job].replace(old, new)
            if mutated_conds[job] == conds[job] or not static_failures(mutated_conds):
                print(f"::error::MUTATION SURVIVED -- {label}")
                failures.append(f"mutation survived: {label}")
            else:
                print(f"Mutation OK -- {label}.")
    finally:
        import shutil
        shutil.rmtree(tmproot, ignore_errors=True)

    print(f"auto-release mode derivation: the four-run and skipped-day "
          f"schedule checks plus the pause-control checks, "
          f"{len(VERIFY_SCENARIOS)} verification-"
          f"decision scenario(s), {mutations_run} mutation(s) run; "
          f"{len(failures)} failure(s).")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()

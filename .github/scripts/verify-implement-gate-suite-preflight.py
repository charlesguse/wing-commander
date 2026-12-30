#!/usr/bin/env python3
"""implement.yml's gate-suite preflight skips, and says so, in a repository
that has no local gate suite.

WHY THIS EXISTS
---------------
The implement job runs `python3 .github/scripts/run-local-gates.py` ahead of
each agent step (spec 051 FR-009/FR-009a), preceded by a preflight that
degrades a missing prerequisite to a step-summary note. That preflight
checked pyyaml, jq and actionlint, never the suite script itself. In an
adopter repository, which has no run-local-gates.py, every tool was present,
so the suite step ran, python3 failed on the missing file, the cycle-outcome
artifact recorded `gate-suite-outcome: "fail"`, and the agent prompt told the
agent the suite was "red at cycle start" (#935, #936).

The preflight now checks the script first. When it is absent it emits
`script-exists=false`, forces `ready=false`, writes a step-summary note and
exits before the tool checks. The summary step reports
"skipped — no local gate suite in this repository" ahead of its other arms,
and its `paragraph` output, which the agent prompt interpolates, says the
repository has no suite in place of the "already ran once" text. With the
script present, that paragraph reads exactly as the prompt did before.

A suite script that is present but cannot run is the other skip (#989):
the preflight also emits `missing` (the prerequisites it could not find,
space-separated), the summary names them, and the paragraph says the suite
did not run, that the agent must not try to run it either, and that a
gate-run task stays unchecked -- never the "already ran once" text, which
used to send the agent into the same ModuleNotFoundError.

Spec 095 moved the cycle leg's preflight and suite out of the implement
job, which holds the App token, into the credential-free
gate-suite-implement-cycle job (GATE_JOB). The implement job reads that
job's preflight outputs and its verdict (through wing-commander-gate-verdict,
fail-closed) and keeps the summary step. The verdict is read exactly when
the gate job said the suite was ready (it was started), so a suite that
crashed or hung reads red; outputs the gate job never set (it ended before
its preflight) read as a named missing prerequisite -- a skip, never green
and never a red suite the agent would chase. Spec 145 moved the retry leg the
same way: gate-suite-implement-retry (RETRY_GATE_JOB) runs its suite, only
when implement-publish says a retry is due, and implement-retry reads the
verdict -- also when the gate job did not succeed, so a lost verdict reads
red there.

Spec 145 FR-012: a configured suite missing a prerequisite gives a fail
verdict, one escalation carrying the stop marker and no next dispatch; the
next automatic cycle no-ops at the idempotency guard, a manual dispatch
clears the stop, and a repository with no suite still converges on tasks
alone. stop_suite() EXECUTES those steps (the implement job's stop check,
guard and clear, implement-dispatch's decide and dispatch) with a gh stub,
and STOP_MUTATIONS revert each rule.

This harness EXECUTES the shipped preflight, summary and cycle-outcome steps
of both legs (cycle and retry) with wc_shell_harness.run_step, in a working
directory with and without the script. Static checks pin the env, the
job-to-job wiring and the prompt wiring. Each MUTATION reverts one rule and
asserts the suite then fails.

Usage: python3 .github/scripts/verify-implement-gate-suite-preflight.py
Requires: bash, jq, pyyaml.
"""
import copy
import json
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from wc_shell_harness import (ensure_jq, find_job, resolve_bash, run_step,  # noqa: E402
                              use_utf8_stdout)

WORKFLOW = ".github/workflows/implement.yml"
WRAPPER = ".github/workflows/wing-commander-5-implement.yml"
JOB = "implement"
# spec 145: the lifecycle guards run before the agent job and its commits,
# read-back and retry-due decision come after it, each in a job of its own.
PRE_JOB = "implement-pre"
PUBLISH_JOB = "implement-publish"
GATE_JOB = "gate-suite-implement-cycle"
NEEDS = "needs.{0}.outputs.".format(GATE_JOB)
RETRY_GATE_JOB = "gate-suite-implement-retry"
RETRY_NEEDS = "needs.{0}.".format(RETRY_GATE_JOB)
RETRY_JOB = "implement-retry"
FINISH_JOB = "implement-finish"
SCRIPT = ".github/scripts/run-local-gates.py"
PREPARE = ".github/actions/wing-commander-gate-suite-prepare/action.yml"
LEGS = ("cycle", "retry")
# Built by concatenation: a literal two-brace opener in this file's text is
# the shape the workflow linters read as an Actions expression.
OPEN = "$" + "{{ "
CLOSE = " }}"
AGENT_STEP = {"cycle": "Implement and converge (cycle)",
              "retry": "Implement and converge (retry at escalation model)"}
NO_SUITE = "skipped — no local gate suite in this repository"
# The reasons contained-gate-suite.sh writes for a suite stopped at its
# budget (Gate 155 drives the script itself).
TIMEOUT_REASON = {"cycle": "gate suite did not finish within its time budget (1500s); stopped",
                  "retry": "retry-leg suite exceeded its 25-minute budget (timeout); stopped"}

BASH = None
failures = []


def check(name, cond, detail=""):
    if cond:
        print("[ok] {0}".format(name))
    else:
        failures.append(name)
        print("::error::verify-implement-gate-suite-preflight: {0} -- {1}".format(name, detail))


POST_GATE_JOB = "gate-suite-implement-post"
PIPED = "steps.pipeline-checkout.outcome == 'success' && steps.prepare.outputs."
MISSING_HEAD = "steps.pipeline-ref.outcome == 'failure' && "
# A prepare step that refuses its inputs (continue-on-error) writes no
# missing list; this arm names it, so the job never reports ready=false with
# an empty missing (review round 1 of spec 133).
PREPARE_FAILED = ("steps.prepare.outcome == 'failure' && 'the gate-suite prepare step "
                  "(it refused its inputs, e.g. an invalid spec-dir; see its log)'")
MISSING_TAIL = "steps.prepare.outputs.missing || " + PREPARE_FAILED + " || ''"


def gate_outputs_ok(outs):
    """A gate job's outputs: script-exists straight from the preflight,
    ready only with the pipeline checked out, and missing naming the
    pipeline-ref, pipeline-checkout, the preflight's own list and then a
    refused prepare step, in that order."""
    missing = str(outs.get("missing", ""))
    return (outs.get("script-exists") == OPEN + "steps.prepare.outputs.script-exists" + CLOSE
            and str(outs.get("ready", "")).startswith(OPEN + PIPED + "ready || 'false'")
            and missing.startswith(OPEN + MISSING_HEAD + "'")
            and "steps.pipeline-checkout.outcome == 'failure' && '" in missing
            and missing.endswith(" || " + MISSING_TAIL + CLOSE))


RETRY_TOLERATED = ("Resolve pipeline ref", "Checkout pipeline repository (shared composite actions)",
                   "Install actionlint for the gate suite", "Prepare the gate suite (retry)")
PREPARED_REF = OPEN + "steps.prepare.outputs.ref" + CLOSE


def retry_gate_problems(job):
    """spec 145 T009: why gate-suite-implement-retry does not run the head's
    own suite in a separate worktree with the writer from the trusted
    checkout, as the cycle leg does ([] when it does)."""
    problems = []
    steps = [s for s in job.get("steps") or [] if isinstance(s, dict)]
    first = steps[0] if steps else {}
    with_ = first.get("with") or {}
    if not (str(first.get("uses", "")).startswith("actions/checkout@")
            and "ref" not in with_ and "repository" not in with_
            and with_.get("persist-credentials") is False and with_.get("fetch-depth") == 0):
        problems.append("the first step is not the trusted-commit checkout (no ref, full "
                        "history, no credential kept)")
    preps = [s for s in steps if "wing-commander-gate-suite-prepare" in str(s.get("uses", ""))]
    if not (len(preps) == 1 and preps[0].get("id") == "prepare"
            and (preps[0].get("with") or {}).get("leg") == "retry"):
        problems.append("it does not prepare once through the shared composite with leg: retry")
    if any("script-exists=" in str(s.get("run", "")) or "refusing to guess" in str(s.get("run", ""))
           for s in steps):
        problems.append("it carries an inline copy of the prepare composite's shell")
    by_name = {s.get("name"): s for s in steps}
    for name in RETRY_TOLERATED:
        if (by_name.get(name) or {}).get("continue-on-error") is not True:
            problems.append("its {0!r} is not tolerated, so a failure there skips the "
                            "preflight".format(name))
    inst = by_name.get("Install actionlint for the gate suite") or {}
    if "hashFiles('.github/scripts/run-local-gates.py') != ''" not in str(inst.get("if", "")):
        problems.append("it installs actionlint where there is no suite to run (#935)")
    suites = [s for s in steps if "wing-commander-contained-gate-suite" in str(s.get("uses", ""))]
    head = (suites[0].get("with") or {}).get("head-ref") if len(suites) == 1 else None
    if head != PREPARED_REF:
        problems.append("its suite does not gate the prepared spec branch (head-ref {0!r}), "
                        "so the head is not checked out in a worktree of its own".format(head))
    return problems


def budget_fits(step_min, budget):
    """The composite's suite budget leaves its step timeout room for
    timeout's 60-second kill grace plus the checkout and upload around it."""
    return str(budget).isdigit() and 0 < int(budget) and int(budget) + 3 <= step_min


def job_fits(job_min, step_min):
    """A fixed job timeout (an int, never an expression) above the step's."""
    return (isinstance(job_min, int) and not isinstance(job_min, bool)
            and isinstance(step_min, int) and job_min > step_min)


TIER_DUE = ("(needs.implement-pre.outputs.model != inputs.escalation-model || "
            "steps.outcome.outputs.built-nothing == 'true')")


def due_only(cond):
    """The retry-due step's if: is a pure conjunction carrying the retry
    own ok/escalation-model conditions, so no || can let the suite
    run on a converged cycle. The one || allowed is the tier condition's own
    parenthesised pair: a cycle that built nothing is retried on any tier."""
    rest = cond.replace(TIER_DUE, "TIER_DUE", 1)
    return ("||" not in rest and "TIER_DUE" in rest
            and "steps.outcome.outputs.ok == 'false'" in rest)


def expected_paragraph(leg, summary):
    """The prompt's gate-suite paragraph as both prompts carried it before
    #936, with the summary output interpolated. A present script must
    still produce exactly this text."""
    return ("The local gate suite (`python .github/scripts/run-local-gates.py`)\n"
            "already ran once, deterministically, before this agent step\n"
            "started, so its state at {0} start is known without spending a\n"
            "turn on it: {1}.\n"
            "That is a starting point only. Do not run the full suite yourself:\n"
            "run only the gates for the files you changed, by name\n"
            "(`python .github/scripts/run-local-gates.py <name>`). The full\n"
            "suite runs after this agent step and decides convergence.").format(leg, summary)


def stub_bin(root, tools, name="bin", code=0):
    """A bin dir `name` holding a stub for each name in `tools` that exits `code`."""
    d = os.path.join(root, name)
    os.makedirs(d, exist_ok=True)
    for t in tools:
        p = os.path.join(d, t)
        with open(p, "w", newline="\n") as fh:
            fh.write("#!/bin/sh\nexit {0}\n".format(code))
        os.chmod(p, 0o755)
    return d


def missing_paragraph_ok(para, missing):
    """The missing-prerequisite paragraph names the gap, says the suite did
    not run, forbids the agent's own attempt and keeps gate-run tasks
    unchecked -- and never claims the suite already ran."""
    flat = " ".join(para.split())
    return (missing in flat and "did not run before this agent step" in flat
            and "Do not try to run it yourself" in flat
            and "gate-suite run unchecked" in flat
            and "already ran once" not in flat and "red at" not in flat)


def run_preflight(script, with_suite, missing_actionlint=False, missing_pyyaml=False):
    """-> (rc, output, outputs, summary)."""
    root = tempfile.mkdtemp(prefix="wc-gate-suite-preflight-")
    try:
        work = os.path.join(root, "work")
        os.makedirs(os.path.join(work, ".github", "scripts"))
        if with_suite:
            with open(os.path.join(work, SCRIPT), "w") as fh:
                fh.write("print('gate suite')\n")
        runner_temp = os.path.join(root, "runner-temp")
        os.makedirs(runner_temp)
        if missing_actionlint:
            # Only python3 and jq on PATH: the step's own tests are bash
            # builtins, so actionlint is missing whatever the host has.
            bindir = os.path.join(root, "only")
            os.makedirs(bindir)
            os.symlink(sys.executable, os.path.join(bindir, "python3"))
            os.symlink(shutil.which("jq"), os.path.join(bindir, "jq"))
            return run_step(BASH, script, work, {"PATH": bindir}, runner_temp,
                            path_prepend=bindir)
        if missing_pyyaml:
            # python3 is a stub whose every import fails, as on an image
            # without pyyaml; jq and actionlint are present.
            bindir = stub_bin(root, ["python3"], name="only", code=1)
            os.symlink(shutil.which("jq"), os.path.join(bindir, "jq"))
            path = bindir + os.pathsep + stub_bin(root, ["actionlint"])
            return run_step(BASH, script, work, {"PATH": path}, runner_temp,
                            path_prepend=path)
        bindir = stub_bin(root, ["actionlint"])
        env = {"PATH": bindir + os.pathsep + os.environ["PATH"]}
        return run_step(BASH, script, work, env, runner_temp)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def run_plain(script, env):
    root = tempfile.mkdtemp(prefix="wc-gate-suite-summary-")
    try:
        runner_temp = os.path.join(root, "runner-temp")
        os.makedirs(runner_temp)
        script = script.replace(OPEN + "runner.temp" + CLOSE, "$RUNNER_TEMP")
        rc, out, outputs, summary = run_step(BASH, script, root, env, runner_temp)
        files = {}
        for name in os.listdir(runner_temp):
            with open(os.path.join(runner_temp, name), encoding="utf-8") as fh:
                files[name] = fh.read()
        return rc, out, outputs, summary, files
    finally:
        shutil.rmtree(root, ignore_errors=True)


def suite(leg, steps, quiet=False):
    """Every behavioural scenario for one leg; -> list of failed names."""
    failed = []

    def ck(name, cond, detail=""):
        name = "({0}) {1}".format(leg, name)
        if not cond:
            failed.append(name)
        if not quiet:
            check(name, cond, detail)

    pre, summ, record = steps["preflight"], steps["summary"], steps["record"]

    rc, out, o, summary = run_preflight(pre, with_suite=False)
    ck("no suite script: the preflight exits 0 with script-exists=false and ready=false",
       rc == 0 and o.get("script-exists") == "false" and o.get("ready") == "false",
       "rc={0} outputs={1}\n{2}".format(rc, o, out))
    ck("no suite script: the step summary says there is no local gate suite, not a missing tool",
       "no local gate suite in this repository" in summary
       and "missing prerequisites" not in summary, repr(summary))
    ck("no suite script: ready is written once, so the tool checks never ran",
       list(o).count("ready") == 1 and summary.count("\n") == 1, repr(summary))

    rc, out, o, summary = run_preflight(pre, with_suite=True)
    ck("suite script present, tools present: script-exists=true and ready=true, no note",
       rc == 0 and o.get("script-exists") == "true" and o.get("ready") == "true"
       and summary == "", "rc={0} outputs={1} summary={2!r}\n{3}".format(rc, o, summary, out))

    if os.name == "posix":
        rc, out, o, summary = run_preflight(pre, with_suite=True, missing_actionlint=True)
        ck("suite script present, actionlint missing: script-exists=true, ready=false, the tool note",
           rc == 0 and o.get("script-exists") == "true" and o.get("ready") == "false"
           and "missing prerequisites" in summary and "actionlint" in summary,
           "rc={0} outputs={1} summary={2!r}\n{3}".format(rc, o, summary, out))
        ck("suite script present, actionlint missing: the missing output names exactly actionlint",
           o.get("missing") == "actionlint", "outputs={0}".format(o))

        rc, out, o, summary = run_preflight(pre, with_suite=True, missing_pyyaml=True)
        ck("suite script present, pyyaml missing: ready=false and the missing output names exactly pyyaml",
           rc == 0 and o.get("ready") == "false" and o.get("missing") == "pyyaml"
           and "pyyaml" in summary,
           "rc={0} outputs={1} summary={2!r}\n{3}".format(rc, o, summary, out))

    def summarize(script_exists, ready, outcome="", first=""):
        return run_plain(summ, {"SCRIPT_EXISTS": script_exists, "READY": ready,
                                "OUTCOME": outcome, "FIRST_FAILURE": first})

    rc, out, o, _s, _f = summarize("false", "false")
    ck("no suite script: summary reports the skip ahead of the missing-tool arm",
       rc == 0 and o.get("summary") == NO_SUITE, "rc={0} outputs={1}\n{2}".format(rc, o, out))
    para = o.get("paragraph", "")
    ck("no suite script: the prompt paragraph says there is no local gate suite",
       "has no local gate suite" in para and "does not apply" in para
       and "already ran once" not in para and "red at" not in para, repr(para))

    rc, out, o, _s, _f = summarize("true", "true", "pass")
    ck("suite passed: summary is pass and the paragraph reads exactly as before",
       rc == 0 and o.get("summary") == "pass"
       and o.get("paragraph") == expected_paragraph(leg, "pass"),
       "outputs={0}\n{1}".format(o, out))

    first = "FAIL gate-7 (the fixture's first failure)"
    rc, out, o, _s, _f = summarize("true", "true", "fail", first)
    red = "red at {0} start — first failure: {1}".format(leg, first)
    ck("suite red: summary names the first failure and the paragraph reads exactly as before",
       o.get("summary") == red and o.get("paragraph") == expected_paragraph(leg, red),
       "outputs={0}\n{1}".format(o, out))

    rc, out, o, _s, _f = summarize("true", "true", "fail", "")
    ck("suite red with no failure line (a timed-out step): the summary says none was "
       "recorded, never a blank after 'first failure:'",
       o.get("summary", "").startswith("red at {0} start — first failure: none recorded".format(leg)),
       "outputs={0}\n{1}".format(o, out))

    def summarize_missing(missing):
        return run_plain(summ, {"SCRIPT_EXISTS": "true", "READY": "false",
                                "MISSING": missing, "OUTCOME": "", "FIRST_FAILURE": ""})

    rc, out, o, _s, _f = summarize_missing("pyyaml")
    ck("missing tool: summary names the missing prerequisite",
       rc == 0 and o.get("summary") == "skipped — missing prerequisite(s): pyyaml",
       "rc={0} outputs={1}\n{2}".format(rc, o, out))
    para = o.get("paragraph", "")
    ck("missing tool: the prompt paragraph names it, says the suite did not run and "
       "tells the agent not to run it or check a gate-run task",
       missing_paragraph_ok(para, "pyyaml"), repr(para))

    rc, out, o, _s, _f = summarize_missing("")
    ck("missing tool, no list recorded: summary and paragraph say 'unrecorded', never a blank",
       o.get("summary") == "skipped — missing prerequisite(s): unrecorded"
       and missing_paragraph_ok(o.get("paragraph", ""), "prerequisite(s) unrecorded are missing"),
       "outputs={0}".format(o))

    rc, out, o, _s, files = run_plain(record, {"CONVERGED": "false", "HANDOFF": "",
                                               "GATE_OUTCOME": "", "FIRST_FAILURE": ""})
    blob = files.get("wing-commander-cycle-outcome-{0}.json".format(leg), "")
    try:
        got = json.loads(blob)
    except ValueError:
        got = {}
    ck("no suite script: the cycle-outcome artifact records skipped, never fail",
       got.get("gate-suite-outcome") == "skipped" and got.get("gate-suite-first-failure") is None,
       "rc={0} artifact={1!r}\n{2}".format(rc, blob, out))

    # spec 145 FR-008/T017: a suite stopped at its budget is a fail verdict
    # whose reason names the timeout; the watchdog record keeps both, never
    # folding it into skipped.
    stopped = TIMEOUT_REASON[leg]
    rc, out, o, _s, files = run_plain(record, {"CONVERGED": "false", "HANDOFF": "",
                                               "GATE_OUTCOME": "fail", "FIRST_FAILURE": stopped})
    blob = files.get("wing-commander-cycle-outcome-{0}.json".format(leg), "")
    try:
        got = json.loads(blob)
    except ValueError:
        got = {}
    ck("a timed-out suite: the cycle-outcome artifact records fail with the timeout reason, "
       "never skipped",
       got.get("gate-suite-outcome") == "fail" and got.get("gate-suite-first-failure") == stopped,
       "rc={0} artifact={1!r}\n{2}".format(rc, blob, out))
    return failed


# spec 145 FR-012 (data-model.md "Stop marker"): a configured suite missing a
# prerequisite escalates once and stops; the next automatic cycle no-ops; a
# manual dispatch clears the stop; a repository with no suite is unchanged.
# The steps run for real, with a gh stub that logs its calls and answers
# `gh api ... --jq F` by running jq F over STUB_COMMENTS.
STOP_MARKER = "<!-- wing-commander:gate-suite-prerequisite-stop -->"
CLEAR_MARKER = "<!-- wing-commander:gate-suite-prerequisite-stop-cleared -->"
DISPATCH_JOB = "implement-dispatch"
GH_STUB = """#!/bin/sh
printf '%s\\n' "$*" >> "$GH_LOG"
if [ "$1" = api ]; then
  while [ $# -gt 0 ]; do
    if [ "$1" = --jq ]; then shift; exec jq -r "$1" "$STUB_COMMENTS"; fi
    shift
  done
fi
exit 0
"""
DECIDE_ENV = {
    "TASKS_CONVERGED": "true", "HANDOFF": "false", "ROUTED": "false", "ITERATION": "2",
    "MAX": "5", "HEAD_SHA": "a" * 40, "POST_RESULT": "success", "SCRIPT_EXISTS": "true",
    "READY": "true", "MISSING": "", "VERDICT_OUTCOME": "", "VERDICT_REASON": "",
    "FIRST_FAILURE": "", "CYCLE_RESULT": "success", "CYCLE_SCRIPT_EXISTS": "true",
    "CYCLE_READY": "true", "CYCLE_MISSING": "",
}
DISPATCH_ENV = {
    "APP_TOKEN": "app", "DISPATCH_TOKEN": "gh", "SPEC_DIR": "specs/001-x", "ISSUE": "7",
    "ITERATION": "2", "MAX": "5", "CONVERGED": "false", "PREREQ_STOP": "",
    "PREREQ_MISSING": "", "TRUNCATED": "false", "TRUNCATED_COUNT": "", "HANDOFF": "false",
    "ROUTED": "false", "REASON": "", "STALL_COMMENT": "", "CYCLE_OUTCOME": "",
    "BUILDABLE_RETRY": "", "BUILDABLE_CYCLE": "", "TIER": "m", "REMAINING": "",
    "SELF_WORKFLOW": "implement.yml", "NEXT_WORKFLOW": "finalize.yml", "COST_LINE": "",
    "GITHUB_SERVER_URL": "https://example.invalid", "GITHUB_REPOSITORY": "o/r",
    "GITHUB_RUN_ID": "1",
}


def run_with_gh(script, env, comments=(), suite_file=True):
    """Run one step with the gh stub; -> (rc, output, outputs, summary, gh calls)."""
    root = tempfile.mkdtemp(prefix="wc-prereq-stop-")
    try:
        work = os.path.join(root, "work")
        os.makedirs(os.path.join(work, ".github", "scripts"))
        if suite_file:
            open(os.path.join(work, SCRIPT), "w").close()
        runner_temp = os.path.join(root, "runner-temp")
        os.makedirs(runner_temp)
        bindir = os.path.join(root, "bin")
        os.makedirs(bindir)
        with open(os.path.join(bindir, "gh"), "w", newline="\n") as fh:
            fh.write(GH_STUB)
        os.chmod(os.path.join(bindir, "gh"), 0o755)
        log = os.path.join(root, "gh.log")
        data = os.path.join(root, "comments.json")
        with open(data, "w", encoding="utf-8") as fh:
            json.dump([{"user": {"type": t}, "body": b} for t, b in comments], fh)
        full = dict(env)
        full.update({"GH_LOG": log, "STUB_COMMENTS": data, "GH_TOKEN": "t", "GH_REPO": "o/r",
                     "ISSUE_NUMBER": "7", "PATH": bindir + os.pathsep + os.environ["PATH"]})
        rc, out, outputs, summary = run_step(BASH, script, work, full, runner_temp)
        calls = open(log, encoding="utf-8").read() if os.path.exists(log) else ""
        return rc, out, outputs, summary, calls
    finally:
        shutil.rmtree(root, ignore_errors=True)


def stop_suite(steps, quiet=False):
    """Every FR-012 scenario; -> list of failed names."""
    failed = []

    def ck(name, cond, detail=""):
        name = "(stop) " + name
        if not cond:
            failed.append(name)
        if not quiet:
            check(name, cond, detail)

    def decide(**over):
        suite_file = over.pop("_suite", True)
        env = dict(DECIDE_ENV)
        env.update(over)
        return run_with_gh(steps["decide"], env, suite_file=suite_file)

    def dispatch(**over):
        env = dict(DISPATCH_ENV)
        env.update(over)
        return run_with_gh(steps["dispatch"], env)

    # Configured suite, a prerequisite missing: fail verdict, one escalation, no dispatch.
    rc, out, o, _s, _c = decide(READY="false", MISSING="pyyaml")
    ck("configured suite missing pyyaml: the verdict is fail and the loop is told to stop",
       rc == 0 and o.get("suite-outcome") == "fail" and o.get("prereq-stop") == "true"
       and o.get("prereq-missing") == "pyyaml" and o.get("converged") == "false",
       "rc={0} outputs={1}\n{2}".format(rc, o, out))
    rc, out, o, _s, calls = dispatch(PREREQ_STOP="true", PREREQ_MISSING="pyyaml")
    ck("configured suite missing pyyaml: one escalation carrying the stop marker, naming it, "
       "and no cycle dispatched",
       rc == 0 and calls.count("issue comment") == 1 and STOP_MARKER in calls
       and "gate-suite prerequisite missing: pyyaml" in calls and "workflow run" not in calls,
       "rc={0} calls={1!r}\n{2}".format(rc, calls, out))
    rc, out, o, _s, _c = decide(TASKS_CONVERGED="false", POST_RESULT="skipped",
                                SCRIPT_EXISTS="", READY="", CYCLE_READY="false",
                                CYCLE_MISSING="pyyaml")
    ck("cycle-start suite missing pyyaml, gate-run tasks left unchecked: the loop is told to stop",
       rc == 0 and o.get("prereq-stop") == "true" and o.get("prereq-missing") == "pyyaml",
       "rc={0} outputs={1}\n{2}".format(rc, o, out))

    # The next automatic cycle no-ops while the stop stands.
    stop = [("Bot", "older"), ("Bot", STOP_MARKER + "\nstopped"), ("User", CLEAR_MARKER)]
    rc, out, o, _s, _c = run_with_gh(steps["check"], {"ACTOR": "github-actions[bot]"}, stop)
    ck("second cycle, dispatched by a bot: the stop stands (a person quoting the clear marker "
       "does not clear it)",
       rc == 0 and o.get("standing") == "true" and o.get("clear") == "false",
       "rc={0} outputs={1}\n{2}".format(rc, o, out))
    guard_env = {"STAGE": "implement", "RECORDED": "2", "ITERATION": "3"}
    rc, out, o, summary, _c = run_with_gh(steps["guard"], dict(guard_env, STOP_STANDING="true"))
    ck("second cycle, dispatched by a bot: the idempotency guard no-ops it",
       rc == 0 and o.get("skip") == "true" and "prerequisite stop stands" in summary,
       "rc={0} outputs={1} summary={2!r}".format(rc, o, summary))

    # A manual dispatch clears the stop.
    rc, out, o, _s, _c = run_with_gh(steps["check"], {"ACTOR": "a-maintainer"}, stop)
    ck("manual dispatch: the stop is cleared, not standing",
       rc == 0 and o.get("standing") == "false" and o.get("clear") == "true",
       "rc={0} outputs={1}\n{2}".format(rc, o, out))
    rc, out, o, _s, _c = run_with_gh(steps["guard"], dict(guard_env, STOP_STANDING="false"))
    ck("manual dispatch: the idempotency guard admits the cycle",
       rc == 0 and o.get("skip") == "false", "rc={0} outputs={1}".format(rc, o))
    rc, out, o, _s, calls = run_with_gh(steps["clear"], {"ISSUE": "7", "ACTOR": "a-maintainer"})
    ck("manual dispatch: the clear marker is posted",
       rc == 0 and CLEAR_MARKER in calls and "issue comment" in calls,
       "rc={0} calls={1!r}".format(rc, calls))
    cleared = stop + [("Bot", CLEAR_MARKER + "\ncleared")]
    rc, out, o, _s, _c = run_with_gh(steps["check"], {"ACTOR": "github-actions[bot]"}, cleared)
    ck("after the clear, an automatic dispatch runs again",
       rc == 0 and o.get("standing") == "false" and o.get("clear") == "false",
       "rc={0} outputs={1}\n{2}".format(rc, o, out))

    # A repository with no suite is unchanged: converges on tasks alone.
    rc, out, o, _s, _c = decide(SCRIPT_EXISTS="false", READY="false", CYCLE_SCRIPT_EXISTS="false",
                                CYCLE_READY="false", _suite=False)
    ck("no suite in the repository: tasks alone converge, never a prerequisite stop",
       rc == 0 and o.get("converged") == "true" and "prereq-stop" not in o,
       "rc={0} outputs={1}\n{2}".format(rc, o, out))
    rc, out, o, _s, calls = dispatch(CONVERGED="true")
    ck("no suite in the repository: finalize is dispatched as before, no stop marker",
       rc == 0 and "workflow run finalize.yml" in calls and STOP_MARKER not in calls,
       "rc={0} calls={1!r}".format(rc, calls))
    return failed


STOP_MUTATIONS = (
    ("dispatch", "the stop branch removed: a missing prerequisite re-dispatches",
     'elif [ "$PREREQ_STOP" = "true" ] && [ "$ITERATION" -lt "$MAX" ]; then',
     'elif false; then'),
    ("decide", "decide never sets prereq-stop",
     'echo "prereq-stop=true" >> "$GITHUB_OUTPUT"', ':'),
    ("decide", "the missing prerequisite reads as no verdict, not fail",
     'outcome=fail; detail="gate-suite prerequisite missing:',
     'outcome=none; detail="gate-suite prerequisite missing:'),
    ("check", "a person's comment counts as the stop's clear",
     'select(.user.type == "Bot")', 'select(true)'),
    ("check", "a bot dispatch clears the stop",
     "*'[bot]') standing=true ;;", "*'[nobody]') standing=true ;;"),
    ("guard", "the guard ignores a standing stop",
     'if [ "$STOP_STANDING" = "true" ]; then', 'if false; then'),
    ("clear", "the clear posts no marker",
     '"<!-- wing-commander:gate-suite-prerequisite-stop-cleared -->"', '""'),
)


def stop_steps():
    impl = {(s or {}).get("id"): s for s in find_job(WORKFLOW, PRE_JOB).get("steps") or []}
    disp = find_job(WORKFLOW, DISPATCH_JOB).get("steps") or []
    disp_by_id = {(s or {}).get("id"): s for s in disp}
    clear = next((s for s in find_job(WORKFLOW, PRE_JOB).get("steps") or []
                  if (s or {}).get("name") == "Clear the gate-suite prerequisite stop "
                  "(manual dispatch)"), None)
    found = {"check": impl.get("prereq-stop"), "guard": impl.get("guard"), "clear": clear,
             "decide": disp_by_id.get("decide"), "dispatch": disp_by_id.get("dispatch-next")}
    for key, st in found.items():
        if not st or "run" not in st:
            sys.exit("::error file={0}::no {1!r} step for the prerequisite stop. If it was "
                     "renamed, update the workflow and this harness together.".format(
                         WORKFLOW, key))
    return {k: str(v["run"]) for k, v in found.items()}


MUTATIONS = (
    ("preflight", "the preflight's suite-script check removed",
     "if [ ! -f .github/scripts/run-local-gates.py ]; then", "if false; then"),
    ("preflight", "the preflight falls through to the tool checks",
     "skipping it for this {leg}.\" >> \"$GITHUB_STEP_SUMMARY\"\n  exit 0\n",
     "skipping it for this {leg}.\" >> \"$GITHUB_STEP_SUMMARY\"\n"),
    ("summary", "the summary's no-suite arm removed",
     'if [ "$SCRIPT_EXISTS" = "false" ]; then\n  summary=', 'if false; then\n  summary='),
    ("summary", "the prompt paragraph left unconditional",
     'if [ "$SCRIPT_EXISTS" = "false" ]; then\n  paragraph=', 'if false; then\n  paragraph='),
    ("summary", "the missing-prerequisite paragraph arm removed (#989)",
     'elif [ "$READY" != "true" ]; then\n  paragraph=', 'elif false; then\n  paragraph='),
    ("summary", "the summary stops naming the missing prerequisite",
     'missing prerequisite(s): ${{MISSING:-unrecorded}}"\nelif', 'missing prerequisite(s): unrecorded"\nelif'),
    ("summary", "a red suite with no failure line leaves the summary blank",
     '${{FIRST_FAILURE:-none recorded (the suite step ended without a result; it may have timed out)}}',
     '$FIRST_FAILURE'),
    ("record", "a fail verdict (a timed-out suite) is recorded as skipped (#1368)",
     "pass|fail) : ;;", "pass) : ;;"),
    ("preflight", "the preflight stops emitting its missing output",
     'echo "missing=${{missing# }}" >> "$GITHUB_OUTPUT"\n', ''),
)


def load_prepare(leg="cycle"):
    """The shared prepare composite's steps by id (every implement gate job
    calls it; spec 133 FR-011), its run text with the leg placeholder
    filled in."""
    import yaml
    with open(PREPARE, encoding="utf-8") as fh:
        doc = yaml.safe_load(fh)
    steps = {}
    for s in (doc.get("runs") or {}).get("steps") or []:
        s = dict(s)
        if "run" in s:
            s["run"] = s["run"].replace("$LEG", leg)
        steps[s.get("id")] = s
    return steps


def main():
    global BASH
    use_utf8_stdout()
    BASH = resolve_bash()
    ensure_jq()
    job = find_job(WORKFLOW, JOB)
    gate_job = find_job(WORKFLOW, GATE_JOB)
    steps = job.get("steps") or []
    by_name = {(s or {}).get("name"): s for s in steps}
    gate_by_name = {(s or {}).get("name"): s for s in gate_job.get("steps") or []}
    prepare_by_id = load_prepare()
    by_id = {(s or {}).get("id"): s for s in steps}
    texts = {}
    # The spec branch the gate job checks out, from spec-dir (spec 114): a
    # project segment named `specs` is refused, never read as the root
    # branch of another lifecycle.
    head = prepare_by_id.get("head", {})
    for spec_dir, want in (("specs/001-x", "spec/001-x"),
                           ("ideas/alpha/specs/001-x", "spec/ideas/alpha/001-x"),
                           ("specs/specs/001-x", None),
                           ("a/specs/b/specs/001-x", None)):
        rc, out, outputs, _, _ = run_plain(head.get("run", "exit 1"),
                                           {"SPEC_DIR_INPUT": spec_dir, "SPEC_PREFIX": "spec/"})
        got = outputs.get("ref") if rc == 0 else None
        check("(cycle) spec-dir {0!r} gates branch {1!r}".format(spec_dir, want),
              got == want, "rc={0} ref={1!r} {2}".format(rc, got, out))
    # #1071: this repository's local-path wrapper must pass pipeline-ref, or
    # the credential-free gate job (no id-token, empty job_workflow_sha)
    # never checks out the pipeline and the cycle-start suite never runs.
    wrapper_call = find_job(WRAPPER, "implement")
    check("(cycle) {0} passes pipeline-ref so {1} can check out the pipeline".format(
              WRAPPER, GATE_JOB),
          (wrapper_call.get("with") or {}).get("pipeline-ref") == OPEN + "github.sha" + CLOSE,
          "with.pipeline-ref={0!r}".format((wrapper_call.get("with") or {}).get("pipeline-ref")))
    # spec 095: the job-to-job wiring of the contained cycle leg.
    check("(cycle) the implement job waits for {0}".format(GATE_JOB),
          GATE_JOB in (job.get("needs") or []), "needs={0}".format(job.get("needs")))
    check("(cycle) the preflight no longer runs in the implement job, beside the App token",
          "Preflight: gate-suite prerequisites (cycle)" not in by_name, "")
    # spec 133 FR-011: the branch-resolve and preflight shell has one home.
    prep_uses = [s for s in gate_job.get("steps") or []
                 if "wing-commander-gate-suite-prepare" in str((s or {}).get("uses", ""))]
    check("(cycle) {0} prepares through the shared composite, with no inline copy of its shell".format(
              GATE_JOB),
          len(prep_uses) == 1 and prep_uses[0].get("id") == "prepare"
          and not any("script-exists=" in str((s or {}).get("run", ""))
                      or "refusing to guess" in str((s or {}).get("run", ""))
                      for s in gate_job.get("steps") or []),
          "steps={0}".format([(s or {}).get("name") for s in gate_job.get("steps") or []]))
    # The cycle job and the post-agent job export the same output shape
    # (implement.yml: "Same shape as gate-suite-implement-cycle's outputs").
    retry_gate_job = find_job(WORKFLOW, RETRY_GATE_JOB)
    for gj_name, gj in ((GATE_JOB, gate_job), (RETRY_GATE_JOB, retry_gate_job),
                        (POST_GATE_JOB, find_job(WORKFLOW, POST_GATE_JOB))):
        outs = gj.get("outputs") or {}
        check("(cycle) {0} exports the preflight's script-exists, and ready/missing only "
              "with the pipeline checked out, a refused prepare named".format(gj_name),
              gate_outputs_ok(outs), "outputs={0}".format(outs))
        prep = {(s or {}).get("id"): s for s in gj.get("steps") or []}.get("prepare") or {}
        check("(cycle) {0}'s prepare step is tolerated, so its missing output names it".format(
                  gj_name),
              prep.get("continue-on-error") is True, "step={0}".format(prep))
    # The predicate's own self-test: each shape a past fix removed is refused.
    good = {"script-exists": OPEN + "steps.prepare.outputs.script-exists" + CLOSE,
            "ready": OPEN + PIPED + "ready || 'false'" + CLOSE,
            "missing": OPEN + MISSING_HEAD + "'x' || steps.pipeline-checkout.outcome == 'failure'"
            " && 'y' || " + MISSING_TAIL + CLOSE}
    check("(gate) the gate-job output predicate accepts the pinned shape", gate_outputs_ok(good), "")
    for name, key, old, new in (
            ("a refused prepare step leaves missing empty (round-1 review)", "missing",
             MISSING_TAIL, "steps.prepare.outputs.missing"),
            ("the prepare step's own missing list dropped", "missing",
             MISSING_TAIL, PREPARE_FAILED + " || ''"),
            ("the refused-prepare arm ahead of the prepare's own list", "missing",
             MISSING_TAIL, PREPARE_FAILED + " || steps.prepare.outputs.missing || ''"),
            ("the pipeline-checkout arm dropped", "missing",
             " || steps.pipeline-checkout.outcome == 'failure' && 'y'", ""),
            ("ready no longer gated on the pipeline checkout", "ready",
             PIPED + "ready || 'false'", "steps.prepare.outputs.ready || 'false'")):
        bad = dict(good)
        bad[key] = bad[key].replace(old, new)
        check("(gate) mutation caught: {0}".format(name),
              bad[key] != good[key] and not gate_outputs_ok(bad), "")
    contained = [s for s in gate_job.get("steps") or []
                 if "wing-commander-contained-gate-suite" in str((s or {}).get("uses", ""))]
    check("(cycle) {0} runs the suite through the contained composite, only when ready".format(
              GATE_JOB),
          len(contained) == 1
          and str(contained[0].get("if", "")) == ("steps.prepare.outputs.ready == 'true'"
                                                 " && steps.pipeline-checkout.outcome == 'success'")
          and (contained[0].get("with") or {}).get("site") == "implement-cycle",
          "steps={0}".format(contained))
    # A gate job that cannot resolve the pipeline or install actionlint must
    # still reach its preflight, so the implement job reads "not ready" (an
    # honest skip), never a missing verdict (red at cycle start).
    for name in ("Resolve pipeline ref", "Checkout pipeline repository (shared composite actions)",
                 "Install actionlint for the gate suite", "Prepare the gate suite (cycle)"):
        st = gate_by_name.get(name) or {}
        check("(cycle) {0}'s {1!r} is tolerated, so its preflight still runs".format(
                  GATE_JOB, name),
              st.get("continue-on-error") is True, "step={0}".format(st))
    inst = gate_by_name.get("Install actionlint for the gate suite") or {}
    check("(cycle) the gate job installs actionlint only where there is a suite to run (#935)",
          "hashFiles('.github/scripts/run-local-gates.py') != ''" in str(inst.get("if", "")),
          "if={0}".format(inst.get("if")))
    # The step timeouts and the suite budget -- see "Run the cycle-start
    # gate suite (credential-free)" in implement.yml.
    budget = str((contained[0].get("with") or {}).get("suite-timeout-minutes", "")) if contained else ""
    step_min = contained[0].get("timeout-minutes") if contained else None
    check("(cycle) the cycle-start suite step allows at least 30 minutes, and the composite's "
          "suite budget leaves room under it for timeout's kill grace and the upload",
          isinstance(step_min, int) and step_min >= 30 and budget_fits(step_min, budget),
          "timeout-minutes={0!r} suite-timeout-minutes={1!r}".format(step_min, budget))
    check("(gate) a suite budget one minute under the step timeout is refused",
          not budget_fits(30, "29") and budget_fits(30, "25") and not budget_fits(30, "0"), "")
    # spec 145: the retry leg's suite is contained the same way.
    retry_job = find_job(WORKFLOW, RETRY_JOB)
    retry_steps = retry_job.get("steps") or []
    retry_by_id = {(s or {}).get("id"): s for s in retry_steps}
    retry_suites = [s for s in retry_gate_job.get("steps") or []
                    if "wing-commander-contained-gate-suite" in str((s or {}).get("uses", ""))]
    check("(retry) {0} runs the suite through the contained composite, only when ready".format(
              RETRY_GATE_JOB),
          len(retry_suites) == 1
          and str(retry_suites[0].get("if", "")) == ("steps.prepare.outputs.ready == 'true'"
                                                     " && steps.pipeline-checkout.outcome == 'success'")
          and (retry_suites[0].get("with") or {}).get("site") == "implement-retry",
          "steps={0}".format(retry_suites))
    got = retry_gate_problems(retry_gate_job)
    check("(retry) {0} runs the head's own suite in a separate worktree, its writer from the "
          "trusted checkout".format(RETRY_GATE_JOB), not got, "; ".join(got))
    # The predicate's own self-test: each way back to an unsafe shape is refused.
    def _step(j, pred):
        return next(s for s in j["steps"] if pred(s))

    def _named(name):
        return lambda j: _step(j, lambda s: s.get("name") == name)

    def _suite(j):
        return _step(j, lambda s: "wing-commander-contained-gate-suite" in str(s.get("uses", "")))

    retry_mutations = (
        ("the checkout keeps its credential",
         lambda j: j["steps"][0]["with"].update({"persist-credentials": True}), "trusted-commit"),
        ("the checkout takes the agent's branch instead of the trusted commit",
         lambda j: j["steps"][0]["with"].update({"ref": "spec/x"}), "trusted-commit"),
        ("the checkout is shallow, so origin/<spec branch> is absent",
         lambda j: j["steps"][0]["with"].pop("fetch-depth"), "trusted-commit"),
        ("prepare runs for the cycle leg",
         lambda j: _step(j, lambda s: s.get("id") == "prepare")["with"].update({"leg": "cycle"}),
         "leg: retry"),
        ("an inline copy of the preflight's shell",
         lambda j: j["steps"].append({"run": 'echo "script-exists=true" >> "$GITHUB_OUTPUT"\n'}),
         "inline copy"),
        ("a failed pipeline checkout skips the preflight",
         lambda j: _named("Checkout pipeline repository (shared composite actions)")(j).pop(
             "continue-on-error"), "not tolerated"),
        ("actionlint installed where there is no suite",
         lambda j: _named("Install actionlint for the gate suite")(j).update(
             {"if": "steps.pipeline-checkout.outcome == 'success'"}), "#935"),
        ("the suite gates a bundle instead of the prepared branch",
         lambda j: _suite(j)["with"].pop("head-ref"), "worktree of its own"),
    )
    for name, mutate, expect in retry_mutations:
        bad = copy.deepcopy(retry_gate_job)
        mutate(bad)
        got = retry_gate_problems(bad)
        check("(gate) retry mutation caught: {0}".format(name),
              any(expect in p for p in got), "problems={0}".format(got))
    retry_suite = retry_suites[0] if retry_suites else {}
    retry_budget = str((retry_suite.get("with") or {}).get("suite-timeout-minutes", ""))
    retry_min = retry_suite.get("timeout-minutes")
    check("(retry) the retry suite step allows at least 30 minutes, with the suite budget under it",
          isinstance(retry_min, int) and retry_min >= 30 and budget_fits(retry_min, retry_budget),
          "timeout-minutes={0!r} suite-timeout-minutes={1!r}".format(retry_min, retry_budget))
    # spec 145 FR-008: the retry leg's budget is fixed and below its job's
    # timeout, so a slow suite is a named fail, never a cancelled job.
    job_min = retry_gate_job.get("timeout-minutes")
    check("(retry) {0}'s job timeout-minutes is fixed and above its suite step's".format(
              RETRY_GATE_JOB),
          job_fits(job_min, retry_min),
          "job timeout-minutes={0!r} step={1!r}".format(job_min, retry_min))
    check("(gate) a retry job timeout at or below its step's, or computed, is refused",
          job_fits(45, 30) and not job_fits(30, 30) and not job_fits(None, 30)
          and not job_fits("${{ inputs.x }}", 30), "")
    publish_job = find_job(WORKFLOW, PUBLISH_JOB)
    publish_steps = publish_job.get("steps") or []
    publish_by_id = {(s or {}).get("id"): s for s in publish_steps}
    retry_if = str((publish_by_id.get("retry-base") or {}).get("if", ""))
    check("(retry) a retry is due only after a failed cycle, never a converged one",
          due_only(retry_if), "if={0}".format(retry_if))
    check("(gate) a retry-due if: that ORs in the retry conditions is refused",
          not due_only("a == 'true' || steps.outcome.outputs.ok == 'false' && "
                       + TIER_DUE)
          and due_only(retry_if), "")
    due = "needs.implement-publish.outputs.retry-base-sha != ''"
    for name, j in ((RETRY_GATE_JOB, retry_gate_job), (RETRY_JOB, retry_job)):
        cond = str(j.get("if", ""))
        check("(retry) {0} runs only when {1} says a retry is due".format(name, PUBLISH_JOB),
              "||" not in cond and due in cond and PUBLISH_JOB in (j.get("needs") or []),
              "if={0}".format(cond))
    check("(retry) {0} exports the retry-due step's head as retry-base-sha".format(PUBLISH_JOB),
          (publish_job.get("outputs") or {}).get("retry-base-sha")
          == OPEN + "steps.retry-base.outputs.base-sha" + CLOSE,
          "outputs={0}".format((publish_job.get("outputs") or {}).get("retry-base-sha")))
    check("(retry) {0} waits for {1}".format(RETRY_JOB, RETRY_GATE_JOB),
          RETRY_GATE_JOB in (retry_job.get("needs") or []), "needs={0}".format(retry_job.get("needs")))
    retry_reader = retry_by_id.get("gate-suite-retry") or {}
    check("(retry) {0} reads the verdict for its own starting head through "
          "wing-commander-gate-verdict".format(RETRY_JOB),
          "wing-commander-gate-verdict" in str(retry_reader.get("uses", ""))
          and (retry_reader.get("with") or {}).get("site") == "implement-retry"
          and (retry_reader.get("with") or {}).get("expected-head-sha")
          == OPEN + "steps.retry-base.outputs.base-sha" + CLOSE,
          "step={0}".format(retry_reader))
    check("(retry) the verdict is read when the suite was started and when the gate job was lost",
          str(retry_reader.get("if", "")).endswith(
              "&& " + RETRY_NEEDS + "outputs.ready != 'false'"),
          "if={0}".format(retry_reader.get("if")))
    reader = by_id.get("gate-suite-cycle") or {}
    rif = str(reader.get("if", ""))
    check("(cycle) the implement job reads the verdict fail-closed through wing-commander-gate-verdict",
          "wing-commander-gate-verdict" in str(reader.get("uses", ""))
          and (reader.get("with") or {}).get("site") == "implement-cycle"
          and (reader.get("with") or {}).get("expected-head-sha") == OPEN + "steps.base.outputs.base-sha" + CLOSE,
          "step={0}".format(reader))
    check("(cycle) the verdict is read exactly when the gate job started the suite (ready == 'true')",
          rif.endswith("&& " + NEEDS + "ready == 'true'") and "!= 'false'" not in rif,
          "if={0}".format(rif))
    retry_by_name = {(s or {}).get("name"): s for s in retry_steps}
    finish_by_name = {(s or {}).get("name"): s
                      for s in find_job(WORKFLOW, FINISH_JOB).get("steps") or []}
    publish_by_name = {(s or {}).get("name"): s for s in publish_steps}
    homes = {"cycle": {"summary": (by_name, JOB), "record": (publish_by_name, PUBLISH_JOB),
                       "agent": (by_name, JOB)},
             "retry": {"summary": (retry_by_name, RETRY_JOB),
                       "record": (finish_by_name, FINISH_JOB),
                       "agent": (retry_by_name, RETRY_JOB)}}
    for leg in LEGS:
        names = {"summary": "Summarize gate-suite outcome ({0})".format(leg),
                 "record": "Record cycle outcome for watchdog ({0})".format(leg),
                 "agent": AGENT_STEP[leg]}
        # spec 133: the shared composite is the one home of the preflight.
        prepare = load_prepare(leg)
        if "preflight" not in prepare:
            sys.exit("::error file={0}::no preflight step in {1}".format(PREPARE, PREPARE))
        found = {"preflight": prepare["preflight"]}
        for key, name in names.items():
            home, where = homes[leg][key]
            if name not in home:
                sys.exit("::error file={0}::no step named {1!r} in job {2!r}. If it was renamed, "
                         "update the workflow and this harness together.".format(WORKFLOW, name, where))
            found[key] = home[name]
        env = found["summary"].get("env") or {}
        if leg == "cycle":
            # An output the gate job never set reads as present and ready,
            # so the summary falls through to the (absent, red) verdict.
            # A verdict for another head (the branch moved while the gate
            # job ran) reads as a named skip, never as red.
            mismatch = "steps.gate-suite-cycle.outputs.reason"
            want = {"SCRIPT_EXISTS": OPEN + NEEDS + "script-exists || 'true'" + CLOSE,
                    "READY": OPEN + mismatch + " != 'head_sha mismatch' && " + NEEDS
                             + "ready || 'false'" + CLOSE,
                    "MISSING": OPEN + mismatch + " == 'head_sha mismatch' && 'a verdict for this "
                               "head (the spec branch moved while the gate suite ran)' || " + NEEDS
                               + "missing || 'the gate-suite-implement-cycle job "
                               "(it ended before its preflight ran)'" + CLOSE}
        else:
            # The reader step runs for a started suite and for a lost gate
            # job alike, so "it ran" is what makes a verdict readable here.
            mismatch = "steps.gate-suite-retry.outputs.reason"
            want = {"SCRIPT_EXISTS": OPEN + RETRY_NEEDS + "outputs.script-exists || 'true'" + CLOSE,
                    "READY": OPEN + "steps.gate-suite-retry.outcome == 'success' && " + mismatch
                             + " != 'head_sha mismatch' && 'true' || 'false'" + CLOSE,
                    "MISSING": OPEN + mismatch + " == 'head_sha mismatch' && 'a verdict for this "
                               "head (the spec branch moved while the gate suite ran)' || "
                               + RETRY_NEEDS + "outputs.missing || 'the gate-suite-implement-retry job "
                               "(it ended before its preflight ran)'" + CLOSE}
        for key, value in want.items():
            check("({0}) the summary step reads {1} from {2}".format(leg, key, value),
                  env.get(key) == value, "env={0}".format(env))
        prompt = str((found["agent"].get("with") or {}).get("prompt", ""))
        ref = OPEN + "steps.gate-suite-summary-{0}.outputs.paragraph".format(leg) + CLOSE
        check("({0}) the agent prompt interpolates the summary's paragraph, not a fixed copy".format(leg),
              ref in prompt and "already ran once" not in prompt, "")
        record_env = found["record"].get("env") or {}
        # Handed over in the leg's context artifact, which records '' (read
        # as skipped) for a verdict of another head.
        if leg == "cycle":
            own = "steps.agent-context.outputs.gate-suite-outcome || 'skipped'"
            ctx_env = (by_id.get("agent-context") or {}).get("env") or {}
        else:
            own = "steps.retry-context.outputs.gate-suite-outcome"
            ctx_env = (retry_by_id.get("retry-context") or {}).get("env") or {}
        other = "steps.gate-suite-{0}.outputs.reason != 'head_sha mismatch' && ".format(leg)
        for key, out_name in (("GATE_OUTCOME", "outcome"), ("FIRST_FAILURE", "first-failure")):
            check("({0}) the {0} context carries the verdict's {1}".format(leg, out_name),
                  ctx_env.get(key) == OPEN + other + "steps.gate-suite-{0}.outputs.".format(leg)
                  + out_name + " || ''" + CLOSE, "env={0}".format(ctx_env))
        check("({0}) the cycle-outcome artifact reads the suite step's own outcome".format(leg),
              record_env.get("GATE_OUTCOME") == OPEN + own + CLOSE,
              "env={0}".format(record_env))
        if leg == "cycle":
            check("(cycle) a skipped verdict for another head records no first failure",
                  record_env.get("FIRST_FAILURE") == OPEN
                  + "steps.agent-context.outputs.gate-suite-first-failure" + CLOSE,
                  "env={0}".format(record_env))
        run_steps = {k: str(found[k]["run"]) for k in ("preflight", "summary", "record")}
        texts[leg] = run_steps
        for target, name, old, _new in MUTATIONS:
            if run_steps[target].count(old.format(leg=leg)) != 1:
                sys.exit("::error file={0}::mutation {1!r} no longer matches the ({2}) {3} step "
                         "exactly once. Update the mutation with the step.".format(
                             WORKFLOW, name, leg, target))
        suite(leg, run_steps)
        for target, name, old, new in MUTATIONS:
            mutated = dict(run_steps)
            mutated[target] = mutated[target].replace(old.format(leg=leg), new.format(leg=leg))
            check("({0}) mutation caught: {1}".format(leg, name),
                  bool(suite(leg, mutated, quiet=True)),
                  "the suite stayed green with this rule reverted")
    # The two legs carry the same preflight and summary text but for the
    # leg's own name, so a wording fix that lands in one leg only fails here.
    for target in ("preflight", "summary"):
        check("the cycle and retry {0} steps match but for the leg name".format(target),
              texts["cycle"][target] == texts["retry"][target].replace("retry", "cycle"),
              "a change landed in one leg only -- make the same edit in both")
    # spec 145 FR-012: the missing-prerequisite stop, executed.
    if os.name == "posix":
        s_steps = stop_steps()
        for target, name, old, _new in STOP_MUTATIONS:
            if s_steps[target].count(old) != 1:
                sys.exit("::error file={0}::stop mutation {1!r} no longer matches the {2} step "
                         "exactly once. Update the mutation with the step.".format(
                             WORKFLOW, name, target))
        stop_suite(s_steps)
        for target, name, old, new in STOP_MUTATIONS:
            mutated = dict(s_steps)
            mutated[target] = mutated[target].replace(old, new)
            check("(stop) mutation caught: {0}".format(name),
                  bool(stop_suite(mutated, quiet=True)),
                  "the suite stayed green with this rule reverted")
    if failures:
        print("verify-implement-gate-suite-preflight: {0} failure(s)".format(len(failures)))
        sys.exit(1)
    print("verify-implement-gate-suite-preflight: ok")


if __name__ == "__main__":
    main()

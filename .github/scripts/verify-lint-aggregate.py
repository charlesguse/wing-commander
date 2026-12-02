#!/usr/bin/env python3
"""Gate 173 - the `lint` aggregate job cannot go green by omission.

specs/129-parallel-pr-lint splits the PR-time lint suite into shard jobs plus
`harness-tests`; one aggregate job named `lint` is the check every verdict
reader matches. This gate holds the aggregate's behaviour (contract items 2,
3, 4, 5 and 9) by EVALUATING the shipped workflow, not by matching its text:

  * exactly one job carries the check-run name `lint`, and its id is `lint`;
  * its `needs` lists every other PR-time job (the registry's own reading of
    which jobs are PR-time) and nothing that is not a job;
  * its job `if:` and its step's `if:`, evaluated with wc_gha_expr over
    every event and every needs-result combination, on a run that was and
    was not cancelled, are true in every state (so a failed, cancelled or
    skipped unit, or a cancelled run, still runs the step and turns the
    check red rather than leaving it skipped), on `push`, `schedule` and
    `workflow_dispatch` as on `pull_request`;
  * every unit's job `if:` is true on every one of those events, so the
    push to main and the daily schedule run the whole suite and a main that
    two separately green pull requests broke turns red (#889, owner
    decision 2026-12-02: a unit gated to pull_request left those runs with
    names-and-tags alone). Report-only: nothing here blocks on that run;
  * no unit step reads the pull request (PR_CONTEXT_RE: its number, base or
    head ref, the event payload, a refs/pull/ ref) unless its own `if:` is
    false off pull_request, so a step that would compare against a PR base
    is skipped on push and schedule rather than running against nothing
    and passing vacuously;
  * its step, run for real under the shell CI gives it (`bash -e`, via
    wc_shell_harness.production_shell) with `NEEDS` set the way
    `toJSON(needs)` renders it, exits non-zero unless every result is
    exactly `success`, and names every non-success unit in its log and in
    $GITHUB_STEP_SUMMARY (SC-005);
  * it carries a `timeout-minutes` of at most AGGREGATE_TIMEOUT_MAX: its
    one step reads `needs` with jq, so a stuck runner must not hold the
    `lint` check open for GitHub's six-hour default (code review of #1233).
    Its behaviour on a cancelled run is proven by the post-merge drill
    (T029), not here.

An in-progress unit needs no case: a job's `needs` hold it until every
needed job has finished, so the aggregate cannot conclude while one runs.

Usage:
    python3 .github/scripts/verify-lint-aggregate.py
    python3 .github/scripts/verify-lint-aggregate.py --self-test
"""
import copy
import itertools
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

import yaml

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import wc_gate_registry as registry  # noqa: E402
import wc_shell_harness as harness  # noqa: E402
import wc_gha_expr as gha  # noqa: E402

WORKFLOW = os.path.join(".github", "workflows", "lint-workflows.yml")
AGGREGATE = "lint"
EVENTS = ("pull_request", "push", "schedule", "workflow_dispatch")
RESULTS = ("success", "failure", "cancelled", "skipped")
NEEDS_ENV = "${{ toJSON(needs) }}"
STATUS_FUNCS = ("success", "failure", "cancelled", "always")
# What a unit step reads of the pull request. Off pull_request each is empty
# (github.base_ref, the payload's pull_request) or absent (refs/pull/), so a
# step reading one must be kept to pull_request by its own `if:`.
PR_CONTEXT_RE = re.compile(
    r"github\.event\.pull_request|github\.event\.number|github\.(?:base|head)_ref"
    r"|GITHUB_(?:BASE|HEAD)_REF|GITHUB_EVENT_PATH|refs/pull/")


def _ctx(event, results, run_cancelled, job_level):
    """The status functions GitHub resolves for an `if:`.

    Job level: success()/failure() read the needed jobs' results. Step
    level (the aggregate's first and only step): nothing earlier in the
    job has failed, so success() is simply "the run was not cancelled".

    Job-level success() is deliberately False when any needed job was
    skipped: Actions skips a dependent of a skipped need under the
    implicit success() (the reason `!failure()` is the idiom for going
    on past a skip), so a skipped unit must not read as passing here.
    """
    vals = list(results.values())
    if job_level:
        ok = all(r == "success" for r in vals) and not run_cancelled
        failed = any(r == "failure" for r in vals)
    else:
        ok, failed = not run_cancelled, False
    return {"github.event_name": event, "always()": True,
            "cancelled()": run_cancelled, "success()": ok,
            "failure()": failed}


def _runs(cond, ctx):
    """Whether a job/step with `if: cond` runs. An absent if: is success()."""
    expr = str(cond).strip() if cond not in (None, "") else "success()"
    if not _has_status_call(expr):
        expr = "success() && (" + expr.replace("${{", "").replace("}}", "") + ")"
    return gha.evaluate_if(expr, ctx, known=("github.",))


def _has_status_call(expr):
    """Whether `expr` CALLS a status function, read from its tokens as
    GitHub parses it: `'always()'` inside a string literal is not a call,
    and GitHub still wraps such an if: in the implicit success() &&."""
    m = re.fullmatch(r"\$\{\{(.*)\}\}", expr.strip(), re.S)
    toks = gha.tokenize(m.group(1) if m else expr)
    return any(kind == "name" and val.lower() in STATUS_FUNCS
               and i + 1 < len(toks) and toks[i + 1] == ("op", "(")
               for i, (kind, val) in enumerate(toks))


def _names(text, unit):
    """Whether `text` names `unit` as a whole token: lint-shard-1 is not
    named by lint-shard-10, nor harness-tests by harness-tests-2."""
    return re.search(r"(?<![\w-])" + re.escape(unit) + r"(?![\w-])",
                     text) is not None


def _combos(needs):
    """All success, every unit alone at every non-success result, and a few
    mixed states: enough to catch a check that tolerates any one value."""
    yield {n: "success" for n in needs}
    for n, r in itertools.product(needs, RESULTS[1:]):
        d = {m: "success" for m in needs}
        d[n] = r
        yield d
    for r in RESULTS[1:]:
        yield {n: r for n in needs}
    yield {n: RESULTS[i % len(RESULTS)] for i, n in enumerate(needs)}


# Seconds the aggregate step may run before the gate fails it: the step is
# one jq call, so anything longer is a hang, reported as a Gate 173 failure
# rather than a cancelled CI job.
STEP_TIMEOUT = 60


def _run_step(step, results, bash, job=None, workflow=None):
    """(exit code, log, summary) of the aggregate step under `results`.

    The step runs through wc_shell_harness.run_step under the shell the
    runner gives it (production_shell: the step's `shell:`, the job's and
    the workflow's defaults, then the hosted-runner default `bash -e {0}`),
    never an argv of this gate's own: a hand-written `bash -e` keeps running
    a step that later gains `shell: bash` without the pipefail production
    adds (#889, found by the code review of #1378)."""
    shell = harness.production_shell(step, job, workflow)
    with tempfile.TemporaryDirectory(prefix="gate173-") as tmp:
        needs = json.dumps(
            {k: {"result": v, "outputs": {}} for k, v in results.items()},
            indent=2)
        code, log, _outputs, summary = harness.run_step(
            bash, str(step.get("run") or ""), tmp, {"NEEDS": needs}, tmp,
            shell=shell, timeout=STEP_TIMEOUT)
        return code, log, summary


# The aggregate's one step reads `needs` with jq and exits; minutes, not
# hours, bound it (code review of #1233).
AGGREGATE_TIMEOUT_MAX = 10


def _timeout_problem(agg):
    value = agg.get("timeout-minutes")
    if isinstance(value, bool) or not isinstance(value, int) or not (
            1 <= value <= AGGREGATE_TIMEOUT_MAX):
        return ("the aggregate job needs a literal timeout-minutes between 1 "
                "and {0}; it has {1!r}".format(AGGREGATE_TIMEOUT_MAX, value))
    return None


def _pr_context_problems(job_id, job):
    """A unit step (or the unit's own env) that reads the pull request runs
    only where its `if:` keeps it to pull_request: off it that context is
    empty, and the step would compare against nothing and pass."""
    out = []
    job_env = yaml.safe_dump(job.get("env") or {})
    if PR_CONTEXT_RE.search(job_env):
        out.append("unit '{0}' sets a job env from the pull request ({1}), "
                   "which is empty on push and schedule".format(
                       job_id, PR_CONTEXT_RE.search(job_env).group(0)))
    for i, step in enumerate(job.get("steps") or []):
        body = yaml.safe_dump({k: v for k, v in (step or {}).items()
                               if k not in ("name", "if")})
        hit = PR_CONTEXT_RE.search(body)
        if not hit:
            continue
        off_pr = [e for e in EVENTS[1:]
                  if _runs(step.get("if"), _ctx(e, {}, False, False))]
        if off_pr:
            out.append("unit '{0}' step {1!r} reads the pull request ({2}) "
                       "but also runs on {3}, where that is empty; give it "
                       "an if: that keeps it to pull_request".format(
                           job_id, step.get("name") or "step {0}".format(i),
                           hit.group(0), off_pr[0]))
    return out


def check(doc, bash=None):
    """Failures (list of strings) for a parsed lint-workflows.yml."""
    bash = bash or harness.resolve_bash()
    jobs = doc.get("jobs") or {}
    named = [k for k, j in jobs.items()
             if ((j or {}).get("name") or k) == AGGREGATE]
    if len(named) != 1 or named[0] != AGGREGATE:
        return ["exactly one job must carry the check-run name 'lint' and "
                "its id must be 'lint'; found {0}".format(named)]
    agg = jobs[AGGREGATE] or {}
    fails = []
    timeout_problem = _timeout_problem(agg)
    if timeout_problem:
        fails.append(timeout_problem)
    needs = agg.get("needs") or []
    if isinstance(needs, str):
        needs = [needs]
    for n in needs:
        if n not in jobs:
            fails.append("the aggregate needs '{0}', which is not a "
                         "job".format(n))
    units = [k for k, j in jobs.items()
             if registry._job_runs_on_pull_request(j)
             and not registry._is_aggregate(k, j)]
    for k in units:
        if k not in needs:
            fails.append("PR-time job '{0}' is not in the aggregate's "
                         "needs".format(k))
    needs = [n for n in needs if n in jobs]
    if fails:
        return fails

    # Item 9: every unit runs on every event, not on pull_request alone.
    for k in units:
        for event in EVENTS:
            if not _runs(jobs[k].get("if"), _ctx(event, {}, False, True)):
                fails.append("unit '{0}' is skipped on {1}; every unit runs "
                             "on push, schedule and dispatch too, so main's "
                             "own runs run the suite".format(k, event))
                break
        fails += _pr_context_problems(k, jobs[k])

    steps = agg.get("steps") or []
    if len(steps) != 1:
        return fails + ["the aggregate must have exactly one step; it has "
                        "{0}".format(len(steps))]
    step = steps[0]
    if str((step.get("env") or {}).get("NEEDS") or "").strip() != NEEDS_ENV:
        fails.append("the aggregate step's env NEEDS is not exactly "
                     "{0}".format(NEEDS_ENV))
    if step.get("shell") or step.get("uses"):
        fails.append("the aggregate step must be a plain run: step under "
                     "CI's default shell")

    # Item 4: the job and its step, every event, every result, cancelled
    # run or not.
    job_bad = step_bad = None
    for event in EVENTS:
        for results in _combos(needs):
            for cancelled in (False, True):
                runs = _runs(agg.get("if"),
                             _ctx(event, results, cancelled, True))
                state = "{0}{1}".format(
                    ", ".join("{0}={1}".format(k, v)
                              for k, v in results.items() if v != "success")
                    or "every unit success",
                    " on a cancelled run" if cancelled else "")
                if not runs and job_bad is None:
                    if all(v == "success" for v in results.values()) \
                            and not cancelled:
                        job_bad = ("the aggregate is skipped on {0}; it runs "
                                   "on every event, so a run on main says "
                                   "whether every shard passed".format(event))
                    else:
                        job_bad = ("the aggregate's job if: skips it on {0} "
                                   "when {1}, which reads as green by "
                                   "omission; it needs always()".format(
                                       event, state))
                if runs and not _runs(step.get("if"),
                                      _ctx(event, results, cancelled, False)):
                    if step_bad is None:
                        step_bad = ("the aggregate step is skipped on {0} "
                                    "when {1}; its if: needs always() so the "
                                    "check fails instead of skipping".format(
                                        event, state))
    fails += [f for f in (job_bad, step_bad) if f]

    # Item 5 and SC-005: run the step itself.
    if not bash:
        return fails + ["no bash on PATH to run the aggregate step"]
    if not shutil.which("jq"):
        return fails + ["jq required on PATH to run the aggregate step "
                        "(the step calls jq); install jq, this is not a "
                        "workflow defect"]
    for results in _combos(needs):
        try:
            code, log, summary = _run_step(step, results, bash, agg, doc)
        except (ValueError, RuntimeError) as exc:
            return fails + ["the aggregate step's shell cannot be run by "
                            "this gate: {0}".format(exc)]
        except subprocess.TimeoutExpired:
            return fails + ["the aggregate step did not finish within "
                            "{0}s".format(STEP_TIMEOUT)]
        bad = [k for k, v in results.items() if v != "success"]
        if not bad and code != 0:
            fails.append("the aggregate step fails when every unit "
                         "succeeded (exit {0}): {1}".format(code, log.strip()))
            break
        if bad and code == 0:
            fails.append("the aggregate step passes when {0}".format(
                ", ".join("{0}={1}".format(k, results[k]) for k in bad)))
            break
        # SC-005 names the units that did not succeed, and only those: a
        # step that prints every unit names the failed one by accident.
        good = [k for k, v in results.items() if v == "success"]
        unnamed = [k for k in bad if not _names(log, k)]
        if unnamed:
            fails.append("the aggregate step's log does not name the "
                         "non-success unit(s) {0}".format(unnamed))
            break
        unsummed = [k for k in bad if not _names(summary, k)]
        if unsummed:
            fails.append("the aggregate step does not write the non-success "
                         "unit(s) {0} to $GITHUB_STEP_SUMMARY".format(unsummed))
            break
        if bad:
            blamed = [k for k in good
                      if _names(log, k) or _names(summary, k)]
            if blamed:
                fails.append("the aggregate step names unit(s) {0} that "
                             "succeeded as not succeeding".format(blamed))
                break
    return fails


def _base():
    """The shipped `lint` job (parsed from lint-workflows.yml, so the
    mutation cases test the real step, never a copy) over synthetic units
    named from its own `needs`."""
    pr = "github.event_name == 'pull_request'"
    with open(WORKFLOW, encoding="utf-8") as fh:
        real = (yaml.safe_load(fh) or {}).get("jobs") or {}
    lint = copy.deepcopy(real[AGGREGATE])
    jobs = {n: {"steps": []} for n in lint.get("needs") or []}
    jobs["harness-tests"]["name"] = "harness tests"
    jobs["names-and-tags"] = {"if": "github.event_name != 'pull_request'",
                              "steps": []}
    jobs[AGGREGATE] = lint
    return {"jobs": jobs}


def self_test():
    cases = []

    def case(label, mutate, expect):
        doc = copy.deepcopy(_base())
        mutate(doc)
        got = check(doc)
        ok = (not got) if expect is None else any(expect in g for g in got)
        cases.append(ok)
        print("{0} {1}".format("ok  " if ok else "FAIL", label))
        if not ok:
            print("     expected {0!r}, got {1}".format(expect, got))

    def j(d):
        return d["jobs"]["lint"]

    def s(d):
        return j(d)["steps"][0]

    pr = "github.event_name == 'pull_request'"
    case("the real shape passes", lambda d: None, None)
    case("a job if: without always() fails",
         lambda d: j(d).update({"if": pr}), "it needs always()")
    case("a job if: with !cancelled() fails on a cancelled run",
         lambda d: j(d).update({"if": "${{ !cancelled() && " + pr + " }}"}),
         "on a cancelled run")
    case("an aggregate back to pull-request-only fails",
         lambda d: j(d).update({"if": "${{ always() && " + pr + " }}"}),
         "the aggregate is skipped on push")
    case("an aggregate skipped on the schedule fails",
         lambda d: j(d).update({"if": "${{ always() && github.event_name "
                                "!= 'schedule' }}"}),
         "the aggregate is skipped on schedule")
    case("a step with no if: fails on a cancelled run",
         lambda d: s(d).pop("if"), "aggregate step is skipped")
    case("a step guarded !cancelled() fails on a cancelled run",
         lambda d: s(d).update({"if": "${{ !cancelled() }}"}),
         "aggregate step is skipped")
    case("a skip-tolerant result check fails",
         lambda d: s(d).update({"run": s(d)["run"].replace(
             '.value.result != "success"',
             '.value.result == "failure"')}),
         "passes when")
    case("a step that never exits non-zero fails",
         lambda d: s(d).update({"run": s(d)["run"].replace("exit 1", "true")}),
         "passes when")
    case("a step that fails when every unit succeeded fails",
         lambda d: s(d).update({"run": "exit 1"}), "every unit succeeded")
    case("a step that does not name the units fails",
         lambda d: s(d).update({"run": s(d)["run"].replace(
             "\\(.key): ", "")}), "does not name")
    case("a step that skips the step summary fails",
         lambda d: s(d).update({"run": s(d)["run"].replace(
             '>> "$GITHUB_STEP_SUMMARY"', ">/dev/null")}),
         "GITHUB_STEP_SUMMARY")
    case("a step that prints every unit, not the failed ones, fails",
         lambda d: s(d).update({"run": s(d)["run"].replace(
             "printf '%s\\n' \"$bad\"\n",
             "printf '%s' \"$NEEDS\" | jq -r 'keys[]'\n", 1)}),
         "that succeeded as not succeeding")
    case("a step naming a unit only as a prefix of another name fails",
         lambda d: s(d).update({"run": s(d)["run"].replace(
             '"\\(.key): ', '"\\(.key)0: ')}),
         "does not name")
    case("a string literal 'always()' is not a status call",
         lambda d: j(d).update({"if": "${{ " + pr + " && github.head_ref "
                                "!= 'always()' }}"}),
         "it needs always()")
    case("a NEEDS env that is not toJSON(needs) fails",
         lambda d: s(d)["env"].update({"NEEDS": "${{ needs }}"}),
         "env NEEDS")
    case("an aggregate that omits harness-tests fails",
         lambda d: j(d)["needs"].remove("harness-tests"),
         "'harness-tests' is not in")
    case("an aggregate needing a missing job fails",
         lambda d: j(d)["needs"].append("lint-shard-9"),
         "'lint-shard-9', which is not a job")
    case("a shard named lint fails",
         lambda d: d["jobs"]["lint-shard-1"].update({"name": "lint"}),
         "exactly one job")
    case("an unlisted PR-time shard fails",
         lambda d: d["jobs"].update({"lint-shard-99": {"if": pr, "steps": []}}),
         "'lint-shard-99' is not in")
    case("a shard back to pull-request-only fails",
         lambda d: d["jobs"]["lint-shard-2"].update({"if": pr}),
         "unit 'lint-shard-2' is skipped on push")
    case("harness-tests back to pull-request-only fails",
         lambda d: d["jobs"]["harness-tests"].update({"if": pr}),
         "unit 'harness-tests' is skipped on push")
    case("a shard skipped on the schedule alone fails",
         lambda d: d["jobs"]["lint-shard-3"].update(
             {"if": "github.event_name != 'schedule'"}),
         "unit 'lint-shard-3' is skipped on schedule")
    case("a unit step reading the PR base off pull_request fails",
         lambda d: d["jobs"]["lint-shard-4"]["steps"].append(
             {"name": "diff", "if": "${{ !cancelled() }}",
              "run": "git diff origin/${{ github.base_ref }}"}),
         "step 'diff' reads the pull request (github.base_ref)")
    case("a unit step reading the event payload off pull_request fails",
         lambda d: d["jobs"]["lint-shard-4"]["steps"].append(
             {"name": "n", "env": {"N": "${{ github.event.pull_request.number }}"},
              "run": "echo $N"}),
         "reads the pull request (github.event.pull_request)")
    case("a unit job env from the pull request fails",
         lambda d: d["jobs"]["lint-shard-4"].update(
             {"env": {"BASE": "${{ github.base_ref }}"}}),
         "sets a job env from the pull request")
    case("a unit step reading the PR base kept to pull_request passes",
         lambda d: d["jobs"]["lint-shard-4"]["steps"].append(
             {"name": "diff", "if": "${{ !cancelled() && " + pr + " }}",
              "run": "git diff origin/${{ github.base_ref }}"}),
         None)
    case("an aggregate with no timeout-minutes fails",
         lambda d: j(d).pop("timeout-minutes", None), "timeout-minutes")
    case("an aggregate timeout past the bound fails",
         lambda d: j(d).update({"timeout-minutes": 360}), "timeout-minutes")
    case("an aggregate timeout from an expression fails",
         lambda d: j(d).update({"timeout-minutes": "${{ vars.T }}"}), "timeout-minutes")
    case("a missing aggregate fails",
         lambda d: d["jobs"].pop("lint"), "exactly one job")
    # A hung step is a Gate 173 failure within STEP_TIMEOUT, not a gate
    # that blocks until the CI job is cancelled (bound lowered here so the
    # case is quick; the sleep outlasts it).
    global STEP_TIMEOUT
    saved, STEP_TIMEOUT = STEP_TIMEOUT, 1
    try:
        case("a step that hangs fails within the step timeout",
             lambda d: s(d).update({"run": "sleep 5\n" + s(d)["run"]}),
             "did not finish within 1s")
    finally:
        STEP_TIMEOUT = saved
    bad = cases.count(False)
    print("verify-lint-aggregate self-test: {0}/{1} passed".format(
        len(cases) - bad, len(cases)))
    return 1 if bad else 0


def main(argv):
    if "--self-test" in argv:
        return self_test()
    with open(WORKFLOW, encoding="utf-8") as fh:
        doc = yaml.safe_load(fh) or {}
    fails = check(doc)
    for f in fails:
        print("::error file={0}::Gate 173: {1}".format(WORKFLOW, f))
    if fails:
        return 1
    print("Gate 173: the `lint` aggregate runs on every event and state, "
          "cancelled runs included, needs every unit and fails unless each "
          "is success; every unit runs on push, schedule and dispatch too, "
          "and none reads the pull request off pull_request.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

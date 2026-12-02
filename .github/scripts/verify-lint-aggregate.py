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
  * the workflow keeps a schedule: trigger and a push: trigger filtered to
    branches: [main] alone (_trigger_problems), the two triggers that
    reasoning rests on;
  * every unit's job `if:` and the aggregate's are false on a dispatch on
    any ref but main (OFF_MAIN_DISPATCH; code review of #1453, pass 1):
    that run's checks land on the ref's head commit, which a pull request's
    readiness reads as its own, so a dispatch on a PR's branch would hold
    the PR red or set aside its cancelled run with a verdict on the head's
    tree, not on its merge with main;
  * no unit step reads the pull request (PR_CONTEXT_RE: its number, base or
    head ref, the event payload, a refs/pull/ ref), and no unit sets a
    job-level key from it, unless the step's own `if:` is false off
    pull_request, so a step that would compare against a PR base is
    skipped on push and schedule rather than running against nothing and
    passing vacuously. A step `if:` is evaluated with each `steps.`
    reference it reads, and each github. one other than the event name,
    the ref and the pull request's own, at every value that can change it,
    and failure() and cancelled() at both; one reading a context this gate
    does not model is reported, never a traceback. A script that reads
    $GITHUB_BASE_REF or the event file itself is not scanned here (no
    unit's script does, as of #1453);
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
# github.ref per run: a pull_request run's merge ref; every other event of
# this workflow runs on main (push is branches: [main], schedule runs on the
# default branch) or on the ref a dispatch names.
MAIN_REF = "refs/heads/main"
PR_REF = "refs/pull/5/merge"
# A dispatch on another branch: no unit and no aggregate may run there.
OFF_MAIN_DISPATCH = ("workflow_dispatch", "refs/heads/feature")
# What a unit step reads of the pull request. Off pull_request each is empty
# (github.base_ref, the payload's pull_request) or absent (refs/pull/), so a
# step reading one must be kept to pull_request by its own `if:`.
# github.event with no property after it is the whole payload (toJSON, an
# index, a bare ${{ github.event }}), and github.event_path its file.
PR_CONTEXT_RE = re.compile(
    r"github\.event\.pull_request|github\.event\.number|github\.(?:base|head)_ref"
    r"|github\.event(?![\w.-])|github\.event_path"
    r"|GITHUB_(?:BASE|HEAD)_REF|GITHUB_EVENT_PATH"
    r"|refs/pull/")
# The context references a step if: is NOT tried at several values off
# pull_request: the event name and ref _step_off_pr sets, and what the pull
# request alone fills in (null or empty on every other event). Every other
# reference (a step's outcome or output, github.repository, env., inputs.,
# matrix., job.status...) is tried at every value that can change the if:,
# so `github.repository == 'o/r'` is not read as false on push, and
# `github.event_name == 'pull_request' && env.X == '1'` is read as kept to
# pull_request rather than reported (code review of #1453, pass 4).
FIXED_REF_RE = re.compile(
    r"github\.(?:event_name|ref|base_ref|head_ref|event\.number"
    r"|event\.pull_request(?:\..*)?)", re.I)


def _ctx(event, results, run_cancelled, job_level, ref=None):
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
    if ref is None:
        ref = PR_REF if event == "pull_request" else MAIN_REF
    return {"github.event_name": event, "github.ref": ref, "always()": True,
            "cancelled()": run_cancelled, "success()": ok,
            "failure()": failed}


def _if_expr(cond):
    """`if: cond` as GitHub evaluates it: an absent if: is success(), and
    one that calls no status function is wrapped in success() &&."""
    expr = str(cond).strip() if cond not in (None, "") else "success()"
    if not _has_status_call(expr):
        expr = "success() && (" + expr.replace("${{", "").replace("}}", "") + ")"
    return expr


def _runs(cond, ctx):
    """Whether a job/step with `if: cond` runs."""
    return gha.evaluate_if(_if_expr(cond), ctx, known=("github.",))


# The most contexts _step_off_pr tries for one step if:; past it the if:
# is reported as one it cannot show stays on pull_request.
STEP_TRIES_MAX = 4096


def _step_values(toks, ref):
    """The values a context reference is tried at. A step's outcome or
    conclusion, or a job's result: every result. Anything else (an output,
    env., inputs., github.actor...): empty, 'true', every string literal
    the if: names, every number it names with one either side, and true
    and false when the if: names either, so `== 'yes'`, `> 0` and
    `== true` are each tried where they hold."""
    if ref.lower().endswith((".outcome", ".conclusion", ".result")):
        return list(RESULTS)
    vals = ["", "true"]
    for kind, val in toks:
        if kind == "str":
            new = [val[1:-1].replace("''", "'")]
        elif kind == "num":
            n = gha.str_to_num(val)
            new = [gha.to_str(n + d) for d in (-1, 0, 1)]
        elif kind == "name" and val in ("true", "false"):
            new = [True, False]
        else:
            new = []
        vals += [v for v in new
                 if not any(v is w or (type(v) is type(w) and v == w)
                            for w in vals)]
    return vals


def _step_off_pr(cond):
    """(the first event other than pull_request on which a unit step with
    `if: cond` runs, or None; the reason it cannot tell, or None). Each
    context reference the if: reads, but those FIXED_REF_RE names, is
    tried at every value _step_values gives it, independently of the
    others, and failure() and cancelled() each at true and false (a step
    the if: does not name may have failed), so the step is found running
    wherever any earlier steps' results and any context can make it. An
    if: this gate cannot evaluate (a function wc_gha_expr does not model,
    such as hashFiles(), a bare context name, one it cannot tokenize, or
    more than STEP_TRIES_MAX contexts) cannot be shown to stay on
    pull_request, and is reported as that rather than a traceback."""
    try:
        expr = _if_expr(cond)
        m = re.fullmatch(r"\$\{\{(.*)\}\}", expr.strip(), re.S)
        toks = gha.tokenize(m.group(1) if m else expr)
        refs = sorted({v for i, (k, v) in enumerate(toks)
                       if k == "name" and "." in v
                       and toks[i + 1:i + 2] != [("op", "(")]
                       and not FIXED_REF_RE.fullmatch(v)})
        values = [_step_values(toks, r) for r in refs]
        tries = 1
        for v in values:
            tries *= len(v)
        if tries > STEP_TRIES_MAX:
            return None, "{0} contexts to try".format(tries)
        for event in EVENTS[1:]:
            for cancelled, failed in itertools.product((False, True),
                                                       repeat=2):
                ctx = {"github.event_name": event, "github.ref": MAIN_REF,
                       "always()": True, "cancelled()": cancelled,
                       "failure()": failed,
                       "success()": not (cancelled or failed)}
                for combo in itertools.product(*values):
                    ctx.update(zip(refs, combo))
                    if gha.evaluate_if(expr, ctx, known=("github.",)):
                        return event, None
    except ValueError as err:
        return None, str(err)
    return None, None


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


# A unit's keys that hold no step: its env, container, services, defaults,
# strategy and the rest all apply to every step, on every event.
_JOB_OWN_KEYS = ("steps", "if", "name", "needs")
# What a failure says to a step that only names PR context as text.
AS_TEXT_HINT = ("; a step that only names it as text (a gate scanning other "
                "workflows) moves that text into a script under "
                ".github/scripts/, which this check does not read")


def _pr_context_problems(job_id, job):
    """A unit step that reads the pull request (or a unit-level key that
    does: its env, container, defaults, strategy...) runs only where its
    `if:` keeps it to pull_request: off it that context is empty, and the
    step would compare against nothing and pass."""
    out = []
    job_keys = yaml.safe_dump({k: v for k, v in (job or {}).items()
                               if k not in _JOB_OWN_KEYS})
    hit = PR_CONTEXT_RE.search(job_keys)
    if hit:
        out.append("unit '{0}' sets a job-level key from the pull request "
                   "({1}), which is empty on push and schedule{2}".format(
                       job_id, hit.group(0), AS_TEXT_HINT))
    for i, step in enumerate(job.get("steps") or []):
        body = yaml.safe_dump({k: v for k, v in (step or {}).items()
                               if k not in ("name", "if")})
        hit = PR_CONTEXT_RE.search(body)
        if not hit:
            continue
        label = step.get("name") or "step {0}".format(i)
        off_pr, unmodelled = _step_off_pr(step.get("if"))
        if unmodelled:
            out.append("unit '{0}' step {1!r} reads the pull request ({2}) "
                       "and its if: cannot be shown to keep it to "
                       "pull_request ({3}); add github.event_name == "
                       "'pull_request' to it{4}".format(
                           job_id, label, hit.group(0), unmodelled,
                           AS_TEXT_HINT))
        elif off_pr:
            out.append("unit '{0}' step {1!r} reads the pull request ({2}) "
                       "but also runs on {3}, where that is empty; give it "
                       "an if: that keeps it to pull_request{4}".format(
                           job_id, label, hit.group(0), off_pr, AS_TEXT_HINT))
    return out


def _trigger_problems(doc):
    """The triggers item 9 rests on (code review of #1453, pass 4): a
    schedule, so main gets its daily run, and a push filtered to main
    alone, since a unit's if: lets every push through and _ctx tries push
    at MAIN_REF only. A push to any other branch would put the units'
    checks and `lint` on that branch's head, which a pull request's
    readiness reads as its own."""
    on = doc.get(True, doc.get("on"))
    on = on if isinstance(on, dict) else {}
    out = []
    if not on.get("schedule"):
        out.append("the workflow has no schedule: trigger; main's daily run "
                   "of the whole suite needs one")
    push = on.get("push")
    keys = sorted(set(push) - {"branches", "paths"}) \
        if isinstance(push, dict) else []
    if not isinstance(push, dict) or push.get("branches") != ["main"] \
            or keys:
        out.append("the push: trigger must be filtered to branches: [main] "
                   "alone (it has {0!r}); a push to another branch runs "
                   "every unit and lands `lint` on that branch's head, "
                   "which a pull request's readiness reads as its "
                   "own".format(push))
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

    # Item 9: every unit runs on every event, not on pull_request alone,
    # and none on a dispatch off main.
    fails += _trigger_problems(doc)
    off_event, off_ref = OFF_MAIN_DISPATCH
    for k in units:
        for event in EVENTS:
            if not _runs(jobs[k].get("if"), _ctx(event, {}, False, True)):
                fails.append("unit '{0}' is skipped on {1}; every unit runs "
                             "on push, schedule and dispatch too, so main's "
                             "own runs run the suite".format(k, event))
                break
        if _runs(jobs[k].get("if"), _ctx(off_event, {}, False, True,
                                         ref=off_ref)):
            fails.append("unit '{0}' runs on a dispatch on a branch other "
                         "than main; its checks would land on that branch's "
                         "head, which a pull request's readiness reads as "
                         "its own".format(k))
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
    # ...and never on a dispatch off main, where every unit is skipped.
    for results in _combos(needs):
        for cancelled in (False, True):
            if _runs(agg.get("if"), _ctx(off_event, results, cancelled, True,
                                         ref=off_ref)):
                fails.append("the aggregate runs on a dispatch on a branch "
                             "other than main, where the units are skipped; "
                             "its `lint` check would land on that branch's "
                             "head as a pull request's own")
                break
        else:
            continue
        break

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
        doc = yaml.safe_load(fh) or {}
    real = doc.get("jobs") or {}
    lint = copy.deepcopy(real[AGGREGATE])
    jobs = {n: {"if": (real.get(n) or {}).get("if"), "steps": []}
            for n in lint.get("needs") or []}
    jobs["harness-tests"]["name"] = "harness tests"
    jobs["names-and-tags"] = {"if": "github.event_name != 'pull_request'",
                              "steps": []}
    jobs[AGGREGATE] = lint
    return {"on": doc.get(True, doc.get("on")), "jobs": jobs}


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
         "sets a job-level key from the pull request")
    case("a unit container from the pull request fails",
         lambda d: d["jobs"]["lint-shard-4"].update(
             {"container": {"image": "x:${{ github.head_ref }}"}}),
         "sets a job-level key from the pull request (github.head_ref)")
    case("a unit defaults: from the pull request fails",
         lambda d: d["jobs"]["harness-tests"].update(
             {"defaults": {"run": {"working-directory":
                                   "${{ github.event.pull_request.title }}"}}}),
         "unit 'harness-tests' sets a job-level key from the pull request")
    case("a PR-context failure says where a step naming it as text goes",
         lambda d: d["jobs"]["lint-shard-4"]["steps"].append(
             {"name": "scan", "if": "${{ !cancelled() }}",
              "run": "grep -l 'refs/pull/' .github/workflows/*.yml"}),
         "moves that text into a script under .github/scripts/")
    case("a paired self-test step reading the PR base off pull_request "
         "fails, not a traceback",
         lambda d: d["jobs"]["lint-shard-4"]["steps"].append(
             {"name": "diff", "if": "${{ !cancelled() && steps.g1.outcome "
              "!= 'failure' }}", "run": "git fetch origin refs/pull/1/head"}),
         "step 'diff' reads the pull request (refs/pull/) but also runs on push")
    case("a step that runs only after a failed gate, reading the PR base, "
         "fails",
         lambda d: d["jobs"]["lint-shard-4"]["steps"].append(
             {"name": "diff", "if": "${{ !cancelled() && steps.g1.outcome "
              "== 'failure' }}", "run": "git diff origin/${{ github.base_ref }}"}),
         "step 'diff' reads the pull request (github.base_ref) but also runs")
    case("a paired step reading the PR base kept to pull_request passes",
         lambda d: d["jobs"]["lint-shard-4"]["steps"].append(
             {"name": "diff", "if": "${{ !cancelled() && steps.g1.outcome "
              "!= 'failure' && " + pr + " }}",
              "run": "git diff origin/${{ github.base_ref }}"}),
         None)
    case("a step reading the PR base under an unmodelled if: is reported, "
         "not a traceback",
         lambda d: d["jobs"]["lint-shard-4"]["steps"].append(
             {"name": "diff", "if": "${{ !cancelled() && "
              "hashFiles('x') != '' }}",
              "run": "git diff origin/${{ github.base_ref }}"}),
         "cannot be shown to keep it to pull_request (unsupported function")
    case("a step reading the PR base under an env. if: fails",
         lambda d: d["jobs"]["lint-shard-4"]["steps"].append(
             {"name": "diff", "if": "${{ !cancelled() && env.X == 'y' }}",
              "run": "git diff origin/${{ github.base_ref }}"}),
         "step 'diff' reads the pull request (github.base_ref) but also runs")
    case("a step reading the PR base under a boolean input if: fails",
         lambda d: d["jobs"]["lint-shard-4"]["steps"].append(
             {"name": "diff", "if": "${{ inputs.full == true }}",
              "run": "git diff origin/${{ github.base_ref }}"}),
         "step 'diff' reads the pull request (github.base_ref) but also runs")
    case("a step reading the PR base kept to pull_request beside an env. "
         "test passes",
         lambda d: d["jobs"]["lint-shard-4"]["steps"].append(
             {"name": "diff", "if": "${{ " + pr + " && env.X == '1' }}",
              "run": "git diff origin/${{ github.base_ref }}"}),
         None)
    case("a step reading the PR base under a step-output if: fails",
         lambda d: d["jobs"]["lint-shard-4"]["steps"].append(
             {"name": "diff", "if": "${{ !cancelled() && "
              "steps.detect.outputs.run == 'yes' }}",
              "run": "git diff origin/${{ github.base_ref }}"}),
         "step 'diff' reads the pull request (github.base_ref) but also runs")
    case("a step reading the PR base after a skipped gate fails",
         lambda d: d["jobs"]["lint-shard-4"]["steps"].append(
             {"name": "diff", "if": "${{ !cancelled() && steps.g1.outcome "
              "== 'skipped' }}", "run": "git diff origin/${{ github.base_ref }}"}),
         "step 'diff' reads the pull request (github.base_ref) but also runs")
    case("a step reading the whole event payload fails",
         lambda d: d["jobs"]["lint-shard-4"]["steps"].append(
             {"name": "ev", "if": "${{ !cancelled() }}",
              "env": {"EV": "${{ toJSON(github.event) }}"}, "run": "echo \"$EV\""}),
         "step 'ev' reads the pull request (github.event)")
    case("a step reading the payload by index fails",
         lambda d: d["jobs"]["lint-shard-4"]["steps"].append(
             {"name": "ev", "if": "${{ !cancelled() }}",
              "env": {"N": "${{ github.event['pull_request'].number }}"},
              "run": "echo \"$N\""}),
         "step 'ev' reads the pull request (github.event)")
    case("a step reading the bare event payload fails",
         lambda d: d["jobs"]["lint-shard-4"]["steps"].append(
             {"name": "ev", "if": "${{ !cancelled() }}",
              "env": {"EV": "${{ github.event }}"}, "run": "echo \"$EV\""}),
         "step 'ev' reads the pull request (github.event)")
    case("a step reading the event file through github.event_path fails",
         lambda d: d["jobs"]["lint-shard-4"]["steps"].append(
             {"name": "ev", "if": "${{ !cancelled() }}",
              "run": "jq .pull_request.base.sha ${{ github.event_path }}"}),
         "step 'ev' reads the pull request (github.event_path)")
    case("a step reading the PR base only after a failure fails",
         lambda d: d["jobs"]["lint-shard-4"]["steps"].append(
             {"name": "diag", "if": "${{ failure() }}",
              "run": "git diff origin/${{ github.base_ref }}"}),
         "step 'diag' reads the pull request (github.base_ref) but also runs")
    case("a step reading the PR base only on a cancelled run fails",
         lambda d: d["jobs"]["lint-shard-4"]["steps"].append(
             {"name": "diag", "if": "${{ cancelled() }}",
              "run": "git diff origin/${{ github.base_ref }}"}),
         "step 'diag' reads the pull request (github.base_ref) but also runs")
    case("a step reading the PR base when two gates differ fails",
         lambda d: d["jobs"]["lint-shard-4"]["steps"].append(
             {"name": "diff", "if": "${{ !cancelled() && steps.g1.outcome "
              "== 'success' && steps.g2.outcome == 'failure' }}",
              "run": "git diff origin/${{ github.base_ref }}"}),
         "step 'diff' reads the pull request (github.base_ref) but also runs")
    case("a step reading the PR base under a numeric output if: fails",
         lambda d: d["jobs"]["lint-shard-4"]["steps"].append(
             {"name": "diff", "if": "${{ !cancelled() && "
              "steps.count.outputs.n > 0 }}",
              "run": "git diff origin/${{ github.base_ref }}"}),
         "step 'diff' reads the pull request (github.base_ref) but also runs")
    case("a step reading the PR base under an if: it cannot tokenize is "
         "reported, not a traceback",
         lambda d: d["jobs"]["lint-shard-4"]["steps"].append(
             {"name": "diff", "if": "${{ steps.g1['outcome'] == 'failure' }}",
              "run": "git diff origin/${{ github.base_ref }}"}),
         "cannot be shown to keep it to pull_request (cannot tokenize")
    case("a step reading the PR base under too many step outputs is "
         "reported",
         lambda d: d["jobs"]["lint-shard-4"]["steps"].append(
             {"name": "diff", "if": "${{ " + " && ".join(
                 "steps.s{0}.outputs.v == 'x{0}'".format(i)
                 for i in range(8)) + " }}",
              "run": "git diff origin/${{ github.base_ref }}"}),
         "contexts to try")
    case("a step reading the PR base under a github.repository if: fails",
         lambda d: d["jobs"]["lint-shard-4"]["steps"].append(
             {"name": "diff", "if": "${{ github.repository == "
              "'charlesguse/wing-commander' }}",
              "run": "git diff origin/${{ github.base_ref }}"}),
         "step 'diff' reads the pull request (github.base_ref) but also runs")
    case("a step reading the PR base kept to a set base_ref passes",
         lambda d: d["jobs"]["lint-shard-4"]["steps"].append(
             {"name": "diff", "if": "${{ !cancelled() && github.base_ref "
              "!= '' && github.actor != 'x' }}",
              "run": "git diff origin/${{ github.base_ref }}"}),
         None)
    case("a workflow with no schedule fails",
         lambda d: d["on"].pop("schedule"), "no schedule: trigger")
    case("a push to every branch fails",
         lambda d: d["on"]["push"].pop("branches"),
         "push: trigger must be filtered to branches: [main]")
    case("a push to main and release branches fails",
         lambda d: d["on"]["push"].update(
             {"branches": ["main", "release/**"]}),
         "push: trigger must be filtered to branches: [main]")
    case("a push with a branches-ignore filter too fails",
         lambda d: d["on"]["push"].update({"branches-ignore": ["x"]}),
         "push: trigger must be filtered to branches: [main]")
    case("a workflow with no push trigger fails",
         lambda d: d["on"].pop("push"),
         "push: trigger must be filtered to branches: [main]")
    case("a unit that also runs on a dispatch off main fails",
         lambda d: d["jobs"]["lint-shard-5"].pop("if"),
         "unit 'lint-shard-5' runs on a dispatch on a branch other than main")
    case("harness-tests running on a dispatch off main fails",
         lambda d: d["jobs"]["harness-tests"].update({"if": "${{ true }}"}),
         "unit 'harness-tests' runs on a dispatch on a branch other than main")
    case("a unit skipped on a dispatch on main too fails",
         lambda d: d["jobs"]["lint-shard-6"].update(
             {"if": "github.event_name != 'workflow_dispatch'"}),
         "unit 'lint-shard-6' is skipped on workflow_dispatch")
    case("an aggregate that runs on a dispatch off main fails",
         lambda d: j(d).update({"if": "${{ always() }}"}),
         "the aggregate runs on a dispatch on a branch other than main")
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
          "none on a dispatch off main, and none reads the pull request off "
          "pull_request.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

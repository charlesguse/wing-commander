#!/usr/bin/env python3
"""implement.yml's escalation retry starts clean, skips an agent that never
started, and its step pointers name steps that exist.

WHY THIS EXISTS
---------------
Three Maintenance backlog (#889) defects in the implement stage's retry leg
(jobs of its own since spec 145: implement-retry runs the agent,
implement-retry-publish pushes, implement-finish consolidates):

1. The cycle agent's transcript stayed at
   $RUNNER_TEMP/claude-execution-output.json, and the retry agent step
   writes its own only once its agent starts. A retry that failed in its
   own setup therefore handed its agent-ran signal (`started`), verdict,
   metrics and refusal probe the cycle's transcript (found by the code
   review of #978). The retry now starts on a runner of its own, so the
   file can only be its own, unless a step puts another one there first.
2. The retry ran even when the cycle's agent never started
   (`steps.agent-ran-cycle.outputs.started == 'false'`, e.g. an image
   missing unzip). It uses the same image, so it failed its setup the same
   way (found by the code review of #978). The step that decides whether a
   retry is due ("Record retry base SHA") now carries `started != 'false'`.
3. A `mirrors "<step>"` comment named a step since renamed (found by the
   code review of #1088). A pointer to a step that does not exist sends a
   maintainer looking for nothing.

Checks (on implement.yml's jobs named above):
  clear     the retry agent runs in the implement-retry job, not beside the
            cycle agent, with no agent step before it there and no artifact
            downloaded over the path its transcript is written to.
  started   the retry-due step (its `if:` reads inputs.escalation-model) is
            skipped when the cycle agent never started and runs when it
            started or never reported, with every other condition set so the
            retry is due; and every retry job waits on its output.
  pointers  every `mirrors "<name>"` comment in every workflow names a
            step `name:` in that same file, including a name that wraps
            onto the next comment line.
  output    implement-finish's `agent-started` output reads 'true' when
            either the cycle or the retry agent started: a retry that fails
            in its own setup reports 'false' after a cycle agent that ran and pushed (code review
            of #1239).
  published implement-finish's `commits-published` and `push-ok` outputs come
            from one chain: the retry's when it published commits, else
            the cycle's when that did, else the most recent. A retry
            that published nothing (or counted 0) once hid the cycle's
            published commits from the stall notice (#889, found by the code review of #1239, pass 2).
  stall     the exhausted-retry notice ("Report stalled on lifecycle
            issue"), fed agent-started='false', says the agent never
            started instead of "no higher model tier remains", which the
            skipped retry made false; any other value keeps the pinned
            headline (code review of #1239). The never-started headline
            names no "higher model tier": a cycle already on the
            escalation tier lands there too (code review of #1239).
  message   "Consolidate final outcome" then "Extract agent final message"
            still report the cycle agent's final message when the retry
            wrote no transcript, and the retry's when it did (code review
            of #1239: losing the cycle's transcript lost the stall notice's
            best diagnostic).

  empty     the retry-due step also runs when a cycle already on the
            escalation model built nothing, and is skipped for any other
            failure there (owner decision, 2026-12-28).
  account   the step that stages the failed attempt's account sits before
            the retry agent under the retry's own guard, writes the cycle's
            reason and that agent's final message, both from the artifacts
            the implement job uploaded, to implement-previous-attempt.md,
            and the retry prompt names that file as data and never
            interpolates the text.
  tasks     the stall diagnostics list the unchecked tasks when the
            consolidated outcome says an attempt built nothing (specs/123
            FR-015: that stalls here even at the iteration cap), and no
            other failure's do. A list too long for one GitHub comment is
            cut at a whole line and says how many tasks it leaves out.

Usage: verify-implement-retry-leg-guards.py [--root DIR]
       verify-implement-retry-leg-guards.py --self-test
"""
import argparse
import itertools
import json
import os
import re
import sys
import tempfile

import yaml

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from wc_gha_expr import evaluate_if, evaluate_value  # noqa: E402
from wc_shell_harness import production_shell, resolve_bash, run_step  # noqa: E402

WORKFLOW = ".github/workflows/implement.yml"
WORKFLOWS_DIR = ".github/workflows"
JOB = "implement"
CYCLE_PUBLISH_JOB = "implement-publish"
RETRY_JOB = "implement-retry"
PUBLISH_JOB = "implement-retry-publish"
FINISH_JOB = "implement-finish"
SUITE_JOB = "gate-suite-implement-retry"
DUE_ID = "retry-base"
DUE_OUTPUT = "needs.implement-publish.outputs.retry-base-sha != ''"
CYCLE_ID = "cycle"
RETRY_ID = "retry"
AGENT_USES = "anthropics/claude-code-action"
TRANSCRIPT = "$RUNNER_TEMP/claude-execution-output.json"
EXTRACT_STEP = "Extract agent final message"
FINAL_ID = "final"
TRANSCRIPT_DIRS = ("${{ runner.temp }}", "${{ runner.temp }}/", "$RUNNER_TEMP")
STARTED = "needs.implement.outputs.agent-started"
KNOWN = ("steps.", "inputs.", "needs.")
REF_RE = re.compile(r"\b((?:steps|inputs)\.[A-Za-z0-9_.\-]+)")
MIRRORS_RE = re.compile(r'\bmirrors\s+"([^"]+)"', re.I)
COMMENT_RE = re.compile(r"^\s*#\s?(.*)$")
STALL_STEP = "Report stalled on lifecycle issue"
STALL_JOB = "stalled"
ACCOUNT_ID = "previous-attempt"
ACCOUNT_FILE = "implement-previous-attempt.md"
PINNED_HEADLINE = "and no higher model tier remains to escalate to"
NEVER_STARTED = "failed before its agent started"
HIGHER_TIER = "higher model tier"
# The two model references a retry-leg guard compares with each other; each
# is tried at both ids. Every other reference is tried at each string
# literal the two guards hold, plus unset and one value neither names.
CYCLE_MODEL = "needs.implement-pre.outputs.model"
MODEL_REFS = (CYCLE_MODEL, "inputs.escalation-model")
MODEL_IDS = ("model-a", "model-b")
LITERAL_RE = re.compile(r"'((?:[^']|'')*)'")
# The retry is due: lifecycle open, not skipped, the cycle not ok, on a
# tier below the escalation one.
DUE = {"steps.publish-guard.outputs.proceed": "true",
       "needs.implement.result": "success",
       "steps.outcome.outputs.ok": "false",
       CYCLE_MODEL: "model-a",
       "inputs.escalation-model": "model-b"}


def guard(step):
    return str(step.get("if", "true"))


def is_agent(step):
    return str(step.get("uses", "")).startswith(AGENT_USES)


def job_steps(doc, job):
    return ((doc.get("jobs") or {}).get(job) or {}).get("steps") or []


def refs(*exprs):
    out = set()
    for e in exprs:
        out.update(REF_RE.findall(e))
    return sorted(out)


def same_guard(a, b):
    """None when `a` and `b` evaluate alike everywhere, else a witness."""
    names = refs(a, b)
    lits = sorted(set(LITERAL_RE.findall(a + "\n" + b)) | {"", "x"})
    domains = [MODEL_IDS if n in MODEL_REFS else lits for n in names]
    for values in itertools.product(*domains):
        ctx = dict(zip(names, values))
        ra, rb = evaluate_if(a, ctx, KNOWN), evaluate_if(b, ctx, KNOWN)
        if ra != rb:
            return ctx, ra, rb
    return None


def check_clear(doc):
    ids = [s.get("id") for s in job_steps(doc, JOB)]
    steps = job_steps(doc, RETRY_JOB)
    retry_ids = [s.get("id") for s in steps]
    if CYCLE_ID not in ids or RETRY_ID not in retry_ids:
        return ["clear: the {0} job has no step with id {1!r} or the {2} job none with id "
                "{3!r}; if either was renamed, update this gate with it".format(
                    JOB, CYCLE_ID, RETRY_JOB, RETRY_ID)]
    errs = []
    before = steps[:retry_ids.index(RETRY_ID)]
    if RETRY_ID in ids:
        errs.append("clear: the retry agent runs beside the cycle agent, so a retry that "
                    "fails in its own setup reads the cycle's transcript as its own")
    agents = [s.get("name") for s in before if is_agent(s)]
    if agents:
        errs.append("clear: agent step(s) {0} run before the retry in its job, so the retry "
                    "can read their transcript".format(agents))
    for s in before:
        if "download-artifact" in str(s.get("uses", "")) and \
                str((s.get("with") or {}).get("path", ".")) in TRANSCRIPT_DIRS:
            errs.append("clear: {0!r} unpacks an artifact where the retry agent writes {1}, "
                        "so a retry that fails in its own setup reads another agent's "
                        "transcript".format(s.get("name"), TRANSCRIPT))
    return errs


def check_started(doc):
    steps = job_steps(doc, CYCLE_PUBLISH_JOB)
    jobs = doc.get("jobs") or {}
    errs = []
    if ((jobs.get(CYCLE_PUBLISH_JOB) or {}).get("outputs") or {}).get("retry-base-sha") != \
            "${{ steps.%s.outputs.base-sha }}" % DUE_ID:
        errs.append("started: the {0} job's retry-base-sha output is not the retry-due "
                    "step's own".format(CYCLE_PUBLISH_JOB))
    for name in (SUITE_JOB, RETRY_JOB):
        cond = str((jobs.get(name) or {}).get("if", ""))
        if DUE_OUTPUT not in cond or "||" in cond:
            errs.append("started: the {0} job does not run only when a retry is due "
                        "({1})".format(name, DUE_OUTPUT))
    family = [s for s in steps if "inputs.escalation-model" in guard(s)
              and "steps.outcome.outputs.ok" in guard(s)]
    if not any(s.get("id") == DUE_ID for s in family):
        errs.append("started: the {0!r} step's if: no longer reads "
                    "inputs.escalation-model and steps.outcome.outputs.ok; "
                    "update this gate's retry-due family with it".format(DUE_ID))
    for s in family:
        name = s.get("name")
        try:
            for started, want in (("false", False), ("true", True), ("", True)):
                ctx = dict(DUE)
                ctx[STARTED] = started
                got = evaluate_if(guard(s), ctx, KNOWN)
                if got != want:
                    errs.append("started: {0!r} {1} when the cycle agent's started "
                                "is {2!r}; a retry-due step must skip exactly when "
                                "the cycle agent never started".format(
                                    name, "runs" if got else "is skipped", started))
        except ValueError as exc:
            errs.append("started: cannot evaluate {0!r}'s if: {1}".format(name, exc))
    return errs


BUILT_NOTHING = "steps.outcome.outputs.built-nothing"


def check_empty(steps):
    errs = []
    for s in steps:
        if not ("inputs.escalation-model" in guard(s)
                and "steps.outcome.outputs.ok" in guard(s)):
            continue
        for model, empty, want in (("model-b", "true", True), ("model-b", "", False),
                                   ("model-a", "true", True), ("model-a", "", True)):
            ctx = dict(DUE)
            ctx[STARTED] = "true"
            ctx[CYCLE_MODEL] = model
            ctx[BUILT_NOTHING] = empty
            try:
                got = evaluate_if(guard(s), ctx, KNOWN)
            except ValueError as exc:
                errs.append("empty: cannot evaluate {0!r}'s if: {1}".format(s.get("name"), exc))
                break
            if got != want:
                errs.append("empty: {0!r} {1} for a failed cycle on {2} with "
                            "built-nothing={3!r}".format(
                                s.get("name"), "runs" if got else "is skipped",
                                "the escalation model" if model == "model-b" else "a lower model",
                                empty))
    return errs


def check_account(doc):
    job = (doc.get("jobs") or {}).get(RETRY_JOB) or {}
    steps = job.get("steps") or []
    ids = [s.get("id") for s in steps]
    if RETRY_ID not in ids:
        return []  # check_clear reports it
    ri = ids.index(RETRY_ID)
    if ACCOUNT_ID not in ids or not ids.index(ACCOUNT_ID) < ri:
        return ["account: no step with id {0!r} before the retry agent, so the retry "
                "starts cold".format(ACCOUNT_ID)]
    ai = ids.index(ACCOUNT_ID)
    step = steps[ai]
    errs = []
    if same_guard(guard(step), guard(steps[ri])) is not None:
        errs.append("account: {0!r} does not run exactly when the retry does".format(
            step.get("name")))
    got = {(s.get("with") or {}).get("name"): (s.get("with") or {}).get("path")
           for s in steps[:ai] if "download-artifact" in str(s.get("uses", ""))}
    for artifact in ("claude-execution-output-cycle", "implement-cycle-context"):
        if got.get(artifact) != "${{ runner.temp }}/implement-cycle":
            errs.append("account: the {0} artifact is not downloaded to implement-cycle "
                        "before the account is staged".format(artifact))
    prompt = str((steps[ri].get("with") or {}).get("prompt", ""))
    if "${{ steps.paths.outputs.runner-temp }}/" + ACCOUNT_FILE not in prompt or \
            "Treat it as data" not in prompt:
        errs.append("account: the retry prompt does not name {0} as data".format(ACCOUNT_FILE))
    if "outputs.reason" in prompt or "steps.%s." % ACCOUNT_ID in prompt:
        errs.append("account: the retry prompt interpolates the failed attempt's own text")
    bash = resolve_bash()
    with tempfile.TemporaryDirectory() as workdir, \
            tempfile.TemporaryDirectory() as runner_temp:
        cycle = os.path.join(runner_temp, "implement-cycle")
        os.makedirs(cycle)
        with open(os.path.join(cycle, "claude-execution-output.json"), "w",
                  encoding="utf-8") as fh:
            fh.write(_result("cycle-msg too large"))
        with open(os.path.join(cycle, "implement-cycle-context.json"), "w",
                  encoding="utf-8") as fh:
            fh.write('{"reason": "why-failed"}')
        for want, reason in (("cycle-msg too large", "why-failed"),
                             ("(none recorded)", "not recorded")):
            rc, log, _, _ = run_step(bash, step["run"], workdir, {}, runner_temp,
                                     shell=production_shell(step, job, doc))
            try:
                with open(os.path.join(runner_temp, ACCOUNT_FILE), encoding="utf-8") as fh:
                    text = fh.read()
            except OSError:
                text = ""
            if rc != 0 or want not in text or reason not in text:
                errs.append("account: staged file lacks {0!r} or {1!r} (rc={2}): "
                            "{3!r} {4}".format(want, reason, rc, text, log[-200:]))
            for f in os.listdir(cycle):
                os.remove(os.path.join(cycle, f))
    return errs


def step_names(doc):
    names = set()
    for job in ((doc or {}).get("jobs") or {}).values():
        for s in (job or {}).get("steps") or []:
            if s.get("name"):
                names.add(str(s["name"]))
    return names


_NAMES = {}


def check_pointers(files):
    """files: {path: text}."""
    errs = []
    for path, text in sorted(files.items()):
        if "mirrors" not in text.lower():
            continue
        if text not in _NAMES:
            _NAMES[text] = step_names(yaml.safe_load(text))
        names = _NAMES[text]
        for n, comment in comment_blocks(text):
            for target in MIRRORS_RE.findall(comment):
                if target not in names:
                    errs.append("pointers: {0}:{1} says it mirrors {2!r}, but no step "
                                "in that file has that name".format(path, n, target))
    return errs


def comment_blocks(text):
    """(first line number, text) per run of consecutive `#` lines, joined
    with single spaces so a quoted step name that wraps reads whole."""
    out, start, parts = [], None, []
    for n, line in enumerate(text.splitlines() + [""], 1):
        m = COMMENT_RE.match(line)
        if m:
            if start is None:
                start = n
            parts.append(m.group(1).strip())
        elif start is not None:
            out.append((start, " ".join(p for p in parts if p)))
            start, parts = None, []
    return out


def check_output(doc):
    """agent-started: any 'true' wins, else the value that was set."""
    expr = (((doc.get("jobs") or {}).get(FINISH_JOB) or {}).get("outputs") or {}).get(
        "agent-started")
    if expr is None:
        return ["output: the {0!r} job has no agent-started output".format(FINISH_JOB)]
    errs = []
    for retry, cycle in itertools.product(("true", "false", ""), repeat=2):
        ctx = {"needs.implement-retry.outputs.agent-started": retry,
               "needs.implement.outputs.agent-started": cycle}
        want = "true" if "true" in (retry, cycle) else (retry or cycle)
        try:
            got = evaluate_value(expr, ctx, KNOWN)
        except ValueError as exc:
            return ["output: cannot evaluate agent-started: {0}".format(exc)]
        got = "" if got is None else str(got).lower() if isinstance(got, bool) else str(got)
        if got != want:
            errs.append("output: agent-started is {0!r} for retry={1!r}, cycle={2!r}; "
                        "want {3!r} (an agent that started anywhere in the job "
                        "may have pushed commits)".format(got, retry, cycle, want))
    return errs


def render_stall(script, started):
    bash = resolve_bash()
    with tempfile.TemporaryDirectory() as workdir, \
            tempfile.TemporaryDirectory() as runner_temp:
        spec = os.path.join(workdir, "specs", "001-x")
        os.makedirs(spec)
        with open(os.path.join(spec, "spec-meta.json"), "w", encoding="utf-8") as fh:
            fh.write('{"iteration": 2}')
        bindir = os.path.join(workdir, "bin")
        os.makedirs(bindir)
        with open(os.path.join(bindir, "gh"), "w", encoding="utf-8", newline="\n") as fh:
            fh.write("#!/bin/sh\nexit 0\n")
        os.chmod(os.path.join(bindir, "gh"), 0o755)
        env = {"GH_TOKEN": "x", "ISSUE": "1", "ITERATION": "2", "TIER": "model-a",
               "REASON": "r", "AGENT_MSG": "", "SELF_WORKFLOW": "w.yml",
               "RUN_URL": "https://example.invalid/r", "PUBLISHED_LINE": "",
               "GITHUB_REPOSITORY": "o/r", "SPEC_DIR": "specs/001-x",
               "AGENT_STARTED": started,
               "PATH": bindir + os.pathsep + os.environ["PATH"]}
        run_step(bash, script, workdir, env, runner_temp, path_prepend=bindir)
        try:
            with open(os.path.join(runner_temp, "stall-comment.md"), encoding="utf-8") as fh:
                return fh.read()
        except OSError:
            return ""


def check_stall(doc):
    steps = (((doc.get("jobs") or {}).get(STALL_JOB) or {}).get("steps")) or []
    step = next((s for s in steps if s.get("name") == STALL_STEP), None)
    if step is None or not step.get("run"):
        return ["stall: the {0!r} job has no {1!r} run step".format(STALL_JOB, STALL_STEP)]
    errs = []
    if str((step.get("env") or {}).get("AGENT_STARTED", "")).replace(" ", "") != \
            "${{needs.implement-finish.outputs.agent-started||" \
            "needs.implement.outputs.agent-started}}":
        errs.append("stall: {0!r} does not read implement-finish's agent-started, with the "
                    "implement job's behind it, as AGENT_STARTED".format(STALL_STEP))
    for started, never in (("false", True), ("true", False), ("", False)):
        body = render_stall(step["run"], started)
        if never and (PINNED_HEADLINE in body or NEVER_STARTED not in body
                      or HIGHER_TIER in body):
            errs.append("stall: with agent-started='false' the notice must say the "
                        "agent never started, and name no higher model tier (the "
                        "cycle may already be on the escalation tier): {0!r}".format(
                            body[:300]))
        if not never and (PINNED_HEADLINE not in body or NEVER_STARTED in body):
            errs.append("stall: with agent-started={0!r} the notice lost its pinned "
                        "headline: {1!r}".format(started, body[:300]))
    return errs


def _result(text):
    return '[{"type": "result", "result": "%s"}]' % text


def check_message(doc):
    job = (doc.get("jobs") or {}).get(FINISH_JOB) or {}
    steps = job.get("steps") or []
    final = next((s for s in steps if s.get("id") == FINAL_ID), None)
    extract = next((s for s in steps if s.get("name") == EXTRACT_STEP), None)
    if final is None or extract is None or not final.get("run") or not extract.get("run"):
        return ["message: the {0!r} job has no {1!r} or no {2!r} run step".format(
            FINISH_JOB, FINAL_ID, EXTRACT_STEP)]
    errs = []
    if (extract.get("env") or {}).get("TRANSCRIPT") != \
            "${{ steps.%s.outputs.last-transcript }}" % FINAL_ID:
        errs.append("message: {0!r} does not read the transcript the {1!r} step chose".format(
            EXTRACT_STEP, FINAL_ID))
    got = {(s.get("with") or {}).get("name"): (s.get("with") or {}).get("path")
           for s in steps if "download-artifact" in str(s.get("uses", ""))}
    for leg in ("cycle", "retry"):
        if got.get("claude-execution-output-" + leg) != "${{ runner.temp }}/implement-" + leg:
            errs.append("message: the {0} transcript is not downloaded to "
                        "implement-{0}".format(leg))
    bash = resolve_bash()
    with tempfile.TemporaryDirectory() as workdir, \
            tempfile.TemporaryDirectory() as runner_temp:
        diag = os.path.join(runner_temp, "implement-stall-diagnostics.json")

        def write(leg):
            os.makedirs(os.path.join(runner_temp, "implement-" + leg), exist_ok=True)
            with open(os.path.join(runner_temp, "implement-" + leg,
                                   "claude-execution-output.json"), "w",
                      encoding="utf-8") as fh:
                fh.write(_result(leg + "-msg"))

        def message(retry_ran):
            if os.path.exists(diag):
                os.remove(diag)
            env = {k: "" for k in final.get("env") or {}}
            env.update({"RETRY_RAN": retry_ran, "PRIMARY_OK": "false", "RETRY_OK": "false"})
            _, _, outs, _ = run_step(bash, final["run"], workdir, env, runner_temp,
                                     shell=production_shell(final, job, doc))
            run_step(bash, extract["run"], workdir,
                     {"REASON": "r", "TRANSCRIPT": outs.get("last-transcript", "")},
                     runner_temp, shell=production_shell(extract, job, doc))
            try:
                with open(diag, encoding="utf-8") as fh:
                    return json.load(fh).get("agent-message")
            except (OSError, ValueError):
                return None

        write("cycle")
        for label, ran, want in (("no retry ran", "false", "cycle-msg"),
                                 ("a retry wrote no transcript", "true", "cycle-msg"),
                                 ("the retry wrote its own", "true", "retry-msg")):
            if want == "retry-msg":
                write("retry")
            msg = message(ran)
            if msg != want:
                errs.append("message: when {0}, {1!r} reports {2!r}, want {3!r}".format(
                    label, EXTRACT_STEP, msg, want))
    return errs


def check_tasks(doc):
    job = (doc.get("jobs") or {}).get(FINISH_JOB) or {}
    extract = next((s for s in job.get("steps") or [] if s.get("name") == EXTRACT_STEP), None)
    if extract is None or not extract.get("run"):
        return []  # check_message reports it
    errs = []
    env = extract.get("env") or {}
    for name, output in (("BUILT_NOTHING", "built-nothing"), ("REMAINING", "remaining")):
        if env.get(name) != "${{ steps.final.outputs.%s }}" % output:
            errs.append("tasks: {0!r} does not read steps.final.outputs.{1} as {2}".format(
                EXTRACT_STEP, output, name))
    short = ["- [ ] T012 write a", "- [ ] T015 write b"]
    # 87 long tasks, the size of spec 062's own list: over GitHub's limit.
    long = ["- [ ] T{0:03d} {1}".format(n, "x" * 940) for n in range(1, 88)]
    for built_nothing, lines, want in (("true", short, True), ("false", short, False),
                                       ("", short, False), ("true", long, None)):
        items = "\n".join(lines)
        with tempfile.TemporaryDirectory() as workdir, \
                tempfile.TemporaryDirectory() as runner_temp:
            given = {"REASON": "why-failed", "BUILT_NOTHING": built_nothing, "REMAINING": items}
            rc, log, _, _ = run_step(resolve_bash(), extract["run"], workdir,
                                     {k: v for k, v in given.items() if k in env},
                                     runner_temp, shell=production_shell(extract, job, doc))
            try:
                with open(os.path.join(runner_temp, "implement-stall-diagnostics.json"),
                          encoding="utf-8") as fh:
                    reason = json.load(fh).get("reason") or ""
            except (OSError, ValueError):
                reason = ""
        if want is None:
            shown = [ln for ln in reason.splitlines() if ln.startswith("- [ ]")]
            if rc != 0 or not reason.startswith("why-failed") or len(reason) > 55000 or \
                    not shown or shown != lines[:len(shown)] or \
                    "({0} more not shown".format(len(lines) - len(shown)) not in reason:
                errs.append("tasks: a list over GitHub's comment limit must be cut at a whole "
                            "line, with the number left out (rc={0}): {1} characters, {2} of {3} "
                            "tasks {4}".format(rc, len(reason), len(shown), len(lines),
                                               log[-200:]))
        elif rc != 0 or not reason.startswith("why-failed") or (items in reason) != want:
            errs.append("tasks: with built-nothing={0!r} the stall reason must {1} the "
                        "unchecked tasks (rc={2}): {3!r} {4}".format(
                            built_nothing, "list" if want else "not list", rc, reason,
                            log[-200:]))
    return errs


# (commits-published, push-ok) pairs one publish-stranded-commits call can
# leave: never ran, nothing to publish, or commits pushed or refused.
PUBLISH_PAIRS = (("", ""), ("0", "true"), ("0", "false"), ("2", "true"),
                 ("3", "false"))


def check_published(doc):
    """commits-published/push-ok: one chain's pair, a nonzero count first."""
    outputs = ((doc.get("jobs") or {}).get(FINISH_JOB) or {}).get("outputs") or {}
    exprs = {k: outputs.get(k) for k in ("commits-published", "push-ok")}
    missing = [k for k, v in exprs.items() if v is None]
    if missing:
        return ["published: the {0!r} job has no {1} output".format(FINISH_JOB, ", ".join(missing))]
    errs = []
    for retry, cycle in itertools.product(PUBLISH_PAIRS, repeat=2):
        ctx = {}
        for sid, (count, ok) in ((PUBLISH_JOB, retry), (CYCLE_PUBLISH_JOB, cycle)):
            ctx["needs.{0}.outputs.commits-published".format(sid)] = count
            ctx["needs.{0}.outputs.push-ok".format(sid)] = ok
        if retry[0] not in ("", "0"):
            want = retry
        elif cycle[0] not in ("", "0"):
            want = cycle
        else:
            want = retry if retry[0] else cycle
        got = []
        for key in ("commits-published", "push-ok"):
            try:
                v = evaluate_value(exprs[key], ctx, KNOWN)
            except ValueError as exc:
                return ["published: cannot evaluate {0}: {1}".format(key, exc)]
            got.append("" if v is None else str(v).lower() if isinstance(v, bool) else str(v))
        if tuple(got) != want:
            errs.append("published: (commits-published, push-ok) is {0!r} for retry={1!r}, "
                        "cycle={2!r}; want {3!r} (a retry that published nothing must not "
                        "hide the cycle's published commits, and both values come from one "
                        "chain)".format(tuple(got), retry, cycle, want))
    return errs


def run_checks(stage_text, workflow_texts):
    doc = yaml.safe_load(stage_text) or {}
    steps = ((doc.get("jobs") or {}).get(JOB) or {}).get("steps") or []
    if not steps:
        return ["{0} has no {1!r} job steps".format(WORKFLOW, JOB)]
    return (check_clear(doc) + check_started(doc) + check_pointers(workflow_texts)
            + check_output(doc) + check_published(doc) + check_stall(doc)
            + check_message(doc) + check_empty(job_steps(doc, CYCLE_PUBLISH_JOB))
            + check_account(doc)
            + check_tasks(doc))


def load(root):
    wdir = os.path.join(root, WORKFLOWS_DIR)
    texts = {}
    for f in sorted(os.listdir(wdir)):
        if f.endswith((".yml", ".yaml")):
            with open(os.path.join(wdir, f), encoding="utf-8") as fh:
                texts[os.path.join(WORKFLOWS_DIR, f)] = fh.read()
    return texts[WORKFLOW], texts


def mutate_steps(stage_text, fn, job=JOB):
    doc = yaml.safe_load(stage_text)
    fn(doc["jobs"][job]["steps"])
    return yaml.safe_dump(doc, sort_keys=False)


def _find(steps, pred):
    return next(i for i, s in enumerate(steps) if pred(s))


def self_test(root):
    stage, texts = load(root)
    base = run_checks(stage, texts)
    if base:
        print("self-test: the shipped workflows must pass first:\n  " + "\n  ".join(base),
              file=sys.stderr)
        return 1

    def agent_before(steps):
        steps.insert(_find(steps, lambda x: x.get("id") == RETRY_ID),
                     {"name": "stray agent", "uses": AGENT_USES + "@v1"})

    def transcript_unpacked_over(steps):
        s = steps[_find(steps, lambda x: (x.get("with") or {}).get("name")
                        == "claude-execution-output-cycle")]
        s["with"]["path"] = "${{ runner.temp }}"

    def retry_beside_cycle(steps):
        steps.append({"id": RETRY_ID, "uses": AGENT_USES + "@v1"})

    def due_ignores_started(steps):
        s = steps[_find(steps, lambda x: x.get("id") == DUE_ID)]
        s["if"] = s["if"].replace(" && " + STARTED + " != 'false'", "")

    def due_inverts_started(steps):
        s = steps[_find(steps, lambda x: x.get("id") == DUE_ID)]
        s["if"] = s["if"].replace(STARTED + " != 'false'", STARTED + " == 'false'")

    def swap_guards(steps, old, new):
        for s in steps:
            if "if" in s:
                s["if"] = str(s["if"]).replace(old, new)

    def empty_not_retried(steps):
        swap_guards(steps, " || " + BUILT_NOTHING + " == 'true'", "")

    def all_top_tier_retried(steps):
        swap_guards(steps, BUILT_NOTHING + " == 'true'",
                    BUILT_NOTHING + " != 'x'")

    def drop_account(steps):
        del steps[_find(steps, lambda x: x.get("id") == ACCOUNT_ID)]

    def account_without_reason(steps):
        del steps[_find(steps, lambda x: (x.get("with") or {}).get("name")
                        == "implement-cycle-context")]

    def prompt_interpolates(steps):
        s = steps[_find(steps, lambda x: x.get("id") == RETRY_ID)]
        s["with"]["prompt"] += "\n${{ steps.outcome.outputs.reason }}\n"

    cases = [("agent before the retry", agent_before, "clear:", RETRY_JOB),
             ("the cycle's transcript unpacked at the retry's path",
              transcript_unpacked_over, "clear:", RETRY_JOB),
             ("the retry agent back beside the cycle's", retry_beside_cycle, "clear:", JOB),
             ("retry-due ignores started", due_ignores_started, "started:", CYCLE_PUBLISH_JOB),
             ("retry due only when not started", due_inverts_started, "started:", CYCLE_PUBLISH_JOB),
             ("an empty cycle on the top tier is not retried", empty_not_retried, "empty:", CYCLE_PUBLISH_JOB),
             ("every top-tier failure is retried", all_top_tier_retried, "empty:", CYCLE_PUBLISH_JOB),
             ("the retry starts cold", drop_account, "account:", RETRY_JOB),
             ("the account never gets the reason", account_without_reason, "account:", RETRY_JOB),
             ("the prompt interpolates the reason", prompt_interpolates, "account:", RETRY_JOB)]
    bad = 0
    for name, fn, prefix, job in cases:
        mutated = mutate_steps(stage, fn, job)
        errs = run_checks(mutated, dict(texts, **{WORKFLOW: mutated}))
        if not any(e.startswith(prefix) for e in errs):
            print("self-test: mutation {0!r} passed (want a {1} failure): {2}".format(
                name, prefix, errs), file=sys.stderr)
            bad += 1
    def output_most_recent(doc):
        doc["jobs"][FINISH_JOB]["outputs"]["agent-started"] = (
            "${{ needs.implement-retry.outputs.agent-started || "
            "needs.implement.outputs.agent-started }}")

    def published_most_recent(doc):
        outs = doc["jobs"][FINISH_JOB]["outputs"]
        for key in ("commits-published", "push-ok"):
            outs[key] = ("${{ needs.implement-retry-publish.outputs.%s || "
                         "needs.implement-publish.outputs.%s }}" % (key, key))

    def published_mixed_chains(doc):
        doc["jobs"][FINISH_JOB]["outputs"]["push-ok"] = (
            "${{ needs.implement-retry-publish.outputs.push-ok || "
            "needs.implement-publish.outputs.push-ok }}")

    def retry_job_always(doc):
        job = doc["jobs"][RETRY_JOB]
        job["if"] = job["if"].replace(DUE_OUTPUT, "true")

    def stall_unbranched(doc):
        s = next(x for x in doc["jobs"][STALL_JOB]["steps"] if x.get("name") == STALL_STEP)
        s["run"] = re.sub(r'if \[ "\$AGENT_STARTED" = "false" \]; then\n.*?\n\s*else\n(.*?)\n\s*fi\n',
                          lambda m: m.group(1) + "\n", s["run"], count=1, flags=re.S)

    def stall_env_dropped(doc):
        s = next(x for x in doc["jobs"][STALL_JOB]["steps"] if x.get("name") == STALL_STEP)
        s["env"].pop("AGENT_STARTED")

    def stall_names_tier(doc):
        s = next(x for x in doc["jobs"][STALL_JOB]["steps"] if x.get("name") == STALL_STEP)
        s["run"] = s["run"].replace("so it was not retried:",
                                    "so it was not retried on a higher model tier:", 1)

    def _final(doc):
        return next(x for x in doc["jobs"][FINISH_JOB]["steps"] if x.get("id") == FINAL_ID)

    def final_no_fallback(doc):
        s = _final(doc)
        s["run"] = s["run"].replace('&& [ -f "$retry_transcript" ]; then', "; then", 1)

    def final_prefers_cycle(doc):
        s = _final(doc)
        s["run"] = s["run"].replace('last_transcript="$retry_transcript"', ":", 1)

    def extract_lists_no_tasks(doc):
        s = next(x for x in doc["jobs"][FINISH_JOB]["steps"] if x.get("name") == EXTRACT_STEP)
        s["env"].pop("REMAINING")

    def extract_always_lists(doc):
        s = next(x for x in doc["jobs"][FINISH_JOB]["steps"] if x.get("name") == EXTRACT_STEP)
        s["run"] = s["run"].replace('[ "$BUILT_NOTHING" = "true" ]', "true", 1)

    def extract_unbounded_list(doc):
        s = next(x for x in doc["jobs"][FINISH_JOB]["steps"] if x.get("name") == EXTRACT_STEP)
        s["run"] = s["run"].replace("size > 50000", "size < 0", 1)

    doc_cases = [("the task list is not cut to fit a comment", extract_unbounded_list, "tasks:"),
                 ("the empty attempt's stall lists no tasks", extract_lists_no_tasks, "tasks:"),
                 ("every stall lists the tasks", extract_always_lists, "tasks:"),
                 ("agent-started most-recent-wins", output_most_recent, "output:"),
                 ("commits-published/push-ok most-recent-wins", published_most_recent, "published:"),
                 ("push-ok read from a different chain", published_mixed_chains, "published:"),
                 ("never-started headline names a higher tier", stall_names_tier, "stall:"),
                 ("the retry job ignores the retry-due output", retry_job_always, "started:"),
                 ("no fallback to the cycle's transcript", final_no_fallback, "message:"),
                 ("the cycle's transcript is always read", final_prefers_cycle, "message:"),
                 ("stall notice ignores agent-started", stall_unbranched, "stall:"),
                 ("stall step never reads agent-started", stall_env_dropped, "stall:")]
    for name, fn, prefix in doc_cases:
        doc = yaml.safe_load(stage)
        fn(doc)
        mutated = yaml.safe_dump(doc, sort_keys=False)
        if mutated == yaml.safe_dump(yaml.safe_load(stage), sort_keys=False):
            print("self-test: mutation {0!r} changed nothing".format(name), file=sys.stderr)
            bad += 1
            continue
        errs = run_checks(mutated, dict(texts, **{WORKFLOW: mutated}))
        if not any(e.startswith(prefix) for e in errs):
            print("self-test: mutation {0!r} passed (want a {1} failure): {2}".format(
                name, prefix, errs), file=sys.stderr)
            bad += 1
    wrapped = stage.replace('mirrors "Report\n', 'mirrors "Report the\n', 1)
    if wrapped == stage:
        print("self-test: the wrapped mirrors pointer is missing", file=sys.stderr)
        bad += 1
    elif not any(e.startswith("pointers:") for e in
                 run_checks(wrapped, dict(texts, **{WORKFLOW: wrapped}))):
        print("self-test: a stale pointer wrapped over two lines passed", file=sys.stderr)
        bad += 1
    stale = stage.replace("- name: Report exhausted cycle classification (cycle)",
                          "- name: Report exhausted cycle")
    if stale == stage:
        print("self-test: the mirrored step is missing", file=sys.stderr)
        bad += 1
    elif not any(e.startswith("pointers:") for e in
                 run_checks(stale, dict(texts, **{WORKFLOW: stale}))):
        print("self-test: a pointer to a renamed step passed", file=sys.stderr)
        bad += 1
    if bad:
        return 1
    print("self-test ok ({0} mutations and two stale pointers each fail)".format(
        len(cases) + len(doc_cases)))
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=".")
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args()
    if args.self_test:
        return self_test(args.root)
    stage, texts = load(args.root)
    errs = run_checks(stage, texts)
    for e in errs:
        print("::error file={0}::verify-implement-retry-leg-guards: {1}".format(WORKFLOW, e))
    if errs:
        return 1
    print("verify-implement-retry-leg-guards: the retry never reads the cycle's transcript as its own, "
          "skips a cycle agent that never started, and every mirrors pointer resolves")
    return 0


if __name__ == "__main__":
    sys.exit(main())

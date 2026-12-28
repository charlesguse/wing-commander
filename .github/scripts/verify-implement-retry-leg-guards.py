#!/usr/bin/env python3
"""implement.yml's escalation retry starts clean, skips an agent that never
started, and its step pointers name steps that exist.

WHY THIS EXISTS
---------------
Three Maintenance backlog (#889) defects in the implement job's retry leg:

1. The cycle agent's transcript stays at
   $RUNNER_TEMP/claude-execution-output.json, and the retry agent step
   writes its own only once its agent starts. A retry that failed in its
   own setup therefore handed its agent-ran signal (`started`), verdict,
   metrics and refusal probe the cycle's transcript (found by the code
   review of #978). The progress step already clears the file first; the
   retry now does the same, under exactly the retry step's own guard.
2. The retry ran even when the cycle's agent never started
   (`steps.agent-ran-cycle.outputs.started == 'false'`, e.g. an image
   missing unzip). It uses the same image, so it failed its setup the same
   way (found by the code review of #978). Every retry-due step now
   carries `started != 'false'`.
3. A `mirrors "<step>"` comment named a step since renamed (found by the
   code review of #1088). A pointer to a step that does not exist sends a
   maintainer looking for nothing.

Checks (on implement.yml's `implement` job):
  clear     a step that removes or moves aside
            `$RUNNER_TEMP/claude-execution-output.json` sits after the cycle agent and before the retry agent, with no
            agent step between it and the retry, and its `if:` EVALUATES
            the same as the retry step's over every combination of the
            values the two guards read (wc_gha_expr; no text matching).
  started   every retry-due step (its `if:` reads inputs.escalation-model),
            the retry step among them, is skipped when the cycle agent
            never started and runs when it started or never reported, with
            every other condition set so the retry is due.
  pointers  every `mirrors "<name>"` comment in every workflow names a
            step `name:` in that same file, including a name that wraps
            onto the next comment line.
  output    the job's `agent-started` output reads 'true' when either the
            cycle or the retry agent started: the retry clears the cycle's
            transcript, so a retry that fails in its own setup reports
            'false' after a cycle agent that ran and pushed (code review
            of #1239).
  published the job's `commits-published` and `push-ok` outputs come
            from one chain: the retry's when it published commits, else
            the cycle's when that did, else the most recent. A retry
            whose agent never started still runs its publish step and
            counts 0, which hid the cycle's published commits from the
            stall notice (#889, found by the code review of #1239, pass 2).
  stall     the exhausted-retry notice ("Report stalled on lifecycle
            issue"), fed agent-started='false', says the agent never
            started instead of "no higher model tier remains", which the
            skipped retry made false; any other value keeps the pinned
            headline (code review of #1239). The never-started headline
            names no "higher model tier": a cycle already on the
            escalation tier lands there too (code review of #1239).
  message   run back to back in one runner temp dir, the clear step then
            "Extract agent final message" still report the cycle agent's
            final message when the retry wrote no transcript, and the
            retry's when it did (code review of #1239: deleting the
            cycle's transcript lost the stall notice's best diagnostic).

  empty     every retry-due step also runs when a cycle already on the
            escalation model built nothing, and is skipped for any other
            failure there (owner decision, 2026-12-28).
  account   the step that stages the failed attempt's account sits between
            the transcript clear and the retry agent under the retry's own
            guard, writes the reason and the cycle agent's final message to
            implement-previous-attempt.md (replacing a planted link, not
            following it), and the retry prompt names that file as data and
            never interpolates the text.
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
CYCLE_ID = "cycle"
RETRY_ID = "retry"
AGENT_USES = "anthropics/claude-code-action"
TRANSCRIPT = "$RUNNER_TEMP/claude-execution-output.json"
EXTRACT_STEP = "Extract agent final message"
STARTED = "steps.agent-ran-cycle.outputs.started"
KNOWN = ("steps.", "inputs.")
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
MODEL_REFS = ("steps.effective-model.outputs.model", "inputs.escalation-model")
MODEL_IDS = ("model-a", "model-b")
LITERAL_RE = re.compile(r"'((?:[^']|'')*)'")
# The retry is due: lifecycle open, not skipped, the cycle not ok, on a
# tier below the escalation one, tools composed, preflight ready.
DUE = {"steps.lifecycle-gate.outputs.is-open": "true",
       "steps.guard.outputs.skip": "",
       "steps.outcome.outputs.ok": "false",
       "steps.effective-model.outputs.model": "model-a",
       "inputs.escalation-model": "model-b",
       "steps.tool-args-retry.outputs.allowed-tools": "Read",
       "steps.gate-suite-preflight-retry.outputs.ready": "true",
       "steps.project.outputs.project": "proj"}


def guard(step):
    return str(step.get("if", "true"))


def is_agent(step):
    return str(step.get("uses", "")).startswith(AGENT_USES)


def clears_transcript(step):
    run = str(step.get("run", "")).strip()
    return (run in ('rm -f "{0}"'.format(TRANSCRIPT), "rm -f {0}".format(TRANSCRIPT))
            or 'mv -f "{0}" '.format(TRANSCRIPT) in run)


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


def check_clear(steps):
    errs = []
    ids = [s.get("id") for s in steps]
    if RETRY_ID not in ids or CYCLE_ID not in ids:
        return ["clear: the implement job has no step with id {0!r} or {1!r}; if "
                "either was renamed, update this gate with it".format(CYCLE_ID, RETRY_ID)]
    ci, ri = ids.index(CYCLE_ID), ids.index(RETRY_ID)
    window = [i for i in range(ci + 1, ri) if clears_transcript(steps[i])]
    if not window:
        return ["clear: no step between the cycle agent and the retry agent runs "
                "rm -f \"{0}\", so a retry that fails in its own setup reads the "
                "cycle's transcript as its own".format(TRANSCRIPT)]
    k = window[-1]
    between = [steps[i].get("name") for i in range(k + 1, ri) if is_agent(steps[i])]
    if between:
        errs.append("clear: agent step(s) {0} run between the transcript clear and "
                    "the retry, so the retry can still read their transcript".format(between))
    try:
        w = same_guard(guard(steps[k]), guard(steps[ri]))
    except ValueError as exc:
        return errs + ["clear: cannot evaluate the guards: {0}".format(exc)]
    if w is not None:
        errs.append("clear: {0!r}'s if: and the retry's if: differ at {1} "
                    "(clear={2}, retry={3}); the clear must run exactly when the "
                    "retry does".format(steps[k].get("name"), w[0], w[1], w[2]))
    return errs


def check_started(steps):
    errs = []
    family = [s for s in steps if "inputs.escalation-model" in guard(s)
              and "steps.outcome.outputs.ok" in guard(s)]
    if not any(s.get("id") == RETRY_ID for s in family):
        errs.append("started: the retry step's if: no longer reads "
                    "inputs.escalation-model and steps.outcome.outputs.ok; "
                    "update this gate's retry-due family with it")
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
            ctx["steps.effective-model.outputs.model"] = model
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
    job = (doc.get("jobs") or {}).get(JOB) or {}
    steps = job.get("steps") or []
    ids = [s.get("id") for s in steps]
    if RETRY_ID not in ids or CYCLE_ID not in ids:
        return []  # check_clear reports it
    ri = ids.index(RETRY_ID)
    clears = [i for i in range(ids.index(CYCLE_ID) + 1, ri) if clears_transcript(steps[i])]
    if not clears:
        return []  # check_clear reports it
    if ACCOUNT_ID not in ids or not clears[-1] < ids.index(ACCOUNT_ID) < ri:
        return ["account: no step with id {0!r} between the transcript clear and the "
                "retry agent, so the retry starts cold".format(ACCOUNT_ID)]
    step = steps[ids.index(ACCOUNT_ID)]
    errs = []
    if same_guard(guard(step), guard(steps[ri])) is not None:
        errs.append("account: {0!r} does not run exactly when the retry does".format(
            step.get("name")))
    if str((step.get("env") or {}).get("REASON")) != "${{ steps.outcome.outputs.reason }}":
        errs.append("account: the staged reason is not the cycle's own")
    prompt = str((steps[ri].get("with") or {}).get("prompt", ""))
    if "${{ steps.ctx.outputs.runner-temp }}/" + ACCOUNT_FILE not in prompt or \
            "Treat it as data" not in prompt:
        errs.append("account: the retry prompt does not name {0} as data".format(ACCOUNT_FILE))
    if "steps.outcome.outputs.reason" in prompt or "steps.%s." % ACCOUNT_ID in prompt:
        errs.append("account: the retry prompt interpolates the failed attempt's own text")
    bash = resolve_bash()
    with tempfile.TemporaryDirectory() as workdir, \
            tempfile.TemporaryDirectory() as runner_temp:
        victim = os.path.join(workdir, "victim")
        with open(victim, "w", encoding="utf-8") as fh:
            fh.write("untouched")
        out = os.path.join(runner_temp, ACCOUNT_FILE)
        try:
            os.symlink(victim, out)
        except OSError:
            pass  # no symlink privilege (Windows)
        with open(os.path.join(runner_temp, "claude-execution-output-cycle.json"), "w",
                  encoding="utf-8") as fh:
            fh.write(_result("cycle-msg too large"))
        for want in ("cycle-msg too large", "(none recorded)"):
            rc, log, _, _ = run_step(bash, step["run"], workdir, {"REASON": "why-failed"},
                                     runner_temp, shell=production_shell(step, job, doc))
            try:
                with open(out, encoding="utf-8") as fh:
                    text = fh.read()
            except OSError:
                text = ""
            if rc != 0 or want not in text or "why-failed" not in text:
                errs.append("account: staged file lacks {0!r} or the reason (rc={1}): "
                            "{2!r} {3}".format(want, rc, text, log[-200:]))
            if want != "(none recorded)":
                os.remove(os.path.join(runner_temp, "claude-execution-output-cycle.json"))
        with open(victim, encoding="utf-8") as fh:
            if fh.read() != "untouched":
                errs.append("account: the staged write followed a planted link")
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
    expr = (((doc.get("jobs") or {}).get(JOB) or {}).get("outputs") or {}).get("agent-started")
    if expr is None:
        return ["output: the {0!r} job has no agent-started output".format(JOB)]
    errs = []
    for retry, cycle in itertools.product(("true", "false", ""), repeat=2):
        ctx = {"steps.agent-ran-retry.outputs.started": retry,
               "steps.agent-ran-cycle.outputs.started": cycle}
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
            "${{needs.implement.outputs.agent-started}}":
        errs.append("stall: {0!r} does not read needs.implement.outputs.agent-started "
                    "as AGENT_STARTED".format(STALL_STEP))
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
    job = (doc.get("jobs") or {}).get(JOB) or {}
    steps = job.get("steps") or []
    ids = [s.get("id") for s in steps]
    if RETRY_ID not in ids or CYCLE_ID not in ids:
        return []  # check_clear reports it
    clears = [s for s in steps[ids.index(CYCLE_ID) + 1:ids.index(RETRY_ID)]
              if clears_transcript(s)]
    extract = next((s for s in steps if s.get("name") == EXTRACT_STEP), None)
    if not clears:
        return []  # check_clear reports it
    if extract is None or not extract.get("run"):
        return ["message: the {0!r} job has no {1!r} run step".format(JOB, EXTRACT_STEP)]
    bash = resolve_bash()
    errs = []
    with tempfile.TemporaryDirectory() as workdir, \
            tempfile.TemporaryDirectory() as runner_temp:
        main = os.path.join(runner_temp, "claude-execution-output.json")
        diag = os.path.join(runner_temp, "implement-stall-diagnostics.json")

        def run(step, env=None):
            return run_step(bash, step["run"], workdir, dict(env or {}), runner_temp,
                            shell=production_shell(step, job, doc))

        def message():
            if os.path.exists(diag):
                os.remove(diag)
            run(extract, {"REASON": "r"})
            try:
                with open(diag, encoding="utf-8") as fh:
                    return json.load(fh).get("agent-message")
            except (OSError, ValueError):
                return None

        with open(main, "w", encoding="utf-8") as fh:
            fh.write(_result("cycle-msg"))
        rc, out, _, _ = run(clears[-1])
        if rc != 0 or os.path.exists(main):
            return ["message: {0!r} left the cycle's transcript in place (rc={1}): "
                    "{2}".format(clears[-1].get("name"), rc, out[-300:])]
        got = message()
        if got != "cycle-msg":
            errs.append("message: after {0!r}, a retry that wrote no transcript leaves "
                        "{1!r} with agent-message {2!r}, want the cycle agent's "
                        "'cycle-msg'".format(clears[-1].get("name"), EXTRACT_STEP, got))
        with open(main, "w", encoding="utf-8") as fh:
            fh.write(_result("retry-msg"))
        got = message()
        if got != "retry-msg":
            errs.append("message: with the retry's own transcript, {0!r} reports "
                        "{1!r}, want the retry agent's 'retry-msg'".format(EXTRACT_STEP, got))
    return errs


def check_tasks(doc):
    job = (doc.get("jobs") or {}).get(JOB) or {}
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
    outputs = ((doc.get("jobs") or {}).get(JOB) or {}).get("outputs") or {}
    exprs = {k: outputs.get(k) for k in ("commits-published", "push-ok")}
    missing = [k for k, v in exprs.items() if v is None]
    if missing:
        return ["published: the {0!r} job has no {1} output".format(JOB, ", ".join(missing))]
    errs = []
    for retry, cycle in itertools.product(PUBLISH_PAIRS, repeat=2):
        ctx = {}
        for sid, (count, ok) in (("publish-stranded-retry", retry),
                                 ("publish-stranded-cycle", cycle)):
            ctx["steps.{0}.outputs.commits-published".format(sid)] = count
            ctx["steps.{0}.outputs.push-ok".format(sid)] = ok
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
    return (check_clear(steps) + check_started(steps) + check_pointers(workflow_texts)
            + check_output(doc) + check_published(doc) + check_stall(doc)
            + check_message(doc) + check_empty(steps) + check_account(doc)
            + check_tasks(doc))


def load(root):
    wdir = os.path.join(root, WORKFLOWS_DIR)
    texts = {}
    for f in sorted(os.listdir(wdir)):
        if f.endswith((".yml", ".yaml")):
            with open(os.path.join(wdir, f), encoding="utf-8") as fh:
                texts[os.path.join(WORKFLOWS_DIR, f)] = fh.read()
    return texts[WORKFLOW], texts


def mutate_steps(stage_text, fn):
    doc = yaml.safe_load(stage_text)
    fn(doc["jobs"][JOB]["steps"])
    return yaml.safe_dump(doc, sort_keys=False)


def _find(steps, pred):
    return next(i for i, s in enumerate(steps) if pred(s))


def _drop_started(cond):
    return re.sub(r"\s*" + re.escape(STARTED) + r" != 'false' &&", "", cond)


def self_test(root):
    stage, texts = load(root)
    base = run_checks(stage, texts)
    if base:
        print("self-test: the shipped workflows must pass first:\n  " + "\n  ".join(base),
              file=sys.stderr)
        return 1

    def drop_clear(steps):
        del steps[_find(steps, clears_transcript)]

    def clear_after_retry(steps):
        k = _find(steps, clears_transcript)
        s = steps.pop(k)
        steps.insert(_find(steps, lambda x: x.get("id") == RETRY_ID) + 1, s)

    def clear_wrong_guard(steps):
        s = steps[_find(steps, clears_transcript)]
        s["if"] = _drop_started(s["if"])

    def clear_unguarded(steps):
        steps[_find(steps, clears_transcript)].pop("if")

    def agent_between(steps):
        ri = _find(steps, lambda x: x.get("id") == RETRY_ID)
        steps.insert(ri, {"name": "stray agent", "uses": AGENT_USES + "@v1"})

    def retry_ignores_started(steps):
        for s in steps:
            if s.get("id") in (RETRY_ID,) or clears_transcript(s):
                s["if"] = _drop_started(s["if"])

    def suite_ignores_started(steps):
        s = steps[_find(steps, lambda x: x.get("id") == "gate-suite-retry")]
        s["if"] = s["if"].replace(" && " + STARTED + " != 'false'", "")

    def retry_inverts_started(steps):
        for s in steps:
            if s.get("id") == RETRY_ID or clears_transcript(s):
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

    def account_follows_link(steps):
        s = steps[_find(steps, lambda x: x.get("id") == ACCOUNT_ID)]
        s["run"] = s["run"].replace('rm -rf -- "$out"\n', "")

    def prompt_interpolates(steps):
        s = steps[_find(steps, lambda x: x.get("id") == RETRY_ID)]
        s["with"]["prompt"] += "\n${{ steps.outcome.outputs.reason }}\n"

    cases = [("no transcript clear", drop_clear, "clear:"),
             ("clear after the retry", clear_after_retry, "clear:"),
             ("clear guard drops started", clear_wrong_guard, "clear:"),
             ("clear unguarded", clear_unguarded, "clear:"),
             ("agent between clear and retry", agent_between, "clear:"),
             ("retry ignores started", retry_ignores_started, "started:"),
             ("retry gate suite ignores started", suite_ignores_started, "started:"),
             ("retry runs only when not started", retry_inverts_started, "started:"),
             ("an empty cycle on the top tier is not retried", empty_not_retried, "empty:"),
             ("every top-tier failure is retried", all_top_tier_retried, "empty:"),
             ("the retry starts cold", drop_account, "account:"),
             ("the account write follows a link", account_follows_link, "account:"),
             ("the prompt interpolates the reason", prompt_interpolates, "account:")]
    bad = 0
    for name, fn, prefix in cases:
        mutated = mutate_steps(stage, fn)
        errs = run_checks(mutated, dict(texts, **{WORKFLOW: mutated}))
        if not any(e.startswith(prefix) for e in errs):
            print("self-test: mutation {0!r} passed (want a {1} failure): {2}".format(
                name, prefix, errs), file=sys.stderr)
            bad += 1
    def output_most_recent(doc):
        doc["jobs"][JOB]["outputs"]["agent-started"] = (
            "${{ steps.agent-ran-retry.outputs.started || "
            "steps.agent-ran-cycle.outputs.started }}")

    def published_most_recent(doc):
        outs = doc["jobs"][JOB]["outputs"]
        for key in ("commits-published", "push-ok"):
            outs[key] = ("${{ steps.publish-stranded-retry.outputs.%s || "
                         "steps.publish-stranded-cycle.outputs.%s }}" % (key, key))

    def published_mixed_chains(doc):
        doc["jobs"][JOB]["outputs"]["push-ok"] = (
            "${{ steps.publish-stranded-retry.outputs.push-ok || "
            "steps.publish-stranded-cycle.outputs.push-ok }}")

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

    def clear_deletes(doc):
        s = next(x for x in doc["jobs"][JOB]["steps"] if clears_transcript(x))
        s["run"] = 'rm -f "{0}"'.format(TRANSCRIPT)

    def extract_no_fallback(doc):
        s = next(x for x in doc["jobs"][JOB]["steps"] if x.get("name") == EXTRACT_STEP)
        s["run"] = re.sub(r'if \[ ! -f "\$file" \]; then\n.*?\n\s*fi\n', "", s["run"],
                          count=1, flags=re.S)

    def extract_prefers_cycle(doc):
        s = next(x for x in doc["jobs"][JOB]["steps"] if x.get("name") == EXTRACT_STEP)
        s["run"] = s["run"].replace('if [ ! -f "$file" ]; then', "if true; then", 1)

    def extract_lists_no_tasks(doc):
        s = next(x for x in doc["jobs"][JOB]["steps"] if x.get("name") == EXTRACT_STEP)
        s["env"].pop("REMAINING")

    def extract_always_lists(doc):
        s = next(x for x in doc["jobs"][JOB]["steps"] if x.get("name") == EXTRACT_STEP)
        s["run"] = s["run"].replace('[ "$BUILT_NOTHING" = "true" ]', "true", 1)

    def extract_unbounded_list(doc):
        s = next(x for x in doc["jobs"][JOB]["steps"] if x.get("name") == EXTRACT_STEP)
        s["run"] = s["run"].replace("size > 50000", "size < 0", 1)

    doc_cases = [("the task list is not cut to fit a comment", extract_unbounded_list, "tasks:"),
                 ("the empty attempt's stall lists no tasks", extract_lists_no_tasks, "tasks:"),
                 ("every stall lists the tasks", extract_always_lists, "tasks:"),
                 ("agent-started most-recent-wins", output_most_recent, "output:"),
                 ("commits-published/push-ok most-recent-wins", published_most_recent, "published:"),
                 ("push-ok read from a different chain", published_mixed_chains, "published:"),
                 ("never-started headline names a higher tier", stall_names_tier, "stall:"),
                 ("clear deletes the cycle transcript", clear_deletes, "message:"),
                 ("extract has no cycle fallback", extract_no_fallback, "message:"),
                 ("extract always reads the cycle copy", extract_prefers_cycle, "message:"),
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
    stale = stage.replace('mirrors "Run the cycle-start gate suite (credential-free)"',
                          'mirrors "Run local gate suite (cycle)"')
    if stale == stage:
        print("self-test: the retry suite's mirrors pointer is missing", file=sys.stderr)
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
    print("verify-implement-retry-leg-guards: the retry clears the cycle transcript, "
          "skips a cycle agent that never started, and every mirrors pointer resolves")
    return 0


if __name__ == "__main__":
    sys.exit(main())

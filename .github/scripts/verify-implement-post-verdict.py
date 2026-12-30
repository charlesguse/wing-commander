#!/usr/bin/env python3
"""Gate 193 -- the implement stage's post-agent verdict keeps its shape
(specs/133-post-agent-gate-verdict FR-005..FR-007, FR-010, FR-014).

WHAT IT CHECKS (implement.yml, parsed)
  1. the "Dispatch next step" step exists exactly once, inside
     `implement-dispatch`;
  2. `gate-suite-implement-post` runs only when the cycle is converging or
     handing off (its `if:` names `tasks-converged` and `handoff`), and its
     suite budget (`suite-timeout-minutes`) sits below the step's
     `timeout-minutes` (FR-007);
  3. the workflow_call `converged` output is sourced from
     `jobs.implement-dispatch.outputs.converged` (FR-006);
  4. finalize.yml's `workflow_call` inputs (its dispatch signature) are untouched: no
     post-agent input appears there (SC-007);
  5. the non-convergence reason names the post-agent full suite, the
     stall-hand-off note carries its marker, the two reasons are distinct,
     and the first failure is rendered inside a fence (FR-010, FR-014);
  6. the "Decide convergence" script, RUN under bash, gives data-model.md's
     "Cycle decision" table for every row (DECIDE_SCENARIOS), including a
     repository with no suite whose post job never reached the prepare
     composite (FR-013) and a marker note on every converged=false hand-off
     to finalize, so finalize never renders an older cycle's note;
  7. a failed implement-dispatch reaches the `stalled` job's abnormal arm,
     named as the failed post-agent step, and fold-turn-release waits for
     implement-dispatch -- the dispatch's old home, the implement job, had
     both;
  8. the lifecycle-issue note is continue-on-error, so a comment that fails
     to post cannot strand "Dispatch next step" (FR-014);
  9. the post-agent verdict is read against the head this cycle published
     (spec 145 FR-015): implement-finish waits for every publish job, reads
     the branch back (branch-advance) as its head-sha, and implement-dispatch
     binds the verdict to that head;
 10. a configured suite missing a prerequisite (spec 145 FR-012, amending
     spec 133's "Cycle decision" row): the decide script, RUN under bash,
     gives a `fail` verdict naming it and `prereq-stop` for the post-agent
     and cycle-start gaps (PREREQ_SCENARIOS), never for a job that died or a
     repository with no suite; below the cap "Dispatch next step" posts the
     stop marker and dispatches nothing; the implement job reads the stop
     before its idempotency guard, which no-ops an automatic dispatch while
     it stands, and a manual dispatch posts the clear marker.

Usage: python3 .github/scripts/verify-implement-post-verdict.py [--self-test]
"""
import copy
import os
import re
import subprocess
import sys
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
WORKFLOWS = os.path.join(HERE, "..", "workflows")
DISPATCH_STEP = "Dispatch next step"
POST_JOB = "gate-suite-implement-post"
READER_JOB = "implement-dispatch"
DECIDE_ID = "decide"
NON_CONVERGED = "Not converged — the post-agent full suite did not pass."
HANDOFF_MARKER = "<!-- wing-commander:post-agent-verdict -->"
UNCHECKED_REASON_RE = re.compile(r"unchecked", re.I)


def _steps(job):
    steps = (job or {}).get("steps")
    return [s for s in steps if isinstance(s, dict)] if isinstance(steps, list) else []


def check(impl, finalize_doc, claude_text=""):
    """`impl`/`finalize_doc`: parsed workflow documents. Returns problems."""
    problems = []
    jobs = (impl or {}).get("jobs") or {}
    post = jobs.get(POST_JOB)
    reader = jobs.get(READER_JOB)
    if post is None or reader is None:
        return ["implement.yml has no job {0!r}".format(
            POST_JOB if post is None else READER_JOB)]

    # 1. the dispatch step lives once, in the reader.
    homes = [(jid, s) for jid, job in jobs.items() for s in _steps(job)
             if s.get("name") == DISPATCH_STEP]
    if [h[0] for h in homes] != [READER_JOB]:
        problems.append("the {0!r} step must exist exactly once, in {1!r}; found in {2}".format(
            DISPATCH_STEP, READER_JOB, [h[0] for h in homes] or "no job"))

    # 2. the post job's condition and budget.
    cond = str(post.get("if") or "")
    for needle in ("tasks-converged", "handoff"):
        if needle not in cond:
            problems.append("{0}: `if:` does not name {1} (it must run for a converging "
                            "cycle and a stall hand-off only)".format(POST_JOB, needle))
    for st in _steps(post):
        if "contained-gate-suite" in str(st.get("uses", "")):
            step_min = st.get("timeout-minutes")
            suite_min = (st.get("with") or {}).get("suite-timeout-minutes")
            try:
                if not int(str(suite_min)) < int(str(step_min)):
                    problems.append("{0}: suite-timeout-minutes {1} is not below the step's "
                                    "timeout-minutes {2} (FR-007)".format(POST_JOB, suite_min,
                                                                         step_min))
            except (TypeError, ValueError):
                problems.append("{0}: the suite step needs numeric timeout-minutes and "
                                "suite-timeout-minutes (FR-007)".format(POST_JOB))

    # 3. converged output sourced from the reader.
    on = (impl or {}).get(True) or (impl or {}).get("on") or {}
    out = (((on.get("workflow_call") or {}).get("outputs") or {}).get("converged") or {})
    if "jobs.{0}.outputs.converged".format(READER_JOB) not in str(out.get("value", "")):
        problems.append("the workflow_call `converged` output is not sourced from "
                        "jobs.{0}.outputs.converged (FR-006)".format(READER_JOB))

    # 4. finalize's dispatch signature.
    fon = (finalize_doc or {}).get(True) or (finalize_doc or {}).get("on") or {}
    inputs = ((fon.get("workflow_call") or {}).get("inputs") or {})
    for name in inputs:
        if "verdict" in name or "post-agent" in name or "post_agent" in name:
            problems.append("finalize.yml grew a post-agent dispatch input {0!r} (SC-007)"
                            .format(name))

    # 5. reason strings.
    decide = next((s for s in _steps(reader) if s.get("id") == DECIDE_ID), None)
    script = str((decide or {}).get("run", ""))
    if decide is None:
        problems.append("{0}: no step with id {1!r}".format(READER_JOB, DECIDE_ID))
    else:
        if NON_CONVERGED not in script:
            problems.append("the non-convergence reason no longer says {0!r} (FR-010)"
                            .format(NON_CONVERGED))
        if UNCHECKED_REASON_RE.search(NON_CONVERGED):
            problems.append("the post-agent reason is not distinct from the unchecked-tasks "
                            "reason (FR-010)")
        if HANDOFF_MARKER not in script:
            problems.append("the stall hand-off note lost its marker {0!r} (FR-014)"
                            .format(HANDOFF_MARKER))
        fences = re.findall(r"printf '\\n%smarkdown\\n%s\\n%s\\n' \"\$fence\" \"\$ff\" \"\$fence\"",
                            script)
        if len(fences) < 2:
            problems.append("the first failure is not rendered inside a fence in both the "
                            "non-convergence and hand-off notes (FR-010, FR-014)")
    if decide is not None:
        problems += check_decide(script)
    problems += check_graph(jobs)
    problems += check_guidance(impl, claude_text)
    return problems


# 6. data-model.md "Cycle decision", one row per scenario. Each env starts
# from DECIDE_BASE; `suite_file` puts .github/scripts/run-local-gates.py in
# the step's working directory (the job's checkout of the trusted commit).
DECIDE_BASE = {
    "TASKS_CONVERGED": "true", "HANDOFF": "false", "ROUTED": "false",
    "ITERATION": "2", "MAX": "5", "HEAD_SHA": "a" * 40, "POST_RESULT": "success",
    "SCRIPT_EXISTS": "true", "READY": "true", "MISSING": "", "VERDICT_OUTCOME": "",
    "VERDICT_REASON": "", "FIRST_FAILURE": "",
    "CYCLE_RESULT": "success", "CYCLE_SCRIPT_EXISTS": "true", "CYCLE_READY": "true",
    "CYCLE_MISSING": "",
}
# 10. spec 145 FR-012: which rows stop the loop on a missing prerequisite.
# (label, env overrides, suite_file, prereq-stop, prereq-missing)
PREREQ_SCENARIOS = (
    ("post-agent suite configured, a prerequisite missing: stop, named",
     {"READY": "false", "MISSING": "actionlint"}, True, "true", "actionlint"),
    ("cycle-start suite missing a prerequisite, tasks left unchecked: stop, named",
     {"TASKS_CONVERGED": "false", "POST_RESULT": "skipped", "SCRIPT_EXISTS": "", "READY": "",
      "CYCLE_READY": "false", "CYCLE_MISSING": "pyyaml"}, True, "true", "pyyaml"),
    ("the post job died before its preflight: not a missing prerequisite",
     {"POST_RESULT": "failure", "SCRIPT_EXISTS": "", "READY": "false",
      "MISSING": "the pipeline checkout"}, True, "", ""),
    ("no suite in the repository: never stopped",
     {"SCRIPT_EXISTS": "false", "READY": "false", "CYCLE_SCRIPT_EXISTS": "false",
      "CYCLE_READY": "false"}, False, "", ""),
    ("a pass converges, even after a cycle-start gap", {"VERDICT_OUTCOME": "pass",
     "CYCLE_READY": "false", "CYCLE_MISSING": "pyyaml"}, True, "", ""),
    ("a red verdict is not a missing prerequisite", {"VERDICT_OUTCOME": "fail",
     "VERDICT_REASON": "gate suite failed"}, True, "", ""),
)
PREREQ_REASON = "gate-suite prerequisite missing: "
STOP_MARKER = "<!-- wing-commander:gate-suite-prerequisite-stop -->"
CLEAR_MARKER = "<!-- wing-commander:gate-suite-prerequisite-stop-cleared -->"
STOP_BRANCH = 'elif [ "$PREREQ_STOP" = "true" ] && [ "$ITERATION" -lt "$MAX" ]; then'
REDISPATCH_BRANCH = 'elif [ "$ITERATION" -lt "$MAX" ]; then'
DECIDE_SCENARIOS = (
    # (label, env overrides, suite_file, converged, kind, note must contain)
    ("tasks unchecked: no suite run, no note", {"TASKS_CONVERGED": "false",
     "POST_RESULT": "skipped", "SCRIPT_EXISTS": "", "READY": ""}, True, "false", "", ()),
    ("no suite: tasks alone converge", {"SCRIPT_EXISTS": "false", "READY": "false"},
     False, "true", "", ()),
    ("missing prerequisite: held, named", {"READY": "false", "MISSING": "actionlint"},
     True, "false", "non-convergence", ("actionlint", HANDOFF_MARKER)),
    ("pass bound to the head converges", {"VERDICT_OUTCOME": "pass"}, True, "true", "", ()),
    ("red verdict: held, failure fenced", {"VERDICT_OUTCOME": "fail",
     "VERDICT_REASON": "gate suite failed", "FIRST_FAILURE": "Gate 7 failed"}, True,
     "false", "non-convergence", (NON_CONVERGED, HANDOFF_MARKER, "```markdown\nGate 7 failed\n```")),
    ("post job died before prepare, no suite in the repository: tasks alone converge "
     "(FR-013)", {"POST_RESULT": "failure", "SCRIPT_EXISTS": "", "READY": "false",
                  "MISSING": "the pipeline checkout"}, False, "true", "", ()),
    ("post job died before prepare, suite in the repository: held", {
     "POST_RESULT": "failure", "SCRIPT_EXISTS": "", "READY": "false",
     "MISSING": "the pipeline checkout"}, True, "false", "non-convergence",
     ("the pipeline checkout",)),
    ("stall hand-off: informational verdict", {"TASKS_CONVERGED": "false",
     "HANDOFF": "true", "VERDICT_OUTCOME": "fail", "FIRST_FAILURE": "Gate 9 failed"},
     True, "false", "handoff-verdict", (HANDOFF_MARKER, "```markdown\nGate 9 failed\n```")),
    ("cap reached with tasks unchecked: a fresh marker note says no verdict", {
     "TASKS_CONVERGED": "false", "ITERATION": "5", "POST_RESULT": "skipped",
     "SCRIPT_EXISTS": "", "READY": ""}, True, "false", "handoff-verdict",
     (HANDOFF_MARKER, "no verdict produced")),
    ("red verdict at the cap: the note finalize reads is this cycle's", {
     "ITERATION": "5", "VERDICT_OUTCOME": "fail", "FIRST_FAILURE": "Gate 3 failed"},
     True, "false", "non-convergence", (HANDOFF_MARKER, "Gate 3 failed")),
)


def run_decide(script, env_over, suite_file):
    """Run the decide step's script under bash -e; returns (outputs, note)."""
    with tempfile.TemporaryDirectory() as tmp:
        work = os.path.join(tmp, "work")
        temp = os.path.join(tmp, "runner-temp")
        os.makedirs(os.path.join(work, ".github", "scripts"))
        os.makedirs(temp)
        if suite_file:
            open(os.path.join(work, ".github", "scripts", "run-local-gates.py"), "w").close()
        path = os.path.join(tmp, "decide.sh")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(script)
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "RUNNER_TEMP": temp,
               "GITHUB_OUTPUT": os.path.join(tmp, "out"),
               "GITHUB_STEP_SUMMARY": os.path.join(tmp, "summary")}
        env.update(DECIDE_BASE)
        env.update(env_over)
        proc = subprocess.run(["bash", "-e", path], cwd=work, env=env,
                              capture_output=True, text=True, timeout=30)
        if proc.returncode != 0:
            return None, proc.stderr.strip()
        outputs = {}
        if os.path.exists(env["GITHUB_OUTPUT"]):
            with open(env["GITHUB_OUTPUT"], encoding="utf-8") as fh:
                for line in fh:
                    k, _, v = line.rstrip("\n").partition("=")
                    outputs[k] = v
        note = ""
        if os.path.exists(os.path.join(temp, "suite-note.md")):
            with open(os.path.join(temp, "suite-note.md"), encoding="utf-8") as fh:
                note = fh.read()
        return outputs, note


def check_decide(script):
    problems = []
    for label, over, suite_file, want_conv, want_kind, needles in DECIDE_SCENARIOS:
        outputs, note = run_decide(script, over, suite_file)
        if outputs is None:
            problems.append("decide scenario {0!r}: the script failed: {1}".format(label, note))
            continue
        got_conv, got_kind = outputs.get("converged", ""), outputs.get("kind", "")
        if got_conv != want_conv or got_kind != want_kind:
            problems.append("decide scenario {0!r}: converged={1!r} kind={2!r}, expected "
                            "converged={3!r} kind={4!r}".format(label, got_conv, got_kind,
                                                              want_conv, want_kind))
        for needle in needles:
            if needle not in note:
                problems.append("decide scenario {0!r}: the issue note lacks {1!r}"
                                .format(label, needle))
        if needles and not note.startswith(HANDOFF_MARKER):
            problems.append("decide scenario {0!r}: the issue note does not start with the "
                            "marker finalize reads".format(label))
    for label, over, suite_file, want_stop, want_missing in PREREQ_SCENARIOS:
        outputs, note = run_decide(script, over, suite_file)
        if outputs is None:
            problems.append("prerequisite scenario {0!r}: the script failed: {1}".format(
                label, note))
            continue
        got = (outputs.get("prereq-stop", ""), outputs.get("prereq-missing", ""))
        if got != (want_stop, want_missing):
            problems.append("prerequisite scenario {0!r}: prereq-stop={1!r} prereq-missing="
                            "{2!r}, expected {3!r}/{4!r} (spec 145 FR-012)".format(
                                label, got[0], got[1], want_stop, want_missing))
        if want_stop and over.get("POST_RESULT", "success") == "success" and \
                over.get("READY") == "false" and PREREQ_REASON + want_missing not in note:
            problems.append("prerequisite scenario {0!r}: the verdict reason does not say "
                            "{1!r} (spec 145 FR-012)".format(label, PREREQ_REASON + want_missing))
    return problems


def check_prereq_stop(jobs):
    """10. (spec 145 FR-012, data-model.md "Stop marker"): below the cap, a
    missing prerequisite escalates once with the stop marker instead of
    dispatching the next cycle; the implement job no-ops an automatic
    dispatch while the stop stands and a manual one clears it."""
    problems = []
    dispatch = next((s for s in _steps(jobs.get(READER_JOB)) if s.get("name") == DISPATCH_STEP),
                    {})
    script = str(dispatch.get("run", ""))
    env = dispatch.get("env") or {}
    if "steps.decide.outputs.prereq-stop" not in str(env.get("PREREQ_STOP", "")):
        problems.append("{0}: {1!r} does not read decide's prereq-stop (FR-012)".format(
            READER_JOB, DISPATCH_STEP))
    stop_at, redispatch_at = script.find(STOP_BRANCH), script.find(REDISPATCH_BRANCH)
    if stop_at < 0 or redispatch_at < 0 or stop_at > redispatch_at:
        problems.append("{0}: {1!r} has no prerequisite-stop branch ahead of the below-cap "
                        "re-dispatch, so a missing prerequisite dispatches another cycle "
                        "(FR-012)".format(READER_JOB, DISPATCH_STEP))
    else:
        branch = script[stop_at:redispatch_at]
        if STOP_MARKER not in branch or "gh workflow run" in branch:
            problems.append("{0}: the prerequisite-stop branch must post {1} and dispatch "
                            "nothing (FR-012)".format(READER_JOB, STOP_MARKER))
    if "gate-suite-implement-cycle" not in ((jobs.get(READER_JOB) or {}).get("needs") or []):
        problems.append("{0}: needs does not name gate-suite-implement-cycle, so a cycle-start "
                        "missing prerequisite never stops the loop (FR-012)".format(READER_JOB))
    impl = _steps(jobs.get("implement-pre"))
    by_id = {s.get("id"): s for s in impl}
    check = by_id.get("prereq-stop") or {}
    guard = by_id.get("guard") or {}
    names = [s.get("id") for s in impl]
    if (STOP_MARKER not in str(check.get("run", "")) or CLEAR_MARKER not in str(
            check.get("run", "")) or "triggering_actor" not in str(check.get("env", ""))):
        problems.append("implement-pre: no 'prereq-stop' step reads the stop and clear markers and "
                        "who triggered the run (FR-012)")
    elif "guard" not in names or names.index("prereq-stop") > names.index("guard"):
        problems.append("implement-pre: the 'prereq-stop' check does not run before the "
                        "idempotency guard (FR-012)")
    if "steps.prereq-stop.outputs.standing" not in str((guard.get("env") or {}).get(
            "STOP_STANDING", "")) or 'if [ "$STOP_STANDING" = "true" ]' not in str(
            guard.get("run", "")):
        problems.append("implement-pre: the idempotency guard does not no-op an automatic dispatch "
                        "while the prerequisite stop stands (FR-012)")
    clears = [s for s in impl if CLEAR_MARKER in str(s.get("run", ""))
              and "steps.prereq-stop.outputs.clear == 'true'" in str(s.get("if", ""))]
    if not clears or any(s.get("continue-on-error") for s in clears):
        problems.append("implement-pre: no untolerated step posts {0} when a manual dispatch clears "
                        "the stop (FR-012)".format(CLEAR_MARKER))
    return problems


REPORT_STEP = "Report post-agent suite outcome on the lifecycle issue"


FINISH_JOB = "implement-finish"
PUBLISH_JOBS = ("implement-retry-publish",)
PUBLISHED_HEAD = "${{ needs.implement-finish.outputs.head-sha }}"
ADVANCE_ID = "branch-advance"


def check_published_head(jobs):
    """9. (spec 145 FR-015, data-model.md "Post-agent verdict head"): the
    post-agent verdict is bound to the head this cycle published -- the
    retry publish job's when a retry ran, else the implement job's -- as
    implement-finish reads it back from the branch after every publish job
    has finished."""
    problems = []
    finish = jobs.get(FINISH_JOB) or {}
    for pub in PUBLISH_JOBS:
        if pub not in (finish.get("needs") or []):
            problems.append("{0}: needs does not name {1}, so the head it reads back can "
                            "predate that job's push (FR-015)".format(FINISH_JOB, pub))
    if FINISH_JOB not in ((jobs.get(POST_JOB) or {}).get("needs") or []):
        problems.append("{0}: needs does not name {1}, so it can gate a head published "
                        "after it (FR-015)".format(POST_JOB, FINISH_JOB))
    out = str(((finish.get("outputs") or {}).get("head-sha")) or "")
    if "steps.{0}.outputs.after-sha".format(ADVANCE_ID) not in out:
        problems.append("{0}: head-sha is not the branch read back by {1!r} (FR-015)".format(
            FINISH_JOB, ADVANCE_ID))
    advance = next((s for s in _steps(finish) if s.get("id") == ADVANCE_ID), {})
    if "wing-commander-branch-advance" not in str(advance.get("uses", "")):
        problems.append("{0}: step {1!r} does not read the branch through "
                        "wing-commander-branch-advance (FR-015)".format(FINISH_JOB, ADVANCE_ID))
    readers = [s for s in _steps(jobs.get(READER_JOB))
               if "wing-commander-gate-verdict" in str(s.get("uses", ""))
               and (s.get("with") or {}).get("site") == "implement-post"]
    if not readers or any((s.get("with") or {}).get("expected-head-sha") != PUBLISHED_HEAD
                          for s in readers):
        problems.append("{0}: the post-agent verdict is not read against {1} -- the head "
                        "this cycle published (FR-015)".format(READER_JOB, PUBLISHED_HEAD))
    return problems


def check_graph(jobs):
    """7./8.: who watches implement-dispatch, and the note cannot block it."""
    problems = check_published_head(jobs) + check_prereq_stop(jobs)
    stalled = jobs.get("stalled") or {}
    if READER_JOB not in (stalled.get("needs") or []):
        problems.append("stalled: needs does not name {0} -- a failed hand-off goes "
                        "unreported".format(READER_JOB))
    if "needs.{0}.result == 'failure'".format(READER_JOB) not in str(stalled.get("if", "")):
        problems.append("stalled: `if:` does not admit a failed {0}".format(READER_JOB))
    named = [s for s in _steps(stalled)
             if "needs.{0}.result".format(READER_JOB)
             in str((s.get("with") or {}).get("failed-post-agent-step", ""))]
    if not named:
        problems.append("stalled: no failed-post-agent-step names a failed {0}"
                        .format(READER_JOB))
    release = jobs.get("fold-turn-release") or {}
    if READER_JOB not in (release.get("needs") or []):
        problems.append("fold-turn-release: needs does not name {0} -- the fold turn is "
                        "released before the hand-off".format(READER_JOB))
    report = next((s for s in _steps(jobs.get(READER_JOB)) if s.get("name") == REPORT_STEP),
                  None)
    if report is None or report.get("continue-on-error") is not True:
        problems.append("{0}: {1!r} is not continue-on-error -- a failed comment strands "
                        "the dispatch (FR-014)".format(READER_JOB, REPORT_STEP))
    return problems


# FR-008/FR-009: the implement prompt and CLAUDE.md say the same thing -- the
# agent runs gates for its changed files by name; the full suite runs after
# the agent step and decides convergence. Neither may ask the agent for a
# full-suite run.
GUIDANCE_PHRASES = ("only the gates for the files",
                    "by name",
                    "run-local-gates.py <name>",
                    "decides convergence")
OLD_GUIDANCE_RE = re.compile(r"not a\s+substitute\s+for\s+the\s+gate-suite|still\s+asks\s+you\s+to\s+make")


def check_guidance(impl, claude_text):
    problems = []
    texts = {"CLAUDE.md": " ".join((claude_text or "").split())}
    for jid, job in ((impl or {}).get("jobs") or {}).items():
        for st in _steps(job):
            if str(st.get("id", "")).startswith("gate-suite-summary-"):
                texts["implement.yml " + str(st["id"])] = " ".join(
                    str(st.get("run", "")).replace("\\`", "`").split())
    if len(texts) < 3:
        problems.append("guidance: expected CLAUDE.md and both gate-suite summary steps, "
                        "found {0}".format(sorted(texts)))
    for where, text in texts.items():
        for phrase in GUIDANCE_PHRASES:
            if phrase not in text:
                problems.append("guidance: {0} does not say {1!r} (FR-008)".format(where, phrase))
        if OLD_GUIDANCE_RE.search(text):
            problems.append("guidance: {0} still asks the agent for a full-suite run "
                            "(FR-008)".format(where))
    return problems


def load(directory):
    docs = []
    for name in ("implement.yml", "finalize.yml"):
        with open(os.path.join(directory, name), encoding="utf-8") as fh:
            docs.append(yaml.safe_load(fh))
    return docs


def load_claude():
    with open(os.path.join(HERE, "..", "..", "CLAUDE.md"), encoding="utf-8") as fh:
        return fh.read()


def run():
    impl, fin = load(WORKFLOWS)
    problems = check(impl, fin, load_claude())
    for p in problems:
        print("::error::Gate 193: " + p)
    if problems:
        return 1
    print("Gate 193: the post-agent verdict job graph, budget, output and reasons hold.")
    return 0


def _mutations():
    def second_dispatch(impl, fin):
        impl["jobs"]["implement"]["steps"].append({"name": DISPATCH_STEP, "run": "true"})

    def no_dispatch(impl, fin):
        reader = impl["jobs"][READER_JOB]
        reader["steps"] = [s for s in reader["steps"] if s.get("name") != DISPATCH_STEP]

    def cond_loses_handoff(impl, fin):
        post = impl["jobs"][POST_JOB]
        post["if"] = str(post["if"]).replace("handoff", "other")

    def budget_equal(impl, fin):
        for st in impl["jobs"][POST_JOB]["steps"]:
            if "contained-gate-suite" in str(st.get("uses", "")):
                st["with"]["suite-timeout-minutes"] = str(st["timeout-minutes"])

    def output_from_implement(impl, fin):
        on = impl.get(True) or impl.get("on")
        on["workflow_call"]["outputs"]["converged"]["value"] = \
            "${{ jobs.implement.outputs.converged }}"

    def finalize_input(impl, fin):
        on = fin.get(True) or fin.get("on")
        on["workflow_call"]["inputs"]["post-agent-verdict"] = {"required": False}

    def reason_reworded(impl, fin):
        for st in impl["jobs"][READER_JOB]["steps"]:
            if st.get("id") == DECIDE_ID:
                st["run"] = st["run"].replace(NON_CONVERGED, "Not converged.")

    def marker_dropped(impl, fin):
        for st in impl["jobs"][READER_JOB]["steps"]:
            if st.get("id") == DECIDE_ID:
                st["run"] = st["run"].replace(HANDOFF_MARKER, "")

    def fence_dropped(impl, fin):
        for st in impl["jobs"][READER_JOB]["steps"]:
            if st.get("id") == DECIDE_ID:
                st["run"] = st["run"].replace('printf \'\\n%smarkdown\\n%s\\n%s\\n\' "$fence" "$ff" "$fence"',
                                              'echo "$ff"')

    def _decide(impl, old, new, count=1):
        for st in impl["jobs"][READER_JOB]["steps"]:
            if st.get("id") == DECIDE_ID:
                st["run"] = st["run"].replace(old, new, count)

    def no_suite_fallback_dropped(impl, fin):
        _decide(impl, "[ ! -f .github/scripts/run-local-gates.py ]; then SCRIPT_EXISTS=false; fi",
                "false; then :; fi")

    def red_note_unmarked(impl, fin):
        _decide(impl, 'echo "{0}"\n'.format(HANDOFF_MARKER), "")

    def cap_note_dropped(impl, fin):
        _decide(impl, ' || ! [ "$ITERATION" -lt "$MAX" ] 2>/dev/null', "")

    def stalled_unwatched(impl, fin):
        impl["jobs"]["stalled"]["needs"].remove(READER_JOB)

    def stalled_if_narrowed(impl, fin):
        st = impl["jobs"]["stalled"]
        st["if"] = st["if"].replace("needs.{0}.result == 'failure' ||".format(READER_JOB), "")

    def stalled_reason_unnamed(impl, fin):
        for st in impl["jobs"]["stalled"]["steps"]:
            w = st.get("with") or {}
            if "failed-post-agent-step" in w:
                w["failed-post-agent-step"] = "${{ needs.implement.outputs.failed-post-agent-step }}"

    def release_early(impl, fin):
        impl["jobs"]["fold-turn-release"]["needs"].remove(READER_JOB)

    def finish_before_retry_publish(impl, fin):
        impl["jobs"][FINISH_JOB]["needs"].remove("implement-retry-publish")

    def post_head_from_implement(impl, fin):
        for st in impl["jobs"][READER_JOB]["steps"]:
            if (st.get("with") or {}).get("site") == "implement-post":
                st["with"]["expected-head-sha"] = "${{ needs.implement.outputs.head-sha }}"

    def finish_head_not_read_back(impl, fin):
        impl["jobs"][FINISH_JOB]["outputs"]["head-sha"] = \
            "${{ needs.implement-retry-publish.outputs.head-sha }}"

    def _dispatch(impl, old, new):
        for st in impl["jobs"][READER_JOB]["steps"]:
            if st.get("name") == DISPATCH_STEP:
                st["run"] = st["run"].replace(old, new)

    def stop_branch_dropped(impl, fin):
        _dispatch(impl, STOP_BRANCH, 'elif false; then')

    def stop_branch_dispatches(impl, fin):
        _dispatch(impl, STOP_MARKER + '" \\',
                  STOP_MARKER + '" \\\n              "$(gh workflow run "$SELF_WORKFLOW")" \\')

    def prereq_not_emitted(impl, fin):
        _decide(impl, 'echo "prereq-stop=true" >> "$GITHUB_OUTPUT"', ':')

    def died_job_stops(impl, fin):
        _decide(impl, 'if [ "$POST_RESULT" = "success" ] && [ "$SCRIPT_EXISTS" != "false" ]',
                'if [ "$SCRIPT_EXISTS" != "false" ]')

    def prereq_reason_dropped(impl, fin):
        _decide(impl, 'detail="gate-suite prerequisite missing: ${MISSING:-unknown}"',
                'detail="missing prerequisite(s): ${MISSING:-unknown}"')

    def guard_ignores_stop(impl, fin):
        for st in impl["jobs"]["implement-pre"]["steps"]:
            if st.get("id") == "guard":
                st["run"] = st["run"].replace('if [ "$STOP_STANDING" = "true" ]', 'if false')

    def clear_tolerated(impl, fin):
        for st in impl["jobs"]["implement-pre"]["steps"]:
            if CLEAR_MARKER in str(st.get("run", "")) and st.get("id") != "prereq-stop":
                st["continue-on-error"] = True

    def report_blocks(impl, fin):
        for st in impl["jobs"][READER_JOB]["steps"]:
            if st.get("name") == REPORT_STEP:
                st.pop("continue-on-error", None)

    return (
        ("a second dispatch step in the implement job", second_dispatch, "exactly once"),
        ("the no-suite fallback dropped (FR-013)", no_suite_fallback_dropped,
         "no suite in the repository: tasks alone converge"),
        ("the red note loses the marker", red_note_unmarked, "red verdict at the cap"),
        ("the cap hand-off note dropped", cap_note_dropped,
         "cap reached with tasks unchecked"),
        ("stalled no longer needs implement-dispatch", stalled_unwatched,
         "a failed hand-off goes unreported"),
        ("stalled's if: drops a failed implement-dispatch", stalled_if_narrowed,
         "does not admit a failed"),
        ("the stall reason no longer names implement-dispatch", stalled_reason_unnamed,
         "no failed-post-agent-step names"),
        ("fold-turn-release stops waiting for implement-dispatch", release_early,
         "released before the hand-off"),
        ("the issue note can fail the dispatch job", report_blocks, "strands the dispatch"),
        ("implement-finish stops waiting for the retry publish", finish_before_retry_publish,
         "can predate that job's push"),
        ("the post verdict is read against the implement job's head", post_head_from_implement,
         "the head this cycle published"),
        ("implement-finish's head-sha is not read back from the branch",
         finish_head_not_read_back, "is not the branch read back"),
        ("a missing prerequisite re-dispatches below the cap", stop_branch_dropped,
         "no prerequisite-stop branch ahead of"),
        ("the prerequisite-stop branch dispatches a cycle", stop_branch_dispatches,
         "dispatch nothing"),
        ("decide stops emitting prereq-stop", prereq_not_emitted,
         "post-agent suite configured, a prerequisite missing: stop"),
        ("a died post job reads as a missing prerequisite", died_job_stops,
         "the post job died before its preflight"),
        ("the fail verdict stops naming the missing prerequisite", prereq_reason_dropped,
         "the verdict reason does not say"),
        ("the guard runs an automatic dispatch while the stop stands", guard_ignores_stop,
         "does not no-op an automatic dispatch"),
        ("the manual clear is tolerated", clear_tolerated, "no untolerated step posts"),
        ("the dispatch step removed", no_dispatch, "exactly once"),
        ("the post job's if: loses handoff", cond_loses_handoff, "does not name handoff"),
        ("suite budget equal to the step timeout", budget_equal, "not below"),
        ("converged output sourced from the implement job", output_from_implement,
         "not sourced from"),
        ("finalize grows a post-agent input", finalize_input, "post-agent dispatch input"),
        ("the non-convergence reason reworded", reason_reworded, "no longer says"),
        ("the hand-off marker dropped", marker_dropped, "lost its marker"),
        ("the first failure unfenced", fence_dropped, "not rendered inside a fence"),
    )


def self_test():
    failures = []
    impl, fin = load(WORKFLOWS)
    claude = load_claude()
    shipped = check(impl, fin, claude)
    if shipped:
        failures += ["the shipped workflows already fail: " + p for p in shipped]
    # Guidance texts (FR-008): each drift is caught on its own.
    drift = (
        ("CLAUDE.md asks for the full suite again", impl,
         claude + "\nThat is not a substitute for the gate-suite run.", "still asks"),
        ("CLAUDE.md loses the by-name rule", impl,
         claude.replace("by name", "by hand"), "by name"),
        ("CLAUDE.md loses the convergence sentence", impl,
         claude.replace("decides convergence", "runs"), "decides convergence"),
    )
    for label, doc, text, expect in drift:
        if not any(expect in p for p in check_guidance(doc, text)):
            failures.append("guidance drift {0!r} not caught for {1!r}".format(label, expect))
    prompt = copy.deepcopy(impl)
    for st in prompt["jobs"]["implement"]["steps"]:
        if st.get("id") == "gate-suite-summary-cycle":
            st["run"] = st["run"].replace("decides convergence", "is informational")
    if not any("decides convergence" in p for p in check_guidance(prompt, claude)):
        failures.append("an implement prompt that stops saying the suite decides convergence "
                        "was not caught")
    for label, mutate, expect in _mutations():
        i2, f2 = copy.deepcopy(impl), copy.deepcopy(fin)
        mutate(i2, f2)
        got = check(i2, f2)
        if not any(expect in p for p in got):
            failures.append("mutation {0!r} not caught for {1!r}: {2}".format(label, expect, got))
    if UNCHECKED_REASON_RE.search(NON_CONVERGED):
        failures.append("the post-agent reason matches the unchecked-tasks reason")
    for f in failures:
        print("::error::Gate 193 self-test: " + f)
    if failures:
        return 1
    print("Gate 193 self-test: {0} mutation(s), each caught for its own reason."
          .format(len(_mutations())))
    return 0


if __name__ == "__main__":
    sys.exit(self_test() if "--self-test" in sys.argv[1:] else run())

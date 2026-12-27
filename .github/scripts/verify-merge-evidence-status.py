#!/usr/bin/env python3
"""Gate -- the merge-evidence status workflow and poster stay inside the bounds
spec 147 gives them (specs/147-merge-verdict-check, FR-008..FR-015, SC-003,
contracts/merge-evidence-status.md).

WHY THIS EXISTS
---------------
wing-commander-merge-evidence-status.yml mints a credential that can write a
commit status the repository may later require before a merge. So the
credential must never meet pull-request code or data it could be steered by:
no job checks out a pull-request ref or names `pull_request.head`; every
checkout is pinned to the default branch; the App's secrets appear only in the
`post` job, whose own token reads contents only and which runs behind the
`merge-evidence-status` environment; and no step merges, approves, labels,
comments or pushes. Its triggers are the contract's list and no other: no
`pull_request`, which runs a pull request's own copy of the workflow, and no
`pull_request_target`, which GitHub refuses on a public repository by default
(every such run ended in startup_failure, #1620); the schedule picks up a new
head instead. The poster (wc_merge_evidence_post.py) is checked against
its post/overwrite table and its plan validation, so a passing status can only
follow a passing verdict, and never `pending` or `error`.

It also holds the workflow to failing loudly: the App's settings are checked
by name before the token step (seeing only whether the key is set, never its
value), no job or step tolerates its own failure,
nothing is gated always(), and the post job uploads its report even when the
post step failed or the run stopped at the setup check or the token step (fail_loud_problems, proven against mutations of the real workflow);
and the poster fails the run on an unreadable head, a refused post, an empty
App slug or an empty token.

Each violation has a failing fixture under
fixtures/merge-evidence/status-workflow/, so a check cannot pass by checking
nothing; good.yml must pass.

    python3 .github/scripts/verify-merge-evidence-status.py
"""
import contextlib
import io
import json
import os
import re
import sys
import tempfile

import yaml

SCRIPTS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPTS_DIR)
import wc_merge_evidence as wme  # noqa: E402
import wc_merge_evidence_post as post  # noqa: E402

REPO_ROOT = os.path.dirname(os.path.dirname(SCRIPTS_DIR))
WORKFLOW = os.path.join(REPO_ROOT, ".github", "workflows", "wing-commander-merge-evidence-status.yml")
FIXTURES = os.path.join(SCRIPTS_DIR, "fixtures", "merge-evidence")
STATUS_FIXTURES = os.path.join(FIXTURES, "status-workflow")
POST_FIXTURES = os.path.join(FIXTURES, "post-plan")

DEFAULT_BRANCH_REF = "${{ github.event.repository.default_branch }}"
GUARD = "./.github/actions/wing-commander-watch-guard"
SECRET_RE = re.compile(r"secrets\.WING_COMMANDER_MERGE_EVIDENCE_STATUS_APP\w*")
# The one way the setup check may name the App's key: whether it is set.
SETUP_KEY_TEST = re.compile(r"\A\$\{\{\s*secrets\.WING_COMMANDER_MERGE_EVIDENCE_STATUS_APP_PRIVATE_KEY\s*!=\s*''\s*\}\}\Z")
PR_HEAD_RE = re.compile(r"pull_request\.head|github\.head_ref|refs/pull/|pull_request_target\.head")
WRITE_RE = re.compile(r"gh\s+pr\s+(merge|review|edit|comment|close|ready)|gh\s+issue\s+(comment|edit|close|create)|"
                      r"gh\s+label|git\s+push|gh\s+workflow\s+run|gh\s+release|"
                      r"claude-code-action|--auto\b|--admin\b")
# The default-branch checkout needs contents: read on a private repository;
# nothing else, since the App token makes the post's one write.
POST_PERMISSIONS = {"contents": "read"}
# contracts/merge-evidence-status.md's trigger list. Any other event can start
# a run in a pull request's context (`pull_request` runs the PR branch's own
# copy of this file), so the gate allows these and nothing else; and with no
# pull_request_target the schedule is the one path that reaches every new head,
# so the gate requires each of them too.
TRIGGERS = {"schedule", "workflow_run", "workflow_dispatch"}
# The contract's workflow_run is the PR-time lint workflow's completion only.
WORKFLOW_RUN = {"workflows": ["lint · workflows"], "types": ["completed"]}
EXPECT = {"post-broad-permissions.yml": "permissions", "pr-checkout.yml": "pull-request ref", "pull-request-head.yml": "pull-request head",
          "secret-outside-post.yml": "outside the post job", "merge-call.yml": "write call",
          "no-default-branch-pin.yml": "default branch", "pull-request-target.yml": "refused trigger",
          "pull-request-trigger.yml": "unlisted trigger", "no-schedule.yml": "missing trigger",
          "workflow-run-other.yml": "workflow_run filter",
          "workflow-run-branches.yml": "workflow_run filter"}

failures = 0


def fail(message):
    global failures
    failures += 1
    print("::error::verify-merge-evidence-status: {0}".format(message))


def ok(message):
    print("[ok] {0}".format(message))


def _steps(job):
    return [s for s in (job or {}).get("steps") or [] if isinstance(s, dict)]


def workflow_problems(text):
    """Every way `text` (a status workflow) breaks the bounds."""
    problems = []
    doc = yaml.safe_load(text)
    jobs = (doc or {}).get("jobs") or {}
    for name in ("verdicts", "post"):
        if name not in jobs:
            problems.append("the workflow has no `{0}` job".format(name))
    if problems:
        return problems
    triggers = doc.get("on", doc.get(True))
    if isinstance(triggers, str):
        triggers = [triggers]
    for trigger in triggers or []:
        if trigger == "pull_request_target":
            problems.append("the workflow is triggered by pull_request_target, which GitHub refuses on a public "
                            "repository by default, so every such run ends in startup_failure (refused trigger)")
        elif trigger not in TRIGGERS:
            problems.append("the workflow is triggered by {0!r}, outside the contract's {1} (unlisted trigger)".format(
                trigger, sorted(TRIGGERS)))
    for trigger in sorted(TRIGGERS - set(triggers or [])):
        problems.append("the workflow has no {0!r} trigger, which the contract requires (missing trigger)".format(
            trigger))
    run_filter = triggers.get("workflow_run") if isinstance(triggers, dict) else None
    if "workflow_run" in (triggers or []) and run_filter != WORKFLOW_RUN:
        problems.append("the workflow_run trigger is not exactly {0} (workflow_run filter)".format(WORKFLOW_RUN))
    if PR_HEAD_RE.search(text):
        problems.append("the workflow names a pull-request head (pull-request head reference)")
    post_job = jobs["post"]
    if post_job.get("environment") != wme.STATUS_ENVIRONMENT:
        problems.append("`post` does not run in the {0} environment".format(wme.STATUS_ENVIRONMENT))
    if post_job.get("permissions") != POST_PERMISSIONS:
        problems.append("`post` permissions are not exactly {0} (permissions)".format(POST_PERMISSIONS))
    if "verdicts" not in ([post_job.get("needs")] if isinstance(post_job.get("needs"), str)
                          else post_job.get("needs") or []):
        problems.append("`post` does not need `verdicts`")
    for name, job in jobs.items():
        steps = _steps(job)
        if not any(s.get("uses") == GUARD for s in steps):
            problems.append("job `{0}` does not run the watch guard".format(name))
        for step in steps:
            uses = str(step.get("uses") or "")
            if uses.startswith("actions/checkout"):
                ref = str((step.get("with") or {}).get("ref") or "")
                if not ref:
                    problems.append("job `{0}` checks out without pinning the default branch".format(name))
                elif ref != DEFAULT_BRANCH_REF:
                    problems.append("job `{0}` checks out {1!r}, a pull-request ref or other than the default "
                                    "branch (pull-request ref)".format(name, ref))
            blob = json.dumps(step)
            if WRITE_RE.search(blob):
                problems.append("job `{0}` has a write call beyond the status: {1} (write call)".format(
                    name, WRITE_RE.search(blob).group(0)))
            if name != "post" and SECRET_RE.search(blob):
                problems.append("job `{0}` names the posting App's secret (outside the post job)".format(name))
        if name != "post" and SECRET_RE.search(json.dumps({k: v for k, v in job.items() if k != "steps"})):
            problems.append("job `{0}` names the posting App's secret (outside the post job)".format(name))
    return problems


REPORT_ARTIFACT = post.REPORT_ARTIFACT


def fail_loud_problems(doc):
    """Every way the status workflow (parsed) could fail quietly."""
    problems = []
    steps = _steps(((doc or {}).get("jobs") or {}).get("post"))
    runs = [str(s.get("run") or "") for s in steps]
    uses = [str(s.get("uses") or "") for s in steps]
    mint = next((i for i, u in enumerate(uses) if u.startswith("actions/create-github-app-token")), None)
    setup = next((i for i, r in enumerate(runs) if "wc_merge_evidence_post.py check-setup" in r), None)
    if setup is None or mint is None or setup > mint:
        problems.append("`post` does not check the App's settings by name before minting its token (setup check)")
    else:
        # The check needs only whether the key is set; its value must never
        # reach a run step (the token step is the one place it goes).
        named = [str(v) for v in (steps[setup].get("env") or {}).values()] + [runs[setup]]
        if not SETUP_KEY_TEST.match(str((steps[setup].get("env") or {}).get("APP_PRIVATE_KEY_SET") or "")) or any(
                "secrets." in text and not SETUP_KEY_TEST.match(text) for text in named):
            problems.append("the setup check is handed a secret's value, not only whether the App's key is set "
                            "(setup key exposure)")
    # A run stopped at the setup check or the token step is the one the owner
    # most needs a report for, so both write it and the upload covers both.
    explain = next((i for i, r in enumerate(runs) if "wc_merge_evidence_post.py explain-mint-failure" in r), None)
    for label, index in (("setup check", setup), ("token failure", explain)):
        if index is None or "--report post-report.json" not in runs[index]:
            problems.append("the {0} step writes no report, so that run has no artifact ({0} report)".format(label))
    poster = next((i for i, r in enumerate(runs) if "wc_merge_evidence_post.py --plan" in r), None)
    if poster is None or "--report post-report.json" not in runs[poster]:
        problems.append("the post step writes no report (report)")
    upload = next((s for s in steps if str(s.get("uses") or "").startswith("actions/upload-artifact")
                   and (s.get("with") or {}).get("name") == REPORT_ARTIFACT), None)
    if upload is None or "post-report.json" not in str((upload.get("with") or {}).get("path") or ""):
        problems.append("`post` does not upload post-report.json as {0} (report upload)".format(REPORT_ARTIFACT))
    elif "!cancelled()" not in str(upload.get("if") or "") or any(
            "steps.post.outcome == '{0}'".format(o) not in str(upload.get("if") or "")
            for o in ("success", "failure")):
        # Naming both outcomes, not only steps.post.outcome: a gate on one of
        # them alone drops the report of every run that ended the other way.
        problems.append("the report upload is not gated !cancelled() on the post step having run, passed "
                        "or failed, so a run would leave no report (report upload gating)")
    elif any(cond not in str(upload.get("if") or "") for cond in (
            "steps.setup.outcome == 'failure'", "steps.app-token.outcome == 'failure'")):
        problems.append("the report upload skips a run stopped at the setup check or the token step, so it "
                        "leaves no report (report upload on setup)")
    for name, job in ((doc or {}).get("jobs") or {}).items():
        # The job's own keys too: a job-level continue-on-error turns the
        # poster's exit 1 green as surely as a step-level one.
        if isinstance(job, dict):
            if job.get("continue-on-error") not in (None, False):
                problems.append("job `{0}` tolerates its own failure (job continue-on-error)".format(name))
            cond = str(job.get("if") or "")
            if "always()" in cond or ("success()" in cond and "failure()" in cond):
                problems.append("job `{0}` is gated always() (job always)".format(name))
        for step in _steps(job):
            label = step.get("name") or step.get("uses") or step.get("run")
            if step.get("continue-on-error") not in (None, False):
                problems.append("job `{0}` step {1!r} tolerates its own failure (continue-on-error)".format(name, label))
            cond = str(step.get("if") or "")
            if "always()" in cond or ("success()" in cond and "failure()" in cond):
                problems.append("job `{0}` step {1!r} is gated always() (always)".format(name, label))
    return problems


def check_fail_loud(text):
    doc = yaml.safe_load(text)
    found = fail_loud_problems(doc)
    for line in found:
        fail(line)
    if not found:
        ok("the status workflow checks the App's settings first, tolerates no failure and uploads its report")
    # Each check must catch its mutation, so none passes by checking nothing.
    mutations = [
        ("setup check", lambda d: d["jobs"]["post"]["steps"].__setitem__(slice(None), [
            st for st in d["jobs"]["post"]["steps"] if "check-setup" not in str(st.get("run") or "")])),
        ("setup key exposure", lambda d: [st["env"].__setitem__(
            "APP_PRIVATE_KEY_SET", "${{ secrets.WING_COMMANDER_MERGE_EVIDENCE_STATUS_APP_PRIVATE_KEY }}")
            for st in d["jobs"]["post"]["steps"] if "check-setup" in str(st.get("run") or "")]),
        ("report upload", lambda d: d["jobs"]["post"]["steps"].__setitem__(slice(None), [
            st for st in d["jobs"]["post"]["steps"] if (st.get("with") or {}).get("name") != REPORT_ARTIFACT])),
        ("continue-on-error", lambda d: d["jobs"]["post"]["steps"][-1].__setitem__("continue-on-error", True)),
        ("always", lambda d: d["jobs"]["verdicts"]["steps"][-1].__setitem__("if", "always()")),
        ("job continue-on-error", lambda d: d["jobs"]["post"].__setitem__("continue-on-error", True)),
        ("job always", lambda d: d["jobs"]["post"].__setitem__("if", "always()")),
        ("report", lambda d: [st.__setitem__("run", st["run"].replace(" --report post-report.json", ""))
                              for st in d["jobs"]["post"]["steps"]
                              if "--report post-report.json" in str(st.get("run") or "")]),
        ("setup check report", lambda d: [st.__setitem__("run", st["run"].replace(" --report post-report.json", ""))
                                          for st in d["jobs"]["post"]["steps"] if "check-setup" in str(st.get("run") or "")]),
        ("token failure report", lambda d: [st.__setitem__("run", st["run"].replace(" --report post-report.json", ""))
                                            for st in d["jobs"]["post"]["steps"]
                                            if "explain-mint-failure" in str(st.get("run") or "")]),
        ("report upload on setup", lambda d: [st.__setitem__("if", st["if"].replace(
            " || steps.setup.outcome == 'failure'", "")) for st in d["jobs"]["post"]["steps"]
            if (st.get("with") or {}).get("name") == REPORT_ARTIFACT]),
        ("report upload gating", lambda d: [st.pop("if") for st in d["jobs"]["post"]["steps"]
                                            if (st.get("with") or {}).get("name") == REPORT_ARTIFACT]),
    ] + [
        # Each still names !cancelled() and steps.post.outcome, but drops
        # the report of a post that ended the other way.
        ("report upload gating", lambda d, o=o: [
            st.__setitem__("if", "${{{{ !cancelled() && steps.post.outcome == '{0}' }}}}".format(o))
            for st in d["jobs"]["post"]["steps"] if (st.get("with") or {}).get("name") == REPORT_ARTIFACT])
        for o in ("success", "failure")
    ]
    for expect, mutate in mutations:
        mutated = yaml.safe_load(text)
        mutate(mutated)
        if not any("({0})".format(expect) in line for line in fail_loud_problems(mutated)):
            fail("fail-loud check {0!r} does not catch its own mutation".format(expect))


def check_real_workflow():
    with open(WORKFLOW, encoding="utf-8") as fh:
        text = fh.read()
    found = workflow_problems(text)
    for line in found:
        fail(line)
    if not found:
        ok("the status workflow holds the credential in `post` only and runs no pull-request code")
    doc = yaml.safe_load(text)
    # The App token is limited to commit statuses and the plan has a one-day life.
    token = [s for s in _steps(doc["jobs"]["post"]) if str(s.get("uses") or "").startswith(
        "actions/create-github-app-token")]
    if not token or (token[0].get("with") or {}).get("permission-statuses") != "write" \
            or any(k.startswith("permission-") and k != "permission-statuses" for k in (token[0].get("with") or {})):
        fail("the posting App token is not limited to `permission-statuses: write`")
    else:
        ok("the posting App's token is limited to commit statuses")
    if wme.STATUS_KILL_SWITCH not in text:
        fail("the workflow does not read the kill switch {0}".format(wme.STATUS_KILL_SWITCH))
    check_fail_loud(text)


def check_fixtures():
    with open(os.path.join(STATUS_FIXTURES, "good.yml"), encoding="utf-8") as fh:
        good = workflow_problems(fh.read())
    if good:
        fail("good.yml fixture must pass: {0}".format(good))
    else:
        ok("good.yml fixture passes")
    for name, expect in sorted(EXPECT.items()):
        with open(os.path.join(STATUS_FIXTURES, name), encoding="utf-8") as fh:
            found = workflow_problems(fh.read())
        if not any(expect in line for line in found):
            fail("fixture {0}: wanted a problem naming {1!r}, got {2}".format(name, expect, found))
        else:
            ok("fixture {0}: caught".format(name))


def _run_poster(entry, slug, token):
    """(exit code, gh calls) of the poster's main on a one-entry plan."""
    calls = []
    saved = {k: os.environ.get(k) for k in ("GH_TOKEN", "GITHUB_STEP_SUMMARY")}
    with tempfile.TemporaryDirectory() as tmp:
        plan = os.path.join(tmp, "post-plan.json")
        with open(plan, "w", encoding="utf-8") as fh:
            json.dump({"schema": 1, "entries": [entry]}, fh)
        os.environ["GH_TOKEN"] = token
        os.environ.pop("GITHUB_STEP_SUMMARY", None)
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                code = post.main(["--plan", plan, "--app-slug", slug, "--repo", "o/r"],
                                 gh=lambda args: calls.append(args) or "[]")
        finally:
            for key, value in saved.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value
    return code, calls


def check_poster():
    with open(os.path.join(POST_FIXTURES, "table.json"), encoding="utf-8") as fh:
        table = json.load(fh)
    for case in table["cases"]:
        calls = []
        entry = {"pr": 7, "head": table["head"], "outcome": case["outcome"], "first_unmet": "round_clean"}
        post.run_post([entry], table["slug"], lambda _pr: table["head"], lambda _sha, c=case: c["statuses"],
                      lambda sha, state, text: calls.append(state), log=lambda *_a: None)
        want = [case["post"]] if case["post"] else []
        if calls != want:
            fail("poster case {0}: posted {1}, expected {2}".format(case["name"], calls, want))
    if post.STATES != ("success", "failure"):
        fail("the poster may post a state other than success or failure: {0}".format(post.STATES))
    with open(os.path.join(POST_FIXTURES, "validation.json"), encoding="utf-8") as fh:
        validation = json.load(fh)
    for case in validation["cases"]:
        plan = json.loads(json.dumps(case["plan"]).replace('"H"', json.dumps(validation["head"])))
        entries, problems = post.validate_plan(plan)
        if (len(entries), len(problems)) != (case["kept"], case["skipped"]):
            fail("plan case {0}: kept {1} skipped {2}, expected {3}/{4}".format(
                case["name"], len(entries), len(problems), case["kept"], case["skipped"]))
    # An unreadable head or a refused post is a problem that fails the run;
    # a moved head is not.
    entry = {"pr": 7, "head": table["head"], "outcome": "pass", "first_unmet": None}

    def refuse(*_a):
        raise post.subprocess.CalledProcessError(1, "gh")
    actions = [post.run_post([entry], table["slug"], read, lambda _sha: [], send, log=lambda *_a: None)[0]["action"]
               for read, send in ((lambda _pr: None, lambda *a: None), (lambda _pr: "b" * 40, lambda *a: None),
                                  (lambda _pr: table["head"], refuse))]
    if actions != ["problem", "skipped: head moved", "problem"]:
        fail("the poster does not fail on an unreadable head or a refused post: {0}".format(actions))
    # With no App slug or no token the poster refuses before any call.
    for label, slug, token in (("an empty App slug", "", "t"), ("an empty token", table["slug"], "")):
        exit_code, calls = _run_poster(entry, slug, token)
        if exit_code != 1 or calls:
            fail("the poster does not refuse {0}: exit {1}, {2} gh call(s)".format(label, exit_code, len(calls)))
    if not failures:
        ok("the poster follows its table, validates the plan and fails on what it could not do")


def main():
    check_real_workflow()
    check_fixtures()
    check_poster()
    if failures:
        print("verify-merge-evidence-status: {0} problem(s)".format(failures))
        sys.exit(1)
    print("verify-merge-evidence-status: ok")


if __name__ == "__main__":
    main()

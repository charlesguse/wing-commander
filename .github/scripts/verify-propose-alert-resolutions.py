#!/usr/bin/env python3
"""Gate: propose-alert-resolutions.yml keeps its credential split (spec 150,
FR-010, FR-015, US4). Asserts, on the parsed workflow:
  - triggers are `schedule` and `workflow_dispatch` only (no pull-request,
    fork or outsider event), top-level `permissions: {}`;
  - exactly the six jobs, each with its exact permissions;
  - `agent` holds the model credential and no App/write token, runs under
    wing-commander-turn-ceiling at 40 turns and hands `--max-turns` the
    ceiling output;
  - `precondition` has no token, secret, id-token or `environment:`;
  - `publish` has no model credential and no agent step;
  - no fork checkout; `security-events: write` appears in no job here (it
    belongs to dismiss-decided-alerts.yml's `dismiss` job alone);
  - each job's script and the artifact name `alert-settled-classes`;
  - the failure fixtures under fixtures/alert-agent/ each trip the check
    they name, and the unit tests pass.
"""
from __future__ import annotations

import json
import os
import re
import sys
import unittest

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, "..", ".."))
WORKFLOW = os.path.join(ROOT, ".github", "workflows",
                        "propose-alert-resolutions.yml")
DISMISS = os.path.join(ROOT, ".github", "workflows",
                       "dismiss-decided-alerts.yml")
FIXTURES = os.path.join(HERE, "fixtures", "alert-agent")
TRIGGERS = {"schedule", "workflow_dispatch"}
JOBS = ["read", "select", "agent", "precondition", "publish", "record"]
PERMS = {
    "read": {"security-events": "read", "contents": "read"},
    "select": {"actions": "read", "pull-requests": "read",
               "contents": "read"},
    "agent": {"contents": "read"}, "precondition": {}, "publish": {}, "record": {}}
SCRIPTS = {"read": "alert_proposals_read.py",
           "select": "alert_proposals_select.py",
           "precondition": "alert_proposals_precondition.py",
           "publish": "alert_proposals_publish.py",
           "record": "alert_proposals_record.py"}
MODEL_SECRETS = ("CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY")
FORK = re.compile(r"head\.repo|github\.head_ref|refs/pull/|"
                  r"pull_request_target|workflow_run\.head_")
TESTS = ["test_alert_class", "test_alert_proposal", "test_alert_proposals_jobs",
         "test_verify_propose_alert_resolutions"]
# fixture file -> the check name it must trip
EXPECT = {
    "agent-write-token.yml": "agent-no-write-token",
    "publish-model-credential.yml": "publish-no-model-credential",
    "outsider-trigger.yml": "triggers",
    "precondition-token.yml": "precondition-no-credential",
}


def _text(obj):
    return json.dumps(obj, sort_keys=True)


def check_triggers(wf):
    on = wf.get("on", wf.get(True))
    problems = []
    if not isinstance(on, dict) or set(on) != TRIGGERS:
        problems.append("triggers")
    if "permissions" in wf and wf["permissions"] != {}:
        problems.append("top-permissions")
    return problems


def check_job(name, job, wf_text=""):
    """Problems (check names) for one job dict."""
    out, text = [], _text(job)
    if name in PERMS and job.get("permissions") != PERMS[name]:
        out.append("permissions-" + name)
    if "security-events" in text and name != "read" \
            and '"security-events": "write"' in text:
        out.append("security-events-write")
    if FORK.search(text):
        out.append("no-fork-checkout")
    if name == "agent":
        if "create-github-app-token" in text or "GH_TOKEN" in text \
                or re.search(r"secrets\.(?!CLAUDE_CODE_OAUTH_TOKEN|"
                             r"ANTHROPIC_API_KEY)", text) \
                or "WING_COMMANDER_APP" in text:
            out.append("agent-no-write-token")
        if "wing-commander-turn-ceiling" not in text \
                or "'40'" not in text.replace('"40"', "'40'") \
                or "outputs.ceiling" not in text or "--max-turns" not in text:
            out.append("turn-ceiling")
    if name == "precondition":
        if "secrets." in text or "id-token" in text \
                or "environment" in job or "github.token" in text \
                or "create-github-app-token" in text or "GH_TOKEN" in text:
            out.append("precondition-no-credential")
    if name == "publish":
        if any(s in text for s in MODEL_SECRETS) \
                or "claude-code-action" in text:
            out.append("publish-no-model-credential")
    if name == "record":
        # T-MF16: record runs whenever select succeeded, even when
        # precondition or publish failed or was skipped.
        cond = re.sub(r"\s+", " ", str(job.get("if", "")))
        if "!cancelled()" not in cond \
                or "needs.select.result == 'success'" not in cond \
                or "needs.publish.result" in cond \
                or "needs.precondition.result" in cond:
            out.append("record-gating")
        # The record step fails after writing the record when outcomes are
        # unreadable; its upload must still run.
        uploads = [s for s in job.get("steps") or []
                   if isinstance(s, dict) and (s.get("with") or {}).get(
                       "name") == "alert-settled-classes"]
        if uploads and not all("!cancelled()" in str(s.get("if", ""))
                               for s in uploads):
            out.append("record-gating")
    if name in SCRIPTS and SCRIPTS[name] not in text:
        out.append("script-" + name)
    return out


def check_workflow(wf):
    problems = check_triggers(wf)
    jobs = wf.get("jobs") or {}
    if list(jobs) != JOBS and set(jobs) != set(JOBS):
        problems.append("jobs")
    for name, job in jobs.items():
        problems += check_job(name, job)
    if "alert-settled-classes" not in _text(jobs):
        problems.append("settled-artifact-name")
    return problems


def load(path):
    with open(path, encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def fixture_problems(path):
    wf = load(path)
    problems = check_triggers(wf) if ("on" in wf or True in wf) else []
    for name, job in (wf.get("jobs") or {}).items():
        problems += check_job(name, job)
    return problems


def branch_gaps(branches, wf_text, read=None):
    """FR-016 branches with no exercising test or workflow step."""
    read = read or (lambda p: open(p, encoding="utf-8").read())
    gaps = []
    for branch, ref in sorted(branches.items()):
        if not ref:
            gaps.append(branch)
            continue
        if "test" in ref:
            fname, _, tname = ref["test"].partition("::")
            try:
                src = read(os.path.join(HERE, fname))
            except OSError:
                gaps.append(branch)
                continue
            if "def {0}(".format(tname) not in src:
                gaps.append(branch)
                continue
        if "workflow" in ref and ref["workflow"] not in wf_text:
            gaps.append(branch)
    return gaps


# The workflow indentation scanner's one home is wc_alert_location.py
# (CLAUDE.md "Shared logic has exactly one home"; T-MF19). A definition of
# any of these names, or of the step-item pattern, anywhere else in the
# precondition modules is a pasted copy.
SCANNER_HOME = "wc_alert_location.py"
SCANNER_DEFS = re.compile(
    r"^\s*def\s+(job_steps|find_step|resolve|_job_body|_step_starts|"
    r"_step_ident|_jobs_at)\s*\(|"
    r"re\.compile\(\s*r?[\"']\^\(\\s\*\)-\\s[\"']", re.M)


def scanner_copies(sources):
    """Paths in `{path: text}` that re-implement the scanner."""
    return sorted(p for p, text in sources.items()
                  if os.path.basename(p) != SCANNER_HOME
                  and SCANNER_DEFS.search(text))


def _precondition_sources():
    base = os.path.join(HERE, "preconditions")
    out = {}
    for name in sorted(os.listdir(base)):
        if name.endswith(".py"):
            with open(os.path.join(base, name), encoding="utf-8") as fh:
                out[os.path.join("preconditions", name)] = fh.read()
    return out


def check_branches(check):
    path = os.path.join(FIXTURES, "fr016-branches.json")
    with open(path, encoding="utf-8") as fh:
        branches = json.load(fh)
    wf_text = open(WORKFLOW, encoding="utf-8").read()
    gaps = branch_gaps(branches, wf_text)
    check("every FR-016 branch has a fixture", len(branches) >= 16 and not gaps,
          "missing: {0}".format(gaps))
    check("alert-settled-classes artifact is named in the workflow",
          "alert-settled-classes" in wf_text)
    scripts = [s for s in SCRIPTS.values()]
    missing = [s for s in scripts
               if not os.path.exists(os.path.join(HERE, s))]
    check("every job script exists", not missing, ", ".join(missing))


def main():
    failures = []

    def check(name, cond, detail=""):
        if cond:
            print("[ok] {0}".format(name))
        else:
            print("::error::verify-propose-alert-resolutions: {0} -- {1}"
                  .format(name, detail))
        if not cond:
            failures.append(name)

    wf = load(WORKFLOW)
    problems = check_workflow(wf)
    check("workflow shape and credential split", not problems,
          ", ".join(problems))
    dismiss = open(DISMISS, encoding="utf-8").read()
    check("security-events: write stays in the dismissal job",
          "security-events: write" in dismiss
          and "security-events: write" not in
          open(WORKFLOW, encoding="utf-8").read())
    for fname, want in sorted(EXPECT.items()):
        path = os.path.join(FIXTURES, fname)
        got = fixture_problems(path) if os.path.exists(path) else []
        check("fixture {0} trips {1}".format(fname, want), want in got,
              "got {0}".format(got))
    check_branches(check)
    copies = scanner_copies(_precondition_sources())
    check("the workflow scanner has one home ({0})".format(SCANNER_HOME),
          not copies, "re-implemented in: {0}".format(", ".join(copies)))
    sys.path.insert(0, HERE)
    suite = unittest.TestSuite()
    for mod in TESTS:
        if os.path.exists(os.path.join(HERE, mod + ".py")):
            suite.addTests(unittest.defaultTestLoader.loadTestsFromName(mod))
    res = unittest.TextTestRunner(verbosity=0).run(suite)
    check("unit tests", res.wasSuccessful(), "see output above")
    if failures:
        print("::error::verify-propose-alert-resolutions: {0} check(s) "
              "failed".format(len(failures)))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

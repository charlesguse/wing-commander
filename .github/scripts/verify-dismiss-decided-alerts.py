#!/usr/bin/env python3
"""The decided-alert dismissal path stays constrained (spec 138).

Four things, each of which can fail its subject (mutation-tested below):

  tests      test_dismiss_decided_alerts.py passes (every failure branch of
             dismiss_decided_alerts.py has a fixture, FR-015).
  workflow   dismiss-decided-alerts.yml: triggered by `schedule` and
             `workflow_dispatch` and nothing else (owner decision,
             2026-12-02); `permissions: {}` at workflow level and one job,
             whose permissions are exactly `contents: read` and
             `security-events: write`; no checkout of `workflow_run.head_*`
             or a pull-request ref; the script step is one call to the
             script and has no `continue-on-error`.
  register   .github/decided-alert-classes.json validates through the
             script's own validator.
  mutations  each workflow and register check fails on a broken copy.
"""
import json
import os
import re
import sys
import unittest

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, HERE)
import dismiss_decided_alerts as dda  # noqa: E402

WORKFLOW = os.path.join(ROOT, ".github", "workflows", "dismiss-decided-alerts.yml")
REGISTER = os.path.join(ROOT, ".github", "decided-alert-classes.json")
CALL = re.compile(r"^python3? \.github/scripts/dismiss_decided_alerts\.py$")
PERM = "security-events"
TRIGGERS = {"schedule", "workflow_dispatch"}
JOB_PERMISSIONS = {"contents": "read", "security-events": "write"}
HEAD_REF = re.compile(r"workflow_run\.head_|pull_request\.head|github\.head_ref|refs/pull/")

failures = []


def check(name, cond, detail=""):
    if cond:
        print("[ok] {0}".format(name))
    else:
        failures.append(name)
        print("::error::verify-dismiss-decided-alerts: {0} -- {1}".format(name, detail))


def workflow_problems(text):
    """Return a list of problems with the workflow text (empty = fine)."""
    out = []
    try:
        wf = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        return ["workflow does not parse: {0}".format(exc)]
    on = wf.get(True, wf.get("on")) or {}
    if isinstance(on, str):
        on = {on: None}
    elif isinstance(on, list):
        on = {name: None for name in on}
    for extra in sorted(set(on) - TRIGGERS):
        out.append("triggered by {0}; only {1} are allowed".format(
            extra, " and ".join(sorted(TRIGGERS))))
    for need in sorted(TRIGGERS - set(on)):
        out.append("missing trigger " + need)
    if "permissions" not in wf or wf.get("permissions") != {}:
        out.append("workflow-level permissions are not `{}`")
    jobs = wf.get("jobs") or {}
    if len(jobs) != 1:
        out.append("{0} jobs, want exactly one".format(len(jobs)))
    holders = [j for j, body in jobs.items()
               if isinstance(body.get("permissions"), dict)
               and body["permissions"].get(PERM) == "write"]
    if len(holders) != 1:
        out.append("{0}: write held by {1} jobs, want 1".format(PERM, len(holders)))
    for jid, body in jobs.items():
        if body.get("permissions") != JOB_PERMISSIONS:
            out.append("job {0} permissions are {1!r}, want exactly {2!r}".format(
                jid, body.get("permissions"), JOB_PERMISSIONS))
    if any(re.match(r"\s*(-\s+)?continue-on-error\s*:", line)
           for line in text.splitlines()):
        out.append("continue-on-error present")
    for jid, body in jobs.items():
        for step in body.get("steps") or []:
            ref = str((step.get("with") or {}).get("ref", ""))
            if HEAD_REF.search(ref):
                out.append("job {0} checks out {1}".format(jid, ref))
    for jid, body in jobs.items():
        if "refs/heads/main" not in str(body.get("if", "")):
            out.append("job {0} has no refs/heads/main guard".format(jid))
        for step in body.get("steps") or []:
            scanned = [str(step.get("run", ""))] + [
                str(v) for v in (step.get("with") or {}).values()]
            if any(HEAD_REF.search(s) for s in scanned):
                out.append("job {0} step mentions a pull-request head "
                           "reference".format(jid))
    calls = [s for j in jobs.values() for s in (j.get("steps") or [])
             if "dismiss_decided_alerts.py" in str(s.get("run", ""))]
    if len(calls) != 1 or not CALL.match(str(calls[0].get("run", "")).strip()):
        out.append("the script step is not a single call to the script")
    runs = [s for j in jobs.values() for s in (j.get("steps") or []) if "run" in s]
    if len(runs) != 1:
        out.append("{0} run steps, want only the script call".format(len(runs)))
    return out


def register_problems(text):
    try:
        data = json.loads(text)
    except ValueError as exc:
        return ["register is not JSON: {0}".format(exc)]
    if not isinstance(data, list):
        return ["register is not an array"]
    return [p["message"] for p in dda.validate_register(data)[1]]


def read(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def main():
    suite = unittest.defaultTestLoader.loadTestsFromName("test_dismiss_decided_alerts")
    result = unittest.TextTestRunner(verbosity=0).run(suite)
    check("fixture tests pass", result.wasSuccessful(),
          "{0} failures, {1} errors".format(len(result.failures), len(result.errors)))

    wf_text = read(WORKFLOW)
    check("workflow constraints hold", not workflow_problems(wf_text),
          "; ".join(workflow_problems(wf_text)))
    reg_text = read(REGISTER)
    check("register validates", not register_problems(reg_text),
          "; ".join(register_problems(reg_text)))

    job_tail = "    runs-on: ubuntu-latest\n"
    trigger_tail = "  workflow_dispatch: {}"
    job_perms = "      contents: read\n      security-events: write\n"
    # name: (mutated workflow text, the problem its own rule must report).
    # Matching the message means each mutation is caught by the rule it
    # tests, not by another rule it happens to trip.
    mutations = {
        "second job holding the permission": (wf_text + (
            "  other:\n    permissions:\n      security-events: write\n"
            "    runs-on: ubuntu-latest\n    steps:\n      - run: echo hi\n"),
            "held by 2 jobs"),
        "second job with no permissions": (wf_text + (
            "  other:\n    runs-on: ubuntu-latest\n    steps:\n"
            "      - uses: actions/checkout@v7\n"),
            "2 jobs, want exactly one"),
        "permission at workflow level": (wf_text.replace(
            "permissions: {}", "permissions:\n  security-events: write", 1),
            "workflow-level permissions are not"),
        "workflow-level read beside the job's": (wf_text.replace(
            "permissions: {}", "permissions:\n  actions: read", 1),
            "workflow-level permissions are not"),
        "no job holds the permission": (wf_text.replace(
            "      security-events: write\n", "      security-events: read\n"),
            "held by 0 jobs"),
        "actions: write in the job": (wf_text.replace(
            job_perms, "      actions: write\n" + job_perms),
            "job dismiss permissions are"),
        "contents: write in the job": (wf_text.replace(
            job_perms, "      contents: write\n      security-events: write\n"),
            "job dismiss permissions are"),
        "job permissions write-all": (wf_text.replace(
            "    permissions:\n" + job_perms, "    permissions: write-all\n"),
            "job dismiss permissions are"),
        "checkout of the run's head": (wf_text.replace(
            "ref: main", "ref: ${{ github.event.workflow_run.head_sha }}"),
            "checks out"),
        "ref guard removed": (wf_text.replace(
            "    if: github.ref == 'refs/heads/main'\n", ""),
            "no refs/heads/main guard"),
        "run step fetching a pull ref": (wf_text.replace(
            "run: python3 .github/scripts/dismiss_decided_alerts.py",
            "run: git fetch origin refs/pull/1/merge"),
            "mentions a pull-request head"),
        "pull_request trigger": (wf_text.replace(
            trigger_tail, trigger_tail + "\n  pull_request: {}"),
            "triggered by pull_request"),
        "workflow_run trigger": (wf_text.replace(
            trigger_tail, trigger_tail + "\n  workflow_run:\n"
            "    workflows: [\"lint · workflows\"]\n    types: [completed]"),
            "triggered by workflow_run"),
        "push trigger": (wf_text.replace(
            trigger_tail, trigger_tail + "\n  push: {}"),
            "triggered by push"),
        "dispatch trigger dropped": (wf_text.replace(trigger_tail + "\n", ""),
            "missing trigger workflow_dispatch"),
        "continue-on-error": (wf_text.replace(
            job_tail, job_tail + "    continue-on-error: true\n", 1),
            "continue-on-error present"),
        "inline logic in the run step": (wf_text.replace(
            "run: python3 .github/scripts/dismiss_decided_alerts.py",
            "run: |\n          python3 .github/scripts/dismiss_decided_alerts.py\n"
            "          gh api -X PATCH repos/x/code-scanning/alerts/1"),
            "not a single call"),
    }
    for name, (mutated, expected) in mutations.items():
        got = workflow_problems(mutated)
        check("workflow check fails on: " + name,
              mutated != wf_text and any(expected in g for g in got),
              "want a problem containing {0!r}, got {1!r}".format(expected, got))
    reg_mutations = {
        "bad reason": json.dumps([{"id": "a", "rule_id": "r", "precondition": ["true"],
                                   "reason": "x", "note": "a"}]),
        "unreadable": "{nope",
        "not an array": "{}",
    }
    for name, mutated in reg_mutations.items():
        check("register check fails on: " + name, bool(register_problems(mutated)))

    if failures:
        print("::error::verify-dismiss-decided-alerts: {0} check(s) failed".format(len(failures)))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

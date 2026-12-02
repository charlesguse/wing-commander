#!/usr/bin/env python3
"""The decided-alert dismissal path stays constrained (spec 138).

Four things, each of which can fail its subject (mutation-tested below):

  tests      test_dismiss_decided_alerts.py passes (every failure branch of
             dismiss_decided_alerts.py has a fixture, FR-015).
  workflow   dismiss-decided-alerts.yml: `security-events: write` is held by
             exactly one job and never at workflow level; no checkout of
             `workflow_run.head_*` or a pull-request ref; no pull_request
             trigger; the script step is one call to the script and has no
             `continue-on-error`.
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
    for bad in ("pull_request", "pull_request_target"):
        if bad in on:
            out.append("triggered by " + bad)
    for need in ("workflow_run", "schedule", "workflow_dispatch"):
        if need not in on:
            out.append("missing trigger " + need)
    top = wf.get("permissions") or {}
    if isinstance(top, dict) and top.get(PERM) == "write":
        out.append("{0}: write granted at workflow level".format(PERM))
    jobs = wf.get("jobs") or {}
    holders = [j for j, body in jobs.items()
               if ((body.get("permissions") or {}).get(PERM) == "write")]
    if len(holders) != 1:
        out.append("{0}: write held by {1} jobs, want 1".format(PERM, len(holders)))
    if "continue-on-error" in text:
        out.append("continue-on-error present")
    for jid, body in jobs.items():
        for step in body.get("steps") or []:
            ref = str((step.get("with") or {}).get("ref", ""))
            if HEAD_REF.search(ref):
                out.append("job {0} checks out {1}".format(jid, ref))
    if HEAD_REF.search(text.replace("refs/pull/", "")):
        out.append("workflow mentions a pull-request head reference")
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
    mutations = {
        "second job holding the permission": wf_text + (
            "  other:\n    permissions:\n      security-events: write\n"
            "    runs-on: ubuntu-latest\n    steps:\n      - run: echo hi\n"),
        "permission at workflow level": wf_text.replace(
            "permissions: {}", "permissions:\n  security-events: write", 1),
        "no job holds the permission": wf_text.replace(
            "      security-events: write\n", "      security-events: read\n"),
        "checkout of the run's head": wf_text.replace(
            "ref: main", "ref: ${{ github.event.workflow_run.head_sha }}"),
        "pull_request trigger": wf_text.replace(
            "  workflow_dispatch: {}", "  workflow_dispatch: {}\n  pull_request: {}"),
        "continue-on-error": wf_text.replace(
            job_tail, job_tail + "    continue-on-error: true\n", 1),
        "inline logic in the run step": wf_text.replace(
            "run: python3 .github/scripts/dismiss_decided_alerts.py",
            "run: |\n          python3 .github/scripts/dismiss_decided_alerts.py\n"
            "          gh api -X PATCH repos/x/code-scanning/alerts/1"),
    }
    for name, mutated in mutations.items():
        check("workflow check fails on: " + name,
              mutated != wf_text and bool(workflow_problems(mutated)))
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

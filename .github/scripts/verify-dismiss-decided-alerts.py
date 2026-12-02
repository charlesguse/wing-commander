#!/usr/bin/env python3
"""The decided-alert dismissal path stays constrained (spec 138).

Five things, each of which can fail its subject (mutation-tested below):

  tests      test_dismiss_decided_alerts.py passes (every failure branch of
             dismiss_decided_alerts.py has a fixture, FR-015).
  workflow   dismiss-decided-alerts.yml: triggered by `schedule` and
             `workflow_dispatch` and nothing else (owner decision,
             2026-12-02); `permissions: {}` at workflow level and one job,
             whose permissions are exactly `contents: read` and
             `security-events: write`; no checkout of `workflow_run.head_*`
             or a pull-request ref; the job refuses a run off the default
             branch with the shared wing-commander-watch-guard composite,
             after the checkout and before the script step, and carries no
             job-level `if:` (a skipped job writes no message); the script
             step is one call to the script and has no `continue-on-error`;
             every `env:` variable (workflow, job or step) that carries the
             token or a secret (Gate 152's names_credential) is named in
             the script's TOKEN_VARS; the job's timeout, and the script
             step's if it has one, leave room after RUN_BUDGET.
  token      dismiss_decided_alerts.py: every process launch (subprocess.*,
             os.system/popen/exec*/spawn*) outside Api._gh, the one `gh`
             call, passes `env=precondition_env()`, and TOKEN_VARS names
             GH_TOKEN and GITHUB_TOKEN, so a precondition never carries the
             job's token (owner decision, 2026-12-02). The fixture tests
             hold precondition_env's behaviour.
  register   .github/decided-alert-classes.json validates through the
             script's own validator, and lint-workflows.yml's pull_request
             paths: filter matches it, so a PR editing only the register
             runs this gate.
  mutations  each workflow and register check fails on a broken copy.
"""
import ast
import importlib.util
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
from wc_decided_alert_register import REGISTER_PATH  # noqa: E402

SCRIPT = os.path.join(HERE, "dismiss_decided_alerts.py")
WORKFLOW = os.path.join(ROOT, ".github", "workflows", "dismiss-decided-alerts.yml")
REGISTER = os.path.join(ROOT, *REGISTER_PATH.split("/"))
CALL = re.compile(r"^python3? \.github/scripts/dismiss_decided_alerts\.py$")
GUARD_USES = "./.github/actions/wing-commander-watch-guard"
GUARD_BRANCH = "${{ github.event.repository.default_branch }}"
PERM = "security-events"
TRIGGERS = {"schedule", "workflow_dispatch"}
JOB_PERMISSIONS = {"contents": "read", "security-events": "write"}
LINT = os.path.join(ROOT, ".github", "workflows", "lint-workflows.yml")
# The job's timeout leaves this much room after the script's run budget
# (dda.RUN_BUDGET) for startup, the checkout and the summary.
TIMEOUT_MARGIN = 5 * 60
REQUIRED_TOKEN_VARS = {"GH_TOKEN", "GITHUB_TOKEN"}
SUBPROCESS_LAUNCHERS = {"Popen", "run", "call", "check_call", "check_output",
                        "getoutput", "getstatusoutput"}
OS_LAUNCHER = re.compile(r"^(system|popen|exec\w*|spawn\w*|posix_spawn\w*|fork\w*)$")
# The one function allowed to launch without precondition_env(): the
# script's own `gh` call, which needs the token.
GH_CALLER = "_gh"
HEAD_REF = re.compile(r"workflow_run\.head_|pull_request\.head|github\.head_ref|refs/pull/")

failures = []


def check(name, cond, detail=""):
    if cond:
        print("[ok] {0}".format(name))
    else:
        failures.append(name)
        print("::error::verify-dismiss-decided-alerts: {0} -- {1}".format(name, detail))


def guard_problems(jid, body):
    """The refusal of a run off the default branch is the shared composite,
    after the checkout and before the script step, and nothing skips it."""
    out = []
    if "if" in body:
        out.append("job {0} has a job-level if: a skipped job writes no "
                   "refusal message".format(jid))
    steps = body.get("steps") or []
    at = [i for i, s in enumerate(steps) if s.get("uses") == GUARD_USES]
    if len(at) != 1:
        out.append("job {0} has {1} wing-commander-watch-guard refusal steps, "
                   "want 1".format(jid, len(at)))
        return out
    guard = steps[at[0]]
    script = [i for i, s in enumerate(steps)
              if "dismiss_decided_alerts.py" in str(s.get("run", ""))]
    if not script or at[0] > min(script):
        out.append("job {0} refusal does not run before the script step".format(jid))
    if not any(str(s.get("uses", "")).startswith("actions/checkout@")
               for s in steps[:at[0]]):
        out.append("job {0} refusal runs before the checkout the composite "
                   "needs".format(jid))
    if "if" in guard:
        out.append("job {0} refusal step has an if".format(jid))
    args = guard.get("with") or {}
    if str(args.get("default-branch", "")).strip() != GUARD_BRANCH:
        out.append("job {0} refusal does not pass the default branch".format(jid))
    if str(args.get("refuse-on", "every-run")) != "every-run":
        out.append("job {0} refusal is narrowed by refuse-on".format(jid))
    return out


def _gate_wiring():
    """verify-gate-wiring.py, the one home of the paths: glob matching."""
    spec = importlib.util.spec_from_file_location(
        "verify_gate_wiring", os.path.join(HERE, "verify-gate-wiring.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _credential_free():
    """Gate 152's credential matcher, the one home of what names a secret
    or the job token in workflow text."""
    spec = importlib.util.spec_from_file_location(
        "verify_gate_suite_credential_free",
        os.path.join(HERE, "verify-gate-suite-credential-free.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def register_trigger_problems(patterns):
    """patterns: lint-workflows.yml's pull_request paths (None: no filter,
    so every PR runs the suite). Read in order, as GitHub does: a later
    `!pattern` excludes what an earlier pattern included."""
    if patterns is None:
        return []
    included = False
    for p in patterns:
        p = str(p)
        if p.startswith("!"):
            if _gate_wiring()._pattern_matches(p[1:], REGISTER_PATH):
                included = False
        elif _gate_wiring()._pattern_matches(p, REGISTER_PATH):
            included = True
    if included:
        return []
    return ["no pattern in lint-workflows.yml's pull_request paths: filter "
            "matches the register, so a PR editing only the register does "
            "not run this gate"]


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
        minutes = body.get("timeout-minutes")
        if not isinstance(minutes, int) or \
                minutes * 60 < dda.RUN_BUDGET + TIMEOUT_MARGIN:
            out.append("job {0} timeout-minutes {1!r} leaves under {2} s "
                       "after the script's {3} s run budget".format(
                           jid, minutes, TIMEOUT_MARGIN, dda.RUN_BUDGET))
        for step in body.get("steps") or []:
            if "dismiss_decided_alerts.py" not in str(step.get("run", "")) \
                    or "timeout-minutes" not in step:
                continue
            minutes = step.get("timeout-minutes")
            if not isinstance(minutes, int) or \
                    minutes * 60 < dda.RUN_BUDGET + TIMEOUT_MARGIN:
                out.append("job {0} script step timeout-minutes {1!r} leaves "
                           "under {2} s after the script's {3} s run "
                           "budget".format(jid, minutes, TIMEOUT_MARGIN,
                                           dda.RUN_BUDGET))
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
        out.extend(guard_problems(jid, body))
        for step in body.get("steps") or []:
            scanned = [str(step.get("run", ""))] + [
                str(v) for v in (step.get("with") or {}).values()]
            if any(HEAD_REF.search(s) for s in scanned):
                out.append("job {0} step mentions a pull-request head "
                           "reference".format(jid))
    out.extend(token_env_problems(wf))
    calls = [s for j in jobs.values() for s in (j.get("steps") or [])
             if "dismiss_decided_alerts.py" in str(s.get("run", ""))]
    if len(calls) != 1 or not CALL.match(str(calls[0].get("run", "")).strip()):
        out.append("the script step is not a single call to the script")
    runs = [s for j in jobs.values() for s in (j.get("steps") or []) if "run" in s]
    if len(runs) != 1:
        out.append("{0} run steps, want only the script call".format(len(runs)))
    return out


def token_env_problems(wf):
    """Every env variable carrying the token or a secret is stripped from
    the precondition's environment (dda.TOKEN_VARS)."""
    names_credential = _credential_free().names_credential
    out = []
    blocks = [("workflow", wf.get("env"))]
    for jid, body in (wf.get("jobs") or {}).items():
        blocks.append(("job " + jid, body.get("env")))
        for i, step in enumerate(body.get("steps") or []):
            blocks.append(("job {0} step {1}".format(jid, i), step.get("env")))
    for where, env in blocks:
        if isinstance(env, str):
            out.append("{0} env is an expression; its variables cannot be "
                       "checked against TOKEN_VARS".format(where))
            continue
        for name, value in (env or {}).items():
            if names_credential(value) and name not in dda.TOKEN_VARS:
                out.append("{0} env {1} carries a credential and is not in "
                           "TOKEN_VARS, so a precondition would get it".format(
                               where, name))
    return out


def script_token_problems(source):
    """The precondition launch strips the token (see module docstring)."""
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        return ["script does not parse: {0}".format(exc)]
    out = []
    exempt = set()
    for fn in ast.walk(tree):
        if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)) \
                and fn.name == GH_CALLER:
            exempt.update(id(n) for n in ast.walk(fn))
    launches = []
    for n in ast.walk(tree):
        if not isinstance(n, ast.Call) or id(n) in exempt:
            continue
        attr = getattr(n.func, "attr", None)
        owner = getattr(getattr(n.func, "value", None), "id", None)
        if (attr in SUBPROCESS_LAUNCHERS and owner == "subprocess") or (
                attr and owner == "os" and OS_LAUNCHER.match(attr)) or (
                getattr(n.func, "id", None) in SUBPROCESS_LAUNCHERS):
            launches.append(n)
    if not any(getattr(n.func, "attr", getattr(n.func, "id", None)) == "Popen"
               for n in launches):
        out.append("no Popen call found: the precondition launch moved, so "
                   "this rule no longer sees it")
    for call in launches:
        env = [k.value for k in call.keywords if k.arg == "env"]
        if not (env and isinstance(env[0], ast.Call)
                and getattr(env[0].func, "id", None) == "precondition_env"):
            out.append("process launch on line {0} outside {1}() does not "
                       "pass env=precondition_env(), so what it runs inherits "
                       "the token".format(call.lineno, GH_CALLER))
    names = None
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
                getattr(t, "id", None) == "TOKEN_VARS" for t in node.targets):
            try:
                names = set(ast.literal_eval(node.value))
            except ValueError:
                names = None
    if names is None:
        out.append("TOKEN_VARS is not a literal tuple of names")
    elif not REQUIRED_TOKEN_VARS <= names:
        out.append("TOKEN_VARS lacks {0}".format(
            ", ".join(sorted(REQUIRED_TOKEN_VARS - names))))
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
    script_text = read(SCRIPT)
    check("precondition launch strips the token",
          not script_token_problems(script_text),
          "; ".join(script_token_problems(script_text)))
    script_mutations = {
        "env= dropped from the precondition Popen": (
            script_text.replace("env=precondition_env(),", "", 1),
            "does not pass env=precondition_env()"),
        "precondition env is the whole environment": (
            script_text.replace("env=precondition_env(),",
                                "env=dict(os.environ),", 1),
            "does not pass env=precondition_env()"),
        "a second launch path without the scrubbed env": (
            script_text.replace(
                "def _parse_ts(value):",
                "def quick_check(argv):\n"
                "    return subprocess.run(argv, cwd=REPO_ROOT).returncode\n\n\n"
                "def _parse_ts(value):", 1),
            "does not pass env=precondition_env()"),
        "os.system launch": (
            script_text.replace(
                "def _parse_ts(value):",
                "def quick_check(cmd):\n    return os.system(cmd)\n\n\n"
                "def _parse_ts(value):", 1),
            "does not pass env=precondition_env()"),
        "GITHUB_TOKEN dropped from TOKEN_VARS": (
            script_text.replace('"GH_TOKEN", "GITHUB_TOKEN", ', '"GH_TOKEN", ', 1),
            "TOKEN_VARS lacks GITHUB_TOKEN"),
    }
    for name, (mutated, expected) in script_mutations.items():
        got = script_token_problems(mutated)
        check("token check fails on: " + name,
              mutated != script_text and any(expected in g for g in got),
              "want a problem containing {0!r}, got {1!r}".format(expected, got))
    reg_text = read(REGISTER)
    check("register validates", not register_problems(reg_text),
          "; ".join(register_problems(reg_text)))
    patterns = _gate_wiring().pull_request_paths(LINT)
    check("a PR editing the register runs this gate",
          not register_trigger_problems(patterns),
          "; ".join(register_trigger_problems(patterns)))
    if patterns is not None:
        unmatched = [p for p in patterns
                     if not _gate_wiring()._pattern_matches(p, REGISTER_PATH)]
        check("trigger check fails on: the register's pattern removed",
              bool(register_trigger_problems(unmatched)))
        check("trigger check fails on: a later ! pattern excluding it",
              bool(register_trigger_problems(
                  list(patterns) + ["!.github/decided-*.json"])))
        check("trigger check passes: a ! pattern re-included later",
              not register_trigger_problems(
                  list(patterns) + ["!.github/*.json", ".github/*.json"]))

    job_tail = "    runs-on: ubuntu-latest\n"
    trigger_tail = "  workflow_dispatch: {}"
    job_perms = "      contents: read\n      security-events: write\n"
    # The whole refusal step, from its comment to the blank line after it.
    guard_step = wf_text[wf_text.index("      # No switch-value"):
                         wf_text.index("      - name: Dismiss")]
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
            "ref: ${{ github.event.repository.default_branch }}",
            "ref: ${{ github.event.workflow_run.head_sha }}"),
            "checks out"),
        "refusal step removed": (wf_text.replace(guard_step, ""),
            "refusal steps, want 1"),
        "refusal after the script step": (wf_text.replace(guard_step, "")
            + guard_step, "does not run before the script step"),
        "refusal before the checkout": (wf_text.replace(guard_step, "").replace(
            "    steps:\n", "    steps:\n" + guard_step.lstrip("\n"), 1),
            "before the checkout"),
        "refusal step skipped by an if": (wf_text.replace(
            "        uses: " + GUARD_USES + "\n",
            "        if: github.event_name == 'schedule'\n        uses: "
            + GUARD_USES + "\n"), "refusal step has an if"),
        "refusal without the default branch": (wf_text.replace(
            "          default-branch: " + GUARD_BRANCH + "\n",
            "          default-branch: ''\n"),
            "does not pass the default branch"),
        "refusal narrowed to a trigger it never sees": (wf_text.replace(
            "          default-branch: " + GUARD_BRANCH + "\n",
            "          default-branch: " + GUARD_BRANCH + "\n          refuse-on: never\n"),
            "narrowed by refuse-on"),
        "job-level main guard instead of the refusal": (wf_text.replace(
            guard_step, "").replace(job_tail,
            job_tail + "    if: github.ref == 'refs/heads/main'\n", 1),
            "has a job-level if"),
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
        "second run step beside the script call": (
            wf_text + "      - run: echo hi\n",
            "2 run steps, want only the script call"),
        "job timeout under the run budget": (wf_text.replace(
            "    timeout-minutes: 20\n", "    timeout-minutes: 15\n"),
            "leaves under"),
        "token under a name the script does not strip": (wf_text.replace(
            "          GH_TOKEN: ${{ github.token }}\n",
            "          GH_TOKEN: ${{ github.token }}\n"
            "          API_TOKEN: ${{ github.token }}\n"),
            "env API_TOKEN carries a credential"),
        "secret by bracket access": (wf_text.replace(
            "          GH_TOKEN: ${{ github.token }}\n",
            "          GH_TOKEN: ${{ github.token }}\n"
            "          API_KEY: ${{ secrets['PAT'] }}\n"),
            "env API_KEY carries a credential"),
        "every secret through toJSON": (wf_text.replace(
            "          GH_TOKEN: ${{ github.token }}\n",
            "          GH_TOKEN: ${{ github.token }}\n"
            "          ALL: ${{ toJSON(secrets) }}\n"),
            "env ALL carries a credential"),
        "token by bracket access": (wf_text.replace(
            "          GH_TOKEN: ${{ github.token }}\n",
            "          GH_TOKEN: ${{ github.token }}\n"
            "          T: ${{ github['token'] }}\n"),
            "env T carries a credential"),
        "script step timeout under the run budget": (wf_text.replace(
            "      - name: Dismiss decided alert classes\n",
            "      - name: Dismiss decided alert classes\n"
            "        timeout-minutes: 10\n"),
            "script step timeout-minutes 10"),
        "secret in the job env": (wf_text.replace(
            job_tail, job_tail + "    env:\n      PAT: ${{ secrets.PAT }}\n", 1),
            "job dismiss env PAT carries a credential"),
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

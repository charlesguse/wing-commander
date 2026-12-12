#!/usr/bin/env python3
"""The decided-alert dismissal path stays constrained (spec 138).

Six things, each of which can fail its subject (mutation-tested below):

  tests      test_dismiss_decided_alerts.py passes (every failure branch of
             both halves has a fixture, FR-015).
  workflow   dismiss-decided-alerts.yml: triggered by `schedule` and
             `workflow_dispatch` and nothing else (owner decision,
             2026-12-02); `permissions: {}` at workflow level; exactly the
             two jobs `preconditions` and `dismiss` (owner decision,
             2026-12-03), with exactly `contents: read` and
             `contents: read` + `security-events: write`, so only `dismiss`
             holds a write permission; `preconditions` is credential-free
             by Gate 152's own rule (credential_problems: no token, secret
             or id-token, no `environment:`, checkout without persisted
             credentials) and declares no `outputs:`, so the verdicts reach
             `dismiss` only as the artifact; `dismiss` needs
             `preconditions`; no job and no step carries an `if:` (a skipped
             job writes no message, and an always() would let `dismiss` run
             without verdicts); each job's only `run:` step is one call to
             its own half of the script, so `dismiss` runs no register
             command; `dismiss` downloads the verdicts under
             ${{ runner.temp }}, never into the checkout; no checkout of
             `workflow_run.head_*` or a pull-request ref; each job refuses
             a run off the default branch with the shared
             wing-commander-watch-guard composite, after the checkout and
             before its script step; no `continue-on-error`; each job's
             timeout leaves room after its half's time budget; each job's
             script step gets CHECKOUT_COMMIT from that job's own checkout
             (one, of the default branch by name, never github.sha, which a
             re-run keeps) step's `commit` output, so the verdicts are tied to the
             commit both halves read; the upload overwrites, so a "Re-run
             all jobs" can upload again.
  script     dismiss_decided_alerts.py (the dismissal half) launches no
             process outside Api._gh, which launches only `gh`; it does not
             import the preconditions half or name run_precondition; and
             neither half defines its own register reader or validator
             (wc_decided_alert_register is their one home).
  register   .github/decided-alert-classes.json validates through that
             validator, and lint-workflows.yml's pull_request paths: filter
             matches it, so a PR editing only the register runs this gate.
  docs       every pause switch the workflow reads (`vars.*_PAUSED`) has its
             row in docs/setup.md §3, where docs/reference.md "Keeping this
             current" puts a variable's meaning.
  mutations  each workflow, script and register check fails on a broken
             copy, with its own rule's message.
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
import decided_alert_preconditions as dap  # noqa: E402
import dismiss_decided_alerts as dda  # noqa: E402
import wc_decided_alert_register as register  # noqa: E402
from wc_decided_alert_register import REGISTER_PATH  # noqa: E402

DISMISS_SCRIPT = os.path.join(HERE, "dismiss_decided_alerts.py")
PRECONDITIONS_SCRIPT = os.path.join(HERE, "decided_alert_preconditions.py")
WORKFLOW = os.path.join(ROOT, ".github", "workflows", "dismiss-decided-alerts.yml")
REGISTER = os.path.join(ROOT, *REGISTER_PATH.split("/"))
GUARD_USES = "./.github/actions/wing-commander-watch-guard"
GUARD_SWITCH = "WING_COMMANDER_DECIDED_ALERTS_PAUSED"
GUARD_BRANCH = "${{ github.event.repository.default_branch }}"
TRIGGERS = {"schedule", "workflow_dispatch"}
LINT = os.path.join(ROOT, ".github", "workflows", "lint-workflows.yml")
SETUP = os.path.join(ROOT, "docs", "setup.md")
SWITCH_RE = re.compile(r"vars\.(WING_COMMANDER_[A-Z0-9_]+_PAUSED)\b")
# job -> (its exact permissions, the one call its run step makes, the time
# budget of the half it runs).
JOBS = {
    "preconditions": ({"contents": "read"},
                      re.compile(r"^python3? \.github/scripts/decided_alert_preconditions\.py$"),
                      dap.PRECONDITION_BUDGET),
    "dismiss": ({"contents": "read", "security-events": "write"},
                re.compile(r"^python3? \.github/scripts/dismiss_decided_alerts\.py$"),
                dda.DISMISS_BUDGET),
}
WRITER = "dismiss"
# Each job's timeout leaves this much room after its half's time budget
# for startup, the checkout, the artifact and the summary.
TIMEOUT_MARGIN = 5 * 60
DOWNLOAD = "actions/download-artifact@"
UPLOAD = "actions/upload-artifact@"
CHECKOUT = "actions/checkout@"
TEMP_PREFIX = "${{ runner.temp }}/"
SUBPROCESS_LAUNCHERS = {"Popen", "run", "call", "check_call", "check_output",
                        "getoutput", "getstatusoutput"}
OS_LAUNCHER = re.compile(r"^(system|popen|exec\w*|spawn\w*|posix_spawn\w*|fork\w*)$")
# The one place the dismissal half may launch a process: Api._gh, the `gh`
# call.
API_CLASS, GH_CALLER = "Api", "_gh"
PRECONDITIONS_MODULE = "decided_alert_preconditions"
RUNNER = "run_precondition"
REGISTER_READERS = {"read_register", "load_register", "validate_register",
                    "_entry_problems", "read_verdicts", "emit", "is_paused"}
HEAD_REF = re.compile(r"workflow_run\.head_|pull_request\.head|github\.head_ref|refs/pull/")

# Each suite runs under one gate only (T-MF29): the spec 150 alert-agent
# suites belong to verify-propose-alert-resolutions.py, which fails if a
# suite is listed here and there.
TEST_MODULES = ["test_dismiss_decided_alerts", "test_preconditions"]
LOCATION_LINE = "left unmatched by"

failures = []


def check(name, cond, detail=""):
    if cond:
        print("[ok] {0}".format(name))
    else:
        failures.append(name)
        print("::error::verify-dismiss-decided-alerts: {0} -- {1}".format(name, detail))


def _load(name, filename):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, filename))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _gate_wiring():
    """verify-gate-wiring.py, the one home of the paths: glob matching."""
    return _load("verify_gate_wiring", "verify-gate-wiring.py")


def _credential_free():
    """Gate 152, the one home of what makes a job credential-free."""
    return _load("verify_gate_suite_credential_free",
                 "verify-gate-suite-credential-free.py")


def _run_steps(body):
    return [s for s in (body.get("steps") or []) if "run" in s]


def guard_problems(jid, body):
    """The refusal of a run off the default branch is the shared composite,
    after the checkout and before the job's script step."""
    out = []
    steps = body.get("steps") or []
    at = [i for i, s in enumerate(steps) if s.get("uses") == GUARD_USES]
    if len(at) != 1:
        out.append("job {0} has {1} wing-commander-watch-guard refusal steps, "
                   "want 1".format(jid, len(at)))
        return out
    guard = steps[at[0]]
    script = [i for i, s in enumerate(steps) if "run" in s]
    if not script or at[0] > min(script):
        out.append("job {0} refusal does not run before the script step".format(jid))
    if not any(str(s.get("uses", "")).startswith("actions/checkout@")
               for s in steps[:at[0]]):
        out.append("job {0} refusal runs before the checkout the composite "
                   "needs".format(jid))
    args = guard.get("with") or {}
    if str(args.get("default-branch", "")).strip() != GUARD_BRANCH:
        out.append("job {0} refusal does not pass the default branch".format(jid))
    if str(args.get("refuse-on", "every-run")) != "every-run":
        out.append("job {0} refusal is narrowed by refuse-on".format(jid))
    if str(args.get("switch-name", "")).strip() != GUARD_SWITCH:
        out.append("job {0} refusal does not name the {1} switch".format(
            jid, GUARD_SWITCH))
    return out


def commit_problems(jid, body):
    """The job's script step reads CHECKOUT_COMMIT from the job's own
    checkout step, never from the event (a re-run keeps github.sha)."""
    steps = body.get("steps") or []
    checkouts = [s for s in steps
                 if str(s.get("uses", "")).startswith(CHECKOUT)]
    # main as it is when the job starts: a re-run keeps github.sha, so a
    # checkout of it would match a re-run's old verdicts.
    if len(checkouts) != 1 or str((checkouts[0].get("with") or {}).get(
            "ref", "")).strip() != GUARD_BRANCH:
        return ["job {0} does not check out the default branch by name, "
                "once".format(jid)]
    ids = [s.get("id") for s in checkouts]
    want = {"${{{{ steps.{0}.outputs.commit }}}}".format(i) for i in ids if i}
    for step in _run_steps(body):
        got = str((step.get("env") or {}).get("CHECKOUT_COMMIT", "")).strip()
        if got not in want:
            return ["job {0}'s script step does not take CHECKOUT_COMMIT "
                    "from its own checkout step's commit output".format(jid)]
    return []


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


def _timeout_problem(what, minutes, budget):
    if not isinstance(minutes, int) or isinstance(minutes, bool) or \
            minutes * 60 < budget + TIMEOUT_MARGIN:
        return ["{0} timeout-minutes {1!r} leaves under {2} s after its "
                "half's {3} s time budget".format(what, minutes, TIMEOUT_MARGIN,
                                                  budget)]
    return []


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
    if set(jobs) != set(JOBS):
        out.append("jobs are {0}, want exactly {1}".format(
            sorted(jobs), sorted(JOBS)))
    writers = sorted(j for j, body in jobs.items()
                     if not isinstance(body.get("permissions"), dict)
                     or any(str(v) not in ("read", "none")
                            for v in body["permissions"].values()))
    if writers != [WRITER]:
        out.append("write permission held by {0}, want only {1}".format(
            writers, WRITER))
    for jid, (perms, call, budget) in JOBS.items():
        body = jobs.get(jid)
        if not isinstance(body, dict):
            continue
        if body.get("permissions") != perms:
            out.append("job {0} permissions are {1!r}, want exactly {2!r}".format(
                jid, body.get("permissions"), perms))
        if "if" in body:
            out.append("job {0} has a job-level if: a skipped job writes no "
                       "message, and an always() runs past a failed "
                       "preconditions job".format(jid))
        for step in body.get("steps") or []:
            if "if" in step:
                out.append("job {0} step {1!r} has an if".format(
                    jid, step.get("name") or step.get("uses")))
        runs = _run_steps(body)
        if len(runs) != 1 or not call.match(str(runs[0].get("run", "")).strip()):
            out.append("job {0}'s run steps are not a single call to its own "
                       "script".format(jid))
        out.extend(_timeout_problem("job " + jid, body.get("timeout-minutes"),
                                    budget))
        for step in runs:
            if "timeout-minutes" in step:
                out.extend(_timeout_problem(
                    "job {0} script step".format(jid),
                    step.get("timeout-minutes"), budget))
        out.extend(guard_problems(jid, body))
        out.extend(commit_problems(jid, body))
    pre = jobs.get("preconditions")
    if isinstance(pre, dict):
        for p in _credential_free().credential_problems(
                "preconditions", pre, workflow_env=wf.get("env")):
            out.append("preconditions is not credential-free: " + p)
        if "outputs" in pre:
            out.append("preconditions declares outputs: the verdicts reach "
                       "dismiss only as the artifact")
        uploads = [s for s in pre.get("steps") or []
                   if str(s.get("uses", "")).startswith(UPLOAD)]
        if not uploads or any((s.get("with") or {}).get("overwrite") is not True
                              for s in uploads):
            out.append("preconditions uploads the verdicts without "
                       "overwrite: true, so a \"Re-run all jobs\" fails at "
                       "the upload")
    dis = jobs.get("dismiss")
    if isinstance(dis, dict):
        needs = dis.get("needs") or []
        needs = [needs] if isinstance(needs, str) else list(needs)
        if "preconditions" not in needs:
            out.append("dismiss does not need preconditions, so it can run "
                       "without verdicts")
        for step in dis.get("steps") or []:
            if str(step.get("uses", "")).startswith(DOWNLOAD):
                path = str((step.get("with") or {}).get("path", ""))
                if not path.startswith(TEMP_PREFIX):
                    out.append("dismiss downloads the verdicts to {0!r}, not "
                               "under {1}: an artifact could land in the "
                               "checkout".format(path, TEMP_PREFIX))
    if any(re.match(r"\s*(-\s+)?continue-on-error\s*:", line)
           for line in text.splitlines()):
        out.append("continue-on-error present")
    for jid, body in jobs.items():
        for step in (body or {}).get("steps") or []:
            ref = str((step.get("with") or {}).get("ref", ""))
            if HEAD_REF.search(ref):
                out.append("job {0} checks out {1}".format(jid, ref))
            scanned = [str(step.get("run", ""))] + [
                str(v) for v in (step.get("with") or {}).values()]
            if any(HEAD_REF.search(s) for s in scanned):
                out.append("job {0} step mentions a pull-request head "
                           "reference".format(jid))
    return out


def _is_launch(n):
    attr = getattr(n.func, "attr", None)
    owner = getattr(getattr(n.func, "value", None), "id", None)
    return (attr in SUBPROCESS_LAUNCHERS and owner == "subprocess") or (
        bool(attr) and owner == "os" and bool(OS_LAUNCHER.match(attr))) or (
        getattr(n.func, "id", None) in SUBPROCESS_LAUNCHERS)


def _gh_method(tree):
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == API_CLASS:
            for fn in node.body:
                if isinstance(fn, ast.FunctionDef) and fn.name == GH_CALLER:
                    return fn
    return None


def dismiss_script_problems(source):
    """The dismissal half runs no register command (module docstring)."""
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        return ["script does not parse: {0}".format(exc)]
    out = []
    gh = _gh_method(tree)
    inside = {id(n) for n in ast.walk(gh)} if gh else set()
    if gh is None:
        out.append("no {0}.{1}: the one `gh` call moved, so this rule no "
                   "longer sees it".format(API_CLASS, GH_CALLER))
    for n in ast.walk(tree):
        if isinstance(n, ast.Call) and _is_launch(n):
            if id(n) not in inside:
                out.append("process launch on line {0} outside {1}.{2}: the "
                           "dismissal half runs no register command".format(
                               n.lineno, API_CLASS, GH_CALLER))
            else:
                argv = n.args[0] if n.args else None
                first = argv.elts[0] if isinstance(argv, ast.List) and argv.elts else None
                if not (isinstance(first, ast.Constant) and first.value == "gh"):
                    out.append("{0}.{1} launches something other than `gh` on "
                               "line {2}".format(API_CLASS, GH_CALLER, n.lineno))
        if isinstance(n, (ast.Import, ast.ImportFrom)):
            names = [a.name for a in n.names] + [getattr(n, "module", None) or ""]
            if any(PRECONDITIONS_MODULE in (x or "") for x in names):
                out.append("line {0} imports the preconditions half".format(n.lineno))
        if (isinstance(n, ast.Name) and n.id == RUNNER) or (
                isinstance(n, ast.Attribute) and n.attr == RUNNER) or (
                isinstance(n, ast.alias) and n.name == RUNNER):
            out.append("line {0} names {1}".format(getattr(n, "lineno", "?"), RUNNER))
    return out


def shape_problems(source):
    """The dismissal half matches by location and says how many alerts of a
    registered rule matched no entry's location (spec 150)."""
    out = []
    if LOCATION_LINE not in source:
        out.append("summary has no location-unmatched count line")
    if "wc_alert_location" not in source:
        out.append("dismissal half does not use wc_alert_location")
    return out


def register_home_problems(sources):
    """Neither half defines its own register reader or validator."""
    out = []
    for name, source in sources.items():
        for n in ast.walk(ast.parse(source)):
            if isinstance(n, ast.FunctionDef) and n.name in REGISTER_READERS:
                out.append("{0} defines its own {1}(); import it from "
                           "wc_decided_alert_register".format(name, n.name))
    return out


def setup_problems(wf_text, setup_text):
    """Each pause switch the workflow reads has a row in setup.md §3."""
    switches = sorted(set(SWITCH_RE.findall(wf_text)))
    if not switches:
        return ["the workflow reads no WING_COMMANDER_*_PAUSED switch"]
    section = re.search(r"^## 3\. .*?(?=^## |\Z)", setup_text, re.M | re.S)
    rows = section.group(0).splitlines() if section else []
    return ["docs/setup.md §3 has no row for {0}".format(s) for s in switches
            if not any(r.startswith("| `{0}` |".format(s)) for r in rows)]


def register_problems(text):
    try:
        data = json.loads(text)
    except ValueError as exc:
        return ["register is not JSON: {0}".format(exc)]
    if not isinstance(data, list):
        return ["register is not an array"]
    return [p["message"] for p in register.validate_register(data)[1]]


def read(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def _expect(kind, fn, mutations, original):
    for name, (mutated, expected) in mutations.items():
        got = fn(mutated)
        check("{0} check fails on: {1}".format(kind, name),
              mutated != original and any(expected in g for g in got),
              "want a problem containing {0!r}, got {1!r}".format(expected, got))


def script_mutations(text):
    return {
        "a precondition run in the dismissal half": (text.replace(
            "def _parse_ts(value):",
            "def check_entry(entry):\n"
            "    return subprocess.run(entry[\"precondition\"]).returncode\n\n\n"
            "def _parse_ts(value):", 1), "process launch on line"),
        "os.system in the dismissal half": (text.replace(
            "def _parse_ts(value):",
            "def check_entry(cmd):\n    return os.system(cmd)\n\n\n"
            "def _parse_ts(value):", 1), "process launch on line"),
        "a module-level _gh helper outside Api": (text.replace(
            "def _parse_ts(value):",
            "def _gh(argv):\n    return subprocess.run(argv)\n\n\n"
            "def _parse_ts(value):", 1), "process launch on line"),
        "Api._gh launching its argument whole": (text.replace(
            'subprocess.run(["gh", *args]', "subprocess.run(list(args)", 1),
            "launches something other than `gh`"),
        "the preconditions half imported": (text.replace(
            "import argparse\n",
            "import argparse\nfrom decided_alert_preconditions import evaluate\n", 1),
            "imports the preconditions half"),
        "run_precondition named": (text.replace(
            "def _parse_ts(value):",
            "def check_entry(entry, runner=None):\n"
            "    return (runner or run_precondition)(entry[\"precondition\"])\n\n\n"
            "def _parse_ts(value):", 1), "names run_precondition"),
    }


def workflow_mutations(wf_text):
    job_tail = "    runs-on: ubuntu-latest\n    timeout-minutes: 15\n"
    pre_tail = "    runs-on: ubuntu-latest\n    timeout-minutes: 20\n"
    trigger_tail = "  workflow_dispatch: {}"
    dis_perms = "      contents: read\n      security-events: write\n"
    pre_perms = "  preconditions:\n    permissions:\n      contents: read\n"
    pre_run = "        run: python3 .github/scripts/decided_alert_preconditions.py\n"
    dis_run = "run: python3 .github/scripts/dismiss_decided_alerts.py"
    pre_env = "          VERDICTS_DIR: ${{ runner.temp }}/decided-alert-verdicts\n" \
              "          DECIDED_ALERTS_PAUSED"
    # The dismiss job's refusal step, from its comment to its blank line.
    guard_step = wf_text[wf_text.index("      # No switch-value -- see"):
                         wf_text.index("      # Into the runner's temp")]
    dis_job = wf_text[wf_text.index("  dismiss:\n"):]
    return {
        "a third job": (wf_text + (
            "  other:\n    permissions:\n      contents: read\n"
            "    runs-on: ubuntu-latest\n    steps:\n"
            "      - uses: actions/checkout@v7\n"),
            "jobs are ['dismiss', 'other', 'preconditions']"),
        "one job doing both halves": (wf_text.replace(dis_job, ""),
            "jobs are ['preconditions']"),
        "preconditions holding security-events: write": (wf_text.replace(
            pre_perms, pre_perms + "      security-events: write\n", 1),
            "write permission held by ['dismiss', 'preconditions']"),
        "preconditions holding id-token: write": (wf_text.replace(
            pre_perms, pre_perms + "      id-token: write\n", 1),
            "write permission held by ['dismiss', 'preconditions']"),
        "no job holding the write": (wf_text.replace(
            "      security-events: write\n", "      security-events: read\n"),
            "write permission held by []"),
        "permission at workflow level": (wf_text.replace(
            "permissions: {}", "permissions:\n  security-events: write", 1),
            "workflow-level permissions are not"),
        "workflow-level read beside the jobs'": (wf_text.replace(
            "permissions: {}", "permissions:\n  actions: read", 1),
            "workflow-level permissions are not"),
        "actions: read in dismiss": (wf_text.replace(
            dis_perms, "      actions: read\n" + dis_perms),
            "job dismiss permissions are"),
        "contents: write in dismiss": (wf_text.replace(
            dis_perms, "      contents: write\n      security-events: write\n"),
            "job dismiss permissions are"),
        "dismiss permissions write-all": (wf_text.replace(
            "    permissions:\n" + dis_perms, "    permissions: write-all\n"),
            "job dismiss permissions are"),
        "actions: read in preconditions": (wf_text.replace(
            pre_perms, pre_perms + "      actions: read\n", 1),
            "job preconditions permissions are"),
        "the token handed to a precondition": (wf_text.replace(
            pre_env, "          GH_TOKEN: ${{ github.token }}\n" + pre_env, 1),
            "preconditions is not credential-free: preconditions: step"),
        "a secret in the preconditions job env": (wf_text.replace(
            pre_tail, pre_tail + "    env:\n      PAT: ${{ secrets.PAT }}\n", 1),
            "preconditions is not credential-free: preconditions: names a credential"),
        "preconditions bound to an environment": (wf_text.replace(
            pre_tail, pre_tail + "    environment: release\n", 1),
            "preconditions is not credential-free: preconditions: binds an environment"),
        "preconditions checkout persisting the token": (wf_text.replace(
            "          persist-credentials: false\n", "", 1),
            "preconditions is not credential-free: preconditions: step"),
        "preconditions handing verdicts over as outputs": (wf_text.replace(
            pre_tail, pre_tail + "    outputs:\n"
            "      verdicts: ${{ steps.pre.outputs.verdicts }}\n", 1),
            "preconditions declares outputs"),
        "dismiss not needing preconditions": (wf_text.replace(
            "    needs: preconditions\n", ""),
            "dismiss does not need preconditions"),
        "dismiss running always()": (wf_text.replace(
            "    needs: preconditions\n",
            "    needs: preconditions\n    if: always()\n"),
            "job dismiss has a job-level if"),
        "dismiss script step running always()": (wf_text.replace(
            "      - name: Dismiss decided alert classes\n",
            "      - name: Dismiss decided alert classes\n"
            "        if: ${{ !cancelled() }}\n"),
            "step 'Dismiss decided alert classes' has an if"),
        "dismiss running the preconditions": (wf_text.replace(
            dis_run, "run: python3 .github/scripts/decided_alert_preconditions.py"),
            "job dismiss's run steps are not a single call"),
        "a register command in a dismiss run step": (wf_text.replace(
            dis_run, "run: |\n          python3 .github/scripts/dismiss_decided_alerts.py\n"
            "          jq -r '.[].precondition | join(\" \")' "
            ".github/decided-alert-classes.json | sh"),
            "job dismiss's run steps are not a single call"),
        "a second run step in dismiss": (wf_text + "      - run: echo hi\n",
            "job dismiss's run steps are not a single call"),
        "preconditions running the dismissal": (wf_text.replace(
            pre_run, "        run: python3 .github/scripts/dismiss_decided_alerts.py\n"),
            "job preconditions's run steps are not a single call"),
        "verdicts downloaded into the checkout": (wf_text.replace(
            "          path: ${{ runner.temp }}/decided-alert-verdicts\n\n",
            "          path: .\n\n"),
            "dismiss downloads the verdicts to '.'"),
        "checkout of the run's head": (wf_text.replace(
            "ref: ${{ github.event.repository.default_branch }}",
            "ref: ${{ github.event.workflow_run.head_sha }}", 1),
            "job preconditions checks out"),
        "dismiss checkout of the run's head": (wf_text.replace(
            dis_job, dis_job.replace(
                "ref: ${{ github.event.repository.default_branch }}",
                "ref: ${{ github.event.workflow_run.head_sha }}", 1)),
            "job dismiss checks out"),
        "refusal step removed": (wf_text.replace(guard_step, ""),
            "job dismiss has 0 wing-commander-watch-guard"),
        "refusal after the script step": (wf_text.replace(guard_step, "")
            + guard_step, "job dismiss refusal does not run before the script step"),
        "refusal before the checkout": (wf_text.replace(guard_step, "").replace(
            job_tail + "    steps:\n",
            job_tail + "    steps:\n" + guard_step, 1),
            "job dismiss refusal runs before the checkout"),
        "refusal step skipped by an if": (wf_text.replace(
            "        uses: " + GUARD_USES + "\n",
            "        if: github.event_name == 'schedule'\n        uses: "
            + GUARD_USES + "\n", 1), "step 'Refuse a run off the default branch' has an if"),
        "refusal without the default branch": (wf_text.replace(
            "          default-branch: " + GUARD_BRANCH + "\n",
            "          default-branch: ''\n", 1),
            "job preconditions refusal does not pass the default branch"),
        "refusal narrowed to a trigger it never sees": (wf_text.replace(
            "          default-branch: " + GUARD_BRANCH + "\n",
            "          default-branch: " + GUARD_BRANCH + "\n          refuse-on: never\n", 1),
            "narrowed by refuse-on"),
        "refusal naming another switch": (wf_text.replace(
            "          switch-name: " + GUARD_SWITCH + "\n",
            "          switch-name: WING_COMMANDER_PROOF_LIST_PAUSED\n", 1),
            "refusal does not name the " + GUARD_SWITCH + " switch"),
        "job-level main guard instead of the refusal": (wf_text.replace(
            guard_step, "").replace(job_tail,
            job_tail + "    if: github.ref == 'refs/heads/main'\n", 1),
            "job dismiss has a job-level if"),
        "run step fetching a pull ref": (wf_text.replace(
            dis_run, "run: git fetch origin refs/pull/1/merge"),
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
        "preconditions timeout under its budget": (wf_text.replace(
            pre_tail, pre_tail.replace("20", "15"), 1),
            "job preconditions timeout-minutes 15 leaves under"),
        "dismiss timeout under its budget": (wf_text.replace(
            job_tail, job_tail.replace("15", "10"), 1),
            "job dismiss timeout-minutes 10 leaves under"),
        "dismiss commit taken from the event": (wf_text.replace(
            dis_job, dis_job.replace(
                "CHECKOUT_COMMIT: ${{ steps.checkout.outputs.commit }}",
                "CHECKOUT_COMMIT: ${{ github.sha }}", 1)),
            "job dismiss's script step does not take CHECKOUT_COMMIT"),
        "preconditions commit dropped": (wf_text.replace(
            "          CHECKOUT_COMMIT: ${{ steps.checkout.outputs.commit }}\n",
            "", 1),
            "job preconditions's script step does not take CHECKOUT_COMMIT"),
        "dismiss checkout without its id": (wf_text.replace(
            dis_job, dis_job.replace("        id: checkout\n", "", 1)),
            "job dismiss's script step does not take CHECKOUT_COMMIT"),
        "both checkouts pinned to the event's commit": (wf_text.replace(
            "ref: ${{ github.event.repository.default_branch }}",
            "ref: ${{ github.sha }}"),
            "job preconditions does not check out the default branch"),
        "upload without overwrite": (wf_text.replace(
            "          overwrite: true\n", "", 1),
            "uploads the verdicts without overwrite: true"),
        "dismiss script step timeout under its budget": (wf_text.replace(
            "      - name: Dismiss decided alert classes\n",
            "      - name: Dismiss decided alert classes\n"
            "        timeout-minutes: 5\n"),
            "job dismiss script step timeout-minutes 5"),
    }


def main():
    suite = unittest.defaultTestLoader.loadTestsFromNames(TEST_MODULES)
    result = unittest.TextTestRunner(verbosity=0).run(suite)
    check("fixture tests pass", result.wasSuccessful(),
          "{0} failures, {1} errors".format(len(result.failures), len(result.errors)))

    wf_text = read(WORKFLOW)
    check("workflow constraints hold", not workflow_problems(wf_text),
          "; ".join(workflow_problems(wf_text)))
    dismiss_text = read(DISMISS_SCRIPT)
    check("the dismissal half runs no register command",
          not dismiss_script_problems(dismiss_text),
          "; ".join(dismiss_script_problems(dismiss_text)))
    check("dismissal summary reports the location-unmatched count and "
          "matches through the location resolver",
          not shape_problems(dismiss_text), "; ".join(shape_problems(dismiss_text)))
    check("shape check fails on: the location-unmatched line removed",
          any("location-unmatched" in p for p in shape_problems(
              dismiss_text.replace(LOCATION_LINE, "unmatched"))))
    check("shape check fails on: the location resolver not used",
          any("wc_alert_location" in p for p in shape_problems(
              dismiss_text.replace("wc_alert_location", "wc_alert_loc"))))
    sources = {"dismiss_decided_alerts.py": dismiss_text,
               "decided_alert_preconditions.py": read(PRECONDITIONS_SCRIPT)}
    check("neither half has its own register reader",
          not register_home_problems(sources),
          "; ".join(register_home_problems(sources)))
    check("register-home check fails on: a validator copied into a half",
          any("defines its own validate_register()" in p
              for p in register_home_problems(dict(sources, **{
                  "dismiss_decided_alerts.py": dismiss_text
                  + "\n\ndef validate_register(data):\n    return data, []\n"}))))
    _expect("script", dismiss_script_problems, script_mutations(dismiss_text),
            dismiss_text)
    setup_text = read(SETUP)
    check("setup.md lists the pause switch",
          not setup_problems(wf_text, setup_text),
          "; ".join(setup_problems(wf_text, setup_text)))
    row = next((ln for ln in setup_text.splitlines(True)
                if ln.startswith("| `WING_COMMANDER_DECIDED_ALERTS_PAUSED` |")),
               None)
    check("setup check fails on: the switch's row removed",
          row is not None and any(
              "no row for WING_COMMANDER_DECIDED_ALERTS_PAUSED" in p
              for p in setup_problems(wf_text, setup_text.replace(row, ""))))
    check("setup check fails on: the row moved out of section 3",
          row is not None and any(
              "no row for" in p for p in setup_problems(
                  wf_text, setup_text.replace(row, "") + "\n" + row)))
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

    # Matching the message means each mutation is caught by the rule it
    # tests, not by another rule it happens to trip.
    _expect("workflow", workflow_problems, workflow_mutations(wf_text), wf_text)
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

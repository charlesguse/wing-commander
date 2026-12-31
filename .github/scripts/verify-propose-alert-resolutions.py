#!/usr/bin/env python3
"""Gate: propose-alert-resolutions.yml keeps its credential split (spec 150,
FR-010, FR-015, US4). Asserts, on the parsed workflow:
  - triggers are `schedule` and `workflow_dispatch` only (no pull-request,
    fork or outsider event), top-level `permissions: {}`;
  - exactly the seven jobs, each with its exact permissions; a job that
    checks out or runs `git fetch` holds `contents: read`, one that does
    neither holds no contents scope, and none holds more than that beyond
    read's and select's API scopes (T-MF160);
  - `agent` holds the model credential and no App/write token, runs under
    wing-commander-turn-ceiling at 40 turns and hands `--max-turns` the
    ceiling output; its Read is scoped to the workspace, Grep and Glob have
    no allow rule, /proc, /sys and /dev are denied and the agent step pins
    `--permission-mode default` (T-MF63); its one file allowance, its
    prompt and its proposal upload read one step output (T-MF94/95), and
    the proposal is uploaded only after a healthy agent run (FR-012b);
  - `precondition` has no token, secret, id-token or `environment:`, and
    writes no verdict (it only plans the sandbox);
  - `sandbox` (T-MF123 to T-MF125) has permissions `contents: read` alone
    (T-MF160), no secret, no step naming a token, no cache or
    actions/checkout; runs the untrusted script in exactly one
    step, with an id, as its last step; uploads nothing; and its outputs
    derive only from that step's outcome/conclusion, one per slot; that
    step is one `docker run` with exactly the confinement options, the
    checkout as its only (read-only) mount, no env or continue-on-error,
    and a literal `<name>:<tag>@sha256:<64 hex>` image (T-MF146/147/157);
  - `publish` has no model credential and no agent step, reads verdicts
    only from `needs.sandbox.outputs` bound to the precondition matrix (no
    verdicts file anywhere, T-MF126), and does not require a successful
    precondition or sandbox job (T-MF130); checks out the sandbox's base
    commit and hands it to its script (T-MF142);
  - every artifact a trusted job consumes has its sha256 in the producing
    job's outputs and is handed to the consumer's script (T-MF148/149);
    no job that runs untrusted code uploads an artifact (T-MF150); a job
    that mints an App token runs the watch guard first and gates the mint
    on the kill switch (T-MF154); select's previous-record fetch swallows
    no failure and select reads its status (T-MF151); read runs the
    register's preconditions in one token-free step before it groups, and
    reads those verdicts (T-MF162);
  - no fork checkout; `security-events: write` appears in no job here (it
    belongs to dismiss-decided-alerts.yml's `dismiss` job alone);
  - each job's script and the artifact name `alert-settled-classes`;
  - the header comment names each job's permissions (T-MF144);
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
JOBS = ["read", "select", "agent", "precondition", "sandbox", "publish",
        "record"]
PERMS = {
    "read": {"security-events": "read", "contents": "read"},
    "select": {"actions": "read", "pull-requests": "read",
               "contents": "read"},
    "agent": {"contents": "read"}, "precondition": {"contents": "read"},
    "sandbox": {"contents": "read"}, "publish": {"contents": "read"},
    "record": {"contents": "read"}}
# T-MF160: the scopes a job may hold beyond the `contents: read` its
# checkout or fetch needs, for the API calls its own scripts make. Every
# other job holds `contents: read` when it checks out or fetches and
# nothing at all when it does neither.
API_SCOPES = {"read": {"security-events": "read"},
              "select": {"actions": "read", "pull-requests": "read"}}
SCRIPTS = {"read": "alert_proposals_read.py",
           "select": "alert_proposals_select.py",
           "precondition": "alert_proposals_precondition.py",
           "sandbox": "alert_proposals_precondition.py",
           "publish": "alert_proposals_publish.py",
           "record": "alert_proposals_record.py"}
MODEL_SECRETS = ("CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY")
FORK = re.compile(r"head\.repo|github\.head_ref|refs/pull/|"
                  r"pull_request_target|workflow_run\.head_")
TESTS = ["test_alert_class", "test_alert_proposal", "test_alert_proposals_jobs",
         "test_verify_propose_alert_resolutions", "test_wc_alert_location"]
# fixture file -> the check name it must trip
EXPECT = {
    "agent-write-token.yml": "agent-no-write-token",
    "agent-unscoped-read.yml": "agent-tool-scope",
    "agent-proposal-path-split.yml": "agent-proposal-path",
    "publish-model-credential.yml": "publish-no-model-credential",
    "outsider-trigger.yml": "triggers",
    "precondition-token.yml": "precondition-no-credential",
    "precondition-timeout.yml": "precondition-timeout",
    "sandbox-token.yml": "sandbox-no-credential",
    "sandbox-verdict-file.yml": "sandbox-verdict-from-outcome",
    "publish-verdicts-file.yml": "publish-verdict-source",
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


# Room a job needs after its script's worst case: startup, the checkout
# and the artifacts.
TIMEOUT_MARGIN = 5 * 60


def precondition_worst_case():
    """Seconds the precondition (plan) job's script can take: its git
    calls, each bounded (alert_proposals_precondition.PLAN_WORST)."""
    sys.path.insert(0, HERE)
    import alert_proposals_precondition as pc
    return pc.PLAN_WORST


def sandbox_worst_case():
    """Seconds a sandbox leg's untrusted step can take: one precondition
    under its own timeout."""
    sys.path.insert(0, HERE)
    import alert_proposals_precondition as pc
    return pc.RUN_TIMEOUT


def timeout_problem(minutes, worst=None):
    """True when `minutes` does not cover the worst case plus the margin."""
    worst = precondition_worst_case() if worst is None else worst
    return not isinstance(minutes, int) or isinstance(minutes, bool) or \
        minutes * 60 < worst + TIMEOUT_MARGIN


# T-MF123/T-MF124: the sandbox's untrusted step, by its `run:` text.
UNTRUSTED_RUN = "alert_proposals_precondition.py run"
_OUTCOME_REF = re.compile(r"steps\.([A-Za-z0-9_-]+)\.(outcome|conclusion)\b")
_ANY_STEP_REF = re.compile(r"steps\.([A-Za-z0-9_-]+)\.([A-Za-z0-9_-]+)")
_LEG_OUTPUT = re.compile(r"^v([0-9])$")
_SLOT_GUARD = re.compile(r"matrix\.p\.slot\s*==\s*([0-9])\b")


def _fetches(job):
    """True when a step of `job` checks out the repository or runs
    `git fetch`."""
    return any(str(s.get("uses", "")).startswith("actions/checkout")
               or re.search(r"\bgit\s+fetch\b", str(s.get("run", "")))
               for s in _steps(job))


def contents_read_gaps(jobs):
    """T-MF160: names of jobs whose permissions are not exactly what they
    need. A job that checks out or fetches holds `contents: read` (plus
    only its API_SCOPES); a job that does neither holds no contents scope
    (only its API_SCOPES, so `{}` for most). A job with no `permissions:`
    inherits the top-level `{}`."""
    out = []
    for name, job in (jobs or {}).items():
        if not isinstance(job, dict):
            continue
        perms = job.get("permissions", {})
        want = dict(API_SCOPES.get(name, {}))
        if _fetches(job):
            want["contents"] = "read"
        if perms != want:
            out.append(name)
    return out


def sandbox_credential_ok(job):
    """True when the sandbox job holds nothing worth taking: permissions
    `contents: read` alone (for its fetch, T-MF160) and no step that names
    a token; no secret, id-token, environment, cache, App token or
    actions/checkout (whose post step would run after the untrusted
    one)."""
    text = _text(job)
    return (job.get("permissions") == {"contents": "read"}
            and "environment" not in job
            and not any(s in text for s in (
                "secrets.", "github.token", "GH_TOKEN", "GITHUB_TOKEN",
                "id-token", "create-github-app-token", "actions/cache",
                "actions/checkout", '"cache"', "cache-dependency")))


def sandbox_untrusted_ok(job):
    """True when the untrusted script runs in exactly one step, with an
    id, as the job's LAST step (so nothing after it uploads or writes an
    output); no step uploads anything; and every job output is built only
    from that step's outcome/conclusion and the leg's own matrix values,
    one output per slot, each guarded by its own slot (T-MF124)."""
    steps = [s for s in job.get("steps") or [] if isinstance(s, dict)]
    runs = [i for i, s in enumerate(steps)
            if UNTRUSTED_RUN in str(s.get("run", ""))]
    if len(runs) != 1 or runs[0] != len(steps) - 1:
        return False
    sid = steps[runs[0]].get("id")
    if not sid:
        return False
    if any("upload-artifact" in str(s.get("uses", "")) for s in steps):
        return False
    outputs = job.get("outputs") or {}
    if not outputs:
        return False
    for name, value in outputs.items():
        value, m = str(value), _LEG_OUTPUT.match(str(name))
        if not m or _SLOT_GUARD.findall(value) != [m.group(1)]:
            return False
        refs = _ANY_STEP_REF.findall(value)
        if not refs or any(r != (sid, "outcome") and r != (sid, "conclusion")
                           for r in refs):
            return False
        if "needs." in value or "env." in value or "fromJSON" in value:
            return False
    return True


# T-MF146/T-MF147/T-MF157: the untrusted step is one `docker run` with
# exactly these options (an allowlist: anything else -- -e, --env-file, a
# second mount, --privileged, --pid, --cap-add -- fails), the checkout
# mounted read-only as the only mount, and an image written as one literal
# `<name>:<tag>@sha256:<64 hex>` (never from vars./env./inputs.).
CONTAINER_OPTS = {"--rm": None, "--network": "none", "--user": "65534:65534",
                  "--read-only": None, "--cap-drop": "ALL",
                  "--security-opt": "no-new-privileges",
                  "--pids-limit": "256", "--tmpfs": "/tmp",
                  "--mount": "type=bind,src=$PWD,dst=/work,readonly",
                  "--workdir": "/work"}
PINNED_IMAGE = re.compile(r"^[a-z0-9][a-z0-9._/-]*:[A-Za-z0-9._-]+"
                          r"@sha256:[0-9a-f]{64}$")
_SWALLOW = re.compile(r"\|\||&&|;|\||\bset\s+\+e\b|\bexit\b|`|\$\(")


def container_image(run_text):
    """The image of the sandbox's one `docker run`, or None when the run
    text is not exactly that command with exactly CONTAINER_OPTS, each
    once with its value, followed by the image and the untrusted script."""
    import shlex
    text = str(run_text).strip()
    if "\n" in text or "${{" in text or _SWALLOW.search(text):
        return None
    try:
        toks = shlex.split(text)
    except ValueError:
        return None
    if toks[:2] != ["docker", "run"]:
        return None
    seen, i = {}, 2
    while i < len(toks) and toks[i].startswith("-"):
        opt = toks[i]
        if opt not in CONTAINER_OPTS or opt in seen:
            return None
        want = CONTAINER_OPTS[opt]
        if want is None:
            seen[opt] = None
            i += 1
            continue
        if i + 1 >= len(toks) or toks[i + 1] != want:
            return None
        seen[opt] = want
        i += 2
    if set(seen) != set(CONTAINER_OPTS) or i >= len(toks):
        return None
    image = toks[i]
    rest = " ".join(toks[i + 1:])
    if not PINNED_IMAGE.match(image) or UNTRUSTED_RUN not in rest:
        return None
    return image


def sandbox_container_ok(job):
    """True when the sandbox's untrusted step is the pinned container run,
    takes no env and cannot swallow its exit code (continue-on-error),
    so its outcome is the container's exit status (T-MF147); and the argv
    file prepare writes is the one the container is handed, inside the
    mounted checkout."""
    steps = _steps(job)
    runs = [s for s in steps if UNTRUSTED_RUN in str(s.get("run", ""))]
    if len(runs) != 1:
        return False
    step = runs[0]
    if "env" in step or "continue-on-error" in step \
            or "working-directory" in step \
            or container_image(step.get("run", "")) is None:
        return False
    tail = str(step["run"]).split(UNTRUSTED_RUN, 1)[1].split()
    if len(tail) != 1 or "/" in tail[0]:
        return False
    preps = [s for s in steps
             if "alert_proposals_precondition.py prepare" in
             str(s.get("run", ""))]
    return len(preps) == 1 and _flat((preps[0].get("env") or {}).get(
        "ARGV_FILE", "")) == _flat("${{ github.workspace }}/" + tail[0])


def publish_source_ok(job, wf_text=""):
    """True when publish reads verdicts only from the sandbox job's outputs
    bound to the precondition job's matrix, and no verdicts file exists in
    the workflow (T-MF126)."""
    text = _text(job)
    return ("needs.sandbox.outputs" in text
            and "needs.precondition.outputs.matrix" in text
            and "precondition-verdicts" not in text
            and "precondition-verdicts" not in wf_text
            and "VERDICTS_DIR" not in text and "CHECKOUT_COMMIT" not in text)


def publish_gating_ok(job):
    """True when publish runs whenever select succeeded (T-MF130): it never
    requires a successful precondition or sandbox job."""
    cond = re.sub(r"\s+", " ", str(job.get("if", "")))
    return ("!cancelled()" in cond
            and "needs.select.result == 'success'" in cond
            and "needs.precondition.result" not in cond
            and "needs.sandbox.result" not in cond)


def publish_base_ok(job):
    """True when publish checks out the commit the sandbox ran on (the
    precondition job's `base` output) and hands that same commit to its
    script as SANDBOX_BASE, which refuses a register entry from any other
    HEAD (T-MF142).

    T-MF145: that commit is checked out into its own path, named to the
    script as BASE_DIR; `.` stays a checkout of the default branch made
    before any local `uses: ./` step, so local actions and the script
    never resolve from the sandbox base."""
    steps = [s for s in job.get("steps") or [] if isinstance(s, dict)]
    want = "needs.precondition.outputs.base"
    trusted, based = [], []
    for i, s in enumerate(steps):
        if not str(s.get("uses", "")).startswith("actions/checkout"):
            continue
        w = s.get("with") or {}
        ref, path = str(w.get("ref", "")), str(w.get("path", "")).strip()
        if want in ref:
            based.append((i, path))
        elif path in ("", ".") and re.fullmatch(
                r"\$\{\{\s*github\.event\.repository\.default_branch\s*\}\}",
                ref.strip()):
            trusted.append(i)
        else:
            return False
    if len(trusted) != 1 or len(based) != 1:
        return False
    base_path = based[0][1]
    if base_path in ("", ".") or base_path.startswith(("/", "..")):
        return False
    local = [i for i, s in enumerate(steps)
             if str(s.get("uses", "")).startswith("./")]
    if any(i < trusted[0] for i in local):
        return False
    runs = [s for s in steps if SCRIPTS["publish"] in str(s.get("run", ""))]
    if len(runs) != 1:
        return False
    env = runs[0].get("env") or {}
    sandbox_base = str(env.get("SANDBOX_BASE", "")).strip()
    base_dir = str(env.get("BASE_DIR", "")).strip()
    return (re.fullmatch(r"\$\{\{\s*" + re.escape(want) + r"\s*\}\}",
                         sandbox_base) is not None
            and "working-directory" not in runs[0]
            and base_dir.rstrip("/").endswith("/" + base_path.strip("/")))


def _steps(job):
    return [s for s in job.get("steps") or [] if isinstance(s, dict)]


def _flat(value):
    return re.sub(r"\s+", "", str(value))


DIGEST_SCRIPT = "alert_artifact_digest.py"


def _digest_output_ok(job, name):
    """True when job output `name` is `steps.<id>.outputs.<name>` of a step
    that runs the digest script."""
    m = re.fullmatch(r"\$\{\{steps\.([A-Za-z0-9_-]+)\.outputs\." +
                     re.escape(name) + r"\}\}",
                     _flat((job.get("outputs") or {}).get(name, "")))
    return bool(m) and any(
        s.get("id") == m.group(1) and DIGEST_SCRIPT in str(s.get("run", ""))
        and name + "=" in str(s.get("run", "")) for s in _steps(job))


def _env_is(job, script, name, want):
    """True when the step running `script` sets env `name` to `want`."""
    runs = [s for s in _steps(job) if script in str(s.get("run", ""))]
    return bool(runs) and all(
        _flat((s.get("env") or {}).get(name, "")) == _flat(want)
        for s in runs)


_AGENT_DIGEST = re.compile(r"^d([0-9])$")


def agent_digests_ok(job):
    """True when the agent job outputs d0..d9, each guarded by its own
    matrix slot and built from the digest step's sha256 output alone."""
    outputs = job.get("outputs") or {}
    if sorted(outputs) != ["d{0}".format(n) for n in range(10)]:
        return False
    ids = {s.get("id") for s in _steps(job)
           if DIGEST_SCRIPT in str(s.get("run", ""))}
    for name, value in outputs.items():
        n = _AGENT_DIGEST.match(name).group(1)
        flat = _flat(value)
        refs = set(re.findall(r"steps\.([A-Za-z0-9_-]+)\.([A-Za-z0-9_.-]+)",
                              flat))
        if re.findall(r"matrix\.cls\.slot==([0-9])", flat) != [n] \
                or len(refs) != 1 or next(iter(refs))[1] != "outputs.sha256" \
                or next(iter(refs))[0] not in ids:
            return False
    return True


def digest_problems(jobs):
    """T-MF148/T-MF149: every artifact a trusted job consumes has its
    sha256 in the producing job's outputs, and each consumer's script is
    handed that output."""
    j = {n: jobs.get(n) or {} for n in JOBS}
    sel_sha = "${{ needs.select.outputs.selection_sha256 }}"
    digests = "${{ toJSON(needs.agent.outputs) }}"
    checks = [
        _digest_output_ok(j["select"], "selection_sha256"),
        agent_digests_ok(j["agent"]),
        _digest_output_ok(j["publish"], "outcomes_sha256"),
        _env_is(j["precondition"], SCRIPTS["precondition"],
                "PROPOSAL_DIGESTS", digests),
        _env_is(j["sandbox"], "alert_proposals_precondition.py prepare",
                "PROPOSAL_SHA256", "${{ matrix.p.sha }}"),
        _env_is(j["publish"], SCRIPTS["publish"], "SELECTION_SHA256",
                sel_sha),
        _env_is(j["publish"], SCRIPTS["publish"], "PROPOSAL_DIGESTS",
                digests),
        _env_is(j["record"], SCRIPTS["record"], "SELECTION_SHA256", sel_sha),
        _env_is(j["record"], SCRIPTS["record"], "OUTCOMES_SHA256",
                "${{ needs.publish.outputs.outcomes_sha256 }}"),
    ]
    return [] if all(checks) else ["artifact-digests"]


# T-MF150: a job that runs untrusted code -- the proposed precondition, by
# its run text, or any container run -- uploads no artifact.
UNTRUSTED_MARKERS = (UNTRUSTED_RUN, "docker run", "podman run")


def untrusted_upload_jobs(jobs):
    """Names of jobs that run untrusted code and also upload an artifact."""
    out = []
    for name, job in (jobs or {}).items():
        steps = _steps(job if isinstance(job, dict) else {})
        if any(m in str(s.get("run", "")) for s in steps
               for m in UNTRUSTED_MARKERS) and any(
                   "upload-artifact" in str(s.get("uses", "")) for s in steps):
            out.append(name)
    return out


PAUSE_CHECK = "vars.WING_COMMANDER_ALERT_AGENT_PAUSED != 'true'"


def mint_order_ok(job):
    """T-MF154: in a job that mints an App token, the default-branch watch
    guard runs before every mint, and every mint is gated on the kill
    switch."""
    steps = _steps(job)
    mints = [i for i, s in enumerate(steps)
             if "create-github-app-token" in str(s.get("uses", ""))]
    guards = [i for i, s in enumerate(steps)
              if str(s.get("uses", "")).endswith("wing-commander-watch-guard")]
    return all(guards and min(guards) < i
               and PAUSE_CHECK in re.sub(r"\s+", " ",
                                         str(steps[i].get("if", "")))
               for i in mints)


REGISTER_PRECONDITIONS = "decided_alert_preconditions.py"
_TOKEN_TEXT = ("github.token", "secrets.", "GH_TOKEN", "GITHUB_TOKEN")


def read_verdicts_ok(job):
    """T-MF162: the read job runs the register's preconditions in exactly
    one step, before the grouping step, handed no token or secret, and the
    grouping step reads the verdicts it wrote (same VERDICTS_DIR) at the
    same checkout commit."""
    steps = _steps(job)
    pre = [i for i, s in enumerate(steps)
           if REGISTER_PRECONDITIONS in str(s.get("run", ""))]
    grp = [i for i, s in enumerate(steps)
           if SCRIPTS["read"] in str(s.get("run", ""))]
    if len(pre) != 1 or len(grp) != 1 or pre[0] > grp[0]:
        return False
    p, g = steps[pre[0]], steps[grp[0]]
    if any(t in _text(p) for t in _TOKEN_TEXT):
        return False
    pe, ge = p.get("env") or {}, g.get("env") or {}
    return all(_flat(pe.get(k, "")) and _flat(pe.get(k, "")) ==
               _flat(ge.get(k, "")) for k in ("VERDICTS_DIR",
                                              "CHECKOUT_COMMIT"))


def select_fetch_ok(job):
    """T-MF151: the previous-record fetch swallows no failure (`|| true`),
    and the select step reads the fetch step's status."""
    steps = _steps(job)
    fetch = [s for s in steps
             if re.search(r"alert_proposals_select\.py\s+fetch\b",
                          str(s.get("run", "")))]
    if len(fetch) != 1 or not fetch[0].get("id"):
        return False
    if any("|| true" in str(s.get("run", "")) for s in steps):
        return False
    want = _flat("${{{{ steps.{0}.outputs.status }}}}".format(fetch[0]["id"]))
    selects = [s for s in steps if str(s.get("run", "")).strip()
               .endswith("alert_proposals_select.py")]
    return len(selects) == 1 and _flat(
        (selects[0].get("env") or {}).get("PREVIOUS_FETCH", "")) == want


def _rules(spec):
    """Split a comma-separated tool list, keeping commas inside parens."""
    out, depth, cur = [], 0, ""
    for ch in str(spec or ""):
        if ch == "," and depth == 0:
            out.append(cur.strip())
            cur = ""
            continue
        depth += {"(": 1, ")": -1}.get(ch, 0)
        cur += ch
    if cur.strip():
        out.append(cur.strip())
    return out


# T-MF63: the agent's Read is scoped to the workspace, Grep and Glob get no
# allow rule, /proc, /sys and /dev are denied, and the agent step pins
# --permission-mode default -- as shared-review's find step does.
DENIED_READS = ("Read(//proc/**)", "Read(//sys/**)", "Read(//dev/**)")


def agent_tool_scope_ok(job):
    """True when the agent job's tool args and permission mode are scoped."""
    steps = [s for s in job.get("steps") or [] if isinstance(s, dict)]
    args = [s.get("with") or {} for s in steps
            if str(s.get("uses", "")).endswith("wing-commander-tool-args")]
    agents = [s.get("with") or {} for s in steps
              if "claude-code-action" in str(s.get("uses", ""))]
    if len(args) != 1 or not agents:
        return False
    allowed = _rules(args[0].get("default-allowed-tools"))
    denied = _rules(args[0].get("default-disallowed-tools"))
    for rule in allowed:
        tool = rule.split("(", 1)[0]
        if tool in ("Grep", "Glob"):
            return False
        if tool == "Read" and not rule.startswith("Read(./"):
            return False
    if any(d not in denied for d in DENIED_READS):
        return False
    return all(re.search(r"--permission-mode\s+default(\s|$)",
                         str(a.get("claude_args", ""))) for a in agents)


# T-MF94/95: the proposal file's path has one source, a step output. The
# agent's one file allowance is `Edit(/<that output>)`, and the prompt and
# the proposal upload name that same output, never a path spelled out.
# Claude Code matches no `Write(<path>)` rule (an `Edit(<path>)` rule covers
# every tool that edits files), so a Write rule here refuses every proposal.
_STEP_OUTPUT = re.compile(r"^\$\{\{\s*steps\.([A-Za-z0-9_-]+)\.outputs\."
                          r"([A-Za-z0-9_-]+)\s*\}\}$")


def proposal_path_ok(job):
    """True when the file allowance, the agent prompt and the proposal
    upload all read one step output that a step of this job computes."""
    steps = [s for s in job.get("steps") or [] if isinstance(s, dict)]
    args = [s.get("with") or {} for s in steps
            if str(s.get("uses", "")).endswith("wing-commander-tool-args")]
    agents = [s.get("with") or {} for s in steps
              if "claude-code-action" in str(s.get("uses", ""))]
    if len(args) != 1 or not agents:
        return False
    writes = [r for r in _rules(args[0].get("default-allowed-tools"))
              if r.split("(", 1)[0] in ("Write", "Edit", "NotebookEdit")]
    if len(writes) != 1 or not writes[0].startswith("Edit(/") \
            or not writes[0].endswith(")"):
        return False
    source = writes[0][len("Edit(/"):-1]
    m = _STEP_OUTPUT.match(source)
    if not m or m.group(1) not in {s.get("id") for s in steps}:
        return False
    for a in agents:
        prompt = str(a.get("prompt", ""))
        if source not in prompt or "proposals/" in prompt \
                or "runner.temp" in prompt:
            return False
    uploads = [s.get("with") or {} for s in steps
               if str(s.get("uses", "")).startswith("actions/upload-artifact")
               and str((s.get("with") or {}).get("name", ""))
               .startswith("proposal-")]
    return bool(uploads) and all(str(u.get("path", "")).strip() == source
                                 for u in uploads)


def proposal_upload_ok(job):
    """True when the proposal is uploaded only after a healthy agent run
    (FR-012b): a run that errored or hit the hard stop gets no draft, even
    when the agent wrote its file first."""
    ids = [s.get("id") for s in _steps(job) if str(s.get("uses", ""))
           .endswith("wing-commander-agent-verdict")]
    uploads = [s for s in _steps(job)
               if str(s.get("uses", "")).startswith("actions/upload-artifact")
               and str((s.get("with") or {}).get("name", ""))
               .startswith("proposal-")]
    want = _flat("!cancelled() && steps.{0}.outputs.verdict == 'healthy'"
                 .format(ids[0])) if len(ids) == 1 and ids[0] else None
    return bool(uploads) and all(_flat(s.get("if", "")) == want
                                 for s in uploads)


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
        if not agent_tool_scope_ok(job):
            out.append("agent-tool-scope")
        if not proposal_path_ok(job):
            out.append("agent-proposal-path")
        if not proposal_upload_ok(job):
            out.append("agent-proposal-verdict")
    if name == "precondition":
        if timeout_problem(job.get("timeout-minutes")):
            out.append("precondition-timeout")
        if "secrets." in text or "id-token" in text \
                or "environment" in job or "github.token" in text \
                or "create-github-app-token" in text or "GH_TOKEN" in text:
            out.append("precondition-no-credential")
        if "precondition-verdicts" in text or "upload-artifact" in text:
            out.append("precondition-writes-no-verdict")
    if name == "sandbox":
        if timeout_problem(job.get("timeout-minutes"), sandbox_worst_case()):
            out.append("sandbox-timeout")
        if not sandbox_credential_ok(job):
            out.append("sandbox-no-credential")
        if not sandbox_untrusted_ok(job):
            out.append("sandbox-verdict-from-outcome")
        if not sandbox_container_ok(job):
            out.append("sandbox-container")
    if name == "publish":
        if any(s in text for s in MODEL_SECRETS) \
                or "claude-code-action" in text:
            out.append("publish-no-model-credential")
        if not publish_source_ok(job, wf_text):
            out.append("publish-verdict-source")
        if not publish_gating_ok(job):
            out.append("publish-gating")
        if not publish_base_ok(job):
            out.append("publish-base")
    if name == "select" and not select_fetch_ok(job):
        out.append("select-fetch")
    if name == "read" and not read_verdicts_ok(job):
        out.append("read-verdicts")
    if "create-github-app-token" in text and not mint_order_ok(job):
        out.append("mint-order")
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
        problems += check_job(name, job, _text(jobs))
    problems += digest_problems(jobs)
    if contents_read_gaps(jobs):
        problems.append("contents-read")
    if untrusted_upload_jobs(jobs):
        problems.append("untrusted-no-upload")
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
    r"_step_ident|_jobs_at|_locations)\s*\(|"
    r"re\.compile\(\s*r?[\"']\^\(\\s\*\)-(?:\\s|\(\?:\\s\|\$\))[\"']", re.M)


def scanner_copies(sources):
    """Paths in `{path: text}` that re-implement the scanner."""
    return sorted(p for p, text in sources.items()
                  if os.path.basename(p) != SCANNER_HOME
                  and SCANNER_DEFS.search(text))


# The step key-column rule's one home is preconditions/_workflow.py
# (T-MF82/83): any other preconditions module defining `_key_column` is a
# pasted copy.
KEY_COLUMN_HOME = "_workflow.py"
KEY_COLUMN_DEF = re.compile(r"^\s*def\s+_key_column\s*\(", re.M)
# Local-composite resolution has the same home (T-MF108): step_before_agent
# and no_actions_cache both read a composite's action.yml through it.
COMPOSITE_DEFS = re.compile(
    r"^\s*def\s+(_local_dir|_composite_runs|composite)\s*\(", re.M)


def composite_resolver_copies(sources):
    """Paths in `{path: text}` other than _workflow.py defining the
    local-composite resolver."""
    return sorted(p for p, text in sources.items()
                  if os.path.basename(p) != KEY_COLUMN_HOME
                  and COMPOSITE_DEFS.search(text))


def key_column_copies(sources):
    """Paths in `{path: text}` other than _workflow.py defining
    `_key_column`."""
    return sorted(p for p, text in sources.items()
                  if os.path.basename(p) != KEY_COLUMN_HOME
                  and KEY_COLUMN_DEF.search(text))


def _precondition_sources():
    base = os.path.join(HERE, "preconditions")
    out = {}
    for name in sorted(os.listdir(base)):
        if name.endswith(".py"):
            with open(os.path.join(base, name), encoding="utf-8") as fh:
                out[os.path.join("preconditions", name)] = fh.read()
    return out


# A test suite runs under exactly one gate (T-MF29): this gate and the
# decided-alert dismissal gate both load suites by module name.
SIBLING_GATE = os.path.join(HERE, "verify-dismiss-decided-alerts.py")
SIBLING_LIST = "TEST_MODULES"


def listed_suites(source, name):
    """The string list assigned to `name` at module level in `source`."""
    import ast
    for node in ast.parse(source).body:
        if isinstance(node, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id == name
                for t in node.targets):
            return [e.value for e in getattr(node.value, "elts", [])
                    if isinstance(e, ast.Constant)
                    and isinstance(e.value, str)]
    return None


def shared_suites(mine, sibling_source):
    """Suites registered both here and in the sibling gate; None when the
    sibling's list cannot be read (a failure, not a pass)."""
    theirs = listed_suites(sibling_source, SIBLING_LIST)
    if theirs is None:
        return None
    return sorted(set(mine) & set(theirs))


_HEADER_JOB = re.compile(r"^#\s{3}([a-z]+)\s{2,}(.*)$")
_HEADER_MORE = re.compile(r"^#\s{4,}(\S.*)$")


def header_blocks(text):
    """{job: its header comment text} from the comment block above `on:`."""
    blocks, cur = {}, None
    for line in text.splitlines():
        if not line.startswith("#"):
            if blocks:
                break
            continue
        m = _HEADER_JOB.match(line)
        if m and m.group(1) in PERMS:
            cur = m.group(1)
            blocks[cur] = m.group(2)
            continue
        m = _HEADER_MORE.match(line)
        if cur and m:
            blocks[cur] += " " + m.group(1)
        else:
            cur = None
    return blocks


def header_permission_gaps(text):
    """Jobs whose header comment line does not name each permission the
    job holds (`<scope>: <level>`), or, for a job holding none,
    `permissions {}` (T-MF144)."""
    blocks = header_blocks(text)
    gaps = []
    for name, perms in PERMS.items():
        block = re.sub(r"\s+", " ", blocks.get(name, ""))
        if not block:
            gaps.append(name)
        elif perms:
            if any("{0}: {1}".format(k, v) not in block
                   for k, v in perms.items()) or "nothing else" in block:
                gaps.append(name)
        elif "permissions {}" not in block:
            gaps.append(name)
    return gaps


LINT = os.path.join(ROOT, ".github", "workflows", "lint-workflows.yml")
_NUMBER_WORDS = {5: "five", 6: "six", 7: "seven", 8: "eight", 9: "nine"}


def lint_comment_ok(lint_text):
    """True when lint-workflows.yml's comment above this gate's step names
    the job count and every job, in order (T-MF143)."""
    flat = re.sub(r"\s*#\s*", " ", lint_text)
    want = "in {0} jobs ({1})".format(_NUMBER_WORDS.get(len(JOBS), "?"),
                                      ", ".join(JOBS))
    return want in flat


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
    gaps = header_permission_gaps(wf_text)
    check("the header comment names each job's permissions", not gaps,
          "stale for: {0}".format(", ".join(gaps)))
    check("lint-workflows.yml's comment names the seven jobs",
          lint_comment_ok(open(LINT, encoding="utf-8").read()),
          "update the comment above this gate's step")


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
    sources = _precondition_sources()
    kc = key_column_copies(sources)
    check("_key_column has one home (preconditions/{0})".format(
        KEY_COLUMN_HOME), not kc and KEY_COLUMN_DEF.search(
            sources.get(os.path.join("preconditions", KEY_COLUMN_HOME), "")
        ) is not None, "defined in: {0}".format(", ".join(kc) or "nowhere"))
    cc = composite_resolver_copies(sources)
    home = sources.get(os.path.join("preconditions", KEY_COLUMN_HOME), "")
    check("the composite resolver has one home (preconditions/{0})".format(
        KEY_COLUMN_HOME), not cc and len(set(
            m.group(1) for m in COMPOSITE_DEFS.finditer(home))) == 3,
        "defined in: {0}".format(", ".join(cc) or "not all in the home"))
    check("composite-resolver check fails on: a pasted copy",
          composite_resolver_copies({"preconditions/x.py":
                                     "def _local_dir(root, v):\n"})
          == ["preconditions/x.py"])
    sibling = open(SIBLING_GATE, encoding="utf-8").read()
    shared = shared_suites(TESTS, sibling)
    check("each test suite runs under one gate", shared == [],
          "unreadable {0} in {1}".format(SIBLING_LIST, SIBLING_GATE)
          if shared is None else "also in {0}: {1}".format(
              os.path.basename(SIBLING_GATE), ", ".join(shared)))
    mutated = sibling.replace('TEST_MODULES = ["test_dismiss_decided_alerts",',
                              'TEST_MODULES = ["test_dismiss_decided_alerts", '
                              '"test_alert_class",', 1)
    check("one-gate check fails on: a suite listed in both gates",
          mutated != sibling
          and shared_suites(TESTS, mutated) == ["test_alert_class"])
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

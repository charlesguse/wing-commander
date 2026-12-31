#!/usr/bin/env python3
"""Gate 181 - an agent step with a read-only GitHub token does not inherit
the job's App token, and every agent step is denied reads of /proc.

WHY THIS EXISTS
---------------
#1310: `wing-commander-context` mints the App installation token and writes
it to `$GITHUB_ENV` as `WC_BOT_TOKEN`, so every later step in the job has it
in its environment. `anthropics/claude-code-action` hands its whole
environment to Claude. Agent steps were deliberately given the job's
read-only `github.token` instead of the App token (spec-pr-review's
Reviewer, watchdog's Diagnose shadow, and lifecycle-review-gate's Reviewer
until spec 151 moved its round to the shared reviewer), yet they
still carried the write-capable `WC_BOT_TOKEN`, and their grants (a bare
`Read`, `Bash(cat:*)`) reach `/proc/self/environ`. Each such step now sets
`WC_BOT_TOKEN: ''` in its own `env:`, which hides the job's value from that
step alone; the post-agent re-mint and every later step (Gate 68) still see
it. The tool-args composite denies every agent `Read(//proc/**)` and
`Bash(*proc/*)`, which also covers the model credential and a GH_TOKEN the
step is meant to hold.

WHAT IT CHECKS
--------------
Every `anthropics/claude-code-action` step under `.github/workflows/`:

  1. Token scrub. In a job that runs `wing-commander-context`, a step whose
     `github_token` is not the App token (it is `github.token`, another
     read-only token, or unset) sets `WC_BOT_TOKEN` to the empty string in
     its own `env:`. In any job, such a step names the App token in no
     other `env:` value. The App token is `env.WC_BOT_TOKEN` or a
     `steps.<id>.outputs.token`.
  2. /proc deny. A step that passes a model credential (an OAuth token, an
     API key, or a Bedrock, Vertex or Foundry switch) takes its
     `--disallowedTools` from `steps.<id>.outputs.disallowed-tools`, every
     such `<id>` being a `wing-commander-tool-args` step in the same job,
     or lists both denies literally. A step in EXEMPT_PROC_DENY is held to
     its entry instead, and fails as stale once it no longer needs it.
  3. The composite. The shipped `Compose tool args` step is run three ways
     (defaults; a disallowed override of nothing plus both denies in
     extra-allowed-tools; a subfolder project) and must emit both denies
     every time, and name neither in its tooling statement.
  4. Contained agent jobs (specs/145-contain-implement-retry-chain FR-006,
     data-model.md "Agent job credential set"). Each job in CONTAINED_JOBS
     holds, whole job and not just its agent step:
       - at most the permissions its entry names (never `contents: write`);
       - no App token, App key or mint: no step that mints one, no
         env.WC_BOT_TOKEN, and no secret but the ones below;
       - the model credentials; the registry username and password only in
         `container.credentials`; and `pipeline-repo-token` only as the
         `token:` of the pipeline repository's own checkout;
       - `persist-credentials: false` on every checkout.
     A job whose token can write (pr-conversation's `act`, the one named
     exception) is held by its tools too: every tool-args step in it denies
     each of ACT_DENIES through `always-deny-tools`, which no adopter
     override reopens, and grants no `gh` command but ACT_GH.

A step with no model credential (agent-startup-check.yml's setup-only run)
reaches no model, so check 2 does not apply to it.

`--self-test` mutates the real files: it removes each override, sets one to
the App token, gives one a GH_TOKEN of the App token, drops the
github_token of one read-only step, points a step at a non-tool-args step,
gives a step a literal list without the denies, drops each deny from each
LITERAL_DENY_STEPS step, removes each deny from the composite and its
append line, and holds a synthetic exemption that is stale (the step
lists both denies, or takes them from tool-args) or names a renamed step.
Each must fail; the real files must pass, and so must a synthetic
exemption on a step that lists neither deny. For check 4 it widens each
contained job's permissions, adds each kind of forbidden credential, moves
each allowed one out of its place, drops a persist-credentials, drops each
of ACT_DENIES and grants act each kind of `gh` write.

Usage:
    python3 .github/scripts/verify-agent-credential-scrub.py
    python3 .github/scripts/verify-agent-credential-scrub.py --self-test
"""
import collections
import copy
import glob
import os
import re
import shutil
import sys
import tempfile

import yaml

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from wc_shell_harness import (  # noqa: E402
    production_shell, resolve_bash, run_step, use_utf8_stdout)

AGENT_PREFIX = "anthropics/claude-code-action@"
CONTEXT_RE = re.compile(r"(?:^|/)\.github/actions/wing-commander-context(?:@\S*)?$")
TOOL_ARGS_RE = re.compile(r"(?:^|/)\.github/actions/wing-commander-tool-args(?:@\S*)?$")
APP_TOKEN_RE = re.compile(r"env\.WC_BOT_TOKEN\b|steps\.[\w-]+\.outputs\.token\b")
DISALLOWED_REF_RE = re.compile(r"steps\.([\w-]+)\.outputs\.disallowed-tools\b")
DISALLOWED_ARG_RE = re.compile(r"--disallowedTools\s+(\"[^\"]*\"|'[^']*'|\S+)")
CREDENTIAL_INPUTS = ("claude_code_oauth_token", "anthropic_api_key",
                     "use_bedrock", "use_vertex", "use_foundry")
PROC_DENIES = ("Read(//proc/**)", "Bash(*proc/*)")

# (workflow basename, job) -> the most its own token may hold (check 4). Any
# scope may also be `none`.
_READ_TOKEN = {"contents": "read", "issues": "read", "pull-requests": "read",
               "actions": "read", "id-token": "write"}
CONTAINED_JOBS = {
    ("implement.yml", "implement"): _READ_TOKEN,
    ("implement.yml", "implement-retry"): _READ_TOKEN,
    ("pr-conversation.yml", "act"): {**_READ_TOKEN, "issues": "write",
                                     "pull-requests": "write"},
}
SECRET_RE = re.compile(r"\bsecrets\s*(?:\.\s*([\w-]+)|\[\s*'([\w-]+)'\s*\]|(?=\W|$))")
APP_MINT_RE = re.compile(
    r"create-github-app-token|wing-commander-context|scoped-app-token|app-private-key"
    r"|\bapp-id\b|\bWC_(?:BOT|SCRATCH)_TOKEN\b")
MODEL_SECRETS = {"claude-code-oauth-token", "anthropic-api-key"}
REGISTRY_SECRETS = {"container-registry-username", "container-registry-password"}
PIPELINE_SECRET = "pipeline-repo-token"
# What issues: write and pull-requests: write alone would allow, and the push.
ACT_DENIES = ("Bash(git push:*)", "Bash(gh api:*)", "Bash(gh pr create:*)",
              "Bash(gh issue create:*)", "Bash(gh issue edit:*)",
              "Bash(gh pr edit:*)", "Bash(gh label:*)")
ACT_GH = ("gh issue comment", "gh pr comment", "gh issue view", "gh issue list",
          "gh pr view", "gh pr list", "gh pr diff", "gh pr checks",
          "gh search issues", "gh search prs")
BASH_GRANT_RE = re.compile(r"Bash(?:\((.*)\))?$")

ACTION = os.path.join(".github", "actions", "wing-commander-tool-args", "action.yml")
COMPOSE_STEP = "Compose tool args"

Exemption = collections.namedtuple(
    "Exemption", "reason issue decided_by", defaults=((),))

# (workflow basename, step name) -> why the step lists its denies by hand
# without them (Gate 124 reads `issue=`). Empty: auto-update-spec-kit.yml's
# three agent steps now list both denies literally (#889).
EXEMPT_PROC_DENY = {}

# Agent steps that list their tools by hand (no tool-args composite), so
# the self-test drops each /proc deny from each and expects a failure.
LITERAL_DENY_STEPS = (
    ("auto-update-spec-kit.yml", "evaluate-path", "Decide upgrade path"),
    ("auto-update-spec-kit.yml", "e2e-agent", "Run e2e agent-driven stage"),
    ("auto-update-spec-kit.yml", "comment-reply",
     "Interpret the maintainer's reply"),
)

# The read-only agent steps this gate was written for: the self-test
# removes each one's override and expects a failure naming it.
READ_ONLY_STEPS = (
    ("spec-pr-review.yml", "review", "Reviewer"),
    ("watchdog.yml", "diagnose", "Diagnose shadow"),
)


def _uses(step):
    return str((step or {}).get("uses") or "").strip()


def _is_agent(step):
    return isinstance(step, dict) and _uses(step).startswith(AGENT_PREFIX)


def _name(step):
    return step.get("name") or step.get("id") or "(unnamed step)"


def _items(csv):
    return [i.strip() for i in csv.split(",") if i.strip()]


def check_doc(base, doc):
    """Problems for one parsed workflow, `base` being its file name."""
    problems = []
    seen_exempt = set()
    jobs = (doc or {}).get("jobs") if isinstance(doc, dict) else None
    for job_id, job in (jobs or {}).items():
        if not isinstance(job, dict):
            continue
        steps = [s for s in (job.get("steps") or []) if isinstance(s, dict)]
        has_context = any(CONTEXT_RE.search(_uses(s)) for s in steps)
        tool_args_ids = {s.get("id") for s in steps
                         if TOOL_ARGS_RE.search(_uses(s)) and s.get("id")}
        for step in steps:
            if not _is_agent(step):
                continue
            name = _name(step)
            where = f"{base}: job {job_id!r} step {name!r}"
            with_block = step.get("with") or {}
            env = step.get("env") or {}

            # 1. Token scrub.
            token = str(with_block.get("github_token") or "")
            read_only = not APP_TOKEN_RE.search(token)
            if read_only and isinstance(env, dict):
                # The step's own env: must not hand the App token back
                # under another name (the `GH_TOKEN: ${{ env.WC_BOT_TOKEN }}`
                # every App-token agent step carries).
                for k in sorted(env, key=str):
                    if k != "WC_BOT_TOKEN" and APP_TOKEN_RE.search(str(env[k])):
                        problems.append(
                            f"{where} runs with a read-only github_token "
                            f"({token or 'none'}) but its env: {k} is "
                            f"{env[k]!r}, which hands it the App token "
                            f"(#1310).")
            if has_context and read_only:
                value = env.get("WC_BOT_TOKEN", None) if isinstance(env, dict) else None
                if value != "":
                    shown = "unset" if value is None else repr(value)
                    problems.append(
                        f"{where} runs with a read-only github_token "
                        f"({token or 'none'}) in a job that runs "
                        f"wing-commander-context, but its env: WC_BOT_TOKEN "
                        f"is {shown}, so it inherits the job's App token. "
                        f"Set `WC_BOT_TOKEN: ''` in the step's own env: "
                        f"(#1310).")

            # 2. /proc deny.
            if not any(k in with_block for k in CREDENTIAL_INPUTS):
                continue
            key = (base, name)
            if key in EXEMPT_PROC_DENY:
                seen_exempt.add(key)
            args = str(with_block.get("claude_args") or "")
            m = DISALLOWED_ARG_RE.search(args)
            value = m.group(1).strip("\"'") if m else ""
            refs = DISALLOWED_REF_RE.findall(value)
            if refs:
                bad = sorted(set(r for r in refs if r not in tool_args_ids))
                if bad:
                    problems.append(
                        f"{where} takes --disallowedTools from "
                        f"{', '.join(bad)}, which is not a "
                        f"wing-commander-tool-args step in this job, so "
                        f"nothing guarantees its /proc denies (#1310).")
                elif key in EXEMPT_PROC_DENY:
                    problems.append(
                        f"{where} is in EXEMPT_PROC_DENY but now takes its "
                        f"denies from the tool-args composite: remove the "
                        f"stale entry.")
                continue
            missing = [d for d in PROC_DENIES if d not in _items(value)]
            if missing and key not in EXEMPT_PROC_DENY:
                problems.append(
                    f"{where} passes a model credential but its "
                    f"--disallowedTools ({value or 'absent'}) lacks "
                    f"{', '.join(missing)}. Compose it with "
                    f"wing-commander-tool-args, which adds both (#1310).")
            elif not missing and key in EXEMPT_PROC_DENY:
                problems.append(
                    f"{where} is in EXEMPT_PROC_DENY but already lists both "
                    f"/proc denies: remove the stale entry.")
    return problems, seen_exempt


def _strings(node, path=()):
    """(path, text) of every string under `node`."""
    if isinstance(node, dict):
        for k, v in node.items():
            yield from _strings(v, path + (str(k),))
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from _strings(v, path + (i,))
    elif isinstance(node, str):
        yield path, node


def _code(path, text):
    """A `run:` body without its comment lines, which name credentials."""
    if path and path[-1] == "run":
        return "\n".join(l for l in text.splitlines()
                         if not l.lstrip().startswith("#"))
    return text


def _is_pipeline_checkout(step):
    w = step.get("with") or {}
    return (_uses(step).startswith("actions/checkout@")
            and str(w.get("repository") or "").strip() == "${{ inputs.pipeline-repo }}"
            and w.get("persist-credentials") is False)


def check_contained(docs):
    """Check 4: the credential set of each CONTAINED_JOBS job."""
    problems = []
    for (base, job_id), allowed in CONTAINED_JOBS.items():
        job = ((docs.get(base) or {}).get("jobs") or {}).get(job_id)
        if not isinstance(job, dict) or not any(
                _is_agent(s) for s in job.get("steps") or []):
            problems.append(f"{base}: job {job_id!r} is in CONTAINED_JOBS but "
                            f"runs no agent step: update the table with the "
                            f"job that does.")
            continue
        where = f"{base}: job {job_id!r}"
        perms = job.get("permissions")
        if not isinstance(perms, dict):
            problems.append(f"{where} has no permissions: mapping of its own, "
                            f"so its token holds whatever the caller grants.")
            perms = {}
        for scope, level in perms.items():
            if level != "none" and level not in (allowed.get(scope),
                                                 "read" if scope in allowed
                                                 else None):
                problems.append(f"{where} holds {scope}: {level}, above "
                                f"{allowed.get(scope, 'none')} (spec 145 "
                                f"FR-006).")
        steps = job.get("steps") or []
        for path, text in list(_strings({"env": docs[base].get("env")})) + list(
                _strings(job)):
            text = _code(path, text)
            step = steps[path[1]] if path[0] == "steps" else None
            at = f"{where} step {_name(step)!r}" if step else where
            spot = ".".join(str(p) for p in path[2 if step else 0:])
            hit = APP_MINT_RE.search(text)
            if hit:
                problems.append(f"{at} names {hit.group(0)!r} in {spot}: an "
                                f"agent job holds no App credential (spec 145 "
                                f"FR-006).")
            for m in SECRET_RE.finditer(text):
                name = m.group(1) or m.group(2)
                if name in MODEL_SECRETS and step:
                    continue
                if name in REGISTRY_SECRETS and path == ("container", "credentials"):
                    continue
                if (name == PIPELINE_SECRET and step and spot == "with.token"
                        and _is_pipeline_checkout(step)):
                    continue
                problems.append(f"{at} reads secrets"
                                f"{'.' + name if name else ' whole'} in {spot}, "
                                f"which this job may not hold there (spec 145 "
                                f"data-model.md, agent job credential set).")
        for step in steps:
            if (_uses(step).startswith("actions/checkout@") and
                    (step.get("with") or {}).get("persist-credentials") is not False):
                problems.append(f"{where} step {_name(step)!r} checks out "
                                f"without persist-credentials: false, which "
                                f"leaves its token in .git/config for the "
                                f"agent (spec 145 FR-006).")
        if "write" in {v for k, v in allowed.items() if k != "id-token"}:
            problems += check_act_tools(where, steps)
    return problems


def check_act_tools(where, steps):
    """Check 4's tool half: a contained job whose token can write."""
    problems = []
    found = [s for s in steps if TOOL_ARGS_RE.search(_uses(s))]
    if not found:
        return [f"{where} composes no agent's tools, so nothing holds what "
                f"its token could write."]
    for step in found:
        w = step.get("with") or {}
        at = f"{where} step {_name(step)!r}"
        # An expression can only add an entry, never stand in for one.
        denied = _items(re.sub(r"\$\{\{.*?\}\}", "", str(w.get("always-deny-tools") or "")))
        missing = [d for d in ACT_DENIES if d not in denied]
        if missing:
            problems.append(f"{at}: always-deny-tools lacks "
                            f"{', '.join(missing)}, which the job's token "
                            f"would allow (spec 145 FR-006/FR-016).")
        for entry in _items(str(w.get("default-allowed-tools") or "")):
            m = BASH_GRANT_RE.match(entry)
            if not m:
                continue
            command = re.sub(r":?\*$", "", m.group(1) or "").strip()
            if not command or (re.match(r"gh\b", command) and not any(
                    command == g or command.startswith(g + " ") for g in ACT_GH)):
                problems.append(f"{at} grants {entry}: its only `gh` commands "
                                f"are {', '.join(ACT_GH)} (spec 145 FR-006).")
    return problems


def workflow_files(root="."):
    return sorted(glob.glob(os.path.join(root, ".github", "workflows", "*.yml")))


def load(path):
    with open(path, encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def check_docs(docs):
    """docs: {basename: parsed doc}. Returns the problems, stale exemptions
    included."""
    problems = []
    seen = set()
    for base in sorted(docs):
        p, s = check_doc(base, docs[base])
        problems.extend(p)
        seen |= s
    for key in sorted(set(EXEMPT_PROC_DENY) - seen):
        problems.append(
            f"{key[0]}: EXEMPT_PROC_DENY names step {key[1]!r}, which is no "
            f"longer an agent step with a model credential: remove the "
            f"stale entry.")
    return problems + check_contained(docs)


def agent_step_count(docs):
    return sum(1 for d in docs.values()
               for j in ((d or {}).get("jobs") or {}).values()
               if isinstance(j, dict)
               for s in (j.get("steps") or []) if _is_agent(s))


# --- check 3: the composite itself --------------------------------------
def compose_script(action_text):
    doc = yaml.safe_load(action_text) or {}
    for step in ((doc.get("runs") or {}).get("steps") or []):
        if (step or {}).get("name") == COMPOSE_STEP:
            return step.get("run") or "", step.get("env") or {}, step
    return None, None, None


COMPOSE_CASES = (
    ("defaults", {}),
    ("a disallowed override of nothing, both denies re-allowed",
     {"DISALLOWED_OVERRIDE": "", "EXTRA_ALLOWED": ",".join(PROC_DENIES)}),
    ("a subfolder project", {"PROJECT": "apps/web"}),
)


def check_composite(action_text, bash):
    script, step_env, step = compose_script(action_text)
    if script is None:
        return [f"{ACTION}: no step named {COMPOSE_STEP!r}; update this gate "
                f"and the action together."]
    constants = {k: str(v) for k, v in step_env.items() if "${{" not in str(v)}
    base_env = {
        **constants,
        "STEP_LABEL": "gate-181", "DEFAULT_ALLOWED": "Read,Grep,Bash(cat:*)",
        "DEFAULT_DISALLOWED": "WebFetch", "EXTRA_ALLOWED": "",
        "EXTRA_DISALLOWED": "", "ALLOWED_OVERRIDE": "__unset__",
        "DISALLOWED_OVERRIDE": "__unset__", "NO_WRITE_PATHS": "",
        "PROJECT": "", "PROJECT_DENY": "",
    }
    problems = []
    for label, overrides in COMPOSE_CASES:
        tmp = tempfile.mkdtemp(prefix="wc-gate-181-")
        try:
            os.makedirs(os.path.join(tmp, "ws"))
            env = {**base_env, **overrides,
                   "GITHUB_ACTION_PATH": os.path.abspath(os.path.dirname(ACTION)),
                   "GITHUB_WORKSPACE": os.path.join(tmp, "ws")}
            rc, output, outputs, _ = run_step(
                bash, script, tmp, env, tmp, shell=production_shell(step))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        if rc != 0:
            problems.append(f"{ACTION} ({label}): the compose step exited "
                            f"{rc}: {output.strip()[:300]}")
            continue
        denied = _items(outputs.get("disallowed-tools") or "")
        missing = [d for d in PROC_DENIES if d not in denied]
        if missing:
            problems.append(
                f"{ACTION} ({label}): disallowed-tools lacks "
                f"{', '.join(missing)}: {outputs.get('disallowed-tools')!r} "
                f"(#1310).")
        # The statement names what the caller allowed, so it is read only
        # where nothing re-allows a deny.
        statement = outputs.get("shell-commands") or ""
        if "EXTRA_ALLOWED" not in overrides and "proc" in statement:
            problems.append(f"{ACTION} ({label}): the tooling statement names "
                            f"a /proc deny: {statement!r}")
    return problems


def run_real(bash):
    docs = {os.path.basename(p): load(p) for p in workflow_files()}
    action_text = open(ACTION, encoding="utf-8").read()
    return docs, action_text, check_docs(docs) + check_composite(action_text, bash)


# --- self-test ------------------------------------------------------------
def _find(docs, base, job, name):
    for step in docs[base]["jobs"][job]["steps"]:
        if isinstance(step, dict) and step.get("name") == name:
            return step
    raise KeyError(f"{base} {job} {name}")


def _first_tool_args_agent(docs):
    for base in sorted(docs):
        for job_id, job in (docs[base].get("jobs") or {}).items():
            for step in (job or {}).get("steps") or []:
                if _is_agent(step) and DISALLOWED_REF_RE.search(
                        str((step.get("with") or {}).get("claude_args") or "")):
                    return base, job_id, step
    raise KeyError("no agent step takes its denies from tool-args")


def self_test(docs, action_text, bash):
    failures = []

    def expect(label, problems, needle):
        if not any(needle in p for p in problems):
            failures.append(f"{label}: not caught (wanted {needle!r}); "
                            f"got {problems!r}")
        else:
            print(f"note: (expected) {label}: caught")

    for base, job, name in READ_ONLY_STEPS:
        d = copy.deepcopy(docs)
        del _find(d, base, job, name)["env"]["WC_BOT_TOKEN"]
        expect(f"{base} {name!r} without its override", check_docs(d),
               f"{base}: job {job!r} step {name!r} runs with a read-only")

    d = copy.deepcopy(docs)
    _find(d, *READ_ONLY_STEPS[0])["env"]["WC_BOT_TOKEN"] = "${{ env.WC_BOT_TOKEN }}"
    expect("an override set back to the App token", check_docs(d),
           "inherits the job's App token")

    d = copy.deepcopy(docs)
    _find(d, *READ_ONLY_STEPS[0])["env"]["GH_TOKEN"] = "${{ env.WC_BOT_TOKEN }}"
    expect("an App token under another env: name", check_docs(d),
           "env: GH_TOKEN is '${{ env.WC_BOT_TOKEN }}', which hands it")

    d = copy.deepcopy(docs)
    step = _find(d, *READ_ONLY_STEPS[0])
    del step["with"]["github_token"]
    del step["env"]["WC_BOT_TOKEN"]
    expect("a step with no github_token and no override", check_docs(d),
           "read-only github_token (none)")

    d = copy.deepcopy(docs)
    base, job_id, step = _first_tool_args_agent(d)
    step["with"]["claude_args"] = DISALLOWED_REF_RE.sub(
        "steps.not-tool-args.outputs.disallowed-tools", step["with"]["claude_args"])
    expect("a step reading its denies from a non-tool-args step",
           check_docs(d), "not-tool-args, which is not a wing-commander-tool-args")

    d = copy.deepcopy(docs)
    base, job_id, step = _first_tool_args_agent(d)
    step["with"]["claude_args"] = re.sub(
        DISALLOWED_ARG_RE, '--disallowedTools "WebFetch,Write"',
        step["with"]["claude_args"], count=1)
    expect("a step listing its denies by hand without /proc", check_docs(d),
           "lacks Read(//proc/**), Bash(*proc/*)")

    for base, job, name in LITERAL_DENY_STEPS:
        for deny in PROC_DENIES:
            d = copy.deepcopy(docs)
            step = _find(d, base, job, name)
            args = step["with"]["claude_args"]
            if "," + deny not in args:
                failures.append(f"{base} {name!r} lists no {deny} to drop; "
                                f"the self-test's mutation point has drifted.")
                continue
            step["with"]["claude_args"] = args.replace("," + deny, "", 1)
            expect(f"{base} {name!r} without {deny}", check_docs(d),
                   f"step {name!r} passes a model credential but its")

    failures += self_test_contained(docs, expect)

    global EXEMPT_PROC_DENY
    saved = EXEMPT_PROC_DENY
    base, job, name = LITERAL_DENY_STEPS[0]
    try:
        EXEMPT_PROC_DENY = {(base, name): Exemption(reason="t", issue=(889,))}
        expect("an exemption for a step that lists both denies",
               check_docs(docs), "already lists both /proc denies")
        EXEMPT_PROC_DENY = {(base, name + " (renamed)"):
                            Exemption(reason="t", issue=(889,))}
        expect("an exemption whose step was renamed", check_docs(docs),
               f"names step {name + ' (renamed)'!r}, which is no")

        # An exempt step that lists neither deny is accepted.
        d = copy.deepcopy(docs)
        step = _find(d, base, job, name)
        for deny in PROC_DENIES:
            step["with"]["claude_args"] = step["with"]["claude_args"].replace(
                "," + deny, "", 1)
        EXEMPT_PROC_DENY = {(base, name): Exemption(reason="t", issue=(889,))}
        held = [p for p in check_docs(d) if f"step {name!r}" in p]
        if held:
            failures.append(f"an exempt step without the denies: rejected; "
                            f"got {held!r}")
        else:
            print("note: (expected) an exempt step without the denies: "
                  "accepted")

        # An exemption on a step that now uses the tool-args composite.
        ta_base, _, ta_step = _first_tool_args_agent(docs)
        EXEMPT_PROC_DENY = {(ta_base, _name(ta_step)):
                            Exemption(reason="t", issue=(889,))}
        expect("an exemption for a step that uses tool-args",
               check_docs(docs), "now takes its denies from the tool-args")
    finally:
        EXEMPT_PROC_DENY = saved

    for deny in PROC_DENIES:
        mutated = action_text.replace(deny, "", 1)
        expect(f"the composite without {deny}",
               check_composite(mutated, bash), f"disallowed-tools lacks {deny}")
    line = ('        effective_disallowed="${effective_disallowed:+'
            '$effective_disallowed,}$AGENT_PROC_DENIES"\n')
    if line not in action_text:
        failures.append("the composite's append line was not found; the "
                        "self-test's mutation point has drifted.")
    else:
        expect("the composite without its append line",
               check_composite(action_text.replace(line, "", 1), bash),
               "disallowed-tools lacks Read(//proc/**)")
    return failures


def self_test_contained(docs, expect):
    """Check 4's mutations, in every contained job."""
    failures = []

    def mutate(label, base, job, change, needle):
        d = dict(docs, **{base: copy.deepcopy(docs[base])})
        change(d[base]["jobs"][job])
        expect(f"{base} {job}: {label}", check_contained(d), needle)

    def env(name, value):
        return lambda j: j["steps"].append({"name": "x", "run": "true",
                                            "env": {name: value}})

    def checkout(j, pipeline):
        return next(s for s in j["steps"]
                    if _uses(s).startswith("actions/checkout@")
                    and _is_pipeline_checkout(s) == pipeline)

    def drop_persist(j):
        del checkout(j, False)["with"]["persist-credentials"]

    def pipeline_persists(j):
        checkout(j, True)["with"]["persist-credentials"] = True

    def other_repository(j):
        checkout(j, True)["with"]["repository"] = "${{ github.repository }}"

    def drop_permissions(j):
        del j["permissions"]

    def drop_agent(j):
        j["steps"] = [s for s in j["steps"] if not _is_agent(s)]

    for (base, job), allowed in CONTAINED_JOBS.items():
        for scope in ("contents", "actions") + (
                () if allowed["issues"] == "write" else ("issues", "pull-requests")):
            mutate(f"{scope}: write", base, job,
                   lambda j, s=scope: j["permissions"].update({s: "write"}),
                   f"holds {scope}: write")
        mutate("no permissions of its own", base, job, drop_permissions,
               "no permissions: mapping")
        mutate("the agent step gone", base, job, drop_agent, "runs no agent step")
        for uses in ("actions/create-github-app-token@v3",
                     "./.wing-commander-pipeline/.github/actions/wing-commander-context"):
            mutate(f"a step using {uses}", base, job,
                   lambda j, u=uses: j["steps"].append({"name": "x", "uses": u}),
                   "holds no App credential")
        for value, needle in (
                ("${{ env.WC_BOT_TOKEN }}", "'WC_BOT_TOKEN'"),
                ("${{ secrets.speckit-app-private-key }}", "'app-private-key'"),
                ("${{ secrets['speckit-app-private-key'] }}", "'app-private-key'"),
                ("${{ secrets.some-pat }}", "secrets.some-pat"),
                ("${{ secrets['some-pat'] }}", "secrets.some-pat"),
                ("${{ toJSON(secrets) }}", "secrets whole"),
                ("${{ secrets.container-registry-password }}",
                 "secrets.container-registry-password"),
                ("${{ secrets.pipeline-repo-token }}", "secrets.pipeline-repo-token")):
            mutate(f"a step env of {value}", base, job, env("X", value), needle)
        mutate("the registry password in the container's env", base, job,
               lambda j: j["container"]["env"].update(
                   X="${{ secrets.container-registry-password }}"),
               "secrets.container-registry-password in container.env.X")
        mutate("a model credential in the job's env", base, job,
               lambda j: j.update(env={"X": "${{ secrets.anthropic-api-key }}"}),
               "secrets.anthropic-api-key in env.X")
        mutate("pipeline-repo-token on another repository's checkout", base, job,
               other_repository, "secrets.pipeline-repo-token in with.token")
        mutate("pipeline-repo-token persisted", base, job, pipeline_persists,
               "secrets.pipeline-repo-token in with.token")
        mutate("a checkout that keeps its token", base, job, drop_persist,
               "without persist-credentials: false")
        if allowed["issues"] != "write":
            continue
        labels = [_name(s) for s in docs[base]["jobs"][job]["steps"]
                  if TOOL_ARGS_RE.search(_uses(s))]
        for n, label in enumerate(labels):
            def tools(j, n=n):
                return [s for s in j["steps"] if TOOL_ARGS_RE.search(_uses(s))][n]["with"]

            for deny in ACT_DENIES:
                mutate(f"{label} without {deny}", base, job,
                       lambda j, d=deny: tools(j).update({
                           "always-deny-tools": tools(j)["always-deny-tools"]
                           .replace(d, "Bash(x)")}),
                       f"always-deny-tools lacks {deny}")
            mutate(f"{label} with a deny only an expression adds", base, job,
                   lambda j: tools(j).update({
                       "always-deny-tools": tools(j)["always-deny-tools"].replace(
                           "Bash(gh api:*)", "${{ matrix.x && 'Bash(gh api:*)' }}")}),
                   "always-deny-tools lacks Bash(gh api:*)")
            for grant in ("Bash", "Bash(*)", "Bash(gh:*)", "Bash(gh pr create:*)",
                          "Bash(gh pr merge:*)", "Bash(gh issue close:*)"):
                mutate(f"{label} granting {grant}", base, job,
                       lambda j, g=grant: tools(j).update({
                           "default-allowed-tools":
                           tools(j)["default-allowed-tools"] + "," + g}),
                       f"grants {grant}: its only")
    return failures


def main():
    use_utf8_stdout()
    if not os.path.isdir(".github"):
        sys.exit("::error::run this from the repository root.")
    bash = resolve_bash()
    docs, action_text, problems = run_real(bash)
    if agent_step_count(docs) == 0:
        print("::error::Gate 181: found no claude-code-action step; the "
              "walk regressed.")
        return 1
    for p in problems:
        print(f"::error::Gate 181: {p}")
    if problems:
        return 1
    print(f"Gate 181: {agent_step_count(docs)} agent step(s): each read-only "
          f"one sets WC_BOT_TOKEN empty, each is denied /proc, and "
          f"{len(CONTAINED_JOBS)} contained agent job(s) hold no credential "
          f"but their own.")
    if "--self-test" in sys.argv[1:]:
        failures = self_test(docs, action_text, bash)
        for f in failures:
            print(f"::error::Gate 181 self-test: {f}")
        if failures:
            return 1
        print("Gate 181 self-test: every mutation was caught.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

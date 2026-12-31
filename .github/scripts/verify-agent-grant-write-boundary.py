#!/usr/bin/env python3
"""Gate -- no agent grant can write under a protected path or apply a label
(specs/146-agent-grant-write-boundary, FR-001..FR-010, contracts/
agent-grant-boundary-gate.md).

    python3 .github/scripts/verify-agent-grant-write-boundary.py
    python3 .github/scripts/verify-agent-grant-write-boundary.py --fixtures
    python3 .github/scripts/verify-agent-grant-write-boundary.py --self-test

It resolves each agent step's EFFECTIVE grant, not the literal text: the
`default-allowed-tools` of a `wing-commander-tool-args` step (or the
`--allowedTools` of an inline `claude_args`), minus every entry the same
step's own denies (`default-disallowed-tools`, `always-deny-tools`, or
`--disallowedTools`) name verbatim. Then it applies five checks:

1. Git (FR-001/003): no raw `git log`/`git diff`/`git show`, bare `Bash` or
   `Bash(git:*)`. Each takes `--output=<path>`, which writes under `.git/`.
   The one trusted form is the pristine wrapper, run by its own path
   `<trusted path>/git_read.py:*`; a look-alike path fails, and so does a
   grant or a prompt that runs it through python3.
   The same holds for a raw `git push`, whose options an allow rule cannot
   limit: the trusted form is the pipeline checkout's `git_push.py`. `sort`
   and `uniq` are refused for the same reason; Claude Code runs their
   ordinary read-only forms without a grant.
2. Act routes (FR-004/006): pr-conversation.yml's act grant holds no
   `gh issue create`, `gh issue edit`, `gh label create`, `gh api`,
   `gh pr edit`, and a `gh pr create` only beside the label denies.
3. spec-request (FR-006): no agent grant in any workflow holds a command
   that can put a label on an issue (`gh issue create`/`edit`,
   `gh label create`, `gh api`, bare `gh`). PR-label grants are ignored by
   this check only.
4. Root denies (FR-008): rendering `wing-commander-tool-args` for a root
   lifecycle (empty project) with a `no-write-paths` that omits a protected
   path still yields `Edit(<path>**)` and `Write(<path>**)` for all three,
   once each, and denies a pipeline checkout path outside the workspace.
5. Filing label (FR-005, bl-cd9207b6): no step that calls the
   `wing-commander-act-file-issue` composite passes `label: spec-request`.
   The deterministic new-spec filing step files a `spec-proposal`; only the
   owner applies spec-request, which starts intake. A `kind: pr-label` call
   passes a `head-ref` (the branch the stage named, so the labelled PR is
   the drafted one, matched on something the agent can neither reword nor
   point elsewhere), and a `kind: issue` call in a matrix job passes a
   `dedupe-key` naming `matrix.` (so two legs of one run with the same
   drafted title each file their own issue). The composite's pr-label path
   is also run against a stub `gh` (--self-test): a PR whose head is not
   `head-ref` is never labelled.
6. Always-deny renders (FR-004/006): rendering `wing-commander-tool-args`
   with an `always-deny-tools` list, a `disallowed-tools-override` and the
   same entries passed back as `extra-allowed-tools` still yields every
   always-deny entry in disallowed-tools. This is what lets checks 1-3
   subtract those entries (and only those) from a step's grant.
7. File writes: an agent that edits files is granted `Edit(./**)`, the
   checkout (an Edit rule covers the Write tool too; a `Write(<path>)` rule
   matches nothing, so it fails), and each temp file its prompt tells it to
   write, by name. A bare `Write` or `Edit`, `Edit(*)` (bare `Edit` in older
   Claude Code versions), a folder outside the checkout and a wildcard there
   fail. A prompt and each tool list its step can run with name the same temp
   files: one the list lacks would be refused, and one the prompt lacks is a
   grant nothing uses. An agent that runs `gh pr create` is granted a
   `*pr-body.md` file: Claude Code refuses a quoted `--body` that holds a
   heading, and with no file to write the agent leaves one in the checkout.

Agent steps holding a raw git log/diff/show grant when this gate was written
(T002; each is closed by the same change): board-loop.yml (two write steps),
clarify.yml, cleanup.yml, finalize.yml, implement.yml (two steps),
intake.yml, plan.yml (two steps), pr-conversation.yml (act), rebase.yml (two
steps, `git diff` only), tasks.yml (two steps).

Accepted residual gap: a broad adopter grant (bare `Bash`, `Bash(git:*)`,
`Bash(gh:*)`) added through `extra-allowed-tools` is not stopped by prefix
denies; the repo-owned grants are what this gate reads.

Fixtures (`.github/scripts/fixtures/agent-grant-write-boundary/<name>/`):
each directory holds workflow files (named as in `.github/workflows/`) or
an `action.yml` for check 4. `pass-*` must pass; every other must fail.

NOTE ON GATE NUMBERING: first registered as Gate 195; renumbered to 200
because spec 136's gate took 195 on main first.
"""
import glob
import os
import re
import shutil
import subprocess
import sys
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, HERE)
from wc_repo_files import git_env  # noqa: E402
from wc_shell_harness import (  # noqa: E402
    ensure_jq, resolve_bash, run_step, step_shell)

WORKFLOWS = os.path.join(ROOT, ".github", "workflows")
ACTIONS = os.path.join(ROOT, ".github", "actions")
TOOL_ARGS = os.path.join(ACTIONS, "wing-commander-tool-args", "action.yml")
FIXTURES = os.path.join(HERE, "fixtures", "agent-grant-write-boundary")
FILE_ISSUE_ACTION = os.path.join(ROOT, ".github", "actions",
                                 "wing-commander-act-file-issue", "action.yml")
FILE_ISSUE_STEP = "File the spin-off"
COMPOSE_STEP = "Compose tool args"

# Global options (`--no-pager`, `-c k=v` is not matched) may sit before the
# subcommand.
# Each option starts with a word character after its dashes, so a run of
# dashes splits only one way (CodeQL py/redos on the earlier `--?[\w-]+`).
GIT_RAW = re.compile(
    r"^Bash\(git\s+(?:(?:-[Cc]|--git-dir|--work-tree|--namespace)"
    r"(?:\s+[^\s-]\S*|=\S+)\s+|--?\w[\w-]*\s+)*(log|diff|show)\b")
GIT_RAW_PUSH = re.compile(GIT_RAW.pattern.replace("log|diff|show", "push"))
PUSH_WRAPPER = re.compile(
    r"^Bash\(\.wing-commander-pipeline/\.github/scripts/git_push\.py:\*\)$")
# How git_push.py and git_read.py start themselves; git_push.py's docstring
# says why not `env -S`.
SCRIPT_HEAD = '#!/bin/sh\n"exec" "python3" "-I" "$0" "$@"\n'
GIT_BROAD = re.compile(r"^Bash\(git(:\*| \*|\*)?\)$")
WRAPPER = re.compile(
    r"^Bash\((\.wing-commander-pipeline/\.github/scripts|"
    r"\.github/scripts|\$\{\{ runner\.temp \}\}/wc-pristine/scripts)/"
    r"git_read\.py(:\*)?\)$")
FILE_TOOLS = ("Edit", "Write", "MultiEdit", "NotebookEdit")
# Where a file grant may point: the checkout (relative, or by its
# `workspace` output), one named file in the runner temp folder or in
# /tmp/wing-commander, or the one path a step computed (`outputs.path`).
_TEMP_DIR = (r"/(?:\$\{\{ (?:runner\.temp|steps\.[\w-]+\.outputs\.runner-temp) "
             r"\}\}|/tmp/wing-commander)")
TEMP_FILE = re.compile(_TEMP_DIR + r"/([\w-][\w.-]*)")
FILE_PATH = re.compile(
    r"(?!\*$)(?:\./)?[\w*-][^{}$~]*|\./\*\*|"
    r"/\$\{\{ steps\.[\w-]+\.outputs\.workspace \}\}/[^{}$~]+|"
    + TEMP_FILE.pattern + r"|/\$\{\{ steps\.[\w-]+\.outputs\.path \}\}")
# Temp files a prompt names for the agent to read, never to write.
READ_ONLY_TEMP = {"implement-previous-attempt.md", "board-review-findings.json",
                  "board-bound-answer.md"}
PROMPT_TEMP = re.compile(
    r"\$\{\{ (?:runner\.temp|steps\.[\w-]+\.outputs\.runner-temp) \}\}"
    r"/([\w-]+(?:\.[\w-]+)*)|\bto\s+/tmp/wing-commander/([\w-]+(?:\.[\w-]+)*)")
# A step that picks one of two tool lists by route: the list each file of
# its prompt belongs to. Every other file belongs to every list.
ROUTE_FILES = {"act-fold-section.md": "tool-args-act-fold",
               "pr-conversation-commit-message-fold.txt": "tool-args-act",
               "pr-conversation-pr-body.md": "tool-args-act"}
GUIDANCE_REF = re.compile(r"steps\.([\w-]+)\.outputs\.guidance")
ALLOWED_REF = re.compile(r"steps\.([\w-]+)\.outputs\.allowed-tools")
GIT_WRAPPER_LIKE = re.compile(r"git_read\.py")
# Either script as an interpreter's first argument after its flags, in a
# prompt whose `${{ }}` expressions via_interpreter has replaced. Prose that
# names python3 and then the script is not a call. Each part can match a text
# only one way, so no text makes the search backtrack exponentially.
VIA_INTERPRETER = re.compile(
    r"\bpython[\d.]*(?:[\s\\]+['\"]?-[^\s`\\]+)*[\s\\]+['\"]?[^\s`\\]*?"
    r"\bgit_(?:read|push)\.py")
EXPRESSION = re.compile(r"\$\{\{.*?\}\}", re.S)
LABEL_WRITES = ("gh issue create", "gh issue edit", "gh label create",
                "gh api")
PR_LABEL_WRITES = ("gh pr edit",)
PR_CREATE = "gh pr create"
PR_CREATE_DENIES = ("Bash(gh pr create*--label*)", "Bash(gh pr create*-l *)",
                    "Bash(gh pr create*-l?*)")
PIPELINE_ANYWHERE = "Edit(//**/.wing-commander-pipeline/**)"
PROTECTED_PATHS = (".claude/", ".git/", ".wing-commander-pipeline/")


def split(csv):
    return [e.strip() for e in (csv or "").split(",") if e.strip()]


def bash_prefix(entry):
    """The command text of a `Bash(...)` entry without its wildcard tail,
    or None for any other tool."""
    if not (entry.startswith("Bash(") and entry.endswith(")")):
        return None
    cmd = entry[5:-1]
    for tail in (":*", " *"):
        if cmd.endswith(tail):
            cmd = cmd[:-len(tail)]
    return cmd.rstrip("*").strip()


def broad(entry):
    """True for a grant that reaches every shell command: bare `Bash`, or a
    `Bash(...)` whose prefix is empty once its wildcard is stripped
    (`Bash(*)`, `Bash(:*)`, `Bash( *)`)."""
    return entry == "Bash" or bash_prefix(entry) in ("", ":")


def flag_value(args, flag):
    """The value of a CLI flag in a claude_args string, whether it is
    double-quoted, single-quoted or a bare word; "" when absent."""
    m = re.search(re.escape(flag) + r'''\s+(?:"([^"]*)"|'([^']*)'|(\S+))''',
                  args)
    if not m:
        return ""
    return next(g for g in m.groups() if g is not None)


def under(prefix, names):
    """True when a Bash command prefix is one of `names` or a narrower form
    of one (`gh api graphql`, `gh issue edit 5`)."""
    if prefix is None:
        return False
    return any(prefix == n or prefix.startswith(n + " ")
               # A parent group grant (`gh issue`, `gh label`) holds the write.
               or n.startswith(prefix + " ") for n in names)


def grants(path):
    """Yield (workflow, job, step, allowed list, denied list, label) for
    every agent step of one workflow file."""
    doc = yaml.safe_load(open(path, encoding="utf-8")) or {}
    wf = os.path.basename(path)
    for job_id, job in (doc.get("jobs") or {}).items():
        for i, step in enumerate((job or {}).get("steps") or []):
            step = step or {}
            name = step.get("name") or step.get("id") or f"#{i}"
            w = step.get("with") or {}
            if str(step.get("uses", "")).endswith("wing-commander-tool-args"):
                # Only `always-deny-tools` removes a grant: check 6 proves the
                # action renders it into disallowed-tools whatever override
                # or extra-allowed input the caller passes. A
                # `default-disallowed-tools` entry is replaced wholesale by
                # `disallowed-tools-override` and dropped when the same entry
                # is extra-allowed, so it is no deny the gate may count.
                denied = split(w.get("always-deny-tools"))
                # A whole-input expression (`${{ inputs.x }}`) is an
                # adopter-supplied grant the gate cannot read; any entry that
                # names a tool (`Bash(...)`, even with an expression inside
                # it) or is written literally is checked like any other. The
                # override input replaces the defaults at run time, so its
                # literal entries are checked too.
                def readable(e):
                    return "${{" not in e or e.startswith(
                        ("Bash",) + FILE_TOOLS)
                extra = [e for e in split(w.get("extra-allowed-tools"))
                         + split(w.get("allowed-tools-override"))
                         if readable(e)]
                allowed = [e for e in split(w.get("default-allowed-tools"))
                           + extra if e not in denied]
                yield wf, job_id, name, allowed, denied, str(
                    w.get("step-label", ""))
            args = w.get("claude_args")
            if isinstance(args, str) and "--allowedTools" in args:
                m = flag_value(args, "--allowedTools")
                d = flag_value(args, "--disallowedTools")
                denied = split(d)
                allowed = [e for e in split(m) if e not in denied]
                yield wf, job_id, name, allowed, denied, ""


def check_git(g):
    wf, job, step, allowed, denied, _label = g
    out = []
    for e in denied:
        if WRAPPER.match(e):
            out.append(f"(1 git) {wf} job {job!r} step {step!r}: deny {e!r} "
                       f"blocks the git_read.py wrapper, the only git "
                       f"log/diff/show form an agent may use; deny the raw "
                       f"git forms instead.")
    for e in allowed:
        where = f"{wf} job {job!r} step {step!r}: grant {e!r}"
        if broad(e) or GIT_BROAD.match(e) or GIT_RAW.match(e):
            out.append(f"(1 git) {where} -- git log/diff/show take "
                       f"--output=<path>; use the pristine git_read.py "
                       f"wrapper grant instead.")
        elif GIT_RAW_PUSH.match(e):
            out.append(f"(1 git) {where} -- a rule for raw git push allows "
                       f"every option it takes; grant the pipeline "
                       f"checkout's git_push.py instead.")
        elif under(bash_prefix(e), ("sort", "uniq")):
            out.append(f"(1 git) {where} -- an allow rule cannot limit its "
                       f"arguments; drop it, the ordinary read-only forms "
                       f"run without one.")
        elif "git_push" in e and not PUSH_WRAPPER.match(e):
            out.append(f"(1 git) {where} -- grant git_push.py only as the "
                       f"pipeline checkout's copy run by its own path, not "
                       f"through python3 (see git_push.py).")
        elif GIT_WRAPPER_LIKE.search(e) and not WRAPPER.match(e):
            out.append(f"(1 git) {where} -- not the trusted copy of "
                       f"git_read.py run by its own path (not through "
                       f"python3, see git_push.py).")
    return out


def check_files(g):
    """Check 7: a file grant stays in the checkout or names one temp file."""
    wf, job, step, allowed, _denied, _label = g
    out = []
    for e in allowed:
        tool, paren, path = e.partition("(")
        if tool not in FILE_TOOLS:
            continue
        path = path[:-1] if e.endswith(")") else path
        if paren and tool != "Edit":
            out.append(f"(7 files) {wf} job {job!r} step {step!r}: grant "
                       f"{e!r} matches nothing; Claude Code reads a path only "
                       f"from an Edit(<path>) rule, which covers every "
                       f"file-writing tool.")
        elif not paren or not FILE_PATH.fullmatch(path) or ".." in path:
            out.append(f"(7 files) {wf} job {job!r} step {step!r}: grant "
                       f"{e!r} is not limited to the checkout; grant "
                       f"`Edit(./**)` and each temp file by name.")
    return out


def check_prompt_files(path):
    """Check 7: an agent step's prompt and each of its tool lists name the
    same temp files."""
    doc = yaml.safe_load(open(path, encoding="utf-8")) or {}
    wf = os.path.basename(path)
    out = []
    for job_id, job in (doc.get("jobs") or {}).items():
        steps = [s or {} for s in (job or {}).get("steps") or []]
        by_id = {s.get("id"): s.get("with") or {} for s in steps}
        for step in steps:
            w = step.get("with") or {}
            lists = {r: split(by_id.get(r, {}).get("default-allowed-tools"))
                     for r in ALLOWED_REF.findall(
                         str(w.get("claude_args", "")))}
            if not any(e.startswith(FILE_TOOLS)
                       for es in lists.values() for e in es):
                continue
            prompt = str(w.get("prompt", ""))
            named = {a or b for a, b in PROMPT_TEMP.findall(prompt)}
            named |= {str(by_id.get(r, {}).get("scratch-filename"))
                      for r in GUIDANCE_REF.findall(prompt)}
            named -= READ_ONLY_TEMP
            for r, entries in sorted(lists.items()):
                granted = {m.group(1) for e in entries
                           if e.startswith(FILE_TOOLS)
                           for m in [TEMP_FILE.search(e)] if m}
                needed = {f for f in named if ROUTE_FILES.get(f, r) == r}
                where = (f"(7 files) {wf} job {job_id!r} step "
                         f"{step.get('name')!r} tool list {r!r}")
                for f in sorted(needed - granted):
                    out.append(f"{where}: the prompt names temp file {f!r}, "
                               f"which the agent is not granted to write.")
                for f in sorted(granted - needed):
                    out.append(f"{where}: the agent is granted temp file "
                               f"{f!r}, which its prompt does not name for "
                               f"this list.")
                if (any(bash_prefix(e) == PR_CREATE for e in entries)
                        and not any(f.endswith("pr-body.md")
                                    for f in granted)):
                    out.append(f"{where}: the agent runs `gh pr create` with "
                               f"no `*pr-body.md` temp file to write the "
                               f"body to for --body-file.")
    return out


def via_interpreter(text):
    """Each call in `text` that runs either script through an interpreter."""
    # An expression stands for one word of the text around it, and can hold
    # prompt text of its own (`format('...')`), so both are searched.
    texts = [EXPRESSION.sub("EXPR", text)] + EXPRESSION.findall(text)
    return [m.group(0) for t in texts for m in VIA_INTERPRETER.finditer(t)]


def check_prompt_interpreter(path):
    """No agent prompt runs git_read.py or git_push.py through python3: the
    grant is the script's own path, so that call is refused."""
    doc = yaml.safe_load(open(path, encoding="utf-8")) or {}
    out = []
    for job_id, job in (doc.get("jobs") or {}).items():
        for step in (job or {}).get("steps") or []:
            w = (step or {}).get("with") or {}
            for call in via_interpreter(str(w.get("prompt", ""))):
                out.append(f"(1 git) {os.path.basename(path)} job "
                           f"{job_id!r} step {step.get('name')!r}: the "
                           f"prompt says {call!r}; name the script by "
                           f"its own path (see git_push.py).")
    return out


def check_composite_text(actions=ACTIONS):
    """The same for the prompt text a composite renders (the push sentence in
    wing-commander-commit-message-guidance), which a step holds in `env:`."""
    out = []
    for path in sorted(glob.glob(os.path.join(actions, "*", "action.yml"))):
        doc = yaml.safe_load(open(path, encoding="utf-8")) or {}
        for step in (doc.get("runs") or {}).get("steps") or []:
            for key, text in ((step or {}).get("env") or {}).items():
                for call in via_interpreter(str(text)):
                    out.append(f"(1 git) {os.path.basename(actions)}/"
                               f"{os.path.basename(os.path.dirname(path))} "
                               f"{key} says {call!r}; name the script "
                               f"by its own path (see git_push.py).")
    return out


def check_composite_text_detects():
    """check_composite_text fails when the shipped push sentence goes back
    through python3."""
    name = "wing-commander-commit-message-guidance"
    with open(os.path.join(ACTIONS, name, "action.yml"),
              encoding="utf-8") as fh:
        shipped = fh.read()
    mutated = shipped.replace("Push with `", "Push with `python3 -I ")
    with tempfile.TemporaryDirectory() as tmp:
        os.mkdir(os.path.join(tmp, name))
        with open(os.path.join(tmp, name, "action.yml"), "w",
                  encoding="utf-8") as fh:
            fh.write(mutated)
        if mutated == shipped or not check_composite_text(tmp):
            return ["check_composite_text did not refuse a push sentence that "
                    "runs git_push.py through python3."]
    return []


def check_act(g):
    wf, job, step, allowed, denied, label = g
    # The act step's label is "pr-conversation.act".
    if wf != "pr-conversation.yml" or label != "pr-conversation.act":
        return []
    out = []
    for e in allowed:
        p = bash_prefix(e)
        where = f"{wf} job {job!r} step {step!r}: grant {e!r}"
        if broad(e) or p == "gh":
            out.append(f"(2 act) {where} -- bare gh/Bash reaches every "
                       f"issue and label write.")
        elif under(p, LABEL_WRITES + PR_LABEL_WRITES):
            out.append(f"(2 act) {where} -- an act route files and labels "
                       f"through the deterministic post-agent step.")
        elif p == PR_CREATE and not all(d in denied for d in PR_CREATE_DENIES):
            out.append(f"(2 act) {where} -- gh pr create without the label "
                       f"denies {', '.join(PR_CREATE_DENIES)}.")
    return out


def check_spec_request(g):
    wf, job, step, allowed, _denied, _label = g
    out = []
    for e in allowed:
        p = bash_prefix(e)
        if broad(e) or p == "gh" or under(p, LABEL_WRITES):
            out.append(f"(3 spec-request) {wf} job {job!r} step {step!r}: "
                       f"grant {e!r} can put spec-request on an issue; only "
                       f"a deterministic step and the owner apply it.")
    return out


FILE_ISSUE = "wing-commander-act-file-issue"


def check_filing_labels(path):
    """Check 5: a deterministic filing step never applies spec-request."""
    doc = yaml.safe_load(open(path, encoding="utf-8")) or {}
    wf = os.path.basename(path)
    out = []
    for job_id, job in (doc.get("jobs") or {}).items():
        matrix = bool(((job or {}).get("strategy") or {}).get("matrix"))
        for i, step in enumerate((job or {}).get("steps") or []):
            step = step or {}
            if not str(step.get("uses", "")).endswith(FILE_ISSUE):
                continue
            w = step.get("with") or {}
            label = str(w.get("label", "")).strip()
            kind = str(w.get("kind", "")).strip()
            name = step.get("name") or step.get("id") or f"#{i}"
            where = f"(5 filing label) {wf} job {job_id!r} step {name!r}"
            if label == "spec-request":
                out.append(f"{where}: files with label spec-request; a "
                           f"new-spec spin-off is a spec-proposal -- only "
                           f"the owner applies spec-request.")
            head = str(w.get("head-ref", "")).strip()
            if kind == "pr-label" and not head:
                out.append(f"{where}: labels a PR with no head-ref, so any "
                           f"bot PR of the window the agent names is "
                           f"labelled, not the one it drafted.")
            elif kind == "pr-label":
                out += check_target_recovery(job, w, head, where)
            if (kind == "issue" and matrix
                    and "matrix." not in str(w.get("dedupe-key", ""))):
                out.append(f"{where}: a matrix job's dedupe-key does not "
                           f"name its leg (matrix.*), so two legs of one "
                           f"run drafting the same title file one issue.")
    return out


def check_target_recovery(job, w, head, where):
    """The step whose output is a pr-label call's `target`, when it recovers
    the URL from GitHub (`gh pr list`), finds it by the same head ref the
    call checks (`--head "$VAR"`, VAR bound to `head`) and never by title,
    which the agent may reword."""
    m = re.search(r"steps\.([\w-]+)\.outputs\.", str(w.get("target", "")))
    src = next((st for st in (job or {}).get("steps") or []
                if m and (st or {}).get("id") == m.group(1)), None)
    run = str((src or {}).get("run") or "")
    if "gh pr list" not in run:
        return []
    names = [k for k, v in ((src or {}).get("env") or {}).items()
             if str(v).strip() == head]
    out = []
    if not any(re.search(r'--head\s+"?\$\{?' + re.escape(n) + r'\b', run)
               for n in names):
        out.append(f"{where}: its target's recovery step {src.get('id')!r} "
                   f"lists PRs without `--head` on the head-ref {head!r}, so "
                   f"it can recover a PR the label step then refuses.")
    if re.search(r"\.title\s*==", run):
        out.append(f"{where}: its target's recovery step {src.get('id')!r} "
                   f"matches a PR by title, which the agent may reword.")
    return out


def run_workflows(paths):
    out = []
    for path in paths:
        for g in grants(path):
            out += check_git(g) + check_act(g) + check_spec_request(g)
            out += check_files(g)
        out += check_filing_labels(path) + check_prompt_files(path)
        out += check_prompt_interpreter(path)
    return out


def check_root_denies(action_path):
    """Check 4: render the action's compose step for a root lifecycle."""
    doc = yaml.safe_load(open(action_path, encoding="utf-8"))
    script = ""
    for step in (doc.get("runs") or {}).get("steps") or []:
        if (step or {}).get("name") == COMPOSE_STEP:
            script = step.get("run") or ""
    if not script:
        return [f"(4 root) {action_path}: no step named {COMPOSE_STEP!r}."]
    bash = resolve_bash()
    out = []
    for nwp in ("", ".claude/", "specs/", ".git/,.wing-commander-pipeline/"):
        tmp = tempfile.mkdtemp(prefix="wc-agent-grant-")
        try:
            env = {"STEP_LABEL": "gate-agent-grant", "DEFAULT_ALLOWED": "Read",
                   "DEFAULT_DISALLOWED": "WebFetch", "EXTRA_ALLOWED": "",
                   "EXTRA_DISALLOWED": "", "ALLOWED_OVERRIDE": "__unset__",
                   "DISALLOWED_OVERRIDE": "__unset__", "NO_WRITE_PATHS": nwp,
                   "PROJECT": "", "PROJECT_DENY": "", "ALWAYS_DENY": "",
                   "GITHUB_ACTION_PATH": os.path.dirname(
                       os.path.abspath(action_path))}
            rc, text, outputs, _ = run_step(
                bash, script, tmp, env, tmp,
                shell=step_shell(action_path, COMPOSE_STEP))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        if rc != 0:
            out.append(f"(4 root) compose step exited {rc} for "
                       f"no-write-paths={nwp!r}: {text.strip()[:200]}")
            continue
        denied = outputs.get("disallowed-tools", "").split(",")
        for p in PROTECTED_PATHS:
            for tool in ("Edit", "Write"):
                want = f"{tool}({p}**)"
                n = denied.count(want)
                if n != 1:
                    out.append(f"(4 root) root lifecycle with no-write-paths="
                               f"{nwp!r}: {want} appears {n} times in "
                               f"disallowed-tools, expected exactly once.")
        if PIPELINE_ANYWHERE not in denied:
            out.append(f"(4 root) root lifecycle with no-write-paths={nwp!r}: "
                       f"{PIPELINE_ANYWHERE} is missing from "
                       f"disallowed-tools.")
    return out


ALWAYS_DENY_SAMPLE = ("Bash(gh issue create:*)", "Bash(gh api:*)",
                      "Bash(gh pr create*--label*)")


def check_always_deny(action_path):
    """Check 6: every always-deny entry survives an override and an
    extra-allowed copy of itself."""
    doc = yaml.safe_load(open(action_path, encoding="utf-8"))
    script = ""
    for step in (doc.get("runs") or {}).get("steps") or []:
        if (step or {}).get("name") == COMPOSE_STEP:
            script = step.get("run") or ""
    if not script:
        return [f"(6 always-deny) {action_path}: no step named "
                f"{COMPOSE_STEP!r}."]
    bash = resolve_bash()
    sample = ",".join(ALWAYS_DENY_SAMPLE)
    out = []
    for override in ("__unset__", "WebFetch"):
        tmp = tempfile.mkdtemp(prefix="wc-agent-grant-")
        try:
            env = {"STEP_LABEL": "gate-agent-grant",
                   "DEFAULT_ALLOWED": "Read", "DEFAULT_DISALLOWED": "WebFetch",
                   "EXTRA_ALLOWED": sample, "EXTRA_DISALLOWED": "",
                   "ALLOWED_OVERRIDE": "__unset__",
                   "DISALLOWED_OVERRIDE": override, "NO_WRITE_PATHS": "",
                   "PROJECT": "", "PROJECT_DENY": "", "ALWAYS_DENY": sample,
                   "GITHUB_ACTION_PATH": os.path.dirname(
                       os.path.abspath(action_path))}
            rc, text, outputs, _ = run_step(
                bash, script, tmp, env, tmp,
                shell=step_shell(action_path, COMPOSE_STEP))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        if rc != 0:
            out.append(f"(6 always-deny) compose step exited {rc} with "
                       f"disallowed-tools-override={override!r}: "
                       f"{text.strip()[:200]}")
            continue
        denied = outputs.get("disallowed-tools", "").split(",")
        for want in ALWAYS_DENY_SAMPLE:
            if want not in denied:
                out.append(f"(6 always-deny) with disallowed-tools-override="
                           f"{override!r} and the entry extra-allowed, "
                           f"{want} is missing from disallowed-tools.")
    return out


STUB_GH = r"""#!/usr/bin/env bash
printf '%s\n' "$*" >> "$STUB_LOG"
case "$1 $2" in
  "pr view") printf '%s' "$STUB_PR" ;;
  "label list") printf '%s\n' "$STUB_LABEL" ;;
esac
exit 0
"""


def run_pr_label(action_path, head, pr_head):
    """Run the composite's filing step (kind=pr-label) against a stub `gh`
    that serves an open bot PR with head `pr_head`; return (rc, url,
    whether `gh pr edit` ran, output)."""
    doc = yaml.safe_load(open(action_path, encoding="utf-8"))
    script = next(((st or {}).get("run") or "" for st in
                   (doc.get("runs") or {}).get("steps") or []
                   if (st or {}).get("name") == FILE_ISSUE_STEP), "")
    tmp = tempfile.mkdtemp(prefix="wc-act-file-issue-")
    try:
        bindir = os.path.join(tmp, "bin")
        os.makedirs(bindir)
        gh = os.path.join(bindir, "gh")
        with open(gh, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(STUB_GH)
        os.chmod(gh, 0o755)
        log = os.path.join(tmp, "gh.log")
        open(log, "w").close()
        env = {"GH_TOKEN": "dummy", "GITHUB_REPOSITORY": "o/r",
               "KIND": "pr-label", "LABEL": "permission-request",
               "TITLE": "", "BODY": "", "DEDUPE_KEY": "",
               "TARGET": "https://github.com/o/r/pull/7", "HEAD_REF": head,
               "BOT_LOGIN": "bot[bot]", "LEG_START": "2026-01-01T00:00:00Z",
               "STUB_LOG": log, "STUB_LABEL": "permission-request",
               "STUB_PR": ('{"state":"OPEN","author":{"login":"bot[bot]"},'
                           '"createdAt":"2026-01-02T00:00:00Z",'
                           '"headRefName":"%s"}' % pr_head),
               "PATH": bindir + os.pathsep + os.environ["PATH"]}
        rc, text, outputs, _ = run_step(
            resolve_bash(), script, tmp, env, tmp, path_prepend=bindir,
            shell=step_shell(action_path, FILE_ISSUE_STEP))
        edited = any(line.startswith("pr edit")
                     for line in open(log, encoding="utf-8"))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return rc, outputs.get("url", ""), edited, text


def check_file_issue_pr_label(action_path=FILE_ISSUE_ACTION):
    """Check 5's behaviour half: the pr-label path labels only the PR whose
    head is the head-ref the stage named."""
    ensure_jq()
    out = []
    branch = "wc-permission-request/1-1-leg-0"
    for head, pr_head, want in ((branch, branch, True),
                                (branch, "some-other-bot-branch", False),
                                ("", branch, False)):
        rc, url, edited, text = run_pr_label(action_path, head, pr_head)
        if rc != 0 or edited != want or bool(url) != want:
            out.append(f"(5 filing label) act-file-issue pr-label with "
                       f"head-ref={head!r} on a PR whose head is "
                       f"{pr_head!r}: rc={rc} labelled={edited} url={url!r},"
                       f" expected labelled={want}. {text.strip()[:200]}")
    return out


def run_fixture(path):
    action = os.path.join(path, "action.yml")
    if os.path.exists(action):
        return check_root_denies(action) + check_always_deny(action)
    return run_workflows(sorted(glob.glob(os.path.join(path, "*.yml"))))


def check_script_start(name, here=HERE):
    """An agent can run the script by its path in every supported image."""
    path = os.path.join(here, name)
    if not os.path.exists(path):
        return [f"(1 git) {name} is missing."]
    with open(path, encoding="utf-8") as fh:
        head = fh.readline() + fh.readline()
    if head != SCRIPT_HEAD:
        return [f"(1 git) {name} starts with {head!r}, not {SCRIPT_HEAD!r}, "
                f"which runs it as `python3 -I` in every supported image."]
    if not os.access(path, os.X_OK):
        return [f"(1 git) {name} is not executable, so an agent cannot run "
                f"it by its path."]
    return []


def check_read_script():
    """git_read.py, run by its path as an agent runs it, prints history,
    refuses the rest and never reads PYTHONPATH."""
    out = check_script_start("git_read.py")
    if out:
        return out
    with tempfile.TemporaryDirectory() as tmp:
        env = dict(git_env(), GIT_CONFIG_GLOBAL=os.devnull,
                   GIT_CONFIG_NOSYSTEM="1", GIT_AUTHOR_NAME="t",
                   GIT_AUTHOR_EMAIL="t@example.com", GIT_COMMITTER_NAME="t",
                   GIT_COMMITTER_EMAIL="t@example.com")
        planted = os.path.join(tmp, "planted")
        work = os.path.join(tmp, "work")
        os.mkdir(planted)
        # A module only a run without `-I` would import.
        with open(os.path.join(planted, "subprocess.py"), "w",
                  encoding="utf-8") as fh:
            fh.write("raise SystemExit('not isolated: PYTHONPATH was read')\n")
        env["PYTHONPATH"] = planted

        def run(*cmd, cwd=work):
            return subprocess.run(cmd, cwd=cwd, env=env, text=True,
                                  capture_output=True)
        run("git", "init", "-q", "work", cwd=tmp)
        run("git", "commit", "-q", "--allow-empty", "-m", "a b")
        script = (os.path.join(HERE, "git_read.py"),)
        if os.name == "nt":
            script = (sys.executable, "-I") + script
        log = run(*script, "log", "-1", "--format=%s %an")
        if log.returncode != 0 or log.stdout.strip() != "a b t":
            out.append(f"(1 git) git_read.py run by its path did not print "
                       f"history: {(log.stderr or log.stdout).strip()}")
        if run(*script, "status").returncode != 2:
            out.append("(1 git) git_read.py run by its path did not refuse "
                       "a subcommand it does not take.")
    return out


def check_via_interpreter_regex():
    """via_interpreter finds an interpreter call of either script and leaves
    a plain call, or another python3 command beside one, alone. It stays fast
    on long runs of expressions and of flags."""
    import time
    failures = []
    # Short enough that a pattern that backtracks fails instead of hanging.
    for part, count in (("${{}}", 18), ("\\-a", 24)):
        start = time.monotonic()
        via_interpreter("python " + part * count + " !")
        if time.monotonic() - start > 1.0:
            failures.append(f"via_interpreter backtracks on a run of {part!r}")
    for text, want in (
            ("run `python3 -I .github/scripts/git_read.py log`", True),
            ("run python3 -I\n   x/git_read.py log", True),
            ("run `python3 -I ${{ runner.temp }}/x/git_push.py`", True),
            ("run python3 -I ${{ format('{0}/x', runner.temp) }}/git_read.py",
             True),
            ("run python3 -I \\\n  $PIPE/git_read.py log", True),
            ("${{ x && format('those `python3 -I y/git_read.py diff` lists "
             "in {0}', z) || '' }}", True),
            ("run python3 -I ${{ a ||\n  b }}/git_read.py", True),
            ("${{ x && format('run `y/git_read.py diff`') }}", False),
            ("run `x/git_read.py log`", False),
            ("python3 is denied.\n- To read history run x/git_read.py", False),
            ("Do not use python3. Run x/git_read.py log", False),
            ("run `python3 x.py`, then `y/git_read.py log`", False),
            ("python3 is not needed.\n\nRun y/git_read.py log", False)):
        if bool(via_interpreter(text)) != want:
            failures.append(f"via_interpreter on {text!r}: expected {want}")
    return failures


def check_push_script():
    """git_push.py runs a plain push to `origin` and refuses the rest."""
    if not os.path.exists(os.path.join(HERE, "git_push.py")):
        # Reported, not raised, so the grant findings still print.
        return ["(1 git) git_push.py, the one push form an agent may be "
                "granted, is missing."]
    sys.path.insert(0, HERE)
    import git_push
    fixed = ["git", "push", "--receive-pack=git-receive-pack"]
    out = []
    draft = "refs/heads/spec-draft/012-a_b.c"
    for argv, runs in (
            ([], []), (["origin"], ["origin"]),
            (["origin", "HEAD"], ["origin", "HEAD"]),
            (["origin", "spec-draft/012-a_b.c"],
             ["origin", f"{draft}:{draft}"]),
            (["origin", draft], ["origin", f"{draft}:{draft}"]),
            (["origin", "HEAD:plan/012-x"],
             ["origin", "HEAD:refs/heads/plan/012-x"]),
            (["origin", "HEAD:refs/heads/plan/012-x"],
             ["origin", "HEAD:refs/heads/plan/012-x"])):
        if git_push.refusal(argv) or git_push.command(argv) != fixed + runs:
            out.append(f"(1 git) git_push.py does not run {argv!r} as "
                       f"{runs!r}.")
    for argv in (["-u", "origin", "x"], ["origin", "x", "--set-upstream"],
                 ["--anything"], ["origin", "--", "x"], ["origin", "-f"],
                 ["."], ["/tmp/x", "HEAD"], ["https://example.com/x"],
                 ["x::y"], [""], ["origin", "+x"], ["origin", ":x"],
                 ["origin", "x:"], ["origin", "a b"], ["origin", "x\n"],
                 ["origin", "x:y:z"], ["origin", "refs/heads/*"],
                 ["origin", "refs/tags/v0"], ["origin", "x:refs/tags/v0"],
                 ["origin", "HEAD:refs/notes/x"], ["origin", "HEAD:HEAD"],
                 ["origin", "HEAD:heads/x"], ["origin", "heads/x"]):
        if not git_push.refusal(argv):
            out.append(f"(1 git) git_push.py accepts {argv!r}.")
    # End to end: a branch reaches a bare `origin`, and a refused call
    # leaves it alone.
    with tempfile.TemporaryDirectory() as tmp:
        env = dict(git_env(), GIT_CONFIG_GLOBAL=os.devnull,
                   GIT_CONFIG_NOSYSTEM="1", GIT_AUTHOR_NAME="t",
                   GIT_AUTHOR_EMAIL="t@example.com", GIT_COMMITTER_NAME="t",
                   GIT_COMMITTER_EMAIL="t@example.com")

        def run(*cmd, cwd=tmp):
            return subprocess.run(cmd, cwd=cwd, env=env, text=True,
                                  capture_output=True)
        work = os.path.join(tmp, "work")
        run("git", "init", "-q", "--bare", "origin.git")
        run("git", "init", "-q", "-b", "topic", "work")
        run("git", "remote", "add", "origin", "../origin.git", cwd=work)
        run("git", "commit", "-q", "--allow-empty", "-m", "x", cwd=work)
        # A module only a run without `-I` would import.
        planted = os.path.join(tmp, "planted")
        os.mkdir(planted)
        with open(os.path.join(planted, "re.py"), "w", encoding="utf-8") as fh:
            fh.write("raise SystemExit('not isolated: PYTHONPATH was read')\n")
        env["PYTHONPATH"] = planted
        # As an agent runs it: by its path, through its own first lines.
        script = (os.path.join(HERE, "git_push.py"),)
        unrunnable = check_script_start("git_push.py")
        if unrunnable:
            return out + unrunnable
        if os.name == "nt":
            script = (sys.executable, "-I") + script
        refused = run(*script, "-u", "origin", "topic", cwd=work)
        before = run("git", "branch", cwd=os.path.join(tmp, "origin.git"))
        pushed = run(*script, "origin", "topic", cwd=work)
        after = run("git", "branch", cwd=os.path.join(tmp, "origin.git"))
        if refused.returncode != 2 or before.stdout.strip():
            out.append("(1 git) git_push.py ran a push it should refuse.")
        if pushed.returncode != 0 or "topic" not in after.stdout:
            out.append(f"(1 git) git_push.py did not push a branch: "
                       f"{pushed.stderr.strip()}")
        # A short name that is not a branch is not pushed as another ref.
        run("git", "tag", "v0", cwd=work)
        short = run(*script, "origin", "v0", cwd=work)
        run(*script, "origin", "HEAD:next", cwd=work)
        refs = run("git", "for-each-ref", "--format=%(refname)",
                   cwd=os.path.join(tmp, "origin.git")).stdout.split()
        if short.returncode == 0 or refs != ["refs/heads/next",
                                             "refs/heads/topic"]:
            out.append(f"(1 git) git_push.py pushed something that is not a "
                       f"branch: origin holds {refs}.")
    return out


def check_push_script_isolation():
    """check_push_script with GIT_DIR set, as a git hook sets it,
    leaves the repository GIT_DIR names alone."""
    saved = os.environ.get("GIT_DIR")
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run(["git", "init", "-q", "--bare", tmp], env=git_env(),
                       check=True)
        config = os.path.join(tmp, "config")
        with open(config, encoding="utf-8") as fh:
            before = fh.read()
        os.environ["GIT_DIR"] = tmp
        try:
            check_push_script()
        finally:
            del os.environ["GIT_DIR"]
            if saved is not None:
                os.environ["GIT_DIR"] = saved
        refs = subprocess.run(["git", "-C", tmp, "for-each-ref"],
                              env=git_env(), text=True, capture_output=True)
        with open(config, encoding="utf-8") as fh:
            after = fh.read()
    if refs.stdout or after != before:
        return ["(1 git) with GIT_DIR set, the git_push.py check ran in "
                "that repository instead of its own."]
    return []


def run_fixtures():
    failures = []
    dirs = sorted(d for d in glob.glob(os.path.join(FIXTURES, "*"))
                  if os.path.isdir(d))
    if not dirs:
        return [f"no fixtures under {FIXTURES}"]
    for d in dirs:
        name = os.path.basename(d)
        found = run_fixture(d)
        if name.startswith("pass-"):
            if found:
                failures.append(f"fixture {name} should pass, got: {found}")
        elif not found:
            failures.append(f"fixture {name} should fail the gate and "
                            f"passed -- the gate cannot fail its subject.")
    return failures


def check_git_raw_regex():
    """GIT_RAW finds log/diff/show behind global options and stays linear
    on a long run of dashes (no catastrophic backtracking)."""
    import time
    failures = []
    for entry, want in (("Bash(git log:*)", True),
                        ("Bash(git --no-pager log:*)", True),
                        ("Bash(git --no-pager -p diff:*)", True),
                        ("Bash(git -C . diff:*)", True),
                        ("Bash(git -c k=v log:*)", True),
                        ("Bash(git --git-dir=.git show:*)", True),
                        ("Bash(git status:*)", False)):
        if bool(GIT_RAW.match(entry)) != want:
            failures.append(f"GIT_RAW on {entry!r}: expected {want}")
    hostile = "Bash(git -" + "-- -" * 5000 + "!"
    start = time.monotonic()
    GIT_RAW.match(hostile)
    if time.monotonic() - start > 1.0:
        failures.append("GIT_RAW backtracks on a long run of dashes")
    return failures


def main():
    args = sys.argv[1:]
    if args and args[0] in ("--fixtures", "--self-test"):
        failures = (run_fixtures() + check_git_raw_regex()
                    + check_via_interpreter_regex() + check_read_script()
                    + check_composite_text_detects() + check_push_script() + check_push_script_isolation()
                    + check_file_issue_pr_label())
        what = "fixtures"
    else:
        failures = (run_workflows(sorted(glob.glob(
            os.path.join(WORKFLOWS, "*.yml")))) + check_root_denies(TOOL_ARGS)
            + check_always_deny(TOOL_ARGS) + check_file_issue_pr_label()
            + run_fixtures() + check_git_raw_regex()
            + check_via_interpreter_regex() + check_read_script()
            + check_composite_text() + check_composite_text_detects()
            + check_push_script()
            + check_push_script_isolation())
        what = "the shipped workflows and fixtures"
    for f in failures:
        print(f"::error::{f}")
    if failures:
        print(f"verify-agent-grant-write-boundary: {len(failures)} "
              f"failure(s) in {what}.")
        return 1
    print(f"verify-agent-grant-write-boundary: ok ({what}).")
    return 0


if __name__ == "__main__":
    sys.exit(main())

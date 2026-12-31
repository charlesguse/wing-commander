#!/usr/bin/env python3
"""Gate - no `./` reference resolves inside an untrusted tree.

specs/132-workflow-trigger-security, contracts/untrusted-checkout-gate.md
(FR-016a, FR-016b); tightened by specs/142-untrusted-checkout-gate-gaps.

WHY THIS EXISTS
---------------
`uses: ./path` runs the action found at `path` in the job's workspace. If the
workspace tree that path lies in came from a pull-request head, an item
branch, a consumer repository or an extracted artifact, the author of that
tree chooses the code that runs with the job's token. Trust comes from the
repository and ref a tree was checked out from, never from a directory name.

THE RULE
--------
Steps of each job are walked in order, tracking the trees placed in the
workspace:
  * actions/checkout places a tree at `path:` (default `.`).
  * actions/download-artifact, a cache restore, and a `run:` that extracts an
    archive, copies or moves files, or checks out / applies another ref
    (`git checkout|switch|reset --hard|restore --source|pull|merge|rebase|am|
    apply|stash pop`, `gh pr checkout`, `gh run|release download`) place an
    untrusted tree at their target. Every placement a step makes is applied,
    in order; `cd`, `pushd`, `popd`, `git -C` and `working-directory` are
    followed; a target is resolved through the workspace spellings and `env:`
    literals, and an unresolvable one is applied at `.` (fail closed).
A tree is TRUSTED only when it is
  * the running repository at `github.sha` (or no `ref:`), in a top-level
    workflow or a repo-only reusable workflow, or
  * the pipeline repository (`inputs.pipeline-repo`) at the resolved pipeline
    ref (`steps.pipeline-ref.outputs.ref`), in a published stage.
In a published stage (a `workflow_call` workflow not listed in
repo-only-reusable-workflows.json) the running repository is the CONSUMER's,
so a checkout without `repository:` is untrusted there.
An untrusted placement at a path also taints every trusted tree at or below
it. A tainted copy is trusted again only by a cleaning re-checkout (after a
git checkout-style placement) or a recognised removal followed by one (after
any other placement), or by the sidecar integrity guard (root-made git
checkout-style placements only); see the contract for the conditions.
A `./` reference fails when the longest tree path containing it is untrusted
or any untrusted tree lies at or below the referenced directory. Local
composites a job calls are walked at the point of the call, and their
placements and `./` references are judged against the calling job's trees.
Three narrow rules keep the tree honest without a waiver: a copy
write-protected by an earlier `chmod -R a-w` (no `container:`, no later
`sudo`/`chmod`/`chown`/`setfacl`) is not tainted by an enclosing placement; a
later `./` step counts as gated when it requires a success-only step that ran
after the last restoring step; a non-recursive `cp`/`mv` of one literal-named
temp-root file places nothing.
Each entry of the repo-only register must name an existing workflow that
declares `workflow_call`.

Usage:
    python3 .github/scripts/verify-untrusted-checkout-local-uses.py
    python3 .github/scripts/verify-untrusted-checkout-local-uses.py --audit
    python3 .github/scripts/verify-untrusted-checkout-local-uses.py --self-test
"""
import argparse
import glob
import io
import json
import os
import posixpath
import re
import shutil
import sys
import tempfile

import yaml

REPO_ONLY_PATH = ".github/scripts/repo-only-reusable-workflows.json"
ERROR_JOB = "<error>"  # scan() entries with this job are failures, not exposures
SIDECAR = ".wing-commander-pipeline"
GUARD_NAME = "pipeline-checkout-guard"

# Every rule the self-test proves load-bearing by disabling it (SC-004).
RULES = ("taint", "restore-git", "restore-removal", "restore-guard",
         "restore-if", "needs-gating", "multi-placement", "git-root",
         "cd-tracking", "case-insensitive", "workspace-spellings",
         "env-literals", "temp-outside", "composite-walk",
         "register-validate", "run-forms", "write-protect", "gated-via-step",
         "temp-file-copy", "recheckout-restore")
DISABLED = set()


def _on(rule):
    return rule not in DISABLED


def _norm(path):
    return posixpath.normpath(str(path or ".").strip().strip("'\""))


def load_repo_only(root):
    """-> set of file names, or None when the register is unreadable (the
    caller fails rather than treating every reusable workflow as published)."""
    try:
        with io.open(os.path.join(root, REPO_ONLY_PATH), encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None
    items = data.get("workflows") if isinstance(data, dict) else data
    if not isinstance(items, list):
        return None
    return {os.path.basename(str(i)) for i in items if isinstance(i, str)}


def _events(doc):
    on = doc.get("on", doc.get(True))
    if isinstance(on, str):
        return {on}
    if isinstance(on, list):
        return {str(e) for e in on}
    if isinstance(on, dict):
        return {str(e) for e in on}
    return set()


def _is_published_stage(name, doc, repo_only):
    return "workflow_call" in _events(doc) and name not in repo_only


# The running repository's own default branch is reviewed, merged code, so it
# is as trusted as github.sha.
TRUSTED_RUNNING_REFS = ("", "${{ github.sha }}",
                        "${{ github.event.repository.default_branch }}")
# On a `pull_request` event github.sha is the merge commit the PR author
# controls, and a checkout with no ref gets that same commit.
MERGE_COMMIT_REFS = ("", "${{ github.sha }}")
PR_MERGE_EVENTS = {"pull_request", "pull_request_review",
                   "pull_request_review_comment"}
# Workflows whose `pull_request` trigger may still trust github.sha, each
# with the reason. Keep this list short: an entry is an accepted risk.
PULL_REQUEST_SHA_ALLOWLIST = {
    "board-loop.yml": "its only pull_request trigger is `types: [closed]` "
                      "(the prove resume path), not a PR-head or opened/"
                      "synchronize run; listed for the owner to confirm",
}


def checkout_trusted(step_with, published, pr_merge=False):
    repo = str(step_with.get("repository") or "").strip()
    ref = str(step_with.get("ref") or "").strip()
    refs = tuple(r for r in TRUSTED_RUNNING_REFS
                 if not (pr_merge and r in MERGE_COMMIT_REFS))
    if not repo:
        # Running repository: the caller's tree in a published stage.
        if published:
            return False
        return ref in refs
    if "inputs.pipeline-repo" in repo:
        return "steps.pipeline-ref.outputs.ref" in ref
    if repo == "${{ github.repository }}":
        return not published and ref in refs
    return False


def _inside(ref_path, tree_path):
    return tree_path == "." or ref_path == tree_path or \
        ref_path.startswith(tree_path + "/")


def _action(uses):
    """-> the action name (before `@`), lower-cased (FR-007)."""
    name = str(uses).split("@", 1)[0]
    return name.lower() if _on("case-insensitive") else name


# ------------------------------------------------------------ run: scanner

WS_RE = re.compile(
    r"\$\{\{\s*github\.workspace\s*\}\}|\$\{GITHUB_WORKSPACE\}"
    r"|\$GITHUB_WORKSPACE(?![A-Za-z0-9_])")
TEMP_RE = re.compile(
    r"^(?:\$\{\{\s*runner\.temp\s*\}\}|\$\{RUNNER_TEMP\}"
    r"|\$RUNNER_TEMP(?![A-Za-z0-9_]))")
ENV_RE = re.compile(r"\$\{\{\s*env\.(\w+)\s*\}\}|\$\{(\w+)\}|\$(\w+)")
WS_MARK = "\x00"
SHELL_KEYWORDS = {"if", "then", "else", "elif", "do", "while", "until", "!",
                  "time", "{", "}", "fi", "done", "esac", "function", "sudo",
                  "command", "exec"}
REDIRECT_RE = re.compile(r"^\d*(?:>>?|<|&>>?|>&)(.*)$")
ROOT_GLOBS = {"*", ".[!.]*", ".??*", ".*", ".[^.]*"}
GIT_STYLE = {"checkout", "switch", "pull", "merge", "rebase"}


def split_commands(script):
    """-> list of commands, each a list of words (quotes removed), plus the
    marker strings "(" and ")" for subshell boundaries. Comments, heredoc
    bodies and redirections are dropped; `$(...)`, backticks and `${...}`
    stay inside their word so a later resolver sees the `$`."""
    s = str(script).replace("\\\r\n", " ").replace("\\\n", " ")
    n = len(s)
    items, words, buf = [], [], []
    state = {"inword": False}
    pending = []  # heredoc delimiters waiting for the next newline

    def end_word():
        if state["inword"]:
            words.append("".join(buf))
        del buf[:]
        state["inword"] = False

    def end_cmd():
        end_word()
        if words:
            items.append(list(words))
        del words[:]

    def put(text):
        buf.append(text)
        state["inword"] = True

    i = 0
    while i < n:
        c = s[i]
        if c in " \t\r":
            end_word()
            i += 1
        elif c == "\n":
            end_cmd()
            i += 1
            while pending and i <= n:
                delim, strip = pending.pop(0)
                while i < n:
                    j = s.find("\n", i)
                    j = n if j < 0 else j
                    line = s[i:j]
                    i = min(j + 1, n)
                    if (line.strip() if strip else line) == delim:
                        break
        elif c == "#" and not state["inword"]:
            while i < n and s[i] != "\n":
                i += 1
        elif c in ";|" or (c == "&" and not (
                (buf and buf[-1][-1:] in ("<", ">")) or
                s[i + 1:i + 2] == ">")):
            end_cmd()
            i += 1
            while i < n and s[i] in ";&|":
                i += 1
        elif c == ")" or (c == "(" and not state["inword"]):
            end_cmd()
            items.append(c)
            i += 1
        elif c == "'":
            j = s.find("'", i + 1)
            j = n if j < 0 else j
            put(s[i + 1:j])
            i = j + 1
        elif c == '"':
            j = i + 1
            while j < n and s[j] != '"':
                j += 2 if s[j] == "\\" else 1
            put(s[i + 1:j].replace('\\"', '"'))
            i = j + 1
        elif c == "\\":
            put(s[i + 1:i + 2])
            i += 2
        elif s.startswith("$(", i):
            depth, j = 0, i + 1
            while j < n:
                depth += s[j] == "("
                depth -= s[j] == ")"
                j += 1
                if depth == 0:
                    break
            put(s[i:j])
            i = j
        elif c == "`":
            j = s.find("`", i + 1)
            j = n if j < 0 else j + 1
            put(s[i:j])
            i = j
        elif s.startswith("${", i):
            j = s.find("}", i)
            j = n if j < 0 else j + 1
            put(s[i:j])
            i = j
        elif s.startswith("<<", i) and not s.startswith("<<<", i):
            m = re.match(r"<<(-?)(?:\s)*(['\"]?)([^\s'\"<>;&|()]+)\2", s[i:])
            if m:
                pending.append((m.group(3), bool(m.group(1))))
                i += m.end()
            else:
                put(c)
                i += 1
        else:
            put(c)
            i += 1
    end_cmd()
    out = []
    for item in items:
        if isinstance(item, str):
            out.append(item)
            continue
        ws, skip = [], False
        for w in item:
            if skip:
                skip = False
                continue
            m = REDIRECT_RE.match(w)
            if m:
                skip = not m.group(1)
                continue
            ws.append(w)
        if ws:
            out.append(ws)
    return out


def _strip_command(words):
    """Drop leading keywords and `NAME=value` assignments."""
    ws = list(words)
    while ws and (ws[0] in SHELL_KEYWORDS or re.match(r"^\w+=", ws[0])):
        ws.pop(0)
    return ws


# Commands that run their arguments as another command (spec 142 review
# round 4): `env`/`nice`/`nohup`/`timeout`/`stdbuf`/`setsid` prefixes are
# stripped to reach the real command, `bash -c`/`sh -c`/`eval` have their
# script text read as commands in a subshell, and `xargs` runs its command
# with arguments the gate cannot see, so an unresolvable word stands in for
# them and a placement it makes is applied at `.` (FR-016, fail closed).
_PREFIX_OPTS_WITH_VALUE = {
    "env": {"-u", "--unset", "-C", "--chdir", "-S", "--split-string"},
    "nice": {"-n", "--adjustment"},
    "timeout": {"-s", "--signal", "-k", "--kill-after"},
    "stdbuf": {"-i", "-o", "-e"},
    "xargs": {"-a", "-d", "-E", "-I", "-L", "-n", "-P", "-s",
              "--arg-file", "--delimiter", "--max-args", "--max-procs"},
}
_PREFIXES = {"env", "nice", "nohup", "timeout", "stdbuf", "setsid", "xargs"}
_SHELLS = {"bash", "sh", "dash", "zsh", "ksh"}
XARGS_WORD = "$WC_XARGS_INPUT"


def _unwrap(words, depth=0):
    """-> list of items (command word lists and "(" / ")" markers) that
    `words` runs once its wrappers are taken off."""
    orig, words = words, _strip_command(words)
    if not words or depth > 8:
        return [orig] if orig else []
    cmd = posixpath.basename(words[0])
    if cmd in _PREFIXES:
        rest, i = words[1:], 0
        valued = _PREFIX_OPTS_WITH_VALUE.get(cmd, set())
        while i < len(rest) and (rest[i].startswith("-") or (
                cmd == "env" and re.match(r"^\w+=", rest[i]))):
            if rest[i] == "--":
                i += 1
                break
            if rest[i] in valued:
                i += 1
            i += 1
        if cmd == "timeout" and i < len(rest):
            i += 1  # the duration
        rest = rest[i:]
        if cmd == "xargs" and rest:
            rest = rest + [XARGS_WORD]
        pre = orig[:len(orig) - len(words)]  # keeps a leading `sudo`
        return [pre + c if isinstance(c, list) else c
                for c in _unwrap(rest, depth + 1)] if rest else []
    if cmd == "eval":
        return [c for item in split_commands(" ".join(words[1:]))
                for c in (_unwrap(item, depth + 1)
                          if isinstance(item, list) else [item])]
    if cmd in _SHELLS:
        for j, a in enumerate(words[1:], 1):
            if a == "-c" or (a.startswith("-") and not a.startswith("--")
                             and "c" in a[1:]):
                if j + 1 < len(words):
                    inner = [c for item in split_commands(words[j + 1])
                             for c in (_unwrap(item, depth + 1)
                                       if isinstance(item, list) else [item])]
                    return ["("] + inner + [")"]
                break
            if not a.startswith("-"):
                break
    return [orig]


def _positionals(args):
    pos, after = [], False
    for a in args:
        if after or not a.startswith("-") or a == "-":
            pos.append(a)
        elif a == "--":
            after = True
    return pos


def _opt_value(args, shorts, longs):
    """-> the value of the last `-X V`, `-XV`, `--long V` or `--long=V`."""
    val = None
    i = 0
    while i < len(args):
        a = args[i]
        for s_ in shorts:
            if a == s_ and i + 1 < len(args):
                val = args[i + 1]
                i += 1
                break
            if a.startswith(s_) and len(a) > len(s_) and \
                    not a.startswith("--") and len(s_) == 2 and \
                    s_ in ("-d", "-C", "-D", "-t"):
                val = a[len(s_):]
                break
        else:
            for l_ in longs:
                if a == l_ and i + 1 < len(args):
                    val = args[i + 1]
                    i += 1
                elif a.startswith(l_ + "="):
                    val = a.split("=", 1)[1]
        i += 1
    return val


def _temp_file_copy(args, pos):
    """FR-019: a non-recursive `cp`/`mv` of single literal-named files from a
    temp root, to a target whose text names no `action.yml`/`action.yaml`,
    places no tree even when the target is unresolved."""
    if len(pos) < 2:
        return False
    for a in args:
        if a in ("--recursive", "--archive") or (
                a.startswith("-") and not a.startswith("--")
                and any(c in "rRa" for c in a[1:])):
            return False
    if any(w in pos[-1].lower() for w in ("action.yml", "action.yaml")):
        return False
    for src in pos[:-1]:
        m = TEMP_RE.match(src)
        if not m:
            return False
        rest = src[m.end():]
        name = posixpath.basename(rest)
        if not rest.startswith("/") or not name or ".." in rest.split("/") \
                or re.search(r"[*?\[\]{}$`~]", rest) \
                or name.lower() in ("action.yml", "action.yaml"):
            return False
    return True


def parse_run(script, wd, resolve, checkout_roots):
    """Yield, in order, every effect of a `run:` script on the workspace:
    ("place", path, kind) with kind `git` (a checkout-style placement) or
    `other`, and ("remove", path) for a recognised recursive removal.
    `resolve(token, cwd)` -> ("ws", path) | ("out", None) | ("unres", ".").
    `wd` is the step's resolved working directory (path or None = outside)."""
    cwd, lost, stack, subs = wd, False, [], []
    follow = _on("cd-tracking")

    def where(tok=None, base=None):
        if lost:
            return "."
        b = cwd if base is None else base
        if tok is None:
            return b
        kind, p = resolve(tok, b)
        return None if kind == "out" else p

    def git_root(p):
        if p is None or not _on("git-root"):
            return p
        best = "."
        for r in checkout_roots():
            if r != "." and _inside(p, r) and len(r) > len(best):
                best = r
        return best

    for item in (c for it in split_commands(script)
                 for c in (_unwrap(it) if isinstance(it, list) else [it])):
        if item == "(":
            subs.append((cwd, lost, list(stack)))
            continue
        if item == ")":
            if subs:
                cwd, lost, stack = subs.pop()
            continue
        words = _strip_command(item)
        if not words:
            continue
        cmd, args = posixpath.basename(words[0]), words[1:]
        if cmd in ("cd", "pushd", "popd") and follow:
            if cmd == "popd":
                if stack:
                    cwd, lost = stack.pop()
                else:
                    lost = True
                continue
            pos = _positionals(args)
            if cmd == "pushd":
                stack.append((cwd, lost))
            if not pos or pos[-1] == "-":
                lost = True
                continue
            kind, p = resolve(pos[-1], cwd)
            if kind == "unres":
                lost = True
            else:
                cwd = p
            continue
        pre = item[:len(item) - len(words)]
        if "sudo" in pre or cmd in ("chown", "setfacl"):
            yield ("priv",)
        if cmd == "chmod":
            pos = _positionals(args)
            rec = any(a == "--recursive" or (
                a.startswith("-") and not a.startswith("--") and "R" in a)
                for a in args)
            if rec and pos and pos[0] == "a-w" and len(pos) > 1:
                for t in pos[1:]:
                    kind, p = resolve(t, cwd if not lost else ".")
                    if kind == "ws":
                        yield ("protect", p)
            else:
                yield ("priv",)
            continue
        if cmd == "git":
            gdir, i = None, 0
            while i < len(args) and args[i].startswith("-"):
                a = args[i]
                if a == "-C" and i + 1 < len(args):
                    gdir = args[i + 1]
                    i += 1
                elif a in ("-c", "--exec-path") and i + 1 < len(args):
                    i += 1
                i += 1
            if i >= len(args):
                continue
            verb, rest = args[i], args[i + 1:]
            kind = None
            if verb == "checkout" and not (rest and rest[0] == "--"):
                kind = "git"
            elif verb in GIT_STYLE - {"checkout"}:
                kind = "git"
            elif verb == "reset" and "--hard" in rest:
                kind = "git"
            elif verb == "restore" and any(
                    r.startswith("--source") or r == "-s" for r in rest):
                kind = "other"
            elif verb in ("am", "apply") and "--check" not in rest:
                kind = "other"
            elif verb == "stash" and rest and rest[0] in ("pop", "apply"):
                kind = "other"
            if kind is None:
                continue
            base = where(gdir) if gdir is not None else where()
            yield ("place", git_root(base), kind)
            continue
        if cmd == "gh" and len(args) >= 2:
            sub = (args[0], args[1])
            if sub == ("pr", "checkout"):
                yield ("place", git_root(where()), "git")
            elif sub in (("run", "download"), ("release", "download")):
                d = _opt_value(args[2:], ("-D",), ("--dir",))
                yield ("place", where(d) if d else where(), "other")
            continue
        if cmd == "tar":
            ext = any((a.startswith("-") and not a.startswith("--")
                       and "x" in a) or a in ("--extract", "--get")
                      or (k == 0 and re.fullmatch(r"[a-zA-Z]+", a)
                          and "x" in a) for k, a in enumerate(args))
            if ext:
                d = _opt_value(args, ("-C",), ("--directory",))
                yield ("place", where(d) if d else where(), "other")
            continue
        if cmd == "unzip":
            d = _opt_value(args, ("-d",), ())
            yield ("place", where(d) if d else where(), "other")
            continue
        if cmd in ("cp", "mv", "rsync"):
            d = _opt_value(args, ("-t",), ("--target-directory",))
            pos = _positionals(args)
            if cmd != "rsync" and d is None and _on("temp-file-copy") and \
                    _temp_file_copy(args, pos):
                continue
            if d is None and len(pos) >= 2:
                d = pos[-1]
            if d is not None:
                yield ("place", where(d), "other")
            continue
        if cmd == "rm":
            rec = any(a == "--recursive" or (
                a.startswith("-") and not a.startswith("--")
                and ("r" in a or "R" in a)) for a in args)
            if not rec:
                continue
            for t in _positionals(args):
                kind, p = resolve(t, cwd if not lost else ".")
                if kind != "ws":
                    continue
                if posixpath.basename(p) in ROOT_GLOBS and \
                        posixpath.dirname(p) in ("", "."):
                    p = "."
                yield ("remove", p)
            continue
        if cmd == "find" and "-delete" in args and any(
                a == "-mindepth" and k + 1 < len(args) and args[k + 1] == "1"
                for k, a in enumerate(args)):
            if args and not args[0].startswith("-"):
                kind, p = resolve(args[0], cwd if not lost else ".")
                if kind == "ws":
                    yield ("remove", p)


# ----------------------------------------------------------------- walker

class Tree:
    __slots__ = ("path", "trusted", "taints", "restored_by", "checkout",
                 "restored_pos", "restored_seq")

    def __init__(self, path, trusted, taints=None, checkout=False):
        self.path = path
        self.trusted = trusted
        self.taints = taints or []
        self.restored_by = []
        self.restored_pos = None
        self.restored_seq = 0
        self.checkout = checkout


class _Coe(str):
    """A restoring step's id, for a step that has `continue-on-error`."""


def _if_text(step):
    x = step.get("if")
    if x is None:
        return None
    t = str(x).strip()
    m = re.fullmatch(r"\$\{\{(.*)\}\}", t, re.S)
    return (m.group(1) if m else t).strip()


def _coe(step):
    return str(step.get("continue-on-error")).strip().lower() == "true"


STATUS_FN_RE = re.compile(r"\b(?:always|cancelled|failure)\s*\(")


def gate_ok(if_expr, restored_by):
    """May a `./` step into a restored tree run after a restoring step was
    skipped or failed? -> False when it may (FR-003)."""
    e = str(if_expr or "")
    if not _on("needs-gating"):
        return True
    if restored_by and all(restored_by) and all(re.search(
            r"steps\.{0}\.{1}\s*==\s*'success'".format(
                re.escape(sid),
                "outcome" if isinstance(sid, _Coe)
                else "(?:outcome|conclusion)"), e) for sid in restored_by):
        return True
    if any(isinstance(sid, _Coe) for sid in restored_by):
        return False
    if STATUS_FN_RE.search(e):
        return False
    for m in re.finditer(r"success\s*\(\s*\)", e):
        before, after = e[:m.start()].rstrip(), e[m.end():].lstrip()
        if before.endswith(("!", "==", "!=")) or \
                after.startswith(("==", "!=")):
            return False
    return True


class Walker:
    """One job's workspace: the trees placed so far and what they came from."""

    def __init__(self, root, published, pr_merge, job):
        self.root, self.published, self.pr_merge = root, published, pr_merge
        self.trees = []
        self.scopes = [job.get("env") if isinstance(job.get("env"), dict)
                       else {}]
        self.github_env_written = False
        self.stack = []
        self.exposed = []
        self.errors = []
        self.walked = set()
        self.seq = 0
        self.last_git = 0
        self.removals = []
        self.container = bool(job.get("container"))
        self.protected = []
        self.pos = 0
        self.steplog = {}

    # ---- path resolution (FR-008, FR-016)
    def _subst_env(self, t, scopes, run_text):
        def rep(m):
            name = m.group(1) or m.group(2) or m.group(3)
            if name in ("GITHUB_WORKSPACE", "RUNNER_TEMP") or \
                    self.github_env_written:
                return m.group(0)
            if run_text and re.search(
                    r"(?<![\w$.-])" + re.escape(name) + "=", run_text):
                return m.group(0)
            for sc in reversed(scopes):
                if name in sc:
                    v = str(sc[name])
                    if "$" in v or "`" in v:
                        return m.group(0)
                    return v
            return m.group(0)
        return ENV_RE.sub(rep, t)

    def resolve(self, token, cwd, scopes, run_text=""):
        t = str(token).strip()
        if _on("workspace-spellings"):
            t = WS_RE.sub(WS_MARK, t)
        if _on("env-literals"):
            t = self._subst_env(t, scopes, run_text)
        m = TEMP_RE.match(t)
        if m and _on("temp-outside"):
            rest = t[m.end():]
            if ".." in rest.split("/"):
                return ("unres", ".")
            if rest == "" or rest.startswith("/"):
                return ("out", None)
        if t.startswith(WS_MARK):
            rest = t[1:]
            if rest and not rest.startswith("/"):
                return ("unres", ".")
            t, cwd = rest.lstrip("/"), "."
        if "$" in t or "`" in t or WS_MARK in t or t.startswith(("/", "~")):
            return ("unres", ".")
        if cwd is None:
            return ("out", None)
        p = posixpath.normpath(posixpath.join(cwd, t or "."))
        if p == ".." or p.startswith("../"):
            return ("unres", ".")
        return ("ws", p)

    # ---- tree bookkeeping
    def _next(self):
        self.seq += 1
        return self.seq

    def taint(self, path, kind, ctx):
        """An untrusted placement at `path`."""
        seq = self._next()
        if kind == "git":
            self.last_git = seq
        if path is None:
            return
        t = {"kind": kind, "at_root": path == ".", "if": ctx["if"],
             "seq": seq, "step": ctx["label"]}
        hit = False
        for tree in self.trees:
            enclosed = path == "." or tree.path == path or \
                tree.path.startswith(path + "/")
            if enclosed and tree.path != path and self._shielded(tree, ctx):
                continue
            gitdir = posixpath.join(tree.path, ".git")
            if tree.path == path:
                hit = True
            elif (enclosed and _on("taint")) or (
                    _on("taint") and (path == gitdir
                                      or path.startswith(gitdir + "/"))):
                pass
            else:
                continue
            tree.trusted = False
            tree.taints.append(dict(t))
            tree.restored_by = []
        if not hit:
            self.trees.append(Tree(path, False, [t]))

    def _shielded(self, tree, ctx):
        """FR-017: is `tree` write-protected against this placement?"""
        if not tree.trusted or self.container or not _on("write-protect"):
            return False
        return any(p["tree"] == tree.path and (
            p["if"] is None or p["if"] == ctx["if"]) for p in self.protected)

    def protect(self, path, ctx):
        if ctx["coe"] or self.container or not _on("write-protect"):
            return
        tree = next((t for t in self.trees if t.path == path), None)
        if tree is None:
            # a path enclosing exactly one copy
            inner = [t for t in self.trees if path == "." or
                     t.path.startswith(path + "/")]
            if path == "." or len(inner) != 1:
                return
            tree = inner[0]
        elif any(t is not tree and (path == "." or t.path.startswith(
                path + "/")) for t in self.trees):
            return
        if tree.trusted and tree.path != ".":
            self.protected.append({"tree": tree.path, "if": ctx["if"]})

    def _clean_below(self, path):
        self.trees = [t for t in self.trees if not (
            t.path != path and (path == "." or t.path.startswith(path + "/")))]

    def _qualifies(self, ctx, taints):
        if not _on("restore-if"):
            return True
        if ctx["coe"]:
            return False
        return ctx["if"] is None or all(ctx["if"] == t["if"] for t in taints)

    def _encloses(self, rpath, path):
        return rpath == "." or path == rpath or path.startswith(rpath + "/")

    def checkout(self, path, trusted, clean, ctx):
        if path is None:
            return
        if not trusted:
            if clean:
                self._clean_below(path)
                seq = self._next()
                self.last_git = seq
                self.trees = [t for t in self.trees if t.path != path]
                self.trees.append(Tree(path, False, [
                    {"kind": "git", "at_root": path == ".", "if": ctx["if"],
                     "seq": seq, "step": ctx["label"]}], True))
            else:
                self.taint(path, "git", ctx)
                for t in self.trees:
                    if t.path == path:
                        t.checkout = True
            return
        if clean:
            self._clean_below(path)
        self.protected = [p for p in self.protected if p["tree"] != path]
        tree = next((t for t in self.trees if t.path == path), None)
        if tree is None:
            self.trees.append(Tree(path, True, None, True))
            return
        tree.checkout = True
        if tree.trusted:
            if clean and _on("recheckout-restore"):
                self._recheckout(tree, ctx)
            return
        if not clean:
            return
        taints = tree.taints
        if not self._qualifies(ctx, taints):
            return
        nongit = [t for t in taints if t["kind"] != "git"]
        if not nongit:
            if not _on("restore-git"):
                return
            used = [ctx["sid"]]
        else:
            if not _on("restore-removal"):
                return
            last = max(t["seq"] for t in nongit)
            rem = next((r for r in self.removals if r["seq"] > last
                        and self._encloses(r["path"], path)
                        and self._qualifies(r, taints)), None)
            if rem is None:
                return
            used = [ctx["sid"], rem["sid"]]
            ctx = dict(ctx, pos=max(ctx["pos"], rem["pos"]))
        tree.trusted, tree.taints, tree.restored_by = True, [], used
        tree.restored_pos = ctx["pos"]
        tree.restored_seq = self._next()

    def _recheckout(self, tree, ctx):
        """FR-020: a cleaning checkout of an already-trusted copy is its
        restoring step; a `continue-on-error` re-checkout or removal leaves
        the copy untrusted."""
        rem = next((r for r in self.removals if r["seq"] > tree.restored_seq
                    and self._encloses(r["path"], tree.path)), None)
        # A `continue-on-error` step's conclusion is always success, so a
        # later step must name its `outcome`; one with no id cannot be named.
        if (ctx["coe"] and not ctx["sid"]) or (
                rem is not None and rem["coe"] and not rem["sid"]):
            tree.trusted, tree.restored_by = False, []
            tree.taints = [{"kind": "git", "at_root": tree.path == ".",
                            "if": ctx["if"], "seq": self._next(),
                            "step": ctx["label"]}]
            return
        used = [_Coe(ctx["sid"]) if ctx["coe"] else ctx["sid"]]
        if rem is not None and (rem["coe"] or not (rem["sid"] and re.search(
                r"steps\.{0}\.(?:outcome|conclusion)\s*==\s*'success'".format(
                    re.escape(rem["sid"])), ctx["if"] or ""))):
            used.append(_Coe(rem["sid"]) if rem["coe"] else rem["sid"])
        tree.restored_by, tree.restored_pos = used, ctx["pos"]
        tree.restored_seq = self._next()

    def remove(self, path, ctx):
        self.removals.append({"path": path, "seq": self._next(),
                              "if": ctx["if"], "coe": ctx["coe"],
                              "sid": ctx["sid"], "pos": ctx["pos"]})

    def guard(self, ctx):
        tree = next((t for t in self.trees if t.path == SIDECAR), None)
        if tree is None or tree.trusted or not _on("restore-guard"):
            return
        ts = tree.taints
        if all(t["kind"] == "git" and t["at_root"] for t in ts) and \
                max(t["seq"] for t in ts) == self.last_git and \
                self._qualifies(ctx, ts):
            tree.trusted, tree.taints, tree.restored_by = \
                True, [], [ctx["sid"]]
            tree.restored_pos = ctx["pos"]
            tree.restored_seq = self._next()

    # ---- steps
    def steps(self, steps, outer=None):
        for i, step in enumerate(steps or []):
            if isinstance(step, dict):
                self.one(i, step, outer)

    def one(self, i, step, outer):
        label = str(step.get("id") or step.get("name") or "#{0}".format(i))
        uses = str(step.get("uses") or "")
        with_ = step.get("with") if isinstance(step.get("with"), dict) else {}
        senv = step.get("env") if isinstance(step.get("env"), dict) else {}
        scopes = self.scopes + [senv]
        self.pos += 1
        ctx = {"if": _if_text(step), "coe": _coe(step),
               "sid": step.get("id"), "label": label, "pos": self.pos}
        if step.get("id"):
            self.steplog[str(step["id"])] = {"pos": self.pos,
                                             "if": ctx["if"] or ""}
        action = _action(uses)
        run = str(step.get("run") or "")

        def res(tok, cwd="."):
            return self.resolve(tok, cwd, scopes, run)

        def target(tok):
            kind, p = res(tok if tok is not None else ".")
            return None if kind == "out" else p

        if action == "actions/checkout":
            kind, p = res(with_.get("path") or ".")
            trusted = checkout_trusted(with_, self.published, self.pr_merge)
            if not (kind == "unres" and trusted):
                self.checkout(None if kind == "out" else p, trusted,
                              str(with_.get("clean", True)).lower() != "false",
                              ctx)
        elif action == "actions/download-artifact":
            self.taint(target(with_.get("path")), "other", ctx)
        elif action in ("actions/cache/restore", "actions/cache"):
            lines = [x.strip() for x in str(with_.get("path") or ".")
                     .splitlines() if x.strip() and not x.strip()
                     .startswith("!")]
            for line in lines or ["."]:
                self.taint(target(line), "other", ctx)
        elif uses.startswith("./"):
            self.local(uses, label, step, scopes, ctx, outer)
        if run:
            kind, wd = res(step.get("working-directory") or ".")
            cwd = None if kind == "out" else wd
            events = parse_run(
                run, cwd, lambda tok, base: self.resolve(
                    tok, base, scopes, run),
                lambda: [t.path for t in self.trees if t.checkout])
            placed = False
            events = list(events)
            if any(ev[0] == "priv" for ev in events):
                self.protected = []
            for ev in events:
                if ev[0] == "priv":
                    continue
                if ev[0] == "protect":
                    self.protect(ev[1], ctx)
                    continue
                if ev[0] == "remove":
                    if _on("restore-removal"):
                        self.remove(ev[1], ctx)
                    continue
                if placed and not _on("multi-placement"):
                    continue
                if _on("run-forms") or not placed:
                    placed = True
                    self.taint(ev[1], ev[2], ctx)
            if GUARD_NAME in run:
                self.guard(ctx)
            if "GITHUB_ENV" in run:
                self.github_env_written = True

    def local(self, uses, label, step, scopes, ctx, outer):
        ref_path = _norm(uses[2:] if uses != "./" else ".")
        best = None
        for tree in self.trees:
            if _inside(ref_path, tree.path) and (
                    best is None or len(tree.path) >= len(best.path)):
                best = tree
        bad = None
        if best is not None and not best.trusted:
            bad = best.path
        elif best is not None and best.restored_by and \
                not gate_ok(ctx["if"], best.restored_by) and \
                not self._via_success_step(best, ctx["if"]):
            bad = best.path
        elif best is None and self.published and (
                ref_path == ".github/actions"
                or ref_path.startswith(".github/actions/")):
            # A published stage's workspace is the consumer's: a raw
            # ./.github/actions reference never resolves to pipeline code.
            bad = "."
        if bad is None and _on("taint"):
            for tree in self.trees:
                if not tree.trusted and (
                        ref_path == "." or tree.path == ref_path
                        or tree.path.startswith(ref_path + "/")):
                    bad = tree.path
                    break
        outer_label, via = outer if outer else (label, "")
        if bad is not None:
            tree = next((t for t in self.trees if t.path == bad), None)
            if tree is not None and tree.taints:
                via = " (placed by step `{0}`){1}".format(
                    tree.taints[-1]["step"], via)
            self.exposed.append((outer_label, uses, bad, via))
            return
        if _on("composite-walk"):
            self.walk_composite(uses, ref_path, best, label, step, scopes,
                                ctx, outer_label, via)

    def _via_success_step(self, tree, expr):
        """FR-018: does `expr` require that a step X ran, X coming after the
        tree's last restoring step and itself running only on success (so
        every earlier step, the restoring ones included, succeeded)?"""
        e = str(expr or "")
        if not _on("gated-via-step") or tree.restored_pos is None \
                or "||" in e or any(isinstance(s, _Coe)
                                    for s in tree.restored_by):
            return False
        for m in re.finditer(
                r"steps\.([\w-]+)\.(?:outcome|conclusion)\s*"
                r"(?:!=\s*'skipped'|==\s*'success')", e):
            st = self.steplog.get(m.group(1))
            if st and st["pos"] > tree.restored_pos and \
                    gate_ok(st["if"], []):
                return True
        return False

    def walk_composite(self, uses, ref_path, best, label, step, scopes, ctx,
                       outer_label, via):
        rel = ref_path
        if best is not None and best.trusted and best.path != ".":
            rel = ref_path[len(best.path):].lstrip("/") or "."
        name = uses
        if rel == ".." or rel.startswith("../"):
            self.errors.append("local composite `{0}`: unreadable".format(name))
            return
        if rel in self.stack:
            self.errors.append("local composite `{0}`: cycle".format(name))
            return
        doc = None
        for fn in ("action.yml", "action.yaml"):
            p = os.path.join(self.root, rel, fn)
            if os.path.isfile(p):
                try:
                    with io.open(p, encoding="utf-8") as fh:
                        doc = yaml.safe_load(fh)
                except (OSError, yaml.YAMLError):
                    self.errors.append(
                        "local composite `{0}`: unparsable".format(name))
                    return
                break
        else:
            self.errors.append("local composite `{0}`: unreadable".format(name))
            return
        runs = doc.get("runs") if isinstance(doc, dict) else None
        if not isinstance(runs, dict) or runs.get("using") != "composite" \
                or not isinstance(runs.get("steps"), list):
            self.errors.append(
                "local composite `{0}`: unparsable (not a composite action)"
                .format(name))
            return
        self.walked.add(rel)
        pushed = [step.get("env") if isinstance(step.get("env"), dict) else {}]
        if isinstance(doc.get("env"), dict):
            pushed.append(doc["env"])
        self.stack.append(rel)
        self.scopes.extend(pushed)
        try:
            for j, cstep in enumerate(runs["steps"]):
                if not isinstance(cstep, dict):
                    continue
                clabel = str(cstep.get("id") or cstep.get("name")
                             or "#{0}".format(j))
                text = " via composite `{0}` step `{1}`".format(rel, clabel)
                self.one(j, cstep, (outer_label, via + text))
        finally:
            self.scopes[len(self.scopes) - len(pushed):] = []
            self.stack.pop()


def analyse_job(job, published, pr_merge=False, root="."):
    """-> (exposures [(step_label, ref, tree_path, via)], errors, walked)."""
    w = Walker(root, published, pr_merge, job)
    w.steps(job.get("steps"))
    return w.exposed, w.errors, w.walked


def _placing_composites(root):
    """-> sorted composite directories (relative) with a placement step."""
    out = []
    for p in sorted(glob.glob(os.path.join(root, ".github", "actions", "*",
                                           "action.y*ml"))):
        try:
            with io.open(p, encoding="utf-8") as fh:
                doc = yaml.safe_load(fh)
            steps = doc["runs"]["steps"]
        except (OSError, yaml.YAMLError, KeyError, TypeError):
            continue
        w = Walker(root, False, False, {})
        found = False
        for st in steps if isinstance(steps, list) else []:
            if not isinstance(st, dict):
                continue
            if _action(st.get("uses") or "") in (
                    "actions/checkout", "actions/download-artifact",
                    "actions/cache", "actions/cache/restore"):
                found = True
            elif st.get("run"):
                found = found or any(
                    ev[0] == "place" for ev in parse_run(
                        str(st["run"]), ".",
                        lambda tok, base: w.resolve(tok, base, [{}], ""),
                        lambda: []))
        if found:
            out.append(os.path.relpath(os.path.dirname(p), root)
                       .replace(os.sep, "/"))
    return out


def scan(root, audit=None):
    """-> [(file, job, step, uses, tree, via)] over every workflow. `audit`,
    when a dict, is filled with the walked and placing composites."""
    repo_only = load_repo_only(root)
    out = []
    walked = set()
    if repo_only is None:
        # Fail closed: without the register every reusable workflow would
        # silently be judged a published stage (or a repo-only one).
        out.append((REPO_ONLY_PATH, ERROR_JOB, "register",
                    "an unreadable or invalid register", "-", ""))
        repo_only = set()
    elif _on("register-validate"):
        for name in sorted(repo_only):
            p = os.path.join(root, ".github", "workflows", name)
            reason = None
            if not os.path.isfile(p):
                reason = "missing file"
            else:
                try:
                    with io.open(p, encoding="utf-8") as fh:
                        d = yaml.safe_load(fh)
                    if not isinstance(d, dict):
                        reason = "unparsable workflow"
                    elif "workflow_call" not in _events(d):
                        reason = "no workflow_call trigger"
                except (OSError, yaml.YAMLError):
                    reason = "unparsable workflow"
            if reason:
                out.append((REPO_ONLY_PATH, ERROR_JOB, "register",
                            "register entry `{0}`: {1}".format(name, reason),
                            "-", ""))
    for p in sorted(glob.glob(os.path.join(root, ".github", "workflows", "*.y*ml"))):
        rel = os.path.relpath(p, root).replace(os.sep, "/")
        try:
            with io.open(p, encoding="utf-8") as fh:
                doc = yaml.safe_load(fh)
        except (OSError, yaml.YAMLError):
            out.append((rel, ERROR_JOB, "parse", "an unparsable workflow",
                        "-", ""))
            continue
        if not isinstance(doc, dict):
            out.append((rel, ERROR_JOB, "parse", "a workflow that is not a "
                        "mapping", "-", ""))
            continue
        published = _is_published_stage(os.path.basename(p), doc, repo_only)
        pr_merge = (bool(_events(doc) & PR_MERGE_EVENTS)
                    and os.path.basename(p) not in PULL_REQUEST_SHA_ALLOWLIST)
        for jid, job in sorted((doc.get("jobs") or {}).items()):
            if not isinstance(job, dict):
                continue
            exposed, errors, w = analyse_job(job, published, pr_merge, root)
            walked |= w
            for label, uses, tree, via in exposed:
                out.append((rel, jid, label, uses, tree, via))
            for msg in errors:
                out.append((rel, ERROR_JOB, jid, msg, "-", ""))
    if audit is not None:
        audit["walked"] = walked
        audit["placing"] = _placing_composites(root)
    return out


# ---------------------------------------------------------------- self-test

def _wf(on, steps, job_env=None, container=None):
    job = {"runs-on": "ubuntu-latest", "steps": steps}
    if job_env:
        job["env"] = job_env
    if container:
        job["container"] = container
    return yaml.safe_dump({"on": on, "jobs": {"j": job}}, sort_keys=False)


PR_HEAD = {"uses": "actions/checkout@v5",
           "with": {"ref": "${{ github.event.pull_request.head.sha }}"}}
LOCAL = {"uses": "./.github/actions/x"}
CO = {"uses": "actions/checkout@v5"}
SIDE = {"uses": "actions/checkout@v5", "with": {
    "repository": "${{ inputs.pipeline-repo }}",
    "ref": "${{ steps.pipeline-ref.outputs.ref }}", "path": SIDECAR}}
SREF = {"uses": "./" + SIDECAR + "/.github/actions/x"}
GUARD = {"run": 'git -C "$p" cat-file blob HEAD:.github/scripts/'
                'pipeline-checkout-guard.sh | bash -s'}
PROT = {"run": "chmod -R a-w " + SIDECAR}
XSTEP = {"run": "echo hi", "id": "x"}
STUB_ACTION = yaml.safe_dump({"name": "x", "runs": {
    "using": "composite", "steps": [{"run": "echo hi", "shell": "bash"}]}})


def _dl(path):
    return {"uses": "actions/download-artifact@v5", "with": {"path": path}}


def _run(text, **kw):
    d = {"run": text}
    d.update(kw)
    return d


def _co_at(path, **w):
    return {"uses": "actions/checkout@v5", "with": dict({"path": path}, **w)}


def _job(*steps, on="push", job_env=None, container=None):
    return {"a.yml": _wf(on, list(steps), job_env, container)}


def _composite(name, steps):
    return {".github/actions/{0}/action.yml".format(name): yaml.safe_dump({
        "name": name, "runs": {"using": "composite", "steps": [
            dict({"shell": "bash"}, **s) if "run" in s else s
            for s in steps]}})}


def _call(name, **kw):
    d = {"uses": "./.github/actions/" + name}
    d.update(kw)
    return d


def _mut_consumer_raw_reference(docs):
    """pr-conversation.yml's act-publish job resolves its outstanding-task-item
    composite from the PR branch it checked out at the root."""
    step = _real_step(docs, "pr-conversation.yml", "act-publish", lambda s: (
        "wing-commander-outstanding-task-item" in str(s.get("uses", ""))))
    step["uses"] = "./.github/actions/wing-commander-outstanding-task-item"


def _real_step(docs, fname, job_id, pred):
    for step in docs[fname]["jobs"][job_id]["steps"]:
        if pred(step or {}):
            return step
    raise LookupError("the step this mutation needs is gone from {0} job {1}; "
                      "update the self-test alongside the workflow."
                      .format(fname, job_id))


def _mut_untrusted_root_ref(docs):
    """shared-pr-reviewer.yml's find job checks the PR head out at the root
    instead of the commit its composites come from."""
    step = _real_step(docs, "shared-pr-reviewer.yml", "find", lambda s: (
        str(s.get("uses", "")).startswith("actions/checkout@")))
    step["with"] = dict(step.get("with") or {},
                        ref="${{ needs.prepare.outputs.head-sha }}")


def _mut_side_checkout_moved_to_root(docs):
    """The watchdog's metrics-branch checkout loses its path:, so the
    trial-bound composite after it resolves from the metrics branch."""
    step = _real_step(docs, "wing-commander-8-watchdog.yml", "trial-bound",
                      lambda s: (s.get("with") or {}).get("path")
                      == ".wing-commander-metrics")
    del step["with"]["path"]


# Moved here from Gate 104's former rule (g) (specs/132 FR-016a one home):
# each mutates the shipped workflows and must be reported as exposed.
REAL_MUTATIONS = (
    ("pr-conversation.yml act-publish job: raw composite after the PR-branch root "
     "checkout", "pr-conversation.yml", _mut_consumer_raw_reference),
    ("shared-pr-reviewer.yml find job: PR head checked out at the root",
     "shared-pr-reviewer.yml", _mut_untrusted_root_ref),
    ("watchdog trial-bound job: metrics-branch checkout moved to the root",
     "wing-commander-8-watchdog.yml", _mut_side_checkout_moved_to_root),
)


def _real_tree_mutations(root="."):
    """-> number of failures. The shipped tree must be clean, and each
    REAL_MUTATIONS entry must make its own workflow exposed."""
    src = os.path.join(root, ".github", "workflows")
    if not os.path.isdir(src):
        print("SELF-TEST FAIL: run from the repository root; {0} not found."
              .format(src))
        return 1
    bad = 0
    shipped = scan(root)
    if shipped:
        bad += 1
        print("SELF-TEST FAIL: the shipped workflows already fail: {0}"
              .format(shipped))
    for name, fname, mutate in REAL_MUTATIONS:
        docs = {}
        for f in os.listdir(src):
            if f.endswith((".yml", ".yaml")):
                with io.open(os.path.join(src, f), encoding="utf-8") as fh:
                    docs[f] = yaml.safe_load(fh)
        try:
            mutate(docs)
        except (LookupError, KeyError, TypeError) as e:
            bad += 1
            print("SELF-TEST FAIL: {0}: {1}".format(name, e))
            continue
        d = tempfile.mkdtemp(prefix="untrusted-selftest-")
        try:
            os.makedirs(os.path.join(d, ".github", "workflows"))
            for f, doc in docs.items():
                with io.open(os.path.join(d, ".github", "workflows", f), "w",
                             encoding="utf-8") as fh:
                    yaml.safe_dump(doc, fh, sort_keys=False)
            reg = os.path.join(root, REPO_ONLY_PATH)
            if os.path.isfile(reg):
                os.makedirs(os.path.dirname(os.path.join(d, REPO_ONLY_PATH)),
                            exist_ok=True)
                shutil.copy(reg, os.path.join(d, REPO_ONLY_PATH))
            acts = os.path.join(root, ".github", "actions")
            if os.path.isdir(acts):
                shutil.copytree(acts, os.path.join(d, ".github", "actions"))
            got = [r for r in scan(d) if r[0].endswith("/" + fname)]
        finally:
            shutil.rmtree(d, ignore_errors=True)
        if not got:
            bad += 1
            print("SELF-TEST FAIL: {0}: not reported as exposed.".format(name))
    return bad


def _cases():
    ART_OVER_SIDE = [CO, SIDE, _dl(".")]
    cases = [
        ("exposed job (PR-head checkout)",
         {"a.yml": _wf("pull_request_target", [PR_HEAD, LOCAL])},
         "a.yml", True),
        ("artifact-extracted tree",
         _job(CO, _dl("."), LOCAL), "a.yml", True),
        ("run-step extraction",
         _job(CO, _run("tar -xzf x.tgz -C ."), LOCAL), "a.yml", True),
        # An empty quoted word leaves "" as the last buffer chunk, and
        # `"" in "<>"` is True: the `&` was read as part of a redirect and
        # the extraction after it vanished (spec 142 review round 4).
        ("run-step extraction under bash -c",
         _job(CO, _run("bash -c 'tar -xzf x.tgz -C .'"), LOCAL), "a.yml",
         True),
        ("run-step extraction under env",
         _job(CO, _run("env -u X FOO=1 tar -xzf x.tgz -C ."), LOCAL),
         "a.yml", True),
        ("run-step extraction under eval",
         _job(CO, _run("eval 'tar -xzf x.tgz -C .'"), LOCAL), "a.yml",
         True),
        ("run-step copy under xargs (target unseen, applied at .)",
         _job(CO, _run("echo d | xargs cp -r src"), LOCAL), "a.yml", True),
        ("run-step under bash -c with a harmless command stays safe",
         _job(CO, _run("bash -c 'echo hi'"), LOCAL), "a.yml", False),
        ("run-step extraction after `''&`",
         _job(CO, _run("echo ''& tar -xzf x.tgz -C ."), LOCAL), "a.yml",
         True),
        ("safe job: pristine repo at github.sha",
         {"a.yml": _wf("pull_request_target", [
             {"uses": "actions/checkout@v5", "with": {
                 "ref": "${{ github.sha }}", "path": ".wc-pristine-repo"}},
             {"uses": "./.wc-pristine-repo/.github/actions/x"}])},
         "a.yml", False),
        ("safe job: PR head elsewhere, ref inside trusted tree",
         _job(CO, dict(PR_HEAD, **{"with": dict(PR_HEAD["with"], path="pr")}),
              LOCAL), "a.yml", False),
        ("sidecar at pipeline ref in a published stage",
         _job(CO, SIDE, SREF, on={"workflow_call": {}}), "a.yml", False),
        ("published stage: consumer tree at `.` is untrusted",
         _job(CO, LOCAL, on={"workflow_call": {}}), "a.yml", True),
        ("listed workflow_call is repo-only (trusted)",
         dict(_job(CO, LOCAL, on={"workflow_call": {}}),
              **{REPO_ONLY_PATH: json.dumps({"workflows": ["a.yml"]})}),
         "a.yml", False),
        ("published stage: raw ./.github/actions with no checkout",
         _job(LOCAL, on={"workflow_call": {}}), "a.yml", True),
        ("pull_request: default checkout is the merge commit",
         _job(CO, LOCAL, on="pull_request"), "a.yml", True),
        ("pull_request: github.sha checkout is the merge commit",
         _job({"uses": "actions/checkout@v5",
               "with": {"ref": "${{ github.sha }}"}}, LOCAL,
              on="pull_request"), "a.yml", True),
        ("pull_request: default-branch checkout is trusted",
         _job({"uses": "actions/checkout@v5", "with": {
             "ref": "${{ github.event.repository.default_branch }}"}}, LOCAL,
              on="pull_request"), "a.yml", False),
        ("unzip in a scratch working-directory leaves the root trusted",
         _job(CO, _run("unzip x.zip", **{"working-directory": "scratch"}),
              LOCAL), "a.yml", False),
        ("tar -C into a scratch dir leaves the root trusted",
         _job(CO, _run("tar -xzf x.tgz -C scratch"), LOCAL), "a.yml", False),
        ("re-checkout at `.` drops an earlier nested untrusted tree",
         dict(_job(_dl("art"), CO, {"uses": "./art/.github/actions/x"}),
              **{"art/.github/actions/x/action.yml": STUB_ACTION}),
         "a.yml", False),
        ("trusted re-checkout with clean: false keeps a nested trusted tree",
         _job(CO, SIDE, {"uses": "actions/checkout@v5",
                         "with": {"clean": False}}, SREF), "a.yml", False),
        ("pull_request_review: default checkout is the merge commit",
         _job(CO, LOCAL, on="pull_request_review"), "a.yml", True),
        ("pull_request_review_comment: github.sha is the merge commit",
         _job({"uses": "actions/checkout@v5",
               "with": {"ref": "${{ github.sha }}"}}, LOCAL,
              on={"pull_request_review_comment": {}}), "a.yml", True),
        ("cache restore into the root places an untrusted tree",
         _job(CO, {"uses": "actions/cache/restore@v4",
                   "with": {"path": ".", "key": "k"}}, LOCAL), "a.yml", True),
        ("`unzip` inside an echo is not an extraction",
         _job(CO, _run("echo 'run unzip later'"), LOCAL), "a.yml", False),
        ("unparsable workflow fails",
         {"a.yml": "on: [push\njobs: {"}, "a.yml", True),
        ("missing register fails",
         dict(_job(CO, LOCAL), **{REPO_ONLY_PATH: None}), "a.yml", True),
        # --- US1: an untrusted placement over a trusted copy (FR-001/2/4)
        ("artifact at `.` taints a nested trusted copy",
         _job(*ART_OVER_SIDE, SREF), "a.yml", True),
        ("artifact at a sibling directory leaves the copy trusted",
         _job(CO, SIDE, _dl("art"), SREF), "a.yml", False),
        ("extraction at `.` taints a nested trusted copy",
         _job(CO, SIDE, _run("tar -xzf x.tgz -C ."), SREF), "a.yml", True),
        ("cp at `.` taints a nested trusted copy",
         _job(CO, SIDE, _run("cp -r other/. ."), SREF), "a.yml", True),
        ("mv at `.` taints a nested trusted copy",
         _job(CO, SIDE, _run("mv other/x ."), SREF), "a.yml", True),
        ("rsync at `.` taints a nested trusted copy",
         _job(CO, SIDE, _run("rsync -a other/ ."), SREF), "a.yml", True),
        ("cache restore at `.` taints a nested trusted copy",
         _job(CO, SIDE, {"uses": "actions/cache/restore@v4",
                         "with": {"path": ".", "key": "k"}}, SREF),
         "a.yml", True),
        ("untrusted checkout clean: false taints a nested trusted copy",
         _job(CO, SIDE, dict(PR_HEAD, **{"with": dict(
             PR_HEAD["with"], clean=False)}), SREF), "a.yml", True),
        ("run git checkout taints a nested trusted copy",
         _job(CO, SIDE, _run("git checkout origin/pr"), SREF), "a.yml", True),
        ("placement inside the copy taints only that sub-path",
         _job(CO, SIDE, _run("tar -xzf x.tgz -C " + SIDECAR + "/tmp"), SREF),
         "a.yml", False),
        ("placement at the copy's .git taints the whole copy",
         _job(CO, SIDE, _run("tar -xzf x.tgz -C " + SIDECAR + "/.git"), SREF),
         "a.yml", True),
        ("untrusted tree below the referenced directory fails the ref",
         _job(CO, _dl(".github/actions/x/inner"), LOCAL), "a.yml", True),
        # --- FR-003/004 restoring means
        ("git-style taint restored by a cleaning checkout alone",
         _job(CO, SIDE, _run("git checkout origin/x"), SIDE, SREF),
         "a.yml", False),
        ("git-style taint with no restoring step fails",
         _job(CO, SIDE, _run("git checkout origin/x"), SREF), "a.yml", True),
        ("non-git taint, cleaning checkout with no removal fails",
         _job(*ART_OVER_SIDE, SIDE, SREF), "a.yml", True),
        ("non-git taint, removal then cleaning checkout restores",
         _job(*ART_OVER_SIDE, _run("rm -rf " + SIDECAR), SIDE, SREF),
         "a.yml", False),
        ("removal with flags in any order restores",
         _job(*ART_OVER_SIDE, _run("rm -fr -- " + SIDECAR), SIDE, SREF),
         "a.yml", False),
        ("removal of an enclosing path restores",
         _job(CO, SIDE, _dl(SIDECAR + "/tmp"), _run("rm -rf ./" + SIDECAR),
              SIDE, SREF), "a.yml", False),
        ("removal before the placement does not restore",
         _job(CO, SIDE, _run("rm -rf " + SIDECAR), _dl("."), SIDE, SREF),
         "a.yml", True),
        ("rm without -r is not a removal",
         _job(*ART_OVER_SIDE, _run("rm -f " + SIDECAR), SIDE, SREF),
         "a.yml", True),
        ("root: non-git placement then cleaning checkout needs a removal",
         _job(CO, _dl("."), CO, LOCAL), "a.yml", True),
        ("root: removal then cleaning checkout restores",
         _job(CO, _dl("."), _run("find . -mindepth 1 -delete"), CO, LOCAL),
         "a.yml", False),
        ("root: rm -rf ./* then cleaning checkout restores",
         _job(CO, _dl("."), _run("rm -rf ./*"), CO, LOCAL), "a.yml", False),
        ("root: rm -rf workspace glob then cleaning checkout restores",
         _job(CO, _dl("."), _run('rm -rf "$GITHUB_WORKSPACE"/*'), CO, LOCAL),
         "a.yml", False),
        ("guard restores the sidecar after a root git-style placement",
         _job(CO, SIDE, _run("git checkout origin/x"), GUARD, SREF),
         "a.yml", False),
        ("guard restores nothing after a non-git placement",
         _job(*ART_OVER_SIDE, GUARD, SREF), "a.yml", True),
        ("guard does not restore a non-sidecar copy",
         _job(CO, _co_at(".wc-pristine-repo", ref="${{ github.sha }}"),
              _run("git checkout origin/x"), GUARD,
              {"uses": "./.wc-pristine-repo/.github/actions/x"}),
         "a.yml", True),
        ("guard after a git command elsewhere fails",
         _job(CO, SIDE, _co_at("art"), _run("git checkout origin/x"),
              _run("git -C art checkout y"), GUARD, SREF), "a.yml", True),
        ("guard step with a later git command elsewhere fails",
         _job(CO, SIDE, _co_at("art"), _run("git checkout origin/x"),
              _run(GUARD["run"] + "\ngit -C art checkout y"), SREF),
         "a.yml", True),
        ("guard over a placement inside the sidecar fails",
         _job(CO, SIDE, _run("git -C " + SIDECAR + " checkout x"), GUARD,
              SREF), "a.yml", True),
        ("restoring step with a different if: fails",
         _job(CO, SIDE, _run("git checkout x", **{"if": "github.event.a"}),
              dict(SIDE, **{"if": "github.event.b"}), SREF), "a.yml", True),
        ("restoring step with the same if: restores",
         _job(CO, SIDE, _run("git checkout x", **{"if": "github.event.a"}),
              dict(SIDE, **{"if": "github.event.a"}), SREF), "a.yml", False),
        ("restoring step with continue-on-error fails",
         _job(CO, SIDE, _run("git checkout x"),
              dict(SIDE, **{"continue-on-error": True}), SREF),
         "a.yml", True),
        ("guard with continue-on-error fails",
         _job(CO, SIDE, _run("git checkout x"),
              dict(GUARD, **{"continue-on-error": True}), SREF),
         "a.yml", True),
        ("later ./ step with always() after a restore fails",
         _job(CO, SIDE, _run("git checkout x"), SIDE,
              dict(SREF, **{"if": "always()"})), "a.yml", True),
        ("later ./ step with !cancelled() after a restore fails",
         _job(CO, SIDE, _run("git checkout x"), SIDE,
              dict(SREF, **{"if": "!cancelled()"})), "a.yml", True),
        ("later ./ step with cancelled() after a restore fails",
         _job(CO, SIDE, _run("git checkout x"), SIDE,
              dict(SREF, **{"if": "cancelled()"})), "a.yml", True),
        ("later ./ step with failure() after a restore fails",
         _job(CO, SIDE, _run("git checkout x"), SIDE,
              dict(SREF, **{"if": "failure()"})), "a.yml", True),
        ("later ./ step with negated success() after a restore fails",
         _job(CO, SIDE, _run("git checkout x"), SIDE,
              dict(SREF, **{"if": "!success()"})), "a.yml", True),
        ("later ./ step with compared success() after a restore fails",
         _job(CO, SIDE, _run("git checkout x"), SIDE,
              dict(SREF, **{"if": "success() == false"})), "a.yml", True),
        ("later ./ step with bare success() after a restore passes",
         _job(CO, SIDE, _run("git checkout x"), SIDE,
              dict(SREF, **{"if": "success() && github.event.a"})),
         "a.yml", False),
        ("later ./ step gated on the restoring step's outcome passes",
         _job(CO, SIDE, _run("git checkout x"), dict(SIDE, id="rc"),
              dict(SREF, **{"if": "always() && steps.rc.outcome == "
                                  "'success'"})), "a.yml", False),
        ("gated on only the re-checkout of two restoring steps fails",
         _job(*ART_OVER_SIDE, _run("rm -rf " + SIDECAR, id="rm"),
              dict(SIDE, id="rc"),
              dict(SREF, **{"if": "always() && steps.rc.outcome == "
                                  "'success'"})), "a.yml", True),
        ("gated on only the removal of two restoring steps fails",
         _job(*ART_OVER_SIDE, _run("rm -rf " + SIDECAR, id="rm"),
              dict(SIDE, id="rc"),
              dict(SREF, **{"if": "always() && steps.rm.outcome == "
                                  "'success'"})), "a.yml", True),
        ("gated on both restoring steps passes",
         _job(*ART_OVER_SIDE, _run("rm -rf " + SIDECAR, id="rm"),
              dict(SIDE, id="rc"),
              dict(SREF, **{"if": "always() && steps.rm.outcome == "
                                  "'success' && steps.rc.conclusion == "
                                  "'success'"})), "a.yml", False),
        ("gated on the guard passes",
         _job(CO, SIDE, _run("git checkout x"), dict(GUARD, id="g"),
              dict(SREF, **{"if": "always() && steps.g.outcome == "
                                  "'success'"})), "a.yml", False),
        ("restoring step with no id cannot satisfy the gating clause",
         _job(CO, SIDE, _run("git checkout x"), SIDE,
              dict(SREF, **{"if": "always() && steps.rc.outcome == "
                                  "'success'"})), "a.yml", True),
        ("re-taint after a restore fails again",
         _job(CO, SIDE, _run("git checkout x"), SIDE, _dl("."), SREF),
         "a.yml", True),
        # --- US2: placement forms (FR-005 to FR-008, FR-016)
        ("git fetch then git reset --hard places a tree",
         _job(CO, _run("git fetch origin x && git reset --hard FETCH_HEAD"),
              LOCAL), "a.yml", True),
        ("git -C . checkout places at the root",
         _job(CO, _run("git -C . checkout x"), LOCAL), "a.yml", True),
        ("git -C <sub> without a checkout there applies at the root",
         _job(CO, _run("git -C scratch checkout x"), LOCAL), "a.yml", True),
        ("git -C <sub> with a checkout there stays in the sub-tree",
         _job(CO, _co_at("scratch"), _run("git -C scratch checkout x"),
              LOCAL), "a.yml", False),
        ("cd <sub> then git checkout applies at the root",
         _job(CO, _run("cd scratch && git checkout x"), LOCAL), "a.yml", True),
        ("cd <sub> then git checkout in a checkout there stays in it",
         _job(CO, _co_at("scratch"), _run("cd scratch && git checkout x"),
              LOCAL), "a.yml", False),
        ("tar then cp in one step applies both",
         _job(CO, _run("tar -xzf a.tgz -C scratch\ncp -r b ."), LOCAL),
         "a.yml", True),
        ("tar then cp aimed elsewhere passes",
         _job(CO, _run("tar -xzf a.tgz -C scratch\ncp -r b scratch"), LOCAL),
         "a.yml", False),
        ("mixed-case Actions/Checkout@v5 is recognised",
         _job({"uses": "Actions/Checkout@v5", "with": PR_HEAD["with"]},
              LOCAL), "a.yml", True),
        ("mixed-case download-artifact is recognised",
         _job(CO, {"uses": "Actions/Download-Artifact@v5",
                   "with": {"path": "."}}, LOCAL), "a.yml", True),
        ("mixed-case cache restore is recognised",
         _job(CO, {"uses": "ACTIONS/cache/Restore@v4",
                   "with": {"path": ".", "key": "k"}}, LOCAL), "a.yml", True),
        ("path: ${{ github.workspace }} is the root",
         _job(CO, _dl("${{ github.workspace }}"), LOCAL), "a.yml", True),
        ("path: ${{ github.workspace }}/sub is the sub-path",
         _job(CO, _dl("${{ github.workspace }}/sub"), LOCAL), "a.yml", False),
        ("tar -C $GITHUB_WORKSPACE is the root",
         _job(CO, _run('tar -xzf a.tgz -C "$GITHUB_WORKSPACE"'), LOCAL),
         "a.yml", True),
        ("tar -C ${GITHUB_WORKSPACE}/sub is the sub-path",
         _job(CO, _run("tar -xzf a.tgz -C ${GITHUB_WORKSPACE}/sub"), LOCAL),
         "a.yml", False),
        ("pushd then popd returns to the root before a placement",
         _job(CO, _run("pushd scratch\npopd\ntar -xzf a.tgz"), LOCAL),
         "a.yml", True),
        ("cd then cd .. returns to the root before a placement",
         _job(CO, _run("cd scratch\ncd ..\ntar -xzf a.tgz"), LOCAL),
         "a.yml", True),
        ("a non-leading cd is followed",
         _job(CO, _run("echo hi\ncd scratch\ntar -xzf a.tgz"), LOCAL),
         "a.yml", False),
        ("an unfollowable cd puts later placements at the root",
         _job(CO, _run('cd "$SOMEWHERE"\ntar -xzf a.tgz -C scratch'), LOCAL),
         "a.yml", True),
        ("a cd inside a subshell does not leak",
         _job(CO, _run("(cd scratch && echo hi)\ntar -xzf a.tgz"), LOCAL),
         "a.yml", True),
        ("working-directory is the placement base",
         _job(CO, _run("tar -xzf a.tgz", **{"working-directory": "scratch"}),
              LOCAL), "a.yml", False),
        ("working-directory . is the root",
         _job(CO, _run("tar -xzf a.tgz", **{"working-directory": "."}),
              LOCAL), "a.yml", True),
        ("gh release download places a tree",
         _job(CO, _run("gh release download v1"), LOCAL), "a.yml", True),
        ("gh run download -D elsewhere leaves the root trusted",
         _job(CO, _run("gh run download 7 -D scratch"), LOCAL),
         "a.yml", False),
        ("git apply places a tree",
         _job(CO, _run("git apply x.patch"), LOCAL), "a.yml", True),
        ("git am places a tree",
         _job(CO, _run("git am x.patch"), LOCAL), "a.yml", True),
        ("git stash pop places a tree",
         _job(CO, _run("git stash pop"), LOCAL), "a.yml", True),
        ("git restore --source places a tree",
         _job(CO, _run("git restore --source=origin/x ."), LOCAL),
         "a.yml", True),
        ("git checkout -- file is not a placement",
         _job(CO, _run("git checkout -- file.txt"), LOCAL), "a.yml", False),
        ("a heredoc body is not read as commands",
         _job(CO, _run("cat <<EOF\ncp a .\nEOF\n"), LOCAL), "a.yml", False),
        ("cp -t DIR places at DIR",
         _job(CO, _run("cp -t . a b"), LOCAL), "a.yml", True),
        # --- FR-016 env resolution
        ("step env literal target resolves",
         _job(CO, _run("cp a $OUT", env={"OUT": "scratch"}), LOCAL),
         "a.yml", False),
        ("job env literal target resolves",
         _job(CO, _run("cp a ${OUT}"), LOCAL, job_env={"OUT": "scratch"}),
         "a.yml", False),
        ("expression env target resolves",
         _job(CO, _run("cp a ${{ env.OUT }}", env={"OUT": "scratch"}),
              LOCAL), "a.yml", False),
        ("composite env literal target resolves",
         dict(_job(CO, _call("c", env={"OUT": "scratch"}), LOCAL),
              **_composite("c", [{"run": "cp a $OUT"}])), "a.yml", False),
        ("no literal value falls back to the root",
         _job(CO, _run("cp a $OUT"), LOCAL), "a.yml", True),
        ("a run: reassignment disables the env literal",
         _job(CO, _run("OUT=.\ncp a $OUT", env={"OUT": "scratch"}), LOCAL),
         "a.yml", True),
        ("an earlier $GITHUB_ENV write disables the env literal",
         _job(CO, _run("echo OUT=. >> $GITHUB_ENV"),
              _run("cp a $OUT", env={"OUT": "scratch"}), LOCAL),
         "a.yml", True),
        ("$RUNNER_TEMP target is outside the workspace",
         _job(CO, _run('cp a "$RUNNER_TEMP/out"'), LOCAL), "a.yml", False),
        ("${{ runner.temp }} target is outside the workspace",
         _job(CO, _run("cp a ${{ runner.temp }}/out"), LOCAL), "a.yml", False),
        ("${RUNNER_TEMP} target is outside the workspace",
         _job(CO, _run("tar -xzf a.tgz -C ${RUNNER_TEMP}/x"), LOCAL),
         "a.yml", False),
        ("temp-prefixed target with .. is unresolved",
         _job(CO, _run("cp a $RUNNER_TEMP/../out"), LOCAL), "a.yml", True),
        ("a non-temp absolute path is unresolved",
         _job(CO, _run("cp a /tmp/out"), LOCAL), "a.yml", True),
        # --- US3: composites (FR-009 to FR-011)
        ("composite placing at the root taints the caller's tree",
         dict(_job(CO, _call("c"), LOCAL),
              **_composite("c", [{"run": "tar -xzf a.tgz"}])), "a.yml", True),
        ("composite that places elsewhere leaves the caller trusted",
         dict(_job(CO, _call("c"), LOCAL),
              **_composite("c", [{"run": "tar -xzf a.tgz -C scratch"}])),
         "a.yml", False),
        ("nested composite placement is walked",
         dict(_job(CO, _call("c1"), LOCAL),
              **dict(_composite("c1", [_call("c2")]),
                     **_composite("c2", [{"run": "tar -xzf a.tgz"}]))),
         "a.yml", True),
        ("composite checking out a PR head at the root",
         dict(_job(CO, SIDE, _call("c"), SREF),
              **_composite("c", [PR_HEAD])), "a.yml", True),
        ("self-calling composite is an error",
         dict(_job(CO, _call("c")), **_composite("c", [_call("c")])),
         "a.yml", True),
        ("mutually calling composites are an error",
         dict(_job(CO, _call("c1")),
              **dict(_composite("c1", [_call("c2")]),
                     **_composite("c2", [_call("c1")]))), "a.yml", True),
        ("a composite's own ./ reference is judged against the caller",
         dict(_job(CO, _run("tar -xzf a.tgz -C .github/actions/x/sub"),
                   _call("c")), **_composite("c", [LOCAL])), "a.yml", True),
        ("unreadable composite is an error",
         _job(CO, _call("gone")), "a.yml", True),
        ("unparsable composite is an error",
         dict(_job(CO, _call("c")),
              **{".github/actions/c/action.yml": "runs: [unclosed"}),
         "a.yml", True),
        ("non-composite action.yml is an error",
         dict(_job(CO, _call("c")),
              **{".github/actions/c/action.yml": yaml.safe_dump({
                  "runs": {"using": "node20", "main": "x.js"}})}),
         "a.yml", True),
        ("composite call under a trusted sub-path copy is read from the "
         "checked-in tree",
         _job(CO, SIDE, SREF), "a.yml", False),
        # --- FR-017: a write-protected copy
        ("artifact at `.` over a write-protected copy passes",
         _job(CO, SIDE, PROT, _dl("."), SREF), "a.yml", False),
        ("extraction at `.` over a write-protected copy passes",
         _job(CO, SIDE, PROT, _run("tar -xzf x.tgz -C ."), SREF),
         "a.yml", False),
        ("cp at `.` over a write-protected copy passes",
         _job(CO, SIDE, PROT, _run("cp -r other/. ."), SREF), "a.yml", False),
        ("cache restore at `.` over a write-protected copy passes",
         _job(CO, SIDE, PROT, {"uses": "actions/cache/restore@v4",
                               "with": {"path": ".", "key": "k"}}, SREF),
         "a.yml", False),
        ("untrusted checkout clean: false over a write-protected copy passes",
         _job(CO, SIDE, PROT, dict(PR_HEAD, **{"with": dict(
             PR_HEAD["with"], clean=False)}), SREF), "a.yml", False),
        ("run git checkout over a write-protected copy passes",
         _job(CO, SIDE, PROT, _run("git checkout origin/pr"), SREF),
         "a.yml", False),
        ("write protection in a container job does not shield the copy",
         _job(CO, SIDE, PROT, _dl("."), SREF, container="ubuntu:24.04"),
         "a.yml", True),
        ("sudo in the placing step breaks the write protection",
         _job(CO, SIDE, PROT, _run("sudo tar -xzf x.tgz -C ."), SREF),
         "a.yml", True),
        ("a later chmod breaks the write protection",
         _job(CO, SIDE, PROT, _run("chmod -R u+w " + SIDECAR), _dl("."), SREF),
         "a.yml", True),
        ("a later chown breaks the write protection",
         _job(CO, SIDE, PROT, _run("chown -R me " + SIDECAR), _dl("."), SREF),
         "a.yml", True),
        ("a chmod before the copy's checkout does not protect it",
         _job(CO, SIDE, PROT, SIDE, _dl("."), SREF), "a.yml", True),
        ("a chmod with a differing if: does not protect the copy",
         _job(CO, SIDE, dict(PROT, **{"if": "github.event.a"}),
              dict(_dl("."), **{"if": "github.event.b"}), SREF),
         "a.yml", True),
        ("a continue-on-error chmod does not protect the copy",
         _job(CO, SIDE, dict(PROT, **{"continue-on-error": True}), _dl("."),
              SREF), "a.yml", True),
        ("a placement inside the copy's .git still taints it",
         _job(CO, SIDE, PROT, _run("tar -xzf x.tgz -C " + SIDECAR + "/.git"),
              SREF), "a.yml", True),
        ("a placement at the copy itself still taints it",
         _job(CO, SIDE, PROT, _dl(SIDECAR), SREF), "a.yml", True),
        # --- FR-018: gated through a step that only runs on success
        ("gated on a success-only step after the restore passes",
         _job(CO, SIDE, _run("git checkout x"), SIDE, XSTEP,
              dict(SREF, **{"if": "!cancelled() && steps.x.outcome != "
                                  "'skipped'"})), "a.yml", False),
        ("gated through a two-step chain passes",
         _job(CO, SIDE, _run("git checkout x"), SIDE, XSTEP,
              _run("echo", id="x2", **{"if": "steps.x.outcome == 'success'"}),
              dict(SREF, **{"if": "always() && steps.x2.conclusion == "
                                  "'success'"})), "a.yml", False),
        ("gated on a step after an id-less guard passes",
         _job(CO, SIDE, _run("git checkout x"), GUARD, XSTEP,
              dict(SREF, **{"if": "!cancelled() && steps.x.outcome != "
                                  "'skipped'"})), "a.yml", False),
        ("gated on a step that carries always() fails",
         _job(CO, SIDE, _run("git checkout x"), SIDE,
              dict(XSTEP, **{"if": "always()"}),
              dict(SREF, **{"if": "!cancelled() && steps.x.outcome != "
                                  "'skipped'"})), "a.yml", True),
        ("gated on a step that carries !cancelled() fails",
         _job(CO, SIDE, _run("git checkout x"), SIDE,
              dict(XSTEP, **{"if": "!cancelled()"}),
              dict(SREF, **{"if": "!cancelled() && steps.x.outcome != "
                                  "'skipped'"})), "a.yml", True),
        ("gated on a step that comes before the restore fails",
         _job(CO, SIDE, _run("git checkout x"), XSTEP, SIDE,
              dict(SREF, **{"if": "!cancelled() && steps.x.outcome != "
                                  "'skipped'"})), "a.yml", True),
        ("a tainting placement between the step and the ./ step fails",
         _job(CO, SIDE, _run("git checkout x"), SIDE, XSTEP, _dl("."),
              dict(SREF, **{"if": "!cancelled() && steps.x.outcome != "
                                  "'skipped'"})), "a.yml", True),
        # --- FR-020: the post-agent re-checkout is the restore point
        ("post-agent step gated only through the agent step fails",
         _job(CO, SIDE, dict(XSTEP, id="agent"), dict(SIDE, id="rc"),
              dict(SREF, **{"if": "!cancelled() && steps.agent.outcome == "
                                  "'success'"})), "a.yml", True),
        ("post-agent step gated on the re-checkout passes",
         _job(CO, SIDE, dict(XSTEP, id="agent"), dict(SIDE, id="rc"),
              dict(SREF, **{"if": "!cancelled() && steps.rc.outcome == "
                                  "'success'"})), "a.yml", False),
        ("hyphenated re-checkout id is matched",
         _job(CO, SIDE, dict(XSTEP, id="agent-auto"), dict(SIDE, id="re-co"),
              dict(SREF, **{"if": "!cancelled() && steps.re-co.outcome == "
                                  "'success'"})), "a.yml", False),
        ("post-agent step gated through an X after the re-checkout passes",
         _job(CO, SIDE, dict(XSTEP, id="agent"), dict(SIDE, id="rc"),
              dict(XSTEP, id="x-y"),
              dict(SREF, **{"if": "!cancelled() && steps.x-y.outcome != "
                                  "'skipped'"})), "a.yml", False),
        ("ungated removal before the re-checkout fails",
         _job(CO, SIDE, dict(XSTEP, id="agent"),
              _run("rm -rf " + SIDECAR, id="rm"), dict(SIDE, id="rc"),
              dict(SREF, **{"if": "!cancelled() && steps.rc.outcome == "
                                  "'success'"})), "a.yml", True),
        ("removal and re-checkout both named passes",
         _job(CO, SIDE, dict(XSTEP, id="agent"),
              _run("rm -rf " + SIDECAR, id="rm"), dict(SIDE, id="rc"),
              dict(SREF, **{"if": "!cancelled() && steps.rc.outcome == "
                                  "'success' && steps.rm.outcome == "
                                  "'success'"})), "a.yml", False),
        ("re-checkout requiring the removal's success passes",
         _job(CO, SIDE, dict(XSTEP, id="agent"),
              _run("rm -rf " + SIDECAR, id="rm"),
              dict(SIDE, id="rc", **{"if": "steps.rm.outcome == 'success'"}),
              dict(SREF, **{"if": "!cancelled() && steps.rc.outcome == "
                                  "'success'"})), "a.yml", False),
        ("a continue-on-error re-checkout fails",
         _job(CO, SIDE, dict(SIDE, id="rc", **{"continue-on-error": True}),
              SREF), "a.yml", True),
        ("a continue-on-error re-checkout gated on its outcome passes",
         _job(CO, SIDE, dict(SIDE, id="rc", **{"continue-on-error": True}),
              dict(SREF, **{"if": "always() && steps.rc.outcome == "
                                  "'success'"})), "a.yml", False),
        ("a continue-on-error re-checkout gated on its conclusion fails",
         _job(CO, SIDE, dict(SIDE, id="rc", **{"continue-on-error": True}),
              dict(SREF, **{"if": "always() && steps.rc.conclusion == "
                                  "'success'"})), "a.yml", True),
        # --- FR-019: one fixed-name file from a temp root
        ("cp of one temp file to an unresolved target passes",
         _job(CO, _run('cp "$RUNNER_TEMP/out.json" "$target"'), LOCAL),
         "a.yml", False),
        ("a recursive cp from a temp root still taints",
         _job(CO, _run('cp -r "$RUNNER_TEMP/out.json" "$target"'), LOCAL),
         "a.yml", True),
        ("a glob source from a temp root still taints",
         _job(CO, _run('cp "$RUNNER_TEMP/"*.json "$target"'), LOCAL),
         "a.yml", True),
        ("a source outside a temp root still taints",
         _job(CO, _run('cp out.json "$target"'), LOCAL), "a.yml", True),
        ("a source named action.yml still taints",
         _job(CO, _run('cp "$RUNNER_TEMP/action.yml" "$target"'), LOCAL),
         "a.yml", True),
        ("a target naming action.yml still taints",
         _job(CO, _run('cp "$RUNNER_TEMP/out.json" "$target/action.yml"'),
              LOCAL), "a.yml", True),
        # --- US4: register entries (FR-012)
        ("register entry naming a missing file fails",
         dict(_job(CO, LOCAL),
              **{REPO_ONLY_PATH: json.dumps({"workflows": ["nope.yml"]})}),
         "a.yml", True),
        ("register entry without workflow_call fails",
         dict(_job(CO, LOCAL),
              **{REPO_ONLY_PATH: json.dumps({"workflows": ["a.yml"]})}),
         "a.yml", True),
    ]
    return cases


def _write_case(d, files):
    files = dict({REPO_ONLY_PATH: json.dumps({"workflows": []})}, **files)
    if ".github/actions/x/action.yml" not in files:
        files[".github/actions/x/action.yml"] = STUB_ACTION
    for rel, text in files.items():
        if text is None:
            continue
        path = os.path.join(d, rel if "/" in rel
                            else ".github/workflows/" + rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with io.open(path, "w", encoding="utf-8") as fh:
            fh.write(text)


def _run_cases(cases):
    """-> [(name, got, want)] for every case whose verdict differs."""
    bad = []
    for name, files, wf, want in cases:
        d = tempfile.mkdtemp(prefix="untrusted-selftest-")
        try:
            _write_case(d, files)
            got = bool(scan(d))
        finally:
            shutil.rmtree(d, ignore_errors=True)
        if got != want:
            bad.append((name, got, want))
    return bad


def _audit_case():
    d = tempfile.mkdtemp(prefix="untrusted-selftest-")
    try:
        _write_case(d, dict(
            _job(CO, _call("c"), LOCAL),
            **dict(_composite("c", [{"run": "tar -xzf a.tgz -C scratch"}]),
                   **_composite("lonely", [{"run": "cp -r a ."}]))))
        audit = {}
        scan(d, audit)
    finally:
        shutil.rmtree(d, ignore_errors=True)
    return ("audit lists a walked and a not-called placing composite" if
            ".github/actions/c" in audit.get("walked", ()) and
            ".github/actions/lonely" not in audit.get("walked", ()) and
            audit.get("placing") == [".github/actions/c",
                                     ".github/actions/lonely"] else None)


def self_test():
    cases = _cases()
    bad = _real_tree_mutations()
    for name, got, want in _run_cases(cases):
        bad += 1
        print("SELF-TEST FAIL: {0}: exposed={1}, wanted {2}".format(
            name, got, want))
    if _audit_case() is None:
        bad += 1
        print("SELF-TEST FAIL: --audit does not list the placing composites.")
    for rule in RULES:
        DISABLED.add(rule)
        try:
            flipped = _run_cases(cases)
        finally:
            DISABLED.discard(rule)
        if not flipped:
            bad += 1
            print("SELF-TEST FAIL: no case fails with the `{0}` rule removed."
                  .format(rule))
    if bad:
        return 1
    print("verify-untrusted-checkout-local-uses self-test: {0} cases, {1} "
          "shipped-workflow mutations and {2} rule-removal checks ok."
          .format(len(cases), len(REAL_MUTATIONS), len(RULES)))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--audit", action="store_true")
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--root", default=".")
    args = ap.parse_args(argv)
    if args.self_test:
        return self_test()
    info = {} if args.audit else None
    found = scan(args.root, info)
    for f, job, step, uses, tree, via in found:
        if job == ERROR_JOB:
            print("{0}{1}: cannot judge `./` references: {2}.".format(
                "" if args.audit else "::error::", f, uses))
            continue
        print("{0}{1}: job `{2}` step `{3}` runs `{4}` from an untrusted "
              "tree at `{5}`{6}.".format("" if args.audit else "::error::",
                                         f, job, step, uses, tree, via))
    if args.audit:
        for c in info["placing"]:
            print("audit: composite `{0}` has a placement step: {1}.".format(
                c, "walked" if c in info["walked"] else "not called"))
        print("verify-untrusted-checkout-local-uses audit: {0} exposed "
              "reference(s); {1} composite(s) with a placement step, {2} "
              "walked.".format(len(found), len(info["placing"]), len(
                  [c for c in info["placing"] if c in info["walked"]])))
        return 0
    if found:
        return 1
    print("verify-untrusted-checkout-local-uses: no `./` reference resolves "
          "in an untrusted tree.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

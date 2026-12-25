#!/usr/bin/env python3
"""Precondition of the `toctou-recheckout-*` register entries (spec 150).

Proves the step order that answers an untrusted-checkout TOCTOU alert on a
step that runs after an agent (docs/alerts-runbook.md): the local action the named step runs
comes from a checkout that was deleted and made again after the last agent
step, at the repository and ref the job used before the first one.

Exit 0 only when all of this holds in the named job:

1. The named step uses a local action (`uses: ./DIR/...`) in a directory DIR
   that a checkout before the first agent step made (`path: DIR`). The step
   itself runs no agent (nor calls the `claude` command in its own scripts),
   and every local action nested in it is in DIR too: GitHub looks a nested
   `uses: ./...` up from the workspace, which the agent can edit, not from
   the action's own checkout.
2. The step right after the last agent step is exactly `run: rm -rf -- DIR`,
   on that one line (a folded block can turn it into a comment), and the
   step right after that checks DIR out again, with the same `repository` and
   `ref`.
3. Neither the agent nor the workflow's own event expressions name what is
   fetched: `repository` and `ref` are both given, and each is one `inputs.`
   expression, or one `steps.ID.outputs.` expression whose step ID runs before
   the first agent step. `ref` may also be plain text; a `repository` in plain
   text is unproven, because the actions are read from this repository. A
   `github.` expression (a head branch, say) is unproven. The checkouts hold
   no input but the ones in _CHECKOUT_INPUTS: another could name a server or
   keep old files.
4. The named step's `if:` is a plain `&&` list that requires both steps'
   `.outcome == 'success'`. So the two steps may have an `if:` of their own:
   when either did not run or failed, the named step does not run.
5. Every step between the second checkout and the named step is a local action
   from DIR (as in 1), an action in _INERT_ACTIONS, or a bash or sh `run:`
   script that names no interpreter, git or script file (_RUNS_A_FILE), and
   not DIR, fills in no expression but the kinds in (3), and has only the
   keys in _SCRIPT_KEYS (a `working-directory:` could be DIR).
6. No `env:` in the workflow sets a variable that makes a shell or an action
   load a file (_LOADS_A_FILE), or is one expression that could.

The removal and the second checkout may hold only the keys this script reads,
a `defaults:` block sets nothing but a bash or sh `shell:` (another key could
move the removal to another directory), and every line must be one this script
can read (an expression that could set inputs unseen is not): anything else is
unproven. What an agent step is, and how a step is read, has one home:
step_before_agent.py.

Not proven here, so whoever registers a step must judge it:

- What the agent leaves on the runner outside DIR. Unless its sandbox stops
  it, a process it left running can write to DIR after the second checkout,
  and lines it added to $GITHUB_ENV or $GITHUB_PATH, a global git config, or
  an edited copy of a downloaded action reach every later step, the removal
  and the checkout included.
- What the steps in (5) do. _RUNS_A_FILE lists the usual ways to run a file
  the agent wrote, not all of them, a script can write to DIR without
  spelling its name, and an action from DIR can run git in the
  workspace, where the agent may have set hooks, or run the workspace's own
  files: `python3 -` there imports a `json.py` the agent left. The scripts
  of an action, the named step's included, are searched for `claude` only.
- That DIR holds this repository at a commit whose actions match the ones
  read here: `inputs.` names the repository and the ref, and a caller sets it.
- What the step ID in (3) computes, and what a caller passes as an input. A
  `ref` that is a branch name can also move between the two checkouts.

    step_after_recheckout.py --workflow F --job J --step S [--root DIR]

Exit 0 when proven, 1 when not, 3 (UNPROVEN_EXIT) when unproven, 2 when the
job or step cannot be found.
"""
from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _workflow  # noqa: E402
import step_before_agent as sba  # noqa: E402
from wc_alert_location import _unquote  # noqa: E402
from wc_decided_alert_register import UNPROVEN_EXIT  # noqa: E402

_DIR = re.compile(r"[A-Za-z0-9._-]+")
_FIXED = re.compile(
    r"(?:[\w./-]+|\$\{\{\s*(?:inputs\.[\w-]+"
    r"|steps\.(?P<step>[\w-]+)\.outputs\.[\w-]+)\s*\}\})")
_DEFAULTS = re.compile(r"^\s*['\"]?defaults['\"]?\s*:")
_DEFAULT_LINE = re.compile(r"\s*(?:run:|shell:\s*(?:bash|sh)(?: -e \{0\})?)\s*")
_KEY = re.compile(r"^['\"]?([A-Za-z0-9_-]+)['\"]?\s*:")
_STATUS_CALL = re.compile(r"\b(?:always|cancelled|success|failure)\(\)")
_LITERAL = re.compile(r"'[\w-]*'")
# An `env:` line that sets a variable naming code to load, or a whole map no
# line shows.
_LOADS_A_FILE = re.compile(
    r"^\s*(?:-\s+)?['\"]?(?:(?:BASH_ENV|ENV|PATH|SHELLOPTS|NODE_OPTIONS"
    r"|LD_\w+|PYTHON\w+)['\"]?\s*:|env['\"]?\s*:\s*[^\s#{])")
_EXPRESSION = re.compile(r"\$\{\{.*?\}\}", re.S)
_RUNS_IN_STRING = re.compile(r"\$\(|`|['\"].*[;&|]")
_CALLS_CLAUDE = re.compile(r"(?:^|[;&|(]|\brun['\"]?\s*:)\s*claude(?:\s|$)")
_SCRIPT_KEYS = {"name", "id", "if", "run", "shell", "env",
                "continue-on-error"}
_REMOVE_KEYS = {"name", "id", "if", "run"}
_CHECKOUT_KEYS = {"name", "id", "if", "uses", "with"}
_CHECKOUT_INPUTS = {"repository", "ref", "path", "token",
                    "persist-credentials"}
# Actions that run no file from the workspace and write none to it.
_INERT_ACTIONS = re.compile(
    r"actions/(?:upload-artifact|create-github-app-token)@[\w.-]+")
# Words that run a file, or a file that could be run. A denylist: see "Not
# proven here".
_RUNS_A_FILE = re.compile(
    r"(?<![\w-])(?:python[\d.]*|pypy[\d.]*|bash|sh|dash|zsh|pwsh|node|deno|bun"
    r"|npm|npx|pnpm|yarn|pip[\d.]*|pipx|uv|uvx|perl|ruby|php|go|cargo|make"
    r"|source|eval|exec|xargs|env|git|claude|docker|chmod)(?![\w-])"
    r"|(?:^|[;&|(])\s*\.\s+[\w$\"'/~-]|(?<![\w.])\.{1,2}/|\.(?:sh|bash|py|js|mjs|cjs|ts|rb|pl)\b"
    # a command that is a variable, or a path with no extension
    r"|(?:^|[;&|]|\$\(|\b(?:then|do|else)\s)\s*['\"]?"
    r"(?:\$[\w{]|[\w.$~{}-]*/[\w.])"
    r"|\b(?:if|elif|while|until|!)\s+['\"]?[\w.$~{}-]*/[\w.]"
    r"|GITHUB_WORKSPACE|github\.workspace|GITHUB_ENV|GITHUB_PATH", re.M)


def _keys(lines):
    """The step's own keys, in order. A line at the key column that is not a
    key adds None, which no allowed set holds."""
    col = _workflow._key_column(lines[0])
    out = []
    for n, line in enumerate(lines):
        if n and (not line.strip()
                  or len(line) - len(line.lstrip()) != col):
            continue
        m = _KEY.match(line[col:])
        out.append(m.group(1) if m else None)
    return out


def _only(lines, allowed):
    keys = _keys(lines)
    return len(keys) == len(set(keys)) and set(keys) <= allowed


def _with(lines, name):
    value = sba._with_value(lines, name)
    return None if value is None else _unquote(value)


def _plain_defaults(lines):
    """True when every `defaults:` block in the workflow holds only `run:`
    and a bash or sh `shell:` that stops at a failed command."""
    for i, line in enumerate(lines):
        if not _DEFAULTS.match(line):
            continue
        base = len(line) - len(line.lstrip())
        for inner in lines[i + 1:]:
            if not inner.strip() or inner.lstrip().startswith("#"):
                continue
            if len(inner) - len(inner.lstrip()) <= base:
                break
            if not _DEFAULT_LINE.fullmatch(inner):
                return False
    return True


def _is_removal(step, where):
    """True for a step that is only `run: rm -rf -- <where>`, on that line:
    a block's text is not judged, since its `#` lines are dropped here."""
    lines = sba._lines(step["text"])
    return _only(lines, _REMOVE_KEYS) \
        and sba._key(lines, "run") == "rm -rf -- " + where


def _checkout_dir(step):
    """The `path:` of a checkout step, or "" for the workspace itself."""
    path = _with(sba._lines(step["text"]), "path")
    path = sba._norm_target(path) if path else ""
    return "" if path == "." else path


def _plain_inputs(lines):
    """True when the checkout sets only inputs in _CHECKOUT_INPUTS, each
    once (the runner reads an input's name in any case)."""
    keys = [_KEY.match(body) for body in sba._with_keys(lines)]
    names = [m.group(1).lower() if m else None for m in keys]
    return len(names) == len(set(names)) and set(names) <= _CHECKOUT_INPUTS


def _stays_in(root, uses, where):
    """True when the local action `uses` names is in directory `where`, and
    so is every local action nested in it; any other action it uses is in
    _INERT_ACTIONS, and no script of theirs calls `claude`. The caller has checked that it runs no agent, so the
    composite can be read and does not include itself."""
    if not uses.startswith("./" + where + "/") or ".." in uses.split("/"):
        return False
    for line in _workflow.composite(root, uses)[1] or [None]:
        if line is None or _CALLS_CLAUDE.search(line):
            return False
        m = None if line.lstrip().startswith("#") else sba._ANY_USES.match(line)
        inner = _workflow._uses_value(m.group(1)) if m else None
        if inner is not None and not _INERT_ACTIONS.fullmatch(inner) \
                and not _stays_in(root, inner, where):
            return False
    return True


def _script(step):
    """The step's `run:` text, or None when it cannot be judged: an escape
    in a quoted value spells what no search sees. A `#` line is dropped as a
    comment unless, were it inside a string, it could still run something."""
    lines = [ln for ln in _workflow.key_lines(
        _workflow.split_lines(step["text"]), "run")
        if not ln.lstrip().startswith("#") or _RUNS_IN_STRING.search(ln)]
    if lines and lines[0].startswith('"') and "\\" in lines[0]:
        return None
    return "\n".join(lines)


def _harmless_between(step, where, root, before):
    """True for a step that may run between the second checkout and the named
    step: see (5) in the module text."""
    lines = sba._lines(step["text"])
    uses = sba._uses(step["text"])
    if uses is not None:
        uses = _workflow._uses_value(uses)
        return bool(_INERT_ACTIONS.fullmatch(uses)) \
            or _stays_in(root, uses, where)
    shell = _unquote(sba._key(lines, "shell") or "bash")
    script = _script(step)
    return _only(lines, _SCRIPT_KEYS) and shell in ("bash", "sh") \
        and script is not None and where not in script \
        and not _RUNS_A_FILE.search(script) \
        and all(_fixed(e, before) for e in _EXPRESSION.findall(script))


def _fixed(value, before):
    """True when `value` is given and is plain text, or one expression read
    from the inputs or from a step whose id is in `before`."""
    m = _FIXED.fullmatch(value or "")
    return bool(m) and (m.group("step") is None or m.group("step") in before)


def _requires(step):
    """Ids of the steps whose success the named step's `if:` requires. Empty
    when the condition is not a plain `&&` list."""
    cond = sba._key(sba._lines(step["text"]), "if")
    cond = _unquote(cond or "")
    m = re.fullmatch(r"\$\{\{(.*)\}\}", cond)
    cond = m.group(1) if m else cond
    rest = _LITERAL.sub("", _STATUS_CALL.sub("", cond))
    if "||" in rest or re.search(r"[()'\"{}]", rest):
        return set()
    out = set()
    for term in cond.split("&&"):
        m = re.fullmatch(r"steps\.([\w-]+)\.outcome\s*==\s*'success'",
                         term.strip())
        if m:
            out.add(m.group(1))
    return out


def verdict(text, job, step, root=None):
    """0, 1, 2 or UNPROVEN_EXIT for the named step (see the module text)."""
    steps = _workflow.job_steps(text, job)
    if steps is None:
        return 2
    at = _workflow.find_step(steps, step)
    if at is None:
        return 2
    lines = _workflow.split_lines(text)
    if _workflow.unread_lines(lines) or _workflow.has_quoted_steps(lines) \
            or not _plain_defaults(lines) \
            or any(map(_LOADS_A_FILE.match, lines)) \
            or not all(sba._uses_is_read(s["text"]) for s in steps):
        return UNPROVEN_EXIT

    uses = _workflow._uses_value(sba._uses(steps[at]["text"]) or "")
    where = uses[2:].split("/", 1)[0] if uses.startswith("./") else ""
    if not _DIR.fullmatch(where) or where in (".", "..", ".github"):
        return 1  # `.github` would be read as this tree's own, not a checkout
    agents = [i for i, s in enumerate(steps)
              if sba.is_agent(s["text"], root)]
    if not agents or agents[0] >= at:
        return 1  # no agent before the step: step_before_agent.py's case
    if at in agents:
        return UNPROVEN_EXIT
    first, last = agents[0], max(i for i in agents if i < at)

    if not _stays_in(root, uses, where):
        return UNPROVEN_EXIT

    checkouts = [i for i, s in enumerate(steps) if sba.is_checkout(s["text"])]
    made = [i for i in checkouts
            if i < first and _checkout_dir(steps[i]) == where]
    if not made or not any(last < i < at for i in checkouts) \
            or not any(_is_removal(s, where) for s in steps[last + 1:at]):
        return 1
    # directly after the agent: a step before or inside the pair could still
    # run what the agent wrote
    before = {s["id"] for s in steps[:first] if s["id"]}
    removal, redo = steps[last + 1], steps[last + 2]
    if not _is_removal(removal, where) or last + 2 not in checkouts \
            or _checkout_dir(redo) != where \
            or not all(_harmless_between(s, where, root, before)
                       for s in steps[last + 3:at]):
        return UNPROVEN_EXIT

    redo_lines = sba._lines(redo["text"])
    if not _only(redo_lines, _CHECKOUT_KEYS) or not all(
            _plain_inputs(sba._lines(steps[i]["text"]))
            for i in made + [last + 2]):
        return UNPROVEN_EXIT
    for name in ("repository", "ref"):
        value = _with(redo_lines, name)
        if not _fixed(value, before) \
                or name == "repository" and "${{" not in value:
            return UNPROVEN_EXIT
        for i in made:
            if _with(sba._lines(steps[i]["text"]), name) != value:
                return UNPROVEN_EXIT
    needed = _requires(steps[at])
    if redo["id"] not in needed or removal["id"] not in needed:
        return UNPROVEN_EXIT
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--workflow", required=True)
    ap.add_argument("--job", required=True)
    ap.add_argument("--step", required=True)
    ap.add_argument("--root", default=str(Path(__file__).resolve().parents[3]))
    args = ap.parse_args(argv)
    try:
        text = (Path(args.root) / args.workflow).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return 2
    return verdict(text, args.job, args.step, args.root)


if __name__ == "__main__":
    sys.exit(main())

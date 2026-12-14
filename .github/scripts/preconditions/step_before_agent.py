#!/usr/bin/env python3
"""Precondition of register entry `toctou-before-agent` (spec 150).

Proves the step order that makes an untrusted-checkout TOCTOU alert
harmless. Direction (T-MF59): in the named job, the named step comes
before every agent step, AND a step after it removes that checkout (`rm
-rf` of the workspace, or of the checkout's own `path:`) and a later
checkout redoes it before the first agent step. The proof does not hold
when no agent step comes after the named step (the job has none, or every
one runs before it), nor when any agent step runs before it (the step after
an agent step, or between two): exit 0 only when the step precedes every
agent step and the checkout is redone before the first.

A step is read only through its real keys (T-MF23): comment lines are
dropped first, and only a `uses:` key at the step's own key column counts,
so `uses:` inside a string, a `run:` block or a comment is not a step. An
agent step is one that uses an `anthropics/` or `claude-code` action, or a
local composite action (`uses: ./...`), which can wrap one.

A later checkout redoes the named one only when it provably runs and
fetches the same thing (T-MF68): it has no `if:` and no
`continue-on-error:`, and the same `repository` and `ref` as the named
step. A removal followed only by checkouts that fail that test proves
nothing either way: the verdict is unproven.

    step_before_agent.py --workflow F --job J --step S [--root DIR]

Exit 0 when proven, 1 when not, 3 (UNPROVEN_EXIT) when unproven, 2 when the
job or step cannot be found.
"""
from __future__ import annotations

import argparse
import os
import re
import shlex
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _workflow  # noqa: E402
# The unproven exit status has one home: the register module.
from wc_decided_alert_register import UNPROVEN_EXIT  # noqa: E402

AGENT = re.compile(r"^['\"]?(?:\./|[^\s'\"]*(?:anthropics/|claude-code))",
                   re.I)
CHECKOUT = re.compile(r"^['\"]?actions/checkout@", re.I)
WORKSPACE = "$GITHUB_WORKSPACE"
_WS_SPELLINGS = re.compile(
    r"\$\{\{\s*github\.workspace\s*\}\}|\$\{GITHUB_WORKSPACE\}")
_PUNCT = set("();<>|&")
_ASSIGN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
# A step's own `run:` key (and its list dash) on the line it starts, with
# any block-scalar indicator, so the command after it is read as a command.
_RUN_PREFIX = re.compile(r"^\s*(?:-\s+)?run\s*:\s*(?:[|>][-+0-9]*\s*)?")


def _lines(step_text):
    """The step's lines with whole-line comments dropped (T-MF23 a)."""
    return [ln for ln in step_text.splitlines()
            if not ln.lstrip().startswith("#")]


def _key_column(first):
    """Column where the step's keys start: after `- ` on its first line."""
    body = first.lstrip()
    if not body.startswith("-"):
        return len(first) - len(body)
    after = body[1:]
    return (len(first) - len(body)) + 1 + (len(after) - len(after.lstrip()))


def _key(lines, name):
    """Value of the step's own `name:` key, or None (T-MF23 c)."""
    if not lines:
        return None
    col = _key_column(lines[0])
    pat = re.compile(r"^{0}\s*:\s*(.*?)\s*$".format(re.escape(name)))
    for n, line in enumerate(lines):
        if n == 0:
            text = line[col:] if len(line) > col else ""
        elif len(line) - len(line.lstrip()) == col:
            text = line[col:]
        else:
            continue
        m = pat.match(text)
        if m:
            return re.sub(r"\s+#.*$", "", m.group(1))
    return None


def _with_value(lines, name):
    """Value of `name` in the step's own `with:` map, or None."""
    if not lines:
        return None
    col = _key_column(lines[0])
    inside = None  # "pending" after `with:`, then its keys' indent
    pat = re.compile(r"^{0}\s*:\s*(.*?)\s*$".format(re.escape(name)))
    for n, line in enumerate(lines):
        if n == 0:
            ind, body = col, line[col:]
        else:
            ind, body = len(line) - len(line.lstrip()), line.lstrip()
        if not body.strip():
            continue
        if ind <= col:
            inside = "pending" if re.match(r"^with\s*:\s*$", body) else None
            continue
        if inside == "pending":
            inside = ind
        if inside == ind:
            m = pat.match(body)
            if m:
                return re.sub(r"\s+#.*$", "", m.group(1))
    return None


def _uses(step_text):
    return _key(_lines(step_text), "uses")


def is_agent(step_text):
    value = _uses(step_text)
    return bool(value) and bool(AGENT.match(value))


def is_checkout(step_text):
    value = _uses(step_text)
    return bool(value) and bool(CHECKOUT.match(value))


def _norm_target(arg):
    arg = arg.rstrip("/") or "/"
    while arg.startswith("./"):
        arg = arg[2:]
    return arg


def targets(checkout_text):
    """Removal targets that clear the checkout (T-MF23 b): the workspace,
    or the checkout's own `path:` (bare or under the workspace)."""
    out = {WORKSPACE}
    path = _with_value(_lines(checkout_text), "path")
    if path:
        path = _norm_target(path.strip("'\""))
        if path and path not in (".", "/"):
            out.update({path, WORKSPACE + "/" + path})
    return out


def _commands(line):
    """The simple commands of one shell line, each a token list. Quotes are
    honoured, so an operator inside a string does not split it (T-MF31)."""
    lex = shlex.shlex(line, posix=True, punctuation_chars=True)
    lex.whitespace_split = True
    try:
        toks = list(lex)
    except ValueError:
        return []
    out, cur = [], []
    for tok in toks:
        if tok and all(c in _PUNCT for c in tok):
            out.append(cur)
            cur = []
        else:
            cur.append(tok)
    out.append(cur)
    return [c for c in out if c]


def _command_word(toks):
    """Index of the command word: past `VAR=value` assignments and a
    leading `sudo`, or None when nothing is left."""
    i = 0
    while i < len(toks) and _ASSIGN.match(toks[i]):
        i += 1
    if i < len(toks) and toks[i] == "sudo":
        i += 1
    return i if i < len(toks) else None


def removes(step_text, wanted):
    """True when an `rm` with -r and -f in the step removes one of
    `wanted` (comment lines dropped first). `rm` must be the command word
    of its command (T-MF31): `echo rm -rf ...` or `rm` inside a string is
    not a removal. A step carrying an `if:` key, whatever its value, may
    not run and so proves nothing (T-MF32)."""
    lines = _lines(step_text)
    if _key(lines, "if") is not None:
        return False
    for line in lines:
        line = _WS_SPELLINGS.sub(WORKSPACE, _RUN_PREFIX.sub("", line))
        for toks in _commands(line):
            at = _command_word(toks)
            if at is None or os.path.basename(toks[at]) != "rm":
                continue
            args = toks[at + 1:]
            flags = "".join(a[1:] for a in args
                            if a.startswith("-") and not a.startswith("--"))
            longs = {a for a in args if a.startswith("--")}
            recursive = "r" in flags.lower() or "--recursive" in longs
            force = "f" in flags or "--force" in longs
            if not (recursive and force):
                continue
            if any(_norm_target(a) in wanted for a in args
                   if not a.startswith("-")):
                return True
    return False


def verdict(text, job, step):
    steps = _workflow.job_steps(text, job)
    if steps is None:
        return 2
    at = _workflow.find_step(steps, step)
    if at is None:
        return 2
    agents = [i for i, s in enumerate(steps) if is_agent(s["text"])]
    # T-MF59: the step must precede every agent step. No agent step after
    # it (none at all, or all before it) and any agent step before it
    # (after one, or between two) are both unproven.
    if not agents or any(i < at for i in agents):
        return 1
    first = agents[0]
    named = steps[at]["text"]
    wanted = targets(named)
    doubt = False
    # remove-and-redo between the step and the first agent step
    for i in range(at + 1, first):
        if removes(steps[i]["text"], wanted):
            for j in range(i + 1, first):
                text = steps[j]["text"]
                if not is_checkout(text):
                    continue
                if redoes(text, named):
                    return 0
                # A checkout that may not run, may fail unnoticed, or may
                # fetch something else proves nothing either way (T-MF68).
                doubt = True
    return UNPROVEN_EXIT if doubt else 1


def _plain(value):
    return None if value is None else value.strip().strip("'\"").strip()


def redoes(checkout_text, named_text):
    """True when a later checkout provably redoes the named one (T-MF68):
    it has no `if:` and no `continue-on-error:` key, whatever their values,
    and checks out the same `repository` and `ref` as the named step (both
    absent counts as the same)."""
    lines = _lines(checkout_text)
    if _key(lines, "if") is not None \
            or _key(lines, "continue-on-error") is not None:
        return False
    mine, theirs = _lines(named_text), lines
    return all(_plain(_with_value(mine, k)) == _plain(_with_value(theirs, k))
               for k in ("repository", "ref"))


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
    return verdict(text, args.job, args.step)


if __name__ == "__main__":
    sys.exit(main())

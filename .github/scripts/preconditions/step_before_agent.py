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
local composite action (`uses: ./...`) that runs one (T-MF108): the
composite's action.yml is read through preconditions/_workflow.py's
`composite`, and one that cannot be found, read or parsed stays an agent.
Such a composite only may run one, so when no other agent step comes after
the named step the verdict is unproven, never a pass.

A later checkout redoes the named one only when it provably runs and
fetches the same thing (T-MF68): it has no `if:` and no
`continue-on-error:`, and the same `repository` and `ref` as the named
step. A removal followed only by checkouts that fail that test proves
nothing either way: the verdict is unproven.

A removal counts only when it is its own command in a step that always
runs and fails on a failed command (T-MF90): an `rm` joined to another
command by `&&`, `||`, `;`, `|` or `&`, inside an `if`, loop or group, or
in a step with an `if:` or `continue-on-error:` key, may not run, and the
verdict is unproven, never a pass.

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


def _lines(step_text):
    """The step's lines with whole-line comments dropped (T-MF23 a)."""
    return [ln for ln in step_text.splitlines()
            if not ln.lstrip().startswith("#")]


# Column where the step's keys start, after `- ` on its first line: one
# home, preconditions/_workflow.py (T-MF82).
_key_column = _workflow._key_column


_QUOTED = re.compile(
    r"^('(?:[^']|'')*'|\"(?:[^\"\\]|\\.)*\")(?:\s+#.*)?$")


def _drop_comment(value):
    """`value` without a trailing ` #` comment; a quoted scalar ends at its
    closing quote, so a ` #` inside the quotes is content."""
    q = _QUOTED.match(value)
    return q.group(1) if q else re.sub(r"\s+#.*$", "", value)


def _key(lines, name):
    """Value of the step's own `name:` key, or None (T-MF23 c)."""
    if not lines:
        return None
    col = _key_column(lines[0])
    pat = re.compile(r"^['\"]?{0}['\"]?\s*:\s*(.*?)\s*$".format(
        re.escape(name)))
    for n, line in enumerate(lines):
        if n == 0:
            text = line[col:] if len(line) > col else ""
        elif len(line) - len(line.lstrip()) == col:
            text = line[col:]
        else:
            continue
        m = pat.match(text)
        if m:
            return _drop_comment(m.group(1))
    return None


_WITH = re.compile(r"^['\"]?with['\"]?\s*:\s*(?:#.*)?$")


def _with_keys(lines):
    """Each line at the key column of the step's own `with:` map, its
    indent dropped."""
    if not lines:
        return
    col = _key_column(lines[0])
    inside = None  # "pending" after `with:`, then its keys' indent
    for n, line in enumerate(lines):
        if n == 0:
            ind, body = col, line[col:]
        else:
            ind, body = len(line) - len(line.lstrip()), line.lstrip()
        if not body.strip():
            continue
        if ind <= col:
            inside = "pending" if _WITH.match(body) else None
            continue
        if inside == "pending":
            inside = ind
        if inside == ind:
            yield body


def _with_value(lines, name):
    """Value of `name` in the step's own `with:` map, or None. Either key
    may be quoted, and an input's name counts in any case, as the runner
    reads it."""
    pat = re.compile(r"^['\"]?{0}['\"]?\s*:\s*(.*?)\s*$".format(
        re.escape(name)), re.I)
    for body in _with_keys(lines):
        m = pat.match(body)
        if m:
            return _drop_comment(m.group(1))
    return None


def _uses(step_text):
    return _key(_lines(step_text), "uses")


_ANY_USES = re.compile(r"^\s*(?:-\s+)?['\"]?uses['\"]?\s*:\s*(.*?)\s*$")


# A `uses:` value a composite's step can be judged by: a plain reference, not
# a block scalar header, an escape or an empty value that hides one.
_READ_USES = re.compile(r"[\w.:/@-]+")


def _composite_runs_agent(root, value, stack=()):
    """Whether the local composite `value` names runs an agent (T-MF108):
    True when one of its steps, or a nested local composite's, uses an
    agent action; False when it provably runs none; None when it cannot be
    told: the composite cannot be resolved (_workflow.composite), read or
    parsed, has a line _workflow.unread_lines cannot read or a `uses:`
    value that is not a plain reference, or includes itself."""
    where, runs = _workflow.composite(root, value)
    if where is None or runs is None or where in stack:
        return None
    # an unread line could hide a `uses` key; a `with:` expression or an
    # expression key cannot, since no input names an action
    result = None if _workflow.unread_lines(runs, inputs=False) else False
    for line in runs:
        if line.lstrip().startswith("#"):
            continue
        m = _ANY_USES.match(line)
        if not m:
            continue
        inner = _workflow._uses_value(m.group(1))
        if not _READ_USES.fullmatch(inner):
            result = None
        elif inner.startswith("./"):
            nested = _composite_runs_agent(root, inner, stack + (where,))
            if nested:
                return True
            if nested is None:
                result = None
        elif AGENT.match(inner):
            return True
    return result


def _is_flow_step(step_text):
    """True when the step's own mapping is written in flow style (`{`)."""
    lines = _lines(step_text)
    if not lines:
        return False
    return lines[0][_key_column(lines[0]):].lstrip().startswith("{")


def _runs_agent(step_text, root=None):
    """True for a step that uses an `anthropics/` or `claude-code` action,
    or a local composite (`uses: ./...`) that runs one; None for a local
    composite that cannot be told (_composite_runs_agent); else False. With
    no `root` to read the composite from, every local composite is True."""
    if _key(_lines(step_text), "parallel") is not None:
        # A `parallel:` step nests steps this reader does not walk, so an
        # agent inside it is unseen: unproven, so it counts as an agent.
        return True
    value = _uses(step_text)
    if value is None and _is_flow_step(step_text):
        # A flow-mapping step (`- {uses: ...}`) cannot be read for its
        # keys: unproven, so it counts as an agent (fail closed).
        return True
    if not value or not AGENT.match(value):
        return False
    plain = _workflow._uses_value(value)
    if root is None or not plain.startswith("./"):
        return True
    return _composite_runs_agent(root, plain)


def is_agent(step_text, root=None):
    """True unless the step provably runs no agent: a composite that cannot
    be told counts as one (fail closed)."""
    return _runs_agent(step_text, root) is not False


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
    """(commands, operators) of one shell line: each command a token list,
    and every operator token (`&&`, `||`, `;`, `|`, `&`, `<<`, ...) seen.
    Quotes are honoured, so an operator inside a string does not split it
    (T-MF31). None when the line cannot be tokenized."""
    lex = shlex.shlex(line, posix=True, punctuation_chars=True)
    lex.whitespace_split = True
    try:
        toks = list(lex)
    except ValueError:
        return None
    out, cur, ops = [], [], []
    for tok in toks:
        if tok and all(c in _PUNCT for c in tok):
            ops.append(tok)
            out.append(cur)
            cur = []
        else:
            cur.append(tok)
    out.append(cur)
    return [c for c in out if c], ops


# Reserved words that may lead a command (`then rm ...`): skipped to reach
# the command word. Openers and closers of a compound command are counted
# so an `rm` inside one is known to be conditional or repeated (T-MF90).
_LEADERS = {"then", "do", "else", "elif", "!", "time"}
_OPENERS = {"if", "case", "for", "while", "until", "select", "{",
            "function"}
_CLOSERS = {"fi", "esac", "done", "}"}
# Shells under which a failing `rm` fails the step (GitHub runs both with
# `-e`); any other `shell:` may carry on past a failed removal.
_FAILING_SHELLS = {"bash", "sh"}

REMOVES = "removes"
UNPROVEN = "unproven"


def _command_word(toks):
    """Index of the command word: past `VAR=value` assignments and a
    leading `sudo`, or None when nothing is left."""
    i = 0
    while i < len(toks) and _ASSIGN.match(toks[i]):
        i += 1
    if i < len(toks) and toks[i] == "sudo":
        i += 1
    return i if i < len(toks) else None


def _run_script(lines):
    """The lines of the step's own `run:` value, or [] (one home:
    preconditions/_workflow.py's key_lines, T-MF111)."""
    return _workflow.key_lines(lines, "run")


def _logical_lines(script):
    """Script lines with continuations joined: a trailing `\\`, or a
    trailing `&&`, `||` or `|`, carries the command onto the next line, so
    `cond &&` + newline + `rm ...` is read as one line (T-MF90)."""
    out, cur = [], ""
    for line in script:
        cur = (cur + " " + line.strip()) if cur else line.strip()
        if cur.endswith("\\"):
            cur = cur[:-1]
            continue
        if re.search(r"(?:&&|\|\||\|)\s*$", cur):
            continue
        out.append(cur)
        cur = ""
    if cur:
        out.append(cur)
    return out


def _is_target_rm(toks, wanted):
    """True when `toks` is an `rm` with -r and -f of one of `wanted`."""
    at = _command_word(toks)
    if at is None or os.path.basename(toks[at]) != "rm":
        return False
    args = toks[at + 1:]
    flags = "".join(a[1:] for a in args
                    if a.startswith("-") and not a.startswith("--"))
    longs = {a for a in args if a.startswith("--")}
    recursive = "r" in flags.lower() or "--recursive" in longs
    force = "f" in flags or "--force" in longs
    return recursive and force and any(
        _norm_target(a) in wanted for a in args if not a.startswith("-"))


def _default_shell_fails_open(text):
    """True when the workflow text sets a `defaults: run: shell:` that is
    not a failing shell. Any such default anywhere (workflow or job level)
    counts: a step without its own `shell:` may inherit it, so a removal
    there is never proven."""
    lines = _workflow.split_lines(text)
    for i, line in enumerate(lines):
        if line.strip() != "defaults:":
            continue
        base = len(line) - len(line.lstrip())
        in_run = False
        for nxt in lines[i + 1:]:
            if not nxt.strip() or nxt.lstrip().startswith("#"):
                continue
            if len(nxt) - len(nxt.lstrip()) <= base:
                break
            word = nxt.strip()
            if word == "run:":
                in_run = True
            elif in_run and word.startswith("shell:"):
                val = word[len("shell:"):].split(" #")[0].strip("'\" ")
                if val not in _FAILING_SHELLS:
                    return True
    return False


def removes(step_text, wanted, default_unsafe=False):
    """REMOVES when the step unconditionally removes one of `wanted` with
    an `rm` carrying -r and -f; UNPROVEN when it has such an `rm` that may
    not run or may not finish; None when it has none.

    `rm` must be the command word of its command (T-MF31): `echo rm -rf
    ...` or `rm` inside a string is not a removal. It counts as REMOVES
    only when it is its own command (T-MF90): alone on its logical line (no
    `&&`, `||`, `;`, `|` or `&` joining it to another command), not inside
    an `if`, loop, `case` or `{ }` group, not after a heredoc or `set +e`,
    and in a step with no `if:` key and no `continue-on-error:` key
    (whatever their values, T-MF32) whose shell fails on a failed command.
    Every other shape of a matching `rm` is UNPROVEN, never a pass."""
    lines = _lines(step_text)
    guarded = (_key(lines, "if") is not None
               or _key(lines, "continue-on-error") is not None)
    shell = _key(lines, "shell")
    if shell is not None and shell.strip("'\" ") not in _FAILING_SHELLS:
        guarded = True
    elif shell is None and default_unsafe:
        guarded = True  # inherits a `defaults.run.shell` without `-e`
    # A relative target means the checkout only from the workspace root: a
    # `working-directory:` elsewhere, or a `cd`/`pushd`/`popd` before the
    # `rm`, makes it UNPROVEN, never REMOVES.
    wd = _key(lines, "working-directory")
    moved = wd is not None and _norm_target(_WS_SPELLINGS.sub(
        WORKSPACE, wd.strip("'\" "))) not in (".", WORKSPACE)
    absolute = {w for w in wanted if w.startswith((WORKSPACE, "/"))}
    found, depth, opaque = None, 0, False
    for line in _logical_lines(_run_script(lines)):
        parsed = _commands(_WS_SPELLINGS.sub(WORKSPACE, line))
        if parsed is None:
            # Unbalanced quotes: what follows cannot be read as commands.
            opaque = True
            continue
        cmds, ops = parsed
        for toks in cmds:
            while toks and toks[0] in _LEADERS:
                toks = toks[1:]
            if not toks:
                continue
            if toks[0] in _CLOSERS:
                depth = max(0, depth - 1)
                continue
            if toks[0] in _OPENERS:
                depth += 1
                toks = toks[1:]
            if toks[:1] == ["set"] and (
                    "+e" in toks or ("+o" in toks and "errexit" in toks)):
                opaque = True
            at = _command_word(toks)
            if at is not None and toks[at] in ("exit", "return"):
                opaque = True  # an earlier `|| exit 0` can skip the rm
            if toks[:1] in (["cd"], ["pushd"], ["popd"]):
                moved = True
            if not _is_target_rm(toks, wanted):
                continue
            if moved and not _is_target_rm(toks, absolute):
                found = UNPROVEN
                continue
            if not (guarded or opaque or depth or ops):
                return REMOVES
            found = UNPROVEN
        if any(op.startswith("<<") for op in ops):
            opaque = True  # heredoc body lines are not commands
    return found


def _uses_is_read(step_text):
    """True when the step's `uses:`, or its absence, is known. _key() takes
    the key column from the step's first line, so a dash with no key after
    it (`-  # note`) leaves the keys below it unseen."""
    first = step_text.split("\n", 1)[0]
    if first[_key_column(first):][:1] in ("", "#"):
        return False
    value = _uses(step_text)
    return value is None or bool(
        _READ_USES.fullmatch(_workflow._uses_value(value)))


def verdict(text, job, step, root=None):
    """0, 1, 2 or UNPROVEN_EXIT for the named step. _verdict() reads the
    steps line by line, so a workflow with a line _workflow.unread_lines
    cannot read, or a job with a step _uses_is_read() cannot vouch for,
    could hold an agent step it missed: never a pass."""
    out = _verdict(text, job, step, root)
    if out == 0 and (
            _workflow.unread_lines(_workflow.split_lines(text))
            or _workflow.has_quoted_steps(_workflow.split_lines(text))
            or not all(_uses_is_read(s["text"])
                       for s in _workflow.job_steps(text, job))):
        return UNPROVEN_EXIT
    return out


def _verdict(text, job, step, root):
    steps = _workflow.job_steps(text, job)
    if steps is None:
        return 2
    at = _workflow.find_step(steps, step)
    if at is None:
        return 2
    runs = [_runs_agent(s["text"], root) for s in steps]
    agents = [i for i, r in enumerate(runs) if r is not False]
    # T-MF59: the step must precede every agent step. No agent step after
    # it (none at all, or all before it) and any agent step before it
    # (after one, or between two) are both unproven.
    if not agents or any(i < at for i in agents):
        return 1
    first = agents[0]
    named = steps[at]["text"]
    wanted = targets(named)
    doubt = False
    default_unsafe = _default_shell_fails_open(text)
    # remove-and-redo between the step and the first agent step
    for i in range(at + 1, first):
        removal = removes(steps[i]["text"], wanted, default_unsafe)
        if removal == UNPROVEN:
            # A removal that may not run or finish proves nothing either
            # way (T-MF90); an unconditional one later can still prove.
            doubt = True
        if removal == REMOVES:
            for j in range(i + 1, first):
                text = steps[j]["text"]
                if not is_checkout(text):
                    continue
                if redoes(text, named):
                    # Only composites that may run an agent after the step:
                    # that an agent step comes after it is not proven.
                    return 0 if True in runs else UNPROVEN_EXIT
                # A checkout that may not run, may fail unnoticed, or may
                # fetch something else proves nothing either way (T-MF68).
                doubt = True
    return UNPROVEN_EXIT if doubt else 1


def _plain(value):
    return None if value is None else value.strip().strip("'\"").strip()


# a quoted key holding an expression; an unquoted one is never read
# (_workflow.unread_lines)
_EXPRESSION_KEY = re.compile(r"""'[^']*\$\{\{|"[^"]*\$\{\{""")


def _with_is_unseen(lines):
    """True when the step's `with:` can hold inputs _with_value() cannot
    see: it has a value on its own line that is not `{}` (GitHub takes an
    expression for the whole map), or a key that is an expression
    (`"${{ insert }}"` merges a whole map in)."""
    value = _key(lines, "with")
    if value and not re.match(r"#|\{\s*\}$", value):
        return True
    return any(_EXPRESSION_KEY.match(body) for body in _with_keys(lines))


def redoes(checkout_text, named_text):
    """True when a later checkout provably redoes the named one (T-MF68):
    it has no `if:` and no `continue-on-error:` key, whatever their values,
    and checks out the same `repository`, `ref` and `github-server-url` as the named step (each
    absent counts as the same). A block scalar's text is not read, so one
    is never the same, and neither is a `with:` whose inputs an expression
    can set unseen."""
    lines = _lines(checkout_text)
    if _key(lines, "if") is not None \
            or _key(lines, "continue-on-error") is not None:
        return False
    mine, theirs = _lines(named_text), lines
    if _with_is_unseen(mine) or _with_is_unseen(theirs):
        return False
    for k in ("repository", "ref", "github-server-url"):
        value = _plain(_with_value(mine, k))
        if value != _plain(_with_value(theirs, k)) \
                or (value or "").startswith(("|", ">")):
            return False
        # The same expression reads the step's own `env:`: with an `env:`
        # on either step the same text can name two different refs.
        if "${{" in (value or "") and (_key(mine, "env") is not None
                                       or _key(theirs, "env") is not None):
            return False
    return True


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

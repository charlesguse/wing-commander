#!/usr/bin/env python3
"""Precondition of the `toctou-recheckout-*` register entries (spec 150).

Proves the step order that makes an untrusted-checkout TOCTOU alert harmless
on a step that runs after an agent: the local action the named step runs
comes from a checkout that was deleted and made again after the last agent
step, at the repository and ref the job used before the first one.

Exit 0 only when all of this holds in the named job:

1. The named step uses a local action (`uses: ./DIR/...`) in a directory DIR
   that a checkout before the first agent step made (`path: DIR`). The step
   itself runs no agent.
2. After the last agent step, one step is exactly `run: rm -rf -- DIR` and a
   later one checks DIR out again, with the same `repository` and `ref`. No
   other checkout runs between that one and the named step.
3. Neither the agent nor the event's own text names what is fetched:
   `repository` and `ref` are both given, and each is plain text, one
   `inputs.` expression, or one `steps.ID.outputs.` expression whose step ID
   runs before the first agent step. A `github.` expression (a head branch,
   say) is unproven.
4. The named step's `if:` is a plain `&&` list that requires both steps'
   `.outcome == 'success'`. So the two steps may have an `if:` of their own:
   when either did not run or failed, the named step does not run.

The removal and the second checkout may hold only the keys this script reads,
a `defaults:` block sets nothing but a bash or sh `shell:` (another key could
move the removal to another directory), and every line must be one this script can read (an expression that could set
inputs unseen is not): anything else is unproven. What an agent step is, and how a step is read, has one home:
step_before_agent.py.

Not proven here: what the step ID in (3) computes, and what the workflow's own
steps between the checkout and the named step do. Both are this repository's
code, not the agent's.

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
_REMOVE_KEYS = {"name", "id", "if", "run"}
_CHECKOUT_KEYS = {"name", "id", "if", "uses", "with"}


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
    """True for a step that is only `rm -rf -- <where>`, on one line."""
    lines = sba._lines(step["text"])
    script = [ln.strip() for ln in _workflow.key_lines(lines, "run")
              if ln.strip()]
    return _only(lines, _REMOVE_KEYS) and script == ["rm -rf -- " + where]


def _checkout_dir(step):
    """The `path:` of a checkout step, or "" for the workspace itself."""
    path = _with(sba._lines(step["text"]), "path")
    path = sba._norm_target(path) if path else ""
    return "" if path == "." else path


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
            or not all(sba._uses_is_read(s["text"]) for s in steps):
        return UNPROVEN_EXIT

    uses = _workflow._uses_value(sba._uses(steps[at]["text"]) or "")
    where = uses[2:].split("/", 1)[0] if uses.startswith("./") else ""
    if not _DIR.fullmatch(where) or where in (".", ".."):
        return 1
    agents = [i for i, s in enumerate(steps)
              if sba.is_agent(s["text"], root)]
    if not agents or agents[0] >= at:
        return 1  # no agent before the step: step_before_agent.py's case
    if at in agents:
        return UNPROVEN_EXIT
    first, last = agents[0], max(i for i in agents if i < at)

    checkouts = [i for i, s in enumerate(steps) if sba.is_checkout(s["text"])]
    made = [i for i in checkouts
            if i < first and _checkout_dir(steps[i]) == where]
    again = [i for i in checkouts if last < i < at]
    if not made or not again:
        return 1
    redo = steps[again[-1]]
    if _checkout_dir(redo) != where:
        return UNPROVEN_EXIT
    removal = [s for s in steps[last + 1:again[-1]] if _is_removal(s, where)]
    if not removal:
        return 1

    redo_lines = sba._lines(redo["text"])
    if not _only(redo_lines, _CHECKOUT_KEYS):
        return UNPROVEN_EXIT
    before = {s["id"] for s in steps[:first] if s["id"]}
    for name in ("repository", "ref"):
        value = _with(redo_lines, name)
        if not _fixed(value, before):
            return UNPROVEN_EXIT
        for i in made:
            if _with(sba._lines(steps[i]["text"]), name) != value:
                return UNPROVEN_EXIT
    needed = _requires(steps[at])
    if redo["id"] not in needed \
            or not any(s["id"] in needed for s in removal):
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

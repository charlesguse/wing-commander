"""Shared line-oriented workflow reader for the register preconditions
(spec 150). Stdlib only. A precondition exits 0 when its claim holds, 1 when
it does not, and 2 (unevaluable) when it cannot read what it must prove.

The job/step indentation scanner lives in ../wc_alert_location.py alone
(CLAUDE.md "Shared logic has exactly one home"); this module re-exports
job_steps and find_step from it and adds only the `on:` reader.
verify-propose-alert-resolutions.py fails if the scanner reappears here."""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(
    __file__))))
from wc_alert_location import (  # noqa: E402,F401
    _KEY_RE, _blank, _indent, find_step, job_steps)


_QUOTED_STEPS = re.compile(r"^\s*['\"]steps['\"]\s*:")


def has_quoted_steps(lines):
    """True when a line holds a quoted `"steps":` key. job_steps() reads a
    plain `steps:` key only, so beside one it judges the job from a script's
    own `steps:` text: a file with this key proves nothing from job_steps().
    The one home of this check for the preconditions."""
    return any(map(_QUOTED_STEPS.match, lines))


def _key_column(line):
    """Column where a mapping's keys start on `line`: its indentation, or,
    on a `- ` list-item line, the column after the dash and its spaces.
    The one home of this rule for the preconditions (T-MF82);
    verify-propose-alert-resolutions.py fails if another preconditions
    module defines its own."""
    body = line.lstrip()
    col = len(line) - len(body)
    if body.startswith("-"):
        after = body[1:]
        col += 1 + len(after) - len(after.lstrip())
    return col


def key_lines(lines, name):
    """The lines of the step's own `name:` value (its inline value first,
    then the block lines indented past the key column), or []. `lines`
    are the step's lines; only a key at the step's key column counts. The
    one home of this reader for the preconditions (T-MF111)."""
    if not lines:
        return []
    col = _key_column(lines[0])
    if lines[0][col:][:1] in ("", "#"):
        # a dash with only a comment: the keys start on a later line, at
        # that line's indentation, not after the dash's spaces
        for line in lines[1:]:
            if line.strip() and not line.lstrip().startswith("#"):
                col = len(line) - len(line.lstrip())
                break
    # the key may be quoted (`"env":`): YAML reads it as the plain key
    key = re.compile(r"^(['\"]?){0}\1\s*:\s*(.*)$".format(re.escape(name)))
    out = None
    for n, line in enumerate(lines):
        ind = col if n == 0 else len(line) - len(line.lstrip())
        if out is not None:
            if line.strip() and ind <= col:
                break
            out.append(line)
            continue
        text = line[col:] if (n == 0 or ind == col) else None
        m = key.match(text or "")
        if m:
            inline = m.group(2)
            out = [] if re.match(r"^[|>][-+0-9]*\s*$", inline) else [inline]
    return out or []


def split_lines(text):
    """`text` split at the line breaks YAML 1.2 knows, and no others.
    str.splitlines() also splits at a form feed, NEL, U+2028 and the like,
    which would show a scan a line that YAML reads as part of a value."""
    return re.split(r"\r\n?|\n", text)


# The fail-closed line reader for the preconditions. A line that cannot be
# positively read could hold a `uses` or `cache` key, or an off value, in a
# spelling no pattern lists (a flow mapping, an escaped or explicit key, a
# tag, an anchor or alias, a scalar that runs on to later lines). A line is
# read when, after at most one `- ` list marker, it is a key (plain with no
# quote in it, or quoted with no escape) whose value -- or a list item that
# -- is empty, a block scalar header, a one-line quoted scalar, `{}`, a
# one-line flow sequence of scalars, or a plain scalar with no `: ` in it.
# So a bare scalar on a line of its own is not read, nor is any line indented
# past a key or item that already has its value: it continues that value
# (`enable-cache: false` then a deeper `x`, `- x` or `---` is `false x`,
# `false - x` or `false ---`). Nor is a lone or nested `- `, content after a
# `---`, or whitespace that is not a space or tab, which YAML keeps in the
# key or value. A block scalar's content lines are text and are skipped.
_COMMENT = r"(?:\s+#.*)?\s*$"
_SQ = r"'(?:[^']|'')*'"
_DQ = r'"(?:[^"\\]|\\.)*"'
# a plain scalar's first character: no YAML indicator (`-`, `?` or `:`
# only when a non-space follows)
_PLAIN_START = r"(?:[^\s\-?:,\[\]{}#&*!|>'\"%@`]|[-?:](?=\S))"
_READ_KEY = re.compile(
    r"^(?:" + _PLAIN_START + r"[^:#,\[\]{}'\"]*?|'[^'\\]*'|\"[^\"\\]*\")"
    r"\s*:(?:\s+(.*))?$")
# its tail ends on a non-space, so only _ITEM's own `\s*` can take the spaces
# before a comma: were both able to, a sequence that does not match would be
# tried in exponentially many ways
_PLAIN_ITEM = _PLAIN_START + r"(?:\s*(?:[^\s,\[\]{}:#]|:(?=[^\s,\]])))*"
_ITEM = r"\s*(?:{0}|{1}|{2})\s*".format(_SQ, _DQ, _PLAIN_ITEM)
_READ_VALUE = re.compile(
    r"^(?:(?P<block>[|>][-+0-9]*)|" + _SQ + "|" + _DQ + r"|\{\s*\}"
    r"|\[(?:" + _ITEM + r"(?:," + _ITEM + r")*,?)?\s*\]"
    r"|" + _PLAIN_START + r"(?:[^:#]|:(?=\S)|(?<=\S)#)*?)" + _COMMENT)
# GitHub takes one expression for a whole `with:` map, and an expression key
# (`"${{ insert }}": ...`) for more keys: either can set an input that no
# line shows, so a line holding one is not read. `{}` sets nothing.
_HIDES_INPUTS = re.compile(
    r"^(?:['\"]?with['\"]?\s*:\s+(?!#|\{\s*\}" + _COMMENT + r")\S"
    r"|'[^']*\$\{\{|\"[^\"]*\$\{\{)", re.I)
# characters some YAML readers take for a line break and others do not:
# never read, even in a comment or a block scalar
_ODD_BREAK = re.compile("[\x0b\x0c\x1c-\x1f\x85\u2028\u2029]")
_ODD_SPACE = re.compile("[^\\S \t]|\ufeff")


def unread_lines(lines, inputs=True):
    """1-based numbers of the lines that cannot be positively read (see the
    comment above): a caller proves nothing from them. A caller that reads
    no input value passes inputs=False: a line that only could hide an
    input (_HIDES_INPUTS) is then read."""
    # parent: column whose block scalar is open; full: column of the last key
    # or item when it already has its value
    out, parent, full = set(), None, None
    for n, line in enumerate(lines, 1):
        if _ODD_BREAK.search(line):
            out.add(n)
            continue
        # not lstrip(): YAML indents with these two only, so a no-break
        # space before a `#` makes both text, not a comment
        body = line.lstrip(" \t")
        ind = len(line) - len(body)
        if parent is not None:
            if not body or ind > parent:
                continue
            parent = None
        if not body or body.startswith("#"):
            continue
        if full is not None and ind > full:
            out.add(n)
            continue
        full = None
        if line in ("---", "..."):
            continue
        dash = re.match(r"^-\s+", body)
        rest = body[dash.end():] if dash else body
        k = _READ_KEY.match(rest)
        if _ODD_SPACE.search(line) or re.match(r"^-(?:\s|$)", rest) \
                or line.startswith(("---", "...")) or not (k or dash) \
                or inputs and k and _HIDES_INPUTS.match(rest):
            out.add(n)
            continue
        value = (k.group(1) or "") if k else rest
        if not value.strip() or value.lstrip().startswith("#"):
            continue
        # content sits past the key, or past the dash of a list item
        col = ind + dash.end() if k and dash else ind
        v = _READ_VALUE.match(value)
        if not v:
            out.add(n)
        elif v.group("block"):
            parent = col
        else:
            full = col
    return out


def _value(raw):
    return raw.strip().strip("'\"").strip().lower()


def _uses_value(raw):
    """A `uses:` value with its trailing comment and quotes dropped."""
    text = raw.strip()
    # a quoted scalar ends at its closing quote: a ` #` inside is content
    q = re.match(r"^(?:'((?:[^']|'')*)'|\"((?:[^\"\\]|\\.)*)\")(?:\s+#.*)?$",
                 text)
    if q:
        inner = q.group(1) if q.group(1) is not None else q.group(2)
        return inner.strip()
    return re.sub(r"\s+#.*$", "", text).strip().strip("'\"").strip()


# The pipeline's own checkouts of this repository: a composite under one is
# this tree's composite (T-MF72). `.wc-pristine-repo/` is the pristine
# checkout of the default branch that board-loop.yml, lifecycle-review-gate.yml
# and spec-pr-review.yml resolve their composites from.
_PIPELINE_DIRS = (".wing-commander-pipeline/", ".wc-pristine-repo/")
_ACTIONS_DIR = ".github/actions/"
_WORKFLOWS_DIR = ".github/workflows/"


def _strip_pipeline_dir(rel):
    for prefix in _PIPELINE_DIRS:
        if rel.startswith(prefix):
            return rel[len(prefix):]
    return rel


def local_workflow(root, value):
    """The file a local reusable-workflow `uses:`
    (`./.github/workflows/NAME.yml`) names, inside `<root>/.github/workflows/`,
    or None when it is not one."""
    value = _uses_value(value)
    if not value.startswith("./") or "@" in value:
        return None
    rel = _strip_pipeline_dir(value[2:])
    if not rel.startswith(_WORKFLOWS_DIR) or not rel.endswith((".yml", ".yaml")):
        return None
    base = Path(root).resolve()
    target = (base / rel).resolve()
    try:
        target.relative_to(base / _WORKFLOWS_DIR)
    except ValueError:
        return None
    return target


def _local_dir(root, value):
    """The directory a local composite `uses:` names, inside
    `<root>/.github/actions/`, or None when it is not one. The one home of
    local-composite resolution for the preconditions (T-MF108);
    verify-propose-alert-resolutions.py fails if another preconditions
    module defines its own."""
    value = _uses_value(value)
    if not value.startswith("./") or "@" in value:
        return None
    rel = _strip_pipeline_dir(value[2:])
    if not rel.startswith(_ACTIONS_DIR):
        return None
    base = Path(root).resolve()
    target = (base / rel).resolve()
    try:
        target.relative_to(base / _ACTIONS_DIR)
    except ValueError:
        return None
    return target


def _composite_runs(text):
    """The lines of a composite action's `runs:` block, or None when the
    file is not a `using: composite` action with `steps:`."""
    lines = split_lines(text)
    for i, raw in enumerate(lines):
        if not re.match(r"^['\"]?runs['\"]?\s*:\s*(?:#.*)?$", raw):
            continue
        body = []
        for line in lines[i + 1:]:
            if line.strip() and not line.lstrip().startswith("#") \
                    and len(line) - len(line.lstrip()) == 0:
                break
            body.append(line)
        keys = [ln for ln in body
                if ln.strip() and not ln.lstrip().startswith("#")]
        if not keys:
            return None
        base = min(len(ln) - len(ln.lstrip()) for ln in keys)
        using, steps = None, False
        for ln in keys:
            if len(ln) - len(ln.lstrip()) != base:
                continue
            m = re.match(r"^\s*['\"]?using['\"]?\s*:\s*(.*)$", ln)
            if m:
                using = _value(_uses_value(m.group(1)))
            if re.match(r"^\s*['\"]?steps['\"]?\s*:", ln):
                steps = True
        return body if using == "composite" and steps else None
    return None


def composite(root, value):
    """(directory, runs lines) of the local composite `value` names.
    directory is None when `value` is not a local composite under
    .github/actions; runs is None when its action.yml cannot be found,
    read or parsed as a `using: composite` action with steps. Callers fail
    closed on either None."""
    where = _local_dir(root, value)
    if where is None:
        return None, None
    for name in ("action.yml", "action.yaml"):
        path = where / name
        if path.is_file():
            break
    else:
        return where, None
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return where, None
    return where, _composite_runs(text)


_EVENT_KEY_RE = re.compile(
    r"^(\s*)(?:-\s+)?(['\"]?)([A-Za-z0-9_.\-]+)\2\s*:(?:\s|$)")


def triggers(text):
    """Names of the `on:` events (empty when unreadable)."""
    lines = text.splitlines()
    for i, raw in enumerate(lines):
        m = re.match(r"^(?:on|\"on\"|'on')\s*:\s*(.*)$", raw)
        if not m:
            continue
        rest = re.sub(r"\s+#.*$", "", m.group(1)).strip()
        if rest.startswith("["):
            # a flow list may run onto later lines; read to its `]`
            body = rest
            for more in lines[i + 1:]:
                if "]" in body:
                    break
                body += " " + re.sub(r"\s+#.*$", "", more).strip()
            if "]" not in body:
                return []
            body = body[1:body.index("]")]
            return [x.strip().strip("'\"").strip()
                    for x in body.split(",") if x.strip()]
        if rest:
            return [rest]
        out, base = [], None
        for raw2 in lines[i + 1:]:
            if _blank(raw2):
                continue
            ind = _indent(raw2)
            item = re.match(r"^\s*-\s+(.*)$", raw2)
            if ind == 0 and not item:
                break
            base = ind if base is None else base
            if ind == base and item:
                # block sequence item (`- push`), possibly quoted
                name = re.sub(r"\s+#.*$", "", item.group(1)).strip()
                name = name.strip("'\"").strip()
                if name:
                    out.append(name)
            elif ind == base:
                # the key may be quoted (`"push":`): YAML reads the plain key
                km = _EVENT_KEY_RE.match(raw2)
                if km:
                    out.append(km.group(3))
        return out
    return []

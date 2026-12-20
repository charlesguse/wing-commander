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
    key = re.compile(r"^{0}\s*:\s*(.*)$".format(re.escape(name)))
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
            inline = m.group(1)
            out = [] if re.match(r"^[|>][-+0-9]*\s*$", inline) else [inline]
    return out or []


def _value(raw):
    return raw.strip().strip("'\"").strip().lower()


def _uses_value(raw):
    """A `uses:` value with its trailing comment and quotes dropped."""
    return re.sub(r"\s+#.*$", "", raw).strip().strip("'\"").strip()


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
    lines = text.splitlines()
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


def triggers(text):
    """Names of the `on:` events (empty when unreadable)."""
    lines = text.splitlines()
    for i, raw in enumerate(lines):
        m = re.match(r"^(?:on|\"on\"|'on')\s*:\s*(.*)$", raw)
        if not m:
            continue
        rest = re.sub(r"\s+#.*$", "", m.group(1)).strip()
        if rest.startswith("["):
            return [x.strip() for x in rest.strip("[]").split(",") if x.strip()]
        if rest:
            return [rest]
        out, base = [], None
        for raw2 in lines[i + 1:]:
            if _blank(raw2):
                continue
            ind = _indent(raw2)
            if ind == 0:
                break
            base = ind if base is None else base
            if ind == base:
                km = _KEY_RE.match(raw2)
                if km:
                    out.append(km.group(2))
        return out
    return []

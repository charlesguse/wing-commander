#!/usr/bin/env python3
"""Resolve a code-scanning alert to the workflow job and step it sits in, and
match it against a register entry's `location` (spec 150, FR-001, FR-002).

Stdlib only (research R2): the workflow YAML is scanned by indentation, not
parsed with a YAML library. That is enough for the three facts needed: which
top-level `jobs:` key a line falls under, and which `steps:` item in it.

Contract: specs/150-runbook-alert-resolution/contracts/register-location.md.
"""
from __future__ import annotations

import re

_KEY_RE = re.compile(r"^(\s*)(?:-\s+)?([A-Za-z0-9_.\-]+)\s*:(?:\s|$)")
_ITEM_RE = re.compile(r"^(\s*)-\s")
_NAME_RE = re.compile(r"^\s*(?:-\s+)?name\s*:\s*(.*?)\s*$")
_ID_RE = re.compile(r"^\s*(?:-\s+)?id\s*:\s*(.*?)\s*$")


def _indent(line):
    return len(line) - len(line.lstrip(" "))


def _unquote(value):
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    return value


def _blank(line):
    s = line.strip()
    return not s or s.startswith("#")


def resolve(text, line):
    """{file-independent job, step} for 1-based `line` of workflow `text`:
    `{"job": str|None, "step": str|None}`. A step is named by its `name`,
    else its `id`, else None (unresolvable)."""
    lines = text.splitlines()
    if not isinstance(line, int) or line < 1 or line > len(lines):
        return {"job": None, "step": None}
    # locate the top-level `jobs:` block
    jobs_at = None
    for i, raw in enumerate(lines):
        if raw.startswith("jobs:"):
            jobs_at = i
            break
    if jobs_at is None or line - 1 <= jobs_at:
        return {"job": None, "step": None}
    job = None
    job_indent = None
    job_start = None
    for i in range(jobs_at + 1, line):
        raw = lines[i]
        if _blank(raw):
            continue
        ind = _indent(raw)
        if ind == 0:
            return {"job": None, "step": None}  # left the jobs block
        if job_indent is None:
            job_indent = ind
        if ind == job_indent:
            m = _KEY_RE.match(raw)
            if m:
                job = m.group(2)
                job_start = i
    if job is None:
        return {"job": None, "step": None}
    # steps inside that job
    steps_at = steps_indent = None
    end = len(lines)
    for i in range(job_start + 1, len(lines)):
        raw = lines[i]
        if _blank(raw):
            continue
        ind = _indent(raw)
        if ind <= job_indent:
            end = i
            break
        m = _KEY_RE.match(raw)
        if m and m.group(2) == "steps" and not raw.lstrip().startswith("-") \
                and (steps_indent is None or ind <= steps_indent):
            steps_at, steps_indent = i, ind
    if steps_at is None or steps_at >= line - 1 or steps_at >= end:
        return {"job": job, "step": None}
    # step items: list items at the first indentation seen after `steps:`
    item_indent = None
    starts = []
    for i in range(steps_at + 1, min(end, len(lines))):
        raw = lines[i]
        if _blank(raw):
            continue
        ind = _indent(raw)
        if ind <= steps_indent and not (ind == steps_indent
                                        and raw.lstrip().startswith("-")):
            break
        m = _ITEM_RE.match(raw)
        if m:
            if item_indent is None:
                item_indent = ind
            if ind == item_indent:
                starts.append(i)
    current = None
    for s in starts:
        if s <= line - 1:
            current = s
    if current is None:
        return {"job": job, "step": None}
    nxt = [s for s in starts if s > current]
    stop = nxt[0] if nxt else min(end, len(lines))
    name = ident = None
    for i in range(current, stop):
        if _indent(lines[i]) not in (item_indent, item_indent + 2):
            continue
        m = _NAME_RE.match(lines[i])
        if m and name is None:
            name = _unquote(m.group(1)) or None
        m = _ID_RE.match(lines[i])
        if m and ident is None:
            ident = _unquote(m.group(1)) or None
    return {"job": job, "step": name or ident}


def resolve_alert(path, line, read_file):
    """The resolved location of an alert instance: `{file, job, step}`.
    `read_file(path)` returns the file's text at the instance's commit, or
    None when it is gone (then job and step are None: file-level fallback,
    FR-002)."""
    out = {"file": path, "job": None, "step": None}
    if not isinstance(path, str) or not path:
        out["file"] = None
        return out
    try:
        text = read_file(path)
    except (OSError, ValueError):
        text = None
    if not isinstance(text, str):
        return out
    out.update(resolve(text, line))
    return out


def match(entry_location, resolved):
    """True when `resolved` is inside `entry_location`. No location matches
    every alert of the rule (spec 138 behaviour). A resolved null never
    matches a set value."""
    if entry_location is None:
        return True
    if not isinstance(resolved, dict):
        return False
    if entry_location.get("file") != resolved.get("file"):
        return False
    for key in ("job", "step"):
        want = entry_location.get(key)
        if want is not None and want != resolved.get(key):
            return False
    return True


def overlaps(a, b):
    """True when two entry locations overlap: either is absent, or one is a
    prefix of the other in file -> job -> step order (or they are equal)."""
    if a is None or b is None:
        return True
    if a.get("file") != b.get("file"):
        return False
    for key in ("job", "step"):
        x, y = a.get(key), b.get(key)
        if x is None or y is None:
            return True  # one stops here: it contains the other
        if x != y:
            return False
    return True

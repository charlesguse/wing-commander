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
# A dash alone on its line starts an item too: missed, that step's lines would
# count as the step above, and its alerts would match that step's entry.
_ITEM_RE = re.compile(r"^(\s*)-(?:\s|$)")
# The value keeps its trailing spaces for `_unquote` to strip: `(.*?)\s*$`
# takes quadratic time on a long run of spaces inside it, and the dismissal
# reads files whose text a pull request's author chose.
_NAME_RE = re.compile(r"^\s*(?:-\s+)?name\s*:\s*(.*)$")
_ID_RE = re.compile(r"^\s*(?:-\s+)?id\s*:\s*(.*)$")


def _indent(line):
    return len(line) - len(line.lstrip(" "))


_DQ_ESCAPES = {'"': '"', "\\": "\\", "/": "/", "n": "\n", "t": "\t",
               "r": "\r", "0": "\0", " ": " "}


def _unquote(value):
    """The YAML scalar `value` (a mapping value on one line): a quoted
    scalar is read up to its closing quote with its escapes resolved
    (`\\"` in double quotes, `''` in single quotes), and a plain scalar
    stops at a ` #` comment. Whatever follows a closing quote is ignored."""
    value = value.strip()
    if value[:1] == "'":
        out, i = [], 1
        while i < len(value):
            if value[i] == "'":
                if value[i + 1:i + 2] == "'":
                    out.append("'")
                    i += 2
                    continue
                return "".join(out)
            out.append(value[i])
            i += 1
        return value  # unterminated: taken as written
    if value[:1] == '"':
        out, i = [], 1
        while i < len(value):
            ch = value[i]
            if ch == "\\" and i + 1 < len(value):
                out.append(_DQ_ESCAPES.get(value[i + 1], "\\" + value[i + 1]))
                i += 2
                continue
            if ch == '"':
                return "".join(out)
            out.append(ch)
            i += 1
        return value
    if value.startswith("#"):
        return ""  # `name: # note` has no value
    m = re.search(r"\s#", value)
    return (value[:m.start()] if m else value).rstrip()


def _blank(line):
    s = line.strip()
    return not s or s.startswith("#")


# The workflow indentation scanner has exactly one home: this module. The
# register preconditions (preconditions/_workflow.py) import job_steps and
# find_step from here; verify-propose-alert-resolutions.py fails if the
# scanner is re-implemented there.


def _jobs_at(lines):
    """Index of the top-level `jobs:` line, or None."""
    for i, raw in enumerate(lines):
        if raw.startswith("jobs:"):
            return i
    return None


def _job_body(lines, job_start, job_indent):
    """(steps_at, steps_indent, end) for the job whose key is at
    `job_start`: its shallowest `steps:` key (None when absent) and the
    index of the first line after the job."""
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
    return steps_at, steps_indent, end


def _calls_workflow(lines, job_start, end):
    """True when the job mapping has its own `uses:` key (a reusable
    workflow call): it has no steps, so a `steps` key found deeper (a matrix
    axis, say) is not its step list."""
    job_keys = None
    for i in range(job_start + 1, end):
        if _blank(lines[i]):
            continue
        ind = _indent(lines[i])
        job_keys = ind if job_keys is None else job_keys
        m = _KEY_RE.match(lines[i])
        if ind == job_keys and m and m.group(2) == "uses":
            return True
    return False


def _step_starts(lines, steps_at, steps_indent, end):
    """(item_indent, starts, steps_end): the list items at the first
    indentation seen after `steps:`, and the index where the list ends."""
    item_indent = None
    starts = []
    steps_end = end
    for i in range(steps_at + 1, end):
        raw = lines[i]
        if _blank(raw):
            continue
        ind = _indent(raw)
        if ind <= steps_indent and not (ind == steps_indent
                                        and raw.lstrip().startswith("-")):
            steps_end = i
            break
        if _ITEM_RE.match(raw):
            if item_indent is None:
                item_indent = ind
            if ind == item_indent:
                starts.append(i)
    return item_indent, starts, steps_end


def _step_key_column(lines, start, stop):
    """The column the step mapping's keys sit at (T-MF80): on the `- ` item
    line, the column of the first key after the dash and its spaces; when
    nothing follows the dash, the indentation of the next real line."""
    first = lines[start]
    m = _ITEM_RE.match(first)
    col = len(m.group(0)) if m else _indent(first)
    rest = first[col:]
    if rest.strip() and not rest.lstrip().startswith("#"):
        return col + len(rest) - len(rest.lstrip())
    for i in range(start + 1, stop):
        if not _blank(lines[i]):
            return _indent(lines[i])
    return None


def _step_ident(lines, start, stop):
    """(name, id) of the step item spanning lines[start:stop]: only `name:`
    and `id:` at the step mapping's own key column count, so a key nested
    deeper (inside `with:`, say) is never taken for the step's."""
    name = ident = None
    col = _step_key_column(lines, start, stop)
    if col is None:
        return name, ident
    for i in range(start, stop):
        text = lines[i][col:] if i == start else lines[i]
        # a later line counts only as a plain key at the column, never as
        # an item of a list written at that column
        if i != start and (_indent(lines[i]) != col
                           or lines[i].lstrip().startswith("-")):
            continue
        m = _NAME_RE.match(text)
        if m and name is None:
            name = _unquote(m.group(1)) or None
        m = _ID_RE.match(text)
        if m and ident is None:
            ident = _unquote(m.group(1)) or None
    return name, ident


def job_steps(text, job):
    """[{"name","id","text"}] for the steps of `job`, in order, or None when
    the job or its `steps:` cannot be found."""
    lines = text.splitlines()
    jobs_at = _jobs_at(lines)
    if jobs_at is None:
        return None
    job_indent = job_start = None
    for i in range(jobs_at + 1, len(lines)):
        raw = lines[i]
        if _blank(raw):
            continue
        ind = _indent(raw)
        if ind == 0:
            break
        job_indent = ind if job_indent is None else job_indent
        m = _KEY_RE.match(raw)
        if ind == job_indent and m and m.group(2) == job:
            job_start = i
            break
    if job_start is None:
        return None
    steps_at, steps_indent, end = _job_body(lines, job_start, job_indent)
    if steps_at is None or _calls_workflow(lines, job_start, end):
        return None
    item_indent, starts, steps_end = _step_starts(lines, steps_at,
                                                  steps_indent, end)
    out = []
    for n, s in enumerate(starts):
        stop = starts[n + 1] if n + 1 < len(starts) else steps_end
        name, ident = _step_ident(lines, s, stop)
        out.append({"name": name, "id": ident,
                    "text": "\n".join(lines[s:stop])})
    return out


def find_step(steps, ident):
    """Index of the one step whose name or id is `ident`, or None when no
    step matches or more than one does (T-MF34): an ambiguous name proves
    nothing about which step a precondition reads, so its CLI exits 2."""
    hits = [i for i, s in enumerate(steps) if ident in (s["name"], s["id"])]
    return hits[0] if len(hits) == 1 else None


def resolve(text, line):
    """{file-independent job, step} for 1-based `line` of workflow `text`:
    `{"job": str|None, "step": str|None}`. A step is named by its `name`,
    else its `id`, else None (unresolvable)."""
    lines = text.splitlines()
    if not isinstance(line, int) or line < 1 or line > len(lines):
        return {"job": None, "step": None}
    jobs_at = _jobs_at(lines)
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
    steps_at, steps_indent, end = _job_body(lines, job_start, job_indent)
    if steps_at is None or steps_at >= line - 1 or steps_at >= end:
        return {"job": job, "step": None}
    item_indent, starts, steps_end = _step_starts(lines, steps_at,
                                                  steps_indent, end)
    # T-MF141: a job-level key written after the step list (`outputs:`,
    # `env:`) belongs to the job, not to its last step.
    if line - 1 >= steps_end:
        return {"job": job, "step": None}
    current = None
    for s in starts:
        if s <= line - 1:
            current = s
    if current is None:
        return {"job": job, "step": None}
    nxt = [s for s in starts if s > current]
    stop = nxt[0] if nxt else steps_end
    name, ident = _step_ident(lines, current, stop)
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

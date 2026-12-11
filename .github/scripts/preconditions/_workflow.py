"""Shared line-oriented workflow reader for the register preconditions
(spec 150). Stdlib only. A precondition exits 0 when its claim holds, 1 when
it does not, and 2 (unevaluable) when it cannot read what it must prove."""
from __future__ import annotations

import re

_KEY = re.compile(r"^(\s*)([A-Za-z0-9_.\-]+)\s*:(?:\s|$)")
_ITEM = re.compile(r"^(\s*)-\s")


def _ind(line):
    return len(line) - len(line.lstrip(" "))


def _blank(line):
    s = line.strip()
    return not s or s.startswith("#")


def _unquote(v):
    v = v.strip()
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
        return v[1:-1]
    return v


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
            ind = _ind(raw2)
            if ind == 0:
                break
            base = ind if base is None else base
            if ind == base:
                km = _KEY.match(raw2)
                if km:
                    out.append(km.group(2))
        return out
    return []


def job_steps(text, job):
    """[{"name","id","text"}] for the steps of `job`, in order, or None when
    the job or its `steps:` cannot be found."""
    lines = text.splitlines()
    jobs_at = next((i for i, r in enumerate(lines) if r.startswith("jobs:")),
                   None)
    if jobs_at is None:
        return None
    job_ind = job_at = None
    for i in range(jobs_at + 1, len(lines)):
        raw = lines[i]
        if _blank(raw):
            continue
        ind = _ind(raw)
        if ind == 0:
            break
        job_ind = ind if job_ind is None else job_ind
        m = _KEY.match(raw)
        if ind == job_ind and m and m.group(2) == job:
            job_at = i
            break
    if job_at is None:
        return None
    end = len(lines)
    steps_at = None
    for i in range(job_at + 1, len(lines)):
        raw = lines[i]
        if _blank(raw):
            continue
        if _ind(raw) <= job_ind:
            end = i
            break
        m = _KEY.match(raw)
        if (m and m.group(2) == "steps" and steps_at is None
                and not raw.lstrip().startswith("-")):
            steps_at = i
    if steps_at is None:
        return None
    steps_ind = _ind(lines[steps_at])
    item_ind, chunks = None, []
    for i in range(steps_at + 1, end):
        raw = lines[i]
        if _blank(raw):
            if chunks:
                chunks[-1].append(raw)
            continue
        ind = _ind(raw)
        if ind < steps_ind or (ind == steps_ind
                               and not raw.lstrip().startswith("-")):
            break
        if _ITEM.match(raw) and (item_ind is None or ind == item_ind):
            item_ind = ind
            chunks.append([raw])
        elif chunks:
            chunks[-1].append(raw)
    out = []
    for chunk in chunks:
        name = ident = None
        for raw in chunk:
            if _ind(raw) not in (item_ind, item_ind + 2):
                continue
            body = re.sub(r"^\s*-\s+", "", raw)
            m = re.match(r"^name\s*:\s*(.*?)\s*$", body)
            if m and name is None:
                name = _unquote(m.group(1)) or None
            m = re.match(r"^id\s*:\s*(.*?)\s*$", body)
            if m and ident is None:
                ident = _unquote(m.group(1)) or None
        out.append({"name": name, "id": ident, "text": "\n".join(chunk)})
    return out


def find_step(steps, ident):
    """Index of the step whose name or id is `ident`, or None."""
    for i, s in enumerate(steps):
        if ident in (s["name"], s["id"]):
            return i
    return None

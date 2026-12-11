#!/usr/bin/env python3
"""The agent's proposal: its shape, the refusals, and the PR text (spec 150,
FR-008, FR-011, FR-013; data-model.md "Proposal"; research R12). Stdlib only.
The proposal is read as data and never executed or interpreted as an
instruction. No function here lets an alert number into any text.
"""
from __future__ import annotations

import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from wc_decided_alert_register import REGISTER_PATH  # noqa: E402

PRECONDITION_DIR = ".github/scripts/preconditions/"
FIXTURE_DIR = ".github/scripts/fixtures/alert-location/"
FORBIDDEN = ("CLAUDE.md", ".claude/", ".specify/memory/")
WORKFLOWS = ".github/workflows/"
KINDS = ("remediation", "register_entry", "needs_owner")
KEYS = {"class_key", "kind", "summary", "patch", "entry_id"}
SUMMARY_MAX = 200
# Any `#123`, `alerts/123`, or `alert 123` shape (conservative: a bare PR
# number is refused too, since no proposal text needs one).
_NUMBER_RES = (re.compile(r"#\d+"), re.compile(r"alerts?\s*/\s*\d+", re.I),
               re.compile(r"\balerts?[ \t]+(?:(?:no\.?|number|id)[ \t]*)?\d{1,9}\b",
                          re.I))
_DIFF_PATH = re.compile(r'^(?:---|\+\+\+) ("[^"]*"|\S+)')
_GIT_HEADER = re.compile(r'^diff --git ("[^"]*"|\S+) ("[^"]*"|\S+)\s*$')
_MOVE_HEADER = re.compile(r'^(?:rename|copy) (?:from|to) (.+?)\s*$')
_HUNK = re.compile(r'^@@ -\d+(?:,(\d+))? \+\d+(?:,(\d+))? @@')


class AlertNumberError(ValueError):
    pass


def has_alert_number(text):
    return any(r.search(text or "") for r in _NUMBER_RES)


def assert_no_alert_numbers(text):
    """Raise AlertNumberError when `text` carries an alert-number shape;
    every script calls this before writing summary, handoff or PR text."""
    if has_alert_number(text):
        raise AlertNumberError("text carries an alert-number-shaped string")
    return text


class HandoffError(ValueError):
    pass


def read_handoff(path, top_keys):
    """A handoff file read as data: JSON object with exactly `top_keys`, and
    no alert-number-shaped string anywhere. Raises HandoffError."""
    import json
    try:
        with open(path, encoding="utf-8") as fh:
            raw = fh.read()
        data = json.loads(raw)
    except (OSError, ValueError) as exc:
        raise HandoffError("handoff unreadable: {0}".format(exc))
    if not isinstance(data, dict) or set(data) != set(top_keys):
        raise HandoffError("handoff has unexpected keys")
    if has_alert_number(raw):
        raise HandoffError("handoff carries an alert-number-shaped string")
    return data


def write_handoff(path, data):
    """Write a handoff after refusing alert-number-shaped text in it."""
    import json
    text = json.dumps(data, indent=2, sort_keys=True) + "\n"
    assert_no_alert_numbers(text)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def patch_paths(patch):
    """Sorted set of the repository paths a unified diff touches. Hunk body
    lines are counted off by each `@@` header, as git reads them, so a
    removed `-- note` or added `++ x` line is never taken for a file
    header."""
    paths = set()
    old = new = 0  # body lines still owed by the current hunk
    for line in patch.splitlines():
        if old > 0 or new > 0:
            tag = line[:1]
            if tag in (" ", ""):
                old, new = old - 1, new - 1
                continue
            if tag == "-":
                old -= 1
                continue
            if tag == "+":
                new -= 1
                continue
            if tag == "\\":
                continue
            old = new = 0  # anything else ends the hunk
        m = _HUNK.match(line)
        if m:
            old = int(m.group(1)) if m.group(1) is not None else 1
            new = int(m.group(2)) if m.group(2) is not None else 1
            continue
        if line.startswith("\\"):
            continue
        m = _GIT_HEADER.match(line)
        if m:
            paths.update(_norm(m.group(1)) + _norm(m.group(2)))
            continue
        m = _MOVE_HEADER.match(line) or _DIFF_PATH.match(line)
        if m:
            paths.update(_norm(m.group(1)))
    paths.discard("/dev/null")
    paths.discard("")
    return sorted(paths)


def _norm(raw):
    """[path] with quotes and the a/ b/ prefix stripped; a quoted or escaped
    name is also returned in its raw form so no spelling hides a path."""
    raw = raw.strip()
    quoted = raw.startswith('"')
    p = raw.strip('"')
    if p == "/dev/null":
        return [p]
    out = [p[2:] if p[:2] in ("a/", "b/") else p]
    if quoted or "\\" in p:
        out.append(out[0].replace("\\", ""))
    return out


def _unnormal(path):
    """True when `path` is not a plain repository-relative path: absolute,
    or carrying an empty, `.` or `..` component. The prefix checks below
    compare raw strings, so `preconditions/../../../CLAUDE.md` must be
    refused here rather than left to git."""
    return path.startswith("/") or any(
        seg in ("", ".", "..") for seg in path.split("/"))


def _forbidden(path):
    return any(path == f or path.startswith(f) for f in FORBIDDEN)


def check(obj, selected, locations):
    """Judge one proposal. `selected` is the set of selected class keys;
    `locations` maps class_key -> {file, job, step}. Returns
    `{"ok": True, "kind": k}` or `{"ok": False, "settle": reason, "detail":
    fixed text}` where `settle` is one of alert_class.REASONS (the class is
    settled at once) -- or None for unusable output (a failure, FR-012b)."""
    if not isinstance(obj, dict):
        return _no("malformed output", None)
    if not set(obj) <= KEYS or not {"class_key", "kind", "summary"} <= set(obj):
        return _no("unknown or missing keys", "shape")
    if obj["kind"] not in KINDS:
        return _no("kind outside the allowed three", "shape")
    key = obj["class_key"]
    if not isinstance(key, str) or key not in selected:
        return _no("class not selected", "shape")
    summ = obj["summary"]
    if not isinstance(summ, str) or len(summ) > SUMMARY_MAX:
        return _no("summary missing or too long", "shape")
    if has_alert_number(summ) or any(
            isinstance(obj.get(k), str) and has_alert_number(obj[k])
            for k in ("patch", "entry_id")):
        return _no("alert number in text", "shape")
    kind = obj["kind"]
    if kind == "needs_owner":
        if "patch" in obj or "entry_id" in obj:
            return _no("needs_owner carries a patch", "shape")
        return {"ok": True, "kind": kind}
    patch = obj.get("patch")
    if not isinstance(patch, str) or not patch.strip():
        return _no("patch missing", "shape")
    if kind == "register_entry" and not isinstance(obj.get("entry_id"), str):
        return _no("entry_id missing", "shape")
    if kind == "remediation" and "entry_id" in obj:
        return _no("entry_id on a remediation", "shape")
    paths = patch_paths(patch)
    if not paths:
        return _no("patch touches no file", "shape")
    if any(_unnormal(p) for p in paths):
        return _no("patch path is not a plain repository path", "shape")
    if any(_forbidden(p) for p in paths):
        return _no("patch touches a rules file", "shape")
    loc = locations.get(key) or {}
    if kind == "remediation":
        if any(p.startswith(WORKFLOWS) for p in paths):
            return _no("workflow-file remediation held for the owner",
                       "workflow-held")
        if any(p != loc.get("file") for p in paths):
            return _no("patch outside the class location", "shape")
    else:
        if any(not (p == REGISTER_PATH or p.startswith(PRECONDITION_DIR)
                    or p.startswith(FIXTURE_DIR)) for p in paths):
            return _no("patch outside register, precondition and fixtures",
                       "shape")
    return {"ok": True, "kind": kind}


def _no(detail, settle):
    return {"ok": False, "settle": settle, "detail": detail}


def marker(class_key, fp):
    return "<!-- alert-class: {0} fingerprint: {1} -->".format(class_key, fp)


def title(rule_id, file_):
    return assert_no_alert_numbers(
        "Alert proposal: {0} in {1}".format(rule_id, file_))


def body(cls, proposal):
    """PR body: marker, summary, rule and location. Raises AlertNumberError
    when any part would carry an alert number."""
    loc = cls["location"]
    lines = [proposal["summary"], "",
             "- rule: `{0}`".format(cls["rule_id"]),
             "- file: `{0}`".format(loc.get("file")),
             "- job: `{0}`".format(loc.get("job") or "(none)"),
             "- step: `{0}`".format(loc.get("step") or "(none)"),
             "- kind: {0}".format(proposal["kind"]), "",
             "Draft proposal: a human decides. Nothing is merged or dismissed "
             "by the agent."]
    text = assert_no_alert_numbers("\n".join(lines) + "\n")
    # The marker is checked apart: its hex key is not an alert number.
    return marker(cls["class_key"], cls["fingerprint"]) + "\n\n" + text

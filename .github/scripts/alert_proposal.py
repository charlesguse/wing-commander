#!/usr/bin/env python3
"""The agent's proposal: its shape, the refusals, and the PR text (spec 150,
FR-008, FR-011, FR-013; data-model.md "Proposal"; research R12). Stdlib only.
The proposal is read as data and never executed or interpreted as an
instruction. No function here lets an alert number into any text.
"""
from __future__ import annotations

import os
import posixpath
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from wc_decided_alert_register import REGISTER_PATH  # noqa: E402

PRECONDITION_DIR = ".github/scripts/preconditions/"
FIXTURE_DIR = ".github/scripts/fixtures/alert-location/"
FORBIDDEN = ("CLAUDE.md", ".claude/", ".specify/memory/")
WORKFLOWS = ".github/workflows/"
KINDS = ("remediation", "register_entry", "needs_owner")
KIND_REFUSAL = "kind outside the allowed three"
KEYS = {"class_key", "kind", "summary", "patch", "entry_id"}
SUMMARY_MAX = 200
# Any `#123`, `alerts/123`, or `alert 123` shape (conservative: a bare PR
# number is refused too, since no proposal text needs one).
_NUMBER_RES = (re.compile(r"#\d+"), re.compile(r"alerts?\s*/\s*\d+", re.I),
               re.compile(r"\balerts?[ \t]+(?:(?:no\.?|number|id)[ \t]*)?\d{1,9}\b",
                          re.I))
_QUOTED = r'"(?:[^"\\]|\\.)*"'
# A `---`/`+++` name as git writes it (T-MF110): C-quoted, or else the rest
# of the line up to a trailing tab (a timestamp, or git's terminator after a
# name with a space) or the end of the line -- never cut at a space.
_DIFF_PATH = re.compile(r'^(?:---|\+\+\+) ({0}(?=\t|\s*$)|[^\t]*)'.format(
    _QUOTED))
_GIT_HEADER = "diff --git "
_QUOTED_FIRST = re.compile(r'^({0}) (.*)$'.format(_QUOTED))
_QUOTED_LAST = re.compile(r'^(.*) ({0})$'.format(_QUOTED))
_MOVE_HEADER = re.compile(r'^(?:rename|copy) (?:from|to) (.+?)\s*$')
_HUNK = re.compile(r'^@@ -\d+(?:,(\d+))? \+\d+(?:,(\d+))? @@')


class AlertNumberError(ValueError):
    pass


# Characters str.splitlines() breaks a line at that git does not (T-MF116):
# a patch line holding one stays one line, and the alert-number scan reads
# each as a space so a number split across one is still caught (T-MF117).
LINE_SEPARATORS = "\x0b\x0c\x1c\x1d\x1e\x85  "
_AS_SPACE = {ord(c): " " for c in LINE_SEPARATORS + "\r"}


def patch_lines(patch):
    """A patch's lines split as git splits them: on `\\n` only (T-MF116),
    with a trailing `\\r` of a CRLF line dropped and no empty last line
    after a final newline."""
    lines = patch.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return [ln[:-1] if ln.endswith("\r") else ln for ln in lines]


def has_alert_number(text):
    text = text or ""
    spaced = text.translate(_AS_SPACE)
    return any(r.search(t) for r in _NUMBER_RES for t in (text, spaced))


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


def _walk(patch):
    """Yield ("path", p) for each header path and ("add", text) for each
    added hunk line. Hunk body lines are counted off by each `@@` header,
    as git reads them, so a removed `-- note` or added `++ x` line is never
    taken for a file header."""
    old = new = 0  # body lines still owed by the current hunk
    for line in patch_lines(patch):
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
                yield "add", line[1:]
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
        if line.startswith(_GIT_HEADER):
            for name in _git_names(line[len(_GIT_HEADER):]):
                for p in _norm(name):
                    yield "path", p
            continue
        m = _MOVE_HEADER.match(line)
        if m:  # rename/copy names carry no prefix: git takes them whole
            for p in _norm(m.group(1), strip=False):
                yield "path", p
            continue
        m = _DIFF_PATH.match(line)
        if m:
            for p in _norm(m.group(1)):
                yield "path", p


def _strip1(name):
    return name.split("/", 1)[1] if "/" in name else name


def _git_names(rest):
    """The two names on a `diff --git` line, split as git splits them
    (T-MF110). A quoted name ends at its closing quote. Two unquoted names
    may hold spaces, so, like git, the split taken is the one whose two
    halves name the same path once the first component is dropped. When no
    split (or more than one) does, every half of every split is returned,
    so an ambiguous header is checked as all its readings (fail closed)."""
    rest = rest.rstrip()
    for rx in (_QUOTED_FIRST, _QUOTED_LAST):
        m = rx.match(rest)
        if m:
            return [m.group(1), m.group(2)]
    splits = [(rest[:i], rest[i + 1:]) for i, c in enumerate(rest)
              if c == " "]
    if not splits:
        return [rest]
    same = [s for s in splits if _strip1(s[0]) == _strip1(s[1])]
    chosen = same if len(same) == 1 else splits
    return [name for pair in chosen for name in pair]


def patch_paths(patch):
    """Sorted set of the repository paths a unified diff touches."""
    paths = {v for k, v in _walk(patch) if k == "path"}
    paths.discard("/dev/null")
    paths.discard("")
    return sorted(paths)


def added_lines(patch):
    """The text of every added (`+`) hunk line, in order."""
    return [v for k, v in _walk(patch) if k == "add"]


_C_ESCAPES = {"a": "\a", "b": "\b", "t": "\t", "n": "\n", "v": "\v",
              "f": "\f", "r": "\r", '"': '"', "\\": "\\"}


def _c_unquote(inner):
    """A git C-quoted name (without its quotes) decoded as git does:
    `\\NNN` octal bytes (UTF-8) and the `\\n \\t \\\\ \\"` family."""
    out = bytearray()
    i = 0
    while i < len(inner):
        c = inner[i]
        if c == "\\" and i + 1 < len(inner):
            octal = re.match(r"[0-7]{3}", inner[i + 1:i + 4])
            if octal:
                out.append(int(octal.group(0), 8) & 0xFF)
                i += 4
                continue
            out += _C_ESCAPES.get(inner[i + 1], inner[i + 1]).encode("utf-8")
            i += 2
            continue
        out += c.encode("utf-8")
        i += 1
    return out.decode("utf-8", "replace")


def _norm(raw, strip=True):
    """[path] with quotes stripped and, by git's `-p1` rule (T-MF53),
    exactly the first path component dropped, whatever it is (`a/`, `b/`,
    `.github/`, or the empty one before a leading `/`), so the path checked
    is the path `git apply` writes. A quoted name is decoded as git decodes
    it (T-MF27), and is also returned as spelled and with its backslashes
    dropped, so no spelling hides a path. `/dev/null` is left as is, and
    with `strip` false (a rename/copy line) nothing is dropped."""
    raw = raw.strip()
    quoted = len(raw) >= 2 and raw.startswith('"') and raw.endswith('"')
    inner = raw[1:-1] if quoted else raw.strip('"')
    if inner == "/dev/null":
        return [inner]
    forms = [inner]
    if quoted:
        forms.append(_c_unquote(inner))
    if "\\" in inner:
        forms.append(inner.replace("\\", ""))
    out = []
    for p in forms:
        if strip and "/" in p:
            p = p.split("/", 1)[1]
        if p not in out:
            out.append(p)
    return out


def _unnormal(path):
    """True when `path` is not a plain repository-relative path: absolute,
    or carrying an empty, `.` or `..` component. The prefix checks below
    compare raw strings, so `preconditions/../../../CLAUDE.md` must be
    refused here rather than left to git."""
    return path.startswith("/") or any(
        seg in ("", ".", "..") for seg in path.split("/"))


def _forbidden(path):
    """True when `path` names a rules file or directory (T-MF132): the path
    is normalised first (`./x`, `a/../x`, doubled slashes), compared
    case-insensitively, and a bare directory (`.claude`) matches as well as
    anything under it. A CLAUDE.md in any directory is a rules file too."""
    norm = posixpath.normpath("/" + path.replace("\\", "/")).lstrip("/")
    norm = norm.lower()
    if posixpath.basename(norm) == "claude.md":
        return True
    for f in FORBIDDEN:
        f = f.lower().rstrip("/")
        if norm == f or norm.startswith(f + "/"):
            return True
    return False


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
        return _no(KIND_REFUSAL, "shape")
    key = obj["class_key"]
    if not isinstance(key, str) or key not in selected:
        return _no("class not selected", "shape")
    summ = obj["summary"]
    if not isinstance(summ, str) or len(summ) > SUMMARY_MAX:
        return _no("summary missing or too long", "shape")
    # Only text the proposal adds is scanned (T-MF24): a patch's context
    # and removed lines are the repository as it already is. The paths it
    # names are scanned too, since a new file's name lands in the tree.
    patch = obj.get("patch")
    added = (added_lines(patch) + patch_paths(patch)
             if isinstance(patch, str) else [])
    # A number in the proposal's prose fields settles the class (shape). One
    # in the patch is refused too, since the patch lands in the PR, but as
    # a retryable failure (T-MF43): `#123` can be a colour, a key or a code
    # value the agent may spell otherwise next run, so it must not settle
    # the class for good.
    if has_alert_number(summ) or (isinstance(obj.get("entry_id"), str)
                                  and has_alert_number(obj["entry_id"])):
        return _no("alert number in text", "shape")
    if any(has_alert_number(t) for t in added):
        return _no("alert-number-shaped string in the patch", None)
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
    """A class with no file (null location) omits the ` in ...` part
    (T-MF55), never rendering `None`."""
    text = "Alert proposal: {0}".format(rule_id)
    if file_:
        text += " in {0}".format(file_)
    return assert_no_alert_numbers(text)


def inert_summary(summary):
    """The agent-written summary as a fenced code block it cannot close
    (T-MF65): the fence is one backtick longer than any backtick run in the
    summary, so no mention, link, HTML or markdown in it renders live."""
    text = str(summary)
    runs = re.findall(r"`+", text)
    fence = "`" * max(3, 1 + max((len(r) for r in runs), default=0))
    return "{0}text\n{1}\n{0}".format(fence, text)


def body(cls, proposal):
    """PR body: marker, summary, rule and location. Raises AlertNumberError
    when any part would carry an alert number."""
    loc = cls["location"]
    lines = [inert_summary(proposal["summary"]), "",
             "- rule: `{0}`".format(cls["rule_id"]),
             "- file: `{0}`".format(loc.get("file") or "(none)"),
             "- job: `{0}`".format(loc.get("job") or "(none)"),
             "- step: `{0}`".format(loc.get("step") or "(none)"),
             "- kind: {0}".format(proposal["kind"]), "",
             "Draft proposal: a human decides. Nothing is merged or dismissed "
             "by the agent."]
    text = assert_no_alert_numbers("\n".join(lines) + "\n")
    # The marker is checked apart: its hex key is not an alert number.
    return marker(cls["class_key"], cls["fingerprint"]) + "\n\n" + text

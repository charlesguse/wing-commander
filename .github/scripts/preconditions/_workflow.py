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

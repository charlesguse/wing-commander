#!/usr/bin/env python3
"""One JSON value a line, as `gh api --paginate --jq '.[]'` prints it: the
one home for reading that shape in Python.

Split on the newline and on nothing else. str.splitlines() also breaks at
U+2028, U+2029 and U+0085, which JSON allows raw inside a string and `gh`
leaves raw, so one changed file, comment or title that holds one is cut in
two and the read fails (the merge evidence audit, 2026-12-01 to 2026-12-28).
Gate 18 fails a reader that goes back to splitlines()."""
import json


def parse(text):
    """The values of `text`, in order. Blank lines hold none; a line that is
    not JSON raises ValueError, as json.loads does."""
    return [json.loads(row) for row in (text or "").split("\n") if row.strip()]

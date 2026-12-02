#!/usr/bin/env python3
"""The one reader of a constitution principle's own section (#889).

WHY THIS EXISTS
---------------
Two scripts read a principle's text out of .specify/memory/constitution.md:
board_backlog_lines.selection_gate() (Principle X must authorise backlog
lines) and verify-constitution-merge-class-parity.py (Principles V and X
must name every merge class). Each once carried its own heading regex, and
each had the same bug: a principle ended only at the next `### <numeral>.`
heading, so Principle X -- the last `### ` principle -- ran on through
`## Operational Constraints`, `## Development Workflow` and `## Governance`.
A phrase anywhere below X then satisfied a claim about what X says, with
nothing failing. #1380 fixed the first copy; the second was found by that
fix's review.

A principle's section starts at its `### <numeral>.` heading and ends at
the next heading of level 1 to 3 (`# `, `## ` or `### `), or at the end of
the text. verify-constitution-merge-class-parity.py's single-home check
fails when a hand-written principle-heading regex appears anywhere else
under .github/.
"""
import re

# Where the constitution lives in this repository; every script that reads
# or guards it by path takes it from here.
CONSTITUTION_PATH = ".specify/memory/constitution.md"


def principle_section(text, numeral):
    """The text of principle `numeral` (e.g. "X"), heading included, up to
    the next heading of level 1-3 or the end of `text`. None when the
    principle has no `### <numeral>.` heading."""
    match = re.search(
        r"^###[ \t]+" + re.escape(numeral) + r"\..*?(?=^#{1,3} |\Z)",
        text, re.S | re.M)
    return match.group(0) if match else None

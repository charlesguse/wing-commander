#!/usr/bin/env python3
"""Proof that a pull request changed only description text (owner decision
2026-12-13, the thread on #1635).

The shared reviewer (spec 127) asks every fix for a check that fails
without it. A change to `description:` text alone carries none, so its round
reads `undetermined` and its merge-evidence verdict could never pass, even
with CI green and an independent review clean. The owner chose to keep the
reviewer's honest `undetermined` and exempt, in the merge-evidence verdict
only, a change that deterministic code proves runs nothing differently:

- every changed file is a modified (not added, removed or renamed) YAML file
  under `.github/workflows/` or `.github/actions/`;
- both sides parse, and they are equal once every mapping key named
  `description` has its scalar value dropped; and
- every changed line, on either side, lies inside a `description:` entry's
  own lines, so a comment (which the parse drops, and which gates
  byte-compare) is never part of an exempt change.

description_only_change() is pure; wc_merge_evidence reads the files and
calls it. Anything it cannot read or parse is not proven, never assumed.
"""
import difflib

import yaml

DESCRIPTION_KEY = "description"
YAML_ROOTS = (".github/workflows/", ".github/actions/")
YAML_SUFFIXES = (".yml", ".yaml")
# Beyond this many files the proof is not attempted: an exempt change is a
# small wording fix, and each file costs two content reads.
MAX_FILES = 20


def eligible_paths(files):
    """The changed paths when every one could be part of a text-only change
    (a modified workflow or action YAML file, at most MAX_FILES), else None.
    `files` are snapshot file entries ({path, previousPath?, status?})."""
    paths = []
    for entry in files or []:
        path = (entry or {}).get("path")
        if (not isinstance(path, str) or entry.get("previousPath")
                or entry.get("status", "modified") != "modified"
                or not path.startswith(YAML_ROOTS) or not path.endswith(YAML_SUFFIXES)):
            return None
        paths.append(path)
    if not paths or len(paths) > MAX_FILES:
        return None
    return paths


def _without_descriptions(value):
    if isinstance(value, dict):
        return {k: (None if k == DESCRIPTION_KEY and not isinstance(v, (dict, list)) else _without_descriptions(v))
                for k, v in value.items()}
    if isinstance(value, list):
        return [_without_descriptions(v) for v in value]
    return value


def description_lines(text):
    """The 0-based line numbers a `description:` key and its scalar value
    occupy, from the composed YAML node tree (so the lines are the parser's,
    not a guess from indentation)."""
    lines = set()
    stack = [yaml.compose(text, Loader=yaml.SafeLoader)]
    while stack:
        node = stack.pop()
        if isinstance(node, yaml.MappingNode):
            for key, val in node.value:
                if (isinstance(key, yaml.ScalarNode) and key.value == DESCRIPTION_KEY
                        and isinstance(val, yaml.ScalarNode)):
                    end = val.end_mark.line if val.end_mark.column == 0 else val.end_mark.line + 1
                    lines.update(range(key.start_mark.line, max(end, key.start_mark.line + 1)))
                stack.append(val)
        elif isinstance(node, yaml.SequenceNode):
            stack.extend(node.value)
    return lines


def file_problem(path, base, head):
    """None when `base` -> `head` changes only description text, else why not."""
    if not isinstance(base, str) or not isinstance(head, str):
        return "{0}: its contents were not read".format(path)
    if base == head:
        return None
    try:
        if _without_descriptions(yaml.safe_load(base)) != _without_descriptions(yaml.safe_load(head)):
            return "{0}: changes more than description text".format(path)
        base_desc, head_desc = description_lines(base), description_lines(head)
    except yaml.YAMLError:
        return "{0}: does not parse as YAML on both sides".format(path)
    a, b = base.splitlines(), head.splitlines()
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(a=a, b=b, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        if not set(range(i1, i2)) <= base_desc or not set(range(j1, j2)) <= head_desc:
            return "{0}: changes a line outside a description (line {1})".format(path, j1 + 1)
    return None


def description_only_change(changes):
    """`changes`: [{path, base, head}], the full text of each changed file at
    the merge base and at the head (None when it could not be read).
    Returns (True, "") or (False, the first reason it is not proven)."""
    if not changes:
        return False, "no changed files were read"
    for change in changes:
        problem = file_problem(change.get("path"), change.get("base"), change.get("head"))
        if problem:
            return False, problem
    return True, ""

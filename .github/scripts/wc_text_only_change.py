#!/usr/bin/env python3
"""Proof that a pull request changed only description text (owner decision
2026-12-13, the thread on #1635).

The shared reviewer (spec 127) asks every fix for a check that fails
without it. A change to `description:` text alone carries none, so its round
reads `undetermined` and its merge-evidence verdict could never pass, even
with CI green and an independent review clean. The owner chose to keep the
reviewer's honest `undetermined` and exempt, in the merge-evidence verdict
only, a change that deterministic code proves runs nothing differently:

- every changed file is a workflow (`.github/workflows/*.yml`) or an action
  metadata file (`.github/actions/**/action.yml`), read on both sides, so
  an added or removed file is not proven;
- a description counts only at a documentation position (DESCRIPTION_PATHS):
  a workflow_call or workflow_dispatch input's, a workflow_call output's or
  secret's, an action's own, or an action input's or output's. A
  `description` key anywhere else (a step's `with:`, an `env:`) is behaviour;
- neither side uses a YAML alias, so no description value is shared with
  anything else and the parse stays linear;
- both sides are byte-identical once each such description's scalar value
  is cut out, so a comment (which gates byte-compare), even one trailing a
  description on its line, is never part of an exempt change; and
- both sides parse equal once those values are dropped.

description_only_change() is pure; wc_merge_evidence reads the files and
calls it. Anything it cannot read or parse is not proven, never assumed.
"""
import os

import yaml

DESCRIPTION_KEY = "description"
WORKFLOW_ROOT = ".github/workflows/"
ACTION_ROOT = ".github/actions/"
YAML_SUFFIXES = (".yml", ".yaml")
ACTION_NAMES = ("action.yml", "action.yaml")
# None matches any key (an input's, output's or secret's id).
DESCRIPTION_PATHS = {
    "workflow": (("on", "workflow_call", "inputs", None, DESCRIPTION_KEY),
                 ("on", "workflow_call", "outputs", None, DESCRIPTION_KEY),
                 ("on", "workflow_call", "secrets", None, DESCRIPTION_KEY),
                 ("on", "workflow_dispatch", "inputs", None, DESCRIPTION_KEY)),
    "action": ((DESCRIPTION_KEY,),
               ("inputs", None, DESCRIPTION_KEY),
               ("outputs", None, DESCRIPTION_KEY)),
}
# Beyond this many files the proof is not attempted: an exempt change is a
# small wording fix, and each file costs two content reads.
MAX_FILES = 20


def file_kind(path):
    """'workflow', 'action', or None for a path the proof never covers."""
    if not isinstance(path, str):
        return None
    if path.startswith(WORKFLOW_ROOT) and "/" not in path[len(WORKFLOW_ROOT):] and path.endswith(YAML_SUFFIXES):
        return "workflow"
    if path.startswith(ACTION_ROOT) and os.path.basename(path) in ACTION_NAMES:
        return "action"
    return None


def eligible_paths(files):
    """The changed paths when every one is a workflow or action metadata
    file and none was renamed (at most MAX_FILES), else None. `files` are
    snapshot file entries ({path, previousPath?}: wc_decided_alert_register
    .file_entry keeps no status), so an added or removed file passes here;
    what refuses it is the read of both sides, whose missing side is None
    and fails file_problem()."""
    paths = []
    for entry in files or []:
        path = (entry or {}).get("path")
        if file_kind(path) is None or entry.get("previousPath"):
            return None
        paths.append(path)
    if not paths or len(paths) > MAX_FILES:
        return None
    return paths


def _is_description_path(kind, path):
    return any(len(pattern) == len(path) and all(p is None or p == k for p, k in zip(pattern, path))
               for pattern in DESCRIPTION_PATHS[kind])


def _key(key, depth):
    # PyYAML (YAML 1.1) loads a bare `on` key as True.
    return "on" if depth == 0 and key is True else key


def _without_descriptions(kind, value, path=()):
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            sub = path + (_key(k, len(path)),)
            out[k] = (None if _is_description_path(kind, sub) and not isinstance(v, (dict, list))
                      else _without_descriptions(kind, v, sub))
        return out
    if isinstance(value, list):
        return [_without_descriptions(kind, v, path + (None,)) for v in value]
    return value


def description_spans(kind, text):
    """The (start, end) character spans of every description scalar value at
    a documentation position, from the composed YAML node tree (so the spans
    are the parser's, not a guess from indentation)."""
    spans = []
    stack = [(yaml.compose(text, Loader=yaml.SafeLoader), ())]
    while stack:
        node, path = stack.pop()
        if isinstance(node, yaml.MappingNode):
            for key, val in node.value:
                sub = path + ((key.value if isinstance(key, yaml.ScalarNode) else None),)
                if isinstance(val, yaml.ScalarNode) and _is_description_path(kind, sub):
                    # A block scalar's span takes in the line breaks after
                    # it; they stay outside, so a change of style matches.
                    start, end = val.start_mark.index, val.end_mark.index
                    while end > start and text[end - 1] in "\r\n":
                        end -= 1
                    # A block scalar's header line can carry a comment
                    # (`description: | # note`) inside the parser's span;
                    # such a header stays in the skeleton, byte-compared.
                    if val.style in ("|", ">"):
                        header_end = text.find("\n", start, end)
                        header_end = end if header_end < 0 else header_end
                        if "#" in text[start:header_end]:
                            start = min(header_end + 1, end)
                    spans.append((start, end))
                stack.append((val, sub))
        elif isinstance(node, yaml.SequenceNode):
            stack.extend((item, path + (None,)) for item in node.value)
    return sorted(spans)


def _skeleton(text, spans):
    parts, last = [], 0
    for start, end in spans:
        parts.append(text[last:start])
        parts.append("\0")
        last = end
    parts.append(text[last:])
    return "".join(parts)


def _uses_alias(text):
    return any(isinstance(event, yaml.AliasEvent) for event in yaml.parse(text, Loader=yaml.SafeLoader))


def file_problem(path, base, head):
    """None when `base` -> `head` changes only description text, else why not."""
    kind = file_kind(path)
    if kind is None:
        return "{0}: is not a workflow or action metadata file".format(path)
    if not isinstance(base, str) or not isinstance(head, str):
        return "{0}: its contents were not read".format(path)
    if base == head:
        return None
    try:
        if _uses_alias(base) or _uses_alias(head):
            return "{0}: uses a YAML alias".format(path)
        if _skeleton(base, description_spans(kind, base)) != _skeleton(head, description_spans(kind, head)):
            return "{0}: changes more than description text".format(path)
        if (_without_descriptions(kind, yaml.safe_load(base))
                != _without_descriptions(kind, yaml.safe_load(head))):
            return "{0}: changes more than description text".format(path)
    # safe_load raises a plain ValueError (or TypeError) while building a
    # value, such as an impossible implicit timestamp (`2026-02-30`).
    except (yaml.YAMLError, RecursionError, ValueError, TypeError):
        return "{0}: does not parse as YAML on both sides".format(path)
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

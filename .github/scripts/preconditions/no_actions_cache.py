#!/usr/bin/env python3
"""Precondition of register entry `no-actions-cache` (spec 150, FR-004).

Proves that no workflow or composite action in this checkout restores or
saves an Actions cache. It fails closed (T-MF67): rather than enumerate the
ways an action can cache, it passes only when every `uses:` in every
workflow and composite action names an action on ALLOWLIST -- actions known
not to cache -- or a local composite action or local reusable workflow that
itself passes, and no step carries a `cache` or `*-cache` input. The one
exception is a DEFAULT_ON setup action whose step sets its off input to the
literal off value (`enable-cache: false` on setup-uv): that step is proven
not to cache, so it passes (OFF_NOT_PROOF names the one action whose off
input does not prove that). Any other action, third-party or
unknown, a docker (`docker://...`) `uses:` or a reusable workflow call
included, is "unproven": this scan cannot see what it does. There is no
wildcard or owner-level allow (T-MF74).

A local reusable workflow (`uses: ./.github/workflows/NAME.yml`) is
resolved the same way: the whole file is checked, recursively, and one
that cannot be read or calls itself is unproven.

A local composite (`uses: ./.github/actions/NAME`, or the same path under
the `.wing-commander-pipeline/` or `.wc-pristine-repo/` checkout of this
repository) is resolved
(T-MF72): its `action.yml` (or `action.yaml`) is read and the same rule is
applied to its `runs:` steps, recursively through nested composites. A
composite whose file cannot be read, is not a `using: composite` action
with `steps:`, lies outside `.github/actions/`, or includes itself is
unproven.

    no_actions_cache.py [--root DIR] [--workflow F --job J]

With `--workflow` and `--job` the check covers that one job's steps (and
the composites they use) instead of the whole tree.

Exit statuses:
  0  pass: only allowlisted actions and passing composites, and nothing
     below is found;
  1  fail: caching is found -- `uses: actions/cache` (or its restore/save
     sub-action), a `type=gha` cache backend, ACTIONS_CACHE_URL or
     ACTIONS_RESULTS_URL, a `cache-dependency-path:` key, a `cache` or
     `*-cache` key that does not explicitly turn caching off, or a step of
     a setup-* action that caches by default (DEFAULT_ON) without that
     explicit off -- here or in a composite a step uses;
  3  unproven (UNPROVEN_EXIT, T-MF69): no caching is found, but a `uses:`
     is not on ALLOWLIST and is not a passing composite or local workflow,
     or a `cache`/`*-cache` key (other than a DEFAULT_ON step's literal
     off input) or a `cache-from`/`cache-to` key is present, or a line
     cannot be positively read (_workflow.unread_lines): a spelling the
     scan does not read could hide a `uses` or cache key;
  2  the workflow directory, or the named workflow or job, cannot be read.
`--root DIR` (default: the repository root) lets a fixture tree stand in.
Companion to verify-action-runtime-pins.py, which holds the same rule over
external pins.
"""
from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import _workflow  # noqa: E402
# The unproven exit status has one home: the register module.
from wc_decided_alert_register import UNPROVEN_EXIT  # noqa: E402

# Actions known not to restore or save an Actions cache unless given a
# cache input (T-MF67, T-MF73). Exact owner/name only: anything else is
# unproven (T-MF74).
ALLOWLIST = frozenset({
    # first party: fetches the repository; no cache input
    "actions/checkout",
    # first party: artifact storage, a separate service from the cache
    "actions/upload-artifact",
    "actions/download-artifact",
    # first party: caches only with a `cache:` input, which is scanned
    "actions/setup-python",
    # first party: mints an app token through the GitHub API; no cache
    "actions/create-github-app-token",
    # runs the agent; its one nested setup-bun step sets `no-cache: true`
    "anthropics/claude-code-action",
    # exchanges an OIDC token with AWS STS; no cache use
    "aws-actions/configure-aws-credentials",
    # logs in to a container registry; no cache use
    "docker/login-action",
    # builds an image; uses a build cache only through `cache-from` /
    # `cache-to`, which CACHE_IO makes unproven (and `type=gha` a hit)
    "docker/build-push-action",
})
# docker/build-push-action's cache inputs: any value is unproven, since a
# registry or local cache cannot be told from an Actions one here. Searched
# anywhere on a line, not only as a block key, so a flow mapping
# (`with: {cache-to: ...}`) or an anchor's text cannot hide one.
CACHE_IO = re.compile(r"(?<![A-Za-z0-9_-])cache-(?:from|to)(?![A-Za-z0-9_])",
                      re.I)

PATTERNS = [
    re.compile(r"uses\s*:\s*['\"]?actions/cache(?:/(?:restore|save))?@",
               re.I),
    re.compile(r"type\s*=\s*gha", re.I),
    re.compile(r"ACTIONS_(?:CACHE|RESULTS)_URL"),
    # `cache-dependency-path:` only exists beside a cache input: a hit
    # whatever its value.
    re.compile(r"^\s*(?:-\s+)?['\"]?cache-dependency-path['\"]?\s*:", re.I),
]
# A setup-* action's own cache input (T-MF22, T-MF37): `cache: pip` on
# actions/setup-python, `package-manager-cache:` on actions/setup-node,
# `enable-cache:` on setup-uv. Any `cache` or `*-cache` key is a hit unless
# its value explicitly turns caching off (`false`, or `true` on a negated
# key such as `no-cache`); any other value, an expression included, fails
# closed since this scan cannot evaluate it. One that turns caching off is
# still a cache input: the verdict is then unproven, never a pass -- unless
# it is a DEFAULT_ON step's own off input under its `with:` (_default_on).
CACHE_KEY = re.compile(
    r"^\s*(?:-\s+)?['\"]?((?:[A-Za-z0-9_]+-)*cache)['\"]?\s*:\s*(.*?)\s*"
    r"(?:#.*)?$", re.I)
_NEGATED = ("no-", "disable-", "skip-")
# setup-* actions that cache by default (T-MF36): a step using one is a hit
# unless it sets the named input to the value that turns caching off.
DEFAULT_ON = {
    "actions/setup-go": ("cache", "false"),
    "actions/setup-node": ("package-manager-cache", "false"),
    "astral-sh/setup-uv": ("enable-cache", "false"),
    "oven-sh/setup-bun": ("no-cache", "true"),
    "gradle/actions/setup-gradle": ("cache-disabled", "true"),
}
# DEFAULT_ON actions with releases that cache but do not declare the off
# input (setup-bun v1.1.x has no `no-cache`): the input proves nothing
# without knowing the release, so such a step stays unproven.
OFF_NOT_PROOF = frozenset({"oven-sh/setup-bun"})
USES = re.compile(r"^(\s*)(?:-\s+)?uses\s*:\s*['\"]?([^\s'\"@#]+)@", re.I)
# Any `uses:` key at all, whatever its value (T-MF67).
ANY_USES = re.compile(r"^\s*(?:-\s+)?['\"]?uses['\"]?\s*:\s*(.*?)\s*$",
                      re.I)
# A `uses` key that ANY_USES cannot read: inside a flow mapping
# (`- {uses: ...}`) or a flow sequence's single-pair mapping
# (`steps: [uses: ...]`), an explicit key (`? uses`), one carrying a tag or
# anchor (`- !!str uses:`), or any key written as an alias (`- *k : ...`,
# whose anchor may name `uses`; not `**bold**:` text in a block scalar).
# Searched anywhere on the line, like CACHE_IO: such a step is unproven,
# never silently skipped.
HIDDEN_USES = re.compile(
    r"(?:[\[{,]|^\s*(?:-\s+)?)\s*(?:(?:\?\s+)?(?:[!&]\S*\s+)*"
    r"(?:['\"]?uses['\"]?\s*(?::|$)|\*[^\s*,\[\]{}]\S*?\s*:(?:\s|$))"
    r"|\?\s+(?:[!&]\S*\s+)*\*[^\s*])", re.I)
# The one fail-closed rule behind HIDDEN_USES and CACHE_IO: a line this
# scan cannot positively read is unproven, never a pass
# (_workflow.unread_lines).
_unread = _workflow.unread_lines
_ALLOWED_REF = re.compile(r"^([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)@[^\s/]+$")
# Key column, `uses:` values and local-composite resolution have one home:
# preconditions/_workflow.py (T-MF82, T-MF108).
_key_column = _workflow._key_column
_value = _workflow._value
_uses_value = _workflow._uses_value
_local_dir = _workflow._local_dir
_composite_runs = _workflow._composite_runs


def _hit(line):
    if any(p.search(line) for p in PATTERNS):
        return True
    m = CACHE_KEY.match(line)
    if not m:
        return False
    key, value = m.group(1).lower(), _value(m.group(2))
    off = "true" if key.startswith(_NEGATED) else "false"
    return value != off


def allowed_uses(value):
    """True when a `uses:` value names an ALLOWLIST action at some ref."""
    m = _ALLOWED_REF.match(_uses_value(value))
    return bool(m) and m.group(1).lower() in ALLOWLIST


def _unproven(line):
    """True when the line keeps a pass from being proven: a `uses:` off the
    allowlist, a `uses` key ANY_USES cannot read (HIDDEN_USES), or any
    `cache`/`*-cache` key (T-MF67)."""
    m = ANY_USES.match(line)
    if m and not allowed_uses(m.group(1)):
        return True
    if not m and HIDDEN_USES.search(line):
        return True
    return bool(CACHE_KEY.match(line) or CACHE_IO.search(line))


def _default_on_hits(lines):
    """1-based numbers of `uses:` lines naming a DEFAULT_ON action whose
    step does not explicitly turn its cache off (T-MF36)."""
    return _default_on(lines)[0]


def _default_on(lines):
    """(hits, cleared): 1-based line numbers. hits as _default_on_hits().
    cleared holds, for each DEFAULT_ON step that sets its off input to the
    literal off value, the `uses:` line and that input's line: the step is
    proven not to cache, so neither line is doubt. An OFF_NOT_PROOF
    action's step is neither."""
    out, cleared = [], set()
    for n, line in enumerate(lines):
        m = USES.match(line)
        if not m or line.lstrip().startswith("#"):
            continue
        rule = DEFAULT_ON.get(m.group(2).lower())
        if rule is None:
            continue
        col = _key_column(line)
        # the step's other lines: back to its list item, on to its end
        start = n
        if not line.lstrip().startswith("-"):
            for i in range(n - 1, -1, -1):
                s = lines[i]
                if not s.strip() or s.lstrip().startswith("#"):
                    continue
                if s.lstrip().startswith("-") and _key_column(s) == col:
                    start = i
                    break
                if len(s) - len(s.lstrip()) < col:
                    break
        end = len(lines)
        for i in range(n + 1, len(lines)):
            s = lines[i]
            if s.strip() and not s.lstrip().startswith("#") \
                    and len(s) - len(s.lstrip()) < col:
                end = i
                break
        key, off = rule
        pat = re.compile(r"^\s*['\"]?{0}['\"]?\s*:\s*(.*?)\s*(?:#.*)?$"
                         .format(re.escape(key)), re.I)
        # the off value exactly, bare or quoted, then at most a comment
        # set off by a space: `"true # keep"` or `true#x` is a string the
        # action reads as other than off, so it does not clear the step
        exact = re.compile(r"^\s*['\"]?{0}['\"]?\s*:\s*(?:{1}|'{1}'|\"{1}\")"
                           r"(?:\s+#.*)?\s*$".format(re.escape(key), off),
                           re.I)
        disabled, off_line = False, None
        for i in _with_inputs(lines, start, end, col):
            if pat.match(lines[i]):
                disabled = bool(exact.match(lines[i]))
                off_line = i + 1
        if not disabled:
            out.append(n + 1)
        elif m.group(2).lower() not in OFF_NOT_PROOF:
            cleared.update((n + 1, off_line))
    return out, cleared


_WITH = re.compile(r"^\s*(?:-\s+)?['\"]?with['\"]?\s*:\s*(?:#.*)?$", re.I)


def _with_inputs(lines, start, end, col):
    """0-based indexes of the lines in lines[start:end] that are keys
    directly under the step's own `with:` (at key column `col`): its
    inputs. A key under `env:`, or inside an input's block value, is not
    an input, so it cannot turn the step's cache off."""
    out = []
    for w in range(start, end):
        s = lines[w]
        if not _WITH.match(s) or _key_column(s) != col:
            continue
        child = None
        for i in range(w + 1, end):
            t = lines[i]
            if not t.strip() or t.lstrip().startswith("#"):
                continue
            ind = len(t) - len(t.lstrip())
            if ind <= col:
                break
            if child is None:
                child = ind
            if ind == child:
                out.append(i)
    return out


def composite_verdict(root, value, stack=()):
    """0, 1 or UNPROVEN_EXIT for the local composite `value` names, with
    the same rule applied to its steps, recursively (T-MF72). `stack`
    holds the composites being resolved, so one that includes itself is
    unproven rather than looping."""
    where, runs = _workflow.composite(root, value)
    if where is None or where in stack or runs is None:
        return UNPROVEN_EXIT
    found, doubt = _check(runs, root, stack + (where,))
    if found:
        return 1
    return UNPROVEN_EXIT if doubt else 0


def workflow_verdict(root, value, stack=()):
    """0, 1 or UNPROVEN_EXIT for the local reusable workflow `value` names,
    with the same rule applied to the whole file, recursively. A file that
    cannot be read, or that calls itself, is unproven."""
    where = _workflow.local_workflow(root, value)
    if where is None or where in stack:
        return UNPROVEN_EXIT
    try:
        text = where.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return UNPROVEN_EXIT
    found, doubt = _check(_workflow.split_lines(text), root, stack + (where,))
    if found:
        return 1
    return UNPROVEN_EXIT if doubt else 0


def _check(lines, root, stack=()):
    """(hits, unproven): sets of 1-based line numbers in `lines`."""
    hits, cleared = _default_on(lines)
    found = set(hits)
    doubt = _unread(lines)
    for n, line in enumerate(lines, 1):
        if line.lstrip().startswith("#"):
            continue
        if _hit(line):
            found.add(n)
            continue
        if n in cleared:
            continue
        m = ANY_USES.match(line)
        if m and _workflow.local_workflow(root, m.group(1)) is not None:
            v = workflow_verdict(root, m.group(1), stack)
            if v == 1:
                found.add(n)
            elif v != 0:
                doubt.add(n)
            continue
        if m and _uses_value(m.group(1)).startswith("./"):
            v = composite_verdict(root, m.group(1), stack)
            if v == 1:
                found.add(n)
            elif v != 0:
                doubt.add(n)
            continue
        if _unproven(line):
            doubt.add(n)
    return found, doubt - found


def _files(root):
    base = Path(root) / ".github"
    for sub in ("workflows", "actions"):
        for path in sorted((base / sub).rglob("*")) if (base / sub).is_dir() \
                else []:
            if path.suffix in (".yml", ".yaml"):
                yield path


def scan(root):
    """Sorted 'path:line' hits, or None when there is no .github tree."""
    return survey(root)[0]


def survey(root):
    """(hits, unproven): sorted 'path:line' lists, or (None, None) when
    there is no .github tree."""
    if not (Path(root) / ".github").is_dir():
        return None, None
    hits, unproven = [], []
    for path in _files(root):
        found, doubt = _check(
            _workflow.split_lines(path.read_text(encoding="utf-8")), root)
        rel = path.relative_to(root)
        hits.extend("{0}:{1}".format(rel, n) for n in sorted(found))
        unproven.extend("{0}:{1}".format(rel, n) for n in sorted(doubt))
    return hits, unproven


_QUOTED_STEPS = re.compile(r"^\s*['\"]steps['\"]\s*:")


def job_verdict(root, workflow, job):
    """0, 1, UNPROVEN_EXIT or 2 for one job's steps and the composites
    they use."""
    try:
        text = (Path(root) / workflow).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return 2
    steps = _workflow.job_steps(text, job)
    if steps is None:
        return 2
    lines = "\n".join(s["text"] for s in steps).splitlines()
    found, doubt = _check(lines, root)
    # job_steps() finds steps only as a block list under a plain `steps:`
    # key, so a file it may have misread proves nothing about the job
    whole = _workflow.split_lines(text)
    if not steps or _unread(whole) or any(map(_QUOTED_STEPS.match, whole)):
        doubt = doubt or {0}
    if found:
        return 1
    return UNPROVEN_EXIT if doubt else 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=str(Path(__file__).resolve().parents[3]))
    ap.add_argument("--workflow")
    ap.add_argument("--job")
    args = ap.parse_args(argv)
    if (args.workflow is None) != (args.job is None):
        return 2
    if args.workflow is not None:
        return job_verdict(args.root, args.workflow, args.job)
    try:
        hits, unproven = survey(args.root)
    except (OSError, UnicodeDecodeError):
        return 2
    if hits is None:
        return 2
    if hits:
        return 1
    return UNPROVEN_EXIT if unproven else 0


if __name__ == "__main__":
    sys.exit(main())

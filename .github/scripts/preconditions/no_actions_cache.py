#!/usr/bin/env python3
"""Precondition of register entry `no-actions-cache` (spec 150, FR-004).

Proves that no workflow or composite action in this checkout restores or
saves an Actions cache. It fails closed (T-MF67): rather than enumerate the
ways an action can cache, it passes only when every `uses:` in every
workflow and composite action names an action on ALLOWLIST -- first-party
actions known not to cache -- and no step carries a `cache` or `*-cache`
input. Any other action, third-party or unknown, a local (`./...`) or
docker (`docker://...`) `uses:` and a reusable workflow call included, is
"unproven": this scan cannot see what it does.

Exit statuses:
  0  pass: only allowlisted actions, and nothing below is found;
  1  fail: caching is found -- `uses: actions/cache` (or its restore/save
     sub-action), a `type=gha` cache backend, ACTIONS_CACHE_URL or
     ACTIONS_RESULTS_URL, a `cache-dependency-path:` key, a `cache` or
     `*-cache` key that does not explicitly turn caching off, or a step of
     a setup-* action that caches by default (DEFAULT_ON) without that
     explicit off;
  3  unproven (UNPROVEN_EXIT, T-MF69): no caching is found, but a `uses:`
     is not on ALLOWLIST, or a `cache`/`*-cache` key is present at all;
  2  the workflow directory cannot be read.
`--root DIR` (default: the repository root) lets a fixture tree stand in.
Companion to verify-action-runtime-pins.py, which holds the same rule over
external pins.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
# The unproven exit status has one home: the register module.
from wc_decided_alert_register import UNPROVEN_EXIT  # noqa: E402

# First-party actions known not to restore or save an Actions cache unless
# given a cache input (T-MF67). Anything else is unproven.
ALLOWLIST = frozenset({
    "actions/checkout",
    "actions/upload-artifact",
    "actions/download-artifact",
    "actions/setup-python",
})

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
# still a cache input: the verdict is then unproven, never a pass.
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
USES = re.compile(r"^(\s*)(?:-\s+)?uses\s*:\s*['\"]?([^\s'\"@#]+)@", re.I)
# Any `uses:` key at all, whatever its value (T-MF67).
ANY_USES = re.compile(r"^\s*(?:-\s+)?['\"]?uses['\"]?\s*:\s*(.*?)\s*$",
                      re.I)
_ALLOWED_REF = re.compile(r"^([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)@[^\s/]+$")


def _value(raw):
    return raw.strip().strip("'\"").strip().lower()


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
    value = re.sub(r"\s+#.*$", "", value).strip().strip("'\"").strip()
    m = _ALLOWED_REF.match(value)
    return bool(m) and m.group(1).lower() in ALLOWLIST


def _unproven(line):
    """True when the line keeps a pass from being proven: a `uses:` off the
    allowlist, or any `cache`/`*-cache` key (T-MF67)."""
    m = ANY_USES.match(line)
    if m and not allowed_uses(m.group(1)):
        return True
    return bool(CACHE_KEY.match(line))


def _key_column(line):
    body = line.lstrip()
    col = len(line) - len(body)
    if body.startswith("-"):
        after = body[1:]
        col += 1 + len(after) - len(after.lstrip())
    return col


def _default_on_hits(lines):
    """1-based numbers of `uses:` lines naming a DEFAULT_ON action whose
    step does not explicitly turn its cache off (T-MF36)."""
    out = []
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
        disabled = False
        for i in range(start, end):
            k = pat.match(lines[i])
            if k and len(lines[i]) - len(lines[i].lstrip()) > col:
                disabled = _value(k.group(1)) == off
        if not disabled:
            out.append(n + 1)
    return out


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
        lines = path.read_text(encoding="utf-8").splitlines()
        found = set(_default_on_hits(lines))
        doubt = set()
        for n, line in enumerate(lines, 1):
            if line.lstrip().startswith("#"):
                continue
            if _hit(line):
                found.add(n)
            elif _unproven(line):
                doubt.add(n)
        rel = path.relative_to(root)
        hits.extend("{0}:{1}".format(rel, n) for n in sorted(found))
        unproven.extend("{0}:{1}".format(rel, n) for n in sorted(doubt))
    return hits, unproven


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=str(Path(__file__).resolve().parents[3]))
    args = ap.parse_args(argv)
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

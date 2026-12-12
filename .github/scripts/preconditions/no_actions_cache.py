#!/usr/bin/env python3
"""Precondition of register entry `no-actions-cache` (spec 150, FR-004).

Proves that no workflow or composite action in this checkout restores or
saves an Actions cache: no `uses: actions/cache` (or its restore/save
sub-action), no `type=gha` cache backend, no ACTIONS_CACHE_URL or
ACTIONS_RESULTS_URL, no `cache:` or `cache-dependency-path:` key (a setup-*
action's cache input), and no `enable-cache:` other than false. Exit 0 when none is found, 1 when one is, 2 when the
workflow directory cannot be read. `--root DIR` (default: the repository
root) lets a fixture tree stand in. Companion to verify-action-runtime-pins.py,
which holds the same rule over external pins.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

PATTERNS = [
    re.compile(r"uses\s*:\s*['\"]?actions/cache(?:/(?:restore|save))?@",
               re.I),
    re.compile(r"type\s*=\s*gha", re.I),
    re.compile(r"ACTIONS_(?:CACHE|RESULTS)_URL"),
    # A setup-* action's own cache input (T-MF22): `cache: pip` on
    # actions/setup-python restores and saves an Actions cache. Any such
    # key fails closed, whatever its value, since a value can be an
    # expression this scan cannot evaluate.
    re.compile(r"^\s*(?:-\s+)?['\"]?(?:cache|cache-dependency-path)['\"]?"
               r"\s*:", re.I),
]
# setup-uv's `enable-cache` defaults to caching: only an explicit false
# keeps it off, so any other value is a hit.
ENABLE_CACHE = re.compile(
    r"^\s*(?:-\s+)?['\"]?enable-cache['\"]?\s*:\s*(.*?)\s*(?:#.*)?$", re.I)


def _hit(line):
    if any(p.search(line) for p in PATTERNS):
        return True
    m = ENABLE_CACHE.match(line)
    return bool(m) and m.group(1).strip("'\"").lower() != "false"


def scan(root):
    """Sorted 'path:line' hits, or None when there is no .github tree."""
    base = Path(root) / ".github"
    if not base.is_dir():
        return None
    hits = []
    for sub in ("workflows", "actions"):
        for path in sorted((base / sub).rglob("*")) if (base / sub).is_dir() \
                else []:
            if path.suffix not in (".yml", ".yaml"):
                continue
            for n, line in enumerate(
                    path.read_text(encoding="utf-8").splitlines(), 1):
                if line.lstrip().startswith("#"):
                    continue
                if _hit(line):
                    hits.append("{0}:{1}".format(path.relative_to(root), n))
    return hits


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=str(Path(__file__).resolve().parents[3]))
    args = ap.parse_args(argv)
    try:
        hits = scan(args.root)
    except (OSError, UnicodeDecodeError):
        return 2
    if hits is None:
        return 2
    return 1 if hits else 0


if __name__ == "__main__":
    sys.exit(main())

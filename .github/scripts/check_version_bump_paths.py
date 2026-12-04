#!/usr/bin/env python3
"""Version-bump path allowlist (spec 136, FR-005).

    python -I .github/scripts/check_version_bump_paths.py --base REF --head REF

Allows: `.specify/**` except `.specify/memory/**`; `.claude/skills/speckit-*/**`;
`.github/actions/wing-commander-preflight/action.yml` only when every changed
line mentions SPECKIT_SUPPORTED_VERSION. Both sides of a rename are checked.
Symlinks, `..`, absolute paths, and mode changes outside `.specify/scripts`
are rejected. Exit 0 = every change allowed, 1 = at least one violation
(printed, one per line), 2 = could not read the diff.
"""
import argparse
import re
import subprocess
import sys

PREFLIGHT = ".github/actions/wing-commander-preflight/action.yml"
VERSION_MARK = "SPECKIT_SUPPORTED_VERSION"
ASSIGN = re.compile(r"^\s*(?:export\s+)?" + VERSION_MARK + r"\s*[:=]\s*['\"]?[0-9A-Za-z._-]+['\"]?\s*$")


def path_allowed(path):
    """Return (ok, reason) for a repository-relative path."""
    if not path or path.startswith("/") or "\\" in path or "\x00" in path:
        return False, "absolute-or-invalid-path"
    parts = path.split("/")
    if ".." in parts or "." in parts or "" in parts:
        return False, "dot-segment"
    if path.startswith(".specify/memory/") or path == ".specify/memory":
        return False, "forbidden-memory"
    if path.startswith(".specify/"):
        return True, ""
    if (len(parts) >= 4 and parts[0] == ".claude" and parts[1] == "skills"
            and parts[2].startswith("speckit-")):
        return True, ""
    if path == PREFLIGHT:
        return True, "preflight-line-only"
    return False, "outside-allowlist"


def preflight_lines_ok(diff_text):
    """True when every added/removed line is the version assignment itself.

    Each changed line must be `SPECKIT_SUPPORTED_VERSION: <value>` (or `=`)
    with nothing else, and added and removed counts must be equal.
    """
    added = removed = 0
    in_hunk = False
    for line in diff_text.splitlines():
        if line.startswith("@@"):
            in_hunk = True
            continue
        if not in_hunk:
            continue  # file headers (diff/index/---/+++) precede the first hunk
        if line.startswith(("+", "-")):
            if not ASSIGN.match(line[1:]):
                return False
            if line[0] == "+":
                added += 1
            else:
                removed += 1
    return added == removed


def check_entries(entries, preflight_diff=""):
    """entries: dicts {status, old_mode, new_mode, path, old_path|None}."""
    problems = []
    for e in entries:
        paths = [e["path"]] + ([e["old_path"]] if e.get("old_path") else [])
        for p in paths:
            ok, why = path_allowed(p)
            if not ok:
                problems.append(f"{p}: {why}")
            elif why == "preflight-line-only" and not preflight_lines_ok(preflight_diff):
                problems.append(f"{p}: preflight-change-beyond-version-line")
        modes = {e["old_mode"], e["new_mode"]}
        if "120000" in modes:
            problems.append(f"{e['path']}: symlink")
        if "160000" in modes:
            problems.append(f"{e['path']}: submodule")
        if (e["old_mode"] != e["new_mode"] and "000000" not in modes
                and not e["path"].startswith(".specify/scripts/")):
            problems.append(f"{e['path']}: mode-change")
        if (e["old_mode"] == "000000" and e["new_mode"] == "100755"
                and not e["path"].startswith(".specify/scripts/")):
            problems.append(f"{e['path']}: new-executable")
        if e["status"].startswith("T"):
            problems.append(f"{e['path']}: type-change")
    return problems


def parse_raw(raw):
    """Parse `git diff --raw -z -M` output."""
    tokens = raw.split("\0")
    entries, i = [], 0
    while i < len(tokens):
        head = tokens[i]
        if not head.startswith(":"):
            i += 1
            continue
        fields = head[1:].split()
        old_mode, new_mode, status = fields[0], fields[1], fields[4]
        if status[0] in "RC":
            entries.append({"status": status, "old_mode": old_mode, "new_mode": new_mode,
                            "old_path": tokens[i + 1], "path": tokens[i + 2]})
            i += 3
        else:
            entries.append({"status": status, "old_mode": old_mode, "new_mode": new_mode,
                            "old_path": None, "path": tokens[i + 1]})
            i += 2
    return entries


def _git(*args):
    return subprocess.run(["git", *args], capture_output=True, text=True, check=True).stdout


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True)
    ap.add_argument("--head", required=True)
    args = ap.parse_args(argv)
    try:
        raw = _git("diff", "--raw", "-z", "-M", args.base, args.head)
        entries = parse_raw(raw)
        pdiff = ""
        if any(PREFLIGHT in (e["path"], e.get("old_path")) for e in entries):
            pdiff = _git("diff", "-U0", args.base, args.head, "--", PREFLIGHT)
    except (subprocess.CalledProcessError, OSError) as exc:
        print(f"cannot read diff: {exc}")
        return 2
    problems = check_entries(entries, pdiff)
    for p in problems:
        print(p)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())

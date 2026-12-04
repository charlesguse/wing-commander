#!/usr/bin/env python3
"""Does a fix PR weaken the gate it was filed to fix? (specs/140 FR-013)

A `red-main` fix that edits, removes or softens the failing gate would turn
main green by making the gate say less, so board_merge.py reviews such a PR
but holds it (`board:stalled`) for a person instead of merging it. The
predicate is deliberately conservative: any touch to the gate's script,
fixtures or waiver entry, and any removal, `if:`, `continue-on-error:` or
argument change to its step in the suite workflow, counts. A wrongly held fix
costs one human look; a wrongly merged weakening hides a red gate.

Input (JSON on stdin or weakens()'s argument):
  {"gate_script": "verify-x.py",
   "fixtures_dir": ".github/scripts/tests/x/",
   "waiver_paths": ["..."],
   "suite_workflow": ".github/workflows/lint-workflows.yml",
   "files": [{"path": "...", "status": "added|modified|removed", "patch": "<unified diff>"}]}
Output: {"weakens": bool, "reasons": [str]}.
"""
import json
import os
import sys


def _changed_lines(patch):
    added, removed = [], []
    for line in (patch or "").splitlines():
        if line.startswith("+++") or line.startswith("---"):
            continue
        if line.startswith("+"):
            added.append(line[1:])
        elif line.startswith("-"):
            removed.append(line[1:])
    return added, removed


def weakens(change):
    script = change.get("gate_script") or ""
    script_base = os.path.basename(script)
    fixtures_dir = change.get("fixtures_dir") or ""
    waivers = set(change.get("waiver_paths") or [])
    suite = change.get("suite_workflow") or ""
    reasons = []
    for entry in change.get("files") or []:
        path = entry.get("path") or ""
        if script and path == script:
            reasons.append("script:" + path)
        elif fixtures_dir and path.startswith(fixtures_dir):
            reasons.append("fixture:" + path)
        elif path in waivers:
            reasons.append("waiver:" + path)
        elif suite and path == suite:
            added, removed = _changed_lines(entry.get("patch"))
            changed = added + removed
            names_in_removed = [l for l in removed if script_base and script_base in l]
            names_in_added = [l for l in added if script_base and script_base in l]
            if names_in_removed and not names_in_added:
                reasons.append("step-delete:" + path)
            elif names_in_removed and names_in_added and sorted(names_in_removed) != sorted(names_in_added):
                reasons.append("args:" + path)
            if any(l.strip().startswith("if:") for l in changed):
                reasons.append("if:" + path)
            if any(l.strip().startswith("continue-on-error:") for l in changed):
                reasons.append("continue-on-error:" + path)
    reasons = list(dict.fromkeys(reasons))
    return {"weakens": bool(reasons), "reasons": reasons}


def main():
    print(json.dumps(weakens(json.load(sys.stdin))))


if __name__ == "__main__":
    main()

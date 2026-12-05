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
import re
import sys


def _changed_lines(patch):
    """Added and removed lines of a pull-request file patch. GitHub's API
    patches carry hunks only, no `---`/`+++` file headers, so a line starting
    `---` is a removed line whose content starts `--` and is kept."""
    added, removed = [], []
    for line in (patch or "").splitlines():
        if line.startswith("+"):
            added.append(line[1:])
        elif line.startswith("-"):
            removed.append(line[1:])
    return added, removed


def _bare(line):
    """A YAML line without indentation or a leading list-item dash."""
    text = line.strip()
    return text[2:].lstrip() if text.startswith("- ") else text


def weakens(change):
    script = change.get("gate_script") or ""
    script_base = os.path.basename(script)
    fixtures_dir = change.get("fixtures_dir") or ""
    waivers = set(change.get("waiver_paths") or [])
    suite = change.get("suite_workflow") or ""
    reasons = []
    for entry in change.get("files") or []:
        path = entry.get("path") or ""
        # A rename reports only the new path; the old one counts too.
        old = entry.get("previous_path") or ""
        if script and script in (path, old):
            reasons.append("script:" + (old if old == script else path))
        elif fixtures_dir and (path.startswith(fixtures_dir) or old.startswith(fixtures_dir)):
            reasons.append("fixture:" + (path if path.startswith(fixtures_dir) else old))
        elif path in waivers or old in waivers:
            reasons.append("waiver:" + (path if path in waivers else old))
        elif suite and path == suite:
            if entry.get("patch") is None:
                # GitHub omits the patch of a large file; an unseen change to the
                # suite workflow cannot be judged harmless.
                reasons.append("patch-missing:" + path)
                continue
            added, removed = _changed_lines(entry.get("patch"))
            changed = added + removed
            names_in_removed = [l for l in removed if script_base and script_base in l]
            names_in_added = [l for l in added if script_base and script_base in l]
            # A removed `- name:` line drops a step (a `step:` gate included).
            if names_in_removed and not names_in_added or any(
                    _bare(l).startswith("name:") for l in removed):
                reasons.append("step-delete:" + path)
            elif names_in_removed and names_in_added and sorted(names_in_removed) != sorted(names_in_added):
                reasons.append("args:" + path)
            if any(_bare(l).startswith("if:") for l in changed):
                reasons.append("if:" + path)
            if any(_bare(l).startswith("continue-on-error:") for l in changed):
                reasons.append("continue-on-error:" + path)
            if any("|| true" in l for l in added):
                reasons.append("neutered:" + path)
    reasons = list(dict.fromkeys(reasons))
    return {"weakens": bool(reasons), "reasons": reasons}


_GATE_NAME_RE = re.compile(r"^\s*-?\s*name:\s*['\"]?Gate\s+(\d+)\b", re.IGNORECASE)
_SCRIPT_RE = re.compile(r"\b(verify-[A-Za-z0-9_.-]+\.py)\b")


def gate_script(suite_text, gate):
    """The `verify-*.py` the suite's step named `Gate N` runs, or None.
    `gate` is a managed-block entry (`gate:Gate N`); a `step:` entry has none."""
    if not gate.startswith("gate:Gate "):
        return None
    number = gate[len("gate:Gate "):].strip()
    lines = (suite_text or "").splitlines()
    for i, line in enumerate(lines):
        match = _GATE_NAME_RE.match(line)
        if match and match.group(1) == number:
            for later in lines[i + 1:]:
                if _GATE_NAME_RE.match(later) or later.lstrip().startswith("- name:"):
                    break
                found = _SCRIPT_RE.search(later)
                if found:
                    return found.group(1)
    return None


TESTS_DIR = ".github/scripts/tests/"
# `os.path.join(..., "tests", "<dir>")` or a literal `tests/<dir>` in a verifier.
_FIXTURE_REF_RES = (re.compile(r"""["']tests["']\s*,\s*["']([A-Za-z0-9_.-]+)["']"""),
                    re.compile(r"""\btests/([A-Za-z0-9_.-]+)"""))


def _script_text(script, scripts_dir, script_texts):
    if script in (script_texts or {}):
        return script_texts[script]
    if not scripts_dir:
        return None
    try:
        with open(os.path.join(scripts_dir, script), encoding="utf-8") as fh:
            return fh.read()
    except (OSError, ValueError):
        return None


def fixtures_dirs(script, scripts_dir, script_texts=None):
    """The fixture directories of verifier `script`: tests/<stem>/ plus every
    tests/<dir> its own text names, read from `scripts_dir` (main's copy of
    .github/scripts) or `script_texts` ({name: text}). A verifier whose text
    cannot be read may keep its fixtures anywhere, so all of tests/ counts as
    its fixtures (fail closed)."""
    stem = script[len("verify-"):-len(".py")]
    dirs = [TESTS_DIR + stem + "/"]
    text = _script_text(script, scripts_dir, script_texts)
    if text is None:
        return [TESTS_DIR]
    for pattern in _FIXTURE_REF_RES:
        dirs += [TESTS_DIR + name + "/" for name in pattern.findall(text)]
    return list(dict.fromkeys(dirs))


def weakens_for_gates(payload):
    """{gates: [managed-block entries], suite_workflow, suite_text, waiver_paths,
    scripts_dir, script_texts, files: [{path,status,patch}]} -> weakens()
    over each gate, combined; a recognised gate's fixtures are
    fixtures_dirs(). A gate whose script cannot be found, or a `step:` gate, is judged on the
    suite workflow alone (any `if:` / `continue-on-error:` change still counts),
    so an unrecognised gate is never silently waved through."""
    reasons = []
    for gate in payload.get("gates") or [None]:
        script = gate_script(payload.get("suite_text"), gate) if gate else None
        dirs = (fixtures_dirs(script, payload.get("scripts_dir"), payload.get("script_texts"))
                if script else [""])
        for fixtures_dir in dirs:
            result = weakens({
                "gate_script": ".github/scripts/" + script if script else "",
                "fixtures_dir": fixtures_dir,
                "waiver_paths": payload.get("waiver_paths") or [],
                "suite_workflow": payload.get("suite_workflow") or "",
                "files": payload.get("files") or [],
            })
            reasons += result["reasons"]
        if not script:
            # Unrecognised gate: any edit to a verifier or its fixtures counts.
            for entry in payload.get("files") or []:
                for path in (entry.get("path") or "", entry.get("previous_path") or ""):
                    if path.startswith(".github/scripts/verify-") or path.startswith(
                            ".github/scripts/tests/"):
                        reasons.append("unrecognised-gate:" + path)
    reasons = list(dict.fromkeys(reasons))
    return {"weakens": bool(reasons), "reasons": reasons}


def main():
    payload = json.load(sys.stdin)
    if len(sys.argv) > 1 and sys.argv[1] == "gates":
        print(json.dumps(weakens_for_gates(payload)))
    else:
        print(json.dumps(weakens(payload)))


if __name__ == "__main__":
    main()

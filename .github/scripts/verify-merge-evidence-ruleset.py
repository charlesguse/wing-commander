#!/usr/bin/env python3
"""Gate -- the shipped ruleset only describes enforcement and nothing applies it
(specs/147-merge-verdict-check, FR-015, FR-016, SC-007).

WHY THIS EXISTS
---------------
.github/rulesets/main-merge-evidence.json is the definition the owner may apply
to require the `wing-commander/merge-evidence` status on `main`. Applying it is
a repository setting and the owner's alone, so this gate fails when the file
stops matching the contract (it targets only `main`, requires a pull request
and the status context from wc_merge_evidence.STATUS_CONTEXT, names the posting
App by `integration_id`, has an empty bypass list and is `active`) and when
anything under .github/ could create a ruleset (a `rulesets` call). The
failing fixtures under fixtures/merge-evidence/ruleset/ keep each check honest.

    python3 .github/scripts/verify-merge-evidence-ruleset.py
"""
import json
import os
import re
import sys

SCRIPTS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPTS_DIR)
import wc_merge_evidence as wme  # noqa: E402

REPO_ROOT = os.path.dirname(os.path.dirname(SCRIPTS_DIR))
RULESET = os.path.join(REPO_ROOT, ".github", "rulesets", "main-merge-evidence.json")
FIXTURES = os.path.join(SCRIPTS_DIR, "fixtures", "merge-evidence", "ruleset")
# Fixture name -> the problem it must raise.
EXPECT = {"extra-branch.json": "only refs/heads/main", "missing-context.json": "required status",
          "bypass-actor.json": "bypass list", "inactive.json": "enforcement",
          "no-pull-request.json": "pull_request rule", "wrong-integration.json": "integration_id"}
# SC-007: a call that creates or edits a ruleset. A read (GET) is the audit's.
APPLY_RE = re.compile(r"(?:\brulesets\b[^\n]{0,80}(?:-X\s*(?:POST|PUT|PATCH|DELETE)|--method\s*(?:POST|PUT|PATCH|DELETE)"
                      r"|--input|-f\b|-F\b))|(?:(?:-X\s*(?:POST|PUT|PATCH|DELETE)|--method\s*(?:POST|PUT|PATCH|DELETE))"
                      r"[^\n]{0,80}\brulesets\b)|gh\s+ruleset|create_ruleset|rulesets/import")

failures = 0


def fail(message):
    global failures
    failures += 1
    print("::error::verify-merge-evidence-ruleset: {0}".format(message))


def ok(message):
    print("[ok] {0}".format(message))


def ruleset_problems(doc):
    """Every way `doc` departs from the contract."""
    problems = []
    if not isinstance(doc, dict):
        return ["the ruleset is not an object"]
    refs = ((doc.get("conditions") or {}).get("ref_name") or {})
    if refs.get("include") != ["refs/heads/main"] or refs.get("exclude") not in ([], None):
        problems.append("the ruleset must target only refs/heads/main, got include={0!r} exclude={1!r}".format(
            refs.get("include"), refs.get("exclude")))
    if doc.get("target") != "branch":
        problems.append("the ruleset's target is not `branch`")
    if doc.get("enforcement") != "active":
        problems.append("the ruleset's enforcement is {0!r}, not `active`".format(doc.get("enforcement")))
    if doc.get("bypass_actors") != []:
        problems.append("the ruleset's bypass list is not empty: {0!r}".format(doc.get("bypass_actors")))
    rules = {r.get("type"): r for r in doc.get("rules") or [] if isinstance(r, dict)}
    if "pull_request" not in rules:
        problems.append("the ruleset has no pull_request rule")
    checks = ((rules.get("required_status_checks") or {}).get("parameters") or {}).get("required_status_checks") or []
    if [c.get("context") for c in checks] != [wme.STATUS_CONTEXT]:
        problems.append("the required status checks are {0!r}, not exactly [{1!r}]".format(
            [c.get("context") for c in checks], wme.STATUS_CONTEXT))
    for check in checks:
        value = check.get("integration_id")
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            problems.append("a required status check has no integer integration_id (the posting App's id, "
                            "0 until the owner fills it in)")
    return problems


def check_real_ruleset():
    with open(RULESET, encoding="utf-8") as fh:
        found = ruleset_problems(json.load(fh))
    for line in found:
        fail(line)
    if not found:
        ok("the shipped ruleset targets only main, requires the status, and has no bypass")


def check_fixtures():
    for name, expect in sorted(EXPECT.items()):
        with open(os.path.join(FIXTURES, name), encoding="utf-8") as fh:
            found = ruleset_problems(json.load(fh))
        if not any(expect in line for line in found):
            fail("fixture {0}: wanted a problem naming {1!r}, got {2}".format(name, expect, found))
        else:
            ok("fixture {0}: caught".format(name))


def apply_calls(text):
    return [m.group(0) for m in APPLY_RE.finditer(text)]


def check_nothing_applies():
    """SC-007: no file under .github/ (workflows, scripts, actions) creates a ruleset."""
    own = os.path.basename(__file__)
    hits = []
    for root, dirs, files in os.walk(os.path.join(REPO_ROOT, ".github")):
        dirs[:] = [d for d in dirs if d not in ("fixtures", "tests", "__pycache__")]
        for name in files:
            if name == own or not name.endswith((".py", ".yml", ".yaml", ".sh", ".md")):
                continue
            path = os.path.join(root, name)
            with open(path, encoding="utf-8", errors="replace") as fh:
                for call in apply_calls(fh.read()):
                    hits.append("{0}: {1}".format(os.path.relpath(path, REPO_ROOT), call.strip()[:80]))
    for line in hits:
        fail("something under .github/ could create a ruleset: {0}".format(line))
    if not hits:
        ok("nothing under .github/ creates or edits a ruleset")
    planted = os.path.join(FIXTURES, "apply-call.txt")
    with open(planted, encoding="utf-8") as fh:
        if not apply_calls(fh.read()):
            fail("fixture apply-call.txt: the planted rulesets create call is not caught")
        else:
            ok("fixture apply-call.txt: caught")


def main():
    check_real_ruleset()
    check_fixtures()
    check_nothing_applies()
    if failures:
        print("verify-merge-evidence-ruleset: {0} problem(s)".format(failures))
        sys.exit(1)
    print("verify-merge-evidence-ruleset: ok")


if __name__ == "__main__":
    main()

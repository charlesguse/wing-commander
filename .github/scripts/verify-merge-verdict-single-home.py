#!/usr/bin/env python3
"""Gate -- the merge-evidence verdict is the one home of every merge condition
(specs/147-merge-verdict-check, FR-001, FR-002, FR-005, SC-002).

WHY THIS EXISTS
---------------
board_merge.py (the board loop's merge) and lifecycle_merge_preconditions.py
(the lifecycle review gate's merge) used to carry their own copies of the merge
conditions, so a rule could change in one place and not the other. They now
decide solely from wc_merge_evidence.fresh_verdict(), the switches excepted.
This gate fails when a merger stops reading the verdict, or when a copy of a
condition reappears in one: a def of the retired evaluators, a retired
condition name as a string literal outside a docstring, or a merger entry
point that does not call `fresh_verdict`.

The planted-copy fixtures under fixtures/merge-evidence/single-home/ must each
fail the same checks, so the gate cannot pass because it checks nothing.

    python3 .github/scripts/verify-merge-verdict-single-home.py
"""
import ast
import os
import sys

SCRIPTS_DIR = os.path.dirname(os.path.abspath(__file__))
FIXTURES_DIR = os.path.join(SCRIPTS_DIR, "fixtures", "merge-evidence", "single-home")

# What each merger may name besides its switches. Anything else that reads like
# a merge condition is a copy of the verdict's.
RETIRED_FUNCTIONS = ("evaluate_fix", "evaluate_bump")
RETIRED_NAMES = ("CONDITIONS_FIX", "CONDITIONS_BUMP")
CONDITION_LITERALS = frozenset((
    "snapshot_complete", "eligible_class", "attributed_to_auto_update", "decided_alert_register_untouched",
    "checks_green", "gate_suite_green", "review_converged", "backstop_holds", "verification_passed_at_head",
    "mergeable", "reviewed_at_this_head", "round_clean", "no_open_findings", "no_unresolved_human_review",
    "principle_x_names_register"))

# (file, the entry points that must call fresh_verdict (directly, or by the
# reader the caller passes in), the functions whose literals are checked).
MERGERS = (
    ("board_merge.py", (), None),
    ("lifecycle_merge_preconditions.py", ("evaluate",), ("evaluate", "decide_from_verdict")),
)

failures = 0


def fail(message):
    global failures
    failures += 1
    print("::error::verify-merge-verdict-single-home: {0}".format(message))


def ok(message):
    print("[ok] {0}".format(message))


def _docstring_nodes(tree):
    out = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            body = node.body
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) \
                    and isinstance(body[0].value.value, str):
                out.add(id(body[0].value))
    return out


def _calls(node, name):
    for sub in ast.walk(node):
        if isinstance(sub, ast.Call):
            func = sub.func
            if (isinstance(func, ast.Name) and func.id == name) or \
                    (isinstance(func, ast.Attribute) and func.attr == name):
                return True
    return False


def _mentions(node, name):
    return any((isinstance(n, ast.Name) and n.id == name) or (isinstance(n, ast.Attribute) and n.attr == name)
               or (isinstance(n, ast.arg) and n.arg == name) for n in ast.walk(node))


def problems_in(source, label, entry_points, literal_scope):
    """Every way `source` carries a merge condition of its own."""
    tree = ast.parse(source)
    problems = []
    functions = {n.name: n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    for name in RETIRED_FUNCTIONS:
        if name in functions:
            problems.append("{0} defines {1}(): a copy of the merge conditions".format(label, name))
    assigned = {t.id for n in ast.walk(tree) if isinstance(n, ast.Assign) for t in n.targets
                if isinstance(t, ast.Name)}
    for name in RETIRED_NAMES:
        if name in assigned:
            problems.append("{0} defines {1}: a copy of the merge condition names".format(label, name))
    skip = _docstring_nodes(tree)
    scopes = [tree] if literal_scope is None else [functions[n] for n in literal_scope if n in functions]
    for scope in scopes:
        for node in ast.walk(scope):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in skip \
                    and node.value in CONDITION_LITERALS:
                problems.append("{0} names the condition {1!r} outside a docstring (line {2})".format(
                    label, node.value, node.lineno))
    for name in entry_points:
        fn = functions.get(name)
        if fn is None:
            problems.append("{0} has no {1}()".format(label, name))
        elif not _mentions(fn, "fresh_verdict"):
            problems.append("{0}: {1}() does not read fresh_verdict()".format(label, name))
        elif _calls(fn, "evaluate_from_snapshot"):
            problems.append("{0}: {1}() still evaluates conditions of its own".format(label, name))
    return problems


def check_board_decide(source):
    tree = ast.parse(source)
    decide = next((n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "decide"), None)
    problems = []
    if decide is None:
        return ["board_merge.py has no decide()"]
    if not _mentions(decide, "fresh"):
        problems.append("board_merge.decide() does not read the fresh verdict")
    if "fresh_verdict" not in source:
        problems.append("board_merge.py never calls fresh_verdict() (the decide CLI reads the verdict)")
    return problems


def real_problems():
    out = []
    for name, entries, scope in MERGERS:
        path = os.path.join(SCRIPTS_DIR, name)
        with open(path, encoding="utf-8") as fh:
            source = fh.read()
        out += problems_in(source, name, entries, scope)
        if name == "board_merge.py":
            out += check_board_decide(source)
    return out


def check_real_files():
    found = real_problems()
    for line in found:
        fail(line)
    if not found:
        ok("board_merge.py and lifecycle_merge_preconditions.py decide solely from the fresh verdict")


def check_planted_fixtures():
    """Each fixture is a merger with a planted copy; the checks must name it."""
    cases = (("planted-board-merge.txt", "board_merge.py", (), None, "evaluate_fix"),
             ("planted-literal.txt", "board_merge.py", (), None, "checks_green"),
             ("planted-lifecycle.txt", "lifecycle_merge_preconditions.py", ("evaluate",),
              ("evaluate", "decide_from_verdict"), "does not read fresh_verdict"))
    for fixture, label, entries, scope, expect in cases:
        path = os.path.join(FIXTURES_DIR, fixture)
        if not os.path.isfile(path):
            fail("fixture {0} is missing".format(fixture))
            continue
        with open(path, encoding="utf-8") as fh:
            found = problems_in(fh.read(), label, entries, scope)
        if not any(expect in line for line in found):
            fail("fixture {0}: the planted copy is not caught (wanted a problem naming {1!r}, got {2})".format(
                fixture, expect, found))
        else:
            ok("fixture {0}: the planted copy is caught".format(fixture))


def main():
    check_real_files()
    check_planted_fixtures()
    if failures:
        print("verify-merge-verdict-single-home: {0} problem(s)".format(failures))
        sys.exit(1)
    print("verify-merge-verdict-single-home: ok")


if __name__ == "__main__":
    main()

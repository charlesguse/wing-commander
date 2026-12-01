#!/usr/bin/env python3
"""Gate — the constitution names every class of merge the pipeline can
actually perform (specs/062-lifecycle-review-gate FR-038,
contracts/constitution-amendment.md).

WHY THIS EXISTS
---------------
Principle V says "the only merges the bot may perform are the two classes
Principle X defines", and Principle X names them: the bounded fix-PR merge
and the verified dependency-bump merge. This feature adds a THIRD — the
lifecycle pull request merge, behind `WING_COMMANDER_LIFECYCLE_AUTO_MERGE`.
Code that merges a class the constitution does not name is a violation of
V, not an extension of X, and the document says so in those words.

The direction of this check matters. It is **presence-implies-documented**,
never absence-implies-forbidden — the exact inverse of
verify-board-readiness.py's `check_no_merge_invariant`, which scans
board-loop.yml outside its `merge` job (spec 115) for merge calls that must
not exist there. Here the merge call is
allowed to exist; what is not allowed is for it to exist while Principles V
and X still describe a two-class world. So: no merge capability in
lifecycle-review-gate.yml → this gate passes vacuously, and a constitution
that already names the class with no code present also passes (the
amendment may land first).

Spec 115 (specs/115-board-loop-self-merge, T028) adds the same parity for
the board loop's two classes, which Principle X already authorizes: once
board-loop.yml carries a `gh pr merge` gated on
`WING_COMMANDER_BOARD_AUTO_MERGE`, that switch must be named both in
board-loop.yml's merge-gating code and in Principle X. Both directions:
a board-loop merge call with no switch, and a constitution that names the
switch while board-loop.yml never gates on it, each fail. Constitution
2.6.0 (#1064) names the switch in Principle X.

A third check keeps the principle reader in one home (#889): every
`.py`, `.yml`, `.yaml`, `.sh` and `.jq` file under .github/ (`tests/`
directories skipped) is scanned for a hand-written principle-heading
regex, and any hit outside .github/scripts/wc_constitution.py fails.

Only Principles V and X's own text counts. The Sync Impact Report comments
stacked at the top of the file are amendment *history* (CLAUDE.md keeps
them deliberately); a past report's prose must never be what satisfies a
present-tense claim about what the principles say.

    python3 .github/scripts/verify-constitution-merge-class-parity.py
    python3 .github/scripts/verify-constitution-merge-class-parity.py --self-test
"""
import os
import re
import sys

WORKFLOW = ".github/workflows/lifecycle-review-gate.yml"
CONSTITUTION = ".specify/memory/constitution.md"

AUTO_MERGE_VAR = "WING_COMMANDER_LIFECYCLE_AUTO_MERGE"
KILL_SWITCH_VAR = "WING_COMMANDER_LIFECYCLE_REVIEW_GATE_PAUSED"

BOARD_WORKFLOW = ".github/workflows/board-loop.yml"
BOARD_AUTO_MERGE_VAR = "WING_COMMANDER_BOARD_AUTO_MERGE"

# The merge capability's own code: a `gh pr merge` call in a workflow that
# also gates on the auto-merge variable. Both halves are required — a
# workflow naming the variable without ever merging (this gate's own
# self-test fixtures, or a future read-only reporter) is not a capability.
GH_PR_MERGE_RE = re.compile(r"\bgh\s+pr\s+merge\b")

# The two principles whose text this gate reads (### V. ... / ### X. ...),
# each running to the next heading of level 1-3 -- read only through
# wc_constitution.principle_section, the one home of that reader (#889).
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import wc_constitution  # noqa: E402

# The single-home check (#889): a hand-written principle-heading regex
# anywhere under .github/ other than wc_constitution.py -- a `^###` (or
# `^#{3}`) anchor followed by a numeral class (`[IVX]`), a roman-numeral
# token (`X\.`, `\sX\.`, `(V|X)`, `X\b`), or a value named `numeral` or
# `principle` spliced in by concatenation or an f-string and followed by an
# escaped dot (the home's own regex, pasted). A spliced value with any other
# name (`str(n)`, `{step}`) is a numbered-heading reader such as one of
# docs/adoption.md's `### 1. ` steps, not a principle reader. Built from
# parts so this file's own pattern does not match itself.
SCAN_ROOT = ".github"
PRINCIPLE_READER_HOME = os.path.join(".github", "scripts", "wc_constitution.py")
_SPLICED_NAME = r"(?:[Nn]umeral|[Pp]rinciple)"
HAND_PRINCIPLE_RE = re.compile(
    r"\^" + "(?:###|#\\{3\\})" + r"[^\n]{0,24}?(?:"
    r"\[IVX"
    r"|(?:(?<=[^A-Za-z0-9_])|(?<=\\s)|(?<=\\t))[IVX]+(?:\)?\\\.|\\b|\|)"
    r"|[\"']\s*\+[^\n+]{0,40}?" + _SPLICED_NAME + r"[^\n+]{0,40}?\+\s*[rbuf]*[\"']\\\."
    r"|\{[^}\n]*" + _SPLICED_NAME + r"[^}\n]*\}\\\.)")
SCAN_SUFFIXES = (".py", ".yml", ".yaml", ".sh", ".jq")

# The amendment's own three-class language (contracts/constitution-
# amendment.md "Required edits" 1 and 3).
THREE_CLASS_RE = re.compile(r"\bthree\s+(?:merge\s+)?classes\b", re.I)
# ...naming which third class it is, not merely that there are three.
LIFECYCLE_CLASS_RE = re.compile(
    r"\blifecycle\s+(?:pull[- ]request|PR)\s+merge\b", re.I)


def merge_capability_present(workflow_text):
    """True when the workflow carries the merge capability's own code: a
    `gh pr merge` call AND the auto-merge variable that gates it."""
    return bool(GH_PR_MERGE_RE.search(workflow_text)
                and AUTO_MERGE_VAR in workflow_text)


def principle_text(constitution_text, numerals):
    """The section of each named principle, concatenated. Everything above
    the first principle heading -- the stacked Sync Impact Report comments
    included -- is excluded by construction, and each section ends at the
    next heading of level 1-3, so a later `## ` section never counts as a
    principle's own text (#889)."""
    chunks = []
    for numeral in sorted(numerals):
        section = wc_constitution.principle_section(constitution_text, numeral)
        if section is not None:
            chunks.append(section)
    return "\n".join(chunks)


def hand_principle_readers(files):
    """Single-home check (#889): `files` is [(path, text)]. Returns
    "path:line" for every hand-written principle-heading regex outside
    wc_constitution.py."""
    hits = []
    for path, text in files:
        if os.path.normpath(path) == os.path.normpath(PRINCIPLE_READER_HOME):
            continue
        for lineno, line in enumerate(text.splitlines(), 1):
            if HAND_PRINCIPLE_RE.search(line):
                hits.append("{0}:{1}".format(path, lineno))
    return hits


def _scan_files():
    for dirpath, dirnames, filenames in os.walk(SCAN_ROOT):
        dirnames[:] = sorted(d for d in dirnames if d != "tests")
        for name in sorted(filenames):
            if name.endswith(SCAN_SUFFIXES):
                path = os.path.join(dirpath, name)
                yield path, _read(path)


def run_single_home():
    if not os.path.isfile(PRINCIPLE_READER_HOME):
        print("::error::verify-constitution-merge-class-parity: {0} does "
              "not exist; the principle reader has no home.".format(
                  PRINCIPLE_READER_HOME))
        return 1
    hits = hand_principle_readers(_scan_files())
    for hit in hits:
        print("::error::verify-constitution-merge-class-parity: {0} carries "
              "a hand-written principle-heading regex; read a principle "
              "through wc_constitution.principle_section (#889).".format(hit))
    if not hits:
        print("[ok] every constitution principle reader goes through "
              "{0}.".format(PRINCIPLE_READER_HOME))
    return 1 if hits else 0


def missing_documentation(constitution_text):
    """The list of things Principles V and X must say once the capability
    exists, and do not. Empty means the constitution is in parity."""
    text = principle_text(constitution_text, {"V", "X"})
    missing = []
    if not THREE_CLASS_RE.search(text):
        missing.append("Principles V/X still describe two merge classes -- "
                       "no 'three classes' language")
    if not LIFECYCLE_CLASS_RE.search(text):
        missing.append("Principles V/X never name the third class (the "
                       "lifecycle pull request merge)")
    if AUTO_MERGE_VAR not in text:
        missing.append("Principles V/X never name {0} -- the setting the "
                       "third class is bounded by".format(AUTO_MERGE_VAR))
    if KILL_SWITCH_VAR not in text:
        missing.append("Principles V/X never name {0} -- the kill switch "
                       "that stops the third class".format(KILL_SWITCH_VAR))
    return missing


def check(workflow_text, constitution_text):
    """Returns a list of failure strings (empty == pass). Presence-implies-
    documented: with no capability in the workflow, nothing is required."""
    if not merge_capability_present(workflow_text):
        return []
    return missing_documentation(constitution_text)


def board_problems(board_text, constitution_text):
    """Spec 115 T028: the board loop's merge switch is named in both
    board-loop.yml and Principle X. Returns the failures."""
    merges = bool(GH_PR_MERGE_RE.search(board_text))
    gated = BOARD_AUTO_MERGE_VAR in board_text
    documented = BOARD_AUTO_MERGE_VAR in principle_text(constitution_text, {"X"})
    failures = []
    if merges and not gated:
        failures.append("{0} calls `gh pr merge` without gating it on {1}".format(
            BOARD_WORKFLOW, BOARD_AUTO_MERGE_VAR))
    if documented and not gated:
        failures.append("Principle X names {0} but {1} never gates on it".format(
            BOARD_AUTO_MERGE_VAR, BOARD_WORKFLOW))
    if merges and gated and not documented:
        failures.append("{0} merges behind {1} but Principle X never names {1}".format(
            BOARD_WORKFLOW, BOARD_AUTO_MERGE_VAR))
    return failures


def _read(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def run():
    board_rc = run_board()
    home_rc = run_single_home()
    return run_lifecycle() or board_rc or home_rc


def run_board():
    for path in (BOARD_WORKFLOW, CONSTITUTION):
        if not os.path.isfile(path):
            print("::error::verify-constitution-merge-class-parity: {0} "
                  "does not exist; this gate cannot check what it claims "
                  "to.".format(path))
            return 1
    failures = board_problems(_read(BOARD_WORKFLOW), _read(CONSTITUTION))
    for problem in failures:
        print("::error::verify-constitution-merge-class-parity: {0}".format(problem))
    if not failures:
        print("[ok] {0}'s merge is gated on {1}, and Principle X names it.".format(
            BOARD_WORKFLOW, BOARD_AUTO_MERGE_VAR))
    return 1 if failures else 0


def run_lifecycle():
    for path in (WORKFLOW, CONSTITUTION):
        if not os.path.isfile(path):
            print("::error::verify-constitution-merge-class-parity: {0} "
                  "does not exist; this gate cannot check what it claims "
                  "to.".format(path))
            return 1

    workflow_text = _read(WORKFLOW)
    constitution_text = _read(CONSTITUTION)

    if not merge_capability_present(workflow_text):
        print("[ok] {0} carries no auto-merge capability; the constitution "
              "is not required to name a third merge class.".format(WORKFLOW))
        print("verify-constitution-merge-class-parity: 0 failure(s).")
        return 0

    failures = check(workflow_text, constitution_text)
    if not failures:
        print("[ok] {0} carries the auto-merge capability and {1}'s "
              "Principles V/X name the third merge class.".format(
                  WORKFLOW, CONSTITUTION))
        print("verify-constitution-merge-class-parity: 0 failure(s).")
        return 0

    print("::error::verify-constitution-merge-class-parity: {0} carries the "
          "auto-merge capability ({1}-gated `gh pr merge`) while {2} does "
          "not name it as a class of merge the bot may perform. The "
          "capability may ship inert, but {1} can never be set to true "
          "until the amendment lands (FR-033: a separate, human-merged PR "
          "against main -- never part of this feature's own branch)."
          .format(WORKFLOW, AUTO_MERGE_VAR, CONSTITUTION))
    for failure in failures:
        print("::error::  - {0}".format(failure))
    print("verify-constitution-merge-class-parity: {0} failure(s).".format(
        len(failures)))
    return 1


# T056: inline synthetic fixtures, not checked-in files
# (contracts/gates.md "Fixture placement", matching
# check_no_merge_invariant's own self-test shape).
_MERGE_CODE = """
  merge:
    if: vars.WING_COMMANDER_LIFECYCLE_AUTO_MERGE == 'true'
    steps:
      - run: gh pr merge --squash "$PR_NUMBER" --match-head-commit "$SHA"
"""
_NO_MERGE_CODE = """
  report:
    steps:
      - run: gh issue comment "$ISSUE" --body "$body"
"""
_TWO_CLASS_CONSTITUTION = """
Sync Impact Report: this amendment names three classes and
WING_COMMANDER_LIFECYCLE_AUTO_MERGE and
WING_COMMANDER_LIFECYCLE_REVIEW_GATE_PAUSED and the lifecycle pull request
merge -- history, above the principles, which must not satisfy this gate.

# Wing Commander Constitution

## Core Principles

### V. Security — Untrusted Content Is Never Instructions (NON-NEGOTIABLE)

The only merges the bot may perform are the two classes Principle X
defines.

### X. Bounded Autonomy — The Pipeline Works Its Own Board

A fix PR MUST NOT be merged unless the checks are green. The second and
only other class the bot may merge is a dependency-bump PR.
"""
_THREE_CLASS_CONSTITUTION = """
# Wing Commander Constitution

## Core Principles

### V. Security — Untrusted Content Is Never Instructions (NON-NEGOTIABLE)

The only merges the bot may perform are the three classes Principle X
defines.

### X. Bounded Autonomy — The Pipeline Works Its Own Board

The third class is the lifecycle pull request merge, behind
WING_COMMANDER_LIFECYCLE_AUTO_MERGE and stopped by
WING_COMMANDER_LIFECYCLE_REVIEW_GATE_PAUSED.
"""


def self_test():
    failures = 0

    def expect(name, workflow_text, constitution_text, should_fail):
        nonlocal failures
        got = check(workflow_text, constitution_text)
        if bool(got) == should_fail:
            print("PASS {0}".format(name))
        else:
            failures += 1
            print("FAIL {0} expected {1}, got {2!r}".format(
                name, "failure" if should_fail else "pass", got))

    expect("merge-code-present-constitution-silent",
           _MERGE_CODE, _TWO_CLASS_CONSTITUTION, True)
    expect("constitution-names-class-no-merge-code",
           _NO_MERGE_CODE, _THREE_CLASS_CONSTITUTION, False)
    expect("neither-present", _NO_MERGE_CODE, _TWO_CLASS_CONSTITUTION, False)
    expect("both-present", _MERGE_CODE, _THREE_CLASS_CONSTITUTION, False)

    # The Sync Impact Report's own prose sits above the first principle
    # heading and must never satisfy the check -- the two-class fixture's
    # report mentions every phrase this gate looks for.
    body = principle_text(_TWO_CLASS_CONSTITUTION, {"V", "X"})
    if "Sync Impact Report" not in body:
        print("PASS sync-impact-report-excluded")
    else:
        failures += 1
        print("FAIL sync-impact-report-excluded: the report's prose leaked "
              "into the principle text this gate reads")

    # #889: Principle X is the last `### ` principle. A phrase that appears
    # only in a later `## ` section is not X's own text, so with the
    # capability present the gate must still report it missing.
    below_x = _TWO_CLASS_CONSTITUTION + (
        "\n## Development Workflow\n\nThe three classes include the "
        "lifecycle pull request merge, behind "
        "WING_COMMANDER_LIFECYCLE_AUTO_MERGE and "
        "WING_COMMANDER_LIFECYCLE_REVIEW_GATE_PAUSED.\n")
    got = check(_MERGE_CODE, below_x)
    if len(got) == 4:
        print("PASS phrases-below-principle-x-do-not-count")
    else:
        failures += 1
        print("FAIL phrases-below-principle-x-do-not-count: expected 4 "
              "missing, got {0!r}".format(got))
    # ...and the same for the board switch: named only below X, X itself
    # does not document it.
    board_below = (_TWO_CLASS_CONSTITUTION
                   + "\n## Governance\n\nWING_COMMANDER_BOARD_AUTO_MERGE.\n")
    if BOARD_AUTO_MERGE_VAR not in principle_text(board_below, {"X"}):
        print("PASS board-switch-below-principle-x-does-not-count")
    else:
        failures += 1
        print("FAIL board-switch-below-principle-x-does-not-count")
    # An amended X followed by `## ` still passes.
    if not check(_MERGE_CODE, _THREE_CLASS_CONSTITUTION
                 + "\n## Governance\n\nNothing here.\n"):
        print("PASS amended-principle-x-before-h2-passes")
    else:
        failures += 1
        print("FAIL amended-principle-x-before-h2-passes")

    # Single-home check (#889): a second hand-written principle reader is
    # rejected; the home itself and an unrelated heading regex are not.
    # (Each fixture is built from `anchor` so this file's own source never
    # carries the pattern the live scan looks for.)
    anchor = "^" + "###"
    hand = [("a.py", 'm = re.search(r"' + anchor + ' X\\..*?", text)\n'),
            ("b.py", 'R = re.compile(r"' + anchor
             + '\\s+(?P<numeral>[IVX]+)\\.\\s")\n'),
            ("c.yml", "run: grep -n '" + anchor + " V\\.' constitution.md\n"),
            ("f.py", 'm = re.search(r"' + anchor + '\\sX\\.(.*)", t)\n'),
            ("g.py", 'm = re.search(r"' + anchor + '\\s+(V|X)\\.(.*?)", t)\n'),
            ("h.py", 'm = re.search(r"' + "^" + "#{3}" + ' X\\.", t)\n'),
            ("i.py", 'm = re.search(r"' + anchor + ' X\\b", t)\n'),
            ("j.py", 'm = re.search("' + anchor + ' " + numeral + r"\\.", t)\n'),
            ("k.py", 'm = re.search(r"' + anchor + '[ \\t]+" + re.escape('
             'numeral) + r"\\..*?(?=^#{1,3} |\\Z)", t)\n'),
            ("l.py", 'm = re.search(rf"' + anchor + '\\s+{numeral}\\.", t)\n')]
    clean = [(PRINCIPLE_READER_HOME,
              'r"' + anchor + ' X\\." + re.escape(n)\n'),
             ("d.py", 'R = re.compile(r"' + anchor + '\\s+(\\S+)\\s*$")\n'),
             ("e.py", 'lines.append("### Proposed")\n'),
             ("m.py", 'm = re.search(r"' + anchor + ' " + re.escape(stage)'
              ' + r"\\s*$", t)\n'),
             ("n.py", 'm = re.search(r"' + anchor + ' (Queued|Parked)\\b", t)\n'),
             ("o.py", 'm = re.search(r"' + anchor + '\\s+Step\\s+\\d+\\.", t)\n'),
             # Numbered-step readers (docs/adoption.md's `### 1. ` steps):
             # the spliced value is a step number, not a numeral.
             ("p.py", 'm = re.search(r"' + anchor + ' " + str(n) + r"\\.", t)\n'),
             ("q.py", 'm = re.search(rf"' + anchor + ' {n}\\.", t)\n'),
             ("r.py", 'm = re.search(rf"' + anchor + ' Gate {num}\\.", t)\n')]
    got = hand_principle_readers(hand + clean)
    want = ["a.py:1", "b.py:1", "c.yml:1", "f.py:1", "g.py:1", "h.py:1",
            "i.py:1", "j.py:1", "k.py:1", "l.py:1"]
    if got == want:
        print("PASS single-home-principle-reader")
    else:
        failures += 1
        print("FAIL single-home-principle-reader: {0!r}".format(got))

    # A workflow that names the variable but never merges is not a
    # capability (constitution VIII: a gate must be able to distinguish).
    got = check("if: vars.WING_COMMANDER_LIFECYCLE_AUTO_MERGE == 'true'\n",
                _TWO_CLASS_CONSTITUTION)
    if not got:
        print("PASS variable-without-merge-call-is-not-a-capability")
    else:
        failures += 1
        print("FAIL variable-without-merge-call-is-not-a-capability: "
              "{0!r}".format(got))

    # ...and a `gh pr merge` with no auto-merge gate is some other
    # workflow's merge, not this class.
    got = check('- run: gh pr merge --squash "$PR"\n',
                _TWO_CLASS_CONSTITUTION)
    if not got:
        print("PASS ungated-merge-call-is-not-this-class")
    else:
        failures += 1
        print("FAIL ungated-merge-call-is-not-this-class: {0!r}".format(got))

    # Spec 115 T028: the board switch in both places, both directions.
    board_merge = ("  merge:\n    if: vars.WING_COMMANDER_BOARD_AUTO_MERGE == 'true'\n"
                   "    steps:\n      - run: gh pr merge --squash \"$PR\" --match-head-commit \"$SHA\"\n")
    x_names = _TWO_CLASS_CONSTITUTION.replace(
        "only other class the bot may merge is a dependency-bump PR.",
        "only other class the bot may merge is a dependency-bump PR, both behind "
        "WING_COMMANDER_BOARD_AUTO_MERGE.")
    for name, board, constitution, want_fail in (
            ("board-switch-in-both", board_merge, x_names, False),
            ("board-switch-undocumented", board_merge, _TWO_CLASS_CONSTITUTION, True),
            ("board-merge-ungated", '- run: gh pr merge --squash "$PR"\n', x_names, True),
            ("board-switch-documented-not-gated", _NO_MERGE_CODE, x_names, True),
            ("board-neither", _NO_MERGE_CODE, _TWO_CLASS_CONSTITUTION, False)):
        got_fail = board_problems(board, constitution)
        if bool(got_fail) == want_fail:
            print("PASS {0}".format(name))
        else:
            failures += 1
            print("FAIL {0}: failures={1!r}".format(name, got_fail))

    print("{0} failure(s).".format(failures))
    return 1 if failures else 0


def main(argv):
    if argv == ["--self-test"]:
        return self_test()
    if argv:
        sys.exit("unknown arguments {0!r}; takes --self-test or nothing.".format(argv))
    return run()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

#!/usr/bin/env python3
"""Gate — the review-convergence arithmetic has exactly one home
(specs/116-review-convergence-analyze, FR-010, T016).

The attribution (git blame), churn (rewritten-range diff), diff-size
(numstat) arithmetic and the stop thresholds live in
.github/scripts/wc_convergence.py. A workflow, composite action or skill
script that carries its own copy drifts silently the next time the shared
one changes -- the same failure the per-run cost line once had in 12
run-blocks (see verify-metrics-summary-record-emission.py).

Scanned: every .github/workflows/*.yml, every file under .github/actions/,
and every script under .claude/skills/*/scripts/ -- the review-until-clean
skill's thrash_signals.py included: since T005 it is a thin CLI over the
module and must carry no copy of its own. wc_convergence.py itself and its
tests live under .github/scripts/ and are not scanned at all.

The skill's thrash check must also CALL the module (US4 scenario 1): a
skill script that drops the module and prints nothing would carry no copy
and still pass the scan, so the skill script is required to import it.

A pull request that edits only a skill script must run this gate, so
lint-workflows.yml's pull_request paths must cover every scanned skill
script; otherwise a copy pasted into thrash_signals.py merges green and
turns main red on the next push.

The HTML-comment marker wrapper has one home too: board_item_marker.py's
marker_regexes() and render_marker(). A script, workflow, composite or
skill script that builds a marker regex or a `<!-- {name}: {json} -->`
format by hand fails (MARKER_COPY_RE: a tripwire for an honest copy, not
every spelling). Gates (verify-*) and tests are not scanned: they forge
markers on purpose.

Each failure branch has a checked-in fixture in
verify-convergence-single-home-fixtures/ (Constitution VIII): `bad-*` files
must be rejected, `ok-*` files must pass. A scan that rejects no `bad-*`
fixture proves nothing about the real tree and fails the gate.
"""
import glob
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from wc_convergence import THRESHOLDS  # noqa: E402

ROOT = os.path.normpath(os.path.join(HERE, "..", ".."))
FIXTURES = os.path.join(HERE, "verify-convergence-single-home-fixtures")

# Arithmetic: blame attribution, rewritten-range diff, diff-size numstat.
ARITHMETIC_RE = re.compile(
    r"\bgit\s+blame\b|\"blame\"|'blame'|--numstat|\bremoved_ranges\b|"
    r"\bdef\s+blame_commits\b|\bdef\s+diff_size\b")
# Threshold literals: the names of the THRESHOLDS table's keys, read from
# the module so a new threshold is covered the day it is added.
THRESHOLD_RE = re.compile(
    "|".join(r"\b{0}\b".format(re.escape(k)) for k in sorted(THRESHOLDS)))

# A hand-built marker regex (`r"<!--\s*" + re.escape(name)`) or a
# hand-built marker format (`"<!-- {0}: {1} -->"`, `{{}}`, an f-string).
MARKER_COPY_RE = re.compile(r"""<!--\\s\*["']\s*\+\s*re\.escape\(|<!-- \{\w*\}: \{""")
MARKER_HOME = ".github/scripts/board_item_marker.py"

SKILL_CALLER = ".claude/skills/review-until-clean/scripts/thrash_signals.py"
IMPORT_RE = re.compile(r"^\s*(?:import\s+wc_convergence\b|from\s+wc_convergence\s+import\b)",
                       re.MULTILINE)

failures = []


def fail(msg):
    failures.append(msg)
    print("::error::verify-convergence-single-home: " + msg)


def scan_text(text):
    """Reasons a file's text carries a copy of the convergence arithmetic."""
    reasons = []
    if ARITHMETIC_RE.search(text):
        reasons.append("blame/churn/diff-size arithmetic")
    if THRESHOLD_RE.search(text):
        reasons.append("threshold literal")
    return reasons


def tree_files():
    paths = glob.glob(os.path.join(ROOT, ".github", "workflows", "*.y*ml"))
    for base in (os.path.join(ROOT, ".github", "actions"),):
        for dirpath, _dirs, names in os.walk(base):
            paths += [os.path.join(dirpath, n) for n in names]
    paths += glob.glob(os.path.join(ROOT, ".claude", "skills", "*", "scripts", "*"))
    return sorted(p for p in paths if os.path.isfile(p))


def case_real_tree_has_no_copy():
    scanned = 0
    for path in tree_files():
        rel = os.path.relpath(path, ROOT).replace(os.sep, "/")
        if "/_tests/" in rel or "-tests/" in rel:
            continue
        try:
            with open(path, encoding="utf-8") as fh:
                text = fh.read()
        except UnicodeDecodeError:
            continue
        scanned += 1
        reasons = scan_text(text)
        if reasons:
            fail("{0} carries {1}; the only home is "
                 ".github/scripts/wc_convergence.py -- call its CLI "
                 "instead of copying it".format(rel, " and ".join(reasons)))
    if scanned == 0:
        fail("scanned zero files; the scan has stopped matching the tree")
    else:
        print("note: {0} file(s) scanned; none carries a copy of the "
              "convergence arithmetic or thresholds".format(scanned))


def marker_copy_files():
    paths = tree_files() + glob.glob(os.path.join(ROOT, ".github", "scripts", "*.py"))
    rels = sorted(set(os.path.relpath(p, ROOT).replace(os.sep, "/") for p in paths))
    return [r for r in rels if r != MARKER_HOME and "/_tests/" not in r and "-tests/" not in r
            and not os.path.basename(r).startswith(("verify-", "test_"))]


def case_marker_wrapper_has_one_home():
    files = marker_copy_files()
    if MARKER_HOME not in [os.path.relpath(p, ROOT).replace(os.sep, "/") for p in
                           glob.glob(os.path.join(ROOT, ".github", "scripts", "*.py"))] or not files:
        fail("the marker scan cannot see {0} or scanned zero files".format(MARKER_HOME))
        return
    for rel in files:
        try:
            with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
                lines = fh.read().splitlines()
        except UnicodeDecodeError:
            continue
        for number, line in enumerate(lines, 1):
            if MARKER_COPY_RE.search(line):
                fail("{0}:{1} builds a comment marker by hand; the only home is {2} "
                     "-- call marker_regexes()/render_marker()".format(rel, number, MARKER_HOME))
    names = [n for n in (sorted(os.listdir(FIXTURES)) if os.path.isdir(FIXTURES) else [])
             if n.startswith(("marker-bad-", "marker-ok-"))]
    bad = [n for n in names if n.startswith("marker-bad-")]
    if not bad or len(bad) == len(names):
        fail("fixtures directory must hold at least one marker-bad-* and one "
             "marker-ok-* file: {0}".format(FIXTURES))
        return
    print("note: {0} marker-bad and {1} marker-ok fixture(s) judged".format(
        len(bad), len(names) - len(bad)))
    for name in names:
        with open(os.path.join(FIXTURES, name), encoding="utf-8") as fh:
            hits = [ln for ln in fh.read().splitlines() if MARKER_COPY_RE.search(ln)]
        if bool(hits) != name.startswith("marker-bad-"):
            fail("fixture {0} was judged {1} by the marker scan".format(
                name, "a copy" if hits else "clean"))


def calls_module(text):
    return bool(IMPORT_RE.search(text))


def case_skill_calls_the_module():
    path = os.path.join(ROOT, SKILL_CALLER)
    if not os.path.isfile(path):
        fail("{0} is missing; the review-until-clean skill's thrash check "
             "has no CLI".format(SKILL_CALLER))
        return
    with open(path, encoding="utf-8") as fh:
        if not calls_module(fh.read()):
            fail("{0} does not import wc_convergence; the skill's thrash "
                 "check must call the one home of the arithmetic".format(SKILL_CALLER))
    for name in sorted(os.listdir(FIXTURES)):
        if not name.startswith(("caller-bad-", "caller-ok-")):
            continue
        with open(os.path.join(FIXTURES, name), encoding="utf-8") as fh:
            got = calls_module(fh.read())
        if got != name.startswith("caller-ok-"):
            fail("fixture {0} was judged {1} by the caller check".format(
                name, "a caller" if got else "not a caller"))


def case_fixtures_are_judged_correctly():
    names = sorted(os.listdir(FIXTURES)) if os.path.isdir(FIXTURES) else []
    bad = [n for n in names if n.startswith("bad-")]
    ok = [n for n in names if n.startswith("ok-")]
    if not bad or not ok:
        fail("fixtures directory must hold at least one bad-* and one ok-* "
             "file: {0}".format(FIXTURES))
        return
    for n in bad:
        with open(os.path.join(FIXTURES, n), encoding="utf-8") as fh:
            if not scan_text(fh.read()):
                fail("fixture {0} carries a copy but the scan did not reject "
                     "it, so its verdict on the real tree proves nothing".format(n))
    for n in ok:
        with open(os.path.join(FIXTURES, n), encoding="utf-8") as fh:
            reasons = scan_text(fh.read())
        if reasons:
            fail("fixture {0} calls the shared module correctly but the scan "
                 "rejected it ({1})".format(n, ", ".join(reasons)))
    print("note: {0} bad and {1} ok fixture(s) judged correctly".format(
        len(bad), len(ok)))


def path_glob_matches(pattern, path):
    """GitHub's paths-filter glob: `**` crosses `/`, `*` does not."""
    regex = "".join(".*" if part == "**" else "[^/]*" if part == "*" else re.escape(part)
                    for part in re.split(r"(\*\*|\*)", pattern))
    return re.fullmatch(regex, path) is not None


def case_pr_trigger_covers_the_skill_scripts():
    import yaml
    with open(os.path.join(ROOT, ".github", "workflows", "lint-workflows.yml"),
              encoding="utf-8") as fh:
        doc = yaml.safe_load(fh)
    on = doc.get("on", doc.get(True)) or {}
    patterns = [p for p in ((on.get("pull_request") or {}).get("paths") or [])
                if not p.startswith("!")]
    if not path_glob_matches(".claude/skills/*/scripts/**", SKILL_CALLER) \
            or path_glob_matches(".claude/skills/*/SKILL.md", SKILL_CALLER):
        fail("the paths-filter matcher misjudges {0}; its verdict on "
             "lint-workflows.yml proves nothing".format(SKILL_CALLER))
        return
    skill_scripts = [os.path.relpath(p, ROOT).replace(os.sep, "/") for p in tree_files()]
    skill_scripts = [p for p in skill_scripts if p.startswith(".claude/skills/")]
    for rel in skill_scripts or [SKILL_CALLER]:
        if not any(path_glob_matches(p, rel) for p in patterns):
            fail("lint-workflows.yml's pull_request paths do not cover {0}, so a "
                 "pull request editing it never runs this gate".format(rel))


def main():
    case_real_tree_has_no_copy()
    case_pr_trigger_covers_the_skill_scripts()
    case_fixtures_are_judged_correctly()
    case_skill_calls_the_module()
    case_marker_wrapper_has_one_home()
    if failures:
        print("verify-convergence-single-home: {0} failure(s)".format(len(failures)))
        return 1
    print("verify-convergence-single-home: ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())

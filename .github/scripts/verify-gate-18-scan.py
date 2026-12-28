#!/usr/bin/env python3
"""Gate 18 - every paginated read is safe by construction.

Under `--paginate`, `gh api` applies whatever `--jq` filter it is given to
EACH page separately and concatenates the raw outputs; it does not slurp
first. A filter that collects results into an array (`--jq '[...]'`), or no
`--jq` at all, therefore resolves to page-shaped garbage the moment a read
passes its first page - silently (spec 036, issue #182).

What a safe filter prints is one JSON value a line, and a Python reader can
still break it: str.splitlines() also splits at U+2028, U+2029 and U+0085,
which JSON allows raw inside a string. Changed files holding a U+2028
stopped the merge evidence audit from 2026-12-21. wc_json_lines.parse() is the
one home for that read, and a script that parses each line of a
.splitlines() as JSON fails here.

This is the repository-wide scan. `verify-gate-18.py` is its self-test, and
the two answer different questions: this one asks whether the tree is clean,
that one asks whether the detector can still detect. Both are needed, and a
green self-test on a broken tree is not a contradiction - it is the reason
they are separate files.

WHY THIS IS A FILE
------------------
It used to be an inline `python3 - <<'PYEOF'` heredoc in
lint-workflows.yml. wc_gate_registry's convention is mechanical and
file-based - `.github/scripts/verify-*.py` is a check - so a heredoc matched
nothing: `run-local-gates.py` could not reach it and `verify-gate-wiring.py`
did not know it existed. It ran in CI and only in CI.

The cost was not hypothetical. specs/036's T024 mutation drill says to break
`watchdog.yml`, run `run-local-gates.py`, and confirm Gate 18 fails naming
the offending line. Run as written against a deliberately broken tree, it
reported all green - the only Gate 18 piece the runner could reach was the
self-test, which is green on a broken repository by design. A drill whose
command cannot fail is worth less than no drill, because performing it
produces evidence of the wrong thing (#213).

Usage: python3 .github/scripts/verify-gate-18-scan.py
"""
import ast, glob, os, re, sys, warnings, yaml

EXCLUDE_DIR = ".wing-commander-pipeline"

# Directories the checked-in-script sweep walks past deliberately, not by
# accident of `glob`'s dot-directory skip (that accident is #480 — this
# list is what replaces it now that the sweep can see dot-directories at
# all). `.github/`, `.specify/scripts/`, and `.claude/hooks|skills/` are
# NOT here: every one of them is a tracked, maintained part of this
# repository (`.specify/scripts/bash/*.sh` is granted directly to agents in
# stage tool-lists; `.claude/skills/*/scripts/*.py` back the review skills
# this very CLAUDE.md requires), so an unsafe paginated read under any of
# them is exactly what Gate 18 exists to catch.
SCRIPT_SWEEP_EXCLUDE_DIRS = (
    EXCLUDE_DIR,   # a nested pipeline checkout, not part of this tree
    ".git",        # VCS internals, never a checked-in script
    ".claude/worktrees",  # gitignored nested worktree checkouts (see
                          # .gitignore) — scanning one re-scans whatever
                          # branch it holds under this repo's own findings
)
GH_INVOKE_RE = re.compile(r'\bgh\s+api\b.*?--paginate\b')
JQ_ARG_RE = re.compile(
    r"--jq\s+'((?:[^'\\]|\\.)*)'|--jq\s+\"((?:[^\"\\]|\\.)*)\"")
EXEMPT_RE = re.compile(r'wc-pagination-exempt:\s*\S')
CORRECT_FORM = ('gh api "<path>" --paginate --jq '
                '\'.[] | <per-item filter>\' | jq -s \'.\'')


def check_line(line):
    """None if not a --paginate call; else (ok, rule)."""
    if not GH_INVOKE_RE.search(line):
        return None
    m = JQ_ARG_RE.search(line)
    if m is None:
        if "--jq" in line:
            return True, None       # unparseable form: do not guess
        return False, "no-filter"
    expr = (m.group(1) if m.group(1) is not None else m.group(2)).strip()
    if expr.startswith("["):
        return False, "array-collecting"
    return True, None


def is_exempt(lines, idx):
    for i in (idx, idx - 1):
        if 0 <= i < len(lines) and EXEMPT_RE.search(lines[i]):
            return True
    return False


def logical_lines(lines):
    """Join backslash-continued physical lines into one logical
    line each, keyed by the FIRST physical line's index. A
    `gh api ... --paginate \\` call whose `--jq` argument is on a
    continuation line (intake.yml, Gate 1's own workflow-listing
    read) must be judged as one command, or the continuation's
    `--jq` is invisible to a per-line scanner and every such
    legitimate call misreports as a false no-filter failure."""
    i, n = 0, len(lines)
    while i < n:
        first = i
        parts = [lines[i]]
        while parts[-1].rstrip().endswith("\\") and i + 1 < n:
            i += 1
            parts.append(lines[i])
        joined = " ".join(p.rstrip().rstrip("\\").rstrip() for p in parts)
        yield joined, first
        i += 1


def scan(path, lines, offset, failures):
    for line, i in logical_lines(lines):
        verdict = check_line(line)
        if verdict is None:
            continue
        ok, rule = verdict
        if ok or is_exempt(lines, i):
            continue
        failures.append(
            f"::error file={path},line={offset + i + 1}::Gate 18: "
            f"this --paginate `gh api` call ({rule}) does not emit "
            f"one JSON value per line, so it resolves to "
            f"page-shaped garbage past the first page. Rewrite it "
            f"as `{CORRECT_FORM}`, or if this read must genuinely "
            f"produce one array per page, add a same-line or "
            f"immediately-preceding `# wc-pagination-exempt: "
            f"<reason>` comment.")


def json_line_readers(tree):
    """The line of every loop or comprehension over a `.splitlines()` that
    gives the line itself to `json.loads`."""
    for node in ast.walk(tree):
        if isinstance(node, (ast.For, ast.AsyncFor)):
            loops, body = [node], node.body
        elif isinstance(node, (ast.ListComp, ast.SetComp, ast.GeneratorExp, ast.DictComp)):
            loops, body = node.generators, [node]
        else:
            continue
        for loop in loops:
            if not any(isinstance(n, ast.Attribute) and n.attr == "splitlines" for n in ast.walk(loop.iter)):
                continue
            names = {n.id for n in ast.walk(loop.target) if isinstance(n, ast.Name)}
            for call in (n for part in body for n in ast.walk(part) if isinstance(n, ast.Call) and n.args):
                arg = call.args[0]
                if (isinstance(arg, ast.Call) and isinstance(arg.func, ast.Attribute)
                        and arg.func.attr in ("strip", "lstrip", "rstrip")):
                    arg = arg.func.value  # still the whole line
                if (isinstance(call.func, ast.Attribute) and call.func.attr == "loads"
                        and isinstance(arg, ast.Name) and arg.id in names):
                    yield call.lineno


def scan_readers(path, source, failures):
    lines = source.split("\n")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")  # a docstring's `\w` is not this gate's business
            tree = ast.parse(source, path)
    except SyntaxError:
        return  # broken on purpose (a fixture), or a script that cannot run at all
    for number in sorted(set(json_line_readers(tree))):
        if not is_exempt(lines, number - 1):
            failures.append(
                f"::error file={path},line={number}::Gate 18: this read parses each line of "
                f"a splitlines() as JSON (json-splitlines). splitlines() also breaks at U+2028, "
                f"U+2029 and U+0085, which JSON allows raw inside a string. Use "
                f"`wc_json_lines.parse(text)`, or add a same-line or immediately-preceding "
                f"`# wc-pagination-exempt: <reason>` comment.")


def posix(path):
    """A repo-relative path with forward slashes, whatever glob returned.

    On Windows `glob.glob` emits the platform separator for every component
    it expands, so the workflow/composite sweep below reported
    `.github/actions\\wing-commander-callout\\action.yml`. The `**/*.sh|py`
    sweep already normalised, and the two disagreeing is worse than either:
    a maintainer's local run and CI print different file= locations for the
    same defect, and anything matching on a path (this gate's own self-test
    included) sees one form and not the other. Both sweeps go through here.
    """
    return path.replace(os.sep, "/")


def find_run_blocks(path):
    with open(path, encoding="utf-8") as fh:
        raw = fh.read()
    raw_lines = raw.splitlines()
    try:
        doc = yaml.safe_load(raw) or {}
    except yaml.YAMLError:
        return
    if not isinstance(doc, dict):
        return
    steps = []
    jobs = doc.get("jobs")
    if isinstance(jobs, dict):
        for job in jobs.values():
            if isinstance(job, dict):
                steps.extend(job.get("steps") or [])
    runs_block = doc.get("runs")
    if isinstance(runs_block, dict):
        steps.extend(runs_block.get("steps") or [])
    cursor = 0
    for step in steps:
        if not isinstance(step, dict):
            continue
        run = step.get("run")
        if not run:
            continue
        run = str(run)
        inner = run.splitlines()
        anchor_idx = next((i for i, l in enumerate(inner) if l.strip()), None)
        if anchor_idx is None:
            continue
        anchor_text = inner[anchor_idx].strip()
        found = next((i for i in range(cursor, len(raw_lines))
                     if raw_lines[i].strip() == anchor_text), None)
        if found is None:
            found = next((i for i in range(len(raw_lines))
                         if raw_lines[i].strip() == anchor_text), None)
        if found is None:
            continue
        first_line_no = found - anchor_idx + 1
        cursor = found + 1
        yield inner, first_line_no - 1


LINT_WORKFLOW = ".github/workflows/lint-workflows.yml"

# Without this, running from anywhere but the repository root makes the
# workflow and action globs below match nothing while the `**/*.py` sweep
# still matches whatever happens to be under the cwd, so the scan reports
# "scanned every workflow, composite action, and checked-in script; 0
# failure(s)" having scanned none of them - a pass it did not earn, and the
# same shape as #213 in the very file #213 created. The globs are relative
# by design (failure lines must be repo-relative for `::error file=` to
# resolve), so the cwd is load-bearing and has to be asserted, not assumed.
#
# `--fixture-root` exists because verify-gate-18.py drives THIS scan against
# synthetic trees, and two of its thirteen fixtures deliberately contain no
# .github/workflows/ at all (a composite action alone; a bare scripts/*.sh)
# - the reach-beyond-workflows coverage that is the point of those cases.
# No content heuristic can tell such a tree from a wrong cwd, so the caller
# that knows has to say so. Production never passes it: CI and
# run-local-gates.py both invoke this bare, which is the guarded path.
if "--fixture-root" not in sys.argv and not os.path.isfile(LINT_WORKFLOW):
    sys.exit(f"::error::run this from the repository root; {LINT_WORKFLOW} not found.")

failures = []
for path in sorted(glob.glob(".github/workflows/*.yml")
                   + glob.glob(".github/workflows/*.yaml")
                   + glob.glob(".github/actions/**/action.yml", recursive=True)
                   + glob.glob(".github/actions/**/action.yaml", recursive=True)):
    for inner_lines, offset in find_run_blocks(path):
        scan(posix(path), inner_lines, offset, failures)

# include_hidden=True (3.11+) is required: plain `**` never descends into a
# dot-directory, and every checked-in script in this repository lives under
# one (.github/, .specify/scripts/, .claude/hooks|skills/) — see #480. Naming
# ".github/**/*.py" etc. instead would silently miss the same class of
# script the next time one is added under a different dot-directory (this
# repository already has three); the exclude list above is where "don't
# scan this" belongs, deliberately, not the include pattern.
script_paths = sorted(set(
    glob.glob("**/*.sh", recursive=True, include_hidden=True)
    + glob.glob("**/*.py", recursive=True, include_hidden=True)))
script_paths = [p for p in script_paths if not any(
    posix(p) == d or posix(p).startswith(d + "/")
    for d in SCRIPT_SWEEP_EXCLUDE_DIRS)]

# A sweep that matches 0 files is not "a repository with no scripts" - this
# repository has over a hundred, all under dot-directories. It is the exact
# failure shape #480 filed: the include pattern silently stopped reaching
# them and the gate went on reporting a clean scan of nothing. Fail loudly
# instead of printing a trustworthy-looking "0 failure(s)". Skipped under
# --fixture-root: several of verify-gate-18.py's synthetic trees
# deliberately contain no checked-in script at all (composite-action-only,
# workflow-only fixtures), and that absence is the coverage those cases are
# for, not a regression of this guard.
if "--fixture-root" not in sys.argv and not script_paths:
    sys.exit(
        "::error::Gate 18's checked-in-script sweep (`**/*.sh` / `**/*.py`, "
        "include_hidden=True) matched 0 files. Every checked-in script in "
        "this repository lives under a dot-directory, so this means the "
        "sweep is broken again (#480), not that the repository has no "
        "scripts. Fix discovery before trusting the rest of this gate.")

for path in script_paths:
    norm = posix(path)
    with open(path, encoding="utf-8") as fh:
        source = fh.read()
    scan(norm, source.splitlines(), 0, failures)
    if norm.endswith(".py"):
        scan_readers(norm, source, failures)

for f in failures:
    print(f)
print(f"Gate 18: scanned every workflow, composite action, and "
      f"checked-in script; {len(failures)} failure(s).")
sys.exit(1 if failures else 0)

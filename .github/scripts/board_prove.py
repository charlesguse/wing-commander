#!/usr/bin/env python3
"""Board loop prove-step decision (specs/057-autonomous-board-loop,
contracts/prove-step.md, research.md D15).

WHY THIS EXISTS
---------------
A merged fix that changed behaviour running only inside Actions must be
re-driven and proven before its issue closes (FR-041); a merge that
changed nothing but docs/specs, or only a gate script the merged PR's own
required checks already re-executed, proves nothing a fresh dispatch would
add. This is a deterministic, path-based rule (Principle IX) -- never an
agent's guess.
"""
import ast
import fnmatch
import os
import re
import sys
import warnings

import json
import yaml
from collections import namedtuple

# Top level, not inside _composite_files(): the per-job scan reads only a
# module's module-level imports (_script_import_graph()), and board-loop's
# prove job must reach this module.
from wc_repo_files import repo_files
# Top level for the same reason: a workflow's step bodies that moved into
# step scripts (board-loop.yml's select job) are scanned back in place, so
# the helpers they call still reach the workflow, and the step script
# itself is an edge of the workflow (and job) that runs it.
from wc_workflow_step_scripts import STEP_SCRIPT_DIR, read_workflow_text, step_script_calls

# One definition of a waiver row, shared by verify-board-prove.py and
# verify-proof-list.py (tables are passed to checks as parameters, Gate 124).
Exemption = namedtuple("Exemption", "reason issue permanent permanent_reason decided_by",
                       defaults=(False, None, ()))

DOCS_ONLY_GLOBS = ("docs/**", "specs/**")
VERIFY_SCRIPT_GLOB = ".github/scripts/verify-*.py"
SCRIPTS_DIR = ".github/scripts"
RUN_NAME_ATTEMPT_TOKEN_RE = re.compile(r"^run-name:.*inputs\.attempt-token", re.MULTILINE)
# A reference is a whole path, never a substring of a longer one (#1161):
# no word/hyphen character may precede the `.github` root (`x.github/...`),
# and a workflow path may not run on into a longer name (`foo.yml.bak`,
# `foo.ymlx`); a sentence-ending `.` after it is still fine.
WORKFLOW_REF_RE = re.compile(
    r"(?<![\w-])\.github/workflows/[A-Za-z0-9._-]+\.ya?ml(?![A-Za-z0-9_-]|\.[A-Za-z0-9])")
COMPOSITE_REF_RE = re.compile(r"(?<![\w-])\.github/actions/[A-Za-z0-9._-]+")
# research.md D5: the module-loading idiom most board helpers are actually
# loaded by (e.g. board-loop.yml's own `sys.path.insert(0, ".github/scripts")`
# + `from board_prove import ...`); single- and double-quoted forms both
# appear in the tree. The fix/review/readiness jobs load helpers from the
# Gate 98 pristine snapshot instead (#583) --
# `sys.path.insert(0, os.path.join(os.environ["RUNNER_TEMP"], "wc-pristine",
# "scripts"))` -- so that idiom counts too, or every board_*.py helper those
# three jobs import (e.g. board_readiness.py) would resolve to no job at all.
# A composite action's own `run:` step may instead resolve scripts relative
# to its own trusted directory -- `sys.path.insert(0, os.path.join(
# os.environ["GITHUB_ACTION_PATH"], "..", "..", "scripts"))`
# (specs/097-recorded-stop-point, maintainer review fold leg-0) -- so that
# idiom counts too, or wing-commander-board-stop-check's own
# board_spec_request_body import would resolve to no job at all.
SYS_PATH_SCRIPTS_RE = re.compile(
    r"""sys\.path\.insert\(\s*0\s*,\s*['"]\.github/scripts['"]\s*\)"""
    r"""|sys\.path\.insert\(\s*0\s*,\s*os\.path\.join\(\s*os\.environ\[['"]RUNNER_TEMP['"]\]\s*,"""
    r"""\s*['"]wc-pristine['"]\s*,\s*['"]scripts['"]\s*\)\s*\)"""
    r"""|sys\.path\.insert\(\s*0\s*,\s*os\.path\.join\(\s*os\.environ\[['"]GITHUB_ACTION_PATH['"]\]\s*,"""
    r"""\s*['"]\.\.['"]\s*,\s*['"]\.\.['"]\s*,\s*['"]scripts['"]\s*\)\s*\)""")
SCRIPT_IMPORT_RE = re.compile(r"^\s*(?:from (\w+) import|import (\w+))\b", re.MULTILINE)
# A bare script path (e.g. `python3 .github/scripts/board_stand_down.py`) --
# unambiguous regardless of import style, so it needs no sys.path.insert
# guard. specs/097-recorded-stop-point T007/D8: a composite's own `run:`
# step may instead invoke the script straight from the pristine snapshot
# (`python3 -I "$RUNNER_TEMP/wc-pristine/scripts/board_stop_check.py"`), or
# (maintainer review fold leg-0) relative to its own trusted directory
# (`python3 -I "$GITHUB_ACTION_PATH/../../scripts/board_stop_check.py"`),
# equally unambiguous and equally needing no sys.path.insert guard -- each
# alternative matches that path shape regardless of quoting.
# A `.sh` under `.github/scripts/` a step runs by path resolves the same way
# (#889, bl-6f2d7904); its name may carry hyphens (`verify-watchdog-run.sh`).
# Each group holds the file name with its extension. The composite form
# also takes the braced spellings `${GITHUB_ACTION_PATH}` and
# `${GITHUB_ACTION_PATH:-}` (wing-commander-fetch-job-logs runs
# gh-allows-escape-sequences.sh that way).
_SCRIPT_FILE = r"(\w+\.py|[\w-]+\.sh)"
SCRIPT_PATH_RE = re.compile(
    r"(?:(?<![\w-])\.github/scripts/" + _SCRIPT_FILE + r"|(?<![\w-])wc-pristine/scripts/" + _SCRIPT_FILE
    + r"|GITHUB_ACTION_PATH(?:\}|:-\})?/\.\./\.\./scripts/" + _SCRIPT_FILE + r")(?![\w-]|\.\w)")
DIRECTED_GROUP = "wing-commander-board-loop-directed-proof"
ORDINARY_GROUP = "wing-commander-board-loop"

# research.md D2: select's own job body *is* the item-picking logic -- a
# directed run of it would either pick nothing or violate FR-002's "MUST
# NOT select a board item". route can push a branch/PR for the
# size-and-path backstop's post-push breach case, and fix exists to open
# the fix PR -- both are mutating actions FR-002 forbids a directed proof
# run from taking. Read directly (never re-derived) by Gate 102's own
# structural assertion.
aimable_jobs = frozenset({"triage", "review", "readiness", "prove"})


def pull_changed_paths(pull_files):
    """The changed paths of a pull request, from the REST `pulls/N/files`
    items (#889): each file's `filename`, then its `previous_filename` when
    the file was renamed, so a rename away from a path is a change to that
    path too (`gh pr view --json files` carries no previous path). Order
    kept, duplicates dropped."""
    out = []
    for item in pull_files or ():
        for key in ("filename", "previous_filename"):
            path = (item or {}).get(key)
            if path and path not in out:
                out.append(path)
    return out


def _matches_any(path, globs):
    return any(fnmatch.fnmatch(path, g) for g in globs)


def actions_only(changed_paths):
    """research.md D15: docs/**/specs/**-only, or
    .github/scripts/verify-*.py-only -> False (with the reason implied by
    which branch matched); any other changed path -> True."""
    if not changed_paths:
        return False, "no changed paths"

    if all(_matches_any(p, DOCS_ONLY_GLOBS) for p in changed_paths):
        return False, "docs/**/specs/**-only change"

    if all(fnmatch.fnmatch(p, VERIFY_SCRIPT_GLOB) for p in changed_paths):
        # fixed-message: prove-verify-only (board-fixed-messages.json)
        return False, "verify-*.py-only change, already run by the gate suite on the merged PR"

    return True, "changed path(s) outside docs/**, specs/**, and .github/scripts/verify-*.py"


def fixtures_name_no_live_table(fn):
    """[problem] when fixture function `fn` names a module-level EXEMPT_*
    table: deleting the live entry (a maintainer task) would turn the
    fixture red although the real check passes."""
    import ast
    import inspect
    import textwrap
    tree = ast.parse(textwrap.dedent(inspect.getsource(fn)))
    named = sorted({n.id for n in ast.walk(tree)
                    if isinstance(n, ast.Name) and n.id.startswith("EXEMPT_")})
    return ["{0}() uses the live table {1}; give its cases their own dict".format(fn.__name__, name)
            for name in named]


def is_safe_redrive_target(workflow_text, workflow_dispatch_inputs=None):
    """Whether wing-commander-dispatch-and-wait can actually redrive this
    workflow unattended (research.md D14, its own action.yml header):

    1. Its own `run-name:` must read `inputs.attempt-token` -- the
       composite correlates the run it dispatches by that token embedded
       in the run's own name, never by recency, and cannot correlate a
       run whose name doesn't carry it.
    2. It must declare no *other* required `workflow_dispatch` input --
       the composite always supplies `attempt-token` itself but has no
       source for anything else a workflow like release.yml's `version`
       would need, and `gh workflow run` rejects a dispatch missing a
       required input outright.

    A candidate failing either check must never be offered to
    redrive_target(): a rejected or uncorrelatable dispatch is
    indistinguishable, from board-loop.yml's side, from an ordinary
    correlation failure (FR-043 anticipates an undispatchable proof run,
    but that must be because nothing reaches the change, never because
    this module picked a target that could never have worked).

    `workflow_dispatch_inputs`: {input_name: {"required": bool, ...}}, as
    parsed from the workflow's own `on.workflow_dispatch.inputs`."""
    if not RUN_NAME_ATTEMPT_TOKEN_RE.search(workflow_text or ""):
        return False
    for name, input_spec in (workflow_dispatch_inputs or {}).items():
        if name == "attempt-token":
            continue
        if (input_spec or {}).get("required"):
            return False
    return True


def _resolve_script_imports(text):
    """research.md D5 (FR-013/FR-014/FR-015): resolves every
    `.github/scripts/<module>.py` or `<name>.sh` reference in TEXT to that
    file, whether it is a bare script path
    (`python3 .github/scripts/board_stand_down.py`,
    `bash .github/scripts/verify-watchdog-run.sh`) or, for a `.py` within text that also carries the
    `sys.path.insert(0, ".github/scripts")` idiom, a `from X import Y`/
    `import X` naming a module under that directory. Shared by
    scan_dispatchable_and_uses_graph() and scan_job_uses_graph() (T045) --
    neither carries its own copy of this resolution, per CLAUDE.md's
    single-home rule. Also applied to `.github/actions/**/action.yml`
    composite files' own `run:` steps (FR-014's third clause, T047), since
    a helper executed only inside a composite a workflow `uses:` is
    otherwise invisible to this scan."""
    resolved = set()
    # A bare script path (`python3 .github/scripts/X.py`, or a `.sh`) -- unambiguous
    # regardless of import style, e.g. board_stand_down.py's own call site --
    # or the pristine-snapshot equivalent (`$RUNNER_TEMP/wc-pristine/
    # scripts/X.py`, specs/097-recorded-stop-point T007/D8), or a
    # composite's own trusted-directory-relative equivalent
    # (`$GITHUB_ACTION_PATH/../../scripts/X.py`, braced or not, maintainer
    # review fold leg-0).
    for match in SCRIPT_PATH_RE.finditer(text):
        name = match.group(1) or match.group(2) or match.group(3)
        candidate = "{0}/{1}".format(SCRIPTS_DIR, name)
        if os.path.isfile(candidate):
            resolved.add(candidate)
    # The sys.path.insert(0, ".github/scripts") + `from X import Y`/
    # `import X` idiom -- only meaningful within text that also carries it.
    if SYS_PATH_SCRIPTS_RE.search(text):
        for match in SCRIPT_IMPORT_RE.finditer(text):
            name = match.group(1) or match.group(2)
            candidate = "{0}/{1}.py".format(SCRIPTS_DIR, name)
            if os.path.isfile(candidate):
                resolved.add(candidate)
    return resolved


# One parse per distinct workflow text per process: the proof list scans the
# `.github` tree of every merge in its 30-day window, and a merge changes
# one or two of ~50 workflow files, so the rest were re-parsed, unchanged,
# once per merge (about 9 s of a 12 s tree with the pure-Python loader). The parse is a pure function of
# the text; a text that does not parse is remembered as None. Callers treat
# the returned document as read-only.
_YAML_DOCS = {}


def _yaml_doc(text):
    """`yaml.safe_load(text) or {}`, memoised by text; None when it does not parse."""
    if text not in _YAML_DOCS:
        try:
            _YAML_DOCS[text] = yaml.safe_load(text) or {}
        except yaml.YAMLError:
            _YAML_DOCS[text] = None
    return _YAML_DOCS[text]


# One AST pass per distinct module text per process, as _YAML_DOCS does for
# workflow text: the proof list scans one tree per merge in its window and
# most modules are unchanged between them. Holds, per text, the top-level
# names of every absolute import (module-level or nested in a function) and
# of the module-level ones alone.
_IMPORTED_NAMES = {}
_TOP_LEVEL_IMPORT_RE = re.compile(r"^(?:from (\w+) import|import (\w+))\b", re.MULTILINE)
_FUNCTION_NODES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)


def _import_names(node):
    if isinstance(node, ast.ImportFrom):
        return {node.module.split(".")[0]} if node.module and not node.level else set()
    if isinstance(node, ast.Import):
        return {alias.name.split(".")[0] for alias in node.names}
    return set()


def _imported_names(text, nested=True):
    """{name} for every `import name[.x]` / `from name[.x] import y` in TEXT:
    wherever it sits when NESTED, else only those that run when the module
    is imported (not inside a function). A module that does not parse falls
    back to line regexes: any indentation when NESTED, column 0 (the old
    graph's rule) when not, so the per-job scan never gains a
    function-level import from a module it cannot parse."""
    if text not in _IMPORTED_NAMES:
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")  # a module's own escape-sequence warnings
                tree = ast.parse(text)
        except (SyntaxError, ValueError):
            _IMPORTED_NAMES[text] = tuple(
                frozenset(m.group(1) or m.group(2) for m in regex.finditer(text))
                for regex in (SCRIPT_IMPORT_RE, _TOP_LEVEL_IMPORT_RE))
        else:
            every, module_level = set(), set()
            for node in ast.walk(tree):
                every |= _import_names(node)
            stack = [tree]
            while stack:
                node = stack.pop()
                module_level |= _import_names(node)
                stack.extend(child for child in ast.iter_child_nodes(node)
                             if not isinstance(child, _FUNCTION_NODES))
            _IMPORTED_NAMES[text] = (frozenset(every), frozenset(module_level))
    return _IMPORTED_NAMES[text][0 if nested else 1]


class _ScriptImportGraph(dict):
    """`{module_path: set(imported_module_paths)}`, filled on first lookup of
    a path against the working directory's `.github/scripts/`: a first-party
    import is a name that exists there as `<name>.py`. A `.sh` or a missing
    file imports nothing. NESTED as _imported_names() takes it."""

    def __init__(self, nested=True):
        super().__init__()
        self.nested = nested

    def __missing__(self, path):
        imported = set()
        if path.endswith(".py") and os.path.isfile(path):
            with open(path, encoding="utf-8") as fh:
                names = _imported_names(fh.read(), self.nested)
            for name in names:
                candidate = "{0}/{1}.py".format(SCRIPTS_DIR, name)
                if candidate != path and os.path.isfile(candidate):
                    imported.add(candidate)
        self[path] = imported
        return imported

    def get(self, path, default=None):
        return self[path]


def _script_import_graph(nested=True):
    """research.md D5, T046: the helper-imports-helper graph a job's own
    resolved set (from `_resolve_script_imports()`) is closed over. Every
    `.github/scripts/*.py` the closure reaches is read, not only
    `board_*.py`. Lazy: only modules a scan reaches are read, once per scan.

    The whole-workflow scan (NESTED) counts every first-party import,
    module-level or inside a function (#889, found by the code review of
    #1387): it asks whether anything a workflow runs can reach a path. The
    per-job scan counts module-level imports only: it picks which job a
    directed proof runs, latest stage winning a tie, and a function-level
    import in a module every job loads (board_backlog_lines.py's) would
    otherwise make prove "reach" helpers only triage or readiness runs."""
    return _ScriptImportGraph(nested)


def _close_script_imports(paths, graph):
    """research.md D5, T046: the transitive closure of `paths` over the
    helper-imports-helper `graph` (`_script_import_graph()`) -- if a job's
    steps load module A, and module A imports module B, B is in that job's
    referenced set too."""
    closure = set(paths)
    stack = list(paths)
    while stack:
        current = stack.pop()
        for dep in graph.get(current) or ():
            if dep not in closure:
                closure.add(dep)
                stack.append(dep)
    return closure


def scan_dispatchable_and_uses_graph(workflows_dir):
    """Single home for the repo-tree scan `redrive_target()`'s own inputs
    come from (previously duplicated inline as a `board-loop.yml` `run:`
    step -- CLAUDE.md "shared logic has exactly one home"). Reads every
    workflow file under `workflows_dir` off the checked-out tree, exactly
    as the `prove` job's own comment requires ("the default branch's tip,
    which holds the merge being proven ... so a wrapper added or removed by
    the very merge being proven is accounted for") -- callers must invoke
    this against that checkout, never a cached/prior tree.

    Also closes a testability gap a runtime-only duplicate of this scan
    had: `is_safe_redrive_target()` was previously exercised only against
    synthetic fixtures, never against the repository's own real workflow
    files, so a scan that filtered out every real workflow (this one did,
    until board-loop.yml's own run-name/attempt-token wiring was added)
    passed the gate suite while being dead code at runtime. A caller that
    wants that regression caught again should assert against this
    function's own output, not a fixture.

    Returns (dispatchable, uses_graph): dispatchable is the sorted list of
    repo-relative workflow paths `is_safe_redrive_target()` accepts;
    uses_graph maps every workflow path (dispatchable or not) to the
    repo-relative workflow/composite paths its text references."""
    script_graph = _script_import_graph()
    dispatchable = []
    uses_graph = {}
    for name in sorted(os.listdir(workflows_dir)):
        if not name.endswith((".yml", ".yaml")):
            continue
        path = "{0}/{1}".format(workflows_dir, name)
        text = read_workflow_text(path)
        doc = _yaml_doc(text)
        if doc is None:
            continue
        # PyYAML resolves the bare key `on:` to the boolean True.
        triggers = doc.get("on", doc.get(True)) or {}
        if isinstance(triggers, dict) and "workflow_dispatch" in triggers:
            wd = triggers.get("workflow_dispatch") or {}
            wd_inputs = wd.get("inputs") if isinstance(wd, dict) else None
            if is_safe_redrive_target(text, wd_inputs or {}):
                dispatchable.append(path)

        referenced = set()
        for match in WORKFLOW_REF_RE.findall(text):
            if match != path:
                referenced.add(match)
        composite_dirs = set(COMPOSITE_REF_RE.findall(text))
        for directory in composite_dirs:
            referenced.update(_composite_files(directory))

        # research.md D5 (T045/T047): script imports the workflow's own
        # text loads directly, plus (its third clause) any a referenced
        # composite's own action.yml loads, closed transitively (T046).
        script_imports = set(_resolve_script_imports(text))
        for directory in composite_dirs:
            action_path = os.path.join(directory, "action.yml")
            if os.path.isfile(action_path):
                with open(action_path, encoding="utf-8") as fh:
                    script_imports |= _resolve_script_imports(fh.read())
        referenced |= _close_script_imports(script_imports, script_graph)
        with open(path, encoding="utf-8") as fh:
            referenced |= _step_script_paths(fh.read())

        uses_graph[path] = sorted(referenced)

    return sorted(dispatchable), uses_graph


def _step_script_paths(text):
    """The repo-relative step scripts (wc_workflow_step_scripts.py) TEXT calls."""
    return {"{0}/{1}".format(STEP_SCRIPT_DIR.replace(os.sep, "/"), name)
            for _line, name in step_script_calls(text)}


def _composite_files(directory):
    """The files a composite directory carries, read relative to the
    working directory. In a git working tree, git's own listing (tracked
    plus untracked-but-not-ignored, what verify-proof-list.py's
    _tree_snapshot() copies): a live checkout that imported a `_shared`
    script holds `__pycache__/*.pyc` the walk would count (#889, found
    while fixing the verify-proof-list flake in #1322). Elsewhere (a `git
    archive` extract, a synthetic fixture) there is nothing ignored to
    skip, and the walk stands."""
    if os.path.exists(".git"):
        return repo_files(".", untracked=True, pathspecs=[directory])
    return [os.path.join(dirpath, fname).replace(os.sep, "/")
            for dirpath, _dirs, names in os.walk(directory) for fname in names]


def scan_job_uses_graph(workflow_path):
    """research.md D1: per-job extension of scan_dispatchable_and_uses_graph()'s
    whole-workflow scan -- which changed path(s) each job of the one
    checked-out workflow at workflow_path actually executes, consumed only
    by directed_stage(). Parses that single file with yaml.safe_load and
    walks doc["jobs"][job]["steps"], joining each step's own run:/uses:
    text into one string per job before applying the same
    WORKFLOW_REF_RE/COMPOSITE_REF_RE scan_dispatchable_and_uses_graph()
    already uses (single home, CLAUDE.md) -- never a second regex set.

    The prove-gate and prove jobs are folded into one "prove" key: research.md
    D2 aims a directed proof run at that pair jointly (aimable_jobs has no
    separate "prove-gate" entry), so directed_stage() only ever needs to
    know whether *either* half of the pair references a changed path.

    T045 (Phase 7) extends the per-job text this scans with a script-import
    resolution pass shared with scan_dispatchable_and_uses_graph(), rather
    than either function carrying its own copy of that resolution.

    Returns {job_name: sorted(referenced_paths)}."""
    text = read_workflow_text(workflow_path)
    doc = yaml.safe_load(text) or {}
    jobs = doc.get("jobs") or {}
    with open(workflow_path, encoding="utf-8") as fh:
        raw_jobs = (yaml.safe_load(fh) or {}).get("jobs") or {}
    # Module-level imports only -- see _script_import_graph().
    script_graph = _script_import_graph(nested=False)

    graph = {}
    for job_name, job_body in jobs.items():
        steps = (job_body or {}).get("steps") or []
        job_text = "\n".join(
            "{0}\n{1}".format(step.get("run") or "", step.get("uses") or "")
            for step in steps if isinstance(step, dict)
        )
        referenced = set(WORKFLOW_REF_RE.findall(job_text))
        referenced.discard(workflow_path)
        composite_dirs = set(COMPOSITE_REF_RE.findall(job_text))
        for directory in composite_dirs:
            referenced.update(_composite_files(directory))

        # research.md D5 (T045/T047), the same pass
        # scan_dispatchable_and_uses_graph() applies: this job's own script
        # imports, plus any a referenced composite's action.yml loads,
        # closed transitively (T046).
        script_imports = set(_resolve_script_imports(job_text))
        for directory in composite_dirs:
            action_path = os.path.join(directory, "action.yml")
            if os.path.isfile(action_path):
                with open(action_path, encoding="utf-8") as fh:
                    script_imports |= _resolve_script_imports(fh.read())
        referenced |= _close_script_imports(script_imports, script_graph)

        referenced |= _step_script_paths("\n".join(
            "run: {0}".format(step.get("run") or "") for step in ((raw_jobs.get(job_name) or {}).get("steps") or [])
            if isinstance(step, dict)))

        key = "prove" if job_name in ("prove-gate", "prove") else job_name
        graph.setdefault(key, set()).update(referenced)

    return {job_name: sorted(paths) for job_name, paths in graph.items()}


WORKFLOWS_DIR = ".github/workflows"
ACTIONS_DIR = ".github/actions"
AUTO_RELEASE = ".github/workflows/auto-release.yml"
# The scaffold step's wrapper -> stage map in auto-release.yml:
# `[wing-commander-5-implement.yml]=implement.yml`. One home (specs/124-merge-proof-list
# research D12); verify-e2e-provisioning-single-home.py imports it from here.
STAGE_MAP_RE = re.compile(r"^\s*\[(wing-commander-[\w.-]+\.yml)\]=([\w.-]+\.yml)\s*$", re.M)
STAGE_ARRAY_RE = re.compile(r"declare -A stage_file=\((.*?)^\s*\)", re.M | re.S)


def reach(workflow, uses_graph):
    """The transitive closure of what `workflow` references in `uses_graph`,
    plus `workflow` itself (specs/124-merge-proof-list research D2)."""
    seen, stack = set(), [workflow]
    while stack:
        node = stack.pop()
        for ref in uses_graph.get(node, ()):
            if ref not in seen:
                seen.add(ref)
                if ref in uses_graph:
                    stack.append(ref)
    return seen | {workflow}


def mention_edges(changed_paths):
    """{changed_path: set(workflow/composite files that name it)}, read
    relative to the working directory. The uses-graph resolves only
    top-level `.github/scripts/` `.py` and `.sh` files (no hyphenated `.py`,
    nothing in a subdirectory), so a script it misses reaches nothing; a
    literal mention of a changed `.github/` path in non-comment text counts
    as an edge to it (#976). A full-line comment is not an edge."""
    mentioned_by = {path: set() for path in changed_paths}
    files = []
    if os.path.isdir(WORKFLOWS_DIR):
        for name in os.listdir(WORKFLOWS_DIR):
            if name.endswith((".yml", ".yaml")):
                files.append("{0}/{1}".format(WORKFLOWS_DIR, name))
    for dirpath, _dirs, names in os.walk(ACTIONS_DIR):
        for name in names:
            if name in ("action.yml", "action.yaml"):
                files.append(os.path.join(dirpath, name).replace(os.sep, "/"))
    for path in files:
        with open(path, encoding="utf-8") as fh:
            text = "\n".join(line for line in fh.read().splitlines()
                             if not line.lstrip().startswith("#"))
        for changed_path in changed_paths:
            if (changed_path.startswith(".github/") and changed_path != path
                    and _mentions(text, changed_path)):
                mentioned_by[changed_path].add(path)
    return mentioned_by


def _mentions(text, changed_path):
    """A literal mention is the whole path, never a prefix or suffix of a
    longer one (#889, the same rule WORKFLOW_REF_RE keeps since #1161):
    `foo.py` is not mentioned by `foo.py.bak`, `xfoo.py` or `foo.py/x`; a
    sentence-ending `.` after it is still a mention. A text without the
    path as a substring cannot match, and most texts lack it: the substring
    test first skips the regex for them (it was 1.2 s of a proof-list tree)."""
    if changed_path not in text:
        return False
    return re.search(r"(?<![\w-])" + re.escape(changed_path)
                     + r"(?![\w-]|[./][\w-])", text) is not None


def reaching_workflows(changed_paths, uses_graph):
    """{workflow: {changed_path: "scan"|"mention"}} for every workflow in
    `uses_graph` whose reach (or a file mentioning a changed path inside that
    reach) covers a changed path. "scan" wins over "mention"."""
    changed_set = set(changed_paths)
    mentioned_by = mention_edges(sorted(changed_set))
    result = {}
    for workflow in sorted(uses_graph):
        reached = reach(workflow, uses_graph)
        hits = {}
        for path in sorted(changed_set):
            if path in reached:
                hits[path] = "scan"
            elif mentioned_by.get(path, set()) & reached:
                hits[path] = "mention"
        if hits:
            result[workflow] = hits
    return result


def workflow_triggers(path):
    """The `on:` map of the workflow at `path` ({name: config})."""
    with open(path, encoding="utf-8") as fh:
        doc = _yaml_doc(fh.read())
    if doc is None:
        raise yaml.YAMLError("{0} does not parse".format(path))
    on = doc.get("on", doc.get(True)) or {}
    if isinstance(on, str):
        return {on: None}
    if isinstance(on, list):
        return {name: None for name in on}
    return dict(on) if isinstance(on, dict) else on


def runs_of_its_own(path):
    """False when the workflow's only trigger is `workflow_call` (research D4)."""
    return set(workflow_triggers(path)) != {"workflow_call"}


def nightly_e2e_edges(root=".", with_stages=False):
    """FR-005 (research D12): {auto-release.yml: [wrapper files]} read from the
    `declare -A stage_file=(...)` array of `root`'s auto-release.yml. No file
    gives {}; a file whose array cannot be parsed raises ValueError. Only the
    proof list merges these edges; reach() and the hand procedure never do.

    with_stages=True returns (edges, [stage files]) from the same parse, so
    the proof list never parses the array a second time (#889)."""
    path = os.path.join(root, AUTO_RELEASE)
    if not os.path.isfile(path):
        return ({}, []) if with_stages else {}
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    block = STAGE_ARRAY_RE.search(text)
    pairs = STAGE_MAP_RE.findall(block.group(1)) if block else []
    if not pairs:
        raise ValueError("{0}: cannot parse the stage_file array".format(AUTO_RELEASE))
    edges = {AUTO_RELEASE: sorted("{0}/{1}".format(WORKFLOWS_DIR, wrapper)
                                  for wrapper, _stage in pairs)}
    if with_stages:
        return edges, sorted({"{0}/{1}".format(WORKFLOWS_DIR, stage) for _wrapper, stage in pairs})
    return edges


def redrive_target(changed_paths, dispatchable, uses_graph):
    """Which workflow to re-drive to prove the merged change (FR-042,
    contracts/prove-step.md "Re-drive": "the wrapper workflow that can
    dispatch the changed behavior").

    Deterministic and code-derived, never the agent's pick:

    1. A changed workflow that is itself `workflow_dispatch`-capable is its
       own wrapper -- re-drive it directly.
    2. Otherwise the changed behaviour is only reachable through something
       that calls it (a `workflow_call`-only published stage, or a
       composite under .github/actions/): re-drive the dispatchable
       workflow that references it.
    3. Neither exists -- there is no run that would prove this change, so
       say so rather than dispatching an unrelated workflow. The caller
       leaves the issue open carrying that fact (FR-043's own
       uncorrelated-dispatch discipline).

    `dispatchable` is the set of repo-relative workflow paths carrying a
    workflow_dispatch trigger -- the caller MUST have already narrowed
    this to workflows `is_safe_redrive_target()` accepts, never every
    workflow_dispatch-capable file in the repository, or this can pick a
    target the composite can dispatch but never correlate. `uses_graph`
    maps each workflow path to the repo-relative workflow/composite paths
    it references. Ties break lexicographically so two runs over the same
    merge pick the same target.

    Returns (workflow_file_basename_or_None, reason).
    """
    dispatchable = sorted(set(dispatchable))
    changed = set(changed_paths)

    direct = [p for p in dispatchable if p in changed]
    if direct:
        return direct[0].rsplit("/", 1)[-1], "the changed workflow dispatches itself"

    for candidate in dispatchable:
        referenced = set(uses_graph.get(candidate) or ())
        hit = sorted(referenced & changed)
        if hit:
            return (candidate.rsplit("/", 1)[-1],
                    "wrapper reaching the changed {0}".format(hit[0]))

    return None, "no correlatable workflow_dispatch wrapper reaches the changed path(s)"


def directed_stage(changed_paths, job_uses_graph, aimable_jobs):
    """research.md D1/D2: which aimable job of board-loop.yml a directed
    proof run should target, given the job-uses-graph scan_job_uses_graph()
    produces. Only meaningful when the caller already knows redrive_target()
    chose board-loop.yml as the workflow to re-drive (contracts/directed-proof-run.md).

    - exactly one aimable job's referenced set intersects changed_paths ->
      that job is the directed stage;
    - more than one does (a shared helper, e.g. board_item_marker.py) -> the
      tie is broken by pipeline order, latest-stage-wins: prove > readiness
      > review > triage, because a later stage's own proof subsumes an
      earlier stage's use of the same helper;
    - none does -> None, FR-010a's "no directed run reaches the changed
      behaviour", never a fallback to a whole iteration (FR-002b).

    Returns a job name from aimable_jobs, or None."""
    changed = set(changed_paths)
    hits = {
        job for job in aimable_jobs
        if changed & set(job_uses_graph.get(job) or ())
    }
    for job in ("prove", "readiness", "review", "triage"):
        if job in hits:
            return job
    return None


def joins_directed_group(target_workflow_path, target_job, aimable_jobs):
    """research.md D4, FR-001 (static): whether dispatching target_job of
    target_workflow_path would join a concurrency group the calling run (an
    ordinary board-loop.yml run, which holds wing-commander-board-loop)
    already holds -- determined by reading the tree, before ever
    dispatching, never by observing a timeout after the fact.

    Self-target case (target is board-loop.yml, target_job in aimable_jobs):
    True by construction once the per-job concurrency split ships (research.md
    D3) -- a directed dispatch's prove-gate/prove pair always joins the
    separate DIRECTED_GROUP, never the caller's own ORDINARY_GROUP. This
    check exists so a future edit narrowing or removing that split fails
    loudly here rather than silently reintroducing the deadlock.

    For any other target, reads that workflow's own concurrency: block text
    off the checked-out tree and confirms its group name is neither
    ORDINARY_GROUP nor DIRECTED_GROUP (FR-004: correctness for a target
    outside the caller's own group)."""
    if target_workflow_path.rsplit("/", 1)[-1] == "board-loop.yml" and target_job in aimable_jobs:
        return True
    with open(target_workflow_path, encoding="utf-8") as fh:
        doc = yaml.safe_load(fh.read()) or {}
    group = (doc.get("concurrency") or {}).get("group") or ""
    return group not in (ORDINARY_GROUP, DIRECTED_GROUP)


def read_job_concurrency_group(workflow_path, job_name):
    """specs/096-durable-prove-entry research.md D8: `job_name`'s own raw
    (unevaluated) `concurrency.group:` text in `workflow_path`, read off the
    checked-out tree -- `""` when the job has no `concurrency:` block, or
    does not exist at all. A small extraction from
    `joins_directed_group()`'s own inline "read a job's own concurrency.group
    text off the tree" step; that function's own workflow-level read (a
    different shape -- a *workflow*-level `concurrency:` block, for a future
    external dispatchable target) is unchanged by this addition."""
    with open(workflow_path, encoding="utf-8") as fh:
        doc = yaml.safe_load(fh.read()) or {}
    job = (doc.get("jobs") or {}).get(job_name) or {}
    return (job.get("concurrency") or {}).get("group") or ""


def directed_proof_group_busy(run_list_json, own_run_id=None):
    """research.md D4, FR-001a (dynamic): whether DIRECTED_GROUP is already
    occupied by another directed dispatch, read from a live `gh run list
    --workflow=board-loop.yml --json databaseId,displayTitle,status -L 20`
    call -- the Actions API exposes no direct concurrency-group membership,
    so the run-name marker board-loop.yml's run-name: expression embeds for
    a directed dispatch (`[directed:<stage>]`) is the only deterministic,
    tree-derived proxy this repository can construct for itself, generalizing
    board_stand_down.py's own gh-run-list-occupancy idiom.

    True if any row OTHER THAN own_run_id (the calling run's own
    GITHUB_RUN_ID, when given) has status not "completed" and a
    displayTitle containing the literal "[directed:" marker. A directed
    run's own row is otherwise indistinguishable from another directed
    run's, and a `prove` dispatch would see its own in-progress
    `[directed:prove]` marker and report the group busy against itself
    (PR #490 review, 2026-09-28)."""
    runs = json.loads(run_list_json) if isinstance(run_list_json, str) else (run_list_json or [])
    own_run_id = str(own_run_id) if own_run_id is not None else None
    return any(
        row.get("status") != "completed" and "[directed:" in (row.get("displayTitle") or "")
        and str(row.get("databaseId")) != own_run_id
        for row in runs
    )


OUTCOME_REASONS = (
    "group-busy", "not-started", "unfinished", "displaced", "uncorrelated",
    "no-target", "nothing-reaches", "success", "failure", "excluded",
)
# specs/141-merge-candidate-redrive: reasons only the merge re-drive step
# (merge_redrive.py) gives for a run it chose not to dispatch.
MERGE_REDRIVE_REASONS = ("paused", "agent-bearing", "not-dispatchable-unattended")

DRIVER_BOARD_LOOP = "board-loop"
DRIVER_MERGE_REDRIVE = "merge-redrive"
# The ownership rule's one home is board-loop.yml's top-level env:
# BOARD_PR_OWNED_JQ (the filter prove-gate enters prove by); merge_driver()
# runs that program, never a re-typed copy (round-3 review of #1526).
BOARD_LOOP_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    WORKFLOWS_DIR, "board-loop.yml")


def board_pr_owned_jq(path=None):
    """board-loop.yml's BOARD_PR_OWNED_JQ program; loud when it is gone."""
    with open(path or BOARD_LOOP_PATH, encoding="utf-8") as fh:
        prog = ((yaml.safe_load(fh) or {}).get("env") or {}).get("BOARD_PR_OWNED_JQ")
    if not prog:
        raise RuntimeError("board-loop.yml's top-level env: has no BOARD_PR_OWNED_JQ")
    return prog


def merge_driver(pr, repo, owned_jq=None):
    """Who re-drives a merge (specs/141 FR-003), read by both the board
    loop's prove step (through BOARD_PR_OWNED_JQ) and merge_redrive.py so no
    merge is driven twice. `pr` is a REST pulls payload (`labels`,
    `head.repo.full_name`). A merge BOARD_PR_OWNED_JQ owns is the board
    loop's; every other merge is the merge re-drive step's. `owned_jq`
    replaces the program (the gate's mutations); a jq failure is loud."""
    import subprocess
    prog = owned_jq or board_pr_owned_jq()
    out = subprocess.run(["jq", "-r", "--arg", "repo", repo or "", prog],
                         input=json.dumps(pr or {}), capture_output=True, text=True, check=True)
    return DRIVER_BOARD_LOOP if out.stdout.strip() == "true" else DRIVER_MERGE_REDRIVE


def directed_run_effect(stand_down_reason):
    """specs/148-directed-run-exclusion FR-005/FR-006: what the prove step
    records when the directed run it dispatched stood down on an excluded
    target (`stand_down_reason`: the reason from the directed-stand-down
    artifact -- the exclusion reason, or "unreadable" when
    directed-admission could not read the issue). The issue stays open, nothing is proven, the outcome is not
    recoverable, and prove never removes board:stalled itself."""
    reason = stand_down_reason or "unreadable"
    if reason == "board:stalled":
        why = ("the issue carries `board:stalled`; remove that label and re-dispatch "
               "the proof run (prove never removes it)")
    elif reason == "unreadable":
        why = "the target issue could not be read"
    elif reason == "not-recorded":
        why = "the target issue was read and excluded, but the stand-down record named no reason"
    else:
        why = f"the target issue is excluded from the board ({reason})"
    return {
        "issue_open": True,
        "marker_step": "prove",
        "outcome_reason": "excluded",
        "metrics_label": "proof: not proven, target excluded",
        "recoverable": False,
        "comment": ("Not proven: the directed proof run stood down without acting -- "
                    f"{why}. The proof did not run. This issue stays open."),
    }


def outcome_reason(group_busy, redrive_workflow, directed_stage_value,
                    conclusion, disambiguated_reason,
                    stand_down_reason=None):
    """contracts/proof-outcome-taxonomy.md's nine-reason table (research.md
    D6), computed in one place rather than a workflow `run:` block's own
    shell `if`/`elif` chain (Principle IX) -- the judgment gates whether an
    issue closes, a durable action.

    Priority order mirrors the sequence the `prove` job's own steps run in:
    a busy directed-proof group means no dispatch was even attempted
    (checked before anything else); no dispatchable workflow at all beats a
    workflow that exists but reaches no aimable job (a workflow-level gap
    is checked before a job-level one, FR-010a); only once a dispatch could
    genuinely have been attempted does the composite's own conclusion (or,
    when it is inconclusive, the caller's own disambiguation of WHY --
    T028/T029's not-started/unfinished/displaced/uncorrelated read) decide
    the outcome.

    `disambiguated_reason` is one of "not-started"/"unfinished"/"displaced"/
    "uncorrelated" -- the caller's own post-dispatch read (research.md D6),
    passed through unchanged when `conclusion` is neither "success" nor
    "failure"."""
    if group_busy:
        return "group-busy"
    if not redrive_workflow:
        return "nothing-reaches"
    if redrive_workflow == "board-loop.yml" and not directed_stage_value:
        return "no-target"
    # specs/148 FR-005: a directed run whose directed-admission stood down
    # (a directed-stand-down artifact: an excluded target, or `unreadable`)
    # never proved anything -- whatever the run concluded, it must not read
    # as success or as a plain failure. Only that artifact says so: a
    # directed-admission that failed for any other cause (checkout, token)
    # wrote none and stays a plain, recoverable `failure`.
    if conclusion in ("success", "failure") and stand_down_reason:
        return "excluded"
    if conclusion in ("success", "failure"):
        return conclusion
    return disambiguated_reason


def main():
    """Reads {"changed_paths": [...], "dispatchable": [...],
    "uses_graph": {...}} from stdin, prints
    {"actions_only": bool, "reason": str, "redrive_workflow": str|null,
    "redrive_reason": str} as JSON."""
    payload = json.load(sys.stdin)
    changed_paths = payload.get("changed_paths") or []
    only, reason = actions_only(changed_paths)
    target, target_reason = redrive_target(
        changed_paths, payload.get("dispatchable") or [],
        payload.get("uses_graph") or {})
    print(json.dumps({"actions_only": only, "reason": reason,
                      "redrive_workflow": target,
                      "redrive_reason": target_reason}))


if __name__ == "__main__":
    main()

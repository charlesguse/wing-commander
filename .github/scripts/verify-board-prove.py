#!/usr/bin/env python3
"""Gate — board_prove.py's actions_only() resolves every documented branch
correctly (specs/057-autonomous-board-loop, contracts/prove-step.md,
research.md D15), and specs/060-self-redrive-concurrency's directed-proof-run
mechanism (directed_stage(), joins_directed_group(),
directed_proof_group_busy(), scan_job_uses_graph()) resolves every
documented branch correctly too (FR-020/FR-021).
"""
import glob
import json
import os
import re
import subprocess
import sys
import tempfile
import warnings

import yaml

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from board_prove import (  # noqa: E402
    SCRIPT_PATH_RE, WORKFLOW_REF_RE,
    _close_script_imports, _resolve_script_imports, actions_only,
    aimable_jobs, directed_proof_group_busy, directed_stage,
    is_safe_redrive_target, joins_directed_group, mention_edges, outcome_reason,
    pull_changed_paths, read_job_concurrency_group, redrive_target,
    scan_dispatchable_and_uses_graph, scan_job_uses_graph,
)

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
REPO_WORKFLOWS_DIR = os.path.join(REPO_ROOT, ".github", "workflows")
REPO_BOARD_LOOP = os.path.join(REPO_WORKFLOWS_DIR, "board-loop.yml")

CASES = [
    (["docs/setup.md", "specs/999-example-feature/spec.md"], False),
    ([".github/scripts/verify-board-triage.py"], False),
    ([".github/workflows/board-loop.yml"], True),
    ([".github/scripts/board_triage.py"], True),
    (["docs/setup.md", ".github/workflows/board-loop.yml"], True),
]

# is_safe_redrive_target(): a candidate missing attempt-token correlation
# support, or carrying another required input the composite has no way to
# supply, must never be offered to redrive_target() -- the composite could
# dispatch it but never observe the result, or gh would reject the
# dispatch outright.
SAFE_TARGET_CASES = [
    ("run-name: 'release ${{ inputs.attempt-token }}'\non:\n  workflow_dispatch:\n"
     "    inputs:\n      attempt-token:\n        required: true\n",
     {"attempt-token": {"required": True}}, True),
    ("name: plan\non:\n  workflow_dispatch: {}\n", {}, False),
    ("run-name: 'release ${{ inputs.attempt-token }}'\non:\n  workflow_dispatch:\n"
     "    inputs:\n      attempt-token:\n        required: true\n"
     "      version:\n        required: true\n",
     {"attempt-token": {"required": True}, "version": {"required": True}}, False),
    ("run-name: 'release ${{ inputs.attempt-token }}'\non:\n  workflow_dispatch:\n"
     "    inputs:\n      attempt-token:\n        required: true\n"
     "      breaking:\n        required: false\n",
     {"attempt-token": {"required": True}, "breaking": {"required": False}}, True),
]

# contracts/prove-step.md "Re-drive": which workflow proves the change.
# The wrapper/stage split is this repository's own shape -- a published
# stage carries workflow_call only, so only its wrapper can be dispatched.
DISPATCHABLE = [
    ".github/workflows/board-loop.yml",
    ".github/workflows/wing-commander-watchdog-test.yml",
]
USES_GRAPH = {
    ".github/workflows/board-loop.yml": [
        ".github/actions/wing-commander-dispatch-and-wait/action.yml",
    ],
    ".github/workflows/wing-commander-watchdog-test.yml": [
        ".github/workflows/watchdog.yml",
    ],
}

REDRIVE_CASES = [
    # 1. a changed workflow that dispatches itself is its own wrapper
    ([".github/workflows/board-loop.yml"], "board-loop.yml"),
    # 2. a workflow_call-only stage is reached through its wrapper
    ([".github/workflows/watchdog.yml"], "wing-commander-watchdog-test.yml"),
    # 2. a composite is reached through the workflow that uses it
    ([".github/actions/wing-commander-dispatch-and-wait/action.yml"],
     "board-loop.yml"),
    # 3. nothing dispatchable reaches it -- say so, never dispatch a
    #    workflow that would prove something else
    ([".github/actions/wing-commander-unreferenced/action.yml"], None),
]

# specs/060-self-redrive-concurrency research.md D1/D2: directed_stage()'s
# own job-uses-graph -- one aimable job per changed helper, plus a tied
# helper (board_item_marker.py) both review and readiness reference.
JOB_USES_GRAPH = {
    "triage": ["board_triage.py"],
    "review": ["board_reviewer.py", "board_item_marker.py"],
    "readiness": ["board_readiness.py", "board_item_marker.py"],
    "prove": ["board_prove.py"],
}

DIRECTED_STAGE_CASES = [
    (["board_triage.py"], "triage"),
    (["board_reviewer.py"], "review"),
    (["board_readiness.py"], "readiness"),
    (["board_prove.py"], "prove"),
    ([".github/scripts/board_unrelated_helper.py"], None),
    # tie-break: board_item_marker.py is referenced by both review and
    # readiness -- pipeline order, latest-stage-wins, so readiness wins.
    (["board_item_marker.py"], "readiness"),
]

# research.md D4/FR-001: self-target (board-loop.yml, an aimable job) is
# true by construction; an external target's own concurrency: group is read
# off the tree and compared against both wing-commander-board-loop* groups.
JOINS_DIRECTED_GROUP_CASES = [
    (REPO_BOARD_LOOP, "prove", True),
    (REPO_BOARD_LOOP, "readiness", True),
]

# research.md D3/D4 (T024): the directed pair's own concurrency.group:
# expression is load-bearing -- an expression that merely *differs* from the
# ordinary jobs' can still resolve to wing-commander-board-loop on both
# branches (or resolve the arms the wrong way round), which reintroduces the
# deadlock silently. Pin it byte-for-byte, normalized only for the folded
# scalar's own line breaks, so any such edit fails loudly here.
#
# specs/096-durable-prove-entry FR-004/FR-005 (contracts/
# prove-path-concurrency.md) inserted a third, per-merged-PR branch between
# the directed branch and the ordinary fallback, so prove-gate/prove's own
# `pull_request` trigger no longer shares the `wing-commander-board-loop`
# group with select/triage/route/fix/review/readiness either -- Gate 137
# (verify-prove-path-concurrency.py) asserts that half; this constant only
# needed its own literal updated to match.
DIRECTED_GROUP_EXPR = (
    "${{ (github.event_name == 'workflow_dispatch' && inputs.directed-stage != '') && "
    "'wing-commander-board-loop-directed-proof' || "
    "(github.event_name == 'pull_request' && format('wing-commander-board-loop-prove-{0}', "
    "github.event.pull_request.number)) || 'wing-commander-board-loop' }}"
)

# research.md D5/T045/T046/T049 (both directions, FR-020):
SCRIPT_IMPORT_CASES = [
    # positive: the sys.path.insert(0, ".github/scripts") + `from X import
    # Y` idiom resolves.
    ("sys.path.insert idiom",
     "run: |\n  sys.path.insert(0, \".github/scripts\")\n  from board_triage import triage\n",
     {".github/scripts/board_triage.py"}),
    # positive: the Gate 98 pristine-snapshot idiom (#583) fix/review/
    # readiness load helpers through resolves exactly like the working-tree
    # idiom above -- otherwise a board_*.py helper only ever imported this
    # way (e.g. board_readiness.py) resolves to no job at all (T048).
    ("pristine-snapshot sys.path.insert idiom",
     "run: |\n  sys.path.insert(0, os.path.join(os.environ[\"RUNNER_TEMP\"], "
     "\"wc-pristine\", \"scripts\"))\n  from board_readiness import evaluate_from_snapshot\n",
     {".github/scripts/board_readiness.py"}),
    # positive: a bare script path (no import idiom at all) resolves.
    ("bare script path",
     "run: python3 .github/scripts/board_stand_down.py\n",
     {".github/scripts/board_stand_down.py"}),
    # negative: a module name mentioned in prose, outside both the import
    # idiom and a real script path, resolves to nothing.
    ("bare module name outside the idiom, negative case",
     "run: echo \"the board_triage module handles triage\"\n",
     set()),
]

TRANSITIVE_SCRIPT_IMPORT_CASE = (
    # a helper-imports-helper chain (T046): job loads A directly; A imports
    # B; B imports C. The closure over all three is what a job's own
    # referenced set gets.
    {"a.py"},
    {"a.py": {"b.py"}, "b.py": {"c.py"}, "c.py": set()},
    {"a.py", "b.py", "c.py"},
)

DIRECTED_PROOF_GROUP_BUSY_CASES = [
    ("[]", None, False),
    (json.dumps([{"databaseId": 1, "displayTitle": "board-loop [directed:prove]", "status": "in_progress"}]), None, True),
    (json.dumps([{"databaseId": 1, "displayTitle": "board-loop [directed:prove]", "status": "completed"}]), None, False),
    (json.dumps([{"databaseId": 1, "displayTitle": "board-loop", "status": "in_progress"}]), None, False),
    # PR #490 review, 2026-09-28: a directed run must not see its own
    # in-progress `[directed:]` row and report the group busy against
    # itself -- own_run_id excludes exactly that row.
    (json.dumps([{"databaseId": 1, "displayTitle": "board-loop [directed:prove]", "status": "in_progress"}]), 1, False),
    (json.dumps([{"databaseId": 1, "displayTitle": "board-loop [directed:prove]", "status": "in_progress"},
                 {"databaseId": 2, "displayTitle": "board-loop [directed:review]", "status": "in_progress"}]), 1, True),
]

# contracts/proof-outcome-taxonomy.md's eight-reason table (research.md D6):
# (group_busy, redrive_workflow, directed_stage_value, conclusion,
#  disambiguated_reason) -> expected outcome_reason.
OUTCOME_REASON_CASES = [
    ("group-busy", (True, "board-loop.yml", "prove", None, None), "group-busy"),
    ("nothing-reaches", (False, None, None, None, None), "nothing-reaches"),
    ("no-target", (False, "board-loop.yml", None, None, None), "no-target"),
    ("not-started", (False, "board-loop.yml", "prove", "timeout", "not-started"), "not-started"),
    ("unfinished", (False, "board-loop.yml", "prove", "timeout", "unfinished"), "unfinished"),
    ("displaced", (False, "board-loop.yml", "prove", None, "displaced"), "displaced"),
    ("uncorrelated", (False, "board-loop.yml", "prove", None, "uncorrelated"), "uncorrelated"),
    ("success", (False, "board-loop.yml", "prove", "success", None), "success"),
    ("failure", (False, "board-loop.yml", "prove", "failure", None), "failure"),
    # an external target (FR-004): no-target's board-loop.yml-only check
    # never applies, so a directed_stage_value of None does not misfire.
    ("external target success", (False, "release.yml", None, "success", None), "success"),
    # specs/148 SC-003/SC-004: a stood-down directed run is never a proof.
    # The directed-stand-down artifact alone decides `excluded`, whatever
    # the run concluded (round-3 review of #1530): a later unrelated job
    # failure keeps the reason, and a directed-admission that failed with
    # no record (checkout, token) stays a plain, recoverable `failure`.
    ("excluded: success + stand-down artifact",
     (False, "board-loop.yml", "triage", "success", None, "auto-release:failed"), "excluded"),
    ("excluded: failure + stand-down artifact",
     (False, "board-loop.yml", "triage", "failure", None, "board:stalled"), "excluded"),
    ("excluded: failure + unreadable record",
     (False, "board-loop.yml", "triage", "failure", None, "unreadable"), "excluded"),
    ("failure with no stand-down record stays failure",
     (False, "board-loop.yml", "triage", "failure", None, None), "failure"),
    ("acted success unchanged",
     (False, "board-loop.yml", "triage", "success", None, None), "success"),
]

# specs/148 FR-005/FR-006: what the prove step records for `excluded`.
from board_prove import OUTCOME_REASONS, directed_run_effect  # noqa: E402

EXCLUDED_EFFECT_CASES = [
    ("auto-release:failed", "auto-release:failed", False),
    ("unreadable", "unreadable", False),
    ("board:stalled", "board:stalled", True),
    ("not-recorded", "not-recorded", False),
]


import ast  # noqa: E402
import shutil  # noqa: E402

from board_prove import Exemption  # noqa: E402

# specs/124-merge-proof-list research D2/D6: the reach computation and the
# need-a-run rule have one home, board_prove.py; the other helpers the proof
# list reuses keep theirs. NAME -> the one file allowed to define it.
SINGLE_HOME_NAMES = {
    "actions_only": ".github/scripts/board_prove.py",
    "reach": ".github/scripts/board_prove.py",
    "mention_edges": ".github/scripts/board_prove.py",
    "reaching_workflows": ".github/scripts/board_prove.py",
    "workflow_triggers": ".github/scripts/board_prove.py",
    "runs_of_its_own": ".github/scripts/board_prove.py",
    "nightly_e2e_edges": ".github/scripts/board_prove.py",
    "diff_name_list": ".github/scripts/board_route_backstop.py",
    "pr_issue": ".github/scripts/board_backlog_lines.py",
    "pr_line": ".github/scripts/board_backlog_lines.py",
    "utf16_len": ".github/scripts/board_spec_request_body.py",
}
# The two consumers of the reach computation.
REACH_CONSUMERS = (
    ".claude/skills/prove-after-merge/scripts/redrive_candidates.py",
    ".github/scripts/wc_proof_list.py",
)
CONSUMER_IMPORTS = ("reaching_workflows", "actions_only")
STAGE_PARSE_NAMES = ("STAGE_ARRAY_RE", "STAGE_MAP_RE")
FILE_WALKERS = frozenset({"listdir", "walk", "scandir", "glob", "iglob", "rglob"})

# A file here is excused from the single-home check until its maintainer
# commit thins it (spec 124 T028); an entry whose file breaks nothing is stale.
# Gate 124 reads this table, so it is only ever written as this literal.
EXEMPT_REACH_COPIES = {}


def _py_files(root):
    """The repository's own .py files under .github/ and .claude/, outside
    fixtures. Listed through wc_repo_files.repo_files (git's tracked files,
    the one home for this), so the untracked worktrees a local checkout keeps
    under the ignored .claude/worktrees/ are never read as copies."""
    from wc_repo_files import repo_files
    for rel in repo_files(root):
        parts = rel.split("/")
        if parts[0] in (".github", ".claude") and rel.endswith(".py") and "fixtures" not in parts[:-1]:
            yield rel


def _parse(root, rel):
    try:
        with open(os.path.join(root, rel), encoding="utf-8") as fh:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                return ast.parse(fh.read())
    except (OSError, SyntaxError):
        return None


def _name_breaks(tree, rel):
    return sorted(
        node.name for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and node.name in SINGLE_HOME_NAMES
        and SINGLE_HOME_NAMES[node.name] != rel)


def _consumer_breaks(tree):
    imported = set()
    walks = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == "board_prove":
            imported |= {a.name for a in node.names}
        elif isinstance(node, ast.Call):
            fn = node.func
            name = fn.attr if isinstance(fn, ast.Attribute) else getattr(fn, "id", "")
            if name in FILE_WALKERS:
                walks.append(name)
    out = ["does not import {0} from board_prove".format(n)
           for n in CONSUMER_IMPORTS if n not in imported]
    out += ["lists or walks files itself ({0}())".format(n) for n in sorted(set(walks))]
    # #889: the stage array has one parse, nightly_e2e_edges(with_stages=True).
    out += ["parses the stage array itself (imports {0})".format(n)
            for n in STAGE_PARSE_NAMES if n in imported]
    return out


def check_single_home(root, exempt):
    """specs/124 research D2: failures for a copy of the reach computation.
    `exempt` is {relpath: Exemption} (passed in, never written here)."""
    failures = []
    for rel in sorted(_py_files(root)):
        tree = _parse(root, rel)
        if tree is None:
            continue
        broken = _name_breaks(tree, rel)
        if rel in REACH_CONSUMERS:
            broken += _consumer_breaks(tree)
        if broken and rel not in exempt:
            failures.append("{0}: carries its own copy of the shared logic ({1}); it has one "
                            "home, board_prove.py (CLAUDE.md single home).".format(rel, "; ".join(broken)))
        elif not broken and rel in exempt:
            failures.append("{0}: its EXEMPT_REACH_COPIES entry is stale -- the file no longer "
                            "breaks the single-home rule; delete the entry.".format(rel))
    for rel in sorted(exempt):
        if not os.path.isfile(os.path.join(root, rel)):
            failures.append("{0}: EXEMPT_REACH_COPIES names a file that does not exist; "
                            "delete the entry.".format(rel))
    return failures


_COPY_REACH = "def reach(workflow, uses_graph):\n    return set()\n"
_COPY_ACTIONS = "def actions_only(paths):\n    return False, ''\n"
_THIN = ("from board_prove import actions_only, reaching_workflows\n"
         "def main():\n    return reaching_workflows([], {}), actions_only([])\n")
_INLINE = _THIN + "import os\ndef main2():\n    return os.listdir('.github/workflows')\n"
SKILL = REACH_CONSUMERS[0]


def single_home_fixture_cases():
    """Each case fails without the code it tests; returns problem strings.
    The cases with an entry pass their own table, never EXEMPT_REACH_COPIES:
    the maintainer commit that deletes the live entry (T028) must not turn
    these red (plan.md "Build details")."""
    own_entry = {SKILL: Exemption(reason="fixture: the unthinned consumer", issue=(889,))}
    cases = [
        ("a copy of reach in another file", {".github/scripts/b.py": _COPY_REACH}, {}, True),
        ("a copy of actions_only", {".github/scripts/b.py": _COPY_ACTIONS}, {}, True),
        ("the home itself defining them", {".github/scripts/board_prove.py":
                                           _COPY_REACH + _COPY_ACTIONS}, {}, False),
        ("a thinned consumer, no exemption", {SKILL: _THIN}, {}, False),
        ("an inline mention loop left in the consumer", {SKILL: _INLINE}, {}, True),
        ("a consumer parsing the stage array itself", {SKILL: _THIN.replace(
            "import actions_only,", "import STAGE_ARRAY_RE, actions_only,")}, {}, True),
        ("the unthinned consumer passes only with its entry", {SKILL: _COPY_REACH},
         own_entry, False),
        ("the unthinned consumer without its entry", {SKILL: _COPY_REACH}, {}, True),
        ("a stale entry for a thinned consumer", {SKILL: _THIN}, own_entry, True),
        ("an entry for a missing file", {}, own_entry, True),
    ]
    problems = []
    for label, files, exempt, want_fail in cases:
        root = tempfile.mkdtemp(prefix="verify_board_prove_home_")
        try:
            for rel, text in files.items():
                path = os.path.join(root, rel)
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write(text)
            os.makedirs(os.path.join(root, ".github"), exist_ok=True)
            got = bool(check_single_home(root, exempt))
        finally:
            shutil.rmtree(root, ignore_errors=True)
        if got != want_fail:
            problems.append("single-home fixture {0!r}: failed={1}, expected {2}".format(
                label, got, want_fail))
        else:
            print("[ok] single-home fixture: {0}".format(label))
    return problems



def worktree_copy_fixture_cases():
    """R11: a checkout with a git worktree under the ignored .claude/worktrees/
    holds an untracked copy of board_prove.py; it must not be reported, while
    a tracked copy elsewhere still is."""
    import subprocess
    problems = []
    for label, tracked_copy, want_fail in (
            ("an untracked copy inside an ignored worktree directory", False, False),
            ("a tracked copy in another file", True, True)):
        root = tempfile.mkdtemp(prefix="verify_board_prove_wt_")
        try:
            files = {".gitignore": ".claude/worktrees/\n",
                     ".github/scripts/board_prove.py": _COPY_REACH,
                     ".claude/worktrees/wt/.github/scripts/board_prove.py": _COPY_REACH}
            if tracked_copy:
                files[".github/scripts/b.py"] = _COPY_REACH
            for rel, text in files.items():
                path = os.path.join(root, rel)
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write(text)
            git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com"]
            for args in (["init", "-q"], ["add", "-A"], ["commit", "-qm", "c"]):
                subprocess.run(git + args, cwd=root, check=True, capture_output=True)
            got = check_single_home(root, {})
        finally:
            shutil.rmtree(root, ignore_errors=True)
        if bool(got) != want_fail:
            problems.append("worktree fixture {0!r}: {1}".format(label, got or "did not fail"))
    return problems


def decide_step_rename_problems(workflow_text):
    """#889: board-loop.yml's prove `decide` step reads the merged PR's
    files from REST pulls/N/files and folds each `previous_filename` in
    through board_prove.pull_changed_paths(); `gh pr view --json files`
    carries no previous path, so a rename away from a path was missed."""
    doc = yaml.safe_load(workflow_text) or {}
    steps = (((doc.get("jobs") or {}).get("prove") or {}).get("steps")) or []
    run_text = next((st.get("run") or "" for st in steps if st.get("id") == "decide"), None)
    if run_text is None:
        return ["board-loop.yml's prove job has no `decide` step"]
    problems = []
    # The read's pattern, split so Gate 18's call scan never takes this
    # regex for a paginated gh call of its own.
    files_read = ("gh" + r" api --paginate \"repos/\$GITHUB_REPOSITORY"
                  r"/pulls/\$PR_NUMBER/files")
    if not re.search(files_read, run_text):
        problems.append("prove `decide` does not read REST pulls/$PR_NUMBER/files with --paginate")
    # A failed read must stop the step, not leave an empty list that
    # actions_only() reads as "no changed paths" (review of #1260).
    guarded = re.search(r"if ! " + files_read + r"[^\n]*\\\n[^\n]*; then\n\s*(?:echo [^\n]*\n\s*)?exit 1\n\s*fi\n", run_text)
    if not guarded:
        problems.append("prove `decide` does not stop the step when the pulls/$PR_NUMBER/files read fails")
    if "previous_filename" not in run_text or "pull_changed_paths(" not in run_text:
        problems.append("prove `decide` does not fold previous_filename in through pull_changed_paths()")
    if "--json files" in run_text:
        problems.append("prove `decide` still reads `gh pr view --json files`, which has no previous path")
    return problems


def decide_step_fixture_cases():
    """Each case fails without the check it tests."""
    with open(REPO_BOARD_LOOP, encoding="utf-8") as fh:
        real = fh.read()
    old_read = ('gh pr view "$PR_NUMBER" -R "$GITHUB_REPOSITORY" --json files '
                "--jq '[.files[].path]' > \"$RUNNER_TEMP/board-prove-paths.json\"")
    doc = yaml.safe_load(real)
    for st in doc["jobs"]["prove"]["steps"]:
        if st.get("id") == "decide":
            st["run"] = old_read + "\n" + st["run"].split("PYEOF", 1)[0].replace("pull_changed_paths(", "(")
    regressed = yaml.safe_dump(doc)
    unguarded = yaml.safe_load(real)
    for st in unguarded["jobs"]["prove"]["steps"]:
        if st.get("id") == "decide":
            st["run"] = st["run"].replace("if ! gh api", "gh api", 1)
    unguarded = yaml.safe_dump(unguarded)
    problems = []
    for label, text, want in (("the real board-loop.yml", real, False),
                              ("a decide step reading gh pr view --json files", regressed, True),
                              ("a decide step whose failed files read goes on", unguarded, True)):
        got = bool(decide_step_rename_problems(text))
        if got != want:
            problems.append("decide-step fixture {0!r}: problems={1}, expected {2}".format(label, got, want))
        else:
            print("[ok] decide-step fixture: {0}".format(label))
    return problems


def outcome_step_label(workflow_text, decide_outcome, actions_only="", directed_recovery="false", paused="",
                       close_outcome=""):
    """#889 (found by the code review of #1260): run board-loop.yml's prove
    `outcome` step's own script with the step outputs it reads filled in and
    return the run_label it writes, or None when the step is missing or its
    script fails."""
    doc = yaml.safe_load(workflow_text) or {}
    steps = (((doc.get("jobs") or {}).get("prove") or {}).get("steps")) or []
    step = next((st for st in steps if st.get("id") == "outcome"), None)
    if step is None:
        return None
    # One table for both the inline `${{ }}` and the step's env, so the
    # check holds whichever way the step reads an output (spec 132 moves
    # this step's inline reads into env).
    values = {"steps.killswitch-recheck.outputs.paused": paused,
              "steps.decide.outputs.actions-only": actions_only,
              "steps.decide.outcome": decide_outcome,
              "steps.close.outcome": close_outcome,
              "inputs.directed-recovery": directed_recovery}
    script = re.sub(r"\$\{\{\s*([^}]+?)\s*\}\}", lambda m: values.get(m.group(1), ""), step.get("run") or "")
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin")}
    for name, expr in (step.get("env") or {}).items():
        m = re.fullmatch(r"\$\{\{\s*([^}]+?)\s*\}\}", str(expr).strip())
        env[name] = ("" if not m else values.get(m.group(1), ""))
    with tempfile.TemporaryDirectory() as work:
        out = os.path.join(work, "out")
        open(out, "w").close()
        env["GITHUB_OUTPUT"] = out
        proc = subprocess.run(["bash", "-c", script], env=env, cwd=REPO_ROOT,
                              capture_output=True, text=True, timeout=60)
        if proc.returncode != 0:
            return None
        with open(out, encoding="utf-8") as fh:
            labels = [line[len("label="):] for line in fh.read().splitlines() if line.startswith("label=")]
    return labels[-1] if labels else None


def outcome_label_problems(workflow_text):
    """A failed or skipped `decide` skips the close step, so its run must
    never be labelled closed on merge evidence; a decide that succeeded and
    found no Actions-only change still is."""
    problems = []
    for outcome in ("failure", "skipped"):
        for recovery in ("false", "true"):
            label = outcome_step_label(workflow_text, outcome, directed_recovery=recovery)
            if (not label or "closed on merge evidence" in label or "could not decide" not in label
                    or ("(recovered)" in label) != (recovery == "true")):
                problems.append("prove outcome: a decide step with outcome {0!r} (directed-recovery {1}) "
                                "is labelled {2!r}, not as could-not-decide with the run's recovered "
                                "suffix".format(outcome, recovery, label))
    for recovery, want in (("false", "closed on merge evidence alone"),
                           ("true", "closed on merge evidence alone (recovered)")):
        label = outcome_step_label(workflow_text, "success", actions_only="false",
                                   directed_recovery=recovery, close_outcome="success")
        if label != want:
            problems.append("prove outcome: a successful decide and close with no Actions-only change "
                            "(directed-recovery {0}) is labelled {1!r}, not {2!r}".format(recovery, label, want))
    # #889 (found by the code review of #1294): a close step that was skipped
    # (a killswitch-recheck that failed before writing `paused`) or that
    # failed closed nothing, so its run is never labelled closed.
    for close in ("skipped", "failure"):
        for recovery, want in (("false", "prove: close not done"),
                               ("true", "prove (recovered): close not done")):
            label = outcome_step_label(workflow_text, "success", actions_only="false",
                                       directed_recovery=recovery, close_outcome=close)
            if label != want:
                problems.append("prove outcome: a close step with outcome {0!r} (directed-recovery {1}) "
                                "is labelled {2!r}, not {3!r}".format(close, recovery, label, want))
    return problems


def close_step_run(workflow_text, comment_fails, line_id=""):
    """#889 (found by the code review of #1404): run board-loop.yml's prove
    `close` step's own script with `gh` stubbed (`issue comment` fails when
    comment_fails) and return (exit status, the gh subcommands it called),
    or None when the step is missing."""
    doc = yaml.safe_load(workflow_text) or {}
    steps = (((doc.get("jobs") or {}).get("prove") or {}).get("steps")) or []
    step = next((st for st in steps if st.get("id") == "close"), None)
    if step is None:
        return None
    script = re.sub(r"\$\{\{\s*([^}]+?)\s*\}\}", "", step.get("run") or "")
    with tempfile.TemporaryDirectory() as work:
        log = os.path.join(work, "gh.log")
        stub = os.path.join(work, "gh")
        with open(stub, "w", encoding="utf-8") as fh:
            # The round-4 review of #1517: the backlog close guard reads the
            # issue (`gh api repos/o/r/issues/7`); an ordinary issue.
            fh.write('#!/usr/bin/env bash\necho "$1 $2" >> "$GH_LOG"\n'
                     'if [ "$1 $2" = "issue comment" ] && [ "$COMMENT_FAILS" = "1" ]; then exit 1; fi\n'
                     'if [ "$1" = "api" ] && [ "$#" = 2 ]; then echo \'{"number": 7, "title": "t", "labels": []}\'; fi\n'
                     'exit 0\n')
        os.chmod(stub, 0o755)
        env = {"PATH": work + os.pathsep + os.environ.get("PATH", "/usr/bin:/bin"),
               "GH_LOG": log, "COMMENT_FAILS": "1" if comment_fails else "0",
               "ISSUE_NUMBER": "7", "PR_NUMBER": "8", "REASON": "r", "RECOVERY": "false",
               "RECOVERY_NOTICE": "", "GITHUB_REPOSITORY": "o/r"}
        if line_id:
            env["BOARD_LINE_ID"] = line_id
        proc = subprocess.run(["bash", "-c", script], env=env, cwd=REPO_ROOT,
                              capture_output=True, text=True, timeout=60)
        calls = open(log, encoding="utf-8").read().splitlines() if os.path.exists(log) else []
    return proc.returncode, calls


def close_step_problems(workflow_text):
    """A close step whose proven comment could not be posted must fail (the
    outcome label reads its outcome) and must not close the issue without
    that comment; one whose gh calls succeed must succeed."""
    problems = []
    for line_id in ("", "bl-0000"):
        arm = "backlog-line" if line_id else "issue"
        got = close_step_run(workflow_text, comment_fails=True, line_id=line_id)
        if got is None:
            return ["prove close: no step with id: close in the prove job"]
        status, calls = got
        if status == 0:
            problems.append("prove close ({0} arm): a failed proven comment leaves the step "
                            "successful, so the run is labelled closed on merge evidence alone".format(arm))
        if "issue close" in calls:
            problems.append("prove close ({0} arm): the issue is closed although its proven comment "
                            "could not be posted".format(arm))
        status, calls = close_step_run(workflow_text, comment_fails=False, line_id=line_id)
        if status != 0:
            problems.append("prove close ({0} arm): the step fails although every gh call "
                            "succeeded".format(arm))
    return problems


def close_step_fixture_cases():
    """The check fails on a close step whose gh calls are unguarded (the
    pre-fix shape), and passes on the real board-loop.yml."""
    with open(REPO_BOARD_LOOP, encoding="utf-8") as fh:
        real = fh.read()
    doc = yaml.safe_load(real)
    for st in doc["jobs"]["prove"]["steps"]:
        if st.get("id") == "close":
            st["run"] = re.sub(r" \\\n\s*\|\| \{ echo \"::error::board-loop prove: [^\n]*\(#889\)\.\"; exit 1; \}",
                               "", st["run"])
    unguarded = yaml.safe_dump(doc, allow_unicode=True)
    problems = []
    if unguarded == yaml.safe_dump(yaml.safe_load(real), allow_unicode=True):
        problems.append("close-step fixture: the unguarded mutation changed nothing")
    for label, text, want in (("the real board-loop.yml", real, False),
                              ("a close step with unguarded gh calls", unguarded, True)):
        got = bool(close_step_problems(text))
        if got != want:
            problems.append("close-step fixture {0!r}: problems={1}, expected {2}".format(label, got, want))
    return problems


def outcome_label_fixture_cases():
    """The check fails on a step that ignores decide's outcome or the close
    step's (the pre-fix shapes), and passes on the real board-loop.yml."""
    with open(REPO_BOARD_LOOP, encoding="utf-8") as fh:
        real = fh.read()
    doc = yaml.safe_load(real)
    for st in doc["jobs"]["prove"]["steps"]:
        if st.get("id") == "outcome":
            st["run"] = st["run"].replace('[ "$DECIDE_OUTCOME" != "success" ]', "false", 1)
    regressed = yaml.safe_dump(doc, allow_unicode=True)
    doc = yaml.safe_load(real)
    for st in doc["jobs"]["prove"]["steps"]:
        if st.get("id") == "outcome":
            st["run"] = st["run"].replace('[ "$CLOSE_OUTCOME" != "success" ]', "false", 1)
    no_close = yaml.safe_dump(doc, allow_unicode=True)
    problems = []
    for label, text, want in (("the real board-loop.yml", real, False),
                              ("an outcome step that ignores decide's outcome", regressed, True),
                              ("an outcome step that ignores the close step's outcome", no_close, True)):
        got = bool(outcome_label_problems(text))
        if got != want:
            problems.append("outcome-label fixture {0!r}: problems={1}, expected {2}".format(label, got, want))
        else:
            print("[ok] outcome-label fixture: {0}".format(label))
    return problems


def check_nightly_edges(root):
    """-> (problems, wrappers): nightly_e2e_edges() on `root`'s tree reads at
    least one wrapper and every wrapper it names exists. No fixed count: the
    array is the source, so adding or removing a stage wrapper is not a
    failure (round-4 finding 9)."""
    import board_prove
    try:
        wrappers = board_prove.nightly_e2e_edges(root).get(board_prove.AUTO_RELEASE) or []
    except ValueError as exc:
        return ["nightly_e2e_edges() failed on {0}: {1}".format(root, exc)], []
    missing = [w for w in wrappers if not os.path.isfile(os.path.join(root, w))]
    if not wrappers or missing:
        return ["nightly_e2e_edges() read {0}; expected at least one wrapper, each an existing "
                "file (missing: {1})".format(wrappers, missing)], wrappers
    return [], wrappers


def nightly_edges_fixture_cases():
    """check_nightly_edges on small trees: two wrappers pass; a named wrapper
    that does not exist, and an array that cannot be parsed, fail."""
    array = ("jobs:\n  j:\n    steps:\n      - run: |\n          declare -A stage_file=(\n"
             "            [wing-commander-1-a.yml]=a.yml\n            [wing-commander-2-b.yml]=b.yml\n"
             "          )\n")
    wrappers = {".github/workflows/wing-commander-1-a.yml": "on: {}\n",
                ".github/workflows/wing-commander-2-b.yml": "on: {}\n"}
    cases = [
        ("two wrappers, both present", dict(wrappers), False),
        ("a named wrapper that does not exist",
         {".github/workflows/wing-commander-1-a.yml": "on: {}\n"}, True),
        ("an array that cannot be parsed", None, True),
    ]
    problems = []
    for label, files, want_fail in cases:
        root = tempfile.mkdtemp(prefix="verify_board_prove_nightly_")
        try:
            text = array if files is not None else "jobs: {}\n"
            for rel, body in dict(files or {}, **{".github/workflows/auto-release.yml": text}).items():
                path = os.path.join(root, rel)
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write(body)
            got = bool(check_nightly_edges(root)[0])
        finally:
            shutil.rmtree(root, ignore_errors=True)
        if got != want_fail:
            problems.append("nightly-edges fixture {0!r}: failed={1}, expected {2}".format(label, got, want_fail))
    return problems


from board_prove import fixtures_name_no_live_table  # noqa: E402,F401  (single home)


def run():
    failures = 0
    for changed_paths, expected in CASES:
        got, reason = actions_only(changed_paths)
        if got != expected:
            failures += 1
            print("::error::verify-board-prove: {0}: expected actions_only={1}, "
                  "got {2} ({3}).".format(changed_paths, expected, got, reason))
        else:
            print("[ok] {0}: actions_only={1} ({2})".format(changed_paths, got, reason))

    for changed_paths, expected in REDRIVE_CASES:
        got, reason = redrive_target(changed_paths, DISPATCHABLE, USES_GRAPH)
        if got != expected:
            failures += 1
            print("::error::verify-board-prove: {0}: expected redrive target "
                  "{1}, got {2} ({3}).".format(changed_paths, expected, got, reason))
        else:
            print("[ok] {0}: redrive={1} ({2})".format(changed_paths, got, reason))

    for workflow_text, inputs, expected in SAFE_TARGET_CASES:
        got = is_safe_redrive_target(workflow_text, inputs)
        if got != expected:
            failures += 1
            print("::error::verify-board-prove: is_safe_redrive_target({0!r}, {1!r}): "
                  "expected {2}, got {3}.".format(workflow_text, inputs, expected, got))
        else:
            print("[ok] is_safe_redrive_target(...): {0}".format(got))

    # #1161: a literal path mention is a whole path, never a substring of
    # a longer one (`.yml.bak`, `.pyc`, an `x`-prefixed `.github` root).
    mention_cases = [
        (WORKFLOW_REF_RE, "uses .github/workflows/a.yml.bak", []),
        (WORKFLOW_REF_RE, "uses x.github/workflows/a.yml", []),
        (WORKFLOW_REF_RE, "see ./.github/workflows/a.yml.", [".github/workflows/a.yml"]),
        (WORKFLOW_REF_RE, "'.github/workflows/a.yml'", [".github/workflows/a.yml"]),
        (SCRIPT_PATH_RE, "python3 .github/scripts/foo.pyc", []),
        (SCRIPT_PATH_RE, "python3 .github/scripts/foo.py.bak", []),
        (SCRIPT_PATH_RE, "python3 .github/scripts/foo.py", [(".github/scripts/foo.py")]),
        (SCRIPT_PATH_RE, "bash .github/scripts/run-it.sh", [".github/scripts/run-it.sh"]),
        (SCRIPT_PATH_RE, "bash .github/scripts/run-it.sh.bak", []),
        (SCRIPT_PATH_RE, "python3 .github/scripts/run-it.py", []),
        (SCRIPT_PATH_RE, 'bash "${GITHUB_ACTION_PATH:-}/../../scripts/run-it.sh"', [".github/scripts/run-it.sh"]),
        (SCRIPT_PATH_RE, 'python3 -I "${GITHUB_ACTION_PATH}/../../scripts/foo.py"', [".github/scripts/foo.py"]),
    ]
    for regex, text, expected in mention_cases:
        got = [m.group(0) if regex is WORKFLOW_REF_RE else
               ".github/scripts/{0}".format(m.group(1) or m.group(2) or m.group(3))
               for m in regex.finditer(text)]
        if got != expected:
            failures += 1
            print("::error::verify-board-prove: mention scan of {0!r}: expected "
                  "{1}, got {2}.".format(text, expected, got))
        else:
            print("[ok] mention scan of {0!r} = {1}".format(text, got))

    # #889: mention_edges() matches the whole changed path, never a prefix
    # of a longer one; a sentence-ending `.` or a closing quote still counts.
    edge_cases = [
        ("run: bash .github/scripts/a.sh.bak\n", False),
        ("run: bash .github/scripts/a.shx\n", False),
        ("run: bash x.github/scripts/a.sh\n", False),
        ("run: ls .github/scripts/a.sh/x\n", False),
        ("run: bash .github/scripts/a.sh\n", True),
        ("run: echo 'see ./.github/scripts/a.sh.'\n", True),
        ("run: bash \".github/scripts/a.sh\"\n", True),
    ]
    previous_cwd = os.getcwd()
    for text, expected in edge_cases:
        root = tempfile.mkdtemp(prefix="verify_board_prove_mention_")
        try:
            os.makedirs(os.path.join(root, ".github", "workflows"))
            with open(os.path.join(root, ".github", "workflows", "w.yml"), "w", encoding="utf-8") as fh:
                fh.write(text)
            os.chdir(root)
            got = bool(mention_edges([".github/scripts/a.sh"])[".github/scripts/a.sh"])
        finally:
            os.chdir(previous_cwd)
            shutil.rmtree(root, ignore_errors=True)
        if got != expected:
            failures += 1
            print("::error::verify-board-prove: mention_edges over {0!r}: expected an edge={1}, "
                  "got {2}.".format(text, expected, got))
        else:
            print("[ok] mention_edges over {0!r}: edge={1}".format(text, got))

    # #889 (found while fixing the verify-proof-list flake in #1322): a
    # composite directory's files come from git in a working tree, so the
    # ignored `__pycache__/*.pyc` a live checkout holds after importing a
    # `_shared` script is no edge, in either scan.
    root = tempfile.mkdtemp(prefix="verify_board_prove_ignored_")
    try:
        tree = {".gitignore": "__pycache__/\n",
                ".github/workflows/w.yml": "on: push\njobs:\n  j:\n    steps:\n"
                                           "      - uses: ./.github/actions/c\n",
                ".github/actions/c/action.yml": "runs: {}\n",
                ".github/actions/c/__pycache__/m.cpython-313.pyc": "pyc"}
        for rel, text in tree.items():
            os.makedirs(os.path.dirname(os.path.join(root, rel)) or root, exist_ok=True)
            with open(os.path.join(root, rel), "w", encoding="utf-8") as fh:
                fh.write(text)
        subprocess.run(["git", "init", "-q", root], check=True)
        os.chdir(root)
        _d, graph = scan_dispatchable_and_uses_graph(".github/workflows")
        got = {"whole-workflow": graph.get(".github/workflows/w.yml", []),
               "per-job": scan_job_uses_graph(".github/workflows/w.yml").get("j", [])}
    finally:
        os.chdir(previous_cwd)
        shutil.rmtree(root, ignore_errors=True)
    for scan, refs in got.items():
        if refs != [".github/actions/c/action.yml"]:
            failures += 1
            print("::error::verify-board-prove: {0} scan of a composite holding a git-ignored "
                  "__pycache__ file referenced {1}; expected only its action.yml.".format(scan, refs))
        else:
            print("[ok] {0} scan skips a composite's git-ignored files".format(scan))

    # #889 (found by the code review of #1387): board-loop.yml's scan reaches
    # every first-party module each board_*.py imports, and the proof list's
    # workflow every one wc_proof_list.py imports, wherever in the file it is
    # imported -- a module imported only inside a function, or only by a
    # wc_*.py helper, is otherwise a change no proof reaches. The imports are
    # read here with this gate's own AST walk, not board_prove's.
    os.chdir(REPO_ROOT)
    try:
        _d, live_graph = scan_dispatchable_and_uses_graph(".github/workflows")
    finally:
        os.chdir(previous_cwd)
    importers = [(path, ".github/workflows/board-loop.yml") for path in
                 sorted(glob.glob(os.path.join(REPO_ROOT, ".github", "scripts", "board_*.py")))]
    importers.append((os.path.join(REPO_ROOT, ".github", "scripts", "wc_proof_list.py"),
                      ".github/workflows/wing-commander-proof-list.yml"))
    for importer, workflow in importers:
        workflow_reach = set(live_graph.get(workflow, []))
        with open(importer, encoding="utf-8") as fh, warnings.catch_warnings():
            warnings.simplefilter("ignore")  # a module's own escape-sequence warnings
            tree = ast.parse(fh.read())
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                imported.add(node.module.split(".")[0])
            elif isinstance(node, ast.Import):
                imported.update(alias.name.split(".")[0] for alias in node.names)
        first_party = {".github/scripts/{0}.py".format(m) for m in imported
                       if os.path.isfile(os.path.join(REPO_ROOT, ".github", "scripts", m + ".py"))}
        unreached = sorted(first_party - workflow_reach)
        if os.path.basename(importer) == "board_prove.py" and not first_party:
            unreached = ["<board_prove.py imports no first-party module>"]
        if os.path.basename(importer) == "wc_proof_list.py" and (
                ".github/scripts/wc_proof_list.py" not in workflow_reach):
            unreached.append("<wc_proof_list.py itself>")
        if unreached:
            failures += 1
            print("::error::verify-board-prove: {0}'s scan does not reach {1}, which "
                  "{2} imports.".format(os.path.basename(workflow), unreached,
                                        os.path.basename(importer)))
        else:
            print("[ok] {0}'s scan reaches every first-party import of {1}".format(
                os.path.basename(workflow), os.path.basename(importer)))

    # #889: the uses-graph over a synthetic tree -- a function-level import,
    # a wc_*.py imported only by another wc_*.py, an import cycle, a `.sh`
    # run by path, and stdlib/third-party imports that are no path. The
    # per-job scan follows module-level imports only (_script_import_graph()),
    # so it reaches neither function-level import (board_nested, wc_leaf).
    tree_files = {
        ".github/workflows/w.yml": (
            "on: push\njobs:\n  j:\n    steps:\n"
            "      - run: python3 .github/scripts/board_a.py\n"
            "      - run: python3 .github/scripts/wc_top.py\n"
            "      - run: bash .github/scripts/do-thing.sh\n"),
        ".github/scripts/board_a.py": "import json\n\ndef f():\n    import board_nested\n",
        ".github/scripts/board_nested.py": "import os.path\nimport yaml\n",
        ".github/scripts/wc_top.py": "from wc_mid import x\n",
        ".github/scripts/wc_mid.py": "def g():\n    from wc_leaf import y\n",
        ".github/scripts/wc_leaf.py": "import wc_mid\nfrom collections import namedtuple\n",
        ".github/scripts/do-thing.sh": "#!/bin/sh\n",
        ".github/scripts/wc_unrun.py": "",
    }
    expected = {
        "whole-workflow": {".github/scripts/" + n for n in (
            "board_a.py", "board_nested.py", "wc_top.py", "wc_mid.py", "wc_leaf.py", "do-thing.sh")},
        "per-job": {".github/scripts/" + n for n in ("board_a.py", "wc_top.py", "wc_mid.py", "do-thing.sh")},
    }
    root = tempfile.mkdtemp(prefix="verify_board_prove_imports_")
    try:
        for rel, text in tree_files.items():
            os.makedirs(os.path.dirname(os.path.join(root, rel)), exist_ok=True)
            with open(os.path.join(root, rel), "w", encoding="utf-8") as fh:
                fh.write(text)
        os.chdir(root)
        _d, graph = scan_dispatchable_and_uses_graph(".github/workflows")
        got = {"whole-workflow": set(graph.get(".github/workflows/w.yml", [])),
               "per-job": set(scan_job_uses_graph(".github/workflows/w.yml").get("j", []))}
    finally:
        os.chdir(previous_cwd)
        shutil.rmtree(root, ignore_errors=True)
    for scan, refs in got.items():
        for path, why in ((".github/scripts/board_nested.py", "a function-level import"),
                          (".github/scripts/wc_leaf.py", "a wc_*.py imported only by a wc_*.py"),
                          (".github/scripts/do-thing.sh", "a .sh run by path")):
            if path not in expected[scan]:
                continue
            if path not in refs:
                failures += 1
                print("::error::verify-board-prove: {0} scan misses {1} ({2}).".format(scan, path, why))
            else:
                print("[ok] {0} scan reaches {1} ({2})".format(scan, path, why))
        if refs != expected[scan]:
            failures += 1
            print("::error::verify-board-prove: {0} scan of the import fixture referenced {1}; "
                  "expected {2} (no stdlib/third-party name, no unrun module).".format(
                      scan, sorted(refs), sorted(expected[scan])))
        else:
            print("[ok] {0} scan: stdlib/third-party imports are no path, the cycle "
                  "terminates".format(scan))

    # #889 (found by review-until-clean pass 1 of #1389): a function-level
    # import in a module every job loads must not make a later job the
    # directed stage for a helper only an earlier job runs. Here prove loads
    # board_mux, which imports board_helper only inside a function; triage
    # runs board_helper itself.
    tree_files = {
        ".github/workflows/board-loop.yml": (
            "on: push\njobs:\n"
            "  triage:\n    steps:\n      - run: python3 .github/scripts/board_helper.py\n"
            "  prove:\n    steps:\n      - run: python3 .github/scripts/board_mux.py\n"),
        ".github/scripts/board_helper.py": "",
        ".github/scripts/board_mux.py": "import json\n\ndef decide():\n    import board_helper\n",
    }
    root = tempfile.mkdtemp(prefix="verify_board_prove_directed_")
    try:
        for rel, text in tree_files.items():
            os.makedirs(os.path.dirname(os.path.join(root, rel)), exist_ok=True)
            with open(os.path.join(root, rel), "w", encoding="utf-8") as fh:
                fh.write(text)
        os.chdir(root)
        stage = directed_stage([".github/scripts/board_helper.py"],
                               scan_job_uses_graph(".github/workflows/board-loop.yml"), aimable_jobs)
    finally:
        os.chdir(previous_cwd)
        shutil.rmtree(root, ignore_errors=True)
    if stage != "triage":
        failures += 1
        print("::error::verify-board-prove: directed_stage aimed a change to a helper only triage "
              "runs at {0!r}; prove reaches it only through a function-level import.".format(stage))
    else:
        print("[ok] a function-level import does not make prove the directed stage")

    # #889 (found by review-until-clean pass 2 of #1389): a module that does
    # not parse falls back to line regexes, and the module-level reading
    # keeps the old graph's column-0 rule -- an indented import there is a
    # function-level one the per-job scan must not gain.
    from board_prove import _imported_names  # noqa: E402
    unparsable = "import board_top\n\ndef f(:\n    import board_inner\n"
    for nested, want in ((True, {"board_top", "board_inner"}), (False, {"board_top"})):
        got_names = set(_imported_names(unparsable, nested))
        if got_names != want:
            failures += 1
            print("::error::verify-board-prove: an unparsable module's {0} imports read as {1}; "
                  "expected {2}.".format("nested" if nested else "module-level",
                                         sorted(got_names), sorted(want)))
        else:
            print("[ok] an unparsable module's {0} imports fall back to the right regex".format(
                "nested" if nested else "module-level"))

    # #889 (found by review-until-clean pass 2 of #1389): board-loop's prove
    # job, through the per-job scan (module-level imports only), reaches
    # every first-party module board_prove.py imports at module level -- so
    # the decide step's directed stage covers a change to one, and moving
    # such an import into a function shows up here.
    with open(os.path.join(REPO_ROOT, ".github", "scripts", "board_prove.py"), encoding="utf-8") as fh:
        module_level = {".github/scripts/{0}.py".format(m)
                        for m in _imported_names(fh.read(), nested=False)
                        if os.path.isfile(os.path.join(REPO_ROOT, ".github", "scripts", m + ".py"))}
    os.chdir(REPO_ROOT)
    try:
        prove_reach = set(scan_job_uses_graph(".github/workflows/board-loop.yml").get("prove", []))
    finally:
        os.chdir(previous_cwd)
    missing = sorted((module_level | {".github/scripts/wc_repo_files.py"}) - prove_reach)
    if missing:
        failures += 1
        print("::error::verify-board-prove: board-loop's prove job (per-job scan) does not reach "
              "{0}, which board_prove.py must import at module level.".format(missing))
    else:
        print("[ok] board-loop's prove job reaches board_prove.py's module-level imports {0}".format(
            sorted(module_level)))
    # #889: a rename away from a path changes that path too. The prove
    # decide step reads REST pulls/N/files, whose `previous_filename`
    # `gh pr view --json files` does not carry.
    renamed = [{"filename": "docs/x.yml", "previous_filename": ".github/workflows/x.yml"},
               {"filename": "docs/y.md"}, {"filename": "docs/y.md"}]
    got_paths = pull_changed_paths(renamed)
    want_paths = ["docs/x.yml", ".github/workflows/x.yml", "docs/y.md"]
    if got_paths != want_paths or actions_only(got_paths)[0] is not True:
        failures += 1
        print("::error::verify-board-prove: pull_changed_paths({0}) = {1}, expected {2} "
              "(actions_only True).".format(renamed, got_paths, want_paths))
    else:
        print("[ok] pull_changed_paths: a rename away from a workflow is an Actions change")

    for changed_paths, expected in DIRECTED_STAGE_CASES:
        got = directed_stage(changed_paths, JOB_USES_GRAPH, aimable_jobs)
        if got != expected:
            failures += 1
            print("::error::verify-board-prove: directed_stage({0}): expected "
                  "{1}, got {2}.".format(changed_paths, expected, got))
        else:
            print("[ok] directed_stage({0}) = {1}".format(changed_paths, got))

    for target_workflow, target_job, expected in JOINS_DIRECTED_GROUP_CASES:
        got = joins_directed_group(target_workflow, target_job, aimable_jobs)
        if got != expected:
            failures += 1
            print("::error::verify-board-prove: joins_directed_group({0}, {1}): "
                  "expected {2}, got {3}.".format(target_workflow, target_job, expected, got))
        else:
            print("[ok] joins_directed_group({0}, {1}) = {2}".format(target_workflow, target_job, got))

    # External-target cases (FR-004/FR-001): a workflow sharing this
    # repository's own board-loop group must read as joining it (False);
    # one with a genuinely distinct group must read as not joining (True).
    # release.yml is a real, checked-in workflow with its own distinct
    # group (wing-commander-release) -- an integration case, not only a
    # synthetic fixture, same discipline as the real-tree check below.
    release_yml = os.path.join(REPO_WORKFLOWS_DIR, "release.yml")
    got = joins_directed_group(release_yml, "release", aimable_jobs)
    if got is not True:
        failures += 1
        print("::error::verify-board-prove: joins_directed_group(release.yml, ...): "
              "expected True (distinct group), got {0}.".format(got))
    else:
        print("[ok] joins_directed_group(release.yml, ...) = True (distinct group)")

    with tempfile.NamedTemporaryFile(mode="w", suffix=".yml", delete=False, encoding="utf-8") as fh:
        fh.write("on: workflow_dispatch\nconcurrency:\n  group: wing-commander-board-loop\n"
                  "jobs:\n  x:\n    runs-on: ubuntu-latest\n    steps: []\n")
        shared_group_path = fh.name
    try:
        got = joins_directed_group(shared_group_path, "x", aimable_jobs)
        if got is not False:
            failures += 1
            print("::error::verify-board-prove: joins_directed_group(shared group fixture): "
                  "expected False, got {0}.".format(got))
        else:
            print("[ok] joins_directed_group(shared group fixture) = False")
    finally:
        os.unlink(shared_group_path)

    # specs/096-durable-prove-entry research.md D8: read_job_concurrency_group()
    # extracted from joins_directed_group()'s own inline tree-read above --
    # a job-level (not workflow-level) concurrency.group: read, against a
    # fixture board-loop.yml.
    with tempfile.NamedTemporaryFile(mode="w", suffix=".yml", delete=False, encoding="utf-8") as fh:
        fh.write(
            "on: pull_request\n"
            "jobs:\n"
            "  prove-gate:\n"
            "    runs-on: ubuntu-latest\n"
            "    concurrency:\n"
            "      group: example-prove-group\n"
            "    steps: []\n"
            "  no-group-job:\n"
            "    runs-on: ubuntu-latest\n"
            "    steps: []\n"
        )
        read_job_group_fixture_path = fh.name
    try:
        got = read_job_concurrency_group(read_job_group_fixture_path, "prove-gate")
        if got != "example-prove-group":
            failures += 1
            print("::error::verify-board-prove: read_job_concurrency_group(fixture, prove-gate): "
                  "expected 'example-prove-group', got {0!r}.".format(got))
        else:
            print("[ok] read_job_concurrency_group(fixture, prove-gate) = 'example-prove-group'")

        got = read_job_concurrency_group(read_job_group_fixture_path, "no-group-job")
        if got != "":
            failures += 1
            print("::error::verify-board-prove: read_job_concurrency_group(fixture, no-group-job): "
                  "expected '', got {0!r}.".format(got))
        else:
            print("[ok] read_job_concurrency_group(fixture, no-group-job) = ''")

        got = read_job_concurrency_group(read_job_group_fixture_path, "does-not-exist")
        if got != "":
            failures += 1
            print("::error::verify-board-prove: read_job_concurrency_group(fixture, does-not-exist): "
                  "expected '', got {0!r}.".format(got))
        else:
            print("[ok] read_job_concurrency_group(fixture, does-not-exist) = ''")
    finally:
        os.unlink(read_job_group_fixture_path)

    for name, text, expected in SCRIPT_IMPORT_CASES:
        got = _resolve_script_imports(text)
        if got != expected:
            failures += 1
            print("::error::verify-board-prove: _resolve_script_imports {0}: "
                  "expected {1!r}, got {2!r}.".format(name, expected, got))
        else:
            print("[ok] _resolve_script_imports {0} = {1!r}".format(name, got))

    paths, graph, expected_closure = TRANSITIVE_SCRIPT_IMPORT_CASE
    got_closure = _close_script_imports(paths, graph)
    if got_closure != expected_closure:
        failures += 1
        print("::error::verify-board-prove: _close_script_imports transitive "
              "chain: expected {0!r}, got {1!r}.".format(expected_closure, got_closure))
    else:
        print("[ok] _close_script_imports transitive chain = {0!r}".format(got_closure))

    # T049's composite case, against the real tree: wing-commander-board-
    # stop-check's own action.yml loads board_stop_check.py via the
    # sys.path.insert idiom (T047), and select/triage/review/readiness all
    # `uses:` that composite -- confirm at least one real job resolves it.
    real_job_uses_graph_for_composite = scan_job_uses_graph(".github/workflows/board-loop.yml")
    composite_resolved = any(
        ".github/scripts/board_stop_check.py" in referenced
        for referenced in real_job_uses_graph_for_composite.values()
    )
    if not composite_resolved:
        failures += 1
        print("::error::verify-board-prove: no job in board-loop.yml's own "
              "job-uses-graph resolves board_stop_check.py through "
              "wing-commander-board-stop-check's own action.yml (T047) on "
              "the checked-out tree.")
    else:
        print("[ok] a composite's own action.yml script import "
              "(board_stop_check.py via wing-commander-board-stop-check) "
              "resolves on the checked-out tree")

    for run_list_json, own_run_id, expected in DIRECTED_PROOF_GROUP_BUSY_CASES:
        got = directed_proof_group_busy(run_list_json, own_run_id)
        if got != expected:
            failures += 1
            print("::error::verify-board-prove: directed_proof_group_busy({0}, {1}): "
                  "expected {2}, got {3}.".format(run_list_json, own_run_id, expected, got))
        else:
            print("[ok] directed_proof_group_busy({0}, {1}) = {2}".format(run_list_json, own_run_id, got))

    for name, args, expected in OUTCOME_REASON_CASES:
        got = outcome_reason(*args)
        if got != expected:
            failures += 1
            print("::error::verify-board-prove: outcome_reason {0}: expected "
                  "{1!r}, got {2!r}.".format(name, expected, got))
        else:
            print("[ok] outcome_reason {0} = {1!r}".format(name, got))

    if "excluded" not in OUTCOME_REASONS:
        failures += 1
        print("::error::verify-board-prove: OUTCOME_REASONS lacks 'excluded' (specs/148).")
    for name, why, names_label in EXCLUDED_EFFECT_CASES:
        effect = directed_run_effect(why)
        problems = []
        if not effect["issue_open"] or effect["recoverable"]:
            problems.append("issue must stay open and not be recoverable")
        if effect["outcome_reason"] != "excluded" or effect["marker_step"] != "prove":
            problems.append("marker must be step=prove outcome_reason=excluded")
        if effect["metrics_label"] != "proof: not proven, target excluded":
            problems.append("wrong metrics label")
        if "Actions" in effect["comment"] or "proof did not run" not in effect["comment"]:
            problems.append("comment must say the proof did not run, without the Actions tab")
        if names_label and "remove that label and re-dispatch" not in effect["comment"]:
            problems.append("board:stalled comment must tell the maintainer to remove the label")
        if problems:
            failures += 1
            print("::error::verify-board-prove: directed_run_effect {0}: {1}".format(
                name, "; ".join(problems)))
        else:
            print("[ok] directed_run_effect {0}".format(name))

    # Integration check, not just fixtures: the synthetic DISPATCHABLE/
    # SAFE_TARGET_CASES above can all pass while scan_dispatchable_and_uses_graph()
    # filters every REAL workflow in this repository out to an empty set
    # (this is exactly how the redrive mechanism went dead for every
    # workflow, including board-loop.yml itself, without failing CI --
    # board-loop.yml lacked the run-name/attempt-token wiring
    # is_safe_redrive_target() requires). board-loop.yml is its own
    # documented redrive target (REDRIVE_CASES case 1 above); assert it
    # actually is one on the checked-out tree, not only in a fixture.
    real_dispatchable, _real_uses_graph = scan_dispatchable_and_uses_graph(REPO_WORKFLOWS_DIR)
    real_dispatchable_basenames = {p.rsplit("/", 1)[-1] for p in real_dispatchable}
    if "board-loop.yml" not in real_dispatchable_basenames:
        failures += 1
        print("::error::verify-board-prove: board-loop.yml is not in the real "
              "repository's dispatchable set ({0}) -- the redrive/prove "
              "mechanism cannot re-drive itself, and a merge that changes only "
              "board-loop.yml's own logic can never be proven.".format(sorted(real_dispatchable_basenames)))
    else:
        print("[ok] board-loop.yml is a real, safe redrive target on the checked-out tree")

    # research.md D4: "a future edit narrowing or removing the split fails
    # loudly rather than silently reintroducing the deadlock" -- read the
    # real, checked-out board-loop.yml's own per-job concurrency.group:
    # expressions and assert the directed pair's literally differs from
    # every ordinary job's.
    with open(REPO_BOARD_LOOP, encoding="utf-8") as fh:
        real_board_loop = yaml.safe_load(fh.read())
    real_jobs = real_board_loop.get("jobs") or {}
    directed_groups = {
        job: (real_jobs.get(job) or {}).get("concurrency", {}).get("group")
        for job in ("prove-gate", "prove")
    }
    ordinary_groups = {
        job: (real_jobs.get(job) or {}).get("concurrency", {}).get("group")
        for job in ("select", "triage", "route", "fix", "review", "readiness")
    }
    for job, group in directed_groups.items():
        if not group:
            failures += 1
            print("::error::verify-board-prove: {0}'s own concurrency.group: "
                  "is missing on the checked-out tree.".format(job))
            continue
        clashes = [oj for oj, og in ordinary_groups.items() if og == group]
        if clashes:
            failures += 1
            print("::error::verify-board-prove: {0}'s own concurrency.group: "
                  "expression is byte-identical to {1}'s -- the directed/"
                  "ordinary split (research.md D3) has been narrowed or "
                  "removed.".format(job, clashes))
        else:
            print("[ok] {0}'s own concurrency.group: expression differs from "
                  "every ordinary job's on the checked-out tree".format(job))
        normalized = " ".join(str(group).split())
        if normalized != DIRECTED_GROUP_EXPR:
            failures += 1
            print("::error::verify-board-prove: {0}'s own concurrency.group: "
                  "expression is not the canonical directed-proof split.\n"
                  "  expected: {1}\n  found:    {2}\n"
                  "A group that differs from the ordinary jobs' but still "
                  "resolves to wing-commander-board-loop on its directed "
                  "branch reintroduces the deadlock (research.md D4).".format(
                      job, DIRECTED_GROUP_EXPR, normalized))
        else:
            print("[ok] {0}'s own concurrency.group: expression matches the "
                  "canonical directed-proof split byte-for-byte".format(job))

    # research.md D5/FR-014/FR-021 (T048): every board_*.py helper resolves
    # to at least one stage of board-loop.yml on the checked-out tree --
    # completing T024's real-tree assertion, the same discipline that would
    # have caught the dispatchable-set bug this feature fixes had it
    # existed before PR #451.
    real_job_uses_graph = scan_job_uses_graph(".github/workflows/board-loop.yml")
    all_referenced = set()
    for referenced in real_job_uses_graph.values():
        all_referenced.update(referenced)
    real_helpers = sorted(
        p.replace(os.sep, "/") for p in glob.glob(os.path.join(REPO_ROOT, ".github", "scripts", "board_*.py")))
    unreachable_helpers = []
    for helper in real_helpers:
        rel = ".github/scripts/" + os.path.basename(helper)
        if rel not in all_referenced:
            unreachable_helpers.append(rel)
    if unreachable_helpers:
        failures += 1
        print("::error::verify-board-prove: {0} resolve(s) to no job in "
              "board-loop.yml's own job-uses-graph on the checked-out tree "
              "-- FR-014 requires every board_*.py helper reach at least "
              "one stage.".format(unreachable_helpers))
    else:
        print("[ok] every .github/scripts/board_*.py helper ({0}) resolves "
              "to at least one job in board-loop.yml's own job-uses-graph "
              "on the checked-out tree".format(len(real_helpers)))

    for problem in (single_home_fixture_cases() + fixtures_name_no_live_table(single_home_fixture_cases)
                    + worktree_copy_fixture_cases()):
        failures += 1
        print("::error::verify-board-prove: {0}".format(problem))
    for problem in check_single_home(REPO_ROOT, EXEMPT_REACH_COPIES):
        failures += 1
        print("::error::verify-board-prove: {0}".format(problem))
    print("[ok] the reach computation has one home (board_prove.py)")

    for problem in decide_step_fixture_cases():
        failures += 1
        print("::error::verify-board-prove: {0}".format(problem))
    with open(REPO_BOARD_LOOP, encoding="utf-8") as fh:
        for problem in decide_step_rename_problems(fh.read()):
            failures += 1
            print("::error::verify-board-prove: {0}".format(problem))

    for problem in outcome_label_fixture_cases():
        failures += 1
        print("::error::verify-board-prove: {0}".format(problem))
    with open(REPO_BOARD_LOOP, encoding="utf-8") as fh:
        for problem in outcome_label_problems(fh.read()):
            failures += 1
            print("::error::verify-board-prove: {0}".format(problem))

    for problem in close_step_fixture_cases():
        failures += 1
        print("::error::verify-board-prove: {0}".format(problem))
    with open(REPO_BOARD_LOOP, encoding="utf-8") as fh:
        for problem in close_step_problems(fh.read()):
            failures += 1
            print("::error::verify-board-prove: {0}".format(problem))

    import board_prove  # noqa: E402
    problems, wrappers = check_nightly_edges(REPO_ROOT)
    problems += nightly_edges_fixture_cases()
    for problem in problems:
        failures += 1
        print("::error::verify-board-prove: {0}".format(problem))
    if not problems:
        print("[ok] nightly_e2e_edges() reads the {0} wrapper files of auto-release.yml".format(len(wrappers)))
    graph = {"a.yml": ["b.yml"], "b.yml": [".github/x.sh"]}
    if board_prove.reach("a.yml", graph) != {"a.yml", "b.yml", ".github/x.sh"}:
        failures += 1
        print("::error::verify-board-prove: reach() did not close transitively.")
    if board_prove.runs_of_its_own(os.path.join(REPO_WORKFLOWS_DIR, "implement.yml")):
        failures += 1
        print("::error::verify-board-prove: implement.yml (workflow_call only) reported runs of its own.")

    print("verify-board-prove: {0} failure(s).".format(failures))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(run())

#!/usr/bin/env python3
"""Gate (unnumbered) -- the merge re-drive step decides every merge by code
and never claims a proof (specs/141-merge-candidate-redrive).

Drives .github/scripts/tests/merge-redrive/*.json through merge_redrive.py
(one fixture per branch: SC-007), checks that no body it renders says a change
is "proven" (SC-003), checks the workflow's shape (write permissions on the
one job, no agent, default-branch guard and kill switch; FR-013..FR-016) and
fails when a copy of the shared rules reappears in a workflow or another
script (SC-006). Each check is shown to fail by mutating a copy in memory.
"""
import contextlib
import glob
import json
import os
import re
import sys

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import merge_redrive as mr  # noqa: E402
import board_item_marker as bim  # noqa: E402

REPO = os.path.dirname(os.path.dirname(HERE))
FIXTURES = os.path.join(HERE, "tests", "merge-redrive")
WORKFLOW = os.path.join(REPO, ".github", "workflows", "wing-commander-merge-redrive.yml")
SCRIPT = os.path.join(HERE, "merge_redrive.py")
PROVEN_RE = re.compile(r"\bproven\b", re.I)
# The shared rules each have one home (board_prove.py): a def of one of these
# in a workflow's run text or another script is a copy.
SHARED_RULE_DEFS = ("actions_only", "redrive_target", "is_safe_redrive_target",
                    "reaching_workflows", "merge_driver")
# Scripts that may name them: the home, this module's imports, the gates.
RULE_HOMES = ("board_prove.py", "merge_redrive.py")
ALL_FIXTURE_NAMES = (
    "needs-run-dispatchable", "candidate-success", "candidate-failure",
    "candidate-run-sha-differs", "needs-no-run", "nothing-reaches", "event-only",
    "all-paused", "paused-and-eligible", "agent-bearing-only", "board-loop-only",
    "board-loop-driven", "already-acted", "kill-switch-set", "non-default-ref")


def load_fixtures(directory):
    out = {}
    for path in sorted(glob.glob(os.path.join(directory, "*.json"))):
        with open(path, encoding="utf-8") as fh:
            out[os.path.basename(path)[:-5]] = json.load(fh)
    return out


def check_fixture(name, fx):
    """[problem] for one fixture: the decision, the finish and the body rules."""
    problems = []
    decision = mr.decide_from_facts(fx["facts"])
    for key, want in fx["expect"].items():
        if decision.get(key) != want:
            problems.append("{0}: decision {1} = {2!r}, expected {3!r}".format(
                name, key, decision.get(key), want))
    if decision["action"] == "stop":
        return problems
    bodies = []
    if decision["action"] == "notice":
        bodies.append(mr.notice_body(decision["pr"], decision["reason"], decision["reaching"]))
    if "run" in fx:
        kind, reason, body = mr.finish(decision, fx["run"], fx.get("merge_sha"))
        bodies.append(body)
        want = fx.get("expect_finish") or {}
        if want.get("kind") and kind != want["kind"]:
            problems.append("{0}: finish kind {1!r}, expected {2!r}".format(name, kind, want["kind"]))
        if want.get("reason") and reason != want["reason"]:
            problems.append("{0}: finish reason {1!r}, expected {2!r}".format(name, reason, want["reason"]))
        for text in want.get("contains", ()):
            if text not in body:
                problems.append("{0}: body lacks {1!r}".format(name, text))
        for text in want.get("absent", ()):
            if text in body:
                problems.append("{0}: body has {1!r}".format(name, text))
    for body in bodies:
        if PROVEN_RE.search(body):
            problems.append("{0}: a body says 'proven' (SC-003)".format(name))
        parsed = mr.parse_marker(body.splitlines()[0])
        if not parsed:
            problems.append("{0}: a body does not start with the marker".format(name))
    return problems


def check_fixture_set(fixtures):
    problems = []
    for name in ALL_FIXTURE_NAMES:
        if name not in fixtures:
            problems.append("fixture {0}.json is missing (SC-007)".format(name))
    for name, fx in fixtures.items():
        problems += check_fixture(name, fx)
    return problems


def check_outcome_rules():
    problems = []
    cases = [(("success", "found", "false"), "success"), (("failure", "found", "false"), "failure"),
             (("timeout", "found", "false"), "unfinished"), (("cancelled", "found", "false"), "displaced"),
             (("", "ambiguous", "false"), "uncorrelated"), (("", "not-observed", "false"), "not-started"),
             (("", "", "true"), "not-started")]
    for args, want in cases:
        got = mr.classify_outcome(*args)
        if got != want:
            problems.append("classify_outcome{0} = {1!r}, expected {2!r}".format(args, got, want))
    for outcome, want in (("success", "candidate"), ("failure", "candidate"),
                          ("unfinished", "set-apart"), ("paused", "set-apart")):
        if mr.attempt_status(outcome) != want:
            problems.append("attempt_status({0!r}) is not {1}".format(outcome, want))
    marker = mr.build_marker("candidate", "success", 5)
    if mr.parse_marker(marker) != {"kind": "candidate", "reason": "success", "run": "5"}:
        problems.append("the marker does not round-trip")
    # The wrapper's one home is board_item_marker (verify-convergence-single-home).
    if bim.read_marker_payload(marker, *bim.marker_regexes(mr.MARKER_NAME)) != {
            "kind": "candidate", "reason": "success", "run": "5"}:
        problems.append("the marker is not board_item_marker's render_marker() shape")
    if not mr.is_agent_bearing("jobs:\n  a:\n    steps:\n      - uses: x/y@v1\n        with:\n          anthropic_api_key: ${{ secrets.K }}\n"):
        problems.append("is_agent_bearing misses a credential passed in `with:`")
    if mr.is_agent_bearing("jobs:\n  a:\n    steps:\n      - run: echo hi\n"):
        problems.append("is_agent_bearing flags a plain step")
    if not mr.is_agent_bearing("jobs: [unclosed"):
        problems.append("is_agent_bearing fails open on an unparsable workflow")
    if not mr.is_agent_bearing("jobs:\n  a:\n    uses: ./.github/workflows/x.yml\n    secrets: inherit\n"):
        problems.append("is_agent_bearing misses `secrets: inherit`")
    for conclusion, want in (("timed_out", "unfinished"), ("", "unfinished")):
        if mr.classify_outcome(conclusion, "found", "false") != want:
            problems.append("classify_outcome reads conclusion {0!r} as something other than {1}".format(conclusion, want))
    return problems


@contextlib.contextmanager
def _in_dir(path):
    """The scan reads repo-relative paths off the working directory."""
    here = os.getcwd()
    os.chdir(path)
    try:
        yield
    finally:
        os.chdir(here)


def check_real_tree():
    """T030: gather_facts over this repository's own workflows must find a
    dispatchable wrapper, drop board-loop.yml and mark every wrapper whose reach
    passes a model credential as agent-bearing. A scan that filters out
    everything passes fixtures and is dead code at runtime."""
    problems = []
    with _in_dir(REPO):
        facts = mr.gather_facts([], {})
    if not facts["dispatchable"]:
        problems.append("gather_facts finds no dispatchable wrapper in the repository's own tree")
    kept, dropped = mr.narrow(facts)
    if mr.BOARD_LOOP_WORKFLOW in kept:
        problems.append("board-loop.yml is in the kept set")
    if mr.BOARD_LOOP_WORKFLOW in facts["dispatchable"] \
            and dropped.get(mr.BOARD_LOOP_WORKFLOW) != "not-dispatchable-unattended":
        problems.append("board-loop.yml is not dropped as not-dispatchable-unattended")
    for path in facts["dispatchable"]:
        agent = False
        for member in mr.reach(path, facts["uses_graph"]):
            full = os.path.join(REPO, member)
            if member.endswith((".yml", ".yaml")) and os.path.isfile(full):
                with open(full, encoding="utf-8") as fh:  # noqa: E501
                    agent = agent or mr.is_agent_bearing(fh.read())
        if agent != (path in facts["agent_bearing"]):
            problems.append("{0}: agent_bearing disagrees with its reach".format(path))
    return problems


def check_pick_merged_pr():
    """T031: squash/merge-commit (exact sha) and rebase (sole merged PR)."""
    problems = []
    merged = {"number": 7, "merged_at": "t", "merge_commit_sha": "abc"}
    other = {"number": 8, "merged_at": "t", "merge_commit_sha": "zzz"}
    open_pr = {"number": 9, "merged_at": None, "merge_commit_sha": "abc"}
    if (mr.pick_merged_pr([open_pr, merged], "abc") or {}).get("number") != 7:
        problems.append("pick_merged_pr misses a squash/merge-commit merge")
    if (mr.pick_merged_pr([merged], "pushed") or {}).get("number") != 7:
        problems.append("pick_merged_pr misses a rebase merge (sole merged PR)")
    if mr.pick_merged_pr([merged, other], "pushed") is not None:
        problems.append("pick_merged_pr guesses between two merged PRs")
    if mr.pick_merged_pr([open_pr], "abc") is not None:
        problems.append("pick_merged_pr returns an unmerged PR")
    side = dict(merged, base={"ref": "feature"})
    if mr.pick_merged_pr([side], "pushed", "main") is not None:
        problems.append("pick_merged_pr attributes a direct push to a PR merged into another branch")
    return problems


def check_paused_reach():
    """T032: a kill switch read by a workflow in the wrapper's reach, not its own
    text, pauses the wrapper."""
    import tempfile
    problems = []
    with tempfile.TemporaryDirectory() as root:
        wf = os.path.join(root, ".github", "workflows")
        os.makedirs(wf)
        with open(os.path.join(wf, "w.yml"), "w", encoding="utf-8") as fh:
            fh.write("name: w\nrun-name: w ${{ inputs.attempt-token }}\non:\n  workflow_dispatch:\n"
                     "    inputs:\n      attempt-token:\n        required: false\n"
                     "jobs:\n  a:\n    uses: ./.github/workflows/r.yml\n")
        with open(os.path.join(wf, "r.yml"), "w", encoding="utf-8") as fh:
            fh.write("name: r\non:\n  workflow_call:\njobs:\n  a:\n    if: vars.WING_COMMANDER_X_PAUSED != 'true'\n"
                     "    runs-on: ubuntu-latest\n    steps:\n      - run: echo hi\n")
        with _in_dir(root):
            on = mr.gather_facts([], {"WING_COMMANDER_X_PAUSED": "true"})
            off = mr.gather_facts([], {})
    if ".github/workflows/w.yml" not in on["dispatchable"]:
        problems.append("the synthetic wrapper is not dispatchable; the paused-reach case proves nothing")
    elif ".github/workflows/w.yml" not in on["paused"]:
        problems.append("a kill switch read by a reached workflow does not pause the wrapper")
    if off["paused"]:
        problems.append("a wrapper is paused with no switch set")
    return problems


def check_round2_rules():
    """Review round 2: kill-switch names in comments, the marker's author, and
    the wording of an other-status conclusion."""
    problems = []
    if mr.pause_vars("# vars.WING_COMMANDER_X_PAUSED\non:\n  push:\njobs: {}\n"):
        problems.append("pause_vars reads a kill switch named only in a comment")
    if mr.pause_vars("jobs:\n  a:\n    if: vars.WING_COMMANDER_X_PAUSED != 'true'\n") != ["WING_COMMANDER_X_PAUSED"]:
        problems.append("pause_vars misses a kill switch read in an if:")
    for spelling in ("vars['WING_COMMANDER_X_PAUSED']", 'vars["WING_COMMANDER_X_PAUSED"]'):
        if mr.pause_vars("jobs:\n  a:\n    if: ${{{{ {0} != 'true' }}}}\n".format(spelling)) \
                != ["WING_COMMANDER_X_PAUSED"]:
            problems.append("pause_vars misses a kill switch read as {0} (round-3 review)".format(spelling))
    if "cancelled or skipped before" in mr.REASON_TEXT["displaced"]:
        problems.append("the displaced notice claims every other conclusion was cancelled or skipped")
    import tempfile
    marker = mr.build_marker("set-apart", "unfinished")
    comments = [{"id": 1, "body": marker, "user": {"login": "someone"}}]
    with tempfile.TemporaryDirectory() as root:
        path = os.path.join(root, "c.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(comments, fh)
        args = mr.argparse.Namespace(comments=path)
        import contextlib
        import io
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            mr._cmd_marker_comment(args)
        if buf.getvalue().strip():
            problems.append("a marker pasted by another user counts as already acted")
    return problems


def _steps(doc, job):
    return ((doc.get("jobs") or {}).get(job) or {}).get("steps") or []


def check_workflow(text, default_branch=None):
    """[problem] for the workflow's shape (FR-013..FR-016, FR-015).
    `default_branch` is the repository's (lint passes it as DEFAULT_BRANCH;
    "main" when unset): the push filter must name it, or a renamed default
    branch leaves the step never firing while the guard looks right."""
    problems = []
    doc = yaml.safe_load(text)
    on = doc.get("on", doc.get(True)) or {}
    if set(on) != {"push"}:
        problems.append("the workflow must trigger on push alone, got {0}".format(sorted(on)))
    default_branch = default_branch or os.environ.get("DEFAULT_BRANCH") or "main"
    branches = (on.get("push") or {}).get("branches") if isinstance(on.get("push"), dict) else None
    if branches != [default_branch]:
        problems.append("the push trigger's branches are {0}, not the default branch [{1!r}]".format(
            branches, default_branch))
    # Round-3 review: commits/SHA/pulls can lag the push; an empty answer
    # read once would silently stop the merge as a direct push.
    decide = next((st.get("run") or "" for st in _steps(doc, "decide") if st.get("id") == "decide"), "")
    if not re.search(r"^\s*for wait in [^\n]*\n\s*gh api \"repos/\$REPO/commits/\$SHA/pulls\"", decide, re.M) \
            or "sleep" not in decide:
        problems.append("the decide step reads commits/SHA/pulls once, with no retry on an empty list")
    # Round-3 review: a failed Record step must not leave the claim unedited.
    steps = _steps(doc, "redrive")
    if not any(st.get("id") == "record" for st in steps) or not any(
            "steps.record.outcome == 'failure'" in str(st.get("if", ""))
            and "failure()" in str(st.get("if", "")) and "PATCH" in (st.get("run") or "")
            for st in steps):
        problems.append("no step retries the claim edit when the Record step fails")
    top = doc.get("permissions") or {}
    if any(v == "write" for v in top.values()):
        problems.append("the workflow-level permissions grant write")
    jobs = doc.get("jobs") or {}
    for name, job in jobs.items():
        writes = sorted(k for k, v in (job.get("permissions") or {}).items() if v == "write")
        if name != "redrive" and writes:
            problems.append("job {0} holds write permissions {1}".format(name, writes))
    redrive = jobs.get("redrive") or {}
    if sorted(k for k, v in (redrive.get("permissions") or {}).items() if v == "write") \
            != ["actions", "issues", "pull-requests"]:
        problems.append("job redrive must hold exactly actions, issues and pull-requests: write")
    if "wing-commander-watch-guard" not in text or "WING_COMMANDER_MERGE_REDRIVE_PAUSED" not in text:
        problems.append("the default-branch guard and the kill switch are not wired (FR-013/FR-014)")
    if re.search(r"claude-code-action|anthropic|oauth[-_]token", text, re.I):
        problems.append("the workflow names an agent or a model credential (FR-015)")
    code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
    if re.search(r"always\(\)|!cancelled\(\)", code):
        problems.append("the workflow gates a step on always() or !cancelled()")
    if "merge_redrive.py" not in text:
        problems.append("the workflow does not call merge_redrive.py")
    return problems


def check_single_home(workflow_text, scripts):
    """[problem] when a shared rule is re-defined outside its home: in the
    workflow's run text, or in any other script (SC-006)."""
    problems = []
    for rule in SHARED_RULE_DEFS:
        if re.search(r"\bdef\s+" + rule + r"\b", workflow_text):
            problems.append("the workflow defines {0}".format(rule))
    for path, text in scripts.items():
        if os.path.basename(path) in RULE_HOMES:
            continue
        for rule in SHARED_RULE_DEFS:
            if re.search(r"^\s*def\s+" + rule + r"\b", text, re.M):
                problems.append("{0} defines {1}, whose home is board_prove.py".format(
                    os.path.basename(path), rule))
    if re.search(r"^\s*def\s+(actions_only|redrive_target|merge_driver)\b",
                 scripts.get(SCRIPT, ""), re.M):
        problems.append("merge_redrive.py defines a rule board_prove.py owns")
    return problems


def check_driver_rule(board_loop_text, board_prove_text):
    """FR-003: the ownership rule has one home, board-loop.yml's
    BOARD_PR_OWNED_JQ (the filter prove-gate enters prove by), and
    board_prove.merge_driver() runs that program rather than a copy: a merge
    the filter owns is the board loop's, every other is this step's. A copy
    of the rule in board_prove.py (the label literal, or a merge_driver that
    does not read BOARD_PR_OWNED_JQ) fails here, as does a program that no
    longer gives the expected owner on the cases below (round-3 review)."""
    from board_prove import DRIVER_BOARD_LOOP, DRIVER_MERGE_REDRIVE, merge_driver
    problems = []
    prog = ((yaml.safe_load(board_loop_text) or {}).get("env") or {}).get("BOARD_PR_OWNED_JQ")
    if not prog:
        return ["board-loop.yml no longer defines BOARD_PR_OWNED_JQ; merge_driver() has nothing to run"]
    if "board:owned" in board_prove_text:
        problems.append("board_prove.py names the board:owned label: a copy of BOARD_PR_OWNED_JQ's rule")
    body = re.search(r"^def merge_driver\b.*?(?=^\S)", board_prove_text, re.M | re.S)
    if not body or "board_pr_owned_jq()" not in body.group(0):
        problems.append("board_prove.merge_driver() does not run board-loop.yml's BOARD_PR_OWNED_JQ")
    owned = {"labels": [{"name": "board:owned"}], "head": {"repo": {"full_name": "o/r"}}}
    cases = [(owned, "o/r", DRIVER_BOARD_LOOP),
             (owned, "o/other", DRIVER_MERGE_REDRIVE),
             (dict(owned, labels=[]), "o/r", DRIVER_MERGE_REDRIVE),
             ({}, "o/r", DRIVER_MERGE_REDRIVE)]
    for pr, repo, want in cases:
        if merge_driver(pr, repo, owned_jq=prog) != want:
            problems.append("merge_driver({0}, {1!r}) under BOARD_PR_OWNED_JQ is not {2}".format(pr, repo, want))
    return problems


def _scripts():
    out = {}
    for path in glob.glob(os.path.join(HERE, "*.py")):
        with open(path, encoding="utf-8") as fh:
            out[path] = fh.read()
    return out


def main():
    problems = []
    fixtures = load_fixtures(FIXTURES)
    problems += check_fixture_set(fixtures)
    problems += check_outcome_rules()
    problems += check_real_tree()
    problems += check_pick_merged_pr()
    problems += check_paused_reach()
    problems += check_round2_rules()
    with open(WORKFLOW, encoding="utf-8") as fh:
        workflow_text = fh.read()
    problems += check_workflow(workflow_text)
    scripts = _scripts()
    problems += check_single_home(workflow_text, scripts)
    with open(os.path.join(REPO, ".github", "workflows", "board-loop.yml"), encoding="utf-8") as fh:
        board_loop_text = fh.read()
    with open(os.path.join(HERE, "board_prove.py"), encoding="utf-8") as fh:
        board_prove_text = fh.read()
    problems += check_driver_rule(board_loop_text, board_prove_text)

    # Each check fails on a mutated copy of its subject.
    mutants = []
    bad = json.loads(json.dumps(fixtures["needs-run-dispatchable"]))
    bad["expect"]["workflow"] = "other.yml"
    mutants.append(("a wrong expected workflow", check_fixture("m", bad)))
    mutants.append(("a missing fixture", check_fixture_set({})))
    loud = workflow_text.replace("actions: write", "contents: write", 1)
    mutants.append(("a lost actions: write", check_workflow(loud)))
    agent = workflow_text + "\n      # anthropic_api_key\n"
    mutants.append(("an agent credential", check_workflow(agent)))
    mutants.append(("a push filter that is not the default branch", check_workflow(workflow_text, "trunk")))
    mutants.append(("a single commits/SHA/pulls read",
                    check_workflow(workflow_text.replace("for wait in 10 20 0; do\n            gh api \"repos/$REPO/commits",
                                                         "do_once\n            gh api \"repos/$REPO/commits", 1))))
    mutants.append(("no retry of a failed Record edit",
                    check_workflow(workflow_text.replace("steps.record.outcome == 'failure'", "false", 1))))
    copy_ = workflow_text + "\ndef redrive_target(x):\n    pass\n"
    mutants.append(("a copied rule", check_single_home(copy_, scripts)))
    mutants.append(("a board-loop filter that stopped reading the label",
                    check_driver_rule(board_loop_text.replace("board:owned", "board:other"), board_prove_text)))
    mutants.append(("a copy of the ownership rule in board_prove.py",
                    check_driver_rule(board_loop_text, board_prove_text.replace(
                        "prog = owned_jq or board_pr_owned_jq()",
                        'prog = owned_jq or \'.labels | map(.name) | index("board:owned") != null\''))))
    for label, found in mutants:
        if not found:
            problems.append("the gate did not fail on {0}".format(label))

    if problems:
        for problem in problems:
            print("::error::verify-merge-redrive: {0}".format(problem))
        return 1
    print("[ok] verify-merge-redrive: {0} fixtures, outcome rules, workflow shape and single home".format(len(fixtures)))
    return 0


if __name__ == "__main__":
    sys.exit(main())

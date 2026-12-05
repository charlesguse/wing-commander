#!/usr/bin/env python3
"""The merge re-drive step's decisions (specs/141-merge-candidate-redrive).

WHY THIS EXISTS
---------------
After a merge to the default branch that changed behaviour only Actions runs,
one workflow run is dispatched and the merged PR gets ONE comment: a
candidate record (the run finished success or failure) or a set-apart notice
(the reason nothing could be dispatched or the run did not finish). It never
says a change is proven; the owner's record comment (spec 124) does that.

This module is the one home for every decision. wing-commander-merge-redrive.yml
carries none of it; it calls the CLI below.

REUSE POINTS (T001, confirmed against board_prove.py and the composite)
-----------------------------------------------------------------------
- board_prove.actions_only / pull_changed_paths   -- does the merge need a run
- board_prove.scan_dispatchable_and_uses_graph    -- is_safe_redrive_target over
  the tree, plus the workflow/composite reference graph
- board_prove.reaching_workflows / reach          -- which workflows reach a path
- board_prove.redrive_target                      -- which one wrapper to run
- board_prove.OUTCOME_REASONS + MERGE_REDRIVE_REASONS -- the reason vocabulary
- board_prove.merge_driver                        -- who drives a merge (FR-003)
- .github/actions/wing-commander-dispatch-and-wait -- dispatch, correlate by
  attempt-token, wait; outputs conclusion, correlation, dispatch-rejected
"""
import argparse
import json
import os
import re
import sys

import yaml

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from board_prove import (  # noqa: E402
    DRIVER_BOARD_LOOP, MERGE_REDRIVE_REASONS, OUTCOME_REASONS, WORKFLOWS_DIR,
    actions_only, merge_driver, pull_changed_paths, reach, reaching_workflows,
    redrive_target, scan_dispatchable_and_uses_graph,
)
from board_item_marker import marker_regexes, read_marker_payload, render_marker  # noqa: E402

MARKER_NAME = "wing-commander:merge-redrive"
# The wrapper is board_item_marker's (CLAUDE.md single home): the payload
# is {kind, reason, run} as JSON, read back by read_marker_payload().
MARKER_RE, MARKER_OPEN_RE = marker_regexes(MARKER_NAME)
MARKER_KINDS = ("candidate", "set-apart")
REASON_TOKEN_RE = re.compile(r"[\w-]+")
BOT_LOGIN = "github-actions[bot]"
BOARD_LOOP_WORKFLOW = ".github/workflows/board-loop.yml"
# Both spellings of a variable read: vars.NAME and vars['NAME'] / vars["NAME"].
PAUSE_VAR_RE = re.compile(
    r"""vars(?:\.|\[\s*['"])(WING_COMMANDER_[A-Z0-9_]+_PAUSED)\b""")
# A credential handed to anything: a `with:`/`secrets:`/`env:` key naming a
# model credential (the agent action's own input names), never a secret name
# alone (research D4).
CREDENTIAL_KEY_RE = re.compile(
    r"anthropic[-_]api[-_]key|claude[-_]code[-_]oauth[-_]token|oauth[-_]token", re.I)
PASSING_KEYS = ("with", "secrets", "env")
# Reason precedence when several dropped wrappers each explain the empty set.
DROP_PRECEDENCE = ("paused", "agent-bearing", "not-dispatchable-unattended")
ALL_REASONS = tuple(OUTCOME_REASONS) + tuple(MERGE_REDRIVE_REASONS)

REASON_TEXT = {
    "paused": "every workflow that could re-drive this change is paused by its kill switch",
    "agent-bearing": "every workflow that could re-drive this change starts an agent, which this step never dispatches",
    "not-dispatchable-unattended": "only the board loop reaches this change, and it is not dispatched unattended",
    "nothing-reaches": "no workflow that can be dispatched reaches the changed files",
    "not-started": "the dispatch was rejected or the run never started",
    "unfinished": "the run had not finished when the wait ended",
    "displaced": "the run ended without a success or failure conclusion (cancelled, skipped or another status)",
    "uncorrelated": "the run could not be told apart from another run",
    "group-busy": "the run's concurrency group was busy",
    "no-target": "no job of the board loop reaches the change",
}


# ---------------------------------------------------------------- markers

def build_marker(kind, reason, run_id=None):
    """The hidden first line of every comment this step posts."""
    if kind not in MARKER_KINDS:
        raise ValueError("kind must be candidate or set-apart: {0}".format(kind))
    if reason not in ALL_REASONS:
        raise ValueError("unknown reason: {0}".format(reason))
    return render_marker(MARKER_NAME, {"kind": kind, "reason": reason,
                                       "run": str(run_id or "none")})


def parse_marker(body):
    """{kind, reason, run} for a comment body carrying the marker, else None."""
    payload = read_marker_payload(body, MARKER_RE, MARKER_OPEN_RE)
    if not payload:
        return None
    kind, reason, run = payload.get("kind"), payload.get("reason"), payload.get("run")
    if kind not in MARKER_KINDS or not all(isinstance(v, str) for v in (reason, run)):
        return None
    if not REASON_TOKEN_RE.fullmatch(reason) or not run or any(c.isspace() for c in run):
        return None
    return {"kind": kind, "reason": reason, "run": run}


def has_marker(comments):
    return any(parse_marker(c) for c in comments or ())


def attempt_status(outcome):
    """Proof-list attempt status of an outcome reason: success and failure
    are a candidate; every other reason is set apart."""
    return "candidate" if outcome in ("success", "failure") else "set-apart"


# ------------------------------------------------------- narrowing / facts

def is_agent_bearing(text):
    """True when any step or job of the workflow/composite TEXT passes a model
    credential (a `with:`, `secrets:` or `env:` key) to something. Applied by
    code, never by an agent (FR-006)."""
    try:
        doc = yaml.safe_load(text or "") or {}
    except yaml.YAMLError:
        return True  # fail closed: an unreadable workflow is never dispatched

    def walk(node):
        if isinstance(node, dict):
            for key, value in node.items():
                if key in PASSING_KEYS and isinstance(value, dict) \
                        and any(CREDENTIAL_KEY_RE.search(str(k)) for k in value):
                    return True
                if key == "secrets" and value == "inherit":
                    return True
                if walk(value):
                    return True
        elif isinstance(node, list):
            return any(walk(item) for item in node)
        return False

    return walk(doc)


def pause_vars(text):
    """The kill-switch variable names a file's text reads. Only parsed YAML
    values and keys count, so a comment naming a switch never pauses a
    wrapper; text that does not parse falls back to its non-comment lines."""
    found = set()

    def walk(node):
        if isinstance(node, dict):
            for key, value in node.items():
                walk(key)
                walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)
        elif isinstance(node, str):
            found.update(PAUSE_VAR_RE.findall(node))

    try:
        walk(yaml.safe_load(text or ""))
    except yaml.YAMLError:
        code = "\n".join(l for l in (text or "").splitlines() if not l.lstrip().startswith("#"))
        found.update(PAUSE_VAR_RE.findall(code))
    return sorted(found)


def gather_facts(changed_paths, vars_map, root=""):
    """The tree-derived facts decide_from_facts() needs, read off the checked
    out default branch (the merge itself is in it). `root` stays "" (the
    working directory): a "." prefix would make every path "./.github/..."
    and never equal the repo-relative names the rest of the step compares."""
    from wc_board_status import _switch_on
    dispatchable, uses_graph = scan_dispatchable_and_uses_graph(
        os.path.join(root, WORKFLOWS_DIR))
    reaching = sorted(reaching_workflows(changed_paths, uses_graph))
    paused, agent_bearing = [], []
    for path in dispatchable:
        closure = reach(path, uses_graph)
        for member in sorted(closure):
            if not os.path.isfile(os.path.join(root, member)) or member.endswith(".py"):
                continue
            if not member.endswith((".yml", ".yaml")):
                continue
            with open(os.path.join(root, member), encoding="utf-8") as fh:
                text = fh.read()
            if path not in paused and any(_switch_on((vars_map or {}).get(v))
                                          for v in pause_vars(text)):
                paused.append(path)
            if is_agent_bearing(text) and path not in agent_bearing:
                agent_bearing.append(path)
    return {"dispatchable": dispatchable, "uses_graph": uses_graph,
            "reaching": reaching, "paused": sorted(set(paused)),
            "agent_bearing": sorted(agent_bearing)}


def _drop_reason(path, facts):
    if path == BOARD_LOOP_WORKFLOW:
        return "not-dispatchable-unattended"
    if path in (facts.get("paused") or ()):
        return "paused"
    if path in (facts.get("agent_bearing") or ()):
        return "agent-bearing"
    return None


def narrow(facts):
    """(kept, {dropped_path: reason}) over the safe-to-redrive set."""
    kept, dropped = [], {}
    for path in sorted(set(facts.get("dispatchable") or ())):
        reason = _drop_reason(path, facts)
        if reason:
            dropped[path] = reason
        else:
            kept.append(path)
    return kept, dropped


def _basenames(paths):
    return [p.rsplit("/", 1)[-1] for p in paths]


def decide_from_facts(facts):
    """The order of decisions in contracts/merge-redrive-step.md. Returns
    {"action": "stop"|"dispatch"|"notice", "reason", "workflow", "pr",
    "reaching", ...}; "stop" posts nothing."""
    def stop(reason):
        return {"action": "stop", "reason": reason, "workflow": None,
                "pr": (facts.get("pr") or {}).get("number"), "reaching": []}

    default = facts.get("default_branch") or ""
    if not default or facts.get("ref") != "refs/heads/{0}".format(default):
        return stop("non-default-ref")
    if facts.get("switch_paused"):
        return stop("kill-switch")
    pr = facts.get("pr")
    if not pr or not pr.get("merged", True):
        return stop("direct-push")
    if merge_driver(pr, facts.get("repo")) == DRIVER_BOARD_LOOP:
        return stop("board-loop")
    changed = facts.get("changed_paths") or []
    needs, _why = actions_only(changed)
    if not needs:
        return stop("no-run-needed")
    if has_marker(facts.get("comments")):
        return stop("already-acted")

    uses_graph = facts.get("uses_graph") or {}
    reaching = sorted(facts.get("reaching") or ())
    out = {"pr": pr.get("number"), "reaching": _basenames(reaching)}
    kept, dropped = narrow(facts)
    target, _target_reason = redrive_target(changed, kept, uses_graph)
    if target:
        out.update({"action": "dispatch", "reason": "dispatch", "workflow": target})
        return out
    # Nothing dispatchable: name the reason that removed the last candidate.
    pre_target, _ = redrive_target(changed, sorted(set(facts.get("dispatchable") or ())),
                                   uses_graph)
    reasons = {r for p, r in dropped.items() if p in reaching or p.rsplit("/", 1)[-1] == pre_target}
    if not pre_target and BOARD_LOOP_WORKFLOW in reaching:
        reasons.add("not-dispatchable-unattended")
    reason = next((r for r in DROP_PRECEDENCE if r in reasons), "nothing-reaches")
    out.update({"action": "notice", "reason": reason, "workflow": None})
    return out


# ----------------------------------------------------------- run outcomes

def classify_outcome(conclusion, correlation, dispatch_rejected):
    """The reason an end of the dispatched run reads as: success and failure
    are the run's own conclusion; anything else is a set-apart reason."""
    if str(dispatch_rejected).lower() == "true":
        return "not-started"
    if correlation == "ambiguous":
        return "uncorrelated"
    if correlation != "found":
        return "not-started"
    if conclusion in ("success", "failure"):
        return conclusion
    if conclusion in ("timeout", "timed_out", "", None):
        return "unfinished"
    return "displaced"


# ------------------------------------------------------------------ bodies

def candidate_body(pr, workflow, run_id, run_url, conclusion, run_sha, merge_sha):
    lines = [build_marker("candidate", conclusion, run_id), "",
             "**Re-drive candidate** for PR #{0}.".format(pr), "",
             "- Workflow: `{0}`".format(workflow),
             "- Run: {0}".format(run_url or run_id),
             "- Conclusion: `{0}`".format(conclusion),
             "- Run commit: `{0}`".format(run_sha or "unknown")]
    if run_sha and merge_sha and run_sha != merge_sha:
        lines.append("- The run's commit differs from the merge commit `{0}`; it may not have run the merged code.".format(merge_sha))
    lines += ["", "This is a candidate, not a proof. Nobody has read the run against the change; "
              "the maintainer's own record comment does that."]
    return "\n".join(lines)


def notice_body(pr, reason, reaching, run_id=None, run_url=None):
    lines = [build_marker("set-apart", reason, run_id), "",
             "**Re-drive set apart** for PR #{0}: {1}.".format(pr, REASON_TEXT.get(reason, reason))]
    if run_url:
        lines += ["", "Run: {0}".format(run_url)]
    if reaching:
        lines += ["", "Workflows that reach the change: {0}.".format(
            ", ".join("`{0}`".format(r) for r in reaching))]
    lines += ["", "The proof stays manual: re-drive one run by hand and record what it showed."]
    return "\n".join(lines)


def claim_body(pr, workflow):
    """Posted before dispatching; edited into the record afterwards. Left
    unedited by a killed job, it reads as an unfinished attempt."""
    return notice_body(pr, "unfinished", [workflow] if workflow else [])


def finish(decision, run, merge_sha):
    """(kind, reason, body) for the final edit of the one comment."""
    pr = decision.get("pr")
    reason = classify_outcome(run.get("conclusion"), run.get("correlation"),
                              run.get("dispatch_rejected"))
    if attempt_status(reason) == "candidate":
        return "candidate", reason, candidate_body(
            pr, decision.get("workflow"), run.get("run_id"), run.get("run_url"),
            reason, run.get("run_sha"), merge_sha)
    return "set-apart", reason, notice_body(
        pr, reason, decision.get("reaching"), run.get("run_id"), run.get("run_url"))


# --------------------------------------------------------------------- CLI

def pick_merged_pr(pr_list, sha, default_branch=None):
    """The merged PR for SHA, from `commits/SHA/pulls`: the one whose merge
    commit is SHA (squash, merge commit); else, for a rebase merge (whose
    merge_commit_sha is not the pushed commit), the only merged PR the
    endpoint lists that was merged into the default branch. The endpoint also
    lists PRs that merely contain the commit, so a fallback PR whose base is
    another branch is not a match. Several candidates and none exact is
    ambiguous: None."""
    merged = [pr for pr in pr_list or () if pr.get("merged_at")]
    for pr in merged:
        if pr.get("merge_commit_sha") == sha:
            return pr
    if default_branch:
        merged = [pr for pr in merged
                  if ((pr.get("base") or {}).get("ref") or default_branch) == default_branch]
    return merged[0] if len(merged) == 1 else None


def _load(path, default):
    if not path:
        return default
    with open(path, encoding="utf-8") as fh:
        text = fh.read().strip()
    return json.loads(text) if text else default


def _set_outputs(out):
    path = os.environ.get("GITHUB_OUTPUT")
    if not path:
        return
    with open(path, "a", encoding="utf-8") as fh:
        for key, value in out.items():
            fh.write("{0}={1}\n".format(key, value if isinstance(value, str) else json.dumps(value)))


def _cmd_decide(args):
    if args.facts:
        facts = _load(args.facts, {})
    else:
        pr = pick_merged_pr(_load(args.pr_list, []), args.sha, args.default_branch)
        files = _load(args.files, [])
        changed = pull_changed_paths(files)
        facts = {"ref": args.ref, "default_branch": args.default_branch,
                 "switch_paused": False, "repo": args.repo,
                 "pr": ({"number": pr["number"], "merged": True, "labels": pr.get("labels"),
                         "head": pr.get("head")} if pr else None),
                 "changed_paths": changed,
                 # Only this workflow's own (bot) comments count as acted.
                 "comments": [c.get("body", "") for c in _load(args.comments, [])
                              if (c.get("user") or {}).get("login") == BOT_LOGIN]}
        facts.update(gather_facts(changed, _load(args.vars, {})))
    decision = decide_from_facts(facts)
    if args.facts:
        print(json.dumps(decision, sort_keys=True))
        return 0
    _set_outputs({"action": decision["action"], "reason": decision["reason"],
                  "workflow": decision["workflow"] or "", "pr": str(decision["pr"] or ""),
                  "reaching": json.dumps(decision["reaching"])})
    print(json.dumps(decision, sort_keys=True))
    return 0


def _cmd_body(args):
    decision = {"pr": args.pr, "workflow": args.workflow,
                "reaching": json.loads(args.reaching or "[]")}
    if args.claim:
        body = claim_body(args.pr, args.workflow)
        kind, reason = "set-apart", "unfinished"
    elif args.notice_reason:
        reason = args.notice_reason
        body = notice_body(args.pr, reason, decision["reaching"])
        kind = "set-apart"
    else:
        run = {"conclusion": args.conclusion, "correlation": args.correlation,
               "dispatch_rejected": args.dispatch_rejected, "run_id": args.run_id,
               "run_url": args.run_url, "run_sha": args.run_sha}
        kind, reason, body = finish(decision, run, args.merge_sha)
    with open(args.out, "w", encoding="utf-8") as fh:
        fh.write(body)
    print("{0} {1}".format(kind, reason))
    return 0


def _cmd_pr_number(args):
    """Prints the number of the merged PR whose merge commit is SHA, or nothing."""
    pr = pick_merged_pr(_load(args.pr_list, []), args.sha, args.default_branch)
    if pr:
        print(pr["number"])
    return 0


def _cmd_marker_comment(args):
    """Prints the id of the PR comment carrying this step's marker, if any."""
    for comment in _load(args.comments, []):
        if (comment.get("user") or {}).get("login") == BOT_LOGIN and parse_marker(comment.get("body")):
            print(comment.get("id"))
            return 0
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("decide")
    d.add_argument("--facts")
    d.add_argument("--repo")
    d.add_argument("--sha")
    d.add_argument("--ref")
    d.add_argument("--default-branch")
    d.add_argument("--pr-list")
    d.add_argument("--files")
    d.add_argument("--comments")
    d.add_argument("--vars")
    d.set_defaults(fn=_cmd_decide)
    n = sub.add_parser("pr-number")
    n.add_argument("--pr-list", required=True)
    n.add_argument("--sha", required=True)
    n.add_argument("--default-branch")
    n.set_defaults(fn=_cmd_pr_number)
    b = sub.add_parser("body")
    b.add_argument("--pr", type=int, required=True)
    b.add_argument("--workflow", default="")
    b.add_argument("--reaching", default="[]")
    b.add_argument("--claim", action="store_true")
    b.add_argument("--notice-reason", default="")
    b.add_argument("--conclusion", default="")
    b.add_argument("--correlation", default="")
    b.add_argument("--dispatch-rejected", default="false")
    b.add_argument("--run-id", default="")
    b.add_argument("--run-url", default="")
    b.add_argument("--run-sha", default="")
    b.add_argument("--merge-sha", default="")
    b.add_argument("--out", required=True)
    b.set_defaults(fn=_cmd_body)
    m = sub.add_parser("marker-comment")
    m.add_argument("--comments", required=True)
    m.set_defaults(fn=_cmd_marker_comment)
    args = parser.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())

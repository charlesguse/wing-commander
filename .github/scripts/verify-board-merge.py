#!/usr/bin/env python3
"""Gate — the board loop's self-merge decision and its `merge` job stay inside
the bounds Principle X authorizes (specs/115-board-loop-self-merge,
contracts/board-merge.md, FR-015).

WHY THIS EXISTS
---------------
board_merge.py decides whether a PR may be squash-merged without the owner.
Every merge-blocking condition and every refusal branch must have a checked-in
fixture that proves it blocks (or classifies), so a condition dropped from the
evaluator cannot look identical to a working one. The workflow half is
structural: the `merge` job may call `gh pr merge` only pinned to the head SHA
it evaluated, never with `--admin`, `--auto`, an approval, or a second merge
method, only behind both switches, and without dispatching proof runs itself.
Because that job merges, the documents unscoped_merge_claim_docs() lists may
not bring back the retired whole-loop "never merges" sentences
(UNSCOPED_MERGE_CLAIMS), the live contracts HANDOVER_CLAIM_DOCS lists may not
say readiness hands every ready PR to a human (HANDOVER_CLAIMS), and the
board-loop workflow contract's job list names the `merge` job.

The loop merges its own fix PRs only. A Spec Kit version-bump PR is merged
only by the owner (owner decision, 2026-12-03, on the Roadmap issue), so
check_no_bump_merge_path() fails if a bump merge path comes back: a merge
class beside `fix`, a decide() that lets a verified bump PR merge, a bump
decision or pick in board_merge.py, or a merge job that scans for any PR but
readiness's fix PR.

Fixtures live in .github/scripts/fixtures/board-merge/, named
`fix-<condition>[-variant].json` (a case where that condition is the first
unmet one), `fix-pass[-variant].json` (every condition holds),
`refusal-<class>.json` (gh stderr plus the expected refusal class) and
`bump-evidence-<condition>[-variant].json` (the bump evidence the merge
evidence audit reads, BUMP_EVIDENCE: no merge decision reads it).

    python3 .github/scripts/verify-board-merge.py
"""
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import board_merge  # noqa: E402
from board_readiness import CONDITIONS as READINESS_CONDITIONS  # noqa: E402
from board_item_marker import (last_converged_review_head, marker_json,  # noqa: E402
                               render_bump_verification, write_marker)
# board-loop.yml's largest select-job bodies live in step scripts; every read
# of a workflow here goes through read_workflow_text(), which puts them back,
# so a merge, approve or auto-merge call added to one is still seen.
from wc_workflow_step_scripts import read_workflow_text  # noqa: E402

SCRIPTS_DIR = os.path.dirname(os.path.abspath(__file__))
FIXTURES_DIR = os.path.join(SCRIPTS_DIR, "fixtures", "board-merge")
BOARD_LOOP = ".github/workflows/board-loop.yml"
AUTO_UPDATE = ".github/workflows/auto-update-spec-kit.yml"
WORKFLOWS_DIR = ".github/workflows"
STEP_SCRIPT_DIR = ".github/scripts/board-loop-steps"

failures = 0


def fail(message):
    global failures
    failures += 1
    print("::error::verify-board-merge: {0}".format(message))


def ok(message):
    print("[ok] {0}".format(message))


def _load(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


HEAD = "a" * 40


def fresh_verdict_result(outcome="pass", kind="board-fix", reason="", head=HEAD):
    """wc_merge_evidence.fresh_verdict()'s result shape, stubbed (spec 147):
    the merge decides solely from it, so every condition the decision once
    held is fixtured against the verdict by verify-merge-evidence.py."""
    return {"outcome": outcome, "reason": reason, "read_at": "2026-12-04T00:00:00Z",
            "verdict": None if outcome == "no-verdict" else {"head": head, "kind": kind}}


def _decide_pass(klass, snapshot=None):
    """The decision for a PR whose fresh verdict passes (a stub, never a snapshot read)."""
    kind = board_merge.CLASS_KINDS[klass]
    head = (snapshot or {}).get("headRefOid") or HEAD
    return board_merge.decide({"class": klass, "switch_on": True, "paused": False,
                               "fresh": fresh_verdict_result("pass", kind, head=head)})


def check_decision_fixtures():
    """Spec 147 FR-001/FR-006: each way the decision refuses, by name. A
    passing verdict of the class's kind, with both switches clear, merges. A
    bump PR is never merged here (owner decision, 2026-12-03)."""
    cases = (
        ("fix-pass", "fix", {}, True, None),
        ("fix-switch_on", "fix", {"switch_on": False}, False, "switch_on"),
        ("fix-kill_switch_clear", "fix", {"paused": True}, False, "kill_switch_clear"),
        ("fix-unmet-verdict", "fix", {"outcome": "unmet", "reason": "round_clean"}, False, "round_clean"),
        ("fix-no-verdict", "fix", {"outcome": "no-verdict", "reason": "head moved"}, False, "no_verdict"),
        ("fix-wrong-kind", "fix", {"kind": "final"}, False, "wrong_kind"),
    )
    for label, klass, extra, want_merge, want_reason in cases:
        extra = dict(extra)
        switches = {"switch_on": extra.pop("switch_on", True), "paused": extra.pop("paused", False)}
        got = board_merge.decide(dict(switches, **{"class": klass, "fresh": fresh_verdict_result(
            **dict({"kind": board_merge.CLASS_KINDS[klass]}, **extra))}))
        if got["may_merge"] != want_merge or got["unmet_reason"] != want_reason:
            fail("{0}: expected may_merge={1} unmet_reason={2!r}, got {3}/{4!r}".format(
                label, want_merge, want_reason, got["may_merge"], got["unmet_reason"]))
        elif list(got["conditions"]) != list(board_merge.CONDITIONS):
            fail("{0}: decision lists conditions {1}, expected {2}".format(
                label, list(got["conditions"]), list(board_merge.CONDITIONS)))
        else:
            ok("{0}: may_merge={1} unmet_reason={2!r}".format(label, got["may_merge"], got["unmet_reason"]))
    stale = board_merge.decide({"class": "fix", "switch_on": True, "paused": False, "fresh": None})
    if stale["may_merge"] or stale["unmet_reason"] != "no_verdict":
        fail("a decision with no fresh verdict read may merge: {0!r}".format(stale))
    else:
        ok("a decision with no fresh verdict never merges")
    try:
        board_merge.decide({"class": "bump", "switch_on": True, "paused": False,
                            "fresh": fresh_verdict_result("pass", "bump")})
        fail("decide() accepted a bump PR; the owner merges it (owner decision, 2026-12-03)")
    except ValueError:
        ok("a bump PR is refused by decide()")


# The bump evidence board_merge keeps for the merge evidence audit
# (wc_merge_evidence._bump_conditions and assign_kind), in the order a
# bump-evidence fixture names its first unmet one. No merge decision reads it.
BUMP_EVIDENCE = ("snapshot_complete", "attributed_to_auto_update", "verification_passed_at_head")


def bump_evidence(snapshot, bot_login):
    """{name: bool} for BUMP_EVIDENCE, from board_merge's own helpers: the
    verification holds when the latest record at the head passed and the
    Actions API confirms the run it names (verification_run_confirms)."""
    head = snapshot.get("headRefOid")
    record = board_merge.latest_record_at_head(board_merge.bump_records(snapshot.get("comments"), bot_login), head)
    return {"snapshot_complete": board_merge.snapshot_complete(snapshot),
            "attributed_to_auto_update": board_merge.attributed_to_auto_update(snapshot, bot_login),
            "verification_passed_at_head": (record is not None and record.get("result") == "passed"
                                            and board_merge.verification_run_confirms(
                                                record, snapshot.get("verificationRun"), head))}


def condition_name_copies(run_code):
    """The merge condition and bump evidence names `run_code` carries, each a
    copy of a rule whose one home is board_merge.py (CLAUDE.md). `switch_on`
    and `review_converged` also name payload keys the merge job passes in.
    The bump evidence names stay scanned although no merge reads them: the
    merge evidence audit does (pass 1 of the review of #1484)."""
    names = ((set(board_merge.CONDITIONS) | set(BUMP_EVIDENCE))
             - set(READINESS_CONDITIONS) - {"switch_on", "review_converged"})
    return sorted(name for name in names if name in run_code)


def workflow_copy_problems(run_codes):
    """(path, run code) pairs -> one problem per workflow that carries a copy
    of a merge condition name or of classify_refusal()'s refusal regex, whose
    one home is board_merge.py (CLAUDE.md). Every workflow is checked, not
    only the last one read (pass 2 of the review of #1484)."""
    problems = []
    for path, body in run_codes:
        for name in condition_name_copies(body):
            problems.append("{0} carries the merge condition name {1}; it lives in board_merge.py only".format(
                path, name))
        if "not mergeable" in body or "approving review" in body:
            problems.append("{0} carries a refusal regex; classify_refusal() is its one home".format(path))
    return problems


def check_bump_evidence_fixtures():
    passes = sorted(glob.glob(os.path.join(FIXTURES_DIR, "bump-evidence-pass*.json")))
    if not passes:
        fail("no all-pass bump-evidence fixture")
    cases = [(path, None) for path in passes]
    for name in BUMP_EVIDENCE:
        found = sorted(glob.glob(os.path.join(FIXTURES_DIR, "bump-evidence-{0}*.json".format(name))))
        if not found:
            fail("bump evidence {0} has no fixture".format(name))
        cases += [(path, name) for path in found]
    for path, blocked_by in cases:
        spec = _load(path)
        results = bump_evidence(spec["inputs"]["snapshot"], spec["inputs"]["bot_login"])
        got = next((name for name in BUMP_EVIDENCE if not results[name]), None)
        label = os.path.basename(path)
        if got != spec["expect"]["first_unmet"] or got != blocked_by:
            fail("{0}: expected first unmet {1!r} (named by its file), got {2!r}".format(
                label, spec["expect"]["first_unmet"], got))
        else:
            ok("{0}: first unmet {1!r}".format(label, got))


def check_refusal_fixtures():
    for name in board_merge.REFUSAL_CLASSES:
        path = os.path.join(FIXTURES_DIR, "refusal-{0}.json".format(name))
        if not os.path.isfile(path):
            fail("refusal class {0} has no fixture".format(name))
            continue
        spec = _load(path)
        got = board_merge.classify_refusal(spec["stderr"])
        if got != name or spec["expect_class"] != name:
            fail("refusal-{0}.json classified as {1!r}".format(name, got))
        else:
            ok("refusal-{0}.json classifies as {0}".format(name))


TRANSIENT_STDERRS = (
    "GraphQL: Head branch was modified. Review and try the merge again. (mergePullRequest)",
    "GraphQL: Base branch was modified. Review and try the merge again. (mergePullRequest)",
    "HTTP 502: Bad Gateway (https://api.github.com/graphql)",
    "HTTP 503: Service Unavailable",
    # Pass 2 of review-until-clean on PR #1059: the API's own refusal while
    # mergeability is unknown (gh's pre-check saw no blocked state).
    "GraphQL: Pull Request is not mergeable (mergePullRequest)",
    # #889 (found by the code review of #1059): a rate limit, a rejected
    # token and a DNS or network failure are not GitHub refusing the PR,
    # so none may write the permanent handed-over record.
    "GraphQL: API rate limit exceeded for installation ID 12345. (mergePullRequest)",
    "HTTP 403: You have exceeded a secondary rate limit. Please wait a few minutes before you try again.",
    "HTTP 429: Too Many Requests (https://api.github.com/graphql)",
    "HTTP 401: Bad credentials (https://api.github.com/graphql)",
    "error connecting to api.github.com\ncheck your internet connection or https://githubstatus.com",
    'Post "https://api.github.com/graphql": dial tcp: lookup api.github.com on 127.0.0.53:53: no such host',
    'Post "https://api.github.com/graphql": dial tcp 140.82.112.6:443: connect: connection refused',
    'Post "https://api.github.com/graphql": net/http: TLS handshake timeout',
    'Post "https://api.github.com/graphql": unexpected EOF',
)
# A 403 that is no rate limit is a missing permission: GitHub refused this
# token, and a retry with the same grant cannot clear it.
NON_TRANSIENT_STDERRS = (
    "GraphQL: Resource not accessible by integration (mergePullRequest)",
    "HTTP 403: Resource not accessible by integration (https://api.github.com/graphql)",
)


def check_transient_refusals():
    """A failure that clears itself is never handed over as refused."""
    bad = [(err, board_merge.classify_refusal(err)) for err in TRANSIENT_STDERRS
           if board_merge.classify_refusal(err) not in getattr(board_merge, "RETRYABLE_REFUSAL_CLASSES", ())]
    for err, got in bad:
        fail("transient stderr {0!r} classified as {1!r}, which is handed over".format(err, got))
    if not bad:
        ok("head-moved, base-moved, 5xx, rate-limit, auth and network merge failures are retried, "
           "not handed over")
    wrongly = [err for err in NON_TRANSIENT_STDERRS
               if board_merge.classify_refusal(err) in getattr(board_merge, "RETRYABLE_REFUSAL_CLASSES", ())]
    for err in wrongly:
        fail("a missing permission {0!r} is classified retryable".format(err))
    if not wrongly:
        ok("a 403 that is no rate limit (missing permission) is not retried")


# gh's own refusal before it calls the API (pkg/cmd/pr/merge blockedReason):
# BLOCKED and BEHIND are branch protection, DIRTY is a conflict. All three
# say "is not mergeable", so the class comes from the reason after it.
GH_BLOCKED_REASONS = (
    ("X Pull request o/r#12 is not mergeable: the base branch policy prohibits the merge.", "protection"),
    ("X Pull request o/r#12 is not mergeable: the head branch is not up to date with the base branch.",
     "protection"),
    ("X Pull request o/r#12 is not mergeable: the merge commit cannot be cleanly created.", "conflict"),
)


def check_gh_blocked_reasons():
    """Full review of PR #1059: the handover names the refusal reason
    (FR-010), so a protection refusal is never announced as a conflict."""
    bad = [(err, want, board_merge.classify_refusal(err)) for err, want in GH_BLOCKED_REASONS
           if board_merge.classify_refusal(err) != want]
    for err, want, got in bad:
        fail("gh's refusal {0!r} classifies as {1!r}, expected {2!r}".format(err, got, want))
    if not bad:
        ok("gh's own not-mergeable reasons classify as protection or conflict by their reason")


def _verification_run(head, run_id=1):
    """What fetch_snapshot() reads for a run that confirms a record at `head`."""
    return {"id": run_id, "path": board_merge.AUTO_UPDATE_WRAPPER_PATH, "event": "schedule",
            "head_branch": "main", "repository": "o/r", "status": "completed", "conclusion": "success",
            "referenced_workflows": [{"path": "o/r/{0}@abc0123".format(board_merge.AUTO_UPDATE_STAGE_PATH),
                                      "ref": "refs/heads/main"}],
            "artifacts": [board_merge.BUMP_VERIFICATION_ARTIFACT_PREFIX + head]}


def _bump_snapshot(number, created, head, comments=(), body_issue=77):
    """fetch_snapshot()'s shape: REST commits and comments, whole (counts),
    and the run the head's record names."""
    snap = {"number": number, "createdAt": created, "headRefOid": head,
            "author": {"login": "app/wing-commander", "is_bot": True},
            "headRefName": "auto-update-spec-kit/v1.2.{0}".format(number),
            "baseRefName": "main",
            "body": "Upgrade\nCloses #{0}\n{1}".format(body_issue, board_merge.BUMP_BODY_MARKER),
            "commits": [{"sha": head, "author": {"login": "wing-commander[bot]", "type": "Bot"}}],
            "files": [{"path": ".specify/x"}],
            "statusCheckRollup": [{"name": "lint", "workflowName": "lint \u00b7 workflows",
                                   "conclusion": "SUCCESS"}],
            "comments": list(comments), "verificationRun": _verification_run(head)}
    return _counted(snap)


def _counted(snap):
    """`snap` with the counts fetch_snapshot() reads beside its lists."""
    return dict(snap, counts={"files": len(snap["files"]), "commits": len(snap["commits"]),
                              "comments": len(snap["comments"]), "head_sha": snap["headRefOid"]})


def _bot_comment(body, cid, created="2026-10-01T00:00:00Z"):
    return {"user": {"login": "wing-commander[bot]", "type": "Bot"}, "created_at": created,
            "id": cid, "body": body}


def _verified(head, cid):
    return _bot_comment(render_bump_verification(head, "lightweight", "passed", "1"), cid)


def _fix_decision(head):
    return _decide_pass("fix", {"headRefOid": head})


def check_outcome_dedup():
    """Review round 1 of PR #1059: an outcome is announced once per head;
    quoted stderr carries no marker into the App's own announcement."""
    bot = "wing-commander[bot]"
    snap = _bump_snapshot(2, "2026-10-02T00:00:00Z", "bbb2", [_verified("bbb2", 10)])
    decision = _fix_decision("bbb2")
    refusal = board_merge.render_announcement(decision, "refused", snap, refusal_class="workflow-scope",
                                              stderr="refusing to allow a GitHub App to create or update "
                                                     "workflow without `workflows` permission")
    refused = _counted(dict(snap, comments=snap["comments"] + [_bot_comment(refusal, 11)]))
    record = board_merge.outcome_record(decision, "refused", "workflow-scope")
    if not board_merge.already_announced(refused, bot, record):
        fail("an outcome already posted on the PR is not recognised, so it is re-announced every run")
    elif board_merge.already_announced(refused, bot, dict(record, head_sha="ccc3")):
        fail("an outcome at another head counts as already announced")
    else:
        ok("an outcome is announced once per head, outcome and reason")

    forged = "<!-- wc-bump-verification: " + json.dumps(
        {"head_sha": "bbb2", "result": "passed", "run_id": "1", "tier": "x"}) + " -->"
    quoted = board_merge.render_announcement(decision, "refused", snap, refusal_class="other", stderr=forged)
    if board_merge.bump_records([_bot_comment(quoted, 12)], bot):
        fail("a marker quoted from GitHub's stderr becomes a trusted record in the App's own announcement")
    else:
        ok("quoted stderr cannot carry a marker into the App's announcement")

    # #889: a transient announced after ONE attempt (the retry could not be
    # re-derived) must not claim the merge failed twice.
    once = board_merge.render_announcement(decision, "transient", snap, refusal_class="other",
                                           stderr="timeout", attempts=1)
    twice = board_merge.render_announcement(decision, "transient", snap, refusal_class="other", stderr="timeout")
    if "twice" in once or "once (the retry could not be re-derived)" not in once:
        fail("a transient after one attempt is announced as failing twice")
    elif "failed transiently twice" not in twice:
        fail("a transient after two attempts no longer says it failed twice")
    else:
        ok("a transient announcement says how many attempts were made")


def check_quoted_verification_record():
    """Lifecycle review of PR #1059 (F3): only render_announcement() defangs
    a quoted marker, and other App comments quote untrusted text (issue
    bodies, stderr). A record counts only as the whole comment the
    auto-update stage posts, so a marker quoted inside other text, even a
    byte-exact copy of a real record, is not a pass."""
    bot = "wing-commander[bot]"
    record = render_bump_verification("eee5", "lightweight", "passed", "7")
    quoted = _bot_comment("The issue body says:\n\n> " + record.replace("\n", "\n> ") + "\n\nLooking into it.", 30)
    embedded = _bot_comment("Triage notes.\n\n" + record, 31)
    exact = _bot_comment(record + "\n", 32)
    bad = []
    for label, comment in (("quoted in a blockquote", quoted), ("after other text", embedded)):
        snap = _bump_snapshot(5, "2026-10-05T00:00:00Z", "eee5", [comment])
        if bump_evidence(snap, bot)["verification_passed_at_head"] or board_merge.bump_records([comment], bot):
            bad.append(label)
    for label in bad:
        fail("an App comment quoting a wc-bump-verification marker {0} counts as a pass".format(label))
    if not board_merge.bump_records([exact], bot):
        fail("the record the auto-update stage posts (render_bump_verification) no longer counts")
    elif not bad:
        ok("a wc-bump-verification marker counts only as the whole record comment, never quoted in another")


def check_round2_findings():
    """Review round 2, superseded by #889: a commit is the bot's only when
    GitHub resolved its author to the App's account (type Bot). A commit
    GitHub resolved to no account is never the bot's, whatever noreply email
    it asserts (anyone can commit as `<slug>[bot]@users.noreply...`), and
    no commit carries an email to decide by. Quoted stderr cannot close its
    code fence."""
    bot = "wing-commander[bot]"
    snap = _bump_snapshot(3, "2026-10-03T00:00:00Z", "ddd4", [_verified("ddd4", 20)])
    resolved = dict(snap, commits=[{"sha": "ddd4", "author": {"login": bot, "type": "Bot"}}])
    unresolved = dict(snap, commits=[{"sha": "ddd4", "author": None,
                                      "email": "wing-commander[bot]@users.noreply.github.com"}])
    user = dict(snap, commits=[{"sha": "ddd4", "author": {"login": bot, "type": "User"}}])
    if not board_merge._attributed_to_auto_update(resolved, bot):
        fail("a commit GitHub resolved to the App's bot account is not attributed to the bot")
    elif board_merge._attributed_to_auto_update(unresolved, bot):
        fail("a commit GitHub resolved to no account is attributed to the bot by its self-asserted email")
    elif board_merge._attributed_to_auto_update(user, bot):
        fail("a commit by a user account named like the App is attributed to the bot")
    else:
        ok("a commit is the bot's only when GitHub resolved its author to the App's bot account")
    text = board_merge.render_announcement(_fix_decision("ddd4"), "refused", snap, refusal_class="other",
                                           stderr="boom\n```\n# injected heading")
    if text.count("```") != 2:
        fail("quoted stderr closes its code fence: {0} fence markers".format(text.count("```")))
    else:
        ok("quoted stderr cannot close its code fence")


def job_block(lines, job):
    """The lines of top-level job `job` (two-space indent) up to the next job."""
    span = job_span(lines, job)
    return lines[span[0]:span[1]] if span else None


def job_span(lines, job):
    """(start, end) line indices of top-level job `job`, or None."""
    start = None
    for i, line in enumerate(lines):
        if line == "  {0}:".format(job):
            start = i
        elif start is not None and re.fullmatch(r"  [A-Za-z0-9_-]+:", line):
            return start, i
    return (start, len(lines)) if start is not None else None


def merge_calls_outside(lines):
    """Every non-comment `gh pr merge` line outside the merge job's own line
    span. By position, not by text: an identical line pasted into another
    job is still outside it."""
    span = job_span(lines, "merge") or (0, 0)
    return [line for i, line in enumerate(lines)
            if not span[0] <= i < span[1] and re.search(r"gh\s+pr\s+merge\b", line)
            and not line.lstrip().startswith("#")]


# GITHUB_TOKEN never holds a write it could merge or push with: every merge
# and comment in the job is the App token's. actions: write is the
# kill-switch re-check's cancel-token (wing-commander-board-stop-check).
MERGE_JOB_PERMISSIONS = {"contents": "read", "issues": "write", "pull-requests": "read", "actions": "write"}


def merge_job_shape_problems(merge_job):
    """Structural rules on the merge job's own lines (review round 1 of
    PR #1059): its github.token permissions are exactly
    MERGE_JOB_PERMISSIONS; no `gh` read is piped into `grep -q`, whose early
    exit SIGPIPEs the reader under pipefail so the pipeline fails even when
    it matched; and a transient merge failure is retried, not handed over."""
    problems = []
    perms, inside = {}, False
    for line in merge_job:
        if line == "    permissions:":
            inside = True
            continue
        if inside:
            if line.lstrip().startswith("#"):
                continue
            match = re.fullmatch(r"      ([a-z-]+):\s*(\S+)", line)
            if not match:
                break
            perms[match.group(1)] = match.group(2)
    if perms != MERGE_JOB_PERMISSIONS:
        problems.append("the merge job's permissions are {0}, expected exactly {1}".format(
            perms, MERGE_JOB_PERMISSIONS))
    code = _run_blocks_text(merge_job)
    if re.search(r"\bgh\b[^\n]*\|\s*grep\s+-\w*q", code):
        problems.append("the merge job pipes a `gh` read into `grep -q`; read it to a file first "
                        "(grep -q's early exit fails the pipeline under pipefail)")
    if not re.search(r"board_merge\.py\"?\s+retryable\b", code):
        problems.append("the merge step never asks board_merge.py whether a refusal is retryable, "
                        "so a transient failure would be handed over as refused")
    return problems


def find_merge_calls(code):
    """Every `gh pr merge` call with its backslash-continued lines. A line is
    any run of characters that is not a backslash-newline, so a continuation's
    flags are part of the call and are checked with it."""
    line_re = r"(?:[^\\\n]|\\(?!\n))*"
    return re.findall(r"gh\s+pr\s+merge\b" + line_re + r"(?:\\\n" + line_re + r")*", code)


_RUN_KEY_RE = re.compile(r"^(\s*(?:-\s+)?)run:(?:\s+(.*))?$")


def _run_blocks_text(lines):
    """The non-comment lines of every `run:` body in `lines` -- a workflow,
    a job or a step -- and nothing else: an `env:`, `if:` or `with:` value
    is not code the job runs, so a rule about what the job runs must not
    fire on it (#889, code review of #1059). A block scalar (`run: |`)
    runs to the first non-blank line indented no deeper than its key; an
    inline value (`run: cmd`) is that one line."""
    out = []
    lines = list(lines)
    i = 0
    while i < len(lines):
        match = _RUN_KEY_RE.match(lines[i])
        i += 1
        if not match:
            continue
        value = (match.group(2) or "").strip()
        if value and value[0] not in "|>":
            out.append(value)
            continue
        key_col = len(match.group(1))
        while i < len(lines):
            line = lines[i]
            if line.strip() and len(line) - len(line.lstrip()) <= key_col:
                break
            if not line.lstrip().startswith("#"):
                out.append(line)
            i += 1
    return "\n".join(out)


def check_run_blocks_text_self_test():
    """_run_blocks_text() reads `run:` bodies only: a forbidden flag or a
    refusal phrase in an `env:`, `if:` or `with:` value, or in a comment, is
    not in its text, and a block or inline `run:` is."""
    workflow = (
        "jobs:\n"
        "  merge:\n"
        "    if: \"!contains(github.event.head_commit.message, '--admin')\"\n"
        "    steps:\n"
        "      - name: Merge\n"
        "        env:\n"
        "          NOTE: not mergeable\n"
        "        with:\n"
        "          args: --auto\n"
        "        run: |\n"
        "          # --admin in a comment\n"
        "          gh pr merge \"$PR\" --squash\n"
        "\n"
        "          echo done\n"
        "        shell: bash\n"
        "      - run: echo inline\n"
        "      - name: After\n"
        "        if: always()\n")
    code = _run_blocks_text(workflow.splitlines())
    leaked = [word for word in ("--admin", "not mergeable", "--auto", "shell:", "always()")
              if word in code]
    missing = [word for word in ("gh pr merge", "echo done", "echo inline") if word not in code]
    if leaked or missing:
        fail("self-test: _run_blocks_text() read {0} outside a `run:` body and missed {1} "
             "inside one".format(leaked, missing))
    else:
        ok("self-test: _run_blocks_text() reads `run:` bodies only, block and inline")


_SELF_TEST_WORKFLOW = """jobs:
  merge:
    permissions:
      contents: read
      issues: write
      pull-requests: read
      actions: write
    steps:
      - run: |
          gh pr merge "$PR" --squash --match-head-commit "$SHA"
          python3 -I "$scripts/board_merge.py" retryable "$c"
  other:
    steps:
      - run: |
          gh pr merge "$PR" --squash --match-head-commit "$SHA"
"""


def check_structural_self_test():
    """The workflow rules can tell a violation from a clean job: a pasted
    identical `gh pr merge` line in another job, a widened permission, and a
    `gh ... | grep -q` pipe each fail."""
    lines = _SELF_TEST_WORKFLOW.splitlines()
    if not merge_calls_outside(lines):
        fail("self-test: an identical `gh pr merge` line pasted into another job is not caught")
    clean = job_block(lines, "merge")
    if merge_job_shape_problems(clean):
        fail("self-test: a clean merge job is flagged: {0}".format(merge_job_shape_problems(clean)))
    widened = [line.replace("contents: read", "contents: write") for line in clean]
    piped = clean + ['          gh api "repos/x/issues/1/comments" --paginate --jq \'.[].body\' | grep -qF -- "$key"']
    unretried = [line for line in clean if "retryable" not in line]
    for label, job in (("contents: write", widened), ("gh | grep -q", piped), ("no retry", unretried)):
        if not merge_job_shape_problems(job):
            fail("self-test: a merge job with {0} is not caught".format(label))
    continued = find_merge_calls('gh pr merge "$PR" --squash \\\n  --rebase --match-head-commit "$SHA"\n')
    if len(continued) != 1 or "--rebase" not in continued[0] or "--match-head-commit" not in continued[0]:
        fail("self-test: flags on a backslash-continued `gh pr merge` line are not part of the call")
    if not failures:
        ok("self-test: the merge-job rules catch a pasted merge line, widened permissions, "
           "a gh | grep -q pipe and a missing retry")


STALE_READINESS_CLAIMS = ("Awaiting a human merge", "this loop never merges, approves, or enables auto-merge")


def readiness_stale_claims(text):
    """Each STALE_READINESS_CLAIMS phrase found in a non-comment line of the
    readiness job (case-insensitive)."""
    job = job_block(text.splitlines(), "readiness") or []
    code = _run_blocks_text(job).lower()
    return [claim for claim in STALE_READINESS_CLAIMS if claim.lower() in code]


def check_readiness_stale_claims_self_test():
    old = ("  readiness:\n    steps:\n      - run: |\n          body=\"$(printf 'decision: %s\\n\\n"
           "Awaiting a human merge -- this loop never merges, approves, or enables auto-merge.' x)\"\n"
           "  merge:\n")
    if readiness_stale_claims(old) != list(STALE_READINESS_CLAIMS):
        fail("self-test: the old readiness sentence is not caught: {0}".format(readiness_stale_claims(old)))
    elif readiness_stale_claims(old.replace("          body", "          # body")):
        fail("self-test: a commented-out readiness line is flagged")
    else:
        ok("self-test: the old readiness sentence is caught, a comment is not")


# The prose half of the same claim (#889, found by the code review of #1227):
# the `merge` job can merge, so these retired sentences, each of which said
# the whole loop never merges, must not come back. Exact sentences, a
# regression guard, not a paraphrase detector. Matched after comment markers,
# quotes and line breaks are folded away, so a phrase wrapped across comment
# or docstring lines is still found.
UNSCOPED_MERGE_CLAIMS = (
    "this loop never merges, approves, or enables auto-merge",
    "the loop may report a pr ready, but it may never merge",
    "the loop stops at ready to merge",
    # select's resume note and the closing-step header comment (#889, found
    # by the code review of #1237): with the switch on, the merge job may
    # merge an awaiting-merge PR and posts its own announcement.
    "is awaiting a human merge",
    "the unmet condition, the human merge",
)
# Every board_*.py module (glob, so a new one is read without an edit here)
# and board-loop.yml itself, besides the documents named below: a fixed list
# of four missed board_eligibility.py's AWAITING_MERGE_STEP comment (found by
# the code review of #1237).
UNSCOPED_MERGE_CLAIM_DOCS = (
    ".github/scripts/verify-board-readiness.py",
    ".github/workflows/board-loop.yml",
    ".github/workflows/lint-workflows.yml",
    "specs/057-autonomous-board-loop/contracts/readiness-report.md",
)
UNSCOPED_MERGE_CLAIM_GLOB = ".github/scripts/board_*.py"


def unscoped_merge_claim_docs():
    modules = sorted(glob.glob(UNSCOPED_MERGE_CLAIM_GLOB))
    return list(UNSCOPED_MERGE_CLAIM_DOCS) + modules


def _fold_prose(text):
    """Lowercased text with `#` comment markers, quote characters and every
    run of whitespace folded to one space."""
    text = re.sub(r"(?m)^\s*#+", " ", text.lower())
    text = re.sub(r"[\"'`“”]", "", text)
    return re.sub(r"\s+", " ", text)


def unscoped_merge_claims(text):
    folded = _fold_prose(text)
    return [claim for claim in UNSCOPED_MERGE_CLAIMS if claim in folded]


def check_unscoped_merge_claims_self_test():
    wrapped = ("      # re-derived head-SHA evidence, and this loop never merges, approves,\n"
               "      # or enables auto-merge -- these six fixtures\n")
    contract = 'the\nloop stops at "ready to merge", so the item releases the board\n'
    docstring = "The loop may report a PR ready, but it may never merge, approve, or enable\n"
    scoped = ("The readiness job itself never merges, approves, or enables auto-merge;\n"
              "# no board-loop job but `merge` merges, approves, or enables auto-merge\n")
    select_note = ('                  note = "recorded pr {0} is awaiting a human merge ({1}) -- nothing to do '
                   'this run".format(\n')
    closing = ("# readiness report or the unmet condition, the human merge, and the proof\n"
               "# run, per whichever step that job represents\n")
    if unscoped_merge_claims(select_note) != [UNSCOPED_MERGE_CLAIMS[3]]:
        fail("self-test: select's old 'awaiting a human merge' resume note is not caught")
    elif unscoped_merge_claims(closing) != [UNSCOPED_MERGE_CLAIMS[4]]:
        fail("self-test: the old closing-step comment's 'the human merge' is not caught")
    elif unscoped_merge_claims(wrapped) != [UNSCOPED_MERGE_CLAIMS[0]]:
        fail("self-test: a wrapped 'this loop never merges' comment is not caught")
    elif unscoped_merge_claims(docstring) != [UNSCOPED_MERGE_CLAIMS[1]]:
        fail("self-test: the old board_readiness docstring claim is not caught")
    elif unscoped_merge_claims(contract) != [UNSCOPED_MERGE_CLAIMS[2]]:
        fail("self-test: the old contract's 'stops at \"ready to merge\"' is not caught")
    elif unscoped_merge_claims(scoped):
        fail("self-test: a claim scoped to the readiness job is flagged")
    else:
        ok("self-test: unscoped 'never merges' prose is caught, a scoped claim is not")


def check_unscoped_merge_claims():
    docs = unscoped_merge_claim_docs()
    for module in (".github/scripts/board_readiness.py", ".github/scripts/board_eligibility.py"):
        if module not in docs:
            fail("{0} matched no {1}; the unscoped-claim scan has lost its board modules".format(
                module, UNSCOPED_MERGE_CLAIM_GLOB))
    for path in docs:
        if not os.path.isfile(path):
            fail("{0} does not exist; run from the repository root".format(path))
            continue
        with open(path, encoding="utf-8") as fh:
            found = unscoped_merge_claims(fh.read())
        if found:
            fail("{0} says the whole board loop never merges, though its `merge` job does with "
                 "WING_COMMANDER_BOARD_AUTO_MERGE on; scope it to the readiness job: {1}".format(path, found))
        else:
            ok("{0} makes no unscoped 'never merges' claim".format(path))


# The live contracts' half of the same scoping (#889, found by the code review
# of #1237): with WING_COMMANDER_BOARD_AUTO_MERGE on, the `merge` job may merge
# what readiness reported ready, so no live contract may say readiness hands
# every such PR to a human, that the whole board loop never merges, or that
# the no-merge invariant forbids merge calls in all of board-loop.yml. Exact
# retired sentences, folded as UNSCOPED_MERGE_CLAIMS are.
HANDOVER_CLAIMS = (
    "handed the pr to a human",
    "handed it to a human",
    "the board loop never checks this because it never merges",
    "scans board-loop.yml for merge calls that must not exist",
    "deferring merge to a human",
)
HANDOVER_CLAIM_DOCS = (
    BOARD_LOOP,
    ".github/scripts/verify-constitution-merge-class-parity.py",
    "specs/057-autonomous-board-loop/contracts/readiness-report.md",
    "specs/061-marker-owned-in-flight/contracts/in-flight-detection.md",
    "specs/061-marker-owned-in-flight/contracts/resume-recovery.md",
    "specs/062-lifecycle-review-gate/contracts/readiness-and-merge.md",
)
BOARD_LOOP_CONTRACT = "specs/057-autonomous-board-loop/contracts/board-loop-workflow.md"
MERGE_CONTRACT = "specs/115-board-loop-self-merge/contracts/board-merge.md"


def handover_claims(text):
    folded = _fold_prose(text)
    return [claim for claim in HANDOVER_CLAIMS if claim in folded]


def _jobs_section(text):
    """The board-loop workflow contract's "## Jobs ..." sections, joined."""
    parts = re.split(r"(?m)^## ", text)
    return "\n".join(part for part in parts if part.startswith("Job"))


def lists_merge_job(contract_text):
    """True when a numbered entry in the contract's job list names the
    `merge` job and points at its own contract."""
    return re.search(r"(?m)^\d+\. `merge` \S+ " + re.escape(MERGE_CONTRACT),
                     _jobs_section(contract_text)) is not None


def check_handover_claims_self_test():
    in_flight = ("    `awaiting-merge` (#532) never qualifies either, whatever its PR's\n"
                 "    state: readiness already handed the PR to a human, and no job\n")
    resume = "   ready and handed it to a human), and its pr either resolves OPEN or\n"
    mergeable = ("   `mergeable` field is `MERGEABLE` (not `UNKNOWN`/`CONFLICTING`); the\n"
                 "   board loop never checks this because it never merges, so no existing\n")
    docstring = ("verify-board-readiness.py's `check_no_merge_invariant`, which scans\n"
                 "board-loop.yml for merge calls that must not exist. Here the merge call is\n")
    header = ("# closed resume path, prove) -- deferring merge to a human (FR-003).\n")
    scoped = ("    state: the readiness job stopped at ready, and the `merge` job\n"
              "   board loop's readiness job never checks this because it never merges\n"
              "board-loop.yml outside its `merge` job (spec 115) for merge calls that must\n")
    stale_jobs = ("## Jobs (schedule/dispatch path)\n\n"
                  "6. `readiness` — contracts/readiness-report.md. Never merges (FR-068).\n\n"
                  "## Job (resume path)\n\n7. `prove` — contracts/prove-step.md\n")
    listed_jobs = stale_jobs.replace(
        "\n\n## Job (resume path)",
        "\n7. `merge` — {0}.\n\n## Job (resume path)".format(MERGE_CONTRACT))
    elsewhere = stale_jobs + "\n## Notes\n\n7. `merge` — {0}.\n".format(MERGE_CONTRACT)
    if handover_claims(in_flight) != [HANDOVER_CLAIMS[0]]:
        fail("self-test: in-flight-detection.md's 'handed the PR to a human' is not caught")
    elif handover_claims(resume) != [HANDOVER_CLAIMS[1]]:
        fail("self-test: resume-recovery.md's 'handed it to a human' is not caught")
    elif handover_claims(mergeable) != [HANDOVER_CLAIMS[2]]:
        fail("self-test: readiness-and-merge.md's 'board loop never checks this' is not caught")
    elif handover_claims(docstring) != [HANDOVER_CLAIMS[3]]:
        fail("self-test: the parity gate's whole-file no-merge description is not caught")
    elif handover_claims(header) != [HANDOVER_CLAIMS[4]]:
        fail("self-test: board-loop.yml's header 'deferring merge to a human' is not caught")
    elif handover_claims(scoped):
        fail("self-test: a claim scoped to the readiness job or outside `merge` is flagged")
    elif lists_merge_job(stale_jobs):
        fail("self-test: a job list with no `merge` entry passes")
    elif not lists_merge_job(listed_jobs):
        fail("self-test: a job list naming `merge` and its contract is not recognised")
    elif lists_merge_job(elsewhere):
        fail("self-test: a `merge` entry outside the Jobs sections passes")
    else:
        ok("self-test: 'handed to a human' contract prose is caught, and the job list must name `merge`")


def _doc_text(path):
    """A document's text; a workflow's with its moved step bodies in place."""
    if path.startswith(WORKFLOWS_DIR + "/"):
        return read_workflow_text(path)
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def check_handover_claims():
    for path in HANDOVER_CLAIM_DOCS + tuple(unscoped_merge_claim_docs()):
        if not os.path.isfile(path):
            fail("{0} does not exist; run from the repository root".format(path))
            continue
        found = handover_claims(_doc_text(path))
        if found:
            fail("{0} says readiness hands the PR to a human or the board loop never merges, "
                 "though the `merge` job may merge it with WING_COMMANDER_BOARD_AUTO_MERGE on; "
                 "say the readiness job stops at ready and the `merge` job or a human takes it: "
                 "{1}".format(path, found))
        else:
            ok("{0} makes no 'handed to a human' claim".format(path))
    if not os.path.isfile(BOARD_LOOP) or not os.path.isfile(BOARD_LOOP_CONTRACT):
        fail("{0} or {1} does not exist; run from the repository root".format(
            BOARD_LOOP, BOARD_LOOP_CONTRACT))
        return
    has_merge_job = re.search(r"(?m)^  merge:\s*$", board_loop_text()) is not None
    with open(BOARD_LOOP_CONTRACT, encoding="utf-8") as fh:
        listed = lists_merge_job(fh.read())
    if has_merge_job and not listed:
        fail("{0} has a `merge` job but {1}'s job list has no `merge` entry pointing at {2}".format(
            BOARD_LOOP, BOARD_LOOP_CONTRACT, MERGE_CONTRACT))
    else:
        ok("{0}'s job list names the `merge` job".format(BOARD_LOOP_CONTRACT))


def board_loop_text(path=BOARD_LOOP):
    """board-loop.yml's text with every moved step body (a select-job step
    whose `run:` calls .github/scripts/board-loop-steps/*.sh) back in place.
    Every check here reads board-loop.yml through this, never open(): the
    raw file holds only the one-line call, so a merge, approve or auto-merge
    call added to a step script would pass unseen."""
    return read_workflow_text(path)


def forbidden_merge_problems(lines):
    """The board-loop-wide merge rules: no --admin, --auto or approval in any
    `run:` body, and no `gh pr merge` outside the merge job."""
    code = _run_blocks_text(lines)
    problems = []
    for pattern, label in ((r"--admin\b", "--admin"), (r"--auto\b", "--auto"),
                           (r"gh\s+pr\s+review\b[^\n]*--approve", "gh pr review --approve"),
                           (r"event=APPROVE\b", "event=APPROVE")):
        if re.search(pattern, code):
            problems.append("{0} contains {1}".format(BOARD_LOOP, label))
    outside = merge_calls_outside(lines)
    if outside:
        problems.append("`gh pr merge` outside the merge job: {0}".format(outside[0].strip()))
    return problems


def check_step_script_merge_self_test():
    """A merge call planted in a moved step body is caught (review of the
    board-loop size fix: appending `gh pr merge "$PR" --admin --merge` to
    select-resume.sh once gave 0 failures, because this gate read the raw
    file, where that body is a one-line call)."""
    if not os.path.isfile(BOARD_LOOP) or not os.path.isdir(STEP_SCRIPT_DIR):
        fail("step-script merge self-test: {0} or {1} does not exist".format(BOARD_LOOP, STEP_SCRIPT_DIR))
        return
    with open(BOARD_LOOP, encoding="utf-8") as fh:
        raw = fh.read()
    called = sorted(set(re.findall(r"board-loop-steps/([A-Za-z0-9._-]+\.sh)", raw)))
    if not called:
        fail("step-script merge self-test: {0} calls no step script; retire this test".format(BOARD_LOOP))
        return
    with tempfile.TemporaryDirectory() as tmp:
        shutil.copytree(STEP_SCRIPT_DIR, os.path.join(tmp, STEP_SCRIPT_DIR))
        os.makedirs(os.path.join(tmp, WORKFLOWS_DIR))
        workflow = os.path.join(tmp, BOARD_LOOP)
        with open(workflow, "w", encoding="utf-8") as fh:
            fh.write(raw)
        baseline = forbidden_merge_problems(board_loop_text(workflow).splitlines())
        missed = []
        for name in called:
            script = os.path.join(tmp, STEP_SCRIPT_DIR, name)
            with open(script, encoding="utf-8") as fh:
                original = fh.read()
            with open(script, "a", encoding="utf-8") as fh:
                fh.write('gh pr merge "$PR" --admin --merge\n')
            if not forbidden_merge_problems(board_loop_text(workflow).splitlines()):
                missed.append(name)
            with open(script, "w", encoding="utf-8") as fh:
                fh.write(original)
    if baseline:
        fail("step-script merge self-test: the unplanted copy already fails: {0}".format(baseline))
    elif missed:
        fail("a `gh pr merge --admin` call planted in a step script is not caught: {0}".format(missed))
    else:
        ok("self-test: a merge call planted in any board-loop step script is caught")


def check_board_loop():
    if not os.path.isfile(BOARD_LOOP):
        fail("{0} does not exist; run from the repository root".format(BOARD_LOOP))
        return
    text = board_loop_text()
    lines = text.splitlines()
    merge_job = job_block(lines, "merge")
    if merge_job is None:
        fail("{0} has no `merge` job".format(BOARD_LOOP))
        return
    merge_code = _run_blocks_text(merge_job)

    for problem in forbidden_merge_problems(lines):
        fail(problem)
    merge_calls = find_merge_calls(merge_code)
    if not merge_calls:
        fail("the merge job never calls `gh pr merge`")
    for call in merge_calls:
        if "--match-head-commit" not in call:
            fail("a `gh pr merge` call without --match-head-commit: {0}".format(call.splitlines()[0]))
        if "--squash" not in call or re.search(r"--(merge|rebase)\b", call):
            fail("a `gh pr merge` call that is not --squash only: {0}".format(call.splitlines()[0]))
    for problem in merge_job_shape_problems(merge_job):
        fail(problem)

    # The `if:` expression runs from its key to the next job-level key (the
    # `runs-on:` line), not a fixed number of lines.
    if_lines = []
    in_if = False
    for line in merge_job[1:]:
        if re.match(r"^    if:", line):
            in_if = True
        elif in_if and re.match(r"^    \S", line):
            break
        if in_if:
            if_lines.append(line.strip())
    condition = " ".join(if_lines)
    if "WING_COMMANDER_BOARD_AUTO_MERGE" not in condition or "WING_COMMANDER_BOARD_LOOP_PAUSED" not in condition:
        fail("the merge job's `if:` must carry both WING_COMMANDER_BOARD_AUTO_MERGE and "
             "WING_COMMANDER_BOARD_LOOP_PAUSED")
    elif not re.search(r"WING_COMMANDER_BOARD_AUTO_MERGE\s*==\s*'true'", condition):
        fail("the merge job runs unless the switch is exactly 'true' -- it must be off by default")
    else:
        ok("merge job: pinned --squash merge, no --admin/--auto/approve, both switches in its `if:`")

    # Owner, 2026-11-25: the readiness report said "Awaiting a human merge --
    # this loop never merges, approves, or enables auto-merge." while the
    # merge job below merged fix-class PRs with the switch on. Neither half
    # of that sentence may come back.
    stale = readiness_stale_claims(text)
    if stale:
        fail("board-loop.yml's readiness report carries a stale merge claim again: {0}".format(stale))
    else:
        ok("readiness report makes no 'awaiting a human merge' / 'never merges' claim")

    issue_post = merge_code.find("gh issue comment \"$ISSUE_NUMBER\"")
    pr_post = merge_code.find("gh pr comment \"$PR_NUMBER\"")
    if issue_post < 0 or pr_post < 0 or issue_post > pr_post:
        fail("the announce step must post the issue comment (with its marker) before the PR comment, "
             "which is the dedup source")
    if '"MERGED"' not in merge_code:
        fail("the merge step must treat an already-MERGED PR as merged before classifying a failure")
    if "--carry-round-from" not in merge_code or "--base-sha" not in merge_code:
        fail("the merged/handed-over markers must carry branch, base_sha and the round")
    if re.search(r"gh\s+workflow\s+run\b", merge_code):
        fail("the merge job dispatches a run itself; proof comes only from prove-gate (research D8)")
    else:
        ok("merge job dispatches no run")
    # A merged item reaches prove-gate through the PR's closed event, which
    # only an App-token merge starts (a GITHUB_TOKEN one starts no workflow).
    merge_step = next((block for block in re.split(r"\n      - name: ", "\n".join(merge_job))
                       if "gh pr merge" in block), "")
    if "GH_TOKEN: ${{ env.WC_BOT_TOKEN }}" not in merge_step:
        fail("the merge step must run with the App token (env.WC_BOT_TOKEN) so the closed event "
             "reaches prove-gate")
    prove_gate = job_block(lines, "prove-gate")
    if prove_gate is None or "github.event_name == 'pull_request'" not in "\n".join(prove_gate):
        fail("prove-gate no longer runs on the pull_request closed event a merge produces")
    else:
        ok("merge runs as the App and prove-gate takes its closed event")

    # The decision logic has one home: the fresh verdict (spec 147), read by
    # board_merge.py (CLAUDE.md).
    run_codes = []
    for path in sorted(glob.glob(os.path.join(WORKFLOWS_DIR, "*.yml"))):
        run_codes.append((path, _run_blocks_text(read_workflow_text(path).splitlines())))
    for problem in workflow_copy_problems(run_codes):
        fail(problem)
    for name in ("attributed_to_auto_update", "verification_passed_at_head"):
        if name not in condition_name_copies("python3 -c 'print({0})'".format(name)):
            fail("the single-home scan no longer sees the bump evidence name {0} in a workflow".format(name))
    probe = workflow_copy_problems([("a.yml", "grep -q 'not mergeable' \"$err\""), ("z.yml", "echo ok")])
    if not any(p.startswith("a.yml carries a refusal regex") for p in probe):
        fail("the single-home scan no longer sees a refusal regex in a workflow that is not read last: "
             "{0}".format(probe))
    else:
        ok("the single-home scan reads every workflow for a refusal regex, not only the last")


def check_readiness_head_binding():
    """Full review of PR #1059: decide() trusts readiness's backstop only at
    `readiness_head_sha`, so that output must be the head the backstop step
    measured (its own `git rev-parse HEAD` after the branch fetch), not only
    the head a later `gh pr view` read: a push between the two would bind a
    backstop measured on one head to another."""
    readiness = job_block(board_loop_text().splitlines(), "readiness")
    if readiness is None:
        fail("{0} has no `readiness` job".format(BOARD_LOOP))
        return
    text = "\n".join(readiness)
    steps = {block.split("\n", 1)[0]: block for block in re.split(r"\n      - name: ", text)}
    backstop = steps.get("Re-apply the route backstop to the current final diff", "")
    evaluate = steps.get("Evaluate readiness", "")
    problems = []
    if 'MEASURED_HEAD_SHA="$(git rev-parse HEAD)"' not in backstop or "head-sha=" not in backstop:
        problems.append("the backstop step does not output the head it measured (git rev-parse HEAD)")
    if "BACKSTOP_HEAD_SHA: ${{ steps.final-diff-backstop.outputs.head-sha }}" not in evaluate:
        problems.append("Evaluate readiness does not read the backstop step's measured head")
    elif not re.search(r'decision\["head_sha"\] == backstop_head', evaluate):
        problems.append("Evaluate readiness writes head-sha without comparing it to the backstop's measured head")
    if "head-sha: ${{ steps.decide.outputs.head-sha }}" not in text:
        problems.append("the readiness job's head-sha output is not Evaluate readiness's bound head")
    for problem in problems:
        fail("readiness head binding: {0}".format(problem))
    if not problems:
        ok("readiness's head-sha output is the head its backstop measured, or empty")


SNAPSHOT_STEP = "Fetch the PR snapshot at its current head"
ISSUE_COMMENTS_FETCH = 'issues/$ISSUE_NUMBER/comments" --paginate'


def step_block(job_lines, name):
    """The lines of the step named `name` in a job, up to the job's next step."""
    start = None
    for i, line in enumerate(job_lines):
        if re.fullmatch(r"      - name: (.*)", line):
            if start is not None:
                return job_lines[start:i]
            if line == "      - name: {0}".format(name):
                start = i
    return job_lines[start:] if start is not None else []


def review_head_binding_problems(merge_job):
    """Spec 147 FR-001/FR-003 (superseding PR #1059's review binding):
    readiness's "ready" can come from an earlier run's marker that never
    re-checks the head, so the merge job reads the verdict fresh for the exact
    head instead: every decide call, the retry's included, is given `--repo`
    and `--pr`, from which board_merge.py reads wc_merge_evidence.
    fresh_verdict(), and none is given readiness's own outputs or the fix
    issue's comments to decide from."""
    code = _run_blocks_text(merge_job)
    decides = re.findall(r"board_merge\.py\" decide\b(?:[^\n]*\\\n)*[^\n]*", code)
    problems = []
    if len(decides) < 2:
        problems.append("expected the decision and the retry's re-decision, found {0} decide call(s)".format(
            len(decides)))
    for call in decides:
        if '--repo "$GITHUB_REPOSITORY"' not in call or '--pr "$PR_NUMBER"' not in call:
            problems.append("a decide call does not read the fresh verdict (--repo and --pr)")
        if "--issue-comments" in call:
            problems.append("a decide call still decides from the issue's comments, not the verdict")
    if ISSUE_COMMENTS_FETCH in _run_blocks_text(step_block(merge_job, SNAPSHOT_STEP)):
        problems.append("the snapshot step still fetches the issue's comments for a decision the verdict makes")
    return problems


def check_review_head_binding():
    merge_job = job_block(board_loop_text().splitlines(), "merge") or []
    problems = review_head_binding_problems(merge_job)
    for problem in problems:
        fail("verdict binding: {0}".format(problem))
    if not problems:
        ok("every decide call of the merge job reads the fresh verdict for its PR")
    # Self-test: a decide call without --pr is caught.
    mutated = [line.replace('--pr "$PR_NUMBER"', "", 1) if "--inputs" in line and "--repo" in line else line
               for line in merge_job]
    if mutated == merge_job or not review_head_binding_problems(mutated):
        fail("verdict binding self-test: a decide call without --pr is not caught")
    else:
        ok("verdict binding self-test: a decide call without --pr is caught")


def check_pass2_findings():
    """Pass 2 of review-until-clean on PR #1059: whether the App merged a PR
    is decided by board_merge.merged_by_us(), never by a second copy of the
    login normalization in workflow jq; a PR merged by someone else is
    announced as merged elsewhere, never as "Not merged"; and the merge job,
    which reads no history, checks out shallow."""
    bot = "wing-commander[bot]"
    merged_by_us = getattr(board_merge, "merged_by_us", None)
    if merged_by_us is None:
        fail("board_merge.py has no merged_by_us(): who merged the PR is decided in workflow shell")
    else:
        # gh renders a bot merger as {"is_bot": true, "login": "app/<slug>"}
        # (mergedBy{login,...on User{id,name}}, the same shape as author).
        # A user whose login equals the App slug is not the App (#889,
        # found by the code review of #1084).
        cases = (({"mergedBy": {"login": "app/wing-commander", "is_bot": True}, "headRefOid": "aaa1"}, "aaa1", True),
                 ({"mergedBy": {"login": "Wing-Commander[bot]", "is_bot": True}, "headRefOid": "aaa1"},
                  "aaa1", True),
                 ({"mergedBy": {"login": "wing-commander", "is_bot": False, "id": "U_1"}, "headRefOid": "aaa1"},
                  "aaa1", False),
                 ({"mergedBy": {"login": "wing-commander"}, "headRefOid": "aaa1"}, "aaa1", False),
                 ({"mergedBy": {"login": "app/wing-commander", "is_bot": True}, "headRefOid": "bbb2"},
                  "aaa1", False),
                 ({"mergedBy": {"login": "someone"}, "headRefOid": "aaa1"}, "aaa1", False),
                 ({"mergedBy": None, "headRefOid": "aaa1"}, "aaa1", False),
                 ({"mergedBy": {"login": "app/wing-commander"}, "headRefOid": ""}, "", False))
        bad = [(pr, head) for pr, head, want in cases if merged_by_us(pr, bot, head) != want]
        for pr, head in bad:
            fail("merged_by_us({0!r}, head {1!r}) is wrong".format(pr, head))
        if not bad:
            ok("merged_by_us() holds only for this App's merge at the pinned head")
    merge_job = job_block(board_loop_text().splitlines(), "merge") or []
    merge_code = _run_blocks_text(merge_job)
    if re.search(r"sub\(\s*\"\^app/", merge_code) or "merged-by-us" not in merge_code:
        fail("the merge step normalizes mergedBy.login in jq instead of asking board_merge.py merged-by-us "
             "(the login rule's one home is board_item_marker.app_slug)")
    elif any(re.fullmatch(r"\s*fetch-depth:\s*0\s*", line) for line in merge_job):
        fail("the merge job checks out with fetch-depth: 0; it reads no history")
    else:
        ok("the merge job asks board_merge.py who merged the PR and checks out shallow")
    decision = {"head_sha": "aaa1", "class": "fix", "may_merge": True, "unmet_reason": None,
                "conditions": {"switch_on": True}}
    text = board_merge.render_announcement(decision, "not-merged", {})
    if text.startswith("Not merged") or "merged_elsewhere" not in text:
        fail("a PR merged by someone else is announced as {0!r}".format(text.split("\n", 1)[0]))
    else:
        ok("a PR merged elsewhere is announced as merged elsewhere, keeping its outcome record")


SNAPSHOT_CALL_RE = re.compile(r"board_merge\.py\"? snapshot\b")


def snapshot_fetch_problems(merge_job):
    """#889: every snapshot a decision reads comes from board_merge.py
    snapshot (whole REST lists and their counts), never a bare `gh pr view
    --json` of the truncating lists."""
    problems = []
    code = _run_blocks_text(merge_job)
    # Any `gh pr view --json` naming a truncating list, or a field list it
    # cannot see (a variable), is a snapshot read outside fetch_snapshot().
    if re.search(r"gh\s+pr\s+view\b[^\n]*--json[\s=]+(\"?\$|[\w,]*\b(files|commits|comments)\b)", code) \
            or "snapshot-fields" in code:
        problems.append("the merge job reads files, commits or comments with a bare `gh pr view --json`")
    steps = [block for block in re.split(r"\n      - name: ", "\n".join(merge_job))[1:]]
    fetching = [block for block in steps if SNAPSHOT_CALL_RE.search(_run_blocks_text(block.splitlines()))]
    if len(fetching) < 2:
        problems.append("expected the fresh fetch and the retry to use board_merge.py snapshot, found {0} "
                        "step(s)".format(len(fetching)))
    return problems


def check_889_findings():
    """#889, before WING_COMMANDER_BOARD_AUTO_MERGE is enabled: identity is
    the account GitHub resolved (type Bot), never a login or email alone;
    each list is whole; a verification record counts only when the Actions
    API confirms its run. The fixtures cover the rules; this covers the
    PR-author filter and the workflows that feed them."""
    bot = "wing-commander[bot]"
    snap = dict(_bump_snapshot(9, "2026-10-09T00:00:00Z", "hhh9", [_verified("hhh9", 50)]),
                author={"login": "wing-commander", "is_bot": False})
    if board_merge.attributed_to_auto_update(snap, bot):
        fail("a user account named like the App is taken as the bot's auto-update PR")
    else:
        ok("a user account named like the App is never an auto-update PR author")
    merge_job = job_block(board_loop_text().splitlines(), "merge") or []
    problems = snapshot_fetch_problems(merge_job)
    for problem in problems:
        fail("snapshot fetch: {0}".format(problem))
    if not problems:
        ok("every merge-job snapshot is board_merge.py snapshot's whole read")
    for pasted_read in ('gh pr view "$n" -R "$GITHUB_REPOSITORY" --json "$fields" > x.json',
                        'gh pr view "$n" -R "$GITHUB_REPOSITORY" --json "$snapshot_fields" > x.json',
                        'gh pr view "$n" -R "$GITHUB_REPOSITORY" --json number,files,commits,comments > x.json'):
        if not snapshot_fetch_problems(merge_job + ["      - run: |", "          " + pasted_read]):
            fail("snapshot fetch self-test: a pasted `{0}` read is not caught".format(pasted_read))
        else:
            ok("snapshot fetch self-test: a pasted `{0}` read is caught".format(pasted_read))
    wrapper = board_merge.AUTO_UPDATE_WRAPPER_PATH
    if not os.path.isfile(wrapper):
        fail("AUTO_UPDATE_WRAPPER_PATH {0} does not exist".format(wrapper))
    else:
        with open(wrapper, encoding="utf-8") as fh:
            if "uses: ./{0}".format(board_merge.AUTO_UPDATE_STAGE_PATH) not in fh.read():
                fail("{0} does not call {1}".format(wrapper, board_merge.AUTO_UPDATE_STAGE_PATH))
            else:
                ok("the verification run's workflow paths name the real wrapper and stage")
    with open(AUTO_UPDATE, encoding="utf-8") as fh:
        stage = fh.read()
    upload = "name: {0}${{{{ steps.open-pr.outputs.verified-head }}}}".format(
        board_merge.BUMP_VERIFICATION_ARTIFACT_PREFIX)
    if upload not in stage or 'echo "verified-head=$head_sha"' not in stage:
        fail("{0} does not upload the artifact naming the head its record verified ({1})".format(AUTO_UPDATE, upload))
    else:
        ok("the auto-update run uploads the artifact that binds its record to the head")
    for problem in verified_head_upload_problems(stage):
        fail("{0}: {1}".format(AUTO_UPDATE, problem))
    check_verification_run_read_warns()
    check_verification_run_keeps_ref()
    check_merge_contract_names_stage_ref()


def verified_head_upload_problems(stage):
    """Once the record is posted, nothing between it and the upload may fail
    the step (a skipped upload strands a verified PR, unconfirmable for
    good), and a missing record file fails the upload instead of leaving a
    green run with no artifact."""
    problems = []
    lines = stage.splitlines()
    start = next((i for i, line in enumerate(lines) if 'echo "verified-head=$head_sha"' in line), None)
    end = next((i for i, line in enumerate(lines) if "- name: Record the verified head on the run" in line), None)
    if start is None or end is None or end < start:
        return ["the open-pr step's verified-head output or the upload step is missing"]
    commands = re.sub(r"\\\n\s*", " ", "\n".join(lines[start + 1:end])).splitlines()
    for line in commands:
        code = line.strip()
        if code.startswith("gh ") and "||" not in code:
            problems.append("`{0}` after the verified-head output can fail the step and skip the upload".format(
                code[:60]))
    upload = "\n".join(lines[end:end + 12])
    if "if-no-files-found: error" not in upload:
        problems.append("the verified-head upload does not set `if-no-files-found: error`")
    return problems


def check_verification_run_read_warns():
    """A verification run that cannot be read fails closed and says why on
    stderr (a 403 is a token or permission fault, not an unverified PR)."""
    import contextlib
    import io
    import subprocess

    def refused(args, token=None):
        raise subprocess.CalledProcessError(1, ["gh"] + list(args), stderr="HTTP 403: Resource not accessible")
    saved, err = board_merge._gh, io.StringIO()
    board_merge._gh = refused
    try:
        with contextlib.redirect_stderr(err):
            run = board_merge._fetch_verification_run("o/r", {"run_id": "9"}, "t")
    finally:
        board_merge._gh = saved
    if run is not None or "HTTP 403" not in err.getvalue():
        fail("an unreadable verification run is not reported on stderr (got {0!r})".format(err.getvalue()))
    else:
        ok("an unreadable verification run fails closed and names the refusal")


def check_verification_run_keeps_ref():
    """#889 (found by the code review of #1084): the snapshot carries each
    called workflow's resolved `ref` beside its path, and a run whose stage
    call resolved to a ref other than main does not confirm a record, even
    with head_branch main. The shape is the Actions API's (a schedule run
    of the wrapper on main: path `<repo>/<stage>@<sha>`, ref refs/heads/main)."""
    import json as _json
    api_run = {"id": 9, "path": board_merge.AUTO_UPDATE_WRAPPER_PATH, "event": "schedule",
               "head_branch": "main", "repository": {"full_name": "o/r"}, "status": "completed",
               "conclusion": "success",
               "referenced_workflows": [{"path": "o/r/{0}@abc0123".format(board_merge.AUTO_UPDATE_STAGE_PATH),
                                         "ref": "refs/heads/main", "sha": "abc0123"}]}
    head = "cccc333"
    saved_gh, saved_items = board_merge._gh, board_merge._gh_items
    board_merge._gh = lambda args, token=None: _json.dumps(api_run)
    board_merge._gh_items = lambda path, token, jq: [
        {"name": board_merge.BUMP_VERIFICATION_ARTIFACT_PREFIX + head}]
    try:
        run = board_merge._fetch_verification_run("o/r", {"run_id": "9"}, "t")
    finally:
        board_merge._gh, board_merge._gh_items = saved_gh, saved_items
    record = {"run_id": "9", "head_sha": head, "result": "passed"}
    problems = []
    if not board_merge.verification_run_confirms(record, run, head):
        problems.append("a fetched main run calling the stage from main does not confirm its record")
    for ref in ("refs/heads/attacker-branch", None):
        other = dict(run, referenced_workflows=[dict(w, ref=ref) for w in run["referenced_workflows"]])
        if board_merge.verification_run_confirms(record, other, head):
            problems.append("a run whose stage call resolved to {0!r} confirms a record".format(ref))
    for problem in problems:
        fail(problem)
    if not problems:
        ok("the verification run's stage call must resolve to refs/heads/main")


def merge_contract_stage_ref_problems(text):
    """#889 (found by the code review of #1284): the live contract says
    what verification_run_confirms() checks, so the stage call's resolved
    `ref` must appear in both places the contract names the run's facts:
    the snapshot step (called workflows with their `ref`) and the
    verification_run_confirms bullet (the call's `ref` is
    refs/heads/<BASE_BRANCH>)."""
    problems = []
    want = "`refs/heads/{0}`".format(board_merge.BASE_BRANCH)
    step4 = re.search(r"(?m)^4\. .*$", text)
    if not step4 or "called workflows each with the `ref`" not in step4.group(0):
        problems.append("step 4 does not say the snapshot keeps each called workflow's `ref`")
    bullet = re.search(r"(?m)^- `verification_run_confirms\(.*$", text)
    if not bullet or "AUTO_UPDATE_STAGE_PATH" not in bullet.group(0) or want not in bullet.group(0):
        problems.append("the verification_run_confirms bullet does not require the stage call's `ref` to be "
                        "{0}".format(want))
    return problems


def check_merge_contract_names_stage_ref():
    with open(MERGE_CONTRACT, encoding="utf-8") as fh:
        text = fh.read()
    problems = merge_contract_stage_ref_problems(text)
    for problem in problems:
        fail("{0}: {1}".format(MERGE_CONTRACT, problem))
    stale = text.replace(" each with the `ref` the call resolved to", "").replace(
        " and that call's `ref` is `refs/heads/{0}`".format(board_merge.BASE_BRANCH), "")
    if stale == text or len(merge_contract_stage_ref_problems(stale)) != 2:
        fail("the contract stage-ref check does not refuse a contract without the ref requirement")
    if not problems:
        ok("{0} names the stage call's ref requirement".format(MERGE_CONTRACT))


MARKER_DROPPED_FIELDS = ("spec_request", "outcome_reason", "recovery_attempted", "nr_*")
# The board_item_marker.py flags that would carry one of those fields (or a
# backlog line id) onto a merged or handed-over marker.
MARKER_DROPPED_FLAGS = ("--outcome-reason", "--recovery-attempted", "--nr-count",
                        "--nr-head-sha", "--nr-class", "--nr-reason", "--spec-request", "--line")


def merge_contract_marker_fields_problems(text):
    """#889 (found by the code review of #1059), settled by the session
    decision on #1321: merged and handed-over markers keep dropping the
    newest marker's other fields, and step 8 says so."""
    step8 = re.search(r"(?m)^8\. .*$", text)
    if not step8:
        return ["the contract has no step 8"]
    line = step8.group(0)
    problems = []
    if "carry only the round, the branch and the base" not in line:
        problems.append("step 8 does not say merged and handed-over markers carry only the round, the branch and the base")
    missing = [f for f in MARKER_DROPPED_FIELDS if "`{0}`".format(f) not in line]
    if missing:
        problems.append("step 8 does not name the fields it drops: {0}".format(", ".join(missing)))
    return problems


def merge_marker_flag_problems(merge_code):
    """The merge job's merged/handed-over render passes no dropped field."""
    render = re.search(r"marker_args=\((.*?)\)", merge_code, re.S)
    if not render:
        return ["the merge job no longer builds its marker from marker_args=(...)"]
    calls = [l for l in merge_code.splitlines()
             if "board_item_marker.py" in l and re.search(r"--step\s+(merged|handed-over)\b", l)]
    if len(calls) != 2:
        return ["expected one merged and one handed-over board_item_marker.py render, found {0}".format(len(calls))]
    text = render.group(1) + "\n" + "\n".join(calls)
    return ["the merged/handed-over marker passes {0}, a field step 8 says it drops".format(flag)
            for flag in MARKER_DROPPED_FLAGS if re.search(re.escape(flag) + r"\b", text)]


def check_merge_contract_marker_fields():
    with open(MERGE_CONTRACT, encoding="utf-8") as fh:
        text = fh.read()
    problems = merge_contract_marker_fields_problems(text)
    for problem in problems:
        fail("{0}: {1}".format(MERGE_CONTRACT, problem))
    stale = re.sub(r"(?m)^(8\. Fix class: write the issue marker `merged` or `handed-over`\. ).*?\(#889\)[^.]*\.(?: |$)",
                   r"\1", text)
    if stale == text or len(merge_contract_marker_fields_problems(stale)) != 2:
        fail("the step-8 marker-fields check does not refuse a contract without the sentence")
    merge_code = _run_blocks_text(job_block(board_loop_text().splitlines(), "merge") or [])
    flag_problems = merge_marker_flag_problems(merge_code)
    for problem in flag_problems:
        fail(problem)
    carried = merge_code.replace('--base-sha "$BASE_SHA"', '--base-sha "$BASE_SHA" --outcome-reason "$r"', 1)
    if carried == merge_code or not merge_marker_flag_problems(carried):
        fail("the marker-flag check does not refuse a merged marker that carries --outcome-reason")
    if not problems and not flag_problems:
        ok("merged and handed-over markers carry only the round, branch and base, as step 8 says")


def check_auto_update():
    if not os.path.isfile(AUTO_UPDATE):
        fail("{0} does not exist".format(AUTO_UPDATE))
        return
    with open(AUTO_UPDATE, encoding="utf-8") as fh:
        body = _run_blocks_text(fh.read().splitlines())
    if re.search(r"gh\s+pr\s+merge\b", body):
        fail("{0} merges a PR; the stage never merges its own (FR-013)".format(AUTO_UPDATE))
    if "--bump-verification" not in body:
        fail("{0} does not post the wc-bump-verification record (board_item_marker.py "
             "--bump-verification)".format(AUTO_UPDATE))
    if not failures:
        ok("auto-update stage posts the verification record and never merges")


def check_merged_proof_disposition():
    """A merged fix PR's disposition is board_prove.actions_only()'s."""
    snap = _bump_snapshot(10, "2026-10-10T00:00:00Z", "iii0")
    fix = _fix_decision("iii0")
    for files, want in (([{"path": ".github/workflows/x.yml"}], "a proof re-drive follows the merge"),
                        ([{"path": "docs/x.md"}], "no proof re-drive is needed"),
                        # #889: a rename away from a workflow is an Actions change.
                        ([{"path": "docs/x.yml", "previousPath": ".github/workflows/x.yml"}],
                         "a proof re-drive follows the merge")):
        line = next((l for l in board_merge.render_announcement(fix, "merged", dict(snap, files=files),
                                                                 merge_sha="mmm0").splitlines()
                     if l.startswith("Proof: ")), "")
        if want not in line:
            fail("a merged fix PR touching {0} is announced {1!r}, want {2!r}".format(files[0], line, want))
        else:
            ok("a merged fix PR touching {0} keeps the actions_only() disposition".format(files[0]))


# Owner decision, 2026-12-03 (Roadmap issue): a Spec Kit version-bump PR is
# merged only by the owner, never by the board loop, whatever
# WING_COMMANDER_BOARD_AUTO_MERGE says. What a bump merge path looked like
# before it was removed, in the merge job's run code and in board_merge.py.
BUMP_MERGE_JOB_PATTERNS = (
    (r"\bgh\s+pr\s+list\b", "lists open PRs (the merge job evaluates readiness's fix PR only)"),
    (r"\bpick-bump\b", "picks a bump candidate (board_merge.py pick-bump)"),
    (r"\bbump-shaped\b", "lists auto-update-shaped PRs (board_merge.py bump-shaped)"),
    (r"\bclass=bump\b", "sets a bump merge class"),
    (r"auto-update-spec-kit", "names the auto-update stage's branch or PR marker"),
)
BUMP_MERGE_MODULE_PATTERNS = (
    (r"(?m)^def\s+(?:\w*(?:evaluate|pick|decide|merge)\w*bump\w*|\w*bump\w*(?:candidate|shaped|merge|decision)\w*)"
     r"\s*\(", "defines a bump decision or pick"),
    (r"\bCONDITIONS_BUMP\b", "names bump merge conditions"),
    (r"add_parser\(\s*\"[^\"]*bump", "has a bump subcommand"),
)


def _verified_bump_payload(klass, verified_bump, bot):
    """decide()'s payload for a verified bump PR: the fresh verdict the merge
    reads for it is of kind `bump`, so a fix-class decision on it is blocked by
    the verdict's kind alone (spec 147)."""
    return {"class": klass, "bot_login": bot, "paused": False, "switch_on": True,
            "fresh": fresh_verdict_result("pass", "bump", head=verified_bump.get("headRefOid"))}


def bump_merge_path_problems(merge_code, module_source, decide, merge_classes, verified_bump, bot):
    """Every way a board-loop merge path for a Spec Kit bump PR has shown up
    (or could): the merge job's run code scanning for a bump candidate,
    board_merge.py carrying a bump decision, pick or subcommand, a merge
    class beside `fix`, or decide() letting a verified bump PR merge, under
    the bump class or passed off as a fix."""
    problems = []
    for pattern, what in BUMP_MERGE_JOB_PATTERNS:
        if re.search(pattern, merge_code):
            problems.append("the merge job {0}".format(what))
    for pattern, what in BUMP_MERGE_MODULE_PATTERNS:
        if re.search(pattern, module_source):
            problems.append("board_merge.py {0}".format(what))
    if tuple(merge_classes or ()) != ("fix",):
        problems.append("board_merge.MERGE_CLASSES is {0!r}, expected exactly ('fix',)".format(merge_classes))
    for klass in ("bump", "fix"):
        payload = _verified_bump_payload(klass, verified_bump, bot)
        try:
            decision = decide(payload)
        except ValueError:
            continue
        if decision.get("may_merge"):
            problems.append("decide() lets a verified Spec Kit bump PR merge as class {0!r}".format(klass))
    return problems


def check_no_bump_merge_path():
    bot = "wing-commander[bot]"
    # A hex head: the converged review verdict names it (_REVIEW_CONVERGED_RE).
    verified = _bump_snapshot(11, "2026-10-11T00:00:00Z", "abc1234", [_verified("abc1234", 70)])
    if not all(bump_evidence(verified, bot).values()):
        fail("no-bump-merge self-test: the verified bump PR fixture is not fully verified: {0}".format(
            bump_evidence(verified, bot)))
    # The "passed off as a fix" probe is only a probe when the verdict's kind
    # is the one fix condition that blocks the verified bump PR.
    as_fix = board_merge.decide(_verified_bump_payload("fix", verified, bot))
    blocking = sorted(name for name, held in as_fix["conditions"].items() if not held)
    if blocking != ["merge_verdict"]:
        fail("no-bump-merge self-test: a verified bump PR passed off as a fix is blocked by {0}, not by "
             "merge_verdict alone, so the probe cannot see the verdict's kind accept it".format(blocking))
    else:
        ok("a verified bump PR passed off as a fix is blocked by the verdict's kind alone")
    merge_code = _run_blocks_text(job_block(board_loop_text().splitlines(), "merge") or [])
    with open(os.path.join(SCRIPTS_DIR, "board_merge.py"), encoding="utf-8") as fh:
        module_source = fh.read()
    merge_classes = getattr(board_merge, "MERGE_CLASSES", None)
    problems = bump_merge_path_problems(merge_code, module_source, board_merge.decide, merge_classes,
                                        verified, bot)
    for problem in problems:
        fail("a Spec Kit bump PR is merged only by the owner (owner decision, 2026-12-03), but {0}".format(problem))
    if not problems:
        ok("the board loop has no merge path for a Spec Kit bump PR")
    # Mutations: each brings back one piece of the removed path.
    scan = ('gh pr list -R "$GITHUB_REPOSITORY" --state open --json number,author,headRefName > o.json\n'
            'picked="$(python3 -I "$scripts/board_merge.py" pick-bump --bot-login "$BOT_LOGIN" < s.json)"\n'
            'class=bump\n')

    def lets_bump_merge(payload):
        return {"may_merge": True, "class": payload["class"]}
    mutations = (
        ("a candidate scan in the merge job", (merge_code + "\n" + scan, module_source, board_merge.decide,
                                                merge_classes)),
        ("a bump decision in board_merge.py", (merge_code, module_source + "\ndef evaluate_bump(snapshot, records):\n"
                                               "    pass\n", board_merge.decide, merge_classes)),
        ("a bump subcommand", (merge_code, module_source + '\nsub.add_parser("pick-bump")\n', board_merge.decide,
                               merge_classes)),
        ("a second merge class", (merge_code, module_source, board_merge.decide, ("fix", "bump"))),
        ("a decide() that merges a verified bump", (merge_code, module_source, lets_bump_merge, merge_classes)),
    )
    for label, args in mutations:
        if not bump_merge_path_problems(*args, verified_bump=verified, bot=bot):
            fail("no-bump-merge self-test: {0} is not caught".format(label))
        else:
            ok("no-bump-merge self-test: {0} is caught".format(label))
    # CLASS_KINDS widened so the fix class accepts a bump verdict: the merge
    # job's fix path would then squash-merge a verified bump PR.
    saved = board_merge.CLASS_KINDS
    board_merge.CLASS_KINDS = {"fix": "bump"}
    try:
        widened = bump_merge_path_problems(merge_code, module_source, board_merge.decide, merge_classes,
                                           verified_bump=verified, bot=bot)
    finally:
        board_merge.CLASS_KINDS = saved
    if not widened:
        fail("no-bump-merge self-test: a CLASS_KINDS that lets the fix class accept a bump verdict is not caught")
    else:
        ok("no-bump-merge self-test: a CLASS_KINDS that lets the fix class accept a bump verdict is caught")
    evidence = ("def bump_records(comments, bot_login):\n    pass\n"
                "def _rendered_bump_verification(record):\n    pass\n")
    if bump_merge_path_problems("", evidence, board_merge.decide, ("fix",), verified, bot):
        fail("no-bump-merge self-test: the evidence readers bump_records and _rendered_bump_verification are "
             "flagged")


def _board_marker(payload):
    return "<!-- wing-commander-board-item: {0} -->".format(marker_json(payload))


def check_marker_round_and_verdict():
    """#889 (found by the code review of #1059). A merged/handed-over
    marker carries the round of the newest well-formed marker, so an
    unparsable newest marker does not hand a re-admitted item its review
    round budget back; and a review verdict counts as converged only as
    the whole comment the review job posts, never the sentence quoted in
    another loop comment."""
    bot = "wing-commander[bot]"
    comments = [
        _bot_comment("Review round 3: pushed a follow-up.\n\n" + _board_marker(
            {"step": "review", "round": 3, "pr": 42, "branch": "fix/12-thing", "base_sha": None}),
            40, "2026-10-01T00:00:00Z"),
        _bot_comment("Status.\n\n<!-- wing-commander-board-item: {not json} -->", 41, "2026-10-02T00:00:00Z"),
    ]
    script = os.path.join(SCRIPTS_DIR, "board_item_marker.py")
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "comments.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(comments, fh)
        env = {key: value for key, value in os.environ.items()
               if key not in ("GITHUB_RUN_ID", "BOARD_LINE_ID")}
        proc = subprocess.run([sys.executable, "-I", script, "--step", "handed-over", "--pr", "42",
                               "--branch", "fix/12-thing", "--carry-round-from", path, "--bot-login", bot],
                              capture_output=True, text=True, env=env)
    match = re.search(r'"round": (\d+)', proc.stdout)
    if proc.returncode != 0 or not match or match.group(1) != "3":
        fail("--carry-round-from past an unparsable newest marker gave round {0!r} (rc={1}), expected 3".format(
            match.group(1) if match else proc.stdout, proc.returncode))
    else:
        ok("--carry-round-from carries the newest well-formed marker's round past an unparsable one")

    head = "a" * 40
    # The converged comment exactly as the review job renders it: board-loop.yml's
    # own printf format around write_marker()'s own output, with and without the
    # `**Run:**` line, so a wording change on either side fails here rather than
    # silently in every later merge and resume (review of #1321).
    found = None
    if os.path.isfile(BOARD_LOOP):
        found = re.search(r"printf '(Review round %s converged -- [^']*)'", board_loop_text())
    if found is None:
        fail("{0} has no `printf 'Review round %s converged -- ...'` comment to check the verdict reader "
             "against".format(BOARD_LOOP))
        return
    fmt = found.group(1).replace("\\n", "\n").replace("%s", "{}")
    run_keys = ("GITHUB_SERVER_URL", "GITHUB_REPOSITORY", "GITHUB_RUN_ID")
    saved = {key: os.environ.get(key) for key in run_keys + ("BOARD_LINE_ID",)}
    rendered = []
    try:
        os.environ.pop("BOARD_LINE_ID", None)
        for run_env in ({}, dict(zip(run_keys, ("https://github.com", "o/r", "1")))):
            for key in run_keys:
                os.environ.pop(key, None)
            os.environ.update(run_env)
            rendered.append(fmt.format(2, 42, head, write_marker("readiness", 2, 42, "fix/12-thing", None,
                                                                   nr_count=0)))
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
    sentence = rendered[0].split("\n\n", 1)[0]
    marker = _board_marker({"step": "readiness", "round": 2, "pr": 42})
    quoted = _bot_comment("Triage notes:\n\n> {0}\n\n{1}".format(sentence, marker), 43)
    trailing = _bot_comment("{0}\n\nA later note.\n\n{1}".format(sentence, marker), 44)
    if any(last_converged_review_head(42, [_bot_comment(body, 42)], bot) != head for body in rendered):
        fail("the converged verdict the review job posts (board-loop.yml's printf around write_marker()) "
             "is no longer read as converged")
    elif last_converged_review_head(42, [quoted], bot) is not None:
        fail("a converged verdict quoted inside another loop comment is read as converged")
    elif last_converged_review_head(42, [trailing], bot) is not None:
        fail("a converged verdict followed by other text is read as converged")
    else:
        ok("a review verdict counts as converged only as the review job's whole comment")


def stop_recheck_before_retry_problems(merge_job):
    """FR-007: the merge step's retry (after its 20s sleep) re-reads maintainer
    stop requests through board_stop_check.py before the retry's own snapshot
    and `gh pr merge` call, not only before the first attempt."""
    code = _run_blocks_text(merge_job)
    slept = code.split("sleep 20", 1)
    if len(slept) != 2:
        return ["expected exactly one `sleep 20` before the merge retry"]
    after = slept[1]
    stop = after.find("board_stop_check.py")
    snap = SNAPSHOT_CALL_RE.search(after)
    if stop < 0 or snap is None or stop > snap.start():
        return ["the merge retry does not re-check for a stop request (board_stop_check.py) between its "
                "`sleep 20` and the retry's snapshot"]
    return []


def check_retry_stop_recheck():
    merge_job = job_block(board_loop_text().splitlines(), "merge") or []
    problems = stop_recheck_before_retry_problems(merge_job)
    for problem in problems:
        fail(problem)
    if not problems:
        ok("the merge retry re-checks for a stop request before it merges again")
    # Self-test: the check must fire when the re-check is missing.
    mutated = [line.replace("board_stop_check.py", "board_stop_gone.py") for line in merge_job]
    if not stop_recheck_before_retry_problems(mutated):
        fail("the retry stop re-check check passes with the re-check removed")


def main():
    if not os.path.isdir(FIXTURES_DIR):
        fail("fixtures directory {0} does not exist".format(FIXTURES_DIR))
    else:
        check_decision_fixtures()
        check_bump_evidence_fixtures()
        check_refusal_fixtures()
    check_transient_refusals()
    check_outcome_dedup()
    check_round2_findings()
    check_quoted_verification_record()
    check_marker_round_and_verdict()
    check_run_blocks_text_self_test()
    check_structural_self_test()
    check_gh_blocked_reasons()
    check_readiness_stale_claims_self_test()
    check_unscoped_merge_claims_self_test()
    check_unscoped_merge_claims()
    check_handover_claims_self_test()
    check_handover_claims()
    check_step_script_merge_self_test()
    check_board_loop()
    check_readiness_head_binding()
    check_review_head_binding()
    check_pass2_findings()
    check_retry_stop_recheck()
    check_no_bump_merge_path()
    check_889_findings()
    check_merged_proof_disposition()
    check_merge_contract_marker_fields()
    check_auto_update()
    print("verify-board-merge: {0} failure(s).".format(failures))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())

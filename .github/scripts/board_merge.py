#!/usr/bin/env python3
"""Board loop self-merge decision (specs/115-board-loop-self-merge,
contracts/board-merge.md, data-model.md "MergeDecision").

WHY THIS EXISTS
---------------
board-loop.yml's `merge` job may squash-merge one class of PR when
`vars.WING_COMMANDER_BOARD_AUTO_MERGE` is on: the fix PR the loop opened for a
board item (MERGE_CLASSES). Whether it may is decided HERE, in deterministic
code (Principle IX), solely from the fresh merge-evidence verdict for the PR's
exact head (wc_merge_evidence.fresh_verdict(), spec 147 FR-001) -- never in
workflow shell and never by an agent. The verdict is the one home of every
merge condition; this module keeps only the two switches, the class-to-kind
map, the refusal classifier and the snapshot helpers the verdict itself reads
(`fetch_snapshot()`: every list a condition reads is fetched whole over REST,
with the counts that prove it whole).

A Spec Kit version-bump PR the auto-update stage opens is merged only by the
owner, never by this loop, whatever the switch says (owner decision,
2026-12-03, on the Roadmap issue): a person looks at every bump merge.
`decide()` refuses any class but `fix`, and verify-board-merge.py fails if a
bump merge path comes back. The bump evidence helpers below
(`attributed_to_auto_update`, `bump_records`, `latest_record_at_head`,
`verification_run_confirms` and the snapshot's `verificationRun`) stay for the
merge evidence audit, which reports a bump PR's verification beside the
owner's merge.

`decide()` is a pure function of the payload and the verdict result passed in
it, fixturable without a live `gh` call; the CLI reads the verdict fresh.
"""
import argparse
import json
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import wc_json_lines  # noqa: E402
from board_item_marker import (BUMP_VERIFICATION_MARKER, is_loop_marker_author,  # noqa: E402
                               app_slug as _slug,
                               loop_branch_pattern, marker_regexes, read_marker_payload,
                               render_bump_verification, render_marker)
from board_prove import actions_only  # noqa: E402
from wc_constitution import CONSTITUTION_PATH  # noqa: E402
from wc_decided_alert_register import (file_entry, touches,  # noqa: E402
                                       whole_file_list)

# Spec 147 FR-001: the merge decides solely from the fresh merge-evidence
# verdict for the exact head (wc_merge_evidence.fresh_verdict(), the one home
# of every merge condition). Only the two switches stay here: the board
# loop's auto-merge variable and its kill switch. `merge_verdict` is the
# verdict's own result, named by its first unmet condition when it fails.
CONDITIONS = ("switch_on", "kill_switch_clear", "merge_verdict")
# The classes decide() may let merge. A Spec Kit bump PR is not one of them
# (owner decision, 2026-12-03): the owner merges it.
MERGE_CLASSES = ("fix",)
# The verdict kind each class merges (wc_merge_evidence.KINDS).
CLASS_KINDS = {"fix": "board-fix"}
REFUSAL_CLASSES = ("workflow-scope", "transient", "conflict", "protection", "other")
# A `transient` failure (the head or base moved under --match-head-commit, a
# 5xx, mergeability still being computed) is not a refusal of this PR: the
# merge job re-derives the decision from a fresh snapshot and tries once more,
# and a second transient failure is announced without a handover, so the item
# is never released as refused for a failure that clears itself.
RETRYABLE_REFUSAL_CLASSES = ("transient",)
OUTCOMES = ("merged", "refused", "transient", "not-merged")

# The `gh pr view --json` fields every snapshot carries (fetch_snapshot(),
# the one fetch for the candidate scan, the fresh fetch and the retry). Its
# files, commits and comments are NOT among them: gh truncates those lists
# (100 files, the last 100 commits), so fetch_snapshot() reads each whole
# over REST, with the pull's own counts beside them (snapshot_complete).
SNAPSHOT_FIELDS = "number,createdAt,headRefOid,statusCheckRollup,author,headRefName,baseRefName,body"
# A `wc-bump-verification` record is built from public values, so anything
# holding the App token could post a byte-exact one. It counts only when the
# Actions API confirms the run it names (#889): a completed, successful
# scheduled or dispatched run of the auto-update wrapper, calling the stage's
# own workflow, that uploaded the artifact naming the verified head -- which
# only that run's own jobs can upload (auto-update-spec-kit.yml "Record the
# verified head on the run").
AUTO_UPDATE_WRAPPER_PATH = ".github/workflows/wing-commander-auto-update-spec-kit.yml"
AUTO_UPDATE_STAGE_PATH = ".github/workflows/auto-update-spec-kit.yml"
# issue_comment is deliberately not among them: the comment-reply path
# resumes prepare, verify and act in that run on a maintainer's choice
# between options the agent could not pick, so its record is not counted as
# the stage's own verification.
AUTO_UPDATE_RUN_EVENTS = ("schedule", "workflow_dispatch")
BUMP_VERIFICATION_ARTIFACT_PREFIX = "wc-bump-verification-"
# Appended to every merge announcement on the PR: which head, which outcome,
# which reason. It is what keeps a repeated outcome from being re-announced
# every hourly run.
MERGE_OUTCOME_MARKER = "wc-board-merge-outcome"

# FR-005: every autonomous merge is a squash commit on main. `gh pr merge`
# merges into whatever base the PR targets now, so a PR retargeted at any
# other branch is not a fix-class PR, nor attributed to the auto-update stage.
BASE_BRANCH = "main"
BUMP_BRANCH_RE = re.compile(r"auto-update-spec-kit/v\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?")
# The body the auto-update act job writes (auto-update-spec-kit.yml "Open
# version-bump PR"): its hidden marker and the `Closes #N` that links the
# `auto-update:tracking` lifecycle issue. The merge evidence audit and the
# Board status report read them; no merge announcement is posted for a bump.
BUMP_BODY_MARKER = "<!-- wing-commander-auto-update-spec-kit: version-bump -->"
BUMP_ISSUE_RE = re.compile(r"^Closes #(\d+)\s*$", re.MULTILINE)
# The branch shape's one home is board_item_marker.loop_branch_pattern().
FIX_BRANCH_RE = re.compile(loop_branch_pattern())
# A spec, plan or lifecycle (final implementation) PR is never a candidate
# (FR-012); the fix-branch shape already excludes them, this names the reason.
NON_CANDIDATE_BRANCH_PREFIXES = ("spec/", "plan/", "lifecycle/")


def _is_bot(login, bot_login):
    return bool(bot_login) and _slug(login) == _slug(bot_login)


def _bot_pr_author(pr, bot_login):
    """A `gh pr view`/`gh pr list` author is the App only when GitHub says it
    is a bot account: a user whose login equals the App slug is not."""
    author = (pr or {}).get("author") or {}
    return author.get("is_bot") is True and _is_bot(author.get("login"), bot_login)


def _is_app_user(user, bot_login):
    """A REST `user`/commit `author` object is the App: the one predicate
    (board_item_marker.is_loop_marker_author), type Bot and the exact login."""
    return is_loop_marker_author({"user": user or {}}, bot_login)


def snapshot_complete(snapshot):
    """#889: every list a condition reads is whole. fetch_snapshot() records
    the pull's own `changed_files`, `commits` and `comments` counts and its
    head; a list shorter than its count (REST stops at 3000 files and 250
    commits), a missing count, or lists read at another head is not a
    snapshot any condition may be decided from. A comment posted after the
    count was read only lengthens its list. The files list's own rule is
    wc_decided_alert_register.whole_file_list(), the lifecycle review gate's
    too."""
    counts = snapshot.get("counts")
    head = snapshot.get("headRefOid")
    if whole_file_list(snapshot) is None:
        return False
    lists = {name: snapshot.get(name) for name in ("commits", "comments")}
    if not all(isinstance(value, list) for value in lists.values()):
        return False
    if not all(isinstance(counts.get(name), int) for name in lists):
        return False
    if len(lists["commits"]) != counts["commits"]:
        return False
    if len(lists["comments"]) < counts["comments"]:
        return False
    return any((c or {}).get("sha") == head for c in lists["commits"])


def _targets_main(snapshot):
    return snapshot.get("baseRefName") == BASE_BRANCH


def _touches_constitution(snapshot):
    """FR-012: a rename away from the constitution amends it too, so a
    file's `previousPath` (REST `previous_filename`) counts like its path."""
    return touches(snapshot.get("files"), CONSTITUTION_PATH)


def eligible_fix_class(snapshot, bot_login):
    """FR-001/FR-012: a fix PR is one the loop opened -- its App is the PR's
    author (a branch name anyone can push or fork under is not enough) -- on
    the loop's own `fix/<issue>-<slug>` branch; never a spec, plan or
    lifecycle PR, never one touching the constitution, and only into main."""
    if not _targets_main(snapshot):
        return False
    if not _bot_pr_author(snapshot, bot_login):
        return False
    branch = snapshot.get("headRefName") or ""
    if branch.startswith(NON_CANDIDATE_BRANCH_PREFIXES):
        return False
    if FIX_BRANCH_RE.fullmatch(branch) is None:
        return False
    return not _touches_constitution(snapshot)


def _bot_commit(commit, bot_login):
    """#889: a commit is the App's only when GitHub resolved its author to the
    App's own account (REST `author`: type Bot, the App's login); one GitHub
    resolved to no account is never the bot's. This is attribution, not
    proof: GitHub resolves the author from the commit's git email, which
    anyone with push access can set to the App's noreply address. What
    proves the head is the stage's own is verification_run_confirms(): a
    commit pushed on top moves the head off the one the run's artifact
    names."""
    return _is_app_user((commit or {}).get("author"), bot_login)


def _attributed_to_auto_update(snapshot, bot_login):
    """Research D4: bot author, the stage's branch shape, the tracking marker
    in the body, every commit bot-authored, no constitution change, and
    only into main (FR-005). The merge evidence audit's `bump` kind; no
    merge reads it."""
    if not _targets_main(snapshot):
        return False
    if not _bot_pr_author(snapshot, bot_login):
        return False
    if BUMP_BRANCH_RE.fullmatch(snapshot.get("headRefName") or "") is None:
        return False
    body = snapshot.get("body") or ""
    if BUMP_BODY_MARKER not in body or BUMP_ISSUE_RE.search(body) is None:
        return False
    commits = snapshot.get("commits") or []
    if not commits:
        return False
    if not all(_bot_commit(commit, bot_login) for commit in commits):
        return False
    return not _touches_constitution(snapshot)


def _comment_order(comment):
    """(created_at, comment id): created_at has one-second resolution, so two
    records posted in the same second are ordered by the numeric id GitHub
    assigns, never by list position."""
    comment = comment or {}
    cid = comment.get("id")
    return (comment.get("created_at") or "", cid if isinstance(cid, int) else 0)


def _bot_marker_records(comments, bot_login, name, whole_body=None):
    """(order, record) for each `name` marker in a comment the App posted.
    `comments` are REST issue comments (fetch_snapshot()): a comment counts
    only when its `user` is the App's account (type Bot), so a user whose
    login equals the App slug is ignored (a record is a trust surface: only
    the App's own counts). With `whole_body`, a record counts only when the
    comment is exactly `whole_body(record)` and nothing else."""
    marker_re, open_re = marker_regexes(name)
    found = []
    for comment in comments or []:
        if not is_loop_marker_author(comment or {}, bot_login):
            continue
        body = comment.get("body") or ""
        record = read_marker_payload(body, marker_re, open_re)
        if record is None:
            continue
        if whole_body is not None and body.replace("\r\n", "\n").strip() != whole_body(record):
            continue
        found.append((_comment_order(comment), record))
    found.sort(key=lambda pair: pair[0])
    return found


def _rendered_bump_verification(record):
    return render_bump_verification(record.get("head_sha"), record.get("tier"), record.get("result"),
                                    record.get("run_id"))


def bump_records(comments, bot_login):
    """The `wc-bump-verification` records in bot-authored PR comments, oldest
    first. A record counts only as the whole comment the auto-update stage
    posts, byte for byte what render_bump_verification() writes. Other App
    comments quote untrusted text (issue bodies, stderr), and a marker quoted
    inside one would otherwise read as a pass the stage never recorded."""
    return [record for _order, record in _bot_marker_records(comments, bot_login, BUMP_VERIFICATION_MARKER,
                                                             _rendered_bump_verification)]


def latest_record_at_head(records, head_sha):
    """The latest of the records bound to `head_sha`, or None. A record for
    any other head says nothing about this one, so a late record for an old
    head never voids a valid one for this head; among this head's own records
    the latest wins, so a failed re-run does void an earlier pass."""
    at_head = [record for record in records or [] if head_sha and record.get("head_sha") == head_sha]
    return at_head[-1] if at_head else None


def verification_run_confirms(record, run, head_sha):
    """#889 (the owner's choice: bind the record to its run): `run` is what
    fetch_snapshot() read from the Actions API for the record's `run_id`
    (None when it could not be read). It confirms the record only as a
    completed, successful scheduled or dispatched run of main's auto-update
    wrapper, calling this repository's stage workflow, that uploaded the
    artifact naming `head_sha`. Anything unconfirmed fails closed."""
    if not isinstance(record, dict) or not isinstance(run, dict) or not head_sha:
        return False
    if not str(record.get("run_id") or "").isdigit() or str(run.get("id")) != str(record.get("run_id")):
        return False
    if run.get("path") != AUTO_UPDATE_WRAPPER_PATH or run.get("event") not in AUTO_UPDATE_RUN_EVENTS:
        return False
    # A dispatch runs whatever wrapper and stage the dispatched branch
    # carries, so only main's count; and the stage it called is this
    # repository's own, not any workflow whose path merely ends the same.
    if run.get("head_branch") != BASE_BRANCH or not run.get("repository"):
        return False
    if run.get("status") != "completed" or run.get("conclusion") != "success":
        return False
    # The stage call itself must also resolve to main (#889, found by the
    # code review of #1084): the Actions API's `ref` on the
    # referenced_workflows entry is the ref the call resolved to
    # (refs/heads/<branch> for a dispatch on that branch), so a run whose
    # head_branch reads main but whose stage came from elsewhere is not
    # counted. An entry without `ref` fails closed.
    stage = "{0}/{1}".format(run["repository"], AUTO_UPDATE_STAGE_PATH)
    if not any(isinstance(w, dict) and str(w.get("path") or "").split("@", 1)[0] == stage
               and w.get("ref") == "refs/heads/" + BASE_BRANCH
               for w in run.get("referenced_workflows") or []):
        return False
    return BUMP_VERIFICATION_ARTIFACT_PREFIX + head_sha in (run.get("artifacts") or [])


def verification_passed_at_head(records, head_sha, run=None):
    """The latest record bound to `head_sha` passed, and the Actions API
    confirms the run it names (verification_run_confirms)."""
    record = latest_record_at_head(records, head_sha)
    return (record is not None and record.get("result") == "passed"
            and verification_run_confirms(record, run, head_sha))


# Checked in this order: a missing scope is never mistaken for a transient
# failure, and a transient one is checked before `not mergeable`, which
# GitHub also says while mergeability is still being computed. gh refuses a
# known conflict itself ("Pull request #N is not mergeable: <reason>"), so
# the API's bare "Pull Request is not mergeable" reaches stderr only when gh
# saw no blocked state, i.e. mergeability was still unknown: it is
# transient, and the retry's gh pre-check names a real conflict by its
# reason. Protection is checked before conflict: gh's own pre-merge refusal
# reads "is not mergeable: <reason>" for a policy block and an out-of-date
# head too, so the reason, not the prefix, names the class.
# A rate limit (primary or secondary, 403 or 429), a rejected or expired
# token (401: the next run mints a fresh App token), and a DNS or network
# failure before GitHub answered are all transient too: none is GitHub
# refusing this PR, so none may write the permanent handed-over record
# (#889, found by the code review of #1059). A 403 that is not a rate limit
# ("Resource not accessible by integration") is a missing permission and
# stays `other`.
_REFUSAL_PATTERNS = (
    ("workflow-scope", re.compile(r"workflows?`?\s+(permission|scope)|without\s+`?workflows?`?|"
                                  r"workflow\s+scope", re.IGNORECASE)),
    ("transient", re.compile(r"(head|base) branch was modified|try the merge again|"
                             r"HTTP 5\d\d|bad gateway|service unavailable|gateway time-?out|"
                             r"timed out|connection reset|mergeab\w+ (state )?(is )?(still )?"
                             r"(unknown|being computed)|pull request is not mergeable|"
                             r"merge already in progress|"
                             r"rate limit|HTTP 429|too many requests|abuse detection|"
                             r"HTTP 401|bad credentials|requires authentication|"
                             r"no such host|could not resolve host|name resolution|"
                             r"connection refused|network is unreachable|i/o timeout|"
                             r"TLS handshake timeout|unexpected EOF|error connecting to", re.IGNORECASE)),
    ("protection", re.compile(r"protected branch|required status|required review|review is required|"
                              r"approving review|branch protection|base branch policy|"
                              r"repository rule|not up to date with the base", re.IGNORECASE)),
    ("conflict", re.compile(r"not mergeable|merge conflict|conflicts? with|cannot be cleanly created",
                            re.IGNORECASE)),
)


def classify_refusal(stderr):
    """The refusal class of `gh pr merge`'s stderr; `other` when none match."""
    for name, pattern in _REFUSAL_PATTERNS:
        if pattern.search(stderr or ""):
            return name
    return "other"


GATE_WEAKENING_HOLD = "gate_weakening_hold"


def _gate_weakening_hold(decision, weakens_gate):
    """specs/140 FR-013: a `red-main` item's fix PR that weakens the failing
    gate (board_gate_weakening.weakens()["weakens"], passed in as
    `weakens_gate`) is never merged by the loop, though every other condition
    holds: the decision turns into a not-merged one carrying `stall_hold`, which
    the caller turns into the existing `board:stalled` hold. Only a decision
    that would otherwise merge is changed, so an earlier unmet condition keeps
    its own reason."""
    if not weakens_gate or not decision.get("may_merge"):
        return decision
    held = dict(decision)
    held["may_merge"] = False
    held["unmet_reason"] = GATE_WEAKENING_HOLD
    held["conditions"] = dict(decision["conditions"], gate_not_weakened=False)
    held["stall_hold"] = True
    return held


def decide(payload):
    """payload: {"class": "fix", "switch_on", "paused", "fresh"}.
    `fresh` is wc_merge_evidence.fresh_verdict()'s result for this PR, read
    just now (the CLI reads it given --repo and --pr). The merge decides
    solely from that verdict for the exact head, the two switches excepted
    (spec 147 FR-001, FR-006). A read that gave no verdict, or a verdict of
    another kind than the class merges, never merges. Any class but the
    ones MERGE_CLASSES names raises ValueError: a Spec Kit bump PR is merged
    only by the owner (owner decision, 2026-12-03). The decision names the
    verdict's outcome and read time beside its head."""
    klass = payload["class"]
    if klass not in MERGE_CLASSES:
        raise ValueError("class {0!r} is not in MERGE_CLASSES ({1})".format(klass, ", ".join(MERGE_CLASSES)))
    fresh = payload.get("fresh") or {"outcome": "no-verdict", "verdict": None, "reason": "no verdict was read"}
    verdict = fresh.get("verdict") or {}
    outcome = fresh.get("outcome")
    conditions = {"switch_on": bool(payload["switch_on"]), "kill_switch_clear": not payload["paused"],
                  "merge_verdict": outcome == "pass" and verdict.get("kind") == CLASS_KINDS.get(klass)}
    unmet = next((name for name in CONDITIONS if not conditions[name]), None)
    if unmet == "merge_verdict":
        if outcome == "unmet":
            unmet = fresh.get("reason") or "merge_verdict"
        elif outcome == "pass":
            unmet = "wrong_kind"
        else:
            unmet = "no_verdict"
    decision = {"head_sha": verdict.get("head"), "class": klass, "may_merge": unmet is None,
                "unmet_reason": unmet, "conditions": conditions, "verdict_outcome": outcome,
                "verdict_read_at": fresh.get("read_at"), "verdict_reason": fresh.get("reason") or ""}
    return _gate_weakening_hold(decision, payload.get("weakens_gate"))


def merged_by_us(pr, bot_login, head_sha):
    """`pr` is `gh pr view --json mergedBy,headRefOid` of a MERGED PR: this
    App merged it, at `head_sha`. Anyone else's merge, or one at another
    head, is not this run's merge to announce. The merger must be a bot
    account (gh's `is_bot`, as _bot_pr_author reads the PR author): a user
    whose login equals the App slug is not the App."""
    pr = pr or {}
    merged_by = pr.get("mergedBy") or {}
    return (bool(head_sha) and pr.get("headRefOid") == head_sha
            and merged_by.get("is_bot") is True and _is_bot(merged_by.get("login"), bot_login))


def _not_merged_reason(decision):
    """The unmet condition; a decision that allowed the merge but whose PR
    was merged by someone else, or at another head, has none, so it is named."""
    return decision.get("unmet_reason") or "merged_elsewhere"


def outcome_record(decision, outcome, refusal_class=None):
    """The MERGE_OUTCOME_MARKER payload for one announcement."""
    reason = refusal_class if outcome in ("refused", "transient") else (
        _not_merged_reason(decision) if outcome == "not-merged" else None)
    return {"head_sha": decision.get("head_sha"), "class": decision.get("class"),
            "outcome": outcome, "reason": reason}


def _outcome_records(snapshot, bot_login):
    return [record for _order, record in
            _bot_marker_records((snapshot or {}).get("comments"), bot_login, MERGE_OUTCOME_MARKER)]


def already_announced(snapshot, bot_login, record):
    """The App already posted this exact outcome (head, outcome, reason) on
    the PR, so posting it again would only repeat it every hourly run."""
    return any(previous == record for previous in _outcome_records(snapshot, bot_login))


def _defang(text):
    """Quoted text (GitHub's stderr, a path) can never carry a marker into
    the App's own comment, where a reader would trust it."""
    return (text or "").replace("<!--", "<\u200b!--")


def _unfence(text):
    """Quoted stderr goes inside a ``` fence, so a ``` of its own must not
    close it."""
    return (text or "").replace("```", "``\u200b`")


def prove_disposition(snapshot):
    """What follows a merge, in the words of the announcement. The classifier
    is board_prove.actions_only() -- the one prove-gate/prove use -- never a
    second rule here (research D8)."""
    # #889: a rename away from a path changes that path too, so a file's
    # `previousPath` counts like its path (as _touches_constitution() does).
    paths = [p for f in snapshot.get("files") or []
             for p in ((f or {}).get("path"), (f or {}).get("previousPath")) if p]
    only, reason = actions_only(paths)
    if only:
        return "a proof re-drive follows the merge ({0})".format(reason)
    return "no proof re-drive is needed ({0})".format(reason)


def render_announcement(decision, outcome, snapshot=None, merge_sha=None, refusal_class=None, stderr=None,
                        attempts=2):
    """The PR/issue comment for a MergeOutcome (contracts/board-merge.md
    "Announcement"): merged, refused, transient or not-merged, ending with
    its MERGE_OUTCOME_MARKER."""
    head = decision.get("head_sha")
    klass = decision.get("class")
    results = ", ".join("{0}={1}".format(name, "pass" if ok else "FAIL")
                        for name, ok in (decision.get("conditions") or {}).items())
    quoted = _unfence((stderr or "").strip())
    if outcome == "merged":
        text = ("Merged ({0} class) at head_sha {1}; squash commit {2}.\n\nConditions: {3}.\n\n"
                "Proof: {4}.".format(klass, head, merge_sha or "(not yet reported by GitHub)", results,
                                     prove_disposition(snapshot or {})))
    elif outcome == "refused":
        text = ("GitHub refused the merge of head_sha {0} ({1} class), refusal_class {2}:\n\n```\n{3}\n```\n\n"
                "Nothing reached main by another route; handed to a maintainer.".format(
                    head, klass, refusal_class, quoted))
    elif outcome == "transient":
        # fixed-message: merge-transient-fix (board-fixed-messages.json)
        after = "the readiness report's hand-off stands, so a maintainer may merge it"
        # #889: the merge step stops after ONE attempt when the retry's
        # re-read or re-derivation fails; it then says so instead of "twice".
        tries = "twice" if attempts != 1 else "once (the retry could not be re-derived)"
        text = ("The merge of head_sha {0} ({1} class) failed transiently {5}, refusal_class {2}:\n\n"
                "```\n{3}\n```\n\nNothing reached main. Not handed over as refused: {4}.".format(
                    head, klass, refusal_class, quoted, after, tries))
    elif _not_merged_reason(decision) == "merged_elsewhere":
        text = ("Merged elsewhere (`merged_elsewhere`): this PR ({0} class) was merged, but not by the board "
                "loop at head_sha {1}, so this run announces no merge of its own.\n\nConditions: {2}.".format(
                    klass, head, results))
    else:
        text = ("Not merged ({0} class) at head_sha {1}: unmet condition `{2}`.\n\nConditions: {3}.".format(
            klass, head, _not_merged_reason(decision), results))
    marker = render_marker(MERGE_OUTCOME_MARKER, outcome_record(decision, outcome, refusal_class))
    return "{0}\n\n{1}".format(_defang(text), marker)


# Public names for the read-only merge evidence audit (spec 125, FR-008): it
# calls these, never copies them. Aliases only; no behaviour change. No merge
# decision here reads the audit (FR-019).
attributed_to_auto_update = _attributed_to_auto_update
bot_pr_author = _bot_pr_author
bot_marker_records = _bot_marker_records


def _gh(args, token=None):
    env = dict(os.environ)
    if token:
        env["GH_TOKEN"] = token
    return subprocess.run(["gh"] + list(args), capture_output=True, text=True, encoding="utf-8",
                          check=True, env=env).stdout


def _gh_items(path, token=None, items=".[]"):
    """Every item of a paginated REST list (`items` picks it out of each
    page), read as one compact JSON object a line."""
    out = _gh(["api", path, "--paginate", "--jq", items + " | tojson"], token)
    return wc_json_lines.parse(out)


def _fetch_verification_run(repo, record, token):
    """The Actions API's facts for the run a record names, or None when it
    cannot be read (verification_run_confirms() then fails closed)."""
    run_id = str((record or {}).get("run_id") or "")
    if not run_id.isdigit():
        return None
    try:
        run = json.loads(_gh(["api", "repos/{0}/actions/runs/{1}".format(repo, run_id)], token))
        artifacts = _gh_items("repos/{0}/actions/runs/{1}/artifacts?per_page=100".format(repo, run_id), token,
                              ".artifacts[]")
    except (subprocess.CalledProcessError, ValueError) as exc:
        # Fails closed, but says why: a 403 here is a missing actions: read
        # or an unset WC_ACTIONS_TOKEN, not an unverified PR.
        print("::warning::board_merge.py snapshot: could not read verification run {0}: {1}".format(
            run_id, (getattr(exc, "stderr", None) or str(exc)).strip()), file=sys.stderr)
        return None
    return {"id": run.get("id"), "path": run.get("path"), "event": run.get("event"),
            "head_branch": run.get("head_branch"),
            "repository": (run.get("repository") or {}).get("full_name"),
            "status": run.get("status"), "conclusion": run.get("conclusion"),
            "referenced_workflows": [{"path": (w or {}).get("path"), "ref": (w or {}).get("ref")}
                                     for w in run.get("referenced_workflows") or []],
            "artifacts": [(a or {}).get("name") for a in artifacts]}


gh_items = _gh_items
fetch_verification_run = _fetch_verification_run
is_app_user = _is_app_user


def fetch_snapshot(repo, pr, bot_login, actions_token=None):
    """The snapshot every decision reads (#889): `gh pr view` for the head,
    the checks and the author, then the pull's counts, and its files,
    commits and issue comments, each whole over REST (snapshot_complete()
    compares them). For a PR on the auto-update branch, the run its latest
    record at the head names, read with `actions_token` (the merge evidence
    audit's bump evidence; the merge job never snapshots such a PR). Raises
    on any failed read but the run's, which only leaves `verificationRun`
    empty."""
    snapshot = json.loads(_gh(["pr", "view", str(pr), "-R", repo, "--json", SNAPSHOT_FIELDS]))
    pull = json.loads(_gh(["api", "repos/{0}/pulls/{1}".format(repo, pr)]))
    snapshot["counts"] = {"files": pull.get("changed_files"), "commits": pull.get("commits"),
                          "comments": pull.get("comments"), "head_sha": (pull.get("head") or {}).get("sha")}
    snapshot["files"] = [file_entry(f) for f in _gh_items("repos/{0}/pulls/{1}/files?per_page=100".format(repo, pr))]
    snapshot["commits"] = [{"sha": c.get("sha"),
                            "author": ({"login": c["author"].get("login"), "type": c["author"].get("type")}
                                       if c.get("author") else None)}
                           for c in _gh_items("repos/{0}/pulls/{1}/commits?per_page=100".format(repo, pr))]
    snapshot["comments"] = [{"id": c.get("id"), "created_at": c.get("created_at"), "body": c.get("body"),
                             "user": {"login": (c.get("user") or {}).get("login"),
                                      "type": (c.get("user") or {}).get("type")}}
                            for c in _gh_items("repos/{0}/issues/{1}/comments?per_page=100".format(repo, pr))]
    snapshot["verificationRun"] = None
    if BUMP_BRANCH_RE.fullmatch(snapshot.get("headRefName") or ""):
        record = latest_record_at_head(bump_records(snapshot["comments"], bot_login), snapshot.get("headRefOid"))
        if record is not None:
            snapshot["verificationRun"] = _fetch_verification_run(repo, record, actions_token)
    return snapshot


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    decide_cmd = sub.add_parser("decide", help="inputs JSON + a fresh merge-evidence verdict -> "
                                               "MergeDecision JSON on stdout")
    decide_cmd.add_argument("--inputs", required=True, help="the payload: class, switch_on, paused, bot_login")
    decide_cmd.add_argument("--repo", required=True)
    decide_cmd.add_argument("--pr", required=True)
    decide_cmd.add_argument("--snapshot", default=None,
                            help="gh pr view JSON file; only its head names a decision that has no verdict")

    def _decide(a):
        with open(a.inputs, encoding="utf-8") as fh:
            payload = json.load(fh)
        import wc_merge_evidence  # the verdict's home imports this module, so it is read lazily
        # The readiness job's backstop measurement and the head it was taken
        # at; unset, a board-fix verdict has no backstop reading (no verdict).
        backstop = ({"holds": os.environ.get("BACKSTOP_HOLDS") == "true",
                     "head": os.environ.get("BACKSTOP_HEAD_SHA") or None}
                    if os.environ.get("BACKSTOP_HOLDS") else None)
        payload["fresh"] = wc_merge_evidence.fresh_verdict(
            a.repo, int(a.pr), payload.get("bot_login") or "", actions_token=os.environ.get("WC_ACTIONS_TOKEN") or None,
            backstop=backstop)
        try:
            decision = decide(payload)
        except ValueError as exc:
            print("board_merge.py decide: {0} -- nothing is merged".format(exc), file=sys.stderr)
            sys.exit(1)
        if decision["head_sha"] is None and a.snapshot:
            with open(a.snapshot, encoding="utf-8") as fh:
                decision["head_sha"] = json.load(fh).get("headRefOid")
        print(json.dumps(decision))
    decide_cmd.set_defaults(func=_decide)
    snapshot_cmd = sub.add_parser("snapshot", help="fetch one PR's whole snapshot -> JSON on stdout "
                                                   "(exit 1 when any part of it could not be read)")
    snapshot_cmd.add_argument("--repo", required=True)
    snapshot_cmd.add_argument("--pr", required=True)
    snapshot_cmd.add_argument("--bot-login", required=True)

    def _snapshot(a):
        try:
            snap = fetch_snapshot(a.repo, a.pr, a.bot_login, os.environ.get("WC_ACTIONS_TOKEN") or None)
        except (subprocess.CalledProcessError, ValueError) as exc:
            print("board_merge.py snapshot: could not read PR #{0}: {1}".format(
                a.pr, getattr(exc, "stderr", None) or exc), file=sys.stderr)
            sys.exit(1)
        print(json.dumps(snap))
    snapshot_cmd.set_defaults(func=_snapshot)
    refusal_cmd = sub.add_parser("classify-refusal", help="stderr on stdin -> refusal class")
    refusal_cmd.set_defaults(func=lambda _a: print(classify_refusal(sys.stdin.read())))
    retry_cmd = sub.add_parser("retryable", help="exit 0 when the refusal class is retried once")
    retry_cmd.add_argument("refusal_class")
    retry_cmd.set_defaults(func=lambda a: sys.exit(0 if a.refusal_class in RETRYABLE_REFUSAL_CLASSES else 1))
    announce_cmd = sub.add_parser("announce", help="render the comment for a merge outcome; "
                                                   "prints nothing when the PR already carries it")
    announce_cmd.add_argument("--decision", required=True, help="decision JSON file")
    announce_cmd.add_argument("--snapshot", required=True, help="gh pr view JSON file")
    announce_cmd.add_argument("--outcome", required=True, choices=OUTCOMES)
    announce_cmd.add_argument("--bot-login", required=True)
    announce_cmd.add_argument("--merge-sha", default=None)
    announce_cmd.add_argument("--refusal-class", default=None)
    announce_cmd.add_argument("--stderr-file", default=None)
    announce_cmd.add_argument("--attempts", type=int, default=2)

    def _announce(a):
        with open(a.decision, encoding="utf-8") as fh:
            decision = json.load(fh)
        with open(a.snapshot, encoding="utf-8") as fh:
            snapshot = json.load(fh)
        if already_announced(snapshot, a.bot_login, outcome_record(decision, a.outcome, a.refusal_class)):
            return
        err = None
        if a.stderr_file:
            with open(a.stderr_file, encoding="utf-8") as fh:
                err = fh.read()
        print(render_announcement(decision, a.outcome, snapshot, a.merge_sha, a.refusal_class, err, a.attempts))
    announce_cmd.set_defaults(func=_announce)
    merged_by_cmd = sub.add_parser("merged-by-us", help="gh pr view --json mergedBy,headRefOid on stdin -> "
                                                        "exit 0 when this App merged it at --head-sha")
    merged_by_cmd.add_argument("--bot-login", required=True)
    merged_by_cmd.add_argument("--head-sha", required=True)

    def _merged_by(a):
        try:
            pr = json.load(sys.stdin)
        except ValueError:
            sys.exit(1)
        sys.exit(0 if isinstance(pr, dict) and merged_by_us(pr, a.bot_login, a.head_sha) else 1)
    merged_by_cmd.set_defaults(func=_merged_by)
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()

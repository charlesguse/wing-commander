#!/usr/bin/env python3
"""The merge evidence audit (specs/125-merge-evidence-audit, contracts/
merge-evidence-report.md, data-model.md).

WHY THIS EXISTS
---------------
Nothing could answer "what was the evidence when this commit reached main?".
This module computes, in deterministic code and from a snapshot fetched fresh
for the exact head, one verdict per open pull request into main (hourly) and,
once a day, an audit of every merge of the last 30 days with the verdict as of
the moment it merged. It only records: it never merges, labels, comments,
pushes or writes a check or status (FR-017), and no merge job reads it
(FR-019).

It calls the existing condition code and copies none of it (FR-008):
board_merge (fix-PR and bump evidence, snapshot completeness, run
confirmation), board_readiness (the "every status counts" rule) and
lifecycle_merge_preconditions (the final-PR rule, which leaves the gate's own
status out, and the unresolved-human-review test). verify-merge-evidence.py
fails a copy.

The pure half (kinds, conditions, cut_snapshot, ledger, audit entries,
renderers) is driven by fixtures. The runtime half (collect, verdicts, audit)
is the only part that reads GitHub.
"""
import argparse
import datetime
import json
import os
import re
import subprocess
import sys
import threading
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import board_merge  # noqa: E402
import board_readiness  # noqa: E402
import wc_board_status  # noqa: E402
import wc_json_lines  # noqa: E402
import wc_read_all  # noqa: E402
import lifecycle_merge_preconditions as lmp  # noqa: E402
from wc_decided_alert_register import file_entry, touches_register, whole_file_list  # noqa: E402
import lifecycle_readiness  # noqa: E402
import wc_lifecycle_review_marker  # noqa: E402
import wc_shared_review  # noqa: E402
import wc_text_only_change  # noqa: E402
from board_item_marker import last_converged_review_head  # noqa: E402
from board_triage import any_run_url_pattern  # noqa: E402
from wc_session_record import DECISION_RECORD_PREFIXES  # noqa: E402

# The one home of both artifact names (T007); verify-merge-evidence.py checks
# them against the workflow's upload steps and wc_board_status.py reads the
# section one.
LEDGER_ARTIFACT = "merge-evidence-ledger"
SECTION_ARTIFACT = "merge-evidence-section"
WORKFLOW_FILE = "wing-commander-merge-evidence.yml"
LEDGER_FILE = "ledger.json"
SECTION_FILE = "merge-evidence-section.json"

# Spec 147: the one home of the status name, the poster's environment and the
# poster's kill switch. The ruleset file, the poster, the audit and the gates
# read these; no other file spells the status name.
STATUS_CONTEXT = "wing-commander/merge-evidence"
STATUS_ENVIRONMENT = "merge-evidence-status"
STATUS_KILL_SWITCH = "WING_COMMANDER_MERGE_VERDICT_STATUS_PAUSED"

KINDS = ("bump", "board-fix", "final", "spec", "maintainer")
RESULTS = ("met", "unmet", "not-read")
WINDOW_DAYS = 30
MERGED_KEEP_DAYS = 31
CLOSED_KEEP_DAYS = 7
RATE_LIMIT_FLOOR = 600
# Merges audited at once. One after another, 188 merges at ten reads each ran
# past the audit job's 15 minutes (2026-12-03 to 2026-12-20). Four stay under
# the 900 reads a minute where GitHub starts refusing.
AUDIT_WORKERS = 4
# Spec 119 (parked 2026-11-22) defines the hold label; nothing applies it yet.
HOLD_LABEL = "hold"
RULE_ALL = "all-statuses"
RULE_NO_GATE = "without-gate-status"
UNREAD_STATE = "whether the pull request is still open (its state could not be read)"
NO_ROUND_RECORD_REASON = "no round record is counted for spec PRs: the shared reviewer reviews fix PRs only"
# Reported beside the verdict, never one of its conditions: it does not
# change first_unmet or the result (the first slice's rule that CI counts
# only for a pull request that changed nothing under .github/).
CI_DEFINITION_CONDITION = "ci_definition_from_default_branch"
_ISO_UTC_RE = re.compile(r"\A\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z\Z")
_PASS_REPORT_RE = re.compile(r"(?i)\b(review|validat\w*|verif\w*) (pass|report|verdict)\b|\bclean pass\b")
# A pass report also names itself in its title: the heading, or the leading
# bold span, that opens the comment after any HTML markers says review, pass,
# validation or verification, or the title line links an Actions run (a
# validator's evidence). Recall first: a reported record is never counted.
# Found by the SC-003 replay (T029): "Independent review:", "confirming
# pass", "post-split pass N" and a pre-merge run report went unlisted.
_TITLE_RE = re.compile(r"\A(?:[ \t]*<!--.*?-->[ \t]*\r?\n|[ \t]*\r?\n)*[ \t]*"
                       r"(?:#{1,6}[ \t]+(?P<heading>[^\n]*)|\*\*(?P<bold>[^\n]*?)\*\*(?P<rest>[^\n]*))")
_TITLE_NAMES_RE = re.compile(r"(?i)\b(?:review\w*|pass(?:es|ed)?|validat\w*|verif\w*)\b")
_RUN_LINK_RE = re.compile(any_run_url_pattern())
# A final PR's lifecycle issue: finalize.yml's own closing line first, else a
# GitHub closing keyword. A mention ("refs #N", "for #N") never links one.
_LIFECYCLE_LINE_RE = re.compile(r"(?m)^Lifecycle issue: #(\d+)[ \t\r]*$")
# The keyword fallback reads board_backlog_lines.closing_keyword_refs(), the
# closing-keyword pattern's one home (Gate 191 fails a copy here).
_FIX_ISSUE_RE = re.compile(r"fix/(\d+)-")


class LedgerError(Exception):
    """A ledger that is present but cannot be read: the run fails loudly."""


# --------------------------------------------------------------------------
# Pure half
# --------------------------------------------------------------------------
def _final_branch_re(prefix):
    return re.compile(r"{0}(?:[^/]+/)?\d+-[a-z0-9-]+".format(re.escape(prefix)))


def assign_kind(snap, bot_login, final_prefix="spec/", spec_prefix="spec-draft/", base_branch=None):
    """FR-002: (kind, kind_facts), first match wins; never an agent."""
    branch = snap.get("headRefName") or ""
    facts = {"branch": branch, "author": (snap.get("author") or {}).get("login"),
             "base": snap.get("baseRefName")}
    # One base branch for every kind (#1173 round 5, finding 1): board_merge's
    # bump and fix-PR tests compare against its own BASE_BRANCH, so they see
    # the snapshot with the run's base mapped onto it, and anything else off it.
    base = base_branch or board_merge.BASE_BRANCH
    on_base = snap.get("baseRefName") == base
    view = dict(snap, baseRefName=board_merge.BASE_BRANCH if on_base else None)
    if board_merge.attributed_to_auto_update(view, bot_login):
        return "bump", dict(facts, test="auto-update branch, bot author, tracking marker")
    if board_merge.eligible_fix_class(view, bot_login):
        return "board-fix", dict(facts, test="fix/<issue>-<slug> branch, bot author")
    same_repo = snap.get("cross_repository") is False
    if same_repo and on_base:
        if _final_branch_re(final_prefix).fullmatch(branch):
            return "final", dict(facts, test="head branch {0}[<P>/]<NNN-slug>".format(final_prefix))
        if _final_branch_re(spec_prefix).fullmatch(branch):
            return "spec", dict(facts, test="head branch {0}[<P>/]<NNN-slug>".format(spec_prefix))
    return "maintainer", dict(facts, test="no other kind matched",
                              cross_repository=snap.get("cross_repository"))


def linked_issue(kind, snap, repo=None):
    """The issue whose comments carry the kind's evidence, or None. `repo`
    (default GITHUB_REPOSITORY) says which repository a `owner/repo#N` or
    issue-URL closing reference must name."""
    if kind == "board-fix":
        match = _FIX_ISSUE_RE.match(snap.get("headRefName") or "")
        return int(match.group(1)) if match else None
    if kind == "final":
        body = snap.get("body") or ""
        match = _LIFECYCLE_LINE_RE.search(body)
        if match:
            return int(match.group(1))
        from board_backlog_lines import closing_keyword_refs
        refs = closing_keyword_refs(body, repo or os.environ.get("GITHUB_REPOSITORY") or "")
        return refs[0][0] if refs else None
    return None


def _cond(name, result, reason=""):
    return {"name": name, "result": result, "reason": "" if result == "met" else reason}


def _first_failing_entry(rollup, state_of):
    for entry in rollup:
        state = state_of(entry)
        if state not in board_readiness.GREEN_STATES:
            return "{0} is {1}".format(entry.get("name") or entry.get("context") or "a check", state or "unknown")
    return None


# Every other check is green and only the gate suite (lint) has not reported:
# the lifecycle merge reports that as pending, since it clears on its own.
GATE_SUITE_MISSING_REASON = "the gate suite (lint) is not among the green checks"


def _checks_condition(rollup, rule):
    if rollup is None:
        return _cond("checks_green_with_gate_suite", "not-read", "the head's checks were not read")
    # The status this verdict produces never feeds the next verdict (FR-012,
    # research D7); the review gate's own status is left out for final PRs
    # only (RULE_NO_GATE below), and counts for every other kind.
    rollup = [e for e in rollup if e.get("context") != STATUS_CONTEXT]
    if rule == RULE_NO_GATE:
        green = lmp.checks_green_without_gate_status(rollup)
        gate = lmp.gate_suite_green_in_rollup(rollup)
        counted = [e for e in rollup if e.get("context") != lifecycle_readiness.OWN_STATUS_CONTEXT]
    else:
        green = board_readiness.checks_green(rollup)
        gate = board_readiness.gate_suite_green(rollup)
        counted = rollup
    if not counted:
        return _cond("checks_green_with_gate_suite", "unmet", "no checks on the head")
    if not green:
        why = (_first_failing_entry(board_readiness.latest_per_check(counted),
                                    board_readiness._entry_state) or "a check is not green")
        return _cond("checks_green_with_gate_suite", "unmet", why)
    if not gate:
        return _cond("checks_green_with_gate_suite", "unmet", GATE_SUITE_MISSING_REASON)
    return _cond("checks_green_with_gate_suite", "met")


def reported_kind(comment, bot_login):
    """FR-009/FR-015: a record under a maintainer's account is listed, never
    counted; a decision record is a session's or the owner's. None for a comment that is no record of evidence at all."""
    if board_merge.is_app_user(comment.get("user"), bot_login):
        return None
    body = (comment.get("body") or "").lstrip()
    if body.startswith(DECISION_RECORD_PREFIXES):
        return "decision-record"
    if _PASS_REPORT_RE.search(body) or _titled_pass_report(body):
        return "pass-report"
    return None


def _titled_pass_report(body):
    title = _TITLE_RE.match(body)
    if not title:
        return False
    named = title.group("heading") if title.group("heading") is not None else title.group("bold")
    line = "".join(title.group(g) or "" for g in ("heading", "bold", "rest"))
    return bool(_TITLE_NAMES_RE.search(named)) or bool(_RUN_LINK_RE.search(line))


def comment_url(comment, thread_url=None):
    """The comment's link: REST's html_url, else built from its id on its
    thread (board_merge.fetch_snapshot keeps only id, time, body and user;
    #1173 final review F2)."""
    url = comment.get("html_url") or comment.get("url")
    if not url and thread_url and comment.get("id") is not None:
        url = "{0}#issuecomment-{1}".format(thread_url, comment["id"])
    return url or ""


def reported_records(comments, bot_login, thread_url=None):
    out = []
    for comment in comments or []:
        kind = reported_kind(comment, bot_login)
        if kind:
            out.append({"url": comment_url(comment, thread_url), "id": comment.get("id"),
                        "author": (comment.get("user") or {}).get("login"), "kind": kind,
                        "created_at": comment.get("created_at")})
    return out


def pr_url(repo, number):
    return "{0}/{1}/pull/{2}".format(os.environ.get("GITHUB_SERVER_URL") or "https://github.com", repo, number)


def _bump_conditions(snap, bot_login):
    records = board_merge.bump_records(snap.get("comments"), bot_login)
    head = snap.get("headRefOid")
    record = board_merge.latest_record_at_head(records, head)
    if record is None:
        elsewhere = [r.get("head_sha") for r in records]
        why = ("the verification record names another commit ({0})".format(elsewhere[-1][:12])
               if elsewhere and elsewhere[-1] else "no pipeline verification record for this head")
        return [_cond("verification_confirmed", "unmet", why)]
    if record.get("result") != "passed":
        return [_cond("verification_confirmed", "unmet", "the verification at this head did not pass")]
    if not board_merge.verification_run_confirms(record, snap.get("verificationRun"), head):
        return [_cond("verification_confirmed", "unmet",
                      "the Actions API does not confirm the run the record names")]
    return [_cond("verification_confirmed", "met")]


def _board_fix_conditions(snap, bot_login):
    comments = snap.get("issue_comments")
    if comments is None:
        why = "the fix issue's comments were not read"
        return [_cond("review_verdict_at_head", "not-read", why), _cond("zero_open_findings", "not-read", why)]
    head = snap.get("headRefOid")
    seen = last_converged_review_head(snap.get("number"), comments, bot_login)
    if seen == head and head:
        # A converged verdict means the round cleared every in-scope finding.
        return [_cond("review_verdict_at_head", "met"), _cond("zero_open_findings", "met")]
    why = ("the newest converged review verdict names another commit ({0})".format(seen[:12]) if seen
           else "no converged review verdict from the pipeline's App")
    return [_cond("review_verdict_at_head", "unmet", why),
            _cond("zero_open_findings", "unmet", "no converged verdict at this head to show zero open findings")]


def _final_conditions(snap, bot_login):
    names = ("gate_round_at_head", "round_clean", "zero_open_in_scope",
             "no_unresolved_changes_requested", "no_hold_label")
    out = []
    comments = snap.get("issue_comments")
    if comments is None:
        out += [_cond(n, "not-read", "the lifecycle issue's comments were not read") for n in names[:3]]
    else:
        marker = wc_lifecycle_review_marker.read_marker(comments, bot_login) or {}
        head = snap.get("headRefOid")
        # FR-008: the review gate's reading of its own marker is the lifecycle
        # merge preconditions' (called, never re-typed; #1173 final review F1).
        pre = lmp.evaluate_from_snapshot({"headRefOid": head, "statusCheckRollup": []}, marker, False, [],
                                         bot_login)
        # Evidence naming another commit counts for nothing (FR-010).
        at_head = bool(pre["reviewed_at_this_head"]) and bool(head)
        if not marker:
            out.append(_cond(names[0], "unmet", "no lifecycle review gate round recorded"))
        elif not at_head:
            out.append(_cond(names[0], "unmet", "the latest round names another commit ({0})".format(
                (marker.get("head_sha") or "?")[:12])))
        else:
            out.append(_cond(names[0], "met"))
        out.append(_cond(names[1], "met") if at_head and pre["round_clean"]
                   else _cond(names[1], "unmet", "no clean round at this head"))
        out.append(_cond(names[2], "met") if at_head and pre["no_open_findings"]
                   else _cond(names[2], "unmet", "open in-scope findings, or no round at this head"))
    reviews = snap.get("reviews")
    if reviews is None:
        out.append(_cond(names[3], "not-read", "the pull request's reviews were not read"))
    elif lmp.no_unresolved_human_review(reviews, bot_login):
        out.append(_cond(names[3], "met"))
    else:
        out.append(_cond(names[3], "unmet", "a human changes-requested review is unresolved"))
    labels = snap.get("labels")
    if labels is None:
        out.append(_cond(names[4], "not-read", "the lifecycle issue's labels were not read"))
    elif HOLD_LABEL in labels:
        out.append(_cond(names[4], "unmet", "the lifecycle issue carries the hold label"))
    else:
        out.append(_cond(names[4], "met"))
    return out


def _late_round_note(snap, bot_login, head):
    """Why a PR with no usable round before its merge reads so: the
    shared reviewer's newest round was posted after it, and cut_snapshot()
    left that comment out (FR-012), so without this note the entry says
    "no round record" for a PR whose round ran 12-22 minutes past the
    merge. Only the reason is worded here; the condition is unmet either
    way, and the comment is read as its text says, not as confirmed
    evidence. None when no round was posted after the merge."""
    late = wc_shared_review.parse_records(snap.get("late_comments"), bot_login)
    newest = wc_shared_review.latest_round(late)
    if newest is None:
        return None
    where = "at this head" if wc_shared_review.deciding_round(late, head) is not None else (
        "at another commit ({0})".format(str(newest.get("head_sha"))[:12]))
    return ("the shared reviewer's round {0} {1} (its comment reads {2}) was posted after the "
            "merge".format(newest.get("round"), where, newest.get("verdict")))


def _review_round_conditions(snap, bot_login, base_branch=None):
    """A session fix PR (kind `maintainer`): the newest shared-reviewer round
    record on the PR, at any head, must name the exact head, be clean, and
    be confirmed by the run it names (#889, owner decision 2026-11-28,
    option (a)). A force-push back to an earlier clean head therefore does
    not stand on that head's old round once a newer round at another head
    exists, and an older clean round never stands in for a newer one that
    is unconfirmed (its run may still be going, its artifact may disagree
    with an edited verdict, or be gone) or not clean. The record format,
    its parse, the newest-round rule and the confirmation are
    wc_shared_review's (called, never re-typed). `shared_review_runs` maps
    each run id a record names to the run's facts, or to None when the run
    does not exist; a run id missing from it was not read."""
    name = "review_round_record"
    if snap.get("comments") is None:
        return [_cond(name, "not-read", "the pull request's comments were not read")]
    records = wc_shared_review.parse_records(snap.get("comments"), bot_login)
    head = snap.get("headRefOid")
    late = _late_round_note(snap, bot_login, head)
    if not records:
        return [_cond(name, "unmet", late or "no shared-reviewer round record on the pull request")]
    record = wc_shared_review.deciding_round(records, head)
    if record is None:
        newest = wc_shared_review.latest_round(records)
        # With a late round named first, "the newest" would contradict it:
        # this round is only the newest one posted before the merge.
        other = ("the newest shared-reviewer round{0} (round {1}) names another commit "
                 "({2})".format(" before the merge" if late else "", newest.get("round"),
                                str(newest.get("head_sha"))[:12]))
        return [_cond(name, "unmet", "{0}; {1}".format(late, other) if late else other)]
    run_id = str(record.get("run_id") or "")
    if not run_id.isdigit():
        return [_cond(name, "unmet", "the newest shared-reviewer round at this head names no run")]
    runs = snap.get("shared_review_runs")
    if runs is None or run_id not in runs:
        return [_cond(name, "not-read", "run {0}, which the newest shared-reviewer round at this head names, "
                                        "was not read".format(run_id))]
    branch = base_branch or board_merge.BASE_BRANCH
    as_of = snap.get("as_of")
    if as_of and runs[run_id] is not None and _after(runs[run_id].get("updated_at"), as_of):
        # FR-012: a run that completed (or was re-run) after the merge is
        # evidence dated after it, so it is left out.
        return [_cond(name, "unmet", "run {0}, which the newest shared-reviewer round at this head names, "
                                     "completed after the merge".format(run_id))]
    if runs[run_id] is None or not wc_shared_review.confirm_record(record, runs[run_id], branch):
        return [_cond(name, "unmet", "the newest shared-reviewer round at this head (round {0}) is not "
                                     "confirmed by the run it names".format(record.get("round")))]
    if record.get("verdict") != "clean":
        # The exemption's answers and open set are read from the confirmed
        # artifact, never the comment: confirm_record compares only the
        # verdict, and an edited comment keeps it.
        artifact = (runs[run_id].get("artifact_purposes") or {}).get(
            wc_shared_review.ARTIFACT_PREFIX + str(record.get("head_sha")))
        if text_only_exempt_round(record) and text_only_exempt_round(artifact):
            proof = snap.get("text_only")
            if isinstance(proof, dict) and proof.get("ok") is True:
                # Owner decision 2026-12-13 (#1635): see text_only_exempt_round().
                return [_cond(name, "met")]
            return [_cond(name, "unmet", "the shared reviewer's round {0} at this head reads undetermined, and "
                                         "the change is not proven to be description text only ({1})".format(
                                             record.get("round"),
                                             (proof or {}).get("reason") or "not read"))]
        return [_cond(name, "unmet", "the shared reviewer's round {0} at this head reads {1}".format(
            record.get("round"), record.get("verdict")))]
    return [_cond(name, "met")]


def text_only_exempt_round(record):
    """Owner decision 2026-12-13 (the thread on #1635): a round that reads
    `undetermined` stands in for `clean` only when its one gap is the check
    that fails without the fix -- the problem is real and the change fixes
    it, both upheld positively against a purpose the round had, and nothing
    is open -- and the snapshot's `text_only` proof (wc_text_only_change)
    shows the change is description text alone, which no check can fail
    without. The reviewer itself still reads `undetermined` (spec 127
    FR-014 is unchanged). `record` is a round record or the artifact's
    wc_shared_review.artifact_purpose(); None is never exempt."""
    if not isinstance(record, dict) or record.get("verdict") != "undetermined" or record.get("open_set"):
        return False
    # A comment record is shape-checked only on round, verdict and head
    # (parse_records), so its purpose and answers may be any JSON value.
    purpose = record.get("purpose") if isinstance(record.get("purpose"), dict) else {}
    if not purpose.get("source"):
        return False
    answers = purpose.get("answers") if isinstance(purpose.get("answers"), dict) else {}
    return (answers.get("problem_real") == wc_shared_review.POSITIVE
            and answers.get("change_fixes") == wc_shared_review.POSITIVE
            and answers.get("check_fails_without_fix") == wc_shared_review.UNDETERMINABLE)


def _ci_definition_condition(snap):
    """Reported only: whether the pull request's CI ran a workflow
    definition the pull request itself could have written."""
    files = snap.get("files")
    if files is None:
        return _cond(CI_DEFINITION_CONDITION, "not-read", "the pull request's files were not read")
    touched = sorted({p for f in files for p in ((f or {}).get("path"), (f or {}).get("previousPath"))
                      if isinstance(p, str) and p.startswith(".github/")})
    if touched:
        return _cond(CI_DEFINITION_CONDITION, "unmet",
                     "it changes {0} path(s) under .github/ (first: {1}), so its CI ran a definition it "
                     "could have written".format(len(touched), touched[0]))
    return _cond(CI_DEFINITION_CONDITION, "met")


REGISTER_CONDITION = "decided_alert_register_untouched"


def _register_condition(snap):
    """Moved from the mergers (FR-004, research D3a): a pull request that
    touches the decided-alert register is left to the owner. The rule's one
    home is wc_decided_alert_register."""
    if snap.get("files") is None:
        return _cond(REGISTER_CONDITION, "not-read", "the pull request's files were not read")
    if touches_register(snap.get("files")):
        return _cond(REGISTER_CONDITION, "unmet", "the pull request touches the decided-alert register")
    return _cond(REGISTER_CONDITION, "met")


def _backstop_condition(snap):
    """Moved from board_merge (FR-004, D3a): the size-and-path backstop held
    on the exact head. The measurement is the caller's input
    (`backstop_holds`, `backstop_head`); absent, it was not read."""
    if "backstop_holds" not in snap:
        return _cond("size_path_backstop", "not-read", "the size-and-path backstop was not measured")
    if snap.get("backstop_head") != snap.get("headRefOid") or not snap.get("headRefOid"):
        return _cond("size_path_backstop", "unmet", "the backstop was measured at another commit")
    if not snap.get("backstop_holds"):
        return _cond("size_path_backstop", "unmet", "the size-and-path backstop does not hold on the final diff")
    return _cond("size_path_backstop", "met")


READINESS_DECISION_PREFIX = "decision: "


def recorded_backstop(comments, bot_login):
    """The board loop's backstop measurement as its readiness report on the
    pull request recorded it (#1528): the newest App comment carrying a
    `decision: {...}` line whose JSON names `head_sha` and `backstop_holds`,
    as {"holds", "head"}; None when there is none. It reads the readiness
    job's own measurement and never measures the diff."""
    found = None
    for comment in sorted((c for c in comments or [] if board_merge.is_app_user(c.get("user"), bot_login)),
                          key=lambda c: c.get("created_at") or ""):
        for line in (comment.get("body") or "").splitlines():
            if not line.startswith(READINESS_DECISION_PREFIX):
                continue
            try:
                decision = json.loads(line[len(READINESS_DECISION_PREFIX):])
            except ValueError:
                continue
            if (isinstance(decision, dict) and isinstance(decision.get("head_sha"), str) and decision["head_sha"]
                    and isinstance(decision.get("backstop_holds"), bool)):
                found = {"holds": decision["backstop_holds"], "head": decision["head_sha"]}
    return found


def ledger_backstop(ledger, pr, head, merged_at):
    """The backstop result the ledger recorded for `pr` at `head` by the
    merge (#1528): the `backstop` of the newest record for (pr, head)
    computed at or before `merged_at`, or None when there is no such record
    or it carries none."""
    prior = [r for r in (ledger or {}).get("records", {}).values()
             if r.get("pr") == pr and r.get("head") == head and (r.get("computed_at") or "9") <= merged_at]
    if not prior:
        return None
    backstop = max(prior, key=lambda r: r["computed_at"]).get("backstop")
    if (isinstance(backstop, dict) and isinstance(backstop.get("holds"), bool)
            and isinstance(backstop.get("head"), str) and backstop["head"]):
        return backstop
    return None


def with_ledger_backstop(cut, ledger, merged_at):
    """A merged PR's replay snapshot (cut_snapshot) with the backstop result
    the ledger recorded at merge time (owner decision on #1528), so
    evaluate() judges `size_path_backstop` from it; with no ledger record
    the snapshot is returned unchanged and the condition stays unchecked."""
    recorded = ledger_backstop(ledger, cut.get("number"), cut.get("headRefOid"), merged_at)
    if recorded is not None:
        cut["backstop_holds"], cut["backstop_head"] = recorded["holds"], recorded["head"]
    return cut


def _mergeable_condition(snap):
    """Moved from lifecycle_merge_preconditions (FR-004, D3a): GitHub's own
    `mergeable` at the exact head."""
    value = snap.get("mergeable")
    if value is None or value == "UNKNOWN":
        # UNKNOWN is GitHub still computing right after a push: not read, so
        # the verdict is no-verdict (wait), never a hard refusal.
        return _cond("mergeable", "not-read", "GitHub's mergeable state was not read")
    if value != "MERGEABLE":
        return _cond("mergeable", "unmet", "GitHub reports the pull request as {0}".format(value))
    return _cond("mergeable", "met")


def _principle_x_condition(snap):
    """Moved from lifecycle_merge_preconditions (FR-004, D3a): Principle X,
    read from the default branch, names the register refusal."""
    text = snap.get("constitution_text")
    if text is None:
        return _cond("principle_x_names_register", "not-read", "the default branch's constitution was not read")
    if not lmp._register.principle_x_names_register(text):
        return _cond("principle_x_names_register", "unmet", "Principle X does not name the register refusal")
    return _cond("principle_x_names_register", "met")


# The kinds whose conditions read records the pipeline App writes.
APP_EVIDENCE_KINDS = ("bump", "board-fix", "final")


def _app_seen(snap, bot_login):
    """True when any comment or review read for this PR is by the App."""
    for comment in list(snap.get("comments") or []) + list(snap.get("issue_comments") or []):
        if board_merge.is_app_user(comment.get("user"), bot_login):
            return True
    return any(board_merge._is_bot((r.get("author") or {}).get("login"), bot_login)
               for r in snap.get("reviews") or [])


def evaluate(snap, bot_login, now, final_prefix="spec/", spec_prefix="spec-draft/", base_branch=None):
    """One VerdictRecord (data-model.md) for `snap`, at its head. A snapshot
    the runtime half built carries the kind it assigned while choosing the
    evidence issue to read (`assigned_kind`); that one is reused, so the
    kind and the evidence read can never disagree."""
    assigned = snap.get("assigned_kind")
    kind, facts = assigned if assigned else assign_kind(snap, bot_login, final_prefix, spec_prefix, base_branch)
    rule = RULE_NO_GATE if kind == "final" else RULE_ALL
    not_read = list(snap.get("not_read") or [])
    complete = board_merge.snapshot_complete(snap) and not not_read
    if not board_merge.snapshot_complete(snap):
        not_read.append("snapshot lists (files, commits, comments)")
    if not bot_login:
        complete = False
        not_read.append("the pipeline App's login (no record can be told from a maintainer's)")
    elif kind in APP_EVIDENCE_KINDS and not _app_seen(snap, bot_login):
        # A wrong login reads like evidence that is not there yet; say so
        # (#1173 round 5, finding 4).
        complete = False
        not_read.append("any record by the App login `{0}`: no comment or review on the pull request or "
                        "its evidence issue is by it (is WING_COMMANDER_BOT_LOGIN right?)".format(bot_login))
    conditions = [_checks_condition(snap.get("statusCheckRollup"), rule)]
    if kind == "bump":
        conditions += _bump_conditions(snap, bot_login)
    elif kind == "board-fix":
        conditions += _board_fix_conditions(snap, bot_login)
    elif kind == "final":
        conditions += _final_conditions(snap, bot_login)
    elif kind == "maintainer":
        conditions += _review_round_conditions(snap, bot_login, base_branch)
    else:
        conditions.append(_cond("review_round_record", "unmet", NO_ROUND_RECORD_REASON))
    if kind in APP_EVIDENCE_KINDS:
        conditions.append(_register_condition(snap))
    if kind == "board-fix" and (not snap.get("as_of") or "backstop_holds" in snap):
        # A merged PR's audit replay (as_of set) reads the backstop result
        # the ledger recorded at merge time (with_ledger_backstop, #1528);
        # with no ledger record it carries none and is not re-asked.
        conditions.append(_backstop_condition(snap))
    elif kind == "final" and not snap.get("as_of"):
        # Same exemption: a merged final PR's replay has neither field.
        conditions += [_mergeable_condition(snap), _principle_x_condition(snap)]
    reported_conditions = [_ci_definition_condition(snap)]
    if not complete:
        # FR-005: nothing that depended on a part not read may report met.
        why = "snapshot incomplete: " + "; ".join(not_read)
        conditions = [conditions[0]] + [_cond(c["name"], "not-read", why) if c["result"] == "met" else c
                                        for c in conditions[1:]]
        reported_conditions = [_cond(c["name"], "not-read", why) if c["result"] == "met" else c
                               for c in reported_conditions]
    reported = (reported_records(snap.get("comments"), bot_login, snap.get("pr_url"))
                + reported_records(snap.get("issue_comments"), bot_login))
    return {"pr": snap.get("number"), "head": snap.get("headRefOid"), "kind": kind, "kind_facts": facts,
            "rule_applied": rule, "complete": complete, "not_read": not_read,
            "conditions": conditions, "first_unmet": first_unmet(conditions),
            "reported": reported, "reported_conditions": reported_conditions, "computed_at": now}


class RecordError(ValueError):
    """A VerdictRecord that breaks data-model.md's shape: it is never
    written to the ledger or the audit (the run fails loudly instead)."""


_RECORD_FIELDS = (("pr", int), ("head", str), ("kind", str), ("kind_facts", dict), ("rule_applied", str),
                  ("complete", bool), ("not_read", list), ("conditions", list), ("reported", list),
                  ("reported_conditions", list), ("computed_at", str))


def _condition_problems(where, cond):
    if not isinstance(cond, dict) or set(cond) != {"name", "result", "reason"}:
        return ["{0}: a condition is not exactly {{name, result, reason}}".format(where)]
    out = []
    if not isinstance(cond["name"], str) or not cond["name"]:
        out.append("{0}: a condition has no name".format(where))
    if cond["result"] not in RESULTS:
        out.append("{0}: condition {1!r} has result {2!r}".format(where, cond.get("name"), cond["result"]))
    if not isinstance(cond["reason"], str) or bool(cond["reason"]) == (cond["result"] == "met"):
        out.append("{0}: condition {1!r} needs a reason exactly when it is not met".format(where, cond.get("name")))
    return out


def validate_record(record):
    """The gate decision as a type (the first slice's payload types): raise
    RecordError naming every way `record` breaks the VerdictRecord shape,
    else return it unchanged."""
    if not isinstance(record, dict):
        raise RecordError("a verdict record is not an object")
    problems = []
    for key, typ in _RECORD_FIELDS:
        value = record.get(key)
        if key not in record or not isinstance(value, typ) or (typ is int and isinstance(value, bool)):
            problems.append("{0} is missing or not {1}".format(key, typ.__name__))
    if "first_unmet" not in record or not (record["first_unmet"] is None or isinstance(record["first_unmet"], str)):
        problems.append("first_unmet is missing or neither null nor a name")
    if problems:
        raise RecordError("; ".join(problems))
    if not record["head"]:
        problems.append("head is empty")
    if record["kind"] not in KINDS:
        problems.append("kind {0!r} is not one of {1}".format(record["kind"], ", ".join(KINDS)))
    if record["rule_applied"] not in (RULE_ALL, RULE_NO_GATE):
        problems.append("rule_applied {0!r} is not a known rule".format(record["rule_applied"]))
    if not _ISO_UTC_RE.match(record["computed_at"]):
        problems.append("computed_at {0!r} is not a UTC time".format(record["computed_at"]))
    conditions = record["conditions"]
    if not conditions or not isinstance(conditions[0], dict) or conditions[0].get("name") != "checks_green_with_gate_suite":
        problems.append("conditions do not open with checks_green_with_gate_suite")
    for where, conds in (("conditions", conditions), ("reported_conditions", record["reported_conditions"])):
        names = []
        for cond in conds:
            problems += _condition_problems(where, cond)
            names.append(cond.get("name") if isinstance(cond, dict) else None)
        if len(set(names)) != len(names):
            problems.append("{0}: a condition name repeats".format(where))
    if not problems and record["first_unmet"] != first_unmet(conditions):
        problems.append("first_unmet {0!r} is not the first condition that is not met".format(record["first_unmet"]))
    if record["complete"] == bool(record["not_read"]):
        problems.append("complete must be true exactly when nothing is listed as not read")
    if not record["complete"] and not problems and any(c["result"] == "met" for c in conditions[1:]):
        problems.append("an incomplete record reports a condition past the checks met (FR-005)")
    for entry in record["reported"]:
        if not isinstance(entry, dict) or entry.get("kind") not in ("pass-report", "decision-record", "other"):
            problems.append("a reported record has no known kind")
    if problems:
        raise RecordError("; ".join(problems))
    return record


def first_unmet(conditions):
    return next((c["name"] for c in conditions if c["result"] != "met"), None)


def result_of(record):
    return "met" if record and record.get("first_unmet") is None and record.get("complete") else "unmet"


# ---- as of the merge (D5) ----
def _after(stamp, merged_at):
    """A record whose time cannot be read is treated as after the merge."""
    return not stamp or str(stamp) > merged_at


def cut_rollup(rollup, merged_at):
    """-> (entries as of `merged_at`, how many were left out as later).

    `rollup` holds every check run (all attempts) and every commit status
    ever set on the head, as _rest_rollup() reads them. A commit status
    (`context`) counts as its latest state set at or before the merge; a
    check run as the latest attempt of its check started at or before it,
    and one that had not finished by the merge counts as not finished,
    whatever it concluded later. Entries started after the merge are left
    out.

    A check is board_readiness._check_key's, the rule live readiness keys
    latest_per_check() by (#889, found by the code review of #1226): a
    check run by its workflow run (the run id in its `detailsUrl`) and job
    name, so a separate run of one workflow on the head -- a bot review's
    skipped wing-commander-9-pr-conversation run after a human review's
    failed one -- is a check of its own and never hides the other. As
    there, an entry with no key (no workflow or no run id) or with no time
    is never merged with another, and check-run attempts tied at the
    newest start are all kept; a status tie keeps the first seen, since
    GitHub lists statuses newest first."""
    left_out = 0
    latest = {}
    for index, entry in enumerate(rollup):
        status = "context" in entry
        stamp = entry.get("startedAt") if status else (entry.get("startedAt") or entry.get("completedAt"))
        # A queued check run with no time at all existed, unfinished, at the
        # merge: keep it as not finished rather than leave it out.
        unstamped_check = not status and not stamp
        if _after(stamp, merged_at) and not unstamped_check:
            left_out += 1
            continue
        if not status and _after(entry.get("completedAt"), merged_at):
            entry = dict(entry, status="IN_PROGRESS", conclusion="")
        key = board_readiness._check_key(entry)
        if key is None or not stamp:
            latest[("unmerged", index)] = (stamp or "", [(index, entry)])
            continue
        if key not in latest or stamp > latest[key][0]:
            latest[key] = (stamp, [(index, entry)])
        elif stamp == latest[key][0] and not status:
            latest[key][1].append((index, entry))
    kept = sorted((pair for _stamp, pairs in latest.values() for pair in pairs), key=lambda t: t[0])
    return [entry for _index, entry in kept], left_out


def cut_snapshot(snap, merged_at):
    """FR-012: the snapshot with everything dated after `merged_at` left out,
    so the same evaluators judge the merge as of the moment it happened."""
    cut = dict(snap)
    left_out = 0

    def keep(items, field, late=None):
        """`items` as of the merge; what it leaves out is added to `late`
        when given, so the kept and late lists come from one test."""
        nonlocal left_out
        if items is None:
            return None
        kept = []
        for i in items:
            if not _after((i or {}).get(field), merged_at):
                kept.append(i)
            elif late is not None:
                late.append(i)
        left_out += len(items) - len(kept)
        return kept

    if snap.get("statusCheckRollup") is not None:
        rollup, left_out_checks = cut_rollup(snap["statusCheckRollup"], merged_at)
        left_out += left_out_checks
        cut["statusCheckRollup"] = rollup
    # The comments left out, for the one reader that words a reason from
    # them (_late_round_note); no condition counts them.
    late_comments = []
    cut["comments"] = keep(snap.get("comments"), "created_at", late_comments)
    cut["late_comments"] = late_comments if snap.get("comments") is not None else None
    if snap.get("issue_comments") is not None:
        cut["issue_comments"] = keep(snap["issue_comments"], "created_at")
    if snap.get("reviews") is not None:
        cut["reviews"] = keep(snap["reviews"], "submittedAt")
    # Label history: the label is on at the merge when its last event up to
    # the merge was `labeled`.
    if snap.get("label_events") is not None:
        state = {}
        for event in sorted(snap["label_events"], key=lambda e: e.get("created_at") or ""):
            if not _after(event.get("created_at"), merged_at):
                state[event.get("name")] = event.get("event") == "labeled"
        cut["labels"] = sorted(name for name, on in state.items() if on)
    if isinstance(snap.get("counts"), dict) and cut.get("comments") is not None:
        # The count described the full list. Only a whole read makes the cut
        # list whole too; a truncated read keeps its count, so the snapshot
        # stays incomplete (#1173 round 5, finding 2).
        full = snap.get("comments") or []
        if isinstance(snap["counts"].get("comments"), int) and len(full) >= snap["counts"]["comments"]:
            cut["counts"] = dict(snap["counts"], comments=len(cut["comments"]))
    # The shared reviewer's runs are read after the merge: the as-of time
    # lets _review_round_conditions leave out a run that completed after it.
    cut["as_of"] = merged_at
    cut["left_out"] = left_out
    # A merged snapshot carries no backstop measurement of its own: only the
    # ledger's recorded result may supply one (with_ledger_backstop, #1528).
    cut.pop("backstop_holds", None)
    cut.pop("backstop_head", None)
    return cut


# ---- ledger ----
def empty_ledger():
    return {"schema": 1, "first_written_at": None, "written_at": None, "written_by_run": None, "records": {}}


def stamp_ledger(ledger, now, run_id):
    """Marks the ledger written by this run. `first_written_at` is set once,
    by the run that first writes the ledger, and carried forward by every
    later one: the watching period (FR-024) is counted from it."""
    if not ledger.get("first_written_at"):
        ledger["first_written_at"] = now
    ledger["written_at"], ledger["written_by_run"] = now, run_id
    return ledger


def load_ledger(path):
    """Absent starts empty; present but unparseable fails (data-model.md)."""
    if path is None or not os.path.exists(path):
        return empty_ledger(), False
    try:
        with open(path, encoding="utf-8") as fh:
            ledger = json.load(fh)
        if (not isinstance(ledger, dict) or ledger.get("schema") != 1
                or not isinstance(ledger.get("records"), dict)):
            raise ValueError("not a schema-1 ledger")
    except (OSError, ValueError) as exc:
        raise LedgerError("the merge evidence ledger is present but unreadable: {0}".format(exc))
    return ledger, True


def ledger_key(pr, head):
    return "{0}@{1}".format(pr, head)


def replace_record(ledger, record):
    """FR-011: a later run for the same (pr, head) replaces the entry."""
    ledger["records"][ledger_key(record["pr"], record["head"])] = record
    return ledger


def _days_between(later, earlier):
    fmt = "%Y-%m-%dT%H:%M:%SZ"
    return (datetime.datetime.strptime(later, fmt) - datetime.datetime.strptime(earlier, fmt)).total_seconds() / 86400


def prune(ledger, pr_states, now):
    """D2: kept while the PR is open and for 31 days after its merge; dropped
    7 days after a close without merge; an entry whose PR cannot be found is
    kept. `pr_states`: {pr: {"state": open|merged|closed, "at": time}}."""
    dropped = []
    for key, record in list(ledger["records"].items()):
        state = pr_states.get(record["pr"])
        if not state or state.get("state") == "open" or not state.get("at"):
            continue
        age = _days_between(now, state["at"])
        limit = MERGED_KEEP_DAYS if state["state"] == "merged" else CLOSED_KEEP_DAYS
        if age > limit:
            del ledger["records"][key]
            dropped.append(key)
    return dropped


# ---- audit ----
RULESET_STATES = ("no ruleset", "active", "active (bypass list not empty)", "active (integration_id not set)",
                  "inactive (break-glass)", "not read")
STATUS_STATES = ("present", "absent", "not read")


def _same_slug(login, slug):
    def norm(value):
        value = (value or "").strip().lower()
        return value[:-len("[bot]")] if value.endswith("[bot]") else value
    return bool(slug) and norm(login) == norm(slug)


def status_field(statuses, slug, merged_at):
    """Spec 147 FR-018, data-model.md "Audit entry additions": was the head
    carrying a passing `STATUS_CONTEXT` status from the posting identity when
    it merged? `statuses` is the head's commit-status history (newest first,
    each {context, state, creator.login, created_at}), or None when it could
    not be read. Only the newest status of the name from the posting identity
    created at or before the merge counts, so a later overwrite never rewrites
    history; every status of the name is listed as found, a foreign one too,
    which never counts."""
    if statuses is None:
        return {"state": "not read", "found": []}
    named = [s for s in statuses if s.get("context") == STATUS_CONTEXT]
    found = [{"context": s.get("context"), "state": s.get("state"),
              "creator": (s.get("creator") or {}).get("login")} for s in named]
    ours = [s for s in named if _same_slug((s.get("creator") or {}).get("login"), slug)
            and str(s.get("created_at") or "") <= merged_at]
    newest = ours[0] if ours else None
    return {"state": "present" if newest and newest.get("state") == "success" else "absent", "found": found}


def _ref_pattern_matches_main(pattern):
    """Does a ruleset ref_name include/exclude entry cover `main`? The two
    spellings of main, `~ALL`, and an fnmatch glob over the full ref."""
    import fnmatch
    if not isinstance(pattern, str):
        return False
    return pattern in ("~ALL", "~DEFAULT_BRANCH") or fnmatch.fnmatchcase("refs/heads/main", pattern)


def ruleset_field(rulesets_at_merge):
    """The ruleset state at the merge, from the rulesets as they stood then
    (each a ruleset document with `enforcement`, `bypass_actors`, `rules` and
    `conditions`), or None when they could not be read. Only a ruleset that
    requires `STATUS_CONTEXT` on main counts; only `active` with an empty
    bypass list is `active`; a read failure is `not read`, never `active`."""
    if rulesets_at_merge is None:
        return "not read"
    states = []
    for doc in rulesets_at_merge:
        if doc.get("target") not in (None, "branch"):
            continue  # a tag or push ruleset does not guard main
        ref_name = ((doc.get("conditions") or {}).get("ref_name")) or {}
        include = ref_name.get("include") or []
        if any(_ref_pattern_matches_main(e) for e in ref_name.get("exclude") or []):
            continue  # main is excluded
        checks = [c for r in doc.get("rules") or [] if r.get("type") == "required_status_checks"
                  for c in ((r.get("parameters") or {}).get("required_status_checks")) or []
                  if c.get("context") == STATUS_CONTEXT]
        if not checks or not any(_ref_pattern_matches_main(i) for i in include):
            continue
        if doc.get("enforcement") != "active":
            states.append("inactive (break-glass)")
        elif doc.get("bypass_actors"):
            states.append("active (bypass list not empty)")
        elif not any(isinstance(c.get("integration_id"), int) and not isinstance(c.get("integration_id"), bool)
                     and c["integration_id"] > 0 for c in checks):
            # No posting App pinned: any token with statuses:write could
            # satisfy the check, so this is not enforcement.
            states.append("active (integration_id not set)")
        else:
            states.append("active")
    for state in ("active", "active (bypass list not empty)", "active (integration_id not set)",
                  "inactive (break-glass)"):
        if state in states:
            return state
    return "no ruleset"


def ruleset_events(history, window):
    """FR-020: the switch-offs, widened bypass lists and removed
    requirements in the window. `history` is {ruleset name: [{updated_at,
    ruleset}, ...]} oldest first; each change is compared with the version
    before it. `requirement-removed` is a version after which the ruleset no
    longer requires `STATUS_CONTEXT` on main (the rule or the context
    dropped, or main left its ref_name), judged by ruleset_field. A ruleset
    deleted outright leaves no history to read (contracts/
    audit-enforcement.md)."""
    events = []
    for name, versions in sorted((history or {}).items()):
        for before, after in zip(versions, versions[1:]):
            at = after.get("updated_at") or ""
            if not window["start"] <= at <= window["end"]:
                continue
            was, now = before.get("ruleset") or {}, after.get("ruleset") or {}
            if was.get("enforcement") == "active" and now.get("enforcement") != "active":
                events.append({"at": at, "ruleset": name, "change": "switched-off"})
            if len(now.get("bypass_actors") or []) > len(was.get("bypass_actors") or []):
                events.append({"at": at, "ruleset": name, "change": "bypass-widened"})
            if ruleset_field([was]) != "no ruleset" and ruleset_field([now]) == "no ruleset":
                events.append({"at": at, "ruleset": name, "change": "requirement-removed"})
    return sorted(events, key=lambda e: (e["at"], e["ruleset"], e["change"]))


def build_audit_entry(pr_info, verdict, ledger, enforcement=None):
    """data-model.md "Audit entry". `verdict` is the as-of-merge VerdictRecord.
    `enforcement` is {statuses, slug, rulesets} as read for this merge (each
    None when it could not be read); only `status == present` with `ruleset ==
    active` counts as enforced (FR-019)."""
    merged_at = pr_info["merged_at"]
    prior = [r for r in ledger["records"].values()
             if r["pr"] == pr_info["pr"] and r["head"] == pr_info["last_head"]
             and (r.get("computed_at") or "9") <= merged_at]
    prior.sort(key=lambda r: r["computed_at"])
    latest = prior[-1] if prior else None
    entry = {"pr": pr_info["pr"], "kind": verdict["kind"], "merged_commit": pr_info["merged_commit"],
             "last_head": pr_info["last_head"], "merged_at": merged_at, "merged_by": pr_info["merged_by"],
             "verdict_as_of_merge": verdict, "mark": "recorded" if latest else "reconstructed",
             "prior_record_result": None, "decision_record": None}
    enforcement = enforcement or {}
    entry["status"] = status_field(enforcement.get("statuses"), enforcement.get("slug"), merged_at)
    entry["ruleset"] = ruleset_field(enforcement.get("rulesets"))
    entry["enforced"] = entry["status"]["state"] == "present" and entry["ruleset"] == "active"
    if latest and (result_of(latest) != result_of(verdict) or latest.get("first_unmet") != verdict.get("first_unmet")):
        entry["prior_record_result"] = {"result": result_of(latest), "first_unmet": latest.get("first_unmet")}
    decisions = [r for r in verdict.get("reported") or [] if r["kind"] == "decision-record"]
    entry["decision_record"] = decisions[0]["url"] if decisions else None
    return entry


def unpaired_commits(commits, merged_prs):
    """FR-014: first-parent commits on main that no merged PR produced."""
    produced = set()
    for p in merged_prs:
        if p.get("merged_commit"):
            produced.add(p["merged_commit"])
        produced.update(p.get("commits") or [])  # a rebase merge lands several
    return [c for c in commits if c["sha"] not in produced]


def _line(entry):
    v = entry["verdict_as_of_merge"]
    first = v["first_unmet"] or "none"
    text = "- #{0} {1} `{2}` as of merge: {3}, first unmet: {4}; merged by {5}; {6}".format(
        entry["pr"], entry["kind"], (entry["merged_commit"] or "unknown")[:12], result_of(v), first,
        entry["merged_by"], entry["mark"])
    if entry.get("prior_record_result"):
        text += "; earlier record: {0}, first unmet {1}".format(
            entry["prior_record_result"]["result"], entry["prior_record_result"]["first_unmet"] or "none")
    if not v.get("complete"):
        text += "; INCOMPLETE ({0})".format("; ".join(v.get("not_read") or []))
    if entry.get("decision_record"):
        text += "; decision record: {0}".format(entry["decision_record"])
    if "enforced" in entry:
        text += "; enforced: {0} (status {1}, ruleset {2})".format(
            "yes" if entry["enforced"] else "no", entry["status"]["state"], entry["ruleset"])
    return text


def render_markdown(section, names_only=False):
    """The collapsed section's content. Names-only keeps every entry."""
    w = section["window"]
    out = ["Window {0} to {1}; built {2}. Watching period ends {3}. Owner and session merges are not told apart "
           "(both merge under the owner's account).".format(w["start"][:10], w["end"][:10], section["built_at"],
                                                           section.get("watching_ends") or "unknown"), ""]
    if names_only:
        out.append("Shortened: names only.")
        out.append("")
    out.append("**Merged into main ({0})**".format(len(section["entries"])))
    out.append("")
    for e in section["entries"]:
        out.append("- #{0} {1} {2}".format(e["pr"], result_of(e["verdict_as_of_merge"]), e["mark"])
                   if names_only else _line(e))
    if not section["entries"]:
        out.append("None.")
    out += ["", "**Reached main without a pull request ({0})**".format(len(section["unpaired"])), ""]
    for c in section["unpaired"]:
        note = " (could not be checked for a pull request)" if c.get("unchecked") else ""
        out.append("- `{0}`{1}".format(c["sha"][:12], note) if names_only else
                   "- `{0}` author {1}, committer {2}, {3}{4}".format(c["sha"][:12], c["author"], c["committer"],
                                                                     c["committed_at"], note))
    if not section["unpaired"]:
        out.append("None.")
    out += ["", "**Open pull requests ({0})**".format(len(section["open_verdicts"])), ""]
    for v in section["open_verdicts"]:
        out.append("- #{0} head `{1}` {2}".format(v["pr"], (v["head"] or "")[:12], result_of(v)) if names_only
                   else "- #{0} {1} head `{2}`: {3}, first unmet: {4}{5}".format(
                       v["pr"], v["kind"], (v["head"] or "")[:12], result_of(v), v["first_unmet"] or "none",
                       "" if v.get("complete") else "; INCOMPLETE ({0})".format("; ".join(v.get("not_read") or []))))
    if not section["open_verdicts"]:
        out.append("None.")
    events = section.get("ruleset_events") or []
    if events:
        out += ["", "**Ruleset changes ({0})**".format(len(events)), ""]
        out += ["- ruleset `{0}` {1} at {2}".format(e["ruleset"], e["change"], e["at"]) for e in events]
    return "\n".join(out) + "\n"


def build_section(entries, unpaired, open_verdicts, window, now, ledger, rebuilt_from_ledger_at=None,
                  ruleset_events=None):
    # FR-024: a fixed 30 days from the ledger's first write, never from a
    # record, since records are replaced hourly and pruned.
    first = ledger.get("first_written_at")
    ends = None
    if first:
        start = datetime.datetime.strptime(first, "%Y-%m-%dT%H:%M:%SZ")
        ends = (start + datetime.timedelta(days=WINDOW_DAYS)).strftime("%Y-%m-%d")
    counts = {"merged": len(entries), "unpaired": len(unpaired), "open": len(open_verdicts),
              "recorded": sum(1 for e in entries if e["mark"] == "recorded"),
              "reconstructed": sum(1 for e in entries if e["mark"] == "reconstructed"),
              "unmet": sum(1 for e in entries if result_of(e["verdict_as_of_merge"]) != "met")}
    section = {"schema": 1, "status": "built", "built_at": now, "window": window,
               "watching_ends": ends, "ledger_written_at": ledger.get("written_at"),
               "entries": entries, "unpaired": unpaired, "open_verdicts": open_verdicts, "counts": counts,
               "ruleset_events": ruleset_events or []}
    section["full"] = render_markdown(section)
    section["names_only"] = render_markdown(section, names_only=True)
    return section


def window_bounds(now, days=WINDOW_DAYS):
    end = datetime.datetime.strptime(now, "%Y-%m-%dT%H:%M:%SZ")
    return {"start": (end - datetime.timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ"), "end": now}


# --------------------------------------------------------------------------
# Runtime half: the only code that reads GitHub. Never run by the fixtures.
# --------------------------------------------------------------------------
def _now():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _run(args):
    # gh writes UTF-8; Windows would decode it as cp1252, and `lint · workflows`
    # would then never match the gate suite's name (PR #1703's verdict).
    return subprocess.run(args, capture_output=True, text=True, encoding="utf-8")


def _gh_ok(args):
    r = _run(["gh"] + args)
    if r.returncode != 0:
        raise subprocess.CalledProcessError(r.returncode, ["gh"] + args, r.stdout, r.stderr)
    return r.stdout


def check_rate_limit(floor=RATE_LIMIT_FLOOR):
    """Fails below `floor` remaining core requests, rather than running half a read."""
    remaining = json.loads(_gh_ok(["api", "rate_limit"]))["resources"]["core"]["remaining"]
    if remaining < floor:
        raise RuntimeError("only {0} GitHub API requests remain (floor {1})".format(remaining, floor))
    return remaining


def _gh_json(args, what):
    """-> parsed JSON, None on a 404; any other failure raises."""
    r = _run(["gh"] + args)
    if r.returncode != 0:
        if "(HTTP 404)" in (r.stderr or ""):
            return None
        raise subprocess.CalledProcessError(r.returncode, what, r.stdout, r.stderr)
    return json.loads(r.stdout or "null")


def download_ledger(repo, default_branch, directory):
    """The newest unexpired `merge-evidence-ledger` artifact uploaded by this
    workflow on the default branch, or None when there is none. Found by
    name through the artifacts API, so any number of runs that upload none
    (audit and paused runs) cannot hide it. GitHub lists artifacts newest
    first and a run off the default branch is refused before its upload,
    so the first page holds the newest one. A 404 is told apart from other
    failures by gh's stderr."""
    listing = _gh_json(["api", "repos/{0}/actions/artifacts?name={1}&per_page=100".format(repo, LEDGER_ARTIFACT)],
                       "gh api actions/artifacts")
    artifacts = (listing or {}).get("artifacts") or []
    candidates = [a for a in artifacts if a.get("name") == LEDGER_ARTIFACT and not a.get("expired")
                  and (a.get("workflow_run") or {}).get("head_branch") == default_branch]
    candidates.sort(key=lambda a: a.get("created_at") or "", reverse=True)
    missed = []
    for artifact in candidates:
        run_id = (artifact.get("workflow_run") or {}).get("id")
        run = _gh_json(["api", "repos/{0}/actions/runs/{1}".format(repo, run_id)], "gh api actions/runs")
        # Only this repository's own scheduled or dispatched run: a fork PR's
        # run uses the same path and can name its head branch `main`
        # (#1173 review R1).
        if not run or not (run.get("path") or "").endswith("/" + WORKFLOW_FILE) \
                or not wc_board_status.trusted_watcher_run(run, repo) or run.get("head_branch") != default_branch:
            continue
        r = _run(["gh", "run", "download", str(run_id), "-R", repo, "-n", LEDGER_ARTIFACT, "-D", directory])
        if r.returncode == 0:
            return os.path.join(directory, LEDGER_FILE)
        if "(HTTP 404)" in (r.stderr or "") or "no valid artifacts" in (r.stderr or ""):
            missed.append(str(run_id))
            continue
        raise subprocess.CalledProcessError(r.returncode, "gh run download", r.stdout, r.stderr)
    if missed:
        # A ledger exists but none could be fetched: starting empty would
        # overwrite the history, so the run fails and uploads nothing
        # (#1173 round 5, finding 5).
        raise LedgerError("no merge-evidence-ledger could be downloaded from run(s) {0}".format(", ".join(missed)))
    return None


def _issue_comments(repo, number):
    return [{"id": c.get("id"), "created_at": c.get("created_at"), "body": c.get("body"),
             "html_url": c.get("html_url"),
             "user": {"login": (c.get("user") or {}).get("login"), "type": (c.get("user") or {}).get("type")}}
            for c in board_merge.gh_items("repos/{0}/issues/{1}/comments?per_page=100".format(repo, number))]


def _assign_once(snap, bot_login, final_prefix, spec_prefix, base_branch):
    """The kind, computed once with the run's prefixes and base branch and
    kept on the snapshot for evaluate()."""
    kind, facts = assign_kind(snap, bot_login, final_prefix, spec_prefix, base_branch)
    snap["assigned_kind"] = [kind, facts]
    return kind


def _read_shared_review_runs(repo, snap, bot_login, actions_token, not_read, as_of=None):
    """For a session fix PR: the facts of the one run that can decide its
    verdict, the run the newest shared-reviewer round at its head names
    (wc_shared_review.fetch_run_facts, the read's one home). A failed read
    leaves `shared_review_runs` None and names it. `as_of`, for a merged PR,
    is its merge time: a record posted after it is cut before the verdict
    (cut_snapshot), so it is left out here by the same test."""
    # The record chosen here is the one _review_round_conditions judges
    # (the same comments, the same deciding_round), so a failed read of
    # a run no deciding record names never makes the verdict not-read
    # (#1346 passes 1 and 3).
    comments = snap.get("comments")
    if as_of and comments is not None:
        comments = [c for c in comments if not _after((c or {}).get("created_at"), as_of)]
    records = wc_shared_review.parse_records(comments, bot_login)
    head = snap.get("headRefOid")
    newest = wc_shared_review.deciding_round(records, head)
    run_ids = [str(newest["run_id"])] if newest is not None and str(newest.get("run_id") or "").isdigit() else []
    runs = {}
    try:
        for run_id in run_ids:
            # The confirmation artifact is downloaded with the same token:
            # a failed download is not-read, a gone artifact unconfirmed.
            runs[run_id] = wc_shared_review.fetch_run_facts(
                repo, run_id, lambda args: wc_shared_review._gh_api(args, actions_token),
                lambda args: wc_shared_review._gh_zip(args, actions_token))
    except wc_shared_review.GhReadError as exc:
        snap["shared_review_runs"] = None
        not_read.append("the shared reviewer's runs: {0}".format(exc))
        return snap
    snap["shared_review_runs"] = runs
    return snap


def _read_text_only_proof(repo, snap, bot_login, as_of=None, read_text=None, merge_commit=None):
    """For a session fix PR whose deciding round is exempt-shaped
    (text_only_exempt_round()): read each changed file at the merge base and
    at the head and record wc_text_only_change's proof as `text_only`
    ({ok, reason}). Any other PR gets no reads and `text_only` None. A read
    that fails leaves that side None, so the proof fails closed; it never
    makes the whole verdict not-read, since only this exemption uses it.
    `merge_commit`, for a merged PR, is its merge commit ("" when unknown,
    which proves nothing): the base side is then the merge base of its
    first parent and the head, because once a merge commit lands the head
    is an ancestor of the base branch, whose own merge base with it is the
    head itself. A merge base equal to the head is never a proof."""
    snap["text_only"] = None
    comments = snap.get("comments")
    if as_of and comments is not None:
        comments = [c for c in comments if not _after((c or {}).get("created_at"), as_of)]
    head = snap.get("headRefOid")
    record = wc_shared_review.deciding_round(wc_shared_review.parse_records(comments, bot_login), head)
    if record is None or not text_only_exempt_round(record):
        return snap
    files = whole_file_list(snap)
    if files is None:
        snap["text_only"] = {"ok": False, "reason": "the changed-file list was not read whole at the head"}
        return snap
    paths = wc_text_only_change.eligible_paths(files)
    if paths is None:
        snap["text_only"] = {"ok": False, "reason": "a changed file is not a workflow or action YAML file "
                                                    "kept under its own name"}
        return snap
    read_text = read_text or (lambda path, ref: _gh_ok(
        ["api", "-H", "Accept: application/vnd.github.raw",
         "repos/{0}/contents/{1}?ref={2}".format(repo, urllib.parse.quote(path), ref)]))
    try:
        base_ref = snap.get("baseRefName")
        if merge_commit is not None:
            base_ref = (json.loads(_gh_ok(["api", "repos/{0}/commits/{1}".format(repo, merge_commit)]))
                        .get("parents") or [{}])[0].get("sha") if merge_commit else None
        merge_base = json.loads(_gh_ok(["api", "repos/{0}/compare/{1}...{2}?per_page=1".format(
            repo, base_ref, head)])).get("merge_base_commit", {}).get("sha") if base_ref else None
    except (subprocess.CalledProcessError, ValueError, AttributeError, TypeError):
        merge_base = None
    if not merge_base:
        snap["text_only"] = {"ok": False, "reason": "the merge base was not read"}
        return snap
    if merge_base == head:
        snap["text_only"] = {"ok": False, "reason": "the merge base is the head itself"}
        return snap
    changes = []
    for path in paths:
        sides = {}
        for side, ref in (("base", merge_base), ("head", head)):
            try:
                sides[side] = read_text(path, ref)
            except (subprocess.CalledProcessError, ValueError):
                sides[side] = None
        changes.append({"path": path, "base": sides["base"], "head": sides["head"]})
    ok, reason = wc_text_only_change.description_only_change(changes)
    snap["text_only"] = {"ok": ok, "reason": reason}
    return snap


def _extend_with_evidence(repo, snap, bot_login, not_read, base_branch=None, final_prefix="spec/",
                          spec_prefix="spec-draft/", actions_token=None):
    """Reviews, labels and the kind's evidence issue; each part that cannot be
    read is named, never defaulted."""
    pull = json.loads(_gh_ok(["pr", "view", str(snap["number"]), "-R", repo, "--json",
                              "reviews,isCrossRepository"]))
    snap["reviews"] = pull.get("reviews") or []
    snap["cross_repository"] = bool(pull.get("isCrossRepository"))
    kind = _assign_once(snap, bot_login, final_prefix, spec_prefix, base_branch)
    if kind == "maintainer":
        _read_shared_review_runs(repo, snap, bot_login, actions_token, not_read)
        _read_text_only_proof(repo, snap, bot_login)
    if kind == "final":
        try:
            snap["mergeable"] = json.loads(_gh_ok(["pr", "view", str(snap["number"]), "-R", repo, "--json",
                                                   "mergeable"])).get("mergeable")
            snap["constitution_text"] = _gh_ok(
                ["api", "-H", "Accept: application/vnd.github.raw",
                 "repos/{0}/contents/{1}?ref={2}".format(repo, board_merge.CONSTITUTION_PATH,
                                                        base_branch or "main")])
        except (subprocess.CalledProcessError, ValueError) as exc:
            not_read.append("mergeable state or constitution: {0}".format(
                (getattr(exc, "stderr", "") or str(exc)).strip()))
    issue = linked_issue(kind, snap, repo)
    snap["issue_comments"] = None
    snap["labels"] = None
    if issue is not None:
        try:
            snap["issue_comments"] = _issue_comments(repo, issue)
            if kind == "final":
                snap["labels"] = [l["name"] for l in json.loads(_gh_ok(
                    ["api", "repos/{0}/issues/{1}".format(repo, issue)])).get("labels") or []]
        except (subprocess.CalledProcessError, ValueError) as exc:
            not_read.append("evidence issue #{0}: {1}".format(issue, (getattr(exc, "stderr", "") or str(exc)).strip()))
    elif kind in ("board-fix", "final"):
        not_read.append("no evidence issue is linked from the pull request")
    return snap


def collect(repo, bot_login, actions_token=None, default_branch="main", final_prefix="spec/",
            spec_prefix="spec-draft/"):
    """FR-004: a fresh whole snapshot per open PR head into the default branch."""
    prs = board_merge.gh_items("repos/{0}/pulls?state=open&base={1}&per_page=100".format(repo, default_branch))
    return [_collect_pr(repo, pr, bot_login, actions_token, default_branch, final_prefix, spec_prefix)
            for pr in prs]


def _collect_pr(repo, pr, bot_login, actions_token, default_branch, final_prefix, spec_prefix):
    """One open PR's snapshot (the body of collect(), shared with fresh_verdict())."""
    not_read = []
    try:
        snap = board_merge.fetch_snapshot(repo, pr["number"], bot_login, actions_token)
        snap["number"] = pr["number"]
        snap["pr_url"] = pr_url(repo, pr["number"])
        snap["not_read"] = not_read
        _extend_with_evidence(repo, snap, bot_login, not_read, default_branch, final_prefix, spec_prefix,
                              actions_token)
        # When this PR's snapshot was read, taken after the read: the
        # record's time (#1173 round 5, finding 6).
        snap["read_at"] = _now()
    except (subprocess.CalledProcessError, ValueError) as exc:
        snap = {"number": pr["number"], "headRefOid": (pr.get("head") or {}).get("sha"),
                "headRefName": (pr.get("head") or {}).get("ref"), "baseRefName": default_branch,
                "statusCheckRollup": None,
                "author": {"login": (pr.get("user") or {}).get("login"),
                           "is_bot": (pr.get("user") or {}).get("type") == "Bot"},
                "body": pr.get("body") or "",
                "cross_repository": ((pr.get("head") or {}).get("repo") or {}).get("full_name") != repo,
                "not_read": ["the snapshot: {0}".format((getattr(exc, "stderr", "") or str(exc)).strip())]}
        # The kind from what the PR list itself shows, so a read error
        # does not file the record under 'maintainer' by default.
        _assign_once(snap, bot_login, final_prefix, spec_prefix, default_branch)
        snap["read_at"] = _now()
    return snap


def _head_now(repo, number):
    """The PR's head sha right now, or None when it cannot be read."""
    try:
        return (json.loads(_gh_ok(["api", "repos/{0}/pulls/{1}".format(repo, number)])).get("head") or {}).get("sha")
    except (subprocess.CalledProcessError, ValueError):
        return None


def _read_pr(repo, pr):
    """The open PR's REST item, or None when it cannot be read."""
    return _gh_json(["api", "repos/{0}/pulls/{1}".format(repo, pr)], "gh api pulls")


# fresh_verdict(backstop=RECORDED_BACKSTOP): read the board loop's own
# measurement off the PR (recorded_backstop), as the verdict CLI does.
RECORDED_BACKSTOP = "recorded"


def fresh_verdict(repo, pr, bot_login, default_branch=None, final_prefix=None, spec_prefix=None,
                  actions_token=None, head=None, collect_pr=None, head_now=None, read_pr=None,
                  backstop=None):
    """FR-003: the one fresh verdict every merger and the poster read. Reads
    one PR now, evaluates it, re-reads its head, and returns
    {verdict, outcome, read_at, reason}. outcome is `pass`, `unmet`, or
    `no-verdict` (unreadable, incomplete, head moved, or `head` not the
    PR's head). Never reads the ledger. `collect_pr` and `head_now` are the
    reads, replaceable by a test. The prefixes default to the configured
    FINAL_PREFIX / SPEC_PREFIX, as the CLI and the poster honour them; the
    default branch, unless given, is the repository's own as the PR's base
    repository names it, so every merger reads the same branch the status
    plan does. `backstop` is a {holds, head} measurement, RECORDED_BACKSTOP
    for the one the board loop's readiness report recorded on the PR, or
    None (a board-fix verdict then reads it as not measured)."""
    collect_pr = collect_pr or _collect_pr
    head_now = head_now or _head_now
    read_pr = read_pr or _read_pr
    final_prefix = final_prefix or os.environ.get("FINAL_PREFIX") or "spec/"
    spec_prefix = spec_prefix or os.environ.get("SPEC_PREFIX") or "spec-draft/"
    read_at = _now()

    def no_verdict(reason, verdict=None):
        return {"verdict": verdict, "outcome": "no-verdict", "read_at": read_at, "reason": reason}

    try:
        item = read_pr(repo, pr)
        if item is None:
            return no_verdict("the pull request could not be read")
        default_branch = (default_branch or ((item.get("base") or {}).get("repo") or {}).get("default_branch")
                          or os.environ.get("DEFAULT_BRANCH") or "main")
        snap = collect_pr(repo, item, bot_login, actions_token, default_branch, final_prefix, spec_prefix)
        if backstop == RECORDED_BACKSTOP:
            backstop = recorded_backstop(snap.get("comments"), bot_login)
        if backstop:
            # The caller's measurement (the board loop's readiness job) and
            # the head it was taken at; absent, a board-fix verdict reads
            # the backstop as not measured and is no verdict.
            snap["backstop_holds"] = bool(backstop.get("holds"))
            snap["backstop_head"] = backstop.get("head")
        verdict = validate_record(evaluate(snap, bot_login, snap.get("read_at") or _now(), final_prefix,
                                           spec_prefix, default_branch))
    except (subprocess.CalledProcessError, ValueError, RecordError) as exc:
        return no_verdict("the verdict could not be computed: {0}".format(
            (getattr(exc, "stderr", "") or str(exc)).strip()))
    if not verdict["complete"]:
        return no_verdict("incomplete: " + "; ".join(verdict["not_read"]), verdict)
    current = head_now(repo, pr)
    if not current:
        return no_verdict("the head could not be re-read", verdict)
    if current != verdict["head"]:
        return no_verdict("the head moved from {0} to {1}".format(verdict["head"][:12], current[:12]), verdict)
    if head and head != current:
        return no_verdict("the head is {0}, not the {1} asked about".format(current[:12], head[:12]), verdict)
    if verdict["first_unmet"] is not None:
        first = next((c for c in verdict["conditions"] if c["name"] == verdict["first_unmet"]), {})
        if first.get("result") == "not-read":
            # A part not read (e.g. mergeable UNKNOWN right after a push)
            # is wait-and-retry, not a refusal.
            return no_verdict("not read: " + verdict["first_unmet"], verdict)
        return {"verdict": verdict, "outcome": "unmet", "read_at": read_at, "reason": verdict["first_unmet"]}
    return {"verdict": verdict, "outcome": "pass", "read_at": read_at, "reason": ""}


POST_PLAN_FILE = "post-plan.json"
POST_PLAN_OUTCOMES = ("pass", "unmet", "no-verdict")


def plan_entry(verdict):
    """One post-plan entry (data-model.md "Post plan") from a validated
    verdict: an incomplete verdict is `no-verdict`, never a pass."""
    if not verdict["complete"]:
        outcome = "no-verdict"
    else:
        outcome = "unmet" if verdict["first_unmet"] is not None else "pass"
    return {"pr": verdict["pr"], "head": verdict["head"], "outcome": outcome,
            "first_unmet": verdict["first_unmet"] if outcome == "unmet" else None}


def _defer_backstop(snap):
    """The status plan and the ledger have no diff measurement (only the board
    loop's readiness job measures the size-and-path backstop), so a board-fix
    PR would never leave `not-read`. They treat it as held at this head; the
    board-fix merger re-evaluates with its own measurement
    (`fresh_verdict(backstop=...)`) and refuses when it does not hold."""
    snap.setdefault("backstop_holds", True)
    snap.setdefault("backstop_head", snap.get("headRefOid"))
    return snap


def build_post_plan(repo, bot_login, default_branch, out_path, final_prefix="spec/", spec_prefix="spec-draft/",
                    actions_token=None, collect_prs=None, now=None):
    """FR-008: a fresh verdict for every open PR into the default branch,
    written as `post-plan.json` for the posting job. Reads only; the job
    that posts re-reads each head and treats this file as data."""
    check_rate_limit()
    collect_prs = collect_prs or collect
    entries = []
    for snap in collect_prs(repo, bot_login, actions_token, default_branch, final_prefix, spec_prefix):
        _defer_backstop(snap)
        record =validate_record(evaluate(snap, bot_login, snap.get("read_at") or _now(), final_prefix,
                                          spec_prefix, default_branch))
        entries.append(plan_entry(record))
    plan = {"schema": 1, "computed_at": now or _now(), "default_branch": default_branch, "entries": entries}
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(plan, fh, sort_keys=True, indent=1)
    return plan


def _pr_state(repo, number):
    pull = json.loads(_gh_ok(["api", "repos/{0}/pulls/{1}".format(repo, number)]))
    if pull.get("merged_at"):
        return {"state": "merged", "at": pull["merged_at"]}
    if pull.get("state") == "closed":
        return {"state": "closed", "at": pull.get("closed_at")}
    return {"state": "open", "at": None}


def run_verdicts(repo, bot_login, default_branch, out_path, final_prefix, spec_prefix, run_id=None):
    check_rate_limit()
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        path = download_ledger(repo, default_branch, tmp)
        ledger, found = load_ledger(path)
    if not found:
        print("merge-evidence: no earlier ledger found; starting an empty one")
    now = _now()
    open_prs = set()
    for snap in collect(repo, bot_login, os.environ.get("WC_ACTIONS_TOKEN") or None, default_branch,
                        final_prefix, spec_prefix):
        open_prs.add(snap["number"])
        _defer_backstop(snap)
        # Each record carries the time its own snapshot was read, never the
        # run's start, so a PR merged mid-run is never "recorded" from
        # evidence read after its merge.
        # A record that breaks the VerdictRecord shape fails the run before
        # it reaches the ledger (RecordError).
        record = validate_record(evaluate(snap, bot_login, snap.get("read_at") or _now(), final_prefix,
                                          spec_prefix, default_branch))
        if record["kind"] == "board-fix":
            # The board loop's own measurement, as its readiness report on
            # the PR recorded it; the audit replay reads it back (#1528).
            # The record's conditions keep the deferred backstop above.
            record["backstop"] = recorded_backstop(snap.get("comments"), bot_login)
        replace_record(ledger, record)
    states = {}
    for pr in sorted({r["pr"] for r in ledger["records"].values()} - open_prs):
        try:
            states[pr] = _pr_state(repo, pr)
        except (subprocess.CalledProcessError, ValueError) as exc:
            print("merge-evidence: could not read PR #{0}: {1}; keeping its records".format(pr, exc))
    for key in prune(ledger, states, now):
        print("merge-evidence: pruned {0}".format(key))
    stamp_ledger(ledger, now, run_id)
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(ledger, fh, sort_keys=True, indent=1)
    return ledger


def _rest_rollup(repo, sha):
    """Every check run (all attempts, `filter=all`) and every commit status
    ever set on the head (the full statuses history, not the combined
    latest-per-context status), in the rollup shape the reused evaluators
    read, each with its times. cut_rollup() picks what stood at the merge."""
    runs = _gh_ok(["api", "repos/{0}/actions/runs?head_sha={1}&per_page=100".format(repo, sha), "--paginate",
                   "--jq", ".workflow_runs[] | {check_suite_id, name} | tojson"])
    suites = {item["check_suite_id"]: item["name"] for item in wc_json_lines.parse(runs)}
    rollup = []
    for c in wc_json_lines.parse(_gh_ok(
            ["api", "repos/{0}/commits/{1}/check-runs?filter=all&per_page=100".format(repo, sha), "--paginate",
             "--jq", ".check_runs[] | tojson"])):
        rollup.append({"name": c.get("name"), "status": (c.get("status") or "").upper(),
                       "conclusion": (c.get("conclusion") or "").upper(),
                       "completedAt": c.get("completed_at"), "startedAt": c.get("started_at"),
                       "detailsUrl": c.get("details_url") or "",
                       "workflowName": suites.get((c.get("check_suite") or {}).get("id"), "")})
    for s in wc_json_lines.parse(_gh_ok(
            ["api", "repos/{0}/commits/{1}/statuses?per_page=100".format(repo, sha), "--paginate",
             "--jq", ".[] | tojson"])):
        rollup.append({"context": s.get("context"), "state": (s.get("state") or "").upper(),
                       "startedAt": s.get("created_at")})
    return rollup


def _merged_snapshot(repo, pull, bot_login, actions_token, final_prefix="spec/", spec_prefix="spec-draft/",
                     base_branch=None, evidence=None):
    """A merged PR's snapshot at its last head, from REST, shaped as
    fetch_snapshot() shapes an open one. `evidence(number)` reads an evidence
    issue's comments (default: afresh each time)."""
    evidence = evidence or (lambda number: _issue_comments(repo, number))
    number, head = pull["number"], pull["head"]["sha"]
    not_read = []
    snap = {"number": number, "pr_url": pull.get("html_url") or pr_url(repo, number),
            "headRefOid": head, "headRefName": pull["head"]["ref"],
            "baseRefName": pull["base"]["ref"], "body": pull.get("body") or "",
            "author": {"login": (pull.get("user") or {}).get("login"),
                       "is_bot": (pull.get("user") or {}).get("type") == "Bot"},
            "cross_repository": (pull["head"].get("repo") or {}).get("full_name") != repo,
            "not_read": not_read, "statusCheckRollup": None}
    base = "repos/{0}/pulls/{1}".format(repo, number)
    snap["counts"] = {"files": pull.get("changed_files"), "commits": pull.get("commits"),
                      "comments": pull.get("comments"), "head_sha": head}
    snap["files"] = [file_entry(f) for f in board_merge.gh_items(base + "/files?per_page=100")]
    snap["commits"] = [{"sha": c.get("sha"), "author": ({"login": c["author"].get("login"),
                                                         "type": c["author"].get("type")} if c.get("author") else None)}
                       for c in board_merge.gh_items(base + "/commits?per_page=100")]
    snap["comments"] = _issue_comments(repo, number)
    snap["reviews"] = [{"author": {"login": (r.get("user") or {}).get("login")}, "state": r.get("state"),
                        "submittedAt": r.get("submitted_at")}
                       for r in board_merge.gh_items(base + "/reviews?per_page=100")]
    try:
        snap["statusCheckRollup"] = _rest_rollup(repo, head)
    except (subprocess.CalledProcessError, ValueError) as exc:
        not_read.append("the head's checks: {0}".format((getattr(exc, "stderr", "") or str(exc)).strip()))
    snap["verificationRun"] = None
    if board_merge.BUMP_BRANCH_RE.fullmatch(snap["headRefName"]):
        record = board_merge.latest_record_at_head(board_merge.bump_records(snap["comments"], bot_login), head)
        if record is not None:
            snap["verificationRun"] = board_merge.fetch_verification_run(repo, record, actions_token)
    kind = _assign_once(snap, bot_login, final_prefix, spec_prefix, base_branch)
    if kind == "maintainer":
        _read_shared_review_runs(repo, snap, bot_login, actions_token, not_read, as_of=pull.get("merged_at"))
        _read_text_only_proof(repo, snap, bot_login, as_of=pull.get("merged_at"),
                              merge_commit=pull.get("merge_commit_sha") or "")
    issue = linked_issue(kind, snap, repo)
    snap["issue_comments"] = snap["labels"] = snap["label_events"] = None
    if issue is not None:
        try:
            snap["issue_comments"] = evidence(issue)
            if kind == "final":
                snap["label_events"] = [{"name": (e.get("label") or {}).get("name"), "event": e.get("event"),
                                         "created_at": e.get("created_at")}
                                        for e in board_merge.gh_items(
                                            "repos/{0}/issues/{1}/events?per_page=100".format(repo, issue))
                                        if e.get("event") in ("labeled", "unlabeled")]
        except (subprocess.CalledProcessError, ValueError) as exc:
            not_read.append("evidence issue #{0}: {1}".format(issue, (getattr(exc, "stderr", "") or str(exc)).strip()))
    elif kind in ("board-fix", "final"):
        not_read.append("no evidence issue is linked from the pull request")
    return snap


def _merge_info(pull):
    """The audit entry's merge facts, from the merged pull's REST object."""
    return {"pr": pull["number"], "merged_commit": pull.get("merge_commit_sha"),
            "last_head": pull["head"]["sha"], "merged_at": pull["merged_at"],
            "merged_by": (pull.get("merged_by") or {}).get("login")}


def capture_corpus(repo, bot_login, window, default_branch="main", final_prefix="spec/", spec_prefix="spec-draft/",
                   actions_token=None):
    """The SC-003 replay corpus (maintainer only, specs/125 tasks.md T029):
    every merge into the default branch with start <= merged_at < end, its
    merge facts and its _merged_snapshot() before the as-of-merge cut. The
    kind the capture assigned is dropped, so the replay runs assign_kind()
    and cut_snapshot() itself. Never run by the workflow (FR-012)."""
    check_rate_limit()
    merges = []
    for item in _closed_pulls_since(repo, default_branch, window["start"]):
        if not item.get("merged_at") or not window["start"] <= item["merged_at"] < window["end"]:
            continue
        pull = json.loads(_gh_ok(["api", "repos/{0}/pulls/{1}".format(repo, item["number"])]))
        snap = _merged_snapshot(repo, pull, bot_login, actions_token, final_prefix, spec_prefix, default_branch)
        snap.pop("assigned_kind", None)
        merges.append({"merge": _merge_info(pull), "snapshot": snap})
    merges.sort(key=lambda m: m["merge"]["pr"])
    return {"schema": 1, "repository": repo, "bot_login": bot_login, "default_branch": default_branch,
            "window": window, "captured_at": _now(), "merges": merges}


def read_ruleset_versions(repo, token, gh_json=None):
    """FR-018: every ruleset of the repository with its change history, as
    {name: [{updated_at, ruleset}, ...]} oldest first, read with the audit's
    own Administration-read token. None when there is no token or any read
    fails, so every entry then reads `not read` and never `active`."""
    if not token:
        return None

    def default_gh_json(path):
        proc = subprocess.run(["gh", "api", path], capture_output=True, text=True, encoding="utf-8", check=True,
                              env=dict(os.environ, GH_TOKEN=token))
        return json.loads(proc.stdout)

    gh_json = gh_json or default_gh_json
    try:
        out = {}
        for item in gh_json("repos/{0}/rulesets?per_page=100".format(repo)):
            base = "repos/{0}/rulesets/{1}".format(repo, item["id"])
            versions = []
            for ver in gh_json(base + "/history?per_page=100"):
                state = (gh_json("{0}/history/{1}".format(base, ver["version_id"])) or {}).get("state") or {}
                versions.append({"updated_at": ver.get("updated_at") or "", "ruleset": state})
            versions.sort(key=lambda v: v["updated_at"])
            out[item.get("name") or str(item["id"])] = versions
        return out
    except (subprocess.CalledProcessError, ValueError, KeyError, TypeError, OSError):
        return None


def rulesets_at(versions_by_name, merged_at):
    """The rulesets as they stood at `merged_at`: each one's newest version at
    or before it (a ruleset made later is not among them). None stays None."""
    if versions_by_name is None:
        return None
    out = []
    for versions in versions_by_name.values():
        before = [v for v in versions if v["updated_at"] <= merged_at]
        if before:
            out.append(before[-1]["ruleset"])
    return out


def _head_statuses(repo, sha):
    """The head's whole commit-status history, newest first, or None."""
    try:
        return board_merge.gh_items("repos/{0}/commits/{1}/statuses?per_page=100".format(repo, sha))
    except (subprocess.CalledProcessError, ValueError):
        return None


def _evidence_reader(repo):
    """Reads each evidence issue's comments once for a whole audit: every
    board-fix merge names the same Maintenance backlog issue, whose 1,434
    comments took five seconds a merge (2026-12-28). cut_snapshot() cuts them
    at each merge's own time. A failed read is not kept."""
    kept, lock = {}, threading.Lock()

    def read(number):
        with lock:
            if number not in kept:
                kept[number] = _issue_comments(repo, number)
            return kept[number]
    return read


def parse_window_log(text):
    """Commits from `git log -z --format=%H%x00%an%x00%cn%x00%cI`. NUL cannot occur in a
    name, so a tab or U+2028 in an author or committer name no longer drops the commit."""
    fields = [f.strip("\n") for f in text.split("\0")]
    if fields and fields[-1] == "":
        fields.pop()
    return [{"sha": f[0], "author": f[1], "committer": f[2], "committed_at": f[3]}
            for f in (fields[i:i + 4] for i in range(0, len(fields) - 3, 4))]


def run_audit(repo, bot_login, default_branch, out_path, final_prefix, spec_prefix, window=None):
    """Rebuilds the whole window; `window` is supplied by a test only (FR-012)."""
    check_rate_limit()
    import tempfile
    now = _now()
    window = window or window_bounds(now)
    versions = read_ruleset_versions(repo, os.environ.get("WC_ADMIN_TOKEN") or None)
    slug = os.environ.get("STATUS_APP_SLUG") or ""
    with tempfile.TemporaryDirectory() as tmp:
        path = download_ledger(repo, default_branch, tmp)
        ledger, _found = load_ledger(path)
    token = os.environ.get("WC_ACTIONS_TOKEN") or None
    found = [p for p in _closed_pulls_since(repo, default_branch, window["start"])
             if p.get("merged_at") and window["start"] <= p["merged_at"] <= window["end"]]
    evidence = _evidence_reader(repo)

    def audited(number):
        """(the merge's facts, its audit entry), or None outside the window."""
        pull = json.loads(_gh_ok(["api", "repos/{0}/pulls/{1}".format(repo, number)]))
        if not pull.get("merged_at") or not (window["start"] <= pull["merged_at"] <= window["end"]):
            return None
        info = _merge_info(pull)
        snap = with_ledger_backstop(
            cut_snapshot(_merged_snapshot(repo, pull, bot_login, token, final_prefix, spec_prefix, default_branch,
                                          evidence),
                         pull["merged_at"]), ledger, pull["merged_at"])
        verdict = validate_record(evaluate(snap, bot_login, now, final_prefix, spec_prefix, default_branch))
        return info, build_audit_entry(info, verdict, ledger, {
            "statuses": _head_statuses(repo, info["last_head"]), "slug": slug,
            "rulesets": rulesets_at(versions, pull["merged_at"])})

    read = [r for r in wc_read_all.read_all([lambda n=item["number"]: audited(n) for item in found], AUDIT_WORKERS)
            if r is not None]
    merged, entries = [info for info, _entry in read], [entry for _info, entry in read]
    entries.sort(key=lambda e: e["merged_at"], reverse=True)
    log = _run(["git", "log", "--first-parent", "--since", window["start"],
                                                "-z", "--format=%H%x00%an%x00%cn%x00%cI", "origin/" + default_branch])
    commits = parse_window_log(log.stdout if log.returncode == 0 else "")
    if log.returncode != 0:
        raise RuntimeError("git log of the window failed: {0}".format(log.stderr.strip()))
    open_verdicts = open_verdicts_latest(repo, ledger)
    unpaired = []
    for c in unpaired_commits(commits, merged):
        paired = _belongs_to_merged_pr(repo, c["sha"])
        if paired is None:
            unpaired.append(dict(c, unchecked=True))
        elif not paired:
            unpaired.append(c)
    section = build_section(entries, unpaired, open_verdicts, window, now, ledger,
                            ruleset_events=ruleset_events(versions, window))
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(section, fh, sort_keys=True, indent=1)
    return section


def _is_open(repo, record):
    """True or False; None when the pull request's state could not be read."""
    try:
        return _pr_state(repo, record["pr"])["state"] == "open"
    except (subprocess.CalledProcessError, ValueError):
        return None


def latest_per_pr(records):
    """The newest record (by computed_at) of each pull request."""
    latest = {}
    for r in records:
        if r["pr"] not in latest or (r.get("computed_at") or "") > (latest[r["pr"]].get("computed_at") or ""):
            latest[r["pr"]] = r
    return [latest[pr] for pr in sorted(latest)]


def open_verdicts_latest(repo, ledger, is_open=None):
    """One record per open PR: its latest head; each PR's state read once.
    A PR whose state cannot be read is kept, as a copy marked incomplete
    that names what was not read (FR-005), never silently dropped."""
    is_open = is_open or _is_open
    out = []
    for record in latest_per_pr(ledger["records"].values()):
        state = is_open(repo, record)
        if state is None:
            out.append(dict(record, complete=False,
                            not_read=list(record.get("not_read") or []) + [UNREAD_STATE]))
        elif state:
            out.append(record)
    return out


def _belongs_to_merged_pr(repo, sha):
    """A rebase merge puts several commits on main; the pull request that
    produced one is told by GitHub, so a commit with a merged PR is paired.
    None when the lookup could not be read: the commit is then listed as
    could-not-be-checked, never as a direct push."""
    try:
        pulls = json.loads(_gh_ok(["api", "repos/{0}/commits/{1}/pulls".format(repo, sha)]))
    except (subprocess.CalledProcessError, ValueError):
        return None
    return any(p.get("merged_at") for p in pulls)


def _closed_pulls_since(repo, default_branch, start, read=None):
    """Closed PRs newest-updated first, paged by hand and stopped once a
    page's oldest updated_at is before `start` (a PR merged in the window was
    updated at or after its merge), so the cost does not grow with the
    repository's age."""
    read = read or (lambda page: json.loads(_gh_ok(["api", (
        "repos/{0}/pulls?state=closed&base={1}&sort=updated&direction=desc&per_page=100&page={2}"
        .format(repo, default_branch, page))])))
    # A PR updated while the list is read moves to the front, which shifts the
    # rows: one can be read twice (kept once, by number) or jump over the page
    # being read. So page 1 is read again at the end, until it holds nothing new.
    seen, page = {}, 1
    while True:
        items = read(page)
        for p in items:
            seen[p["number"]] = p
        if len(items) < 100 or min((p.get("updated_at") or "") for p in items) < start:
            break
        page += 1
    while True:
        fresh = [p for p in read(1)
                 if p["number"] not in seen or seen[p["number"]].get("updated_at") != p.get("updated_at")]
        if not fresh:
            return list(seen.values())
        for p in fresh:
            seen[p["number"]] = p


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("collect", "verdicts", "audit", "post-plan"):
        p = sub.add_parser(name)
        p.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY"))
        p.add_argument("--bot-login", default=os.environ.get("BOT_LOGIN", ""))
        p.add_argument("--default-branch", default="main")
        p.add_argument("--final-prefix", default=os.environ.get("FINAL_PREFIX") or "spec/")
        p.add_argument("--spec-prefix", default=os.environ.get("SPEC_PREFIX") or "spec-draft/")
        p.add_argument("--out", default={"verdicts": LEDGER_FILE, "audit": SECTION_FILE,
                                         "post-plan": POST_PLAN_FILE}.get(name, "-"))
    ver = sub.add_parser("verdict", help="print the fresh verdict for one PR (exit 0 pass, 1 unmet, 2 no verdict)")
    ver.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY"))
    ver.add_argument("--bot-login", default=os.environ.get("BOT_LOGIN", ""))
    # Unset: the repository's own default branch, read off the PR.
    ver.add_argument("--default-branch", default=None)
    ver.add_argument("--final-prefix", default=os.environ.get("FINAL_PREFIX") or "spec/")
    ver.add_argument("--spec-prefix", default=os.environ.get("SPEC_PREFIX") or "spec-draft/")
    ver.add_argument("--pr", type=int, required=True)
    ver.add_argument("--head", default=None)
    # The SC-003 corpus (maintainer only); its window is the replay's, never a report's.
    cap = sub.add_parser("capture", help="write the SC-003 replay corpus (maintainer only)")
    cap.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY"))
    cap.add_argument("--bot-login", required=True)
    cap.add_argument("--default-branch", default="main")
    cap.add_argument("--start", required=True)
    cap.add_argument("--end", required=True)
    cap.add_argument("--out", required=True)
    args = parser.parse_args(argv)
    if not args.repo:
        parser.error("--repo or GITHUB_REPOSITORY is required")
    if args.command == "verdict":
        # A board-fix PR's backstop is the readiness job's measurement as
        # its report recorded it, the one the ledger keeps (#1528); none
        # recorded, or one taken at another head, is no pass.
        result = fresh_verdict(args.repo, args.pr, args.bot_login, args.default_branch, args.final_prefix,
                               args.spec_prefix, os.environ.get("WC_ACTIONS_TOKEN") or None, args.head,
                               backstop=RECORDED_BACKSTOP)
        print(json.dumps(result, sort_keys=True))
        print("merge verdict for #{0}: {1}{2}".format(args.pr, result["outcome"],
                                                      " ({0})".format(result["reason"]) if result["reason"] else ""))
        return {"pass": 0, "unmet": 1}.get(result["outcome"], 2)
    if args.command == "capture":
        doc = capture_corpus(args.repo, args.bot_login, {"start": args.start, "end": args.end}, args.default_branch,
                             actions_token=os.environ.get("WC_ACTIONS_TOKEN") or None)
        with open(args.out, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(doc, fh, sort_keys=True, indent=1, ensure_ascii=False)
            fh.write("\n")
        print("wrote {0}: {1} merges".format(args.out, len(doc["merges"])))
    elif args.command == "collect":
        json.dump(collect(args.repo, args.bot_login, os.environ.get("WC_ACTIONS_TOKEN") or None,
                          args.default_branch, args.final_prefix, args.spec_prefix), sys.stdout)
    elif args.command == "post-plan":
        build_post_plan(args.repo, args.bot_login, args.default_branch, args.out, args.final_prefix,
                        args.spec_prefix, os.environ.get("WC_ACTIONS_TOKEN") or None)
    elif args.command == "verdicts":
        run_verdicts(args.repo, args.bot_login, args.default_branch, args.out, args.final_prefix,
                     args.spec_prefix, os.environ.get("GITHUB_RUN_ID"))
    else:
        # No window argument exists: the report never supplies its own (FR-012).
        try:
            run_audit(args.repo, args.bot_login, args.default_branch, args.out, args.final_prefix, args.spec_prefix)
        except Exception as exc:  # noqa: BLE001 -- name any failure on the run page, then fail as before
            detail = (exc.stderr if isinstance(exc, subprocess.CalledProcessError) and exc.stderr else str(exc))
            first = " ".join(str(detail).split())[:500] or "no message"
            print("::error title=merge evidence audit failed::{0}: {1}".format(type(exc).__name__, first))
            raise
    return 0


if __name__ == "__main__":
    sys.exit(main())

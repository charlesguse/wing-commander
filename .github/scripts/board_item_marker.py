#!/usr/bin/env python3
"""Board item marker read/write (specs/057-autonomous-board-loop,
contracts/board-item-marker.md, data-model.md "Board Item Marker",
research.md D21).

The marker is a fast path only: every field it supplies MUST be re-derived
from live GitHub state before any durable action is taken (FR-054). This
module only reads/writes the marker's own HTML-comment shape -- it never
decides whether a re-derivation contradicts it.

Only a marker on a comment the loop's own GitHub App posted is read
(is_loop_marker_author(), issue #555). Anyone can comment on a public
repository's issue, so a marker in any other comment is ignored.

Within one such comment only the LAST marker counts (last_marker_match(),
issue #580). The loop's comments embed agent text (a triage proposal, a
review finding title) and always end with write_marker()'s own output, so
a marker-shaped string in the agent text always comes before the real one.
"""
import argparse
import json
import os
import re
import subprocess
import sys

def marker_regexes(name):
    """Builds the (marker_re, open_re) pair for a marker named `name`,
    embedded as an HTML comment `<!-- <name>: {...} -->` in one of this
    App's own issue comments. This module's own MARKER_RE/MARKER_OPEN_RE
    (the board item marker) are `marker_regexes("wing-commander-board-item")`;
    a second marker shape (spec 062's lifecycle review gate state,
    wc_lifecycle_review_marker.py) is this function's second caller,
    reusing find_latest_marker() below rather than re-deriving the same
    "latest bot comment, last opener wins" algorithm a second time
    (CLAUDE.md's single-home rule)."""
    marker_re = re.compile(
        r"<!--\s*" + re.escape(name) + r":\s*(\{.*?\})\s*-->", re.DOTALL)
    open_re = re.compile(r"<!--\s*" + re.escape(name) + r":")
    return marker_re, open_re


MARKER_RE, MARKER_OPEN_RE = marker_regexes("wing-commander-board-item")


def marker_json(payload):
    """`payload` as JSON safe inside an HTML-comment marker: `<` and `>`
    are written as \\u003c/\\u003e (json.loads reads them back), so a
    string field carrying `-->` or `<!--` can neither close the marker
    early nor open a second one."""
    return json.dumps(payload, sort_keys=True).replace("<", "\\u003c").replace(">", "\\u003e")


def render_marker(name, payload):
    """The marker `<!-- <name>: <marker_json(payload)> -->` that
    marker_regexes(name) reads back: the one writer of the wrapper."""
    return "<!-- {0}: {1} -->".format(name, marker_json(payload))


def last_marker_match(body, marker_re=MARKER_RE, open_re=MARKER_OPEN_RE):
    """The marker_re match that starts at the LAST marker opener in `body`,
    or None (issue #580). The one rule every marker reader uses.

    Not the first match: agent text earlier in the same bot comment could
    carry a marker of its own. Not simply the last of marker_re.finditer()
    either: an unclosed opener in the agent text would make the lazy match
    run on into the real marker and swallow it. write_marker()'s output is
    always the end of the loop's comment, so its opener is the last one."""
    body = body or ""
    start = None
    for opener in open_re.finditer(body):
        start = opener.start()
    if start is None:
        return None
    return marker_re.match(body, start)


def read_marker_payload(body, marker_re=MARKER_RE, open_re=MARKER_OPEN_RE):
    """The dict last_marker_match() finds in `body`, or None when there is
    no marker, its JSON does not parse, or it is not an object."""
    match = last_marker_match(body, marker_re, open_re)
    if not match:
        return None
    try:
        payload = json.loads(match.group(1))
    except ValueError:
        return None
    return payload if isinstance(payload, dict) else None


def app_slug(login):
    """`app/<slug>`, `<slug>[bot]` and `<slug>` name the same App across the
    REST and `gh pr view` shapes. The App-login rule's one home: board_merge
    and board_roadmap both import it from here, a stdlib-only module, so
    pr-conversation's Roadmap step never loads board_merge's PyYAML import
    graph in an adopter's image (code review of #1481, pass 3)."""
    login = (login or "").strip()
    if login.startswith("app/"):
        login = login[len("app/"):]
    if login.endswith("[bot]"):
        login = login[:-len("[bot]")]
    return login.lower()


def is_loop_marker_author(comment, bot_login):
    """True when `comment` was posted by the board loop's own GitHub App:
    `user.type == "Bot"` AND `user.login == bot_login` (the caller's
    `<app-slug>[bot]`, from wing-commander-context's `bot-slug` output).
    An empty/missing bot_login matches nothing. The one author predicate
    for what the loop reads back from its own comments: the board item
    marker (read_marker*, issue #555) and the stop check's `**Run:**`
    announcement (board_stop_check.find_stop_request(), issue #547)."""
    user = comment.get("user") or {}
    return bool(bot_login) and user.get("type") == "Bot" and user.get("login") == bot_login


def loop_branch_pattern(issue_number=None):
    """The one home of the fix job's branch shape: `fix/<issue>-<slug>`, the
    slug being the title lowercased, reduced to [a-z0-9-] and cut to 40
    characters (or `issue`). `issue_number` None matches any issue number
    (board_merge.FIX_BRANCH_RE); a number pins it (is_loop_branch)."""
    issue = r"\d+" if issue_number is None else str(int(issue_number))
    return r"fix/{0}-[a-z0-9-]{{1,40}}".format(issue)


def is_loop_branch(branch, issue_number):
    """True when `branch` is a name the fix job cuts for `issue_number`
    (shape: loop_branch_pattern). The resume step adopts a marker's branch
    only when this holds (issue #555)."""
    if not branch or not str(issue_number).isdigit():
        return False
    return re.fullmatch(loop_branch_pattern(issue_number), branch) is not None


# specs/121-board-backlog-line-items (research.md D5/D7): the canonical
# statement of how a board-loop job works a Maintenance backlog line rather
# than an issue. The select job's `line-id` output reaches every later job
# as BOARD_LINE_ID (job-level env). Set, it makes this module's issue-path
# readers read only the markers keyed to that line, every marker written
# carry it, and the stall rule hold the line (an annotation through
# board_backlog_edit) where it would add board:stalled to the item issue --
# the backlog issue is never labelled (FR-014, FR-017). Unset or empty --
# every issue item, and every run while the feature is dark -- nothing here
# behaves differently (FR-020). Other sites point here: -- see
# board_item_marker.current_line_id().
LINE_ENV = "BOARD_LINE_ID"


def current_line_id():
    """The backlog line id this job works (BOARD_LINE_ID), or None."""
    return (os.environ.get(LINE_ENV) or "").strip() or None


def _keep_marker(marker, include_line):
    """Whether an issue-path reader keeps `marker`: a line job keeps only
    its own line's markers; an issue job skips every line marker."""
    if include_line:
        return True
    line_id = current_line_id()
    if line_id:
        return isinstance(marker, dict) and marker.get("line") == line_id
    return not is_line_marker(marker)


def is_line_branch(branch, issue_number, line_id):
    """True when `branch` is exactly the fix branch for backlog line
    `line_id` on `issue_number` (board_backlog_lines.branch_for()), the
    line's counterpart of is_loop_branch(): every line lives on the one
    backlog issue, so its slug alone cannot tell two lines apart (FR-007)."""
    return bool(branch) and bool(line_id) and branch == "fix/{0}-{1}".format(issue_number, line_id)


def find_latest_marker(issue_comments, bot_login, marker_re=MARKER_RE, open_re=MARKER_OPEN_RE,
                       skip_line=False):
    """issue_comments: a list of {"created_at": "...", "body": "...",
    "user": {"login": "...", "type": "..."}} dicts (an issue's own
    comments, any order). bot_login: the loop's own App login
    (`<slug>[bot]`); required. Returns (created_at, marker) for the most
    recent well-formed marker of the (marker_re, open_re) shape
    (marker_regexes()) in a comment that is_loop_marker_author() accepts --
    each comment's last_marker_match(), never an earlier marker in the same
    comment -- or None when no such comment carries one, or the newest one
    is not valid JSON (missing/unparsable marker -- degrade to None, never
    raise; the caller falls back to live GitHub state per FR-054).

    read_marker_with_timestamp() below is this function specialized to
    this module's own MARKER_RE/MARKER_OPEN_RE (the board item marker);
    wc_lifecycle_review_marker.py calls this function directly with its
    own marker_regexes() pair (spec 062's review_gate state) rather than
    re-deriving the same "latest bot comment, last opener wins" loop."""
    dated_matches = []
    for comment in issue_comments or []:
        if not is_loop_marker_author(comment, bot_login):
            continue
        body = comment.get("body") or ""
        match = last_marker_match(body, marker_re, open_re)
        if not match:
            continue
        if skip_line:
            try:
                if not _keep_marker(json.loads(match.group(1)), False):
                    continue
            except ValueError:
                if current_line_id():
                    continue  # an unparsable marker names no line
                pass
        dated_matches.append((comment.get("created_at") or "", match.group(1)))
    if not dated_matches:
        return None
    dated_matches.sort(key=lambda pair: pair[0])
    created_at, raw = dated_matches[-1]
    try:
        marker = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(marker, dict):
        return None
    return created_at, marker


def read_marker_with_timestamp(issue_comments, bot_login):
    """As find_latest_marker(), specialized to this module's own board-item
    marker shape (MARKER_RE/MARKER_OPEN_RE). Issue-path reader: a marker
    carrying a backlog `line` id is ignored (specs/121, is_line_marker())."""
    return find_latest_marker(issue_comments, bot_login, skip_line=True)


def find_markers_matching(issue_comments, bot_login, predicate,
                          marker_re=MARKER_RE, open_re=MARKER_OPEN_RE, include_line=False):
    """Every loop-authored marker satisfying `predicate(marker_dict)`, as
    (created_at, marker) pairs, oldest first: each comment's own last
    marker, unparsable ones skipped. find_latest_marker_matching() is the
    newest of these; a caller that needs every match (an issue disposed as
    a duplicate, reopened and disposed again names two spec-requests,
    #874) reads the whole list."""
    dated_matches = []
    for comment in issue_comments or []:
        if not is_loop_marker_author(comment, bot_login):
            continue
        marker = read_marker_payload(comment.get("body") or "", marker_re, open_re)
        if marker is None or not predicate(marker):
            continue
        if not _keep_marker(marker, include_line):
            continue  # a backlog-line marker is not an issue marker (specs/121)
        dated_matches.append((comment.get("created_at") or "", marker))
    dated_matches.sort(key=lambda pair: pair[0])
    return dated_matches


def find_latest_marker_matching(issue_comments, bot_login, predicate,
                                marker_re=MARKER_RE, open_re=MARKER_OPEN_RE, include_line=False):
    """As find_latest_marker(), but returns the newest loop-authored marker
    satisfying `predicate(marker_dict)`, scanning every comment rather than
    stopping at the single overall-newest one -- a later marker of a
    different shape must never hide an earlier one a caller still needs
    (spec 108 maintainer review, fold leg-0: board_eligibility's
    re-admission carve-out needs the newest step=="duplicate" marker even
    once a later route/fix marker becomes the issue's overall-newest).
    Comments whose own marker is unparsable are skipped rather than
    aborting the whole scan -- unlike find_latest_marker(), there is no
    "trust the single newest, even if unparsable" contract to preserve
    here. Returns (created_at, marker) or None."""
    dated_matches = find_markers_matching(issue_comments, bot_login, predicate,
                                          marker_re, open_re, include_line)
    return dated_matches[-1] if dated_matches else None


def same_not_ready_comment_id(issue_comments, bot_login, pr_number, head_sha, unmet_reason):
    """specs/093-not-ready-board-release FR-009: the id of the comment that
    carries the newest loop marker when that marker records a not-ready
    outcome for the same PR, head SHA and unmet condition (its own pr/
    nr_head_sha/nr_reason, never the comment's prose), else None. The
    readiness report edits that comment in place instead of posting a
    duplicate."""
    pair = read_marker_with_timestamp(issue_comments, bot_login)
    if pair is None:
        return None
    created_at, marker = pair
    if not (marker.get("step") == "readiness" and marker.get("pr") == pr_number
            and marker.get("nr_head_sha") == head_sha and marker.get("nr_reason") == unmet_reason):
        return None
    # The comment that carries THIS marker: same timestamp is not enough
    # (two loop comments can share a second).
    for comment in issue_comments or []:
        if not (is_loop_marker_author(comment, bot_login) and comment.get("created_at") == created_at
                and str(comment.get("id") or "").isdigit()):
            continue
        match = last_marker_match(comment.get("body") or "")
        try:
            carried = json.loads(match.group(1)) if match else None
        except ValueError:
            carried = None
        if carried == marker:
            return int(comment["id"])
    return None


def directed_carry(issue_comments, bot_login):
    """A directed review/readiness run's view of the issue's newest marker:
    the PR it names and the not-ready count a directed review carries
    forward (specs/093-not-ready-board-release), as select does for an
    ordinary run. Returns {"pr", "nr_count"}; "" / 0 when absent."""
    marker = read_marker(issue_comments, bot_login) or {}
    return {"pr": marker.get("pr") or "", "nr_count": marker.get("nr_count") or 0}


def carried_round(issue_comments, bot_login):
    """The review round a merged or handed-over marker carries
    (`--carry-round-from`, spec 115): the round of the newest well-formed
    loop marker, skipping a newer one that is unparsable or names no int
    round (#889, found by the code review of #1059). read_marker() trusts
    the single newest marker and returns None for an unparsable one, so
    the round fell back to 0 and a re-admitted item got its review round
    budget back. 0 only when no well-formed marker carries a round."""
    pair = find_latest_marker_matching(
        issue_comments, bot_login,
        lambda marker: isinstance(marker.get("round"), int) and not isinstance(marker.get("round"), bool))
    return pair[1]["round"] if pair else 0


# specs/144-exact-head-evidence C5: the `nr_cleared_by` value for a hold the
# live head's move lifted, rather than a person (board_eligibility re-exports
# it for hold_cleared_by()).
HEAD_MOVED_CLEARER = "head-moved"


def carried_not_ready(issue_comments, bot_login, live_head=None):
    """specs/144-exact-head-evidence FR-008/C5: the durable not-ready record
    the newest loop marker holds unresolved, as `{"nr_head_sha", "nr_class",
    "nr_count"}` for a readiness-step marker to carry unchanged -- so a
    directed converged review never drops a hold it did not resolve. {}
    when there is none: no marker, a `self-clearing` record (a directed
    review clears only those), or a record already cleared for its own head.
    A clearing recorded for another head (`nr_cleared_head_sha` differing
    from `nr_head_sha`) never covers this record.

    With `live_head` (the head the directed review covered) differing from
    the record's head, the move lifted the hold (C5): the answer is the
    clearing instead, `{"nr_cleared_head_sha", "nr_cleared_by"}`, so a hold
    a resumed review lifted but never recorded clearing for (it stalled or
    found issues) is not carried again (round 4)."""
    # The newest readiness-step marker, or the newest marker that holds an
    # nr_* record: an intervening marker of another step without one (e.g.
    # a stalled marker) must not hide an unresolved durable hold (round 3),
    # but a later readiness marker without one (a converged review after
    # the hold lifted) ends the scan -- its record is resolved (round 4).
    pair = find_latest_marker_matching(
        issue_comments, bot_login,
        lambda m: m.get("step") == "readiness" or any(
            isinstance(m.get(k), str) and bool(m.get(k))
            for k in ("nr_head_sha", "nr_cleared_head_sha")))
    marker = pair[1] if pair else {}
    head = marker.get("nr_head_sha")
    if marker.get("nr_class") != "durable" or not isinstance(head, str) or not head:
        return {}
    if marker.get("nr_cleared_head_sha") == head:
        return {}
    if isinstance(live_head, str) and live_head and live_head.lower() != head.lower():
        return {"nr_cleared_head_sha": head, "nr_cleared_by": HEAD_MOVED_CLEARER}
    count = marker.get("nr_count")
    return {"nr_head_sha": head, "nr_class": "durable",
            "nr_count": count if isinstance(count, int) and not isinstance(count, bool) else 0}


def read_marker(issue_comments, bot_login):
    """As read_marker_with_timestamp(), returning only the marker dict (or
    None)."""
    pair = read_marker_with_timestamp(issue_comments, bot_login)
    return pair[1] if pair else None


def write_marker(step, round, pr, branch, base_sha, spec_request=None,
                 outcome_reason=None, recovery_attempted=False,
                 nr_count=None, nr_head_sha=None, nr_class=None, nr_reason=None,
                 merge_sha=None, line=None, nr_cleared_head_sha=None, nr_cleared_by=None):
    """Renders the run announcement plus the HTML-comment marker line.
    Appended to the loop's own human-legible status comment -- never the
    comment's only content (FR-044) -- by the caller.

    Every call carries a `**Run:** <url>` line (research.md D17,
    contracts/board-loop-workflow.md's stop procedure, spec 057 T051): the
    same shape pr-conversation.yml's own announcements already use, so the
    stop procedure's scan (`test("\\*\\*Run:\\*\\*")`, newest-first,
    skipping this run's own announcement by GITHUB_RUN_ID) finds this
    comment without a second announcement convention. GITHUB_SERVER_URL/
    GITHUB_REPOSITORY/GITHUB_RUN_ID are ambient in every Actions step, so
    every existing write_marker() call site gets this for free.

    `spec_request` (spec 108, data-model.md "Board Item Marker"): the
    linked spec-request issue number, included only when not None -- the
    one caller is the duplicate-disposition write (`step="duplicate"`);
    every other existing call site omits it.

    `outcome_reason`/`recovery_attempted` (spec 096, research.md D4) are
    included unconditionally so every pre-feature positional call site
    keeps working and its marker simply carries
    `"outcome_reason": null, "recovery_attempted": false` alongside the
    five existing keys.

    nr_count/nr_head_sha/nr_class/nr_reason (specs/093-not-ready-board-release,
    contracts/not-ready-hold.md): the not-ready record, meaningful only on
    a `readiness` marker (and, for the threshold handover only, a
    `stalled` marker's `nr_head_sha`, D7). Each is serialized only when not
    None -- an absent field, not a null-valued one, so every marker that
    carries no not-ready record keeps its existing shape.

    merge_sha (spec 115): the squash commit on main, meaningful only on a
    `merged` marker; serialized only when not None, like the fields above."""
    payload_dict = {"step": step, "round": round, "pr": pr, "branch": branch,
                    "base_sha": base_sha, "outcome_reason": outcome_reason,
                    "recovery_attempted": recovery_attempted}
    if spec_request is not None:
        payload_dict["spec_request"] = spec_request
    if nr_count is not None:
        payload_dict["nr_count"] = nr_count
    if nr_head_sha is not None:
        payload_dict["nr_head_sha"] = nr_head_sha
    if nr_class is not None:
        payload_dict["nr_class"] = nr_class
    if nr_reason is not None:
        payload_dict["nr_reason"] = nr_reason
    if merge_sha is not None:
        payload_dict["merge_sha"] = merge_sha
    # specs/144-exact-head-evidence C5: a hold's resolution -- the head it
    # was measured at and who cleared it. Both or neither.
    if nr_cleared_head_sha is not None and nr_cleared_by is not None:
        payload_dict["nr_cleared_head_sha"] = nr_cleared_head_sha
        payload_dict["nr_cleared_by"] = nr_cleared_by
    # specs/121-board-backlog-line-items: the backlog line id a marker belongs
    # to; issue-path readers skip markers carrying it (is_line_marker()).
    if line is None:
        line = current_line_id()
    if line is not None:
        payload_dict["line"] = line
    payload = json.dumps(payload_dict, sort_keys=True)
    marker = "<!-- wing-commander-board-item: {0} -->".format(payload)

    server_url = os.environ.get("GITHUB_SERVER_URL")
    repository = os.environ.get("GITHUB_REPOSITORY")
    run_id = os.environ.get("GITHUB_RUN_ID")
    if server_url and repository and run_id:
        run_url = "{0}/{1}/actions/runs/{2}".format(server_url, repository, run_id)
        return "**Run:** {0}\n\n{1}".format(run_url, marker)
    return marker


def is_line_marker(marker):
    """True when `marker` belongs to a Maintenance backlog line (carries a
    `line` id), not to an issue; the issue path ignores such markers."""
    return isinstance(marker, dict) and bool(marker.get("line"))


STALLED_STEP = "stalled"

# specs/139-backlog-line-recovery: the let-go marker steps. A line whose
# newest loop marker is one of these is no longer the loop's: the loop
# stood down from it, its hold was released, its closed attempt was
# recovered (RECOVERED_STEP, carrying the closed PR's number), or it is
# closed. board_backlog_lines.marker_class() is the one reader.
RECOVERED_STEP = "recovered"
LET_GO_STEPS = ("stood-down", "released", RECOVERED_STEP, "closed")

# spec 115: the hidden marker the auto-update stage's act job posts on its
# upgrade PR once per verification; board_merge.py reads it back (bot-authored
# comments only) as the bump PR's verification evidence, which the merge
# evidence audit reports. Only the owner merges a bump PR.
BUMP_VERIFICATION_MARKER = "wc-bump-verification"


def render_bump_verification(head_sha, tier, result, run_id):
    """The comment body for one BumpVerificationRecord (data-model.md). It is
    the whole record: board_merge.bump_records() counts a marker only in a
    comment that is exactly this body."""
    payload = json.dumps({"head_sha": head_sha, "tier": tier, "result": result,
                          "run_id": str(run_id)}, sort_keys=True)
    return ("Spec Kit upgrade verification ({0}): {1} on {2}.\n\n"
            "<!-- {3}: {4} -->".format(tier, result, head_sha, BUMP_VERIFICATION_MARKER, payload))


# Any review-round verdict line naming a PR: converged, budget-spent,
# inconclusive, or a pushed follow-up. Only the newest of these for a PR
# decides clause 2b, so a later inconclusive or budget-spent verdict on a
# head an earlier round converged on is never read as "reviewed clean".
_REVIEW_VERDICT_RE = re.compile(r"Review round[^\n]*?PR #(\d+)")

# The whole comment the review job's "Post the converged/stalled outcome
# and marker" step posts on a converged round, and nothing else (#889,
# found by the code review of #1059): the verdict sentence opens the body,
# then the optional `**Run:**` line and write_marker()'s own board item
# marker end it. A converged-shaped sentence anywhere else in a loop
# comment (quoted agent text, a finding title) is not a converged verdict,
# as board_merge.bump_records() counts a bump record only as its whole
# rendered comment.
_REVIEW_CONVERGED_RE = re.compile(
    r"Review round \d+ converged -- zero open in-scope findings on PR #(\d+) "
    r"\(head ([0-9a-f]{7,40})\)\. Proceeding to readiness\.\n\n"
    r"(?:\*\*Run:\*\* \S+\n\n)?"
    r"<!-- wing-commander-board-item: \{[^\n]*\} -->\n?")


def _converged_review_head(body, pr_number):
    """The head commit SHA a review round's *converged* verdict comment
    recorded for `pr_number` in `body`, or None (contracts/resume-
    recovery.md clause 2b, FR-006b). Deliberately matches ONLY the
    converged wording the review job's "Post the converged/stalled
    outcome and marker" step posts -- never the inconclusive parse-failed
    or malformed-findings wording (which shares the same generic "Review
    round N on PR #P" prefix but names no verdict), and never the
    budget-spent wording either: a spent budget means review never
    finished clearing the PR's findings, so it must not be treated as a
    baseline a later, unmoved head could satisfy (maintainer review of
    #885: that bug reported a budget-spent stall READY once its head
    stopped moving, with in-scope findings still open, breaking FR-006b/
    SC-004). Both of those inconclusive verdicts fall through to
    head_moved_since_last_review()'s own "no converged head resolvable"
    default of True, exactly like finding no resolved comment at all."""
    match = _REVIEW_CONVERGED_RE.fullmatch(body or "")
    if match and match.group(1) == str(pr_number):
        return match.group(2)
    return None


def last_converged_review_head(pr_number, comments, bot_login):
    """The head SHA the loop's own newest review-round verdict comment for
    `pr_number` recorded as *converged*, or None when the newest verdict is
    not a converged one or there is none (see _converged_review_head()).
    `comments` is the REST per-issue comments array. The pure half of
    head_moved_since_last_review(), shared with board_merge.decide(),
    which binds review convergence to the head it merges."""
    newest_body = None
    latest_created_at = None
    for comment in comments or []:
        if not is_loop_marker_author(comment, bot_login):
            continue
        body = comment.get("body") or ""
        verdict = _REVIEW_VERDICT_RE.search(body)
        if verdict is None or verdict.group(1) != str(pr_number):
            continue
        created_at = comment.get("created_at") or ""
        if latest_created_at is None or created_at > latest_created_at:
            latest_created_at = created_at
            newest_body = body
    # Only the newest review verdict for this PR counts: a converged round
    # followed by a budget-spent or inconclusive one is not reviewed clean.
    return _converged_review_head(newest_body, pr_number)


def head_moved_since_last_review(pr_number, comments, bot_login, run=None):
    """FR-006/FR-006b, contracts/resume-recovery.md clause 2b: whether
    `pr_number`'s live head commit differs from the SHA the loop's own
    most recent *converged* review-round verdict comment recorded for
    that PR -- never a budget-spent or inconclusive verdict, neither of
    which establishes a head reviewed clean (see _converged_review_head()
    above). `comments` is the resume step's own already-fetched flat
    per-issue comments array (read_marker()'s own argument shape), not the
    earlier select step's comments_by_issue map -- a different step's own
    file.

    Returns True (moved -- the safe default, forcing a fresh `review`)
    when no converged verdict comment names this PR, or when the live
    `gh pr view` lookup fails or its output cannot be read (both failures
    are reported to stderr -- distinct from the silent "no converged
    verdict" case above, so a run's log does not read the same for "never
    reviewed" and "the live lookup broke"); False only when the PR's live
    head SHA is exactly the SHA the converged comment recorded (nothing
    reviewed has changed).

    The single shared computation this rule needs (CLAUDE.md "shared logic
    has exactly one home") -- spec 093's own FR-007, when it reaches its
    plan stage, calls this function rather than deriving a second one."""
    run = run or subprocess.run
    reviewed_sha = last_converged_review_head(pr_number, comments, bot_login)
    if reviewed_sha is None:
        return True
    repository = os.environ.get("GITHUB_REPOSITORY")
    cmd = ["gh", "pr", "view", str(pr_number)]
    if repository:
        cmd += ["-R", repository]
    cmd += ["--json", "headRefOid"]
    try:
        proc = run(cmd, capture_output=True, text=True)
    except OSError as exc:
        print("::warning::head_moved_since_last_review: gh pr view #{0} raised {1} -- "
              "treating the head as moved (FR-006b safe default).".format(pr_number, exc),
              file=sys.stderr)
        return True
    if proc.returncode != 0:
        print("::warning::head_moved_since_last_review: gh pr view #{0} failed (rc={1}): {2} -- "
              "treating the head as moved (FR-006b safe default).".format(
                  pr_number, proc.returncode, (proc.stderr or "").strip()),
              file=sys.stderr)
        return True
    try:
        head_sha = json.loads(proc.stdout).get("headRefOid")
    except ValueError:
        print("::warning::head_moved_since_last_review: gh pr view #{0} returned unparsable JSON -- "
              "treating the head as moved (FR-006b safe default).".format(pr_number),
              file=sys.stderr)
        return True
    if not head_sha:
        return True
    return head_sha != reviewed_sha


def record_stall_summary(issue_number, from_step):
    """FR-011's one canonical $GITHUB_STEP_SUMMARY line for a successful
    stall (CLAUDE.md "shared logic has exactly one home"): every stall
    site calls this -- `--record-stall-summary --issue N --from-step
    <name>` -- right after its own `gh issue comment`/`gh issue close`
    posting the stalled marker actually succeeds, never before. Before
    this, each stall call site pasted its own copy of this
    line BEFORE that post, so a failed post still left the line's claim
    standing (maintainer review of #885)."""
    line_id = current_line_id()
    if line_id:
        # The hold went on before the marker with a generic reason; this
        # names the stall site on the line (FR-014). A failure leaves the
        # line held, only less specific, so it never fails the stall.
        _hold_line(issue_number, line_id, "board:stalled from {0}".format(from_step))
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if not path:
        return
    with open(path, "a", encoding="utf-8") as fh:
        if line_id:
            fh.write(
                "board-loop: backlog line {0} on #{1} -- stalled from {2} with the line held "
                "and a stalled marker recorded.\n".format(line_id, issue_number, from_step))
            return
        fh.write(
            "board-loop: issue #{0} -- stalled from {1} with board:stalled applied "
            "and a stalled marker recorded.\n".format(issue_number, from_step))


def add_stalled_label(issue_number, label, run=None):
    """Adds `label` (board_eligibility.STALLED_LABEL) to `issue_number`
    BEFORE a stalled marker is rendered (issue #604). Returns True on
    success; on any failure prints `::error::` to stderr and returns False,
    and main() then renders no marker at all.

    Canonical statement of the stall rule, for every board-loop.yml stall
    site (triage's hand-over, fix's gate-red, review's three stalls):
    board:stalled goes on first and a failed add fails the step, so a
    stalled marker is never posted without the label. A stalled marker
    with no board:stalled label can then only mean a maintainer removed
    the label on purpose -- the re-admission spec 057 data-model.md
    defines. Re-admission keeps the resume step's ordinary re-derivation
    from live state: review when an open board:owned PR cites the issue AND
    its head has moved since the loop's own last *converged* review
    verdict (or none is resolvable -- a budget-spent or inconclusive
    verdict never counts), readiness when it has not, otherwise a fresh
    triage (FR-006/FR-006a/FR-006b, contracts/resume-recovery-readmission.md
    folded into specs/061-marker-owned-in-flight/contracts/resume-recovery.md)
    -- head_moved_since_last_review() above is the one shared determination
    of "moved", consumed by board-loop.yml's resume step so the rule lives
    in one canonical place. Before #604 a failed add after the marker
    had already been posted looked identical to that re-admission, and
    resume walked a stalled PR straight back into review (#530 fixed the
    two breach sites; #604 moved every site here).

    `--step stalled` is refused without `--issue` and `--add-label`, so
    no site can render the marker without the add. The label is named at
    the call site (`--add-label "board:stalled"`), not only here, so the
    label-creation gate (verify-board-label-creation.py) still sees each
    job's apply. gh's own stdout (the issue URL) goes to stderr: stdout
    carries the marker alone."""
    line_id = current_line_id()
    if line_id:
        # A line is held by its annotation, never by labelling the backlog
        # issue (FR-014, FR-017) -- see current_line_id().
        return _hold_line(issue_number, line_id, "board:stalled")
    run = run or subprocess.run
    repository = os.environ.get("GITHUB_REPOSITORY")
    if not repository:
        print("::error::board_item_marker: GITHUB_REPOSITORY is unset -- cannot add {0} to issue #{1}, "
              "so no stalled marker is rendered (#604).".format(label, issue_number), file=sys.stderr)
        return False
    try:
        proc = run(["gh", "issue", "edit", str(issue_number), "-R", repository, "--add-label", label],
                   stdout=sys.stderr)
        ok = proc.returncode == 0
    except OSError as exc:
        print(exc, file=sys.stderr)
        ok = False
    if not ok:
        print("::error::board_item_marker: could not add {0} to issue #{1} -- no stalled marker is "
              "rendered, so the item is never left stalled without its label (#604).".format(
                  label, issue_number), file=sys.stderr)
    return ok


def _hold_line(issue_number, line_id, reason):
    """Holds backlog line `line_id` on `issue_number` with `reason`
    through board_backlog_edit (FR-014, FR-024). True once the hold is on
    the line; False, with `::error::` on stderr, otherwise -- a line that
    is gone, ticked or duplicated (stand down, FR-016) or a write that
    never landed (FR-015)."""
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import board_backlog_edit as bbe
    try:
        apply_fn, verify = bbe._operations("hold", line_id, reason)
        result = bbe.edit(issue_number, apply_fn, verify, fetch=bbe.gh_fetch, write=bbe.gh_write)
    except (RuntimeError, OSError) as exc:
        print(exc, file=sys.stderr)
        result = bbe.failure_of(exc)
    if result != bbe.APPLIED:
        bbe.report(issue_number, "hold", line_id, result)
        print("::error::board_item_marker: could not hold backlog line {0} on #{1} ({2}) -- no "
              "stalled marker is rendered (#604, specs/121 FR-014/FR-016).".format(
                  line_id, issue_number, result), file=sys.stderr)
        return False
    _mirror_held_answer(issue_number, line_id, bbe)
    return True


def _mirror_held_answer(issue_number, line_id, bbe):
    """specs/149 FR-005d: holding a line that carries an answered binding
    posts the App-authored line marker with held=true, so a hold token
    deleted by hand is restored to `answered` (decide_line_item()) instead of
    the line being withdrawn. Best effort: a failure here warns and the
    hold stands."""
    try:
        import board_backlog_lines as bbl
        import board_decision_answer as bda
        line = bbl.find_line(bbe.gh_fetch(issue_number), line_id)
        carried = bbl.ANSWERED_DETAIL_RE.match((line or {}).get("detail") or "")
        if not carried:
            return
        marker = bda.render_line_marker(line_id, carried.group(1), int(carried.group(2)),
                                        True, line["text"])
        proc = subprocess.run(
            ["gh", "api", "-X", "POST", "repos/{0}/issues/{1}/comments".format(
                os.environ.get("GITHUB_REPOSITORY", ""), issue_number), "-f",
             "body=Board loop: backlog line `{0}` is held with its answer kept.\n\n{1}".format(
                 line_id, marker)], capture_output=True, text=True)
        if proc.returncode != 0:
            print("::warning::board_item_marker: the held line marker for {0} could not be "
                  "posted ({1}).".format(line_id, (proc.stderr or "").strip()), file=sys.stderr)
    except (RuntimeError, OSError, ValueError) as exc:
        print("::warning::board_item_marker: the held line marker for {0} was not posted: {1}".format(
            line_id, exc), file=sys.stderr)


def _resolve_step(value):
    """Resolves the symbolic tokens `BREACH_STEP`/`AWAITING_MERGE_STEP` to
    their `board_eligibility` values; any other value passes through
    unchanged. The one place a caller's YAML names these steps -- never a
    second hardcoded copy of the literal "breach"/"awaiting-merge" string
    (contracts/marker-write-entrypoint.md, research.md D3)."""
    if value in ("BREACH_STEP", "AWAITING_MERGE_STEP"):
        from board_eligibility import AWAITING_MERGE_STEP, BREACH_STEP
        return {"BREACH_STEP": BREACH_STEP, "AWAITING_MERGE_STEP": AWAITING_MERGE_STEP}[value]
    return value


def main():
    # `python3 -I` (the board-loop.yml pristine-snapshot invocation shape)
    # excludes the script's own directory from sys.path, so _resolve_step's
    # `from board_eligibility import ...` would otherwise raise
    # ModuleNotFoundError (maintainer review of #607, fold leg-1). The
    # snapshot directory is trusted (Gate 98), so adding it back is safe.
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    parser = argparse.ArgumentParser()
    parser.add_argument("--step", default=None)
    parser.add_argument("--round", type=int, default=0)
    parser.add_argument("--pr", type=int, default=None)
    parser.add_argument("--branch", default=None)
    parser.add_argument("--base-sha", default=None)
    parser.add_argument("--issue", type=int, default=None,
                        help="with --step stalled: the issue --add-label is applied to first (#604); "
                             "with --record-stall-summary: the issue the summary line names")
    parser.add_argument("--add-label", default=None,
                        help="with --step stalled: must be board_eligibility.STALLED_LABEL (#604)")
    parser.add_argument("--record-stall-summary", action="store_true",
                        help="append FR-011's run-summary line for --issue N, naming --from-step, "
                             "instead of rendering a marker -- call this AFTER the stall site's own "
                             "stalled-marker comment has actually posted (see record_stall_summary())")
    parser.add_argument("--from-step", default=None,
                        help="with --record-stall-summary: the step name the summary line names, "
                             "e.g. 'review (round budget spent)'")
    parser.add_argument("--outcome-reason", default=None)
    parser.add_argument("--recovery-attempted", action="store_true")
    # An empty --nr-count means "no record" (a passthrough output that was
    # never set, e.g. resolve-pr-branch's default ""), never an error.
    parser.add_argument("--nr-count", type=lambda v: int(v) if v != "" else None, default=None,
                        help="specs/093-not-ready-board-release: the not-ready outcome count (FR-004(a))")
    parser.add_argument("--nr-head-sha", default=None,
                        help="specs/093-not-ready-board-release: the PR head SHA the not-ready decision was measured against")
    parser.add_argument("--nr-class", default=None,
                        help="specs/093-not-ready-board-release: 'self-clearing' or 'durable' (FR-005)")
    parser.add_argument("--nr-reason", default=None,
                        help="specs/093-not-ready-board-release: the unmet condition (FR-002), "
                             "which the FR-009 dedup compares")
    parser.add_argument("--nr-cleared-head-sha", default=None,
                        help="specs/144-exact-head-evidence: the head a resolved hold was measured at "
                             "(needs --nr-cleared-by)")
    parser.add_argument("--nr-cleared-by", default=None,
                        help="specs/144-exact-head-evidence: the person (actor login) who cleared the hold")
    parser.add_argument("--carry-nr-from", default=None, metavar="COMMENTS_JSON",
                        help="specs/144-exact-head-evidence: carry the newest marker's unresolved "
                             "durable not-ready record (nr_head_sha, nr_class, nr_count) unchanged "
                             "(needs --bot-login)")
    parser.add_argument("--live-head", default=None,
                        help="specs/144-exact-head-evidence: with --carry-nr-from, the head the "
                             "review covered; a record for another head is recorded cleared, not carried")
    parser.add_argument("--merge-sha", default=None,
                        help="spec 115: the squash commit SHA, with --step merged")
    parser.add_argument("--bump-verification", nargs=4, default=None,
                        metavar=("HEAD_SHA", "TIER", "RESULT", "RUN_ID"),
                        help="spec 115: print a wc-bump-verification comment body instead of a marker")
    parser.add_argument("--carry-round-from", default=None, metavar="COMMENTS_JSON",
                        help="spec 115: take --round from the newest marker in this issue-comments "
                             "JSON array (needs --bot-login), so a merged/handed-over marker does "
                             "not reset the review round budget")
    parser.add_argument("--line", default=None,
                        help="specs/121-board-backlog-line-items: the backlog line id this marker belongs to")
    parser.add_argument("--bot-login", default=None)
    args = parser.parse_args()
    if args.carry_round_from:
        if not args.bot_login:
            parser.error("--carry-round-from needs --bot-login")
        with open(args.carry_round_from, encoding="utf-8") as fh:
            args.round = carried_round(json.load(fh), args.bot_login)
    if args.carry_nr_from:
        if not args.bot_login:
            parser.error("--carry-nr-from needs --bot-login")
        with open(args.carry_nr_from, encoding="utf-8") as fh:
            carried = carried_not_ready(json.load(fh), args.bot_login, live_head=args.live_head)
        for key, value in carried.items():
            setattr(args, key, value)
    if (args.nr_cleared_head_sha is None) != (args.nr_cleared_by is None):
        parser.error("--nr-cleared-head-sha and --nr-cleared-by go together")
    if args.bump_verification:
        print(render_bump_verification(*args.bump_verification))
        return
    if args.record_stall_summary:
        if args.issue is None or not args.from_step:
            parser.error("--record-stall-summary needs --issue N --from-step <name>")
        record_stall_summary(args.issue, args.from_step)
        return
    if args.step is None:
        parser.error("--step is required (unless --record-stall-summary)")
    step = _resolve_step(args.step)
    if step == STALLED_STEP or args.issue is not None or args.add_label is not None:
        from board_eligibility import STALLED_LABEL
        if step != STALLED_STEP or args.issue is None or args.add_label != STALLED_LABEL:
            parser.error("--step {0} needs --issue N --add-label {1}, and those two only go with "
                         "--step {0} -- see add_stalled_label() (#604)".format(STALLED_STEP, STALLED_LABEL))
        if not add_stalled_label(args.issue, args.add_label):
            sys.exit(1)
    print(write_marker(step, args.round, args.pr, args.branch, args.base_sha,
                       outcome_reason=args.outcome_reason,
                       recovery_attempted=args.recovery_attempted,
                       nr_count=args.nr_count, nr_head_sha=args.nr_head_sha,
                       nr_class=args.nr_class, nr_reason=args.nr_reason,
                       merge_sha=args.merge_sha or None, line=args.line or None,
                       nr_cleared_head_sha=args.nr_cleared_head_sha,
                       nr_cleared_by=args.nr_cleared_by))


if __name__ == "__main__":
    main()

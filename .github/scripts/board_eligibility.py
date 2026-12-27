#!/usr/bin/env python3
"""Board loop eligibility and selection (specs/057-autonomous-board-loop,
contracts/eligibility-and-selection.md, FR-006/FR-008/FR-009/FR-010).

WHY THIS EXISTS
---------------
The board loop MUST decide, in code, which open issues it is authorized to
act on -- never by reading the issue's text (FR-008). This module is that
decision, run twice per contracts/eligibility-and-selection.md: fed real
`gh api .../issues`/`gh api .../timeline` data at runtime, and fed the
checked-in fixtures under `.github/scripts/tests/board-eligibility/` by
`verify-board-eligibility.py` at PR time.

Expected shapes
----------------
`issue`: `gh issue list --json` does not support `authorAssociation` --
only `gh issue view` does, and the runtime caller needs every open issue
at once, so it remaps `gh api repos/OWNER/REPO/issues`'s REST shape
(which carries `author_association` natively) into this, i.e.
    {"number": 1, "author": {"login": "..."},
     "authorAssociation": "OWNER" | "MEMBER" | "COLLABORATOR" | "NONE" | ...,
     "labels": [{"name": "..."}, ...],
     "state": "OPEN" | "CLOSED", "createdAt": "2026-01-01T00:00:00Z"}

`labeled_events`: the `labeled` timeline events for ONE issue, each carrying
the actor who applied the label and that actor's own association with the
repository (resolved by the runtime caller -- e.g. cross-referenced against
the repository's collaborator list / the wing-commander bot's own login --
since GitHub's timeline API does not itself carry author_association):
    {"event": "labeled", "created_at": "2026-01-01T00:00:00Z",
     "label": {"name": "..."},
     "actor": {"login": "...", "association": "OWNER" | "MEMBER" |
               "COLLABORATOR" | "NONE" | "BOT" | ...}}

`labeled_events_by_issue` (for `select()`): {issue_number: [labeled_events]}.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from board_item_marker import (  # noqa: E402
    HEAD_MOVED_CLEARER, find_latest_marker_matching, find_markers_matching,
    read_marker_with_timestamp)

MAINTAINER_ASSOCIATIONS = {"OWNER", "MEMBER", "COLLABORATOR"}

# FR-006's fixed label list: the pipeline's own filing labels, admitted
# regardless of the actor who applied them -- a bot-applied label is only
# ever eligible on THIS ground, never on "a maintainer applied it" (FR-008).
PIPELINE_LABEL_EXACT = {"pipeline-defect", "auto-release:failed", "red-main"}
# specs/140-red-main-board-handoff: the one issue red-main-handoff.yml files
# when the default branch's gate suite is confirmed red. Pipeline-applied
# (above), never a backlog line; select() ranks it right after the in-flight
# candidate (red_main_candidate()).
RED_MAIN_LABEL = "red-main"
PIPELINE_LABEL_PREFIXES = ("auto-update:", "found-by:")

STALLED_LABEL = "board:stalled"
DISPOSITION_PREFIX = "disposition:"
LIFECYCLE_PREFIXES = ("stage:", "spec:")
# The board reset of 2026-10-01: an issue carrying either label is the
# feature lifecycle's, never a board item. spec-proposal is the loop's own
# filing of spec-shaped work awaiting the owner; spec-request is the
# owner's promotion into intake, which can sit unstaged for a moment
# before intake applies stage:spec (or for as long as intake is paused).
# Without this, a maintainer adding any label to a proposal made it
# "maintainer-labeled" and the loop could route a proposal of a proposal.
LIFECYCLE_LABELS = ("spec-proposal", "spec-request")
# A pipeline stage's own self-managing tracker, never a board item, though
# its prefix is a pipeline label (PIPELINE_LABEL_PREFIXES). The auto-update
# stage finds its settle state on the one open issue carrying
# auto-update:tracking; routing it closed that issue as a duplicate and
# left the stage to adopt the routed copy (#852 -> #904, 2026-10-01). The
# upgrades that stage files under other auto-update:* labels stay eligible.
# auto-release:failed is the same shape: auto-release.yml files it, appends
# later failures to it, finds it as the one open issue with that label, and
# alone closes it -- only once every mode its record names has passed,
# re-verifying an outstanding mode on a quiet day while it stays open (#966,
# #977; _shared/auto-release-outstanding-modes.sh). Routing it to a spec
# proposal closed it as a duplicate and erased the open failure (#949 ->
# #950, #979 -> #980). It stays in PIPELINE_LABEL_EXACT (FR-006 is about who
# filed it); exclusion wins over eligibility, so the loop never triages,
# routes, fixes or closes it, and board-status.yml lists it for the owner.
SELF_MANAGED_LABELS = ("auto-update:tracking", "auto-release:failed")

# data-model.md "Step" / contracts/in-flight-detection.md: the loop's named
# steps, split by whether a PR can exist yet at that step. Pre-fix qualifies
# an in-flight candidate on the marker's step alone; fix-or-later needs its
# recorded PR to still resolve OPEN (FR-002).
#
# AWAITING_MERGE_STEP (#532) is the step readiness records when it reports
# ready and hands the PR on (spec 057: the readiness job stops at ready; for
# who merges next, see the `merge` job's header comment in board-loop.yml).
# It is a fix-or-later step -- its marker carries the PR it waits on -- so
# FIX_OR_LATER_STEPS stays the one list the select job's PR-state
# lookup pass and the resume step's step resolution read to find which
# markers name a PR worth resolving; there is no second, parallel
# "PR-bearing steps" list. Unlike the other fix-or-later steps it never
# makes its issue in-flight, and select()'s oldest-first fallback passes it
# over while its PR may still be open -- see _awaiting_merge_holds().
#
# BREACH_STEP (#530) is the step the fix job records when its post-push
# backstop breaches, BEFORE it files the spec-request. A failed create then
# leaves the item at step=breach with its PR, and resume sends it to
# readiness's forced-breach path (the retry of that one spec-request),
# never to review. Like fix/review/readiness it makes its issue in-flight
# only while its PR resolves OPEN.
AWAITING_MERGE_STEP = "awaiting-merge"
BREACH_STEP = "breach"
PRE_FIX_STEPS = frozenset({"triage", "route"})
# spec 115 (board loop self-merge): `merged` is the step the merge job records
# after a successful squash merge (the PR is MERGED, so _merged_fix_holds()
# and the prove path take it from there); `handed-over` is the step it records
# when GitHub refused the merge. A handed-over item is released exactly like an
# awaiting-merge one (_awaiting_merge_holds()), never retried every run.
MERGED_STEP = "merged"
HANDED_OVER_STEP = "handed-over"
FIX_OR_LATER_STEPS = frozenset({"fix", BREACH_STEP, "review", "readiness", AWAITING_MERGE_STEP,
                                HANDED_OVER_STEP, MERGED_STEP, "prove"})

# spec 108 (contracts/duplicate-disposition.md, data-model.md): the step
# board_duplicate_disposition.py's marker write records, and the exact
# label it applies alongside it -- the canonical registry for both
# (mirroring STALLED_LABEL/BREACH_STEP/AWAITING_MERGE_STEP's own role
# here), so board_duplicate_disposition.py imports them from this module
# rather than defining its own copy.
DUPLICATE_STEP = "duplicate"
DISPOSITION_LABEL = DISPOSITION_PREFIX + "duplicate"

TERMINAL_STEPS = frozenset({"closed", "stalled", "proven", DUPLICATE_STEP})

# Issue #555: the select job's PR lookup records an OPEN PR that is not this
# loop's own (no board:owned label, or its head in another repository) as
# this state instead of "OPEN". Such a marker never makes its issue
# in-flight, and select()'s fallback passes the issue over until the PR is
# CLOSED or merged (_unowned_open_pr_holds(); once merged it is
# UNOWNED_MERGED_PR_STATE below, never held), so the resume step's no-op
# hold for it is never re-selected every run.
UNOWNED_OPEN_PR_STATE = "OPEN_UNOWNED"
# Issue #1211: the same lookup records a MERGED PR that is not this loop's
# own as this state instead of "MERGED". Nothing would ever release such a
# hold: the displacement scan lists only board:owned merges and prove-gate
# refuses a PR that fails BOARD_PR_OWNED_JQ, so no prove marker is ever
# written for it. It is never held -- like a CLOSED PR, the item is
# admitted and the resume step's foreign-PR clause sends it to a fresh
# triage, which reads current main with the merge already on it.
UNOWNED_MERGED_PR_STATE = "MERGED_UNOWNED"
# States select's holds treat as "this PR can no longer move".
_SETTLED_PR_STATES = ("CLOSED", "MERGED", UNOWNED_MERGED_PR_STATE)

# specs/093-not-ready-board-release, contracts/not-ready-hold.md,
# spec.md Assumptions -- "Threshold value: 3 not-ready outcomes per PR", a
# value, not a mechanism (FR-004(a)).
NOT_READY_THRESHOLD = 3
# specs/144-exact-head-evidence C1: readiness's unmet class when no converged
# review covered the live head; the resume step routes it back to review.
HEAD_MOVED_CLASS = "head-moved"
NOT_READY_CLASSES = frozenset({"self-clearing", "durable", HEAD_MOVED_CLASS})


def not_ready_record(marker):
    """specs/093-not-ready-board-release FR-002/FR-011: {"pr": int,
    "head_sha": str, "class": "self-clearing"|"durable", "count": int}
    read from `marker`'s pr/nr_head_sha/nr_class/nr_count fields, or None
    when `marker` is None, its step is not "readiness", or any of the
    three nr_* fields is missing or malformed -- fail-safe: degrade to "no
    record", never guess a class or count."""
    if marker is None or marker.get("step") != "readiness":
        return None
    nr_class = marker.get("nr_class")
    if nr_class not in NOT_READY_CLASSES:
        return None
    try:
        pr = int(marker.get("pr"))
        count = int(marker.get("nr_count"))
    except (TypeError, ValueError):
        return None
    head_sha = marker.get("nr_head_sha")
    if not isinstance(head_sha, str) or not head_sha:
        return None
    return {"pr": pr, "head_sha": head_sha, "class": nr_class, "count": count}


def is_not_ready_handover(marker):
    """specs/093-not-ready-board-release D7: the threshold's own stalled
    handover marker -- the one stall marker that names a pr (with its
    nr_head_sha). select looks that PR up like a fix-or-later marker's, so
    a PR a human has taken over (board:owned removed) still holds."""
    return bool(marker and marker.get("step") == "stalled" and marker.get("pr") is not None
                and marker.get("nr_head_sha"))


def marker_names_live_pr(marker):
    """True when select must look up the PR `marker` names: a fix-or-later
    step's, or a not-ready handover's."""
    return bool(marker) and (marker.get("step") in FIX_OR_LATER_STEPS or is_not_ready_handover(marker))


def readmission_round(round_):
    """FR-007/SC-009: the round a re-admitted item resumes review at -- one
    past the marker's own, so each re-admission on a moved head spends a
    round of the continued budget. "0" when the round does not parse."""
    try:
        return str(int(round_ or "0") + 1)
    except (TypeError, ValueError):
        return "0"


def review_over_budget(round_, budget):
    """specs/144-exact-head-evidence FR-006/C4: True when a loop-started
    review would run at a round past the budget (`round > budget`), whether
    or not an earlier round converged. A round or budget that does not
    parse as an integer reads as over -- an unreadable count never buys a
    review. A directed run never reaches this check (select skips it)."""
    try:
        return int(round_) > int(budget)
    except (TypeError, ValueError):
        return True


def not_ready_handover_due(nr_count):
    """FR-004(a): True when `nr_count` has reached NOT_READY_THRESHOLD."""
    return nr_count >= NOT_READY_THRESHOLD


def _label_names(issue):
    return [(label or {}).get("name") or "" for label in issue.get("labels") or []]


def _is_pipeline_label(name):
    if name in PIPELINE_LABEL_EXACT:
        return True
    return any(name.startswith(prefix) for prefix in PIPELINE_LABEL_PREFIXES)


def _most_recent_labeled_actor_association(label_name, labeled_events):
    """The `association` field of the most recent `labeled` timeline event
    that applied `label_name`, or None if no such event is present."""
    matches = [
        event for event in labeled_events
        if event.get("event") == "labeled"
        and ((event.get("label") or {}).get("name")) == label_name
    ]
    if not matches:
        return None
    matches.sort(key=lambda event: event.get("created_at") or "")
    return (matches[-1].get("actor") or {}).get("association")


def hold_cleared_by(events, label_name=STALLED_LABEL):
    """specs/144-exact-head-evidence FR-009/C5: who resolved a durable
    not-ready hold -- the login of the actor of the most recent `unlabeled`
    event for `label_name` when that actor is a person, read from the
    issue event's own `actor` (never comment text). A bot actor, a missing
    actor or no such event is not a person's clearing: the answer is then
    HEAD_MOVED_CLEARER, the live head differing from the recorded one being
    the only thing that lifted the hold."""
    events = [e for e in events or [] if isinstance(e, dict)]
    # Only an unlabel AFTER the hold's own (latest) labeling can have
    # resolved this hold; an older one belongs to an earlier hold.
    # Ordered by position in the event list (the API returns it
    # chronologically), never by created_at, which is only second-precise: a
    # label and its removal in one second must still order correctly.
    labeled_idx = max((i for i, e in enumerate(events)
                       if e.get("event") == "labeled"
                       and ((e.get("label") or {}).get("name")) == label_name),
                      default=-1)
    matches = [
        event for i, event in enumerate(events)
        if event.get("event") == "unlabeled"
        and ((event.get("label") or {}).get("name")) == label_name
        and i > labeled_idx
    ]
    if not matches:
        return HEAD_MOVED_CLEARER
    actor = matches[-1].get("actor") or {}
    login = actor.get("login")
    if (not isinstance(login, str) or not login or actor.get("type") != "User"
            or login.endswith("[bot]")):
        return HEAD_MOVED_CLEARER
    return login


def classify_issue(issue, labeled_events):
    """Returns one of "maintainer-authored", "maintainer-labeled",
    "pipeline-labeled", "ineligible" (contracts/eligibility-and-selection.md).

    Never reads the label set alone as an allowlist (FR-008): a
    maintainer-applied label is decided from the `labeled` event's own
    actor, not from the label's mere presence.
    """
    if issue.get("authorAssociation") in MAINTAINER_ASSOCIATIONS:
        return "maintainer-authored"

    labels = _label_names(issue)

    for name in labels:
        if _is_pipeline_label(name):
            return "pipeline-labeled"

    for name in labels:
        association = _most_recent_labeled_actor_association(name, labeled_events)
        if association in MAINTAINER_ASSOCIATIONS:
            return "maintainer-labeled"

    return "ineligible"


def _find_duplicate_marker(issue, comments, bot_login):
    """The newest loop-authored marker with step == DUPLICATE_STEP among
    `issue`'s own comments, scanning every comment rather than stopping at
    the single overall-newest one -- a later route/fix/review marker
    posted after a reopen must not hide an earlier re-admission-worthy
    duplicate marker (spec 108 maintainer review, fold leg-0:
    FR-005/FR-006/FR-007, SC-005). None when `issue` does not carry
    DISPOSITION_LABEL at all (the common case, skipped without scanning
    comments) or no such marker exists."""
    if DISPOSITION_LABEL not in _label_names(issue):
        return None
    found = find_latest_marker_matching(
        comments, bot_login, lambda marker: marker.get("step") == DUPLICATE_STEP)
    return found[1] if found else None


def originating_issues_by_spec_request(comments_by_issue, bot_login):
    """{spec_request number: {"issue": originating issue number, "current":
    bool}} over EVERY loop-authored step == DUPLICATE_STEP marker on every
    issue in `comments_by_issue` (keys: issue numbers, int or str).

    Every such marker counts, not only an issue's overall-newest marker: an
    issue disposed as a duplicate of one spec-request, then reopened and
    re-routed to a second, names both, and the first spec-request's own
    closed-without-landing notice needs it too (#874). "current" is True
    only for the spec-request the issue's NEWEST duplicate marker names --
    the one the re-admission carve-out reads (_find_duplicate_marker(),
    FR-006) -- so a caller tells the issue "reopening returns the request
    to the board" only when that is true (FR-017); a superseded
    spec-request's notice belongs on the spec-request alone. Should two
    issues name one spec-request, the newest marker wins. The single home
    for this map: board-loop.yml's closed-without-landing scan calls it
    rather than scanning inline."""
    named = []
    for number, comments in comments_by_issue.items():
        try:
            issue_number = int(number)
        except (TypeError, ValueError):
            continue
        markers = find_markers_matching(
            comments, bot_login, lambda m: m.get("step") == DUPLICATE_STEP)
        for index, (created_at, marker) in enumerate(markers):
            try:
                spec_request = int(marker.get("spec_request"))
            except (TypeError, ValueError):
                continue
            named.append((created_at, spec_request, issue_number, index == len(markers) - 1))
    named.sort(key=lambda item: item[0])
    return {spec_request: {"issue": issue_number, "current": current}
            for _created_at, spec_request, issue_number, current in named}


def spec_request_numbers_to_resolve(open_issues, comments_by_issue, bot_login):
    """The distinct `spec_request` issue numbers is_excluded()'s
    re-admission carve-out needs the live state of (spec 108,
    contracts/eligibility-and-readmission-delta.md, FR-006): every OPEN
    issue carrying DISPOSITION_LABEL, resolved via _find_duplicate_marker()
    -- the same newest-duplicate-marker scan is_excluded()'s own callers
    use, never a second copy of it. This is the single home for that scan;
    the select job's step in board-loop.yml calls this instead of
    reimplementing it inline (CLAUDE.md "shared logic has exactly one
    home", maintainer review of #791, fold leg-1).

    `comments_by_issue` keys may be either the issue number or its string
    form (raw JSON object keys are always strings; callers that have
    already normalized to int keys work too)."""
    numbers = set()
    for issue in open_issues:
        if (issue.get("state") or "").upper() != "OPEN":
            continue
        number = issue.get("number")
        comments = comments_by_issue.get(number)
        if comments is None:
            comments = comments_by_issue.get(str(number)) or []
        marker = _find_duplicate_marker(issue, comments, bot_login)
        if marker is None:
            continue
        try:
            numbers.add(int(marker.get("spec_request")))
        except (TypeError, ValueError):
            continue
    return sorted(numbers)


def is_excluded(issue, spec_request_state_by_number=None, duplicate_marker=None):
    """FR-010: (True, reason) when the issue is closed, carries a settled
    disposition:* marker, carries board:stalled, or carries any stage:*/
    spec:* label, a LIFECYCLE_LABELS label or a SELF_MANAGED_LABELS label.
    (False, None) otherwise.

    spec 108 carve-out (contracts/eligibility-and-readmission-delta.md,
    FR-005/FR-006/FR-007): when the issue is OPEN and DISPOSITION_LABEL
    is the ONLY exclusion-worthy label it carries (not just any
    disposition:* match), the caller's already-resolved newest
    step==DUPLICATE_STEP marker (`duplicate_marker` --
    in_flight_candidate()/select() resolve this per issue via
    _find_duplicate_marker(), scanning every comment rather than only the
    issue's overall-newest marker: fold leg-0 found that gating on the
    overall-newest marker re-excluded a re-admitted issue the moment its
    next route/fix/review marker superseded the duplicate one, even
    though DISPOSITION_LABEL is never removed) is consulted: if it names a
    `spec_request` issue number that resolves CLOSED in
    spec_request_state_by_number, the issue is NOT excluded (re-admitted,
    and stays re-admitted for as long as DISPOSITION_LABEL persists --
    "at most once per reopen" is enforced by the reopen requiring a human,
    not by this carve-out forgetting the re-admission). Still OPEN, or
    unresolved/missing, keeps the issue excluded -- a reopen while the
    linked spec-request is still open must not re-admit it. Every OTHER
    exclusion reason (plain closed, board:stalled, any other
    disposition:* value, stage:*/spec:*) is unaffected."""
    if (issue.get("state") or "").upper() == "CLOSED":
        return True, "closed"

    labels = _label_names(issue)

    if STALLED_LABEL in labels:
        return True, STALLED_LABEL

    exclusion_labels = [
        name for name in labels
        if name.startswith(DISPOSITION_PREFIX)
        or any(name.startswith(prefix) for prefix in LIFECYCLE_PREFIXES)
        or name in LIFECYCLE_LABELS
        or name in SELF_MANAGED_LABELS
    ]
    if not exclusion_labels:
        return False, None

    if exclusion_labels == [DISPOSITION_LABEL]:
        spec_request_number = (duplicate_marker or {}).get("spec_request")
        if (spec_request_state_by_number or {}).get(spec_request_number) == "CLOSED":
            return False, None

    return True, exclusion_labels[0]


# specs/148-directed-run-exclusion FR-001/FR-003: which directed stages
# consult directed_admission(). Keys must equal board_prove.aimable_jobs
# (verify-directed-run-exclusion.py). "checked" stages stand down on an
# excluded issue; "exempt" stages carry the reason they never consult it.
DIRECTED_EXCLUSION = {
    "triage": {"mode": "checked"},
    "review": {"mode": "checked"},
    "readiness": {"mode": "checked"},
    "prove": {
        "mode": "exempt",
        "reason": ("an ordinary prove never consults the exclusion rule and admits its "
                   "target by its own checks (merged board:owned PR, loop marker, "
                   "closed-issue stop check); spec 096 recovery unchanged"),
    },
}


def directed_admission(issue, comments=None, bot_login="", spec_request_state_by_number=None):
    """specs/148-directed-run-exclusion FR-001/FR-004: the one rule a
    directed triage/review/readiness run applies to its target issue.
    Returns {"admitted": bool, "reason": str|None, "unreadable": bool}.

    Delegates to is_excluded() after _find_duplicate_marker(); never
    re-derives labels. An issue that is missing, has a non-numeric
    number, or is a pull request is "unreadable" (reason "unreadable")."""
    unreadable = {"admitted": False, "reason": "unreadable", "unreadable": True}
    if not isinstance(issue, dict) or "pull_request" in issue:
        return unreadable
    try:
        int(issue.get("number"))
    except (TypeError, ValueError):
        return unreadable
    if not isinstance(issue.get("labels"), list) or not issue.get("state"):
        return unreadable
    marker = _find_duplicate_marker(issue, comments or [], bot_login)
    excluded, reason = is_excluded(issue, spec_request_state_by_number, marker)
    return {"admitted": not excluded, "reason": reason, "unreadable": False}


# FR-011/CLAUDE.md single-home rule: "is this issue an in-flight board item
# of mine?" is decided here, and only here -- in_flight_candidate() and the
# select() that consults it first. Never re-derive this inline in a
# workflow's run: step or in a second module; point back at this comment
# instead (contracts/in-flight-detection.md).
def in_flight_candidate(open_issues, comments_by_issue, pr_state_by_number, bot_login,
                        spec_request_state_by_number=None, pr_head_sha_by_number=None,
                        passed_over=None):
    """FR-001/FR-002/FR-003/FR-005. Returns (issue_number, multiple_found).
    bot_login: the loop's own App login; only its comments' markers are
    read (board_item_marker.is_loop_marker_author(), issue #555).

    issue_number is the newest-marker in-flight issue among open,
    non-excluded issues, or None. multiple_found is True when more than
    one issue qualified (FR-005) regardless of which one issue_number
    names.

    Skips (never raises on): an issue with no comments, an issue whose
    newest marker is unparsable (per board_item_marker.read_marker's own
    degrade rule), a marker naming a fix-or-later step whose pr is absent
    from pr_state_by_number or not OPEN there. `prove` never qualifies as a
    candidate here at all, even though it is non-terminal: this function
    only ever runs from the select job, which only runs off the schedule/
    workflow_dispatch triggers (never pull_request), and no job on that
    path consumes step == "prove" (only prove-gate/prove do, and those run
    solely on pull_request: closed). Prioritizing a stuck prove marker here
    would starve every other candidate forever for no possible benefit.
    select()'s oldest-first fallback carries this same exclusion (never a
    second, parallel rule), so a stuck prove marker is never selected by
    either path -- it stays untouched until something off this run's own
    trigger path (prove-gate/prove, or a maintainer) resolves it.

    `awaiting-merge` (#532) never qualifies here either, whatever its PR's
    state: the readiness job stopped at ready, and the `merge` job
    (WING_COMMANDER_BOARD_AUTO_MERGE on) or a human (switch off) takes the
    PR from there; no job consumes that step. Treating it as in-flight while its PR
    was open re-selected the same item every run, re-posted an identical
    readiness report, and starved every other issue until a human merged.

    pr_head_sha_by_number (specs/093-not-ready-board-release): a `readiness`
    marker's open PR is additionally excluded when _not_ready_holds() is
    True -- a durable, unmoved-head not-ready hold (FR-001/FR-003).
    """
    candidates = []
    for issue in open_issues:
        number = issue.get("number")
        comments = comments_by_issue.get(number) or []
        pair = read_marker_with_timestamp(comments, bot_login)
        duplicate_marker = _find_duplicate_marker(issue, comments, bot_login)
        excluded, _reason = is_excluded(issue, spec_request_state_by_number, duplicate_marker)
        if excluded:
            continue
        if pair is None:
            continue
        created_at, marker = pair
        step = marker.get("step")
        if step in TERMINAL_STEPS or step in ("prove", AWAITING_MERGE_STEP, HANDED_OVER_STEP, MERGED_STEP):
            continue
        if step in PRE_FIX_STEPS:
            candidates.append((created_at, number))
        elif step in FIX_OR_LATER_STEPS:
            try:
                pr = int(marker.get("pr"))
            except (TypeError, ValueError):
                continue
            if pr_state_by_number.get(pr) != "OPEN":
                continue
            # specs/093-not-ready-board-release FR-001/FR-014: an open,
            # durable, unmoved-head not-ready hold excludes this issue even
            # though the OPEN check above would otherwise qualify it --
            # unlike _awaiting_merge_holds()/_unowned_open_pr_holds(), this
            # predicate must be called explicitly here (contracts/not-ready-hold.md).
            if step == "readiness" and _not_ready_holds(
                    marker, pr_state_by_number, pr_head_sha_by_number, number, passed_over):
                continue
            candidates.append((created_at, number))
    if not candidates:
        return None, False
    candidates.sort(key=lambda pair: pair[0])
    return candidates[-1][1], len(candidates) > 1


def _not_ready_holds(marker, pr_state_by_number, pr_head_sha_by_number,
                     number=None, passed_over=None):
    """specs/093-not-ready-board-release FR-001/FR-003/FR-004(b)/FR-005/
    FR-011. True (held) when `marker` carries a parsable not-ready record
    (not_ready_record()) whose class is "durable" AND the PR's current
    head SHA (pr_head_sha_by_number.get(pr)) either cannot be determined
    at all (fail-safe: unknown degrades to held, never to admitted) or
    equals the record's own head_sha (unchanged head holds), and when a
    readiness marker names an nr_class but its record does not parse
    (FR-011: passed over, never admitted). False
    otherwise -- including a PR known CLOSED or MERGED, or one select's
    lookup found gone (absent from a supplied pr_state_by_number: it can
    never close or move, so a hold would be forever), no not-ready record
    at all, a
    "self-clearing" record (FR-005: never held), or a durable record
    whose head has moved (admitted, not merely un-held -- resume's own
    step-resolution logic decides review vs. readiness, never this
    predicate). Mirrors _awaiting_merge_holds()/_unowned_open_pr_holds()'s
    existing shape beside it (contracts/not-ready-hold.md)."""
    reason = not_ready_hold_reason(marker, pr_state_by_number, pr_head_sha_by_number)
    # FR-011: a selection site passes `passed_over` ({issue: reason}) so the
    # run records why, where the decision is made -- never recomputed.
    if reason is not None and passed_over is not None:
        passed_over.setdefault(number, reason)
    return reason is not None


def not_ready_hold_reason(marker, pr_state_by_number, pr_head_sha_by_number):
    """_not_ready_holds()'s decision with its reason (FR-011: the run
    records why an item was passed over), or None when not held. A PR
    known to be CLOSED or MERGED, or gone (404), is never held by this
    rule; the rules beside it decide as they did before this feature (a
    MERGED one is passed over by _merged_fix_holds() and recovered by the
    displacement scan; a closed or gone one resumes at triage, or fix on a
    recorded branch). A merge that is not the loop's own
    (UNOWNED_MERGED_PR_STATE, #1211) is not held either, and resumes at
    triage."""
    if marker is None or marker.get("step") != "readiness":
        return None
    try:
        pr = int(marker.get("pr"))
    except (TypeError, ValueError):
        pr = None
    if pr is not None and (pr_state_by_number or {}).get(pr) in _SETTLED_PR_STATES:
        return None
    # select's lookup leaves no state only for a PR that 404s (any other
    # failure stops the run): a PR that no longer exists can never close
    # or move, so holding it would be forever. Resume triages it, as before.
    if pr is not None and pr_state_by_number is not None and pr not in pr_state_by_number:
        return None
    record = not_ready_record(marker)
    if record is None:
        # FR-011: a readiness marker that names a not-ready class but whose
        # record does not parse is passed over, never admitted -- admitting
        # it would re-report the same outcome with nothing changed. Closing
        # the PR releases it (above).
        if "nr_class" in marker:
            return "its not-ready record does not parse"
        return None
    if record["class"] != "durable":
        return None
    current_head_sha = (pr_head_sha_by_number or {}).get(record["pr"])
    if current_head_sha is None:
        return "PR #{0}'s current head could not be resolved (durable not-ready record)".format(record["pr"])
    if current_head_sha == record["head_sha"]:
        return "held not-ready on PR #{0} at head {1} until the head moves".format(
            record["pr"], record["head_sha"])
    return None


def not_ready_head_moved(marker, pr_head_sha):
    """specs/093-not-ready-board-release FR-007/SC-010: True when `marker`
    carries a not-ready record of either class and the PR's live head
    `pr_head_sha` is known and differs from the record's -- commits no
    review covered, so the item resumes at review, never readiness. For a
    durable record this is exactly the end of _not_ready_holds()'s hold
    (re-admission); a self-clearing record is never held, but its moved
    head needs the same review. The resume step calls this rather than
    comparing head SHAs itself (FR-003: one home)."""
    record = not_ready_record(marker)
    if record is None or not pr_head_sha:
        return False
    return pr_head_sha != record["head_sha"]


def _awaiting_merge_holds(marker, pr_state_by_number):
    """True when `marker` records AWAITING_MERGE_STEP and its PR is not
    positively known to be CLOSED or MERGED -- the item is still handed to
    a human, so select()'s oldest-first fallback passes it over (#532).

    Fail-safe for an unknown state (the PR number absent from
    pr_state_by_number because the select job's lookup failed, or a
    malformed `pr`): the item is SKIPPED, not re-admitted. Re-admitting it
    would recreate #532's wedge whenever that lookup kept failing -- the
    resume step repeats the same lookup and resolves an unresolvable
    awaiting-merge PR to a no-op, so an oldest-eligible item would be
    re-selected and do nothing on every run. Skipping costs at most a
    delay for this one item (it is re-admitted on the first run whose
    lookup returns CLOSED or UNOWNED_MERGED_PR_STATE; a MERGED one, the
    loop's own, stays held by _merged_fix_holds() for the displacement
    recovery path), and a human merge still reaches
    prove-gate/prove through pull_request: closed, which never consults
    this."""
    if (marker or {}).get("step") not in (AWAITING_MERGE_STEP, HANDED_OVER_STEP):
        return False
    try:
        pr = int(marker.get("pr"))
    except (TypeError, ValueError):
        return True
    return pr_state_by_number.get(pr) not in _SETTLED_PR_STATES


def _unowned_open_pr_holds(marker, pr_state_by_number):
    """True when `marker` records a fix-or-later step (or a not-ready
    handover, specs/093) whose PR the select job's lookup reported as
    UNOWNED_OPEN_PR_STATE (issue #555)."""
    if not marker_names_live_pr(marker):
        return False
    try:
        pr = int(marker.get("pr"))
    except (TypeError, ValueError):
        return False
    return pr_state_by_number.get(pr) == UNOWNED_OPEN_PR_STATE


def _merged_fix_holds(marker, pr_state_by_number):
    """True when `marker` records a fix-or-later step (not yet `prove`,
    already skipped above) whose PR the select job's lookup reports
    MERGED -- specs/096-durable-prove-entry's own resume-step clause
    resolves such a marker to `step = "prove"` once this item is actually
    resumed, but nothing in select's own job graph consumes a bare `prove`
    result produced that way, and that in-memory resolution is never
    written back to a durable marker either -- re-admitting the item here
    would just re-select and re-resolve it to the same dead end every tick
    (the #532-style wedge, maintainer review). The item's real path
    forward is the displacement step's own independent scan
    (research.md D8/FR-010b, `board_prove_displacement.find_undetected_merges()`),
    which already treats "no later prove/proven marker" as undetected
    regardless of select()'s own picks, and writes the `step=prove`
    marker FR-011's recovery mechanism then acts on. A merge that is not
    the loop's own (UNOWNED_MERGED_PR_STATE) is never held: that scan
    never sees it, so the hold would be forever (#1211)."""
    if (marker or {}).get("step") not in FIX_OR_LATER_STEPS:
        return False
    try:
        pr = int(marker.get("pr"))
    except (TypeError, ValueError):
        return False
    return pr_state_by_number.get(pr) == "MERGED"


def select(open_issues, labeled_events_by_issue, comments_by_issue, pr_state_by_number, bot_login,
           spec_request_state_by_number=None, pr_head_sha_by_number=None, passed_over=None):
    """FR-004/FR-011: consults in_flight_candidate() first; falls through to
    the existing oldest-first/classify_issue/is_excluded scan when it
    returns (None, ...). That fallback carries the same `prove`-marker skip
    as in_flight_candidate() above (never a second, parallel rule) so a
    stuck `prove` issue that ages to the front of the oldest-first queue is
    passed over instead of being re-selected every run with no consumer
    able to advance it. It likewise passes over an `awaiting-merge` issue
    while _awaiting_merge_holds() (#532); once that PR is closed unmerged,
    the item is eligible here again and the resume step sends it to a fresh
    triage. It also passes over an issue whose marker's PR is open but not
    the loop's own (_unowned_open_pr_holds(), issue #555). A fix-or-later
    marker (including `awaiting-merge`) whose PR has since MERGED is held
    too (_merged_fix_holds(), specs/096-durable-prove-entry maintainer
    review) rather than admitted -- the resume step resolves such a marker
    to `step = "prove"` with no durable write and no consumer in select's
    own job graph, so re-admitting it here would just re-resolve it to the
    same dead end every tick; the displacement step's own independent scan
    is what actually recovers it instead. A merge that is not the loop's
    own (UNOWNED_MERGED_PR_STATE, #1211) is admitted, never held: resume
    sends it to a fresh triage. It also passes over an issue whose
    marker is a durable, unmoved-head not-ready hold (_not_ready_holds(),
    specs/093-not-ready-board-release FR-003/FR-004)."""
    in_flight, _multiple_found = in_flight_candidate(
        open_issues, comments_by_issue, pr_state_by_number, bot_login, spec_request_state_by_number,
        pr_head_sha_by_number, passed_over)
    if in_flight is not None:
        return in_flight

    # specs/140 FR-010: a fresh red default branch is worked before the
    # oldest-first scan, behind only the in-flight candidate above.
    red_main = red_main_candidate(
        open_issues, labeled_events_by_issue, comments_by_issue, pr_state_by_number, bot_login,
        spec_request_state_by_number, pr_head_sha_by_number, passed_over)
    if red_main is not None:
        return red_main
    return _oldest_first(
        open_issues, labeled_events_by_issue, comments_by_issue, pr_state_by_number, bot_login,
        spec_request_state_by_number, pr_head_sha_by_number, passed_over, red_main_only=False)


def red_main_candidate(open_issues, labeled_events_by_issue, comments_by_issue, pr_state_by_number,
                       bot_login, spec_request_state_by_number=None, pr_head_sha_by_number=None,
                       passed_over=None):
    """specs/140 FR-009/FR-010: the oldest open, eligible, unheld issue
    carrying RED_MAIN_LABEL, or None."""
    return _oldest_first(
        open_issues, labeled_events_by_issue, comments_by_issue, pr_state_by_number, bot_login,
        spec_request_state_by_number, pr_head_sha_by_number, passed_over, red_main_only=True)


def _oldest_first(open_issues, labeled_events_by_issue, comments_by_issue, pr_state_by_number,
                  bot_login, spec_request_state_by_number, pr_head_sha_by_number, passed_over,
                  red_main_only):
    """The oldest-first scan; with red_main_only it considers only issues
    carrying RED_MAIN_LABEL (red_main_candidate), through the same
    exclusion and hold checks, so a `board:stalled` red-main item is held."""
    candidates = sorted(open_issues, key=lambda issue: issue.get("createdAt") or "")
    for issue in candidates:
        if red_main_only and RED_MAIN_LABEL not in _label_names(issue):
            continue
        number = issue.get("number")
        comments = comments_by_issue.get(number) or []
        pair = read_marker_with_timestamp(comments, bot_login)
        duplicate_marker = _find_duplicate_marker(issue, comments, bot_login)
        excluded, _reason = is_excluded(issue, spec_request_state_by_number, duplicate_marker)
        if excluded:
            continue
        if pair is not None and (pair[1] or {}).get("step") == "prove":
            continue
        if pair is not None and _awaiting_merge_holds(pair[1], pr_state_by_number):
            continue
        if pair is not None and _unowned_open_pr_holds(pair[1], pr_state_by_number):
            continue
        if pair is not None and _merged_fix_holds(pair[1], pr_state_by_number):
            continue
        if pair is not None and _not_ready_holds(
                pair[1], pr_state_by_number, pr_head_sha_by_number, number, passed_over):
            continue
        labeled_events = labeled_events_by_issue.get(number, [])
        if classify_issue(issue, labeled_events) != "ineligible":
            return number
    return None


def main():
    """Runtime entry point: reads `{"open_issues": [...],
    "labeled_events_by_issue": {...}, "comments_by_issue": {...},
    "pr_state_by_number": {...}, "pr_head_sha_by_number": {...},
    "bot_login": "<slug>[bot]"}` from stdin
    (bot_login is required: it exits non-zero without one, or with a bare
    "[bot]", issue #555),
    prints the selected issue
    number (or nothing) to stdout -- unchanged from before. Also prints
    FR-005's provenance -- `{"decided_by_marker": bool, "multiple_found":
    bool}` -- to stderr, so the caller can say the marker is why (spec.md
    US1 AS3) without re-deriving the decision."""
    payload = json.load(sys.stdin)
    bot_login = (payload.get("bot_login") or "").strip()
    # "[bot]" alone is an empty App slug plus the suffix the caller appends.
    if not bot_login or bot_login == "[bot]":
        print("board_eligibility.py: stdin payload has no bot_login -- markers "
              "are read only from the loop's own App comments (issue #555).",
              file=sys.stderr)
        sys.exit(2)
    open_issues = payload.get("open_issues", [])
    labeled_events_by_issue = {
        int(number): events
        for number, events in (payload.get("labeled_events_by_issue") or {}).items()
    }
    comments_by_issue = {
        int(number): comments
        for number, comments in (payload.get("comments_by_issue") or {}).items()
    }
    pr_state_by_number = {
        int(number): state
        for number, state in (payload.get("pr_state_by_number") or {}).items()
    }
    spec_request_state_by_number = {
        int(number): state
        for number, state in (payload.get("spec_request_state_by_number") or {}).items()
    }
    pr_head_sha_by_number = {
        int(number): head_sha
        for number, head_sha in (payload.get("pr_head_sha_by_number") or {}).items()
    }
    in_flight_issue, multiple_found = in_flight_candidate(
        open_issues, comments_by_issue, pr_state_by_number, bot_login, spec_request_state_by_number,
        pr_head_sha_by_number)
    passed_over = {}
    selected = select(open_issues, labeled_events_by_issue, comments_by_issue,
                      pr_state_by_number, bot_login, spec_request_state_by_number,
                      pr_head_sha_by_number, passed_over)
    held = [{"issue": number, "reason": reason} for number, reason in passed_over.items()]
    print(json.dumps({
        "decided_by_marker": in_flight_issue is not None and in_flight_issue == selected,
        "multiple_found": multiple_found,
        # FR-011: every item a not-ready hold passed over, and why.
        "not_ready_held": held,
    }), file=sys.stderr)
    if selected is not None:
        print(selected)


def directed_admission_main():
    """CLI for board-loop.yml's directed-admission job: reads `{"issue":
    {...}, "comments": [...], "bot_login": "...",
    "spec_request_state_by_number": {...}}` from stdin and prints the
    directed_admission() result as JSON. Exits 2 when unreadable."""
    try:
        payload = json.load(sys.stdin)
    except ValueError:
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    states = {}
    for number, state in (payload.get("spec_request_state_by_number") or {}).items():
        try:
            states[int(number)] = state
        except (TypeError, ValueError):
            continue
    issue = payload.get("issue")
    comments = payload.get("comments")
    bot_login = (payload.get("bot_login") or "").strip()
    if not states and isinstance(issue, dict):
        # The duplicate re-admission carve-out needs the live state of the
        # spec-request its newest duplicate marker names.
        marker = _find_duplicate_marker(issue, comments or [], bot_login)
        try:
            spec_request = int((marker or {}).get("spec_request"))
        except (TypeError, ValueError):
            spec_request = None
        if spec_request is not None:
            import subprocess
            done = subprocess.run(
                ["gh", "issue", "view", str(spec_request), "-R",
                 os.environ.get("GITHUB_REPOSITORY", ""), "--json", "state", "--jq", ".state"],
                capture_output=True, text=True, check=False)
            if done.returncode == 0 and done.stdout.strip():
                states[spec_request] = done.stdout.strip().upper()
    result = directed_admission(issue, comments, bot_login, states)
    print(json.dumps(result))
    if result["unreadable"]:
        sys.exit(2)


if __name__ == "__main__":
    if sys.argv[1:2] == ["directed-admission"]:
        directed_admission_main()
    else:
        main()

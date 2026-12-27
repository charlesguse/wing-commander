set -uo pipefail
# Issue #557: fails the step on error -- see the select step's
# per-issue comments fetch above in this file.
if ! gh api "repos/$GITHUB_REPOSITORY/issues/$ISSUE_NUMBER/comments" --paginate \
  --jq '.[] | {created_at, body, user: {login: .user.login, type: .user.type}}' | jq -s '.' > "$RUNNER_TEMP/board-issue-comments.json"; then
  echo "::error::board-loop: could not fetch the comments of issue #$ISSUE_NUMBER -- its board item marker cannot be read, so resume stops here rather than re-derive the item's step without it (#557)."
  exit 1
fi

marker_json="$(COMMENTS_PATH="$RUNNER_TEMP/board-issue-comments.json" python3 - <<'PYEOF'
import json
import os
import sys

sys.path.insert(0, ".github/scripts")
from board_item_marker import read_marker

with open(os.environ["COMMENTS_PATH"], encoding="utf-8") as fh:
    comments = json.load(fh)
marker = read_marker(comments, os.environ["BOT_LOGIN"])
print(json.dumps(marker) if marker else "null")
PYEOF
)"

marker_branch="$(printf '%s' "$marker_json" | jq -r '.branch // empty')"
marker_step="$(printf '%s' "$marker_json" | jq -r '.step // empty')"
marker_round="$(printf '%s' "$marker_json" | jq -r '.round // 0')"
marker_base_sha="$(printf '%s' "$marker_json" | jq -r '.base_sha // empty')"
marker_pr="$(printf '%s' "$marker_json" | jq -r '.pr // empty')"
# specs/093-not-ready-board-release research.md D5: passthrough
# only -- never derived from anything but the marker, mirroring
# round/base_sha.
marker_nr_count="$(printf '%s' "$marker_json" | jq -r '.nr_count // 0')"

# Issue #564: each live lookup below fails the step on error --
# see the select step's per-issue comments fetch above in this
# file (#557). Only "not found" keeps its meaning: ls-remote exit
# 2 (no such ref) and HTTP 404 (no such PR).
branch=""
if [ -n "$marker_branch" ]; then
  ls_remote_rc=0
  git ls-remote --exit-code --heads origin "$marker_branch" >/dev/null \
    2> "$RUNNER_TEMP/board-ls-remote.err" || ls_remote_rc=$?
  if [ "$ls_remote_rc" -eq 0 ]; then
    branch="$marker_branch"
  elif [ "$ls_remote_rc" -ne 2 ]; then
    cat "$RUNNER_TEMP/board-ls-remote.err" >&2
    echo "::error::board-loop: could not check whether branch $marker_branch exists (git ls-remote exit $ls_remote_rc) -- resume stops here rather than re-derive issue #$ISSUE_NUMBER's step without it (#564)."
    exit 1
  fi
fi

# contracts/resume-recovery.md "PR recovery" (FR-006/FR-007):
# (1) a direct by-number lookup of the marker's own recorded PR,
# re-validated live -- never a search; a 404 falls through to (2).
pr_number=""
pr_state=""
pr_from_marker="false"
pr_owned="false"
# specs/093-not-ready-board-release D7/T024: this feature's own
# stalled handover marker is the one stall-site marker that
# carries a real `pr`, so its head SHA rides this same
# already-fetched lookup -- no new gh call.
pr_head_sha=""
if [[ "$marker_pr" =~ ^[0-9]+$ ]]; then
  if gh api "repos/$GITHUB_REPOSITORY/pulls/$marker_pr" \
      > "$RUNNER_TEMP/board-marker-pr.json" 2> "$RUNNER_TEMP/board-marker-pr.err"; then
    # BOARD_PR_STATE_JQ / BOARD_PR_OWNED_JQ -- see this workflow's
    # top-level env: block.
    pr_state_raw="$(jq -r "$BOARD_PR_STATE_JQ" "$RUNNER_TEMP/board-marker-pr.json")"
    if [ -n "$pr_state_raw" ]; then
      pr_number="$marker_pr"
      pr_state="$pr_state_raw"
      pr_from_marker="true"
      # Issue #555: the step resolution below adopts this PR only
      # when it carries board:owned and its head is in this
      # repository.
      pr_owned="$(jq -r --arg repo "$GITHUB_REPOSITORY" "$BOARD_PR_OWNED_JQ" \
        "$RUNNER_TEMP/board-marker-pr.json")"
      pr_head_sha="$(jq -r '.head.sha // empty' "$RUNNER_TEMP/board-marker-pr.json")"
    fi
  elif ! grep -qE 'HTTP 404' "$RUNNER_TEMP/board-marker-pr.err"; then
    cat "$RUNNER_TEMP/board-marker-pr.err" >&2
    echo "::error::board-loop: could not look up PR #$marker_pr, named by issue #$ISSUE_NUMBER's board item marker -- resume stops here rather than re-derive the item's step without it (#564)."
    exit 1
  fi
fi

# (2) the FR-007 fallback: an open PR carrying this loop's own
# board:owned label AND citing this issue -- only when no
# marker-named PR resolved (never a body-only or label-only
# match, and never when the marker's own PR resolved but simply
# disqualified -- contracts/resume-recovery.md "PR recovery").
pr_from_fallback="false"
if [ -z "$pr_number" ]; then
  if ! gh api "repos/$GITHUB_REPOSITORY/issues" -X GET --paginate \
      -f state=open -f labels=board:owned \
      --jq '.[] | {number, body}' | jq -s '.' \
      > "$RUNNER_TEMP/board-owned-prs.json"; then
    echo "::error::board-loop: could not search the open board:owned pull requests for issue #$ISSUE_NUMBER -- resume stops here rather than re-derive the item's step without them (#564)."
    exit 1
  fi
  # specs/121 FR-021: a line-born PR cites its line by the
  # non-closing reference board_backlog_lines.pr_reference() writes.
  if [ -n "${BOARD_LINE_ID:-}" ]; then
    fallback_number="$(BOARD_OWNED_PRS="$RUNNER_TEMP/board-owned-prs.json" python3 -c 'import json, os, sys; sys.path.insert(0, ".github/scripts"); from board_backlog_lines import pr_cites_line; prs = json.load(open(os.environ["BOARD_OWNED_PRS"], encoding="utf-8")); print(next((str(p["number"]) for p in prs if pr_cites_line(p.get("body"), int(os.environ["ISSUE_NUMBER"]), os.environ["BOARD_LINE_ID"])), ""))')"
  else
    # #889: an issue-born PR names its issue as `Board item: #N`
    # (an older PR as `Fixes #N`); board_backlog_lines.pr_issue()
    # is the one reader.
    fallback_number="$(BOARD_OWNED_PRS="$RUNNER_TEMP/board-owned-prs.json" python3 -c 'import json, os, sys; sys.path.insert(0, ".github/scripts"); from board_backlog_lines import pr_issue; prs = json.load(open(os.environ["BOARD_OWNED_PRS"], encoding="utf-8")); print(next((str(p["number"]) for p in prs if pr_issue(p.get("body")) == int(os.environ["ISSUE_NUMBER"])), ""))')"
  fi
  if [ -n "$fallback_number" ]; then
    pr_number="$fallback_number"
    pr_state="OPEN"
    pr_from_fallback="true"
  fi
fi

# contracts/resume-recovery.md "Step resolution" (FR-008/FR-009/
# FR-014): priority by strongest live signal -- a resolved
# marker-named PR outranks the fallback PR, which outranks a
# bare re-derived branch, which outranks nothing at all. `step`
# is never left empty. Reuses board_eligibility.py's own
# PRE_FIX_STEPS/FIX_OR_LATER_STEPS rather than a second,
# parallel step-vocabulary list.
step_resolution_json="$(COMMENTS_PATH="$RUNNER_TEMP/board-issue-comments.json" \
    MARKER_STEP="$marker_step" MARKER_JSON="$marker_json" BRANCH="$branch" \
    MARKER_PR="$marker_pr" PR_FROM_MARKER="$pr_from_marker" PR_FROM_FALLBACK="$pr_from_fallback" PR_OWNED="$pr_owned" \
    PR_STATE="$pr_state" PR_NUMBER="$pr_number" PR_HEAD_SHA="$pr_head_sha" MARKER_ROUND="$marker_round" \
    MARKER_BASE_SHA="$marker_base_sha" MARKER_NR_COUNT="$marker_nr_count" python3 - <<'PYEOF'
import json
import os
import sys

sys.path.insert(0, ".github/scripts")
from board_eligibility import (
    PRE_FIX_STEPS, FIX_OR_LATER_STEPS, AWAITING_MERGE_STEP, BREACH_STEP, HANDED_OVER_STEP,
    HEAD_MOVED_CLASS, is_not_ready_handover, not_ready_head_moved, readmission_round,
    review_over_budget)
from board_item_marker import (
    STALLED_STEP, current_line_id, head_moved_since_last_review, is_line_branch, is_loop_branch)

marker_step = os.environ.get("MARKER_STEP") or None
branch = os.environ.get("BRANCH") or ""
marker_pr_field = os.environ.get("MARKER_PR") or ""
pr_from_marker = os.environ.get("PR_FROM_MARKER") == "true"
pr_from_fallback = os.environ.get("PR_FROM_FALLBACK") == "true"
pr_state = os.environ.get("PR_STATE") or ""
pr_number = os.environ.get("PR_NUMBER") or ""
pr_head_sha = os.environ.get("PR_HEAD_SHA") or ""
marker_present = os.environ.get("MARKER_JSON") != "null"
marker_full = json.loads(os.environ.get("MARKER_JSON") or "null") or {}
round_ = os.environ.get("MARKER_ROUND") or "0"
# specs/144-exact-head-evidence FR-009: the head of a not-ready
# record this resume lifts (a moved head, or a person's removal of
# board:stalled); the review's marker records it with who cleared.
cleared_head = ""
# Only a stalled handover is lifted by a person's label removal;
# a readiness record lifted by a moved head names no person.
cleared_via_label = False
base_sha = os.environ.get("MARKER_BASE_SHA") or ""
# specs/093-not-ready-board-release research.md D5: passthrough,
# reset wherever a branch below abandons the marker's attempt
# (FR-022), and whenever the item moves to a PR other than the
# one the count was earned on (a fallback-recovered PR, or a fix
# that cuts a new one) -- FR-004(a) counts per PR.
nr_count_ = os.environ.get("MARKER_NR_COUNT") or "0"
pr_owned = os.environ.get("PR_OWNED") == "true"
issue_number = os.environ.get("ISSUE_NUMBER") or ""

reason = ""
note = ""
# specs/093-not-ready-board-release D7: the not-ready threshold's
# own stalled handover marker is the one stall marker naming a pr.
handover_marker = is_not_ready_handover(marker_full)
new_pr = False

# Issue #555: a marker's branch is adopted only when it has this
# loop's own fix/<issue>-<slug> name, and its PR only when that PR
# carries board:owned and its head is in this repository.
# Otherwise the marker is stale: triage, FR-022 cleared (below) --
# except while that PR is OPEN, which holds (FR-054).
foreign = ""
foreign_pr = pr_from_marker and not pr_owned
if branch and not is_loop_branch(branch, issue_number):
    foreign = "recorded branch {0} is not this loop's branch for issue #{1}".format(
        branch, issue_number)
    branch = ""
elif branch and current_line_id() and not is_line_branch(branch, issue_number, current_line_id()):
    # specs/121 FR-007: every line shares the backlog issue, so only
    # the branch cut from this line's own id is adopted.
    foreign = "recorded branch {0} is not this loop's branch for backlog line {1}".format(
        branch, current_line_id())
    branch = ""
if foreign_pr:
    foreign = "recorded pr {0} is not a board:owned pull request from this repository".format(
        pr_number)
if marker_step == "prove" and not marker_pr_field:
    # Matches in_flight_candidate()'s prove exception
    # (board_eligibility.py): a prove marker is always written
    # with pr=None (the fixing PR has already merged by the time
    # prove runs), so it resolves on the step alone rather than
    # falling through to clause 4's triage.
    step = "prove"
elif (marker_step in (AWAITING_MERGE_STEP, HANDED_OVER_STEP)
      and (not pr_from_marker or pr_state == "OPEN")):
    # #532: readiness already reported this PR ready and stopped
    # there (the merge job, or a human with the switch off, takes
    # it) -- or, spec 115, GitHub refused the merge job's merge
    # and handed-over records the hand-off to a human.
    # select() never picks it while its PR may
    # still be open (board_eligibility._awaiting_merge_holds),
    # so this is reached only on a race (reopened between the
    # two lookups) or a lookup that 404ed here (#564). Either way it
    # resolves to awaiting-merge itself, which no job consumes:
    # a no-op run. Never fix/review/readiness (that would re-post
    # the report or re-review a PR a human now owns), never the
    # board:owned fallback below (it would adopt the same PR as
    # step=review), and never triage (it would cut a second
    # branch/PR beside the open one). This hold also applies when
    # the PR fails the #555 check above: it adopts nothing, and
    # that PR is not passed on.
    step = AWAITING_MERGE_STEP
    pr_from_fallback = False
    if not pr_from_marker or foreign:
        pr_number = ""
        pr_state = ""
    if marker_pr_field:
        note = ("recorded pr {0} is awaiting merge ({1}; by the merge job, or by a human with "
                "WING_COMMANDER_BOARD_AUTO_MERGE off) -- nothing to do this run").format(
            marker_pr_field, pr_state or "state unresolved")
    else:
        note = "awaiting-merge marker records no pr -- nothing to do this run"
elif foreign_pr and pr_state == "OPEN":
    # Issue #555 / FR-054: the marker's PR is open but no longer
    # this loop's own (e.g. board:owned removed). Triage could
    # cut a second branch/PR beside it, so hold instead: the
    # no-op step awaiting-merge, with nothing passed on. select
    # does not pick this item while the PR stays open
    # (board_eligibility.UNOWNED_OPEN_PR_STATE), so this is
    # reached only on a race, never every run.
    step = AWAITING_MERGE_STEP
    note = "recorded pr {0} is open but not a board:owned pull request from this repository -- held, nothing to do this run".format(
        pr_number)
    pr_from_fallback = False
    pr_number = ""
    pr_state = ""
    branch = ""
    round_ = "0"
    base_sha = ""
    nr_count_ = "0"
elif foreign:
    step = "triage"
    reason = "stale marker -- " + foreign
    pr_from_fallback = False
    pr_number = ""
    pr_state = ""
    branch = ""
    round_ = "0"
    base_sha = ""
    nr_count_ = "0"
elif handover_marker and pr_from_marker and pr_state == "OPEN":
    # specs/093-not-ready-board-release FR-008/D7: this feature's
    # own handover marker is the one stalled-step marker that
    # carries pr/nr_head_sha (every other stall site keeps
    # pr: null and falls to the generic board:owned fallback
    # clause below, unaffected, FR-015). An unchanged head was
    # already reviewed -- resume at readiness, never re-review; a
    # moved (or unresolvable) head resumes at review, matching
    # what the generic fallback clause already does for every
    # other stall site. The moved/unmoved call is the one shared
    # head_moved_since_last_review() determination (FR-007), not
    # a second comparison against nr_head_sha. Only an OPEN PR:
    # one merged or closed since the handover falls to a fresh
    # triage, like any pr-less stall with no open PR -- not to
    # prove, which nothing in this job graph consumes (the #532
    # wedge _merged_fix_holds() describes).
    with open(os.environ["COMMENTS_PATH"], encoding="utf-8") as fh:
        comments = json.load(fh)
    if not head_moved_since_last_review(pr_number, comments, os.environ.get("BOT_LOGIN") or ""):
        step = "readiness"
        note = "recorded pr {0} was handed off not-ready at head_sha {1}; head unchanged since the last converged review -- resuming at readiness".format(
            pr_number, marker_full.get("nr_head_sha"))
    else:
        step = "review"
        # specs/144-exact-head-evidence FR-007: a person removed
        # board:stalled, so the review budget starts fresh
        # (clause 2b's own rule), not one past the marker's round.
        round_ = "0"
        cleared_head = marker_full.get("nr_head_sha") or ""
        cleared_via_label = True
        note = "recorded pr {0} was handed off not-ready at head_sha {1}; head has moved -- resuming at review, fresh round budget, round {2}".format(
            pr_number, marker_full.get("nr_head_sha"), round_)
elif (marker_step == "readiness" and pr_from_marker and pr_state == "OPEN"
      and marker_full.get("nr_class") == HEAD_MOVED_CLASS):
    # specs/144-exact-head-evidence C1: readiness found no converged
    # review covering the live head. The record's head IS the live
    # head, so the moved-head clause below never fires; route it to
    # review at the next round explicitly, never to a hold.
    step = "review"
    round_ = readmission_round(round_)
    note = "recorded pr {0}: no converged review covered head_sha {1} -- resuming at review, round {2}".format(
        pr_number, marker_full.get("nr_head_sha"), round_)
elif (marker_step == "readiness" and pr_from_marker and pr_state == "OPEN"
      and not_ready_head_moved(marker_full, pr_head_sha)):
    # specs/093-not-ready-board-release FR-001/FR-007 (US3): a
    # held item's PR head has moved since the durable not-ready
    # record was measured -- automatically re-admitted, at
    # review (never readiness, a human's new commits have not
    # been through an independent review), continuing rather
    # than resetting round_/nr_count_ (research.md D5/D6; the
    # round advances by one, below). A
    # self-clearing record's moved head goes to review too
    # (SC-010: nothing reported ready on unreviewed commits).
    # No not-ready record, or an unchanged head, is unaffected
    # and still resolves step = marker_step below.
    step = "review"
    # SC-009: each re-admission spends one round of the budget. A
    # converged review records the round it ran at, so resuming at
    # that same round would let every human push buy a free review.
    round_ = readmission_round(round_)
    cleared_head = marker_full.get("nr_head_sha") or ""
    note = "recorded pr {0} was not ready at head_sha {1}; head has moved -- resuming at review, round {2}".format(
        pr_number, marker_full.get("nr_head_sha"), round_)
elif pr_from_marker and marker_step and (
    marker_step in PRE_FIX_STEPS
    or (marker_step in FIX_OR_LATER_STEPS and pr_state == "OPEN")
):
    step = marker_step
elif pr_from_marker and marker_step in FIX_OR_LATER_STEPS and pr_state == "MERGED":
    # specs/096-durable-prove-entry research.md D7/FR-007/FR-008/
    # FR-009: resolved by number, MERGED, and the issue is still
    # open -- the loop's own fix landed but nothing proved it yet
    # (board_prove_displacement's displacement case, or a run that
    # simply has not reached prove-gate/prove this tick). This is
    # never re-triaged as if the fix did not exist (FR-007): the
    # issue goes straight to prove, with none of the abandoned
    # attempt's PR number/state, branch, round or base-sha leaking
    # forward (same FR-022 clearing the sibling clause below
    # already does). `step = "prove"` is already a
    # FIX_OR_LATER_STEPS member (board_eligibility.py) -- no new
    # step name.
    step = "prove"
    reason = "merged fix -- awaiting proof"
    pr_number = ""
    pr_state = ""
    branch = ""
    round_ = "0"
    base_sha = ""
    nr_count_ = "0"
elif pr_from_marker and marker_step in FIX_OR_LATER_STEPS:
    # Resolved by number but not OPEN and not MERGED -- disqualified
    # (for an awaiting-merge marker: the handed-over PR was closed
    # unmerged). Falls to the triage clause below, never the
    # fallback clause: the marker named a real PR, so a different
    # loop-owned PR must not be adopted in its place (SC-007). None
    # of this abandoned attempt's state -- PR number/state, branch,
    # round, base-sha -- must leak into this triage output
    # (FR-022): a fresh triage->route->fix must cut a new branch
    # off current main and a fresh review must start at round 0.
    step = "triage"
    reason = "stale marker -- recorded pr {0} is {1}, not open".format(
        pr_number, pr_state)
    pr_number = ""
    pr_state = ""
    branch = ""
    round_ = "0"
    base_sha = ""
    nr_count_ = "0"
elif pr_from_fallback:
    if marker_step == BREACH_STEP:
        # #530: a breach marker whose own PR did not resolve
        # still never reviews the PR the fallback finds.
        step = BREACH_STEP
    else:
        # FR-006/FR-006b (contracts/resume-recovery-readmission.md
        # "Amended clause 2", folded into specs/061's
        # resume-recovery.md clause 2): a label-removed stalled
        # item recovered via the board:owned fallback resumes at
        # review when the PR's head has moved since the loop's
        # own last *converged* review verdict (or none is
        # resolvable -- a budget-spent verdict never counts,
        # maintainer review of #885), at readiness when it has
        # not.
        with open(os.environ["COMMENTS_PATH"], encoding="utf-8") as fh:
            comments = json.load(fh)
        moved = head_moved_since_last_review(pr_number, comments, os.environ.get("BOT_LOGIN") or "")
        step = "review" if moved else "readiness"
        readmission = "re-admitted from a stall -- " if marker_step == STALLED_STEP else ""
        note = "{0}recovered pr {1} resolved to {2} -- {3} (FR-006b)".format(
            readmission, pr_number, step,
            "the head moved since the last converged review (or no converged review was resolvable)"
            if moved else "the head had not moved since the last converged review")
elif branch:
    step = "fix"
    # A fix cuts a new PR (the per-PR reset below).
    new_pr = True
else:
    step = "triage"
    if marker_present and marker_step not in PRE_FIX_STEPS:
        # Same FR-022 concern as the branch above: the marker's
        # branch and PR are both gone, so its round/base-sha
        # belong to that same abandoned attempt and must not
        # leak into a fresh triage (branch is already empty here
        # -- the `elif branch:` clause above would have matched
        # otherwise -- but round/base-sha are cleared explicitly).
        # The not-ready handover marker names a pr (specs/093
        # D7); once that PR is merged or closed it is the same
        # abandoned attempt, so it does not leak forward either.
        pr_number = ""
        pr_state = ""
        if marker_step == STALLED_STEP:
            # Every other stall site's marker is pr=None
            # (research.md D1), so a stalled item with no open
            # board:owned PR to recover reaches here by design, not
            # by decay -- never describe this as a "stale marker"
            # (maintainer review of #885).
            reason = "re-admitted from a stall -- no open board:owned pull request citing this issue; starting a fresh triage"
        else:
            reason = "stale marker -- recorded branch/pr could not be re-derived live"
        round_ = "0"
        base_sha = ""
        nr_count_ = "0"

# The one per-PR reset (specs/093): when the item moves to a PR
# other than the one the marker names -- a fix cutting a new one,
# or the fallback recovering another -- FR-004(a)'s not-ready
# count starts again, and so does the round a readiness or
# not-ready handover marker recorded for the gone PR (D6).
if new_pr or (pr_from_fallback and str(marker_full.get("pr") or "") != str(pr_number)):
    nr_count_ = "0"
    if marker_step == "readiness" or handover_marker:
        round_ = "0"

print(json.dumps({
    "step": step,
    "recovered_via_fallback": pr_from_fallback,
    "disqualified_reason": reason,
    "note": note,
    "pr_number": pr_number,
    "pr_state": pr_state,
    "branch": branch,
    "round": round_,
    "base_sha": base_sha,
    "nr_count": nr_count_,
    "nr_cleared_head_sha": cleared_head,
    "cleared_via_label": cleared_via_label,
    # specs/144-exact-head-evidence C4: a loop-started review past
    # the round budget never runs; "Stall a review past its round
    # budget" below records the stall.
    "budget_spent": step == "review" and review_over_budget(
        round_, os.environ.get("BOARD_LOOP_ROUND_BUDGET")),
}))
PYEOF
)"

step="$(printf '%s' "$step_resolution_json" | jq -r '.step')"
recovered_via_fallback="$(printf '%s' "$step_resolution_json" | jq -r '.recovered_via_fallback')"
disqualified_reason="$(printf '%s' "$step_resolution_json" | jq -r '.disqualified_reason')"
resume_note="$(printf '%s' "$step_resolution_json" | jq -r '.note')"
pr_number="$(printf '%s' "$step_resolution_json" | jq -r '.pr_number')"
pr_state="$(printf '%s' "$step_resolution_json" | jq -r '.pr_state')"
branch="$(printf '%s' "$step_resolution_json" | jq -r '.branch')"
marker_round="$(printf '%s' "$step_resolution_json" | jq -r '.round')"
marker_base_sha="$(printf '%s' "$step_resolution_json" | jq -r '.base_sha')"
marker_nr_count="$(printf '%s' "$step_resolution_json" | jq -r '.nr_count')"

if [ "$recovered_via_fallback" = "true" ]; then
  echo "board-loop: resume recovered PR #$pr_number for issue #$ISSUE_NUMBER via the board:owned label fallback (no board item marker named it)." >> "$GITHUB_STEP_SUMMARY"
fi
if [ -n "$disqualified_reason" ]; then
  echo "board-loop: resume falling back to triage for issue #$ISSUE_NUMBER -- $disqualified_reason." >> "$GITHUB_STEP_SUMMARY"
fi
if [ -n "$resume_note" ]; then
  echo "board-loop: issue #$ISSUE_NUMBER -- $resume_note." >> "$GITHUB_STEP_SUMMARY"
fi

# specs/144-exact-head-evidence FR-009: who lifted the hold -- a
# person's removal of board:stalled (read from the issue event's
# actor, never comment text; board_eligibility.hold_cleared_by()),
# else the moved head alone. A failed events read stops the step:
# '[]' in its place would record head-moved for a hold a person
# lifted (round 5), and a later run retries. An event list that
# was read but cannot be parsed is the moved-head answer.
cleared_head="$(printf '%s' "$step_resolution_json" | jq -r '.nr_cleared_head_sha // empty')"
cleared_by=""
if [ -n "$cleared_head" ] && [ "$(printf '%s' "$step_resolution_json" | jq -r '.cleared_via_label')" != "true" ]; then
  cleared_by="head-moved"
elif [ -n "$cleared_head" ]; then
  if ! gh api "repos/$GITHUB_REPOSITORY/issues/$ISSUE_NUMBER/events" --paginate \
    --jq '.[] | {event, created_at, label: {name: .label.name}, actor: {login: .actor.login, type: .actor.type}}' \
    | jq -s '.' > "$RUNNER_TEMP/board-issue-events.json"; then
    echo "::error::board-loop: could not read the events of issue #$ISSUE_NUMBER -- who lifted its not-ready hold is unknown, so resume stops here rather than record it as head-moved; a later run retries."
    exit 1
  fi
  cleared_by="$(python3 -c 'import json, os, sys; sys.path.insert(0, ".github/scripts"); from board_eligibility import hold_cleared_by; print(hold_cleared_by(json.load(open(os.path.join(os.environ["RUNNER_TEMP"], "board-issue-events.json"), encoding="utf-8"))))')" || cleared_by="head-moved"
fi

{
  echo "nr-cleared-head-sha=$cleared_head"
  echo "nr-cleared-by=$cleared_by"
  echo "branch=$branch"
  echo "pr=$pr_number"
  echo "pr-state=$pr_state"
  echo "step=$step"
  echo "round=$marker_round"
  echo "base-sha=$marker_base_sha"
  echo "nr-count=$marker_nr_count"
  echo "budget-spent=$(printf '%s' "$step_resolution_json" | jq -r '.budget_spent')"
  echo "issue-number=$ISSUE_NUMBER"
} >> "$GITHUB_OUTPUT"

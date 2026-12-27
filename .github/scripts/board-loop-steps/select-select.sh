set -uo pipefail

# `gh issue list --json` does not support authorAssociation --
# only `gh issue view` does; a first scheduled run (board-loop.yml
# ran only on pull_request: closed before this fix) surfaced the
# "Unknown JSON field" error immediately. The REST issues list
# (`gh api .../issues`) carries author_association natively, so
# it -- filtered to genuine issues (PRs share this endpoint,
# marked by a present `pull_request` key) -- is remapped to the
# exact shape board_eligibility.py's contract already documents,
# so nothing downstream of this step changes. Gate 18: a
# --paginate call must not --jq an array-collecting filter, so
# this emits one issue object per line and slurps after -- kept
# on one physical line (not split across the braces) because
# Gate 18's scan only joins backslash-continued lines, and a
# split inside the quotes (bash line-continuation has no
# special meaning inside single quotes) reads as unparseable,
# so the gate would abstain rather than actually check it.
# Gate 28: -X GET is required below -- the field flags alone
# would otherwise default this call to a POST, which 422s here
# ("title" wasn't supplied) since a POST to this same path
# creates an issue -- verified empirically.
gh api "repos/$GITHUB_REPOSITORY/issues" -X GET --paginate -f state=open -f per_page=100 \
  --jq '.[] | select(has("pull_request") | not) | {number, author: {login: .user.login}, authorAssociation: .author_association, labels: [.labels[] | {name}], state: (.state | ascii_upcase), createdAt: .created_at}' \
  | jq -s '.' \
  > "$RUNNER_TEMP/board-open-issues.json"

mapfile -t numbers < <(jq -r '.[].number' "$RUNNER_TEMP/board-open-issues.json")
echo '{}' > "$RUNNER_TEMP/board-labeled-events.json"
echo '{}' > "$RUNNER_TEMP/board-comments-by-issue.json"
for number in "${numbers[@]}"; do
  # Gate 18: a --paginate `gh api` call must not --jq an
  # array-collecting filter (each page would emit its own array
  # instead of one JSON value per line) -- per-item filter, then
  # `jq -s '.'` slurps every page's items into one array.
  # #564: `[]` on failure is deliberate here only -- a lost timeline under-admits (looks unlabelled); never copy it into a marker path.
  if ! gh api "repos/$GITHUB_REPOSITORY/issues/$number/timeline" --paginate \
      --jq '.[] | select(.event=="labeled")' 2>/dev/null | jq -s '.' \
      > "$RUNNER_TEMP/board-events-$number.json"; then
    echo '[]' > "$RUNNER_TEMP/board-events-$number.json"
  fi

  issue_author="$(jq -r --arg n "$number" '.[] | select(.number == ($n|tonumber)) | .author.login' "$RUNNER_TEMP/board-open-issues.json")"
  issue_author_assoc="$(jq -r --arg n "$number" '.[] | select(.number == ($n|tonumber)) | .authorAssociation' "$RUNNER_TEMP/board-open-issues.json")"

  # Issue #557: a comments fetch that feeds a board item marker
  # reader fails its step on error -- never `[]`, never a null
  # marker. "Fetch failed" is not "no marker": read as one, it
  # hid an in-flight item here (so an older item could start
  # alongside it, FR-048 / User Story 7), sent resume back to
  # live-state recovery (the item could restart at triage), or
  # dropped a merged board PR's prove. No retry: the repository
  # has no shared retry helper for a gh api read, and the next
  # scheduled run re-reads everything. A failed select job skips
  # every later job (each gates on needs.select.result ==
  # 'success', Gate 97). Gate 97 checks each such fetch.
  # One exception, here only: HTTP 404/410 means the issue was
  # deleted or transferred after the list above was read -- it
  # has no marker to hide, so it leaves the candidate set with a
  # warning rather than wedge every run on a vanished issue.
  if ! gh api "repos/$GITHUB_REPOSITORY/issues/$number/comments" --paginate \
      --jq '.[] | {id, html_url, login: .user.login, association: .author_association, author_association, created_at, body, user: {login: .user.login, type: .user.type}}' \
      2> "$RUNNER_TEMP/board-comments-$number.err" | jq -s '.' \
      > "$RUNNER_TEMP/board-comments-$number.json"; then
    if grep -qE 'HTTP (404|410)' "$RUNNER_TEMP/board-comments-$number.err"; then
      echo "::warning::board-loop: issue #$number is gone (comments fetch returned 404/410) -- dropped from this run's candidates (#557)."
      jq --arg n "$number" 'map(select(.number != ($n|tonumber)))' "$RUNNER_TEMP/board-open-issues.json" \
        > "$RUNNER_TEMP/board-open-issues.tmp"
      mv "$RUNNER_TEMP/board-open-issues.tmp" "$RUNNER_TEMP/board-open-issues.json"
      continue
    fi
    cat "$RUNNER_TEMP/board-comments-$number.err" >&2
    echo "::error::board-loop: could not fetch the comments of issue #$number -- its board item marker cannot be read, so no item is selected this run (#557)."
    exit 1
  fi

  # contracts/in-flight-detection.md "Runtime caller contract":
  # the same per-issue comments call above already carries `body`
  # now, so this accumulation feeds board_eligibility.py's marker
  # scan without a second per-issue comments fetch (research.md D3).
  jq --arg number "$number" --slurpfile comments "$RUNNER_TEMP/board-comments-$number.json" \
    '. + {($number): $comments[0]}' "$RUNNER_TEMP/board-comments-by-issue.json" \
    > "$RUNNER_TEMP/board-comments-by-issue.tmp"
  mv "$RUNNER_TEMP/board-comments-by-issue.tmp" "$RUNNER_TEMP/board-comments-by-issue.json"

  mapfile -t logins < <(jq -r '[.[].actor.login] | unique[]' "$RUNNER_TEMP/board-events-$number.json")
  echo '{}' > "$RUNNER_TEMP/board-assoc-$number.json"
  for login in "${logins[@]}"; do
    if [ "$login" = "$issue_author" ]; then
      association="$issue_author_assoc"
    else
      association="$(jq -r --arg login "$login" \
        '[.[] | select(.login == $login)] | sort_by(.created_at) | last | .association // "NONE"' \
        "$RUNNER_TEMP/board-comments-$number.json")"
    fi
    jq --arg login "$login" --arg assoc "$association" '. + {($login): $assoc}' \
      "$RUNNER_TEMP/board-assoc-$number.json" > "$RUNNER_TEMP/board-assoc-$number.tmp"
    mv "$RUNNER_TEMP/board-assoc-$number.tmp" "$RUNNER_TEMP/board-assoc-$number.json"
  done

  jq --slurpfile assoc "$RUNNER_TEMP/board-assoc-$number.json" \
    'map(. + {actor: (.actor + {association: ($assoc[0][.actor.login] // "NONE")})})' \
    "$RUNNER_TEMP/board-events-$number.json" \
    > "$RUNNER_TEMP/board-events-resolved-$number.json"

  jq --arg number "$number" --slurpfile events "$RUNNER_TEMP/board-events-resolved-$number.json" \
    '. + {($number): $events[0]}' "$RUNNER_TEMP/board-labeled-events.json" \
    > "$RUNNER_TEMP/board-labeled-events.tmp"
  mv "$RUNNER_TEMP/board-labeled-events.tmp" "$RUNNER_TEMP/board-labeled-events.json"
done

# "One item at a time" (User Story 7): an item already mid-flight
# (fix, review round, or a post-push breach's spec-request never
# changes this) is finished before a fresh, merely-older item is
# started, so this run's own oldest-first fallback below never
# starves an in-progress item. FR-001/FR-011: this decision reads
# only the board item marker, never a pull request body --
# board_eligibility.in_flight_candidate() (see the canonical
# comment above that function) is the single home for it.
#
# contracts/in-flight-detection.md "Runtime caller contract" step
# 2: a narrow second pass, scoped to exactly the PR numbers a
# fix-or-later-step marker names -- never a `gh pr list` call,
# never a body/text search. FIX_OR_LATER_STEPS includes
# awaiting-merge (#532), whose PR state select()'s fallback needs
# to tell a still-open handover from a closed/merged one.
pr_numbers_to_check="$(COMMENTS_BY_ISSUE_PATH="$RUNNER_TEMP/board-comments-by-issue.json" python3 - <<'PYEOF'
import json
import os
import sys

sys.path.insert(0, ".github/scripts")
from board_eligibility import marker_names_live_pr
from board_item_marker import read_marker_with_timestamp

with open(os.environ["COMMENTS_BY_ISSUE_PATH"], encoding="utf-8") as fh:
    comments_by_issue = json.load(fh)

pr_numbers = set()
for comments in comments_by_issue.values():
    pair = read_marker_with_timestamp(comments, os.environ["BOT_LOGIN"])
    if pair is None:
        continue
    _created_at, marker = pair
    # A fix-or-later step's PR, or a not-ready handover's
    # (specs/093 D7) -- board_eligibility.marker_names_live_pr().
    if not marker_names_live_pr(marker):
        continue
    try:
        pr_numbers.add(int(marker.get("pr")))
    except (TypeError, ValueError):
        continue

for number in sorted(pr_numbers):
    print(number)
PYEOF
)"

echo '{}' > "$RUNNER_TEMP/board-pr-state-by-number.json"
echo '{}' > "$RUNNER_TEMP/board-pr-head-sha-by-number.json"
if [ -n "$pr_numbers_to_check" ]; then
  while IFS= read -r pr_number; do
    [ -z "$pr_number" ] && continue
    # Issue #564: a 404 leaves the state absent (no such PR); any
    # other error fails the step -- see the select step's
    # per-issue comments fetch above in this file (#557).
    if ! gh api "repos/$GITHUB_REPOSITORY/pulls/$pr_number" \
        > "$RUNNER_TEMP/board-lookup-pr.json" 2> "$RUNNER_TEMP/board-lookup-pr.err"; then
      if grep -qE 'HTTP 404' "$RUNNER_TEMP/board-lookup-pr.err"; then
        continue
      fi
      cat "$RUNNER_TEMP/board-lookup-pr.err" >&2
      echo "::error::board-loop: could not look up PR #$pr_number, named by a board item marker -- its state cannot be read, so no item is selected this run (#564)."
      exit 1
    fi
    # BOARD_PR_STATE_JQ / BOARD_PR_OWNED_JQ -- see this workflow's
    # top-level env: block.
    pr_state="$(jq -r "$BOARD_PR_STATE_JQ" "$RUNNER_TEMP/board-lookup-pr.json")"
    [ -z "$pr_state" ] && continue
    # Issue #555: an OPEN PR that is not this loop's own (e.g.
    # board:owned removed) is recorded as
    # board_eligibility.UNOWNED_OPEN_PR_STATE: never in-flight,
    # and passed over by select()'s fallback until it closes.
    # Issue #1211: a MERGED one that is not this loop's own is
    # board_eligibility.UNOWNED_MERGED_PR_STATE -- never held, since
    # the displacement scan and prove-gate both pass it by.
    if [ "$(jq -r --arg repo "$GITHUB_REPOSITORY" "$BOARD_PR_OWNED_JQ" "$RUNNER_TEMP/board-lookup-pr.json")" != "true" ]; then
      case "$pr_state" in
        OPEN) pr_state="OPEN_UNOWNED" ;;
        MERGED) pr_state="MERGED_UNOWNED" ;;
      esac
    fi
    jq --arg n "$pr_number" --arg s "$pr_state" '. + {($n): $s}' \
      "$RUNNER_TEMP/board-pr-state-by-number.json" > "$RUNNER_TEMP/board-pr-state-by-number.tmp"
    mv "$RUNNER_TEMP/board-pr-state-by-number.tmp" "$RUNNER_TEMP/board-pr-state-by-number.json"
    # specs/093-not-ready-board-release research.md D4: the same
    # already-fetched PR JSON carries .head.sha -- no new gh call.
    pr_head_sha="$(jq -r '.head.sha // empty' "$RUNNER_TEMP/board-lookup-pr.json")"
    if [ -n "$pr_head_sha" ]; then
      jq --arg n "$pr_number" --arg s "$pr_head_sha" '. + {($n): $s}' \
        "$RUNNER_TEMP/board-pr-head-sha-by-number.json" > "$RUNNER_TEMP/board-pr-head-sha-by-number.tmp"
      mv "$RUNNER_TEMP/board-pr-head-sha-by-number.tmp" "$RUNNER_TEMP/board-pr-head-sha-by-number.json"
    fi
  done <<< "$pr_numbers_to_check"
fi

# spec 108 (contracts/eligibility-and-readmission-delta.md,
# FR-006): board_eligibility.is_excluded()'s re-admission
# carve-out never trusts a cached spec-request state -- resolve
# the live state of every spec-request a disposition:duplicate,
# OPEN issue's own duplicate-step marker names, via
# board_eligibility.spec_request_numbers_to_resolve() -- the
# single home for that scan (CLAUDE.md; never a second, inline
# copy of it here, maintainer review of #791, fold leg-1).
spec_request_numbers_to_check="$(OPEN_ISSUES_PATH="$RUNNER_TEMP/board-open-issues.json" COMMENTS_BY_ISSUE_PATH="$RUNNER_TEMP/board-comments-by-issue.json" python3 - <<'PYEOF'
import json
import os
import sys

sys.path.insert(0, ".github/scripts")
from board_eligibility import spec_request_numbers_to_resolve

with open(os.environ["OPEN_ISSUES_PATH"], encoding="utf-8") as fh:
    open_issues = json.load(fh)
with open(os.environ["COMMENTS_BY_ISSUE_PATH"], encoding="utf-8") as fh:
    comments_by_issue = json.load(fh)

for number in spec_request_numbers_to_resolve(
        open_issues, comments_by_issue, os.environ["BOT_LOGIN"]):
    print(number)
PYEOF
)"

echo '{}' > "$RUNNER_TEMP/board-spec-request-state-by-number.json"
if [ -n "$spec_request_numbers_to_check" ]; then
  while IFS= read -r spec_request_number; do
    [ -z "$spec_request_number" ] && continue
    # 404 tolerance -- see the PR-state lookup above (#564).
    if ! state="$(gh issue view "$spec_request_number" -R "$GITHUB_REPOSITORY" --json state --jq .state 2> "$RUNNER_TEMP/board-lookup-spec-request.err")"; then
      if grep -qE 'HTTP 404' "$RUNNER_TEMP/board-lookup-spec-request.err"; then
        continue
      fi
      cat "$RUNNER_TEMP/board-lookup-spec-request.err" >&2
      echo "::error::board-loop: could not look up spec-request #$spec_request_number, named by a disposition:duplicate issue's own marker -- its state cannot be read, so no item is selected this run."
      exit 1
    fi
    [ -z "$state" ] && continue
    jq --arg n "$spec_request_number" --arg s "$state" '. + {($n): $s}' \
      "$RUNNER_TEMP/board-spec-request-state-by-number.json" > "$RUNNER_TEMP/board-spec-request-state-by-number.tmp"
    mv "$RUNNER_TEMP/board-spec-request-state-by-number.tmp" "$RUNNER_TEMP/board-spec-request-state-by-number.json"
  done <<< "$spec_request_numbers_to_check"
fi

jq -n --slurpfile issues "$RUNNER_TEMP/board-open-issues.json" \
  --slurpfile events "$RUNNER_TEMP/board-labeled-events.json" \
  --slurpfile comments "$RUNNER_TEMP/board-comments-by-issue.json" \
  --slurpfile pr_states "$RUNNER_TEMP/board-pr-state-by-number.json" \
  --slurpfile pr_head_shas "$RUNNER_TEMP/board-pr-head-sha-by-number.json" \
  --slurpfile spec_request_states "$RUNNER_TEMP/board-spec-request-state-by-number.json" \
  --arg bot_login "$BOT_LOGIN" \
  '{open_issues: $issues[0], labeled_events_by_issue: $events[0],
    comments_by_issue: $comments[0], pr_state_by_number: $pr_states[0],
    pr_head_sha_by_number: $pr_head_shas[0],
    spec_request_state_by_number: $spec_request_states[0],
    bot_login: $bot_login}' \
  > "$RUNNER_TEMP/board-eligibility-input.json"

# An unhandled exception here has no traceback on stdout, and
# $RUNNER_TEMP/board-eligibility-provenance.json is otherwise
# only ever read for .decided_by_marker/.multiple_found below --
# without this check, a crash would leave issue_number empty and
# this step would silently report "nothing to do" instead of
# surfacing the crash.
if ! issue_number="$(python3 .github/scripts/board_eligibility.py < "$RUNNER_TEMP/board-eligibility-input.json" 2>"$RUNNER_TEMP/board-eligibility-provenance.json")"; then
  echo "::error::board_eligibility.py failed -- stderr follows" >&2
  cat "$RUNNER_TEMP/board-eligibility-provenance.json" >&2
  exit 1
fi

# FR-005/spec.md US1 AS3: the run's record says the marker is
# why, not just which issue -- board_eligibility.py's main()
# already computed this alongside the selection itself (single
# home; not re-derived here).
decided_by_marker="$(jq -r '.decided_by_marker' "$RUNNER_TEMP/board-eligibility-provenance.json")"
multiple_found="$(jq -r '.multiple_found' "$RUNNER_TEMP/board-eligibility-provenance.json")"

if [ -z "$issue_number" ]; then
  echo "board-loop: nothing to do -- no eligible, non-excluded open issue." >> "$GITHUB_STEP_SUMMARY"
  echo "issue-number=" >> "$GITHUB_OUTPUT"
else
  if [ "$decided_by_marker" = "true" ]; then
    echo "board-loop: selected issue #$issue_number -- in-flight board item marker." >> "$GITHUB_STEP_SUMMARY"
  else
    echo "board-loop: selected issue #$issue_number -- oldest-first eligibility scan." >> "$GITHUB_STEP_SUMMARY"
  fi
  echo "issue-number=$issue_number" >> "$GITHUB_OUTPUT"
fi

if [ "$multiple_found" = "true" ]; then
  echo "board-loop: more than one issue qualified as in-flight -- selected the one with the newest marker (FR-005)." >> "$GITHUB_STEP_SUMMARY"
fi
# specs/093-not-ready-board-release FR-011: name every item a
# not-ready hold passed over, and why (board_eligibility.py's own
# decision, not re-derived here).
jq -r '(.not_ready_held // [])[] | "board-loop: passed over issue #\(.issue) -- \(.reason) (specs/093 FR-011)."' \
  "$RUNNER_TEMP/board-eligibility-provenance.json" >> "$GITHUB_STEP_SUMMARY" || true

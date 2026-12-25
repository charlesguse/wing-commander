set -uo pipefail
echo "board-loop: Maintenance backlog lines switch = ${BACKLOG_LINES_SWITCH:-unset}." >> "$GITHUB_STEP_SUMMARY"
fetch_tracking() {
  gh api "repos/$GITHUB_REPOSITORY/issues" -X GET --paginate -f state=open -f labels=disposition:tracking -f per_page=100 \
    --jq '.[] | select(has("pull_request") | not) | {number, title, body: (.body // ""), author: {login: .user.login}, authorAssociation: .author_association, labels: [.labels[] | {name}], state: (.state | ascii_upcase)}' \
    | jq -s '.' > "$RUNNER_TEMP/board-tracking-issues.json"
}
if ! fetch_tracking; then
  echo "::error::board-loop: could not list the open disposition:tracking issues -- no backlog line is taken this run (specs/121 FR-002)."
  exit 1
fi

# specs/149 FR-004/FR-004a/FR-005: a maintainer's reply to a
# one-decision question binds the line (`asked` -> `answered`),
# and a later qualifying reply gets the App's not-taken note.
# board_decision_answer.py is the one home of what counts as an
# answer; this step only reads and writes. The App-authored line
# marker is posted BEFORE the line is annotated, so a retry after
# a failed edit finds the binding already recorded. A failure here
# leaves the line `asked` for the next run.
backlog_now="$(python3 -c 'import json, os, sys; sys.path.insert(0, ".github/scripts"); from board_backlog_lines import resolve_backlog; n, _r = resolve_backlog(json.load(open(os.environ["RUNNER_TEMP"] + "/board-tracking-issues.json", encoding="utf-8")), os.environ["BOT_LOGIN"]); print(n or "")' 2>/dev/null || true)"
if [ -n "$backlog_now" ] && [ "${BACKLOG_LINES_SWITCH:-}" = "true" ]; then
  answers_applied=false
  if gh api "repos/$GITHUB_REPOSITORY/issues/$backlog_now/comments" --paginate \
      --jq '.[] | {id, html_url, created_at, body, author_association, user: {login: .user.login, type: .user.type}}' \
      | jq -s '.' > "$RUNNER_TEMP/board-backlog-comments-full.json"; then
    answer_actions="$(jq -n --slurpfile c "$RUNNER_TEMP/board-backlog-comments-full.json" \
      --slurpfile t "$RUNNER_TEMP/board-tracking-issues.json" --argjson n "$backlog_now" --arg bot "$BOT_LOGIN" \
      '{comments: $c[0], body: ($t[0][] | select(.number == $n) | .body), bot_login: $bot}' \
      | python3 .github/scripts/board_decision_answer.py answers)" || answer_actions="[]"
    while read -r action; do
      [ -n "$action" ] || continue
      kind="$(jq -r '.result.kind' <<<"$action")"
      aid="$(jq -r '.line_id' <<<"$action")"
      reply="$(jq -r '.result.comment_id' <<<"$action")"
      if [ "$kind" = "answered" ]; then
        option="$(jq -r '.result.option' <<<"$action")"
        text="$(jq -r '.text' <<<"$action")"
        marker="$(python3 -c 'import sys; sys.path.insert(0, ".github/scripts"); import board_decision_answer as b; print(b.render_line_marker(sys.argv[1], sys.argv[2], int(sys.argv[3]), False, sys.argv[4]))' "$aid" "$option" "$reply" "$text")" \
          || { echo "::warning::board-loop: the line marker for $aid could not be rendered -- it stays asked."; continue; }
        # A retry after a failed line edit finds its marker posted
        # already: only the edit runs again, never a second marker.
        if ! jq -e --arg m "$marker" 'any(.[]; (.user.type == "Bot") and ((.body // "") | contains($m)))' "$RUNNER_TEMP/board-backlog-comments-full.json" >/dev/null; then
          gh issue comment "$backlog_now" -R "$GITHUB_REPOSITORY" \
            --body "$(printf 'Board loop: maintainer answer taken for backlog line `%s` (option `%s`).\n\n%s' "$aid" "$option" "$marker")" \
            || { echo "::warning::board-loop: the line marker for $aid could not be posted -- it stays asked."; continue; }
        fi
        if [ "$(python3 .github/scripts/board_backlog_edit.py --issue "$backlog_now" --op answer --line-id "$aid" --detail "$option $reply")" = "applied" ]; then
          answers_applied=true
          echo "board-loop: backlog line $aid answered with option $option (specs/149 FR-005)." >> "$GITHUB_STEP_SUMMARY"
        fi
      elif [ "$kind" = "not_taken" ]; then
        gh issue comment "$backlog_now" -R "$GITHUB_REPOSITORY" \
          --body "$(printf 'Board loop: a later reply (comment %s) on backlog line `%s` was not taken -- the first maintainer answer already binds the line (specs/149 FR-004a).\n\n<!-- wing-commander-not-taken id=%s reply=%s -->' "$reply" "$aid" "$aid" "$reply")" || true
      fi
    done < <(jq -c '.[]' <<<"$answer_actions")
  fi
  if [ "$answers_applied" = true ] && ! fetch_tracking; then
    echo "::error::board-loop: could not list the open disposition:tracking issues after an answer -- no backlog line is taken this run (specs/121 FR-002)."
    exit 1
  fi
fi
# FR-025: Principle X read fresh from the default branch; an
# unreadable constitution is null, which refuses a new claim.
if gh api "repos/$GITHUB_REPOSITORY/contents/.specify/memory/constitution.md" \
    -H "Accept: application/vnd.github.raw+json" > "$RUNNER_TEMP/board-constitution.md" 2>/dev/null; then
  constitution_path="$RUNNER_TEMP/board-constitution.md"
else
  constitution_path=""
fi

request="$(TRACKING_PATH="$RUNNER_TEMP/board-tracking-issues.json" \
  COMMENTS_BY_ISSUE_PATH="$RUNNER_TEMP/board-comments-by-issue.json" \
  CONSTITUTION_PATH="$constitution_path" python3 - <<'PYEOF'
import json
import os
import sys

sys.path.insert(0, ".github/scripts")
from board_backlog_lines import resolve_backlog

with open(os.environ["TRACKING_PATH"], encoding="utf-8") as fh:
    tracking = json.load(fh)
with open(os.environ["COMMENTS_BY_ISSUE_PATH"], encoding="utf-8") as fh:
    comments_by_issue = json.load(fh)
constitution = None
if os.environ.get("CONSTITUTION_PATH"):
    with open(os.environ["CONSTITUTION_PATH"], encoding="utf-8") as fh:
        constitution = fh.read()
backlog, _reason = resolve_backlog(tracking, os.environ["BOT_LOGIN"])
print(json.dumps({
    "tracking_issues": tracking,
    "comments": comments_by_issue.get(str(backlog)) or [] if backlog else [],
    "bot_login": os.environ["BOT_LOGIN"],
    "issue_selected": os.environ.get("ISSUE_SELECTED") == "true",
    "switch": os.environ.get("BACKLOG_LINES_SWITCH") or "",
    "paused": os.environ.get("LOOP_PAUSED") or "",
    "constitution_text": constitution,
}))
PYEOF
)" || { echo "::error::board-loop: the backlog line request could not be built -- no backlog line is taken this run (specs/121)."; exit 1; }

# specs/139 FR-006/FR-008, FR-012: the live state and head branch
# of every PR a line's newest loop marker names, and board-loop's
# queued or running runs, are read here; the rule over them is
# board_backlog_lines.decide_line_item() alone, which matches a
# run to a line by the PR's head branch. A PR whose state cannot be
# read is "unreadable" and changes nothing; a run list not read in
# full means a merged PR waits.
pr_states='{}'
pr_branches='{}'
while read -r named_pr; do
  [ -n "$named_pr" ] || continue
  pr_view="$(gh pr view "$named_pr" -R "$GITHUB_REPOSITORY" --json state,mergedAt,headRefName \
    --jq '[(if .mergedAt != null then "merged" elif .state == "CLOSED" then "closed" elif .state == "OPEN" then "open" else "unreadable" end), (.headRefName // "")] | @tsv' 2>/dev/null)" || pr_view=unreadable
  pr_state="" pr_branch=""
  IFS=$'\t' read -r pr_state pr_branch <<<"$pr_view" || true
  pr_states="$(jq -c --arg n "$named_pr" --arg s "${pr_state:-unreadable}" '. + {($n): $s}' <<<"$pr_states")"
  pr_branches="$(jq -c --arg n "$named_pr" --arg b "$pr_branch" '. + {($n): $b}' <<<"$pr_branches")"
done < <(jq '. + {op: "line-prs"}' <<<"$request" | python3 .github/scripts/board_backlog_lines.py | jq -r '.[]')
# The round-4 review of #1517: every page of every non-completed
# status, never a capped list that can drop an older active run,
# and the workflow_dispatch runs too, so a directed prove run in
# flight holds a second proof (board_backlog_lines.active_run_summary()).
runs_unknown=false
: > "$RUNNER_TEMP/board-line-active-runs.jsonl"
for run_status in queued in_progress waiting pending requested; do
  GH_TOKEN="$RUN_TOKEN" gh api "repos/$GITHUB_REPOSITORY/actions/workflows/board-loop.yml/runs" -X GET --paginate \
    -f status="$run_status" -f per_page=100 \
    --jq '.workflow_runs[] | {id, event, head_branch, display_title}' \
    >> "$RUNNER_TEMP/board-line-active-runs.jsonl" || runs_unknown=true
done
run_summary="$(jq -s --arg own "$GITHUB_RUN_ID" '{op: "active-runs", runs: ., own_run_id: $own}' \
  "$RUNNER_TEMP/board-line-active-runs.jsonl" | python3 .github/scripts/board_backlog_lines.py)" \
  || { runs_unknown=true; run_summary='{"active_runs": [], "prove_runs_active": false}'; }
decision="$(jq -c --argjson summary "$run_summary" --argjson states "$pr_states" --argjson branches "$pr_branches" --argjson unknown "$runs_unknown" \
  '. + {op: "line-item", pr_states: $states, pr_branches: $branches, active_runs: $summary.active_runs,
        prove_runs_active: $summary.prove_runs_active, runs_unknown: $unknown}' <<<"$request" \
  | python3 .github/scripts/board_backlog_lines.py)" \
  || { echo "::error::board-loop: the backlog line decision failed -- no backlog line is taken this run (specs/121)."; exit 1; }

action="$(jq -r '.action' <<<"$decision")"
backlog="$(jq -r '.issue // empty' <<<"$decision")"
line_id="$(jq -r '.line_id // empty' <<<"$decision")"
reason="$(jq -r '.reason // empty' <<<"$decision")"
# #557: only a readable decision may end this step in success --
# an unreadable one, or a resume or claim naming no line, fails it,
# and the item step below then starts no item.
case "$action" in
  none) ;;
  resume|claim)
    if [ -z "$backlog" ] || [ -z "$line_id" ]; then
      echo "::error::board-loop: the backlog line decision '$action' names no line -- no item is started this run (#557)."
      exit 1
    fi
    ;;
  *)
    echo "::error::board-loop: the backlog line decision is unreadable (action '$action') -- no item is started this run (#557)."
    exit 1
    ;;
esac

# FR-016: a line taken from the loop (ticked by hand, deleted or
# its id duplicated) gets one stand-down record; its stood-down
# marker ends the line's active state, so it is never repeated.
mapfile -t stand_downs < <(jq -r '.stand_down[]' <<<"$decision")
for gone in "${stand_downs[@]}"; do
  marker="$(python3 .github/scripts/board_item_marker.py --step stood-down --line "$gone")" \
    || { echo "::error::board-loop: the stand-down marker for backlog line $gone could not be rendered -- nothing is posted (#786)."; exit 1; }
  note="$(python3 .github/scripts/board_backlog_edit.py --issue "$backlog" --op work --line-id "$gone" --report-text stand_down)" \
    || { echo "::error::board-loop: the stand-down note for backlog line $gone could not be rendered -- nothing is posted."; exit 1; }
  if gh issue comment "$backlog" -R "$GITHUB_REPOSITORY" --body "$(printf '%s\n\n%s' "$note" "$marker")"; then
    echo "board-loop: stood down from backlog line $gone on #$backlog -- it is ticked, gone or duplicated (specs/121 FR-016)." >> "$GITHUB_STEP_SUMMARY"
  fi
done

# #1135 option (c): a held line a maintainer released (its id is
# on no line, its newest marker is the hold's stalled one) ends its
# held attempt: board_backlog_lines.release_attempt() closes that
# attempt's open PR, keeping its branch, and records the release.
# Until that is final no new line is claimed, so a released line is
# not claimed fresh beside a PR the loop can still close (one its
# token refuses is named in the record for a maintainer); the next
# run retries.
release_pending=false
mapfile -t released < <(jq -r '.released[]' <<<"$decision")
for gone in "${released[@]}"; do
  if outcome="$(python3 .github/scripts/board_backlog_lines.py --release-attempt "$backlog" "$gone")"; then
    echo "board-loop: backlog line $gone on #$backlog was released -- $outcome (#1135)." >> "$GITHUB_STEP_SUMMARY"
  else
    release_pending=true
    echo "::warning::board-loop: released backlog line $gone's attempt could not be ended this run -- no new line is claimed until it is (#1135)."
  fi
done

# specs/149 FR-005b/FR-005d/FR-005e: a held answered line whose
# token was deleted by hand gets its `answered` token back from
# the App's line marker; an answered or asked line whose token was
# deleted otherwise is withdrawn -- one App-authored record, and a
# later reply on it is ignored.
while read -r item; do
  [ -n "$item" ] || continue
  rid="$(jq -r '.line_id' <<<"$item")"
  python3 .github/scripts/board_backlog_edit.py --issue "$backlog" --op restore --line-id "$rid" \
    --detail "$(jq -r '.text' <<<"$item")" --url "$(jq -r '"\(.option) \(.answer)"' <<<"$item")" >/dev/null \
    && echo "board-loop: backlog line $rid's answered token was restored from its marker (specs/149 FR-005d)." >> "$GITHUB_STEP_SUMMARY"
done < <(jq -c '.restore[]?' <<<"$decision")
mapfile -t withdrawn < <(jq -r '.withdrawn[]?' <<<"$decision")
for gone in "${withdrawn[@]}"; do
  gh issue comment "$backlog" -R "$GITHUB_REPOSITORY" \
    --body "$(printf 'Board loop: the decision on backlog line `%s` is withdrawn -- its token was removed from the line. A later reply on it is ignored.\n\n<!-- wing-commander-withdrawn id=%s -->' "$gone" "$gone")" \
    && echo "board-loop: backlog line $gone's decision was withdrawn (specs/149 FR-005e)." >> "$GITHUB_STEP_SUMMARY"
done

# specs/139 FR-002/FR-003: a line no qualifying loop marker names is
# a session's. It is reported once per run and never resumed,
# selected, held, ticked or edited; a person releases it with
# board_backlog_edit.py --op release.
mapfile -t outside < <(jq -r '.claimed_outside[]' <<<"$decision")
for gone in "${outside[@]}"; do
  [ -n "$gone" ] || continue
  echo "board-loop: backlog line $gone on #$backlog is claimed outside the loop -- no loop marker names it, so it is left alone until a person releases it (specs/139 FR-002)." >> "$GITHUB_STEP_SUMMARY"
done
# specs/139 FR-019: a hold whose marker names no PR is reported and
# left for a person to release.
mapfile -t unrecorded < <(jq -r '.unrecorded_holds[]' <<<"$decision")
for gone in "${unrecorded[@]}"; do
  [ -n "$gone" ] || continue
  echo "board-loop: backlog line $gone on #$backlog is held with no PR recorded -- nothing is ticked or released; a person releases it (specs/139 FR-019)." >> "$GITHUB_STEP_SUMMARY"
done
jq -r '.notes[]' <<<"$decision" | while read -r note_line; do
  echo "board-loop: $note_line (specs/139)." >> "$GITHUB_STEP_SUMMARY"
done

# specs/139 FR-006..FR-011: the recoveries decide_line_item() asked
# for, each through board_backlog_edit's helper and each recorded
# once. A release clears the line first, then posts the `recovered`
# marker that ends the evidence (so a failed release is retried and
# a failed record never strands the line); a tick ends the evidence
# itself. A merged fix gets one directed recovery proof run, never a
# second: its outcome is noted on the ticked line, which the prove
# run clears when it proves the merge.
# Clears a line's claim or hold through the helper, never by a
# direct body edit; the decision already weighed the marker.
unclaim() {
  # Success only when the helper printed "applied": a stand_down
  # (line ticked, gone or duplicated) released nothing.
  local out
  out="$(jq -n --argjson issue "$backlog" --arg id "$1" '{op: "recover-release", issue: $issue, line_id: $id}' \
    | python3 .github/scripts/board_backlog_lines.py)" || return 1
  [ "$out" = '"applied"' ]
}
mapfile -t recoveries < <(jq -c '.recover[]' <<<"$decision")
for rec in "${recoveries[@]}"; do
  [ -n "$rec" ] || continue
  rid="$(jq -r '.line_id' <<<"$rec")"
  rpr="$(jq -r '.pr' <<<"$rec")"
  ract="$(jq -r '.action' <<<"$rec")"
  rproof="$(jq -r '.proof' <<<"$rec")"
  rnot_proven="$(jq -r '.not_proven // empty' <<<"$rec")"
  rproof_url="$(jq -r '.proof_url // empty' <<<"$rec")"
  case "$ract" in
    release)
      # The round-4 review of #1517: a failed render names why (#786)
      # and skips this line only, as a failed release does below;
      # its `exit 1` ends the subshell, never the step, so the
      # other recoveries and the claim or resume still run.
      if ! (
        python3 .github/scripts/board_item_marker.py --step recovered --pr "$rpr" --line "$rid" > "$RUNNER_TEMP/board-recovered-marker.txt" \
          || { echo "::error::board-loop: backlog line $rid's recovered marker for PR #$rpr could not be rendered -- nothing is released this run (#786)."; exit 1; }
      ); then
        echo "::warning::board-loop: backlog line $rid is not released this run -- the next run retries (specs/139 FR-007)."
        continue
      fi
      marker="$(cat "$RUNNER_TEMP/board-recovered-marker.txt")"
      if ! unclaim "$rid"; then
        echo "::warning::board-loop: backlog line $rid's closed PR #$rpr could not be recovered this run -- the next run retries (specs/139 FR-007)."
        continue
      fi
      posted=false
      for _attempt in 1 2 3; do
        if gh issue comment "$backlog" -R "$GITHUB_REPOSITORY" \
            --body "$(printf 'Board loop: backlog line `%s` released -- its pull request #%s was closed without merging, so the line is triaged again from main (specs/139).\n\n%s' "$rid" "$rpr" "$marker")"; then
          posted=true
          break
        fi
      done
      if [ "$posted" = true ]; then
        echo "board-loop: backlog line $rid on #$backlog released -- PR #$rpr closed without merging; the line is triaged again from main (specs/139 FR-007)." >> "$GITHUB_STEP_SUMMARY"
      else
        echo "::warning::board-loop: backlog line $rid was released, but its recovered record for PR #$rpr could not be posted (specs/139 FR-007)."
      fi
      ;;
    tick)
      tick_out="$(jq -n --argjson issue "$backlog" --arg id "$rid" --argjson pr "$rpr" \
          '{op: "tick-fixed", issue: $issue, line_id: $id, pr: $pr, decided: "merged; the merge run did not tick it"}' \
          | python3 .github/scripts/board_backlog_lines.py)" || tick_out=failed
      if [ "$tick_out" != '"applied"' ]; then
        echo "::error::board-loop: backlog line $rid's merged PR #$rpr could not be ticked this run ($tick_out) -- no proof run is driven; the next run retries (specs/139 FR-009)."
        continue
      fi
      echo "board-loop: backlog line $rid on #$backlog ticked -- PR #$rpr merged and no run for it is active (specs/139 FR-008)." >> "$GITHUB_STEP_SUMMARY"
      if [ "$rproof" = true ]; then
        proof_note="recovery proof run driven, outcome not yet observed"
        if ! GH_TOKEN="$RUN_TOKEN" gh workflow run board-loop.yml -R "$GITHUB_REPOSITORY" \
            -f directed-stage=prove -f directed-issue="$backlog" -f directed-pr="$rpr" -f directed-recovery=true; then
          proof_note="recovery proof run could not be driven"
          echo "::warning::board-loop: backlog line $rid's recovery proof run for PR #$rpr could not be driven -- recorded as not proven, never retried (specs/139 FR-010)."
        fi
        jq -n --argjson issue "$backlog" --arg id "$rid" --arg detail "$proof_note" \
          '{op: "note-proof", issue: $issue, line_id: $id, detail: $detail}' \
          | python3 .github/scripts/board_backlog_lines.py >/dev/null \
          || echo "::warning::board-loop: backlog line $rid's proof note for PR #$rpr could not be recorded (specs/139 FR-010)."
      elif [ -n "$rnot_proven" ]; then
        jq -n --argjson issue "$backlog" --arg id "$rid" --arg detail "$rnot_proven" --arg url "$rproof_url" \
          '{op: "note-proof", issue: $issue, line_id: $id, detail: $detail, url: $url}' \
          | python3 .github/scripts/board_backlog_lines.py >/dev/null \
          || echo "::warning::board-loop: backlog line $rid is ticked but its proof outcome ($rnot_proven) for PR #$rpr could not be recorded (specs/121 FR-011)."
      fi
      ;;
  esac
done

case "$action" in
  resume)
    echo "board-loop: selected backlog line $line_id on #$backlog -- claimed, still the current item (specs/121 FR-006)." >> "$GITHUB_STEP_SUMMARY"
    ;;
  claim)
    if [ "$release_pending" = true ]; then
      echo "board-loop: no backlog line claimed -- a released line's attempt is not ended yet (#1135)." >> "$GITHUB_STEP_SUMMARY"
      exit 0
    fi
    text="$(jq -r '.text' <<<"$decision")"
    # specs/149 FR-005c: an answered line keeps its id; it goes
    # answered -> in-progress and the fix reads its bound option
    # from the App's line marker.
    if [ "$(jq -r '.answered != null' <<<"$decision")" = "true" ]; then
      claim="$(jq -n --argjson issue "$backlog" --arg id "$line_id" \
        '{op: "progress", issue: $issue, line_id: $id, detail: ""}' \
        | python3 .github/scripts/board_backlog_lines.py)" || claim="failed"
    else
      claim="$(jq -n --argjson issue "$backlog" --arg id "$line_id" --arg text "$text" \
        '{op: "claim", issue: $issue, line_id: $id, detail: $text}' \
        | python3 .github/scripts/board_backlog_lines.py)" || claim="failed"
    fi
    # A claim that could not be written fails the step, as a failed line
    # read does (#557): a green run that takes nothing, hour after hour,
    # looks the same as an empty backlog. The write can have landed with only
    # its read-back failing, and a claim with no loop marker is never moved
    # again (specs/139 FR-005), so a fresh claim is released first. A release
    # would drop an answered line's answer, so it is left: a later run resumes
    # it, unless its newest marker is still an earlier hold's.
    if [ "$claim" = "failed" ]; then
      if [ "$(jq -r '.answered != null' <<<"$decision")" = "true" ]; then
        echo "::error::board-loop: answered backlog line $line_id on #$backlog may be left claimed -- if it is and the next run does not resume it, a person sets its token back to: answered $(jq -r '"\(.answered.option) \(.answered.answer)"' <<<"$decision") (specs/149 FR-005c)."
      elif ! unclaim "$line_id"; then
        echo "::error::board-loop: backlog line $line_id on #$backlog may be left claimed with no loop marker -- if it is, a person releases it with board_backlog_edit.py --op release (specs/139 FR-005)."
      fi
      echo "::error::board-loop: backlog line $line_id on #$backlog could not be claimed -- nothing is taken this run (specs/121 FR-015)."
      exit 1
    fi
    if [ "$claim" != '"applied"' ]; then
      echo "board-loop: could not claim a backlog line on #$backlog ($claim) -- nothing is taken this run (specs/121 FR-015)." >> "$GITHUB_STEP_SUMMARY"
      exit 0
    fi
    # FR-009: the line's board state starts here, keyed by its id.
    # specs/139 FR-005: a claim whose first marker is missing would
    # read as a session's claim and never be moved again, so the
    # loop releases it in this same run, visibly, when the marker
    # cannot be rendered or posted.
    marker="$(python3 .github/scripts/board_item_marker.py --step triage --line "$line_id")" \
      || { echo "::error::board-loop: backlog line $line_id was claimed but its first marker could not be rendered -- the claim is released again, a candidate next run (#786, specs/139 FR-005)."; unclaim "$line_id"; exit 1; }
    if ! gh issue comment "$backlog" -R "$GITHUB_REPOSITORY" \
        --body "$(printf 'Board loop: claimed backlog line `%s` -- no eligible issue was waiting (specs/121).\n\n%s' "$line_id" "$marker")"; then
      if unclaim "$line_id"; then
        echo "board-loop: backlog line $line_id on #$backlog was claimed, but its first marker could not be posted, so the claim is released again; the line is a candidate next run (specs/139 FR-005)." >> "$GITHUB_STEP_SUMMARY"
      else
        echo "::error::board-loop: backlog line $line_id is claimed but neither its first marker could be posted nor the claim released -- a person releases it with board_backlog_edit.py --op release (specs/139 FR-005)."
      fi
      exit 0
    fi
    echo "board-loop: selected backlog line $line_id on #$backlog -- oldest unclaimed line, no eligible issue waiting (specs/121 FR-001/FR-004)." >> "$GITHUB_STEP_SUMMARY"
    ;;
  none)
    [ -n "$reason" ] && echo "board-loop: no backlog line taken -- $reason." >> "$GITHUB_STEP_SUMMARY"
    exit 0
    ;;
esac
{
  echo "issue-number=$backlog"
  echo "line-id=$line_id"
} >> "$GITHUB_OUTPUT"

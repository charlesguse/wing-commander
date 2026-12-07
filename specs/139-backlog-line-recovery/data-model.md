# Data Model: Backlog Line Recovery (139)

## Inputs to `decide_line_item(request)`
Existing: tracking_issues, comments, bot_login, issue_selected, switch, paused, constitution_text.
Added:
- `pr_states`: `{pr: "open" | "merged" | "closed" | "unreadable"}`. A PR absent from the map is unreadable.
- `active_runs`: the PR numbers (or branches) with a queued or running board-loop run.

## Decision table axes (FR-013)
- **Line state**: in-progress (unchecked) or held.
- **Newest loop marker**: none, active, awaiting-merge or handed-over, held (stalled), merged or prove, let-go.
- **PR state**: open, merged, closed, unreadable, none named.

Outcomes:
| Outcome | When |
|---|---|
| resume | An active-step marker. The PR state does not move it, except that a closed PR releases it (FR-006). |
| claimed-outside | Marker none or let-go. Reported only. |
| release | The marker's PR is closed and not merged, at any non-let-go step that names a PR. Records `recovered`. |
| tick (+proof) | The marker's PR is merged and no run is active, at a held, awaiting-merge, handed-over, merged/prove or active step. |
| wait | The PR is open or unreadable, or a run is still active. The reason goes in the summary. |
| unrecorded-hold | The held marker names no PR. Reported only. |

Every cell has exactly one outcome. The fixture file enumerates the product and fails on a missing cell.

## Output additions
`claimed_outside[]`, `recover[]` ({line_id, pr, action, proof}), `unrecorded_holds[]`, `notes[]`. Existing keys are unchanged.

## Marker changes
- The `stalled` marker carries `pr` when a hold leaves a PR open (FR-019).
- A new let-go step `recovered` records the closed attempt (PR number) and ends the evidence for that id.

## State transitions
in-progress (loop) → release → candidate, then re-triaged from main.
held → tick, or release when the PR closes.
in-progress (outside) → released only by a person, through the helper.

# Contract: line recovery decision (139)

This is a live contract that gates read.

## `decide_line_item(request) -> dict`
Pure. It reads no network. It acts only on a marker authored by the loop's bot login and a `pr_states` entry for the PR that marker names.

Rules:
1. A qualifying marker is a step in {active, awaiting-merge, handed-over, stalled, merged, prove}. No marker, or a let-go step {stood-down, released, recovered, closed}, means the line is claimed outside. The line goes in `claimed_outside`, and the function does not resume, select, hold, tick or edit it.
2. A qualifying marker that names a PR, with that PR `closed`: `recover` gets `release`.
3. A qualifying marker at stalled, awaiting-merge, handed-over, merged, prove or an active step whose PR is `merged`, with the PR not in `active_runs`: `recover` gets `tick`. The tick is "(fixed by #N)", and `proof` is set when no proof was observed.
4. A PR that is open or unreadable changes nothing. The reason goes in `notes`.
5. A stalled marker with no PR goes in `unrecorded_holds` and nothing moves.
6. Output text names the line id and the PR, and never carries a closing keyword (FR-014).
7. Repeat runs on the same evidence produce no action: the `recovered` marker, or the tick, ends the evidence.

## Amended: `board_backlog_edit.py --op release`
It accepts a held line, an unchecked in-progress line that no qualifying marker names, and an unchecked in-progress line whose newest marker is stalled. It refuses an in-progress line named by another qualifying marker, and a ticked line. The spec 121 contract `specs/121-board-backlog-line-items/contracts/backlog-lines.md` is updated to match.

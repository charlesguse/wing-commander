# Contract: line recovery decision (139)

This is a live contract that gates read.

## `decide_line_item(request) -> dict`
Pure. It reads no network. It acts only on a marker authored by the loop's bot login and a `pr_states` entry for the PR that marker names.

Rules:
1. A qualifying marker is a step in {active, awaiting-merge, handed-over, stalled, merged, prove}. No marker, or a let-go step {stood-down, released, recovered, closed}, means the line is claimed outside. The line goes in `claimed_outside`, and the function does not resume, select, hold, tick or edit it.
2. A qualifying marker that names a PR, with that PR `closed`: `recover` gets `release`.
3. A qualifying marker at stalled, awaiting-merge, handed-over, merged, prove or an active step whose PR is `merged`, with the PR not in `active_runs`: `recover` gets `tick`. The tick is "(fixed by #N)", and `proof` is set when no proof was observed: only a prove-job marker (prove, proven) shows one; a merged marker shows only that the merge job ran. The prove job names no PR on its markers, so a prove or proven marker takes the last PR a qualifying marker named before it (never one from before a let-go step). A `tick` whose newest marker is a prove one also carries `not_proven`, that marker's recorded outcome reason, and `proof_url`, the run its comment links, for failure, not-started and unfinished; the select job writes both on the line in the same edit as the tick (specs/121 FR-011). A run is active for the PR when a queued or running run's head branch is the PR's head branch (`pr_branches`) or names the line id. The line also waits while `prove_runs_active` (a directed prove run is queued or running; such a run names no PR) or `runs_unknown` (the run list was not read in full, every page of every non-completed status) is set; `active_run_summary(rows, own_run_id)` builds `active_runs` and `prove_runs_active` from the raw run rows.
4. A PR that is open or unreadable changes nothing. The reason goes in `notes` for an unreadable PR and for a held line waiting on an open PR; a line the loop still works (resumed or awaiting merge) gets no note for its open PR.
5. A stalled marker with no PR goes in `unrecorded_holds` and nothing moves. A prove or proven marker with no PR on it or on any qualifying marker of the same attempt gets a note and its line is not resumed: no job works a line at those steps, so resuming it would hold the board with every run green (#889). For the same reason such a line is not resumed while its PR is unreadable; it waits, with rule 4's note.
6. Output text names the line id and the PR, and never carries a closing keyword (FR-014).
7. Repeat runs on the same evidence produce no action: the `recovered` marker, or the tick, ends the evidence.

## Amended: `board_backlog_edit.py --op release`
It accepts a held line, an unchecked in-progress line that no qualifying marker names, and an unchecked in-progress line whose newest marker is stalled. It refuses an in-progress line named by another qualifying marker, and a ticked line. With `--bot-login` given, an issue that carries board item markers none of which that login posted is refused (exit 1), never read as unmarked. The spec 121 contract `specs/121-board-backlog-line-items/contracts/backlog-lines.md` is updated to match.

## Amended: directed line proof and the backlog close guard
A directed prove run (`workflow_dispatch`, `directed-stage=prove`) whose PR body carries a backlog line reference (`pr_line()`) is a line proof: prove-gate sets the line id from it, refuses a dispatch whose `directed-issue` is not that reference's issue, and does not tick the line again. Before any close, and before prove-gate enters prove with no line id, `board_backlog_lines.py --backlog-close-guard N` refuses (exit 1) when issue N is a `disposition:tracking` issue titled "Maintenance backlog…" and `BOARD_LINE_ID` is unset, or when N cannot be read.

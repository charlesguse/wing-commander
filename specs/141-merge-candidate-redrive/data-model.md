# Data Model: 141-merge-candidate-redrive

## Merge
- `pr` (int), `merge_sha`, `changed_paths` (from `board_prove.changed_paths_from_pull_files`), `driver` (`board-loop` | `merge-redrive`, from the one rule in `board_prove`).
- Needs a run iff `actions_only(changed_paths)[0]`.

## Dispatchable set
- Derived: workflows `is_safe_redrive_target` accepts, minus `board-loop.yml`, paused wrappers and agent-bearing wrappers. Retains, per dropped workflow, the reason it was dropped (for the notice).

## Dispatch
- `workflow` (basename), `run_id`, `run_sha`, `attempt_token`, `conclusion`, `outcome` (one of `OUTCOME_REASONS`).
- State transitions: `claimed` (comment created) → `dispatched` → `finished(success|failure)` → candidate record; or → set-apart notice for any other end.

## Record / notice (one PR comment, edited in place)
- Marker: `<!-- wing-commander:merge-redrive: {"kind": "candidate|set-apart", "reason": "R", "run": "ID"} -->`.
- Candidate body: run link, workflow, conclusion, run commit (flagging when it differs from the merge commit), the sentence that it is a candidate and not a proof.
- Set-apart body: reason, reaching workflows, "the proof stays manual".

## Attempt status (proof-list entry, states 4 and 5)
- `candidate` (linked run) | `set-apart` (reason) | `none`. `attempt_status(outcome)`: `success`/`failure` → candidate; every other `OUTCOME_REASONS` value and the new `paused`, `agent-bearing`, `not-dispatchable-unattended` → set-apart.

## Unconfirmed candidate (Board status)
- Candidate older than 24 hours with no record comment under spec 124's rule; fields: PR, run, age; sorted oldest first.

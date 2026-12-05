# Contract: record markers and report additions

## Comment marker

First line of every comment this step posts:

```text
<!-- wing-commander:merge-redrive: {"kind": "candidate|set-apart", "reason": "<reason>", "run": "<run id or none>"} -->
```

- The wrapper is `board_item_marker.render_marker()`'s and is read back with `marker_regexes()` / `read_marker_payload()` (the marker's one home, verify-convergence-single-home); `run` is a string.
- `reason` is one of `OUTCOME_REASONS` plus `paused`, `agent-bearing`, `not-dispatchable-unattended`.
- Spec 124's record rule ignores any comment carrying this marker (FR-009).
- Bodies never say a change is proven or not proven.

## Proof list report additions (updates `specs/124-merge-proof-list/contracts/proof-list-report.md`)

- Full form: each state-4/5 entry shows `attempt: candidate (<run link>)`, `attempt: set apart (<reason>)` or `attempt: none`.
- Names-only form: each state-4/5 entry keeps the one word `candidate`, `set apart` or `none`.
- Counts line in both forms: `attempt candidate N · attempt set apart N · attempt none N`, named apart from spec 124's existing "set apart" run count.
- The five-state classification is unchanged.

## Board status addition

A list "Candidate runs nobody has confirmed", oldest first, each with PR, run and age, for candidates older than one day with no record comment.

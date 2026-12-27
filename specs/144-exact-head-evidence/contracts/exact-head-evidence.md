# Contract: Exact-Head Evidence

Live contract (fixed like code). Gates may read it.

## C1. Readiness reviewed-head condition
`evaluate_from_snapshot(snapshot, open_in_scope_findings, backstop_holds,
kill_switch_paused, now=None, reviewed_head=None)` returns
`reviewed_head_matches` and sets `ready` false unless `reviewed_head` is a
non-empty string equal to `snapshot["headRefOid"]`. Reason text:
`the last converged review covered {reviewed|none found}, not head_sha {head}`.
`unmet_class` is `head-moved` when this is the only unmet condition class
that is not self-clearing; the workflow routes it to review at round + 1.

## C2. Shared gate-suite reader
`board_readiness.gate_suite_green(rollup)`: SKIPPED `lint` entries are
passed over; remaining entries read under `latest_per_check`; green only
when at least one remains and every one is SUCCESS or NEUTRAL. All callers
(board readiness, audit, lifecycle readiness, lifecycle merge gate, board
merge) use it; none keeps its own copy. `gate_suite_pending` is unchanged.
lint-workflows.yml is unchanged.

## C3. Audit review condition
For `board-fix` merges the review condition is met only when
`last_converged_review_head(...) == pr_info["last_head"]`. No review rounds
recorded → unmet with reason. Re-auditing the existing corpus may only move
conditions from met to unmet/unreadable (SC-005).

## C4. Round budget
Before a loop-started review round the review job checks
`round > BOARD_LOOP_ROUND_BUDGET`; if so it runs no review, posts the
`budget-spent` stall and marker and adds `board:stalled`. Directed runs are
exempt and write no marker that changes `round`. Removing `board:stalled`
(clauses 2b and 0.5a) starts a fresh budget.

## C5. Hold carry and resolution
A readiness-step marker written while an unresolved durable record exists
carries `nr_head_sha`, `nr_class`, `nr_count` unchanged. A directed review
clears only `self-clearing` records. A durable hold lifts only when the live
head differs from `nr_head_sha` or a person (non-bot actor of the
`board:stalled` removal) clears it; the marker then records
`nr_cleared_head_sha` and `nr_cleared_by`.

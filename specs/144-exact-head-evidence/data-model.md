# Data Model: Exact-Head Evidence

## Judged head
- `head_sha`: string, the PR head read once (`headRefOid`) for readiness;
  `last_head` (spec 125) for an audit. Never the squash commit.

## Reviewed head
- Source: `board_item_marker.last_converged_review_head(pr, comments, bot)`.
- Value: 40-hex SHA or None. Malformed or non-commit value = None.
- Rule: match iff `reviewed_head == judged head` (string equality).

## Readiness decision (extends `evaluate_from_snapshot` result)
| Field | Type | Notes |
|---|---|---|
| `reviewed_head` | str or None | new |
| `reviewed_head_matches` | bool | new; added to `CONDITIONS` |
| `unmet_class` | `self-clearing` / `durable` / `head-moved` / None | `head-moved` is new: route to review at round + 1, no hold |
| `unmet_reason` | str | names both heads, or "no converged review found" |

## Gate-suite aggregate result
- Entry: `{name: "lint", workflowName: "lint · workflows", state, startedAt, detailsUrl}`.
- Reading: drop SKIPPED `lint` entries; apply `latest_per_check`; green iff
  at least one entry remains and all remaining are SUCCESS/NEUTRAL.
  Pending (no `lint` at all but other units) stays `gate_suite_pending`.

## Round budget state
- `round` (int, marker), `BOARD_LOOP_ROUND_BUDGET` (5).
- Transition: loop-started review with `round > budget` and not directed
  → stalled (`budget-spent`), `board:stalled` added. Person removes
  `board:stalled` (clauses 2b, 0.5a) → round resets to a fresh budget.
- Directed reviews: never counted, never write a round-changing marker.

## Durable not-ready record (marker fields, spec 093)
- `nr_head_sha`, `nr_class` (`durable`/`self-clearing`), `nr_count`, `nr_reason`.
- New resolution fields: `nr_cleared_head_sha`, `nr_cleared_by` (actor login).
- Transitions:
  - Any readiness-step marker write with an unresolved durable record →
    carries the three `nr_*` fields unchanged.
  - Head differs from `nr_head_sha` → hold lifts (`not_ready_head_moved`);
    the marker records the resolution for that head.
  - Person removes `board:stalled` → hold clears; records actor + head.
  - Directed converged review → carries the record; clears only
    `self-clearing`.
  - A clearing for head A never covers a record later made for head B.

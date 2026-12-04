# Data Model: finalize merge ordering

No stored data changes. These are the values the poll step reads and the decision it makes.

## Finalize run record (read by `gh run list`)

| Field | Source | Use |
|-------|--------|-----|
| `databaseId` | run id | named in verdicts; tie-break |
| `attempt` | run attempt, raised by a re-run | with `databaseId`, keys the two-pass confirmation of a failed run |
| `status` | `queued` / `in_progress` / `completed` (latest attempt) | wait vs decide |
| `conclusion` | `success`, `failure`, `cancelled`, `timed_out`, `startup_failure`, … (empty until completed) | merge only on `success` |
| `displayTitle` | wrapper `run-name`, ends in `(#<issue>)` | binds the run to this attempt's issue |
| `createdAt` | ISO 8601 | picks the current run (greatest) |

**Current finalize run** = the matching record with the greatest `createdAt` (tie: greatest `databaseId`).
Zero matches = "none visible".

## Poll state added

| Variable | Scope | Meaning |
|----------|-------|---------|
| `gate_finalize_wait_since[spec/]` | per gate, `$SECONDS` snapshot or empty | when the issue first carried `stage:review` with the PR mergeable; never reset (FR-007d) |

## Decision (pure function inputs → token)

Inputs: current run status, conclusion, whether the issue carries `stage:stalled`, wait-since, now, allowance.

| Run state | `stage:stalled` on issue | Allowance spent | Token |
|-----------|--------------------------|-----------------|-------|
| completed / success | any | any | `merge` |
| completed / other | yes | any | `stalled` |
| completed / other | no | any | `fail-conclusion` |
| queued, in progress or none visible | any | no | `wait` |
| queued, in progress or none visible | any | yes | `fail-timeout` |

## Transitions

```
stage:review + PR mergeable  ->  start wait clock
current run completed success -> gh pr merge (existing merge rule unchanged)
current run completed non-success -> no merge; fail-incomplete (stage:stalled) | fail-wrong-output
current run still running past allowance -> no merge; fail-wrong-output
```

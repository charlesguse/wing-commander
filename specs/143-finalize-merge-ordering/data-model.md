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
| `updatedAt` | ISO 8601, a completed run's completion | staleness: compared with the final PR's head commit |

The poll also reads the final PR branch's head commit date
(`gh api repos/<repo>/commits/heads/spec/<slug> --jq .commit.committer.date`).

**Current finalize run** = the matching record with the greatest `createdAt` (tie: greatest `databaseId`).
Zero matches = "none visible".
A completed current run whose `updatedAt` is earlier than the head commit date is **stale**: a push
landed after it finished (review fixes ahead of a refresh dispatch that may not be listed yet), so it is
decided as "none visible". The anchor is the run's completion, not its creation, because a run's own
metadata commit lands after it starts and before it completes; a no-op run leaves an older head.

## Poll state added

| Variable | Scope | Meaning |
|----------|-------|---------|
| `gate_finalize_wait_since[spec/]` | per gate, `$SECONDS` snapshot or empty | when the issue first carried `stage:review` with the PR mergeable and the run was not decided (not completed, none visible, stale, or a failure not yet confirmed); never reset (FR-007d) |
| `gate_finalize_failed_run[spec/]` | per gate, `id:attempt` or empty | a failed run seen on the previous pass; any other pass clears it, so a failure is confirmed by two consecutive sightings |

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

# Quickstart: validating finalize merge ordering

## Prerequisites

bash, jq, python3 (the repo's gate harness).

## Run the checks

```
python .github/scripts/run-local-gates.py verify-auto-release-merge-waits-for-finalize-run
python .github/scripts/run-local-gates.py verify-auto-release-gate-waits-for-stage
```

Expected: both pass, and each mutation in the new gate's `MUTATIONS` table fails its suite:

- the run lookup removed (merge on any token)
- the run's status ignored
- a non-success conclusion treated as success
- the null-displayTitle fallback dropped
- the run attempt dropped from the failed-run key
- the failed-run record never cleared
- the stalled-label re-read sleeps after its last read
- the stalled-label re-read ignores the poll budget
- the issue match on the run title dropped
- the newest-run choice reversed to the oldest
- the second-pass confirmation of a failed run dropped
- the finalize lookup failures never accumulated
- the wait left unbounded

The gate also checks, each with its own mutation: the comma-wrapped `stage:stalled` match lives
only in the poll step's `labels_have` (the decision script takes a `STALLED` flag); a successful
finalize lookup clears `gate_last_failure` beside `gate_finalize_failures`; finalize.yml flips the
label before its metadata commit; the wrapper's run-name ends in `(#<issue>)`.

## Scenarios the gate drives (spec.md → test)

| Scenario | Stub | Expect |
|----------|------|--------|
| US1.1 / SC-001 | `stage:review`, run completed success | merges once, no poll delay needed |
| SC-005 | older run completed, newer run in progress | 0 merges until the newer completes |
| SC-005 re-run | same id, status in progress | 0 merges |
| US1.3 / SC-006 | run failure + `stage:stalled` | 0 merges; `fail-incomplete` |
| US1.4–5 / SC-006 | cancelled / `timed_out` / `startup_failure`, no `stage:stalled` | 0 merges; `fail-wrong-output` naming run and conclusion |
| US1.6 / SC-007 | in progress past `GATE_BLOCKED_ALLOWANCE_SECONDS` | 0 merges; `fail-wrong-output` naming run and status |
| SC-004 | success, PR mergeable | merges on the next poll |
| `gh run list` fails 3× | — | existing repeated-failure verdict, no merge |

## US2 / SC-002 (flip-first kept)

finalize.yml is unchanged; `verify-finalize-*` gates that pin step order must still pass in the full
`run-local-gates.py --jobs 4` run.

## After merge (prove-after-merge)

Drive one auto-release run; confirm the poll log shows the finalize run id waited on and the merged
`spec-meta.json` reads `stage: review`.

## Known limit

Between a refresh run's dispatch and its first appearance in `gh run list` the earlier completed run
reads as current (research D2) only when no push to the final PR's branch landed after that run
completed: a completed run older than the branch's head commit is stale and licenses nothing
(data-model.md). A refresh dispatched with no new push is still exposed to that window.

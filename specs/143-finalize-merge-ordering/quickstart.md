# Quickstart: validating finalize merge ordering

## Prerequisites

bash, jq, python3 (the repo's gate harness).

## Run the checks

```
python .github/scripts/run-local-gates.py verify-auto-release-merge-waits-for-finalize-run
python .github/scripts/run-local-gates.py verify-auto-release-gate-waits-for-stage
```

Expected: both pass; the new gate's mutations (no run check, first-listed run only,
`failure` read as success, in-progress read as success, no allowance) each fail it.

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
reads as current (research D2).

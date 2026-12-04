# Contract: finalize-run decision

Internal to this repository (`.github/actions/_shared/` is not the published surface, constitution VII).
Live: fixed like code.

## Script

`.github/actions/_shared/auto-release-e2e-finalize-run-decision.sh`

```
bash auto-release-e2e-finalize-run-decision.sh STATUS CONCLUSION STALLED WAIT_SINCE NOW ALLOWANCE
```

| Arg | Meaning |
|-----|---------|
| `STATUS` | current run's status, or the empty string when no matching run is visible or the current run is stale (completed before the final PR's head commit, data-model.md) |
| `CONCLUSION` | current run's conclusion, empty unless completed |
| `STALLED` | `true` when the issue carries `stage:stalled`, else `false`; the poll computes it with `labels_have`, the single home for the comma-wrapped label match |
| `WAIT_SINCE` | `$SECONDS` snapshot when the wait began, empty on the first observation |
| `NOW` | current `$SECONDS` |
| `ALLOWANCE` | `GATE_BLOCKED_ALLOWANCE_SECONDS` |

Pure: reads only its arguments, never calls `gh`, never writes a verdict.

## Output (one token on stdout, exit 0)

| Token | When | Caller action |
|-------|------|---------------|
| `start` | not completed (or none visible) and `WAIT_SINCE` empty | record `WAIT_SINCE=NOW`; do not merge |
| `wait` | not completed (or none visible), allowance not spent | do not merge |
| `merge` | `STATUS=completed` and `CONCLUSION=success` | proceed to `gh pr merge` |
| `stalled` | completed, non-success, `STALLED=true` | do not merge; the poll's terminal check ends the attempt `fail-incomplete` |
| `fail-conclusion` | completed, non-success, `STALLED=false` | `fail-wrong-output` naming run id and conclusion |
| `fail-timeout` | not completed (or none visible), `NOW - WAIT_SINCE >= ALLOWANCE` | `fail-wrong-output` naming run id and status |

A missing required argument, a `STATUS` other than empty or a run status `gh run list` reports
(`requested`, `queued`, `pending`, `waiting`, `in_progress`, `completed`), a non-integer `NOW`, `ALLOWANCE`
or non-empty `WAIT_SINCE`, or a `STALLED` other than `true`/`false`, exits 2 (loud), like the sibling decision scripts.
A completed run with an empty conclusion is treated as non-success.

## Wrapper contract change

`wing-commander-6-finalize.yml` gains `run-name: "Wing Commander · 6 finalize (#${{ inputs.issue }})"`.
The title MUST end in `(#<issue>)`; the harness matches on that suffix.

## Amended contract

`specs/006-finalize-stage/contracts/finalize-workflow.md` "Post-PR contract" order becomes
label flip → announcement → metadata commit → remaining-manual-work comment (FR-007c).

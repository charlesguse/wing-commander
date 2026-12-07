# Data Model: Directed Board-Loop Runs Honour Board Exclusion

## DirectedAdmission (return of `board_eligibility.directed_admission`)

| Field | Type | Notes |
|---|---|---|
| `admitted` | bool | true only when `is_excluded()` returned `(False, None)` |
| `reason` | str or null | `closed`, `board:stalled`, the first excluding label, or `unreadable`; null when admitted |
| `unreadable` | bool | true when the issue could not be read, was not numeric, or named a PR; the job fails |

Inputs: the issue JSON (`state`, `labels`), its comments, the
spec-request state map, the bot login. Rule: delegates to `is_excluded()`
after `_find_duplicate_marker()`; never re-derives labels.

States: `admitted` (stage proceeds) | `stood-down` (success, artifact
`directed-stand-down` uploaded, nothing else touched) | `unreadable`
(job fails, no artifact).

## DirectedStandDown artifact

`directed-stand-down` (workflow artifact on the directed run): JSON
`{"reason": "<exclusion reason>"}`. Absent on an admitted run.

## DIRECTED_EXCLUSION (per-stage table, `board_eligibility.py`)

| Stage | Value |
|---|---|
| `triage` | `checked` |
| `review` | `checked` |
| `readiness` | `checked` |
| `prove` | `exempt`, reason: an ordinary prove never consults the exclusion rule and admits its target by its own checks (merged `board:owned` PR, loop marker, closed-issue stop check); spec 096 recovery unchanged |

Invariant: its keys equal `board_prove.aimable_jobs`.

## ProofOutcome addition

`excluded` joins `board_prove.OUTCOME_REASONS`. Issue stays open; marker
`step=prove`, `outcome_reason=excluded`; metrics label
`proof: not proven, target excluded`; not recoverable.

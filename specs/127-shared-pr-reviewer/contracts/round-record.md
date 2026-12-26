# Contract: shared reviewer request and record (127)

Layer: consuming instrument. Not part of the published contract. Live: fixed like code.

## Dispatch
`wing-commander-shared-pr-reviewer.yml` `workflow_dispatch` inputs: `pr` (number, required), `dismissals` (JSON list of `{id, reason}`, optional, default `[]`; a value that is not JSON, not a list, or has an entry without an `id` and a `reason` ends the run in `prepare` with a summary refusal and no record). Runs only on the default branch; any other ref ends in the `guard` job with a summary refusal and no record. The callable `shared-pr-reviewer.yml` takes the same two inputs plus wrapper-supplied `default_branch`, models, turn limits, budget and paused flag (a pause only when the value is `true` in any letter case, with nothing around it: the one switch rule, so `1` and `yes` do not pause it; owner decision on #890, 2026-11-27); it declares only the secrets it uses.

Kind `final` (a lifecycle final PR, spec 151) is runnable; `spec` and `plan` stay refused. The wrapper also takes `premove-stopped` (string, optional: `true` when the old lifecycle gate stopped the PR as not converging) and `attempt-token` (string, optional: when set, the run is named `shared PR reviewer PR #<pr> [attempt:<token>]` so `wing-commander-dispatch-and-wait` can find the run it dispatched), and relays `WING_COMMANDER_LIFECYCLE_REVIEW_GATE_PAUSED` as the callable's boolean `gate-paused`. A `final` round is refused in `prepare`, with a summary line naming the switch and no record, while either `WING_COMMANDER_SHARED_REVIEWER_PAUSED` or the gate's switch is on (the gate's switch never stops a fix round), and when `dismissals` is non-empty: only the checking job dismisses on a final PR. Its budget is the fixed `FINAL_BUDGET` (5), counting the old gate's completed rounds (`premove_rounds`), never `WING_COMMANDER_SHARED_REVIEW_ROUND_BUDGET`; once spent, a hand-off is written and no agent runs. Its purpose is the approved spec (series: the merged draft spec PR's spec.md, verified by `wc_approval_point.py`; main layout: spec.md at the merge base), never the PR's own text, and its record adds `purpose.unmet`/`purpose.deferred`, `purpose_version`, `gate_suite`, `fresh_memory`, `premove_rounds`, `premove_stop_fp`, `diff_lines` and `diff_fp` (specs/151-gate-shared-reviewer-memory/data-model.md) and the deterministic `approval-point` finding. `lifecycle-review-gate.yml` dispatches the final round through the wrapper and waits for it, then reads only confirmed records (`wc_shared_review.confirmed_from_github`, through `wc_lifecycle_final_round.py read`); it never parses the marker itself and writes no record of its own.

## Record comment
Posted once per round by the `record` job as an issue comment on the PR, authored by the pipeline App. Body: one human header line, a findings table, then LAST:

    <!-- wing-commander-shared-review-round: {json} -->

Readers take only the last opener in a bot-authored body. A hand-off uses the same marker with `"kind": "handoff"` and no `verdict`. Fields: see data-model.md. A reader MUST ignore a record whose `run_id` fails confirmation (run id equals; path is the wrapper; default branch; completed success; calls this repository's `shared-pr-reviewer.yml`; artifact `shared-review-<head_sha>` exists), and one whose `verdict` differs from the verdict of the record inside that artifact (`record-<head_sha>.md`, which the `record` job writes from the same file it posts). An artifact whose record cannot be read has no verdict, so its record does not confirm. When the artifact is gone (listed as expired, past its 90 days, deleted, or a 404/410 on download), every reader drops the record as unconfirmed. When the download fails any other way, the reader stops rather than counting the record: the reviewer's `state` step exits non-zero and the round posts nothing, and the merge-evidence watch reports `review_round_record` as not-read. Neither reader ever counts an unread artifact as a match.

## Refusal / stop
Written only to the run summary: `refused: <reason>`, `paused`, or `paused by <switch>` (the guard job, and a `final` round in `prepare`, name the switch). Never a record.

## Invariants (each has a gate)
1. The marker name differs from `wing-commander-convergence-round`; `read_round_records` never returns a shared record.
2. No job that holds a secret runs PR code; `code-run` references no `secrets`/`vars` tokens.
3. Neither agent job has a write-capable token or web tools.
4. Verdict values are exactly the four above in the FR-014 order.
5. `purpose.answers.check_fails_without_fix` is decided by code from the staged run of the named check without the fix wherever that run settles it (data-model.md, Derived); a note in `notes` says when it overrides the checking job's answer.

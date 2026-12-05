# Research: Readiness and the Merge Audit Read Only Evidence for the Exact Head

No `[NEEDS CLARIFICATION]` markers remain in spec.md. Two items the spec
leaves to the plan stage are decided here (D5, D6).

## D1. Where the reviewed-head comparison (FR-001/002/010) lives

- **Decision**: `board_readiness.evaluate_from_snapshot()` gains an input
  `reviewed_head` (the head `board_item_marker.last_converged_review_head`
  returns for the PR, or None). A new condition `reviewed_head_matches`
  joins `CONDITIONS`. Unmet when `reviewed_head` is None/malformed or
  `!= snapshot["headRefOid"]`; the reason names both heads or says none was
  found. The unmet class is "head-moved" (a routing signal, not a hold):
  the board-loop readiness step routes the item to review at round + 1.
- **Rationale**: `evaluate_from_snapshot` is the single pure decision; the
  head is read once in the snapshot (FR-010). `wc_merge_evidence.py` already
  imports `last_converged_review_head` (line 44, used ~251), so the
  determination has one home (spec 100 reviewed-head-determination contract).
- **Alternatives**: comparing in board-loop.yml shell (rejected: shared logic
  in one home, constitution IX); comparing in the audit only (rejected:
  leaves #1473 in readiness).

## D2. Audit review condition (FR-003)

- **Decision**: audit the review condition against `pr_info["last_head"]`
  with the same helper; confirm the existing check at wc_merge_evidence.py
  ~251 already treats None and a different head as unmet, and add the
  missing-rounds case (no review rounds recorded = unmet, not vacuous).
  Add fixtures; do not add a second comparator.
- **Alternatives**: none worth keeping; the code already has the shape.

## D3. SKIPPED lint aggregate (FR-004/005)

- **Decision**: change `board_readiness._gate_suite_green` only. Filter
  entries whose state is SKIPPED out of the `lint` aggregate candidates
  *before* the `latest_per_check` pass for the gate-suite decision, then
  read the remaining entries under `latest_per_check` and require every
  kept `lint` aggregate entry to be green (SUCCESS/NEUTRAL), with at least
  one present. The pass-over applies to `lint` aggregate entries only;
  `_checks_green`'s treatment of SKIPPED units is unchanged. The public
  alias `gate_suite_green` carries it to `lifecycle_readiness`,
  `lifecycle_merge_preconditions`, `board_merge` and `wc_merge_evidence`.
  `_gate_suite_pending` is untouched (spec 129 behaviour).
- **Rationale**: Round-2/4 clarifications: SKIPPED passed over, per-run
  `latest_per_check` otherwise, one reader for every caller. Today the
  function returns on the first `lint` entry, so any aggregate (even a
  failed one after a skipped one) is order-dependent; requiring all kept
  entries green fixes the "later run never masks an earlier failure" rule.
- **Alternatives**: editing lint-workflows.yml (rejected by Q1 / FR-005);
  a board-only copy (rejected by round 4, single home).

## D4. Pre-review round budget (FR-006/007/014)

- **Decision**: in board-loop.yml's review job, add a budget check before
  the review agent runs: when the round is past `BOARD_LOOP_ROUND_BUDGET`
  and the run is not directed, skip the review, post the existing
  budget-spent stall message and marker (stall-reason `budget-spent`), and
  add `board:stalled`. The round-outcome step's own budget branch stays
  for findings-remain rounds. Directed runs skip the check and write no
  round-changing marker (FR-014). A person's removal of `board:stalled`
  starts a fresh budget (clause 2b; clause 0.5a amended to match, D7).
- **Rationale**: today the budget is read only in the `elif IN_SCOPE_COUNT
  -ne 0` branch, so a converging round past it is never stopped.
- **Alternatives**: moving the check into `board_eligibility` select-time
  only (kept as well if it already gates; the review-job check is the
  backstop since re-admission and resume paths reach review without it).

## D5. How a person clears a durable hold by hand (left to plan)

- **Decision**: a person clears a durable hold by removing `board:stalled`
  (the sole re-eligibility action, spec 093/100) from the lifecycle item.
  "A person" = a non-bot, non-App account with write access to the
  repository, read from the label-removal event's actor, never from a
  comment's prose. The loop records the clearing as an issue comment/marker
  field naming the actor and the exact head (`nr_cleared_head_sha`,
  `nr_cleared_by`), written by the resume path that already runs on
  removal. A hold also lifts when the live head differs from
  `nr_head_sha` (FR-009).
- **Rationale**: reuses the one existing manual action; no new command to
  teach; actor attribution is deterministic (constitution V, IX).
- **Alternatives**: a `/clear-hold` comment command (rejected: new
  untrusted-text trigger, new surface).

## D6. Readiness-step marker carries the hold (FR-008/009)

- **Decision**: `board_item_marker.write_marker` (the one writer) refuses,
  in its pure builder, to emit a readiness-step marker with no `nr_*`
  fields when a prior unresolved durable record exists in the supplied
  history: it carries `nr_head_sha`/`nr_class`/`nr_count` forward
  unchanged (spec 093 carry rule, `directed_carry`). A directed converged
  review passes the carried record in; a resolution (head differs, or
  person clear) instead writes the cleared-record fields of D5. The
  self-clearing class is the only one a directed review may drop.
- **Alternatives**: gating in the workflow step (rejected: not testable,
  not single home).

## D7. Resume clause 0.5a amendment

- **Decision**: amend `specs/100-stalled-item-re-admission/contracts/
  resume-recovery.md` clause 0.5a from "round + 1" to a fresh round budget
  (a live contract, fixed like code), and update the code that implements
  0.5a (`board_eligibility.readmission_round` and its verify script).
  FR-001's round + 1 routing for a moved *reviewed* head is a different
  path (clause 0.5b) and stays.

## D8. Gates and docs

- `docs/reference.md` entries for readiness, the round budget and the
  merge-evidence audit are updated. Gate 47 comment pointers: new
  workflow comments point at existing canonical ones.
- Each defect gets a fixture/test that fails before the change (FR-012):
  extend `verify-board-readiness.py`, `verify-lifecycle-merge-
  preconditions.py`, `verify-merge-evidence.py`, `verify-board-loop-
  resume-gating.py` and the board-item-marker tests; workflow edits get
  `review-step-gating` and gate-suite runs.

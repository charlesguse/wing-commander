# Research: Lifecycle review gate on the shared reviewer's memory

No `[NEEDS CLARIFICATION]` markers remain in spec.md; the 20 clarifications settle the open choices. The decisions below record plan-level choices the spec leaves to the build.

## D1. Make `final` runnable
- Decision: `RUNNABLE_KINDS` in `wc_shared_review.py` gains `final` only; `spec` and `plan` stay refused by `validate_request`/`guard`.
- Rationale: FR-001. Alternatives: a separate reviewer for final PRs (rejected: two memories, FR-009).

## D2. How the gate invokes the reviewer
- Decision: the gate's `review` job dispatches `wing-commander-shared-pr-reviewer.yml` (kind `final`) and waits using the existing dispatch-and-wait composite; `disposition`/`report` read the confirmed shared records via `confirmed_from_github`.
- Rationale: reuses spec 127's confirmation (marker + run artifact), so a forged comment is never memory. Alternative: inline call as a reusable workflow (rejected: the wrapper split is already how fix PRs run).

## D3. Purpose source
- Decision: a helper in `wc_shared_review.py` calls `wc_approval_point.py` to recover the approved spec.md from the merged draft spec PR (series) or reads the spec at the merge base (main layout); failure returns "no source", which forbids `clean`.
- Rationale: FR-003. `spec-meta.json` alone is branch-editable.

## D4. Deferral rule
- Decision: code parses `tasks.md` for unchecked `[maintainer]` tasks naming an FR id; the checking job answers per requirement whether it can be met pre-merge; code defers only when both agree. The record lists deferrals.
- Rationale: FR-004; tag alone must not excuse buildable code (constitution IX).

## D5. Verdict order and `clean` for final
- Decision: `compute_verdict` order: agent failure → `incomplete`; open in-scope finding or unmet requirement → `findings`; missing code run → `incomplete`; no purpose source → `undetermined`; else for `final` purpose-upheld and zero open → `clean`. Fix-PR `clean` rule unchanged.
- Rationale: FR-005, FR-015, Q6, Q20. The test seeds both kinds and fails on today's order.

## D6. Fixed budget
- Decision: a constant `FINAL_BUDGET = 5` in `wc_shared_review.py`, imported by the budget check, hand-off and the gate's `select` (replacing `LIFECYCLE_REVIEW_ROUND_BUDGET` in the workflow env). Rounds used = pre-move gate round count + confirmed shared rounds.
- Rationale: FR-011, Q19. The pre-move count is read from the old marker's round number only, and stays readable by being carried in the first moved round's record field.

## D7. Pre-move count and re-arm fingerprint
- Decision: the first moved round's record carries `premove_rounds` and, when the old stop stored it, `premove_stop_fp`. `wc_convergence` reads the fingerprint for re-arm only.
- Rationale: FR-010, Q14; findings from old records are never parsed. This extends the record format by optional fields (data-model.md).

## D8. Diff size and fingerprint on final records
- Decision: `finalize_round` calls `wc_convergence.diff_size`/`diff_fingerprint` for `final`, omitting a field when git cannot measure it.
- Rationale: FR-008, Q9. `read_round_records` remains unable to return a shared record.

## D9. Not-converging input
- Decision: `wc_convergence` gains a reader that turns shared records into its round structures: count = in-scope findings newly upheld or reopened; recurrence = reopened from `resolved` or open after its fold task is checked; reopened from `dismissed` counts as new; attribution reads the count's findings. Round numbers start at 1.
- Rationale: FR-008, Q7, Q14, Q15.

## D10. Approval-point finding
- Decision: deterministic code appends it with a fixed identity (e.g. `approval-point`) after agent output is merged, and `apply_dismissals` and the spec-doc dismissal edge skip it. The review-finding title in `specs/137-spec-off-main/contracts/approval-point.md` loses its round number.
- Rationale: FR-014, Q11.

## D11. Pause and dismissals refusal
- Decision: `guard` takes the kind: `final` is refused when either pause variable is set (summary line names it, no record, not counted); a non-empty `dismissals` on `final` is refused in `prepare`.
- Rationale: FR-006, FR-016.

## D12. Retire the gate model variable
- Decision: delete the `WING_COMMANDER_LIFECYCLE_REVIEW_GATE_MODEL` read; the `final` round uses the shared reviewer's find/check model and turn variables. Docs and `specs/062-lifecycle-review-gate/contracts/review-and-findings.md` updated.
- Rationale: FR-017 (owner's choice 2026-12-25).

## D13. Single-home gate
- Decision: new `verify-lifecycle-gate-single-memory.py` fails if the gate workflow imports `wc_review_finding_fingerprint`, uses `folded_fingerprints` identity dedupe, calls `round_record_marker`/`read_round_records`, or evaluates convergence outside the shared records. Registered in `run-local-gates.py` and `lint-workflows.yml`.
- Rationale: FR-009, SC-005; per CLAUDE.md a rule needs a gate.

## Touch points (T001)

In `.github/scripts/wc_shared_review.py` (the shared home after this feature):
- identity: `process_round` (id `F{round}-{n}`, `possible_repeat_of` via `_overlaps`), `fold_open_set`, `TRANSITIONS`, `apply_dismissals`;
- verdict: `compute_verdict` (now kind-aware), `is_blocking`, `finalize_round`, `apply_approval_point`;
- budget: `FINAL_BUDGET`, `final_budget_used`, `final_budget_spent` (fix rounds keep `budget_spent`/`DEFAULT_BUDGET`);
- request: `validate_request`, `guard` (pause switches), `RUNNABLE_KINDS`.

Still the gate's own, to be moved or deleted (US3/US4), in `.github/workflows/lifecycle-review-gate.yml`: the reviewer step and its fingerprint identity (`wc_review_finding_fingerprint`), round records via `wc_convergence` round markers, the `folded_fingerprints` ledger, `LIFECYCLE_REVIEW_ROUND_BUDGET` and `WING_COMMANDER_LIFECYCLE_REVIEW_GATE_MODEL`. `wc_convergence.py` keeps the not-converging rules and `diff_size`/`diff_fingerprint`; `read_round_records` must still never return a shared record. `shared-pr-reviewer.yml` `prepare`/guard and the wrapper carry the pause and dismissal refusals.

## D14. Rollout
- Decision: one PR on main; the old gate keeps running until it merges (FR-011). SC-003 is checked after merge via `prove-after-merge`.

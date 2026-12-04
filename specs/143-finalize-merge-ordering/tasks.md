# Tasks: Order the final-PR merge after finalize's last write

**Input**: Design documents from `/specs/143-finalize-merge-ordering/` (plan.md, spec.md, research.md, data-model.md, contracts/finalize-run-decision.md, quickstart.md)

**Tests**: The spec asks for an execution-based gate (FR-005, US3); it is the test for every story. Gate fixtures and mutations are written with it.

**Gate runs**: the implement agent runs only the gates for files it changed, by name (`python .github/scripts/run-local-gates.py <name>`). The full suite runs after the agent step.

## Format: `[ID] [P?] [Story] Description`

## Phase 1: Setup

- [ ] T001 Read `.github/workflows/auto-release.yml` poll step (the `spec/` merge branch, the `stage:review` wait from #932, `GATE_BLOCKED_ALLOWANCE_SECONDS`, the terminal `stage:stalled` check) and the sibling decision scripts in `.github/actions/_shared/auto-release-e2e-*.sh` and `.github/scripts/verify-auto-release-gate-waits-for-stage.py`, to mirror their conventions; no file changes.

## Phase 2: Foundational

**Purpose**: The pure decision script and the wrapper `run-name` that every story relies on.

- [ ] T002 [P] Create `.github/actions/_shared/auto-release-e2e-finalize-run-decision.sh` per `contracts/finalize-run-decision.md`: args `STATUS CONCLUSION LABELS WAIT_SINCE NOW ALLOWANCE`, one token on stdout (`start`, `wait`, `merge`, `stalled`, `fail-conclusion`, `fail-timeout`) following the decision table in `data-model.md`; missing argument exits non-zero; completed with empty conclusion is non-success; pure (no `gh`).
- [ ] T003 [P] Add `run-name: "Wing Commander · 6 finalize (#${{ inputs.issue }})"` to `.github/workflows/wing-commander-6-finalize.yml` (title must end in `(#<issue>)`); leave `finalize.yml` and step order untouched (FR-007, FR-003).

**Checkpoint**: decision script and run-name exist.

## Phase 3: User Story 1 - Merged final PR always carries finalize's metadata (P1) 🎯 MVP

**Goal**: The harness merges only after the issue's current finalize run completes successfully; non-success ends the attempt without a merge; a stuck run ends after the allowance.

**Independent Test**: Run the gate in T006 against a `gh` stub: success merges, in-progress/stale-run/non-success/timeout never merge, with the specified verdicts.

- [ ] T004 [US1] In `.github/workflows/auto-release.yml` poll step, at the `spec/` merge branch, list the issue's finalize runs with `gh run list` (workflow `wing-commander-6-finalize.yml`, fields `databaseId,status,conclusion,displayTitle,createdAt`), keep those whose `displayTitle` ends `(#<issue>)`, select the current run (greatest `createdAt`, tie greatest `databaseId`; none visible → empty status) per `data-model.md` Finalize run record (FR-007a).
- [ ] T005 [US1] In the same step, keep the per-gate `gate_finalize_wait_since[spec/]` state (set when the issue first carries `stage:review` with the PR mergeable, never reset), call the decision script from T002, and act on its token: `start`/`wait` keep polling without merging; `merge` falls through to the existing `gh pr merge`; `stalled` does not merge and lets the poll's terminal `stage:stalled` check end `fail-incomplete`; `fail-conclusion` and `fail-timeout` end the attempt `fail-wrong-output` naming run id and conclusion/status, not as a stage that never reported (FR-007b, FR-007d, FR-008). No new limit; reuse `GATE_BLOCKED_ALLOWANCE_SECONDS`. No sleep-based ordering (FR-002).
- [ ] T006 [US1] Create `.github/scripts/verify-auto-release-merge-waits-for-finalize-run.py`: executes the shipped poll step (extracted from `auto-release.yml`) against a `gh` stub with fixtures for: success merges within one poll (SC-004); no-op refresh; stale earlier completed run with later run in progress merges 0 times (SC-005); failure, cancelled, `timed_out`, `startup_failure` with and without `stage:stalled` (SC-006); stuck queued/in-progress past allowance (SC-007); no run visible. Include the pure-script unit table for T002.
- [ ] T007 [US1] Register the new gate in the local gate registry used by `.github/scripts/run-local-gates.py` and `lint-workflows.yml` (follow how `verify-auto-release-gate-waits-for-stage.py` is registered, including any gate-number list and canonical-pointer rules such as gate 47).

**Checkpoint**: US1 is functional; run T006's gate and the existing `verify-auto-release-gate-waits-for-stage.py` and `verify-auto-release-e2e-gate-decisions.py`.

## Phase 4: User Story 2 - Finalize keeps its flip-first resilience (P2)

**Goal**: Prove finalize's step order is unchanged so `stage:review` is still written first.

**Independent Test**: A failing metadata push still leaves `stage:review` on the issue.

- [ ] T008 [US2] Add a check to the T006 gate asserting `.github/workflows/finalize.yml` still orders "Flip stage label" before "Commit metadata (stage -> review)" and that the diff leaves `finalize.yml` untouched in this feature (FR-003, SC-002).
- [ ] T009 [US2] Amend the "Post-PR contract" order in `specs/006-finalize-stage/contracts/finalize-workflow.md` to label flip → announcement → metadata commit → remaining-manual-work comment (FR-007c); run any gate that reads that contract.

## Phase 5: User Story 3 - Ordering enforced by a check (P3)

**Goal**: The gate fails on a harness that merges without waiting for the current finalize run.

**Independent Test**: Mutated `auto-release.yml` fixtures fail the gate naming the step; shipped passes.

- [ ] T010 [US3] Add mutations to the T006 gate, each of which must fail it naming the offending step: remove the run lookup, merge on any token, ignore `status`, treat non-success as merge, drop the `displayTitle` issue match, drop the allowance bound, and a missing `run-name` on `wing-commander-6-finalize.yml` (FR-005, SC-003).

## Phase 6: Polish

- [ ] T011 [P] Check `docs/reference.md` for any signal, default or limit this change alters (the poll's merge condition, `GATE_BLOCKED_ALLOWANCE_SECONDS` meaning) and update it, or leave it unchanged if none (FR-009).
- [ ] T012 Run the changed-file gates by name, including the new gate, `verify-auto-release-gate-waits-for-stage.py`, `verify-auto-release-e2e-gate-decisions.py`, and the quickstart.md checks; workflow comments are load-bearing, so re-run any comment-compare gates after edits to `auto-release.yml`. Apply the `review-step-gating` skill to the `auto-release.yml` change.

## Phase 7: Maintainer follow-up

- [ ] T013 [maintainer] After merge, prove the change per the `prove-after-merge` skill: re-drive one auto-release end-to-end run (`gh workflow run`) and record on the PR or issue #1365 that the poll waited for the current finalize run before merging.

## Dependencies & Execution Order

- Phase 1 → Phase 2 (T002, T003 parallel) → US1 (T004 → T005 → T006 → T007) → US2 (T008 needs T006; T009 independent) → US3 (T010 needs T006) → Polish → Maintainer follow-up.
- T009 and T011 touch other files and can run alongside gate work.

## Parallel Example

```text
T002 decision script   ||   T003 wrapper run-name
T009 contract amend    ||   T010 mutations
```

## Implementation Strategy

MVP is User Story 1 (T001–T007): the harness waits on the current finalize run. US2 and US3 add the proof of unchanged finalize order and the regression mutations; Polish and the maintainer proof close it out.

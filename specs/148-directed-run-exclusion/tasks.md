# Tasks: Directed Board-Loop Runs Honour Board Exclusion

**Input**: Design documents from `/specs/148-directed-run-exclusion/`

**Prerequisites**: plan.md, spec.md, research.md, data-model.md, contracts/directed-exclusion.md, quickstart.md

**Tests**: The spec requires fixture-backed gates (FR-008, SC-001..SC-005), so test and fixture tasks are included. Write each fixture first and see it fail before the code that satisfies it.

**Gate runs**: the implement agent runs only the gates for the files it changed, by name, via `python .github/scripts/run-local-gates.py <name>`. The full suite runs after the agent step.

## Format: `[ID] [P?] [Story] Description`

## Phase 1: Setup

- [X] T001 Read `.github/scripts/board_eligibility.py` (`is_excluded()`, `_find_duplicate_marker()`), `.github/scripts/board_prove.py` (`OUTCOME_REASONS`, `aimable_jobs`) and the `select` and `prove` jobs of `.github/workflows/board-loop.yml`, and note the gate registry location used by `run-local-gates.py` (no file changes).

---

## Phase 2: Foundational (blocking)

**Purpose**: the single shared rule and the per-stage table that all stories use.

- [X] T002 Add `directed_admission()` to `.github/scripts/board_eligibility.py` per data-model.md `DirectedAdmission` (`admitted`, `reason`, `unreadable`): delegate to `is_excluded()` after `_find_duplicate_marker()`, never re-derive labels; treat unreadable, non-numeric or PR input as `unreadable` (FR-001, FR-004).
- [X] T003 Add the `DIRECTED_EXCLUSION` table to `.github/scripts/board_eligibility.py` per data-model.md (`triage`/`review`/`readiness` = `checked`, `prove` = `exempt` with its reason); its keys must equal `board_prove.aimable_jobs` (FR-003).

**Checkpoint**: shared rule and table exist.

---

## Phase 3: User Story 1 - A directed triage never closes an excluded issue (P1) 🎯 MVP

**Goal**: directed triage, review and readiness runs stand down on excluded issues without touching them.

**Independent Test**: fixtures for every exclusion reason, including `auto-release:failed`, the duplicate carve-out and unreadable input, give the expected admission result; the workflow job gates the stages.

- [X] T004 [US1] Create `.github/scripts/verify-directed-run-exclusion.py` with checked-in fixtures covering every exclusion reason (closed, `board:stalled`, settled disposition, lifecycle labels, `auto-release:failed`, `auto-update:tracking`), the duplicate re-admission carve-out, an admitted issue, and unreadable/non-numeric/PR input; assert `directed_admission()` results (SC-001, SC-002).
- [X] T005 [US1] Add the `directed-admission` job to `.github/workflows/board-loop.yml` per contracts/directed-exclusion.md: runs for `directed-stage` triage, review or readiness; reads the issue live; calls only `board_eligibility.directed_admission()`; outputs `admitted`; on exclusion writes the reason to the step summary, uploads artifact `directed-stand-down` (`{"reason": ...}`) and succeeds; on unreadable fails; adds no override input (FR-002, FR-004).
- [X] T006 [US1] Gate the directed triage, review and readiness stage jobs in `.github/workflows/board-loop.yml` on `directed-admission` output `admitted`, leaving ordinary-run and prove paths unchanged (FR-003, FR-007).
- [X] T007 [US1] Extend `.github/scripts/verify-directed-run-exclusion.py` to fail when the `directed-admission` job inlines the rule instead of calling `directed_admission()`, when a checked stage is not gated on it, or when it gains an override input (FR-008). Add a fixture per failure branch.

**Checkpoint**: directed runs at excluded issues no longer act.

---

## Phase 4: User Story 2 - A stood-down run never reads as passed proof (P1)

**Goal**: the prove step records a distinct `excluded` outcome.

**Independent Test**: prove fixtures with a stand-down artifact or a failed `directed-admission` yield `excluded`, issue open, metrics label set.

- [X] T008 [P] [US2] Add failing `excluded` cases to `.github/scripts/verify-board-prove.py`: redrive success plus artifact gives `excluded` with the artifact reason; redrive failure plus failed `directed-admission` gives `excluded` with reason `unreadable`; a `board:stalled` reason comment tells the maintainer to remove the label and re-dispatch; an acted-and-succeeded run is unchanged (SC-003, SC-004).
- [X] T009 [US2] Add `excluded` to `OUTCOME_REASONS` in `.github/scripts/board_prove.py` and implement `directed_run_effect()`: issue stays open, marker `step=prove`, `outcome_reason=excluded`, metrics label `proof: not proven, target excluded`, not recoverable, comment states the proof did not run and why without the Actions tab; prove never removes `board:stalled` (FR-005, FR-006).
- [X] T010 [US2] Wire the prove step in `.github/workflows/board-loop.yml` to download the `directed-stand-down` artifact and pass the `directed-admission` result to `board_prove.py`, so a stand-down never closes the issue as proven; keep the directed prove and recovery paths exempt and unchanged.

**Checkpoint**: no proof is recorded on a run that never exercised the fix.

---

## Phase 5: User Story 3 - The rule is applied per stage, decided once (P2)

**Goal**: a gate forces every aimable stage to take a side; contracts and docs match.

**Independent Test**: adding an aimable stage with no table row turns the gate red naming it.

- [X] T011 [US3] Extend `.github/scripts/verify-directed-run-exclusion.py` to fail naming any `board_prove.aimable_jobs` stage missing from `DIRECTED_EXCLUSION` (or an extra key), a `checked` stage without a gate in the workflow, and an `exempt` stage without a reason; add fixtures for each (FR-008, SC-005).
- [X] T012 [US3] Register `verify-directed-run-exclusion.py` in the gate registry used by `.github/scripts/run-local-gates.py` and `lint-workflows.yml` following how existing `verify-*.py` gates are registered, and run `python .github/scripts/run-local-gates.py verify-directed-run-exclusion` and the `verify-board-prove` gate.
- [X] T013 [P] [US3] Fold the amendments into `specs/060-self-redrive-concurrency/contracts/directed-proof-run.md` (per-stage table, `directed-admission`) and `specs/060-self-redrive-concurrency/contracts/proof-outcome-taxonomy.md` (new `excluded` row incl. `unreadable` reason), per contracts/directed-exclusion.md (FR-009).
- [X] T014 [P] [US3] Update `docs/reference.md` if it lists directed-run behaviour or the proof outcome set, and add the new gate if gates are listed there (FR-009). (`docs/reference.md` lists neither, so nothing to update.)

---

## Phase 6: Polish

- [X] T015 Run the gates for every changed file by name (`board_eligibility`, `board_prove`, `board-loop.yml` related gates and comment-pointer gates) and fix failures; workflow comments are load-bearing, so treat comment edits as code edits.
- [X] T016 Walk through `specs/148-directed-run-exclusion/quickstart.md` fixture scenarios and confirm ordinary runs and existing directed-run fixtures are unchanged (FR-007, SC-002).

---

## Phase 7: Maintainer follow-up

- [ ] T017 [maintainer] After merge, re-drive one directed triage run at an open `auto-release:failed` issue (or a stand-in excluded issue) and confirm it stands down and the prove step records `excluded`; record the evidence on the PR (use the `prove-after-merge` skill).

---

## Dependencies & Execution Order

- Phase 1 → Phase 2 (T002, T003) → stories.
- US1 (T004–T007) needs T002/T003. T005 before T006; T004 before T007.
- US2 (T008–T010) needs T002 and the `directed-admission` job (T005) for T010; T008 [P] can start after Phase 2.
- US3 T011 needs T003 and T004; T012 after T011; T013 and T014 are parallel and need T009.
- Polish after all stories; maintainer follow-up after merge.

## Parallel Opportunities

- T008 with T004 (different files).
- T013 with T014.

## Implementation Strategy

MVP is User Story 1 (T001–T007): directed triage, review and readiness stop acting on excluded issues. US2 must ship in the same PR, because a stand-down that reads as proof is a silent wrong decision. Then US3 for the gate, contracts and docs.

## Review Gate Round 1 Findings

- [X] Review finding: directed-admission fails as unreadable for review/readiness runs that set directed-pr but no numeric directed-issue (no change: every directed job already requires directed-issue, e.g. resolve-directed-pr reads it)

  The job only reads inputs.directed-issue; with it empty or non-numeric, issue_json stays null, the rule returns unreadable and the job exits 1, skipping review.

  - .github/workflows/board-loop.yml

  Detail: Does not apply if dispatchers always set directed-issue.

- [X] Review finding: Failed comments fetch in directed-admission is swallowed, silently losing the duplicate re-admission carve-out

  gh api comments with 2>/dev/null piped to jq -s defaults to [] on error, so a transient failure makes a re-admissible duplicate issue stand down as excluded with no error.

  - .github/workflows/board-loop.yml

  Detail: Fix: treat a failed comments call as unreadable rather than defaulting to [].

- [X] Review finding: resolve-model does not need directed-admission, contradicting the plan and contract

  The plan (research D1) says a stood-down run does no work, but resolve-model is unchanged and runs even when admission fails or stands down.

  - .github/workflows/board-loop.yml

- [X] Review finding: verify-directed-run-exclusion.py uses loose substring matches that can pass with broken wiring

  Checks such as GATE_REF in str(job.get('if')) and 'directed-stand-down' in str(adm.get('steps')) accept the string anywhere, even negated or in a step name.

  - .github/scripts/verify-directed-run-exclusion.py

  Detail: Assert structure: upload-artifact action with that name, and the exact == 'true' clause in the if:.

- [X] Review finding: Gate docstring carries a historical Gate 195 to 201 renumbering note

  The renumbering note is churn-only commentary that can go stale; it has no runtime effect.

  - .github/scripts/verify-directed-run-exclusion.py

## Review Gate Round 2 Findings

- [ ] Review finding: A transient comments-read failure in directed-admission is recorded as excluded and non-recoverable

  Prove maps a failed directed-admission job to 'excluded' with recoverable=False, so a transient API 5xx or rate limit permanently stops automatic proof recovery for that issue.

  - .github/workflows/board-loop.yml
  - .github/scripts/board_prove.py

  Detail: The directed-admission job also fails when the REST call for the issue's comments cannot be read. outcome_reason returns excluded for conclusion == failure.

- [ ] Review finding: The resolve-model gate on directed-stage blocks any directed stage other than triage, review and readiness

  The gate's clause requires directed-admission to have succeeded, but that job is skipped for other stages such as prove, so resolve-model is skipped for them too.

  - .github/workflows/board-loop.yml

- [ ] Review finding: directed-admission runs board_eligibility.py from the working tree instead of the pristine checkout

  The composites use the pinned .wc-pristine-repo copy, but the admission rule script runs from the default checkout.

  - .github/workflows/board-loop.yml

- [ ] Review finding: The no-inlined-rule check in the gate is a brittle literal word list

  Gate 201 searches the admit step for a list of label literals, so a different inlined exclusion passes and a harmless mention of 'stage:' fails it.

  - .github/scripts/verify-directed-run-exclusion.py

- [ ] Review finding: outcome_reason docstring says eight reasons but there are nine, and an empty stand-down reason reads as unreadable

  The docstring is stale after the excluded reason was added, and an artifact with an empty reason is reported as 'could not be read' when the issue was read.

  - .github/scripts/board_prove.py

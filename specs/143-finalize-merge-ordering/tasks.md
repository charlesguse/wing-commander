# Tasks: Order the final-PR merge after finalize's last write

**Input**: Design documents from `/specs/143-finalize-merge-ordering/` (plan.md, spec.md, research.md, data-model.md, contracts/finalize-run-decision.md, quickstart.md)

**Tests**: The spec asks for an execution-based gate (FR-005, US3); it is the test for every story. Gate fixtures and mutations are written with it.

**Gate runs**: the implement agent runs only the gates for files it changed, by name (`python .github/scripts/run-local-gates.py <name>`). The full suite runs after the agent step.

## Format: `[ID] [P?] [Story] Description`

## Phase 1: Setup

- [x] T001 Read `.github/workflows/auto-release.yml` poll step (the `spec/` merge branch, the `stage:review` wait from #932, `GATE_BLOCKED_ALLOWANCE_SECONDS`, the terminal `stage:stalled` check) and the sibling decision scripts in `.github/actions/_shared/auto-release-e2e-*.sh` and `.github/scripts/verify-auto-release-gate-waits-for-stage.py`, to mirror their conventions; no file changes.

## Phase 2: Foundational

**Purpose**: The pure decision script and the wrapper `run-name` that every story relies on.

- [x] T002 [P] Create `.github/actions/_shared/auto-release-e2e-finalize-run-decision.sh` per `contracts/finalize-run-decision.md`: args `STATUS CONCLUSION STALLED WAIT_SINCE NOW ALLOWANCE`, one token on stdout (`start`, `wait`, `merge`, `stalled`, `fail-conclusion`, `fail-timeout`) following the decision table in `data-model.md`; missing argument exits non-zero; completed with empty conclusion is non-success; pure (no `gh`).
- [x] T003 [P] Add `run-name: "Wing Commander · 6 finalize (#${{ inputs.issue }})"` to `.github/workflows/wing-commander-6-finalize.yml` (title must end in `(#<issue>)`); leave `finalize.yml` and step order untouched (FR-007, FR-003).

**Checkpoint**: decision script and run-name exist.

## Phase 3: User Story 1 - Merged final PR always carries finalize's metadata (P1) 🎯 MVP

**Goal**: The harness merges only after the issue's current finalize run completes successfully; non-success ends the attempt without a merge; a stuck run ends after the allowance.

**Independent Test**: Run the gate in T006 against a `gh` stub: success merges, in-progress/stale-run/non-success/timeout never merge, with the specified verdicts.

- [x] T004 [US1] In `.github/workflows/auto-release.yml` poll step, at the `spec/` merge branch, list the issue's finalize runs with `gh run list` (workflow `wing-commander-6-finalize.yml`, fields `databaseId,status,conclusion,displayTitle,createdAt`), keep those whose `displayTitle` ends `(#<issue>)`, select the current run (greatest `createdAt`, tie greatest `databaseId`; none visible → empty status) per `data-model.md` Finalize run record (FR-007a).
- [x] T005 [US1] In the same step, keep the per-gate `gate_finalize_wait_since[spec/]` state (set when the issue first carries `stage:review` with the PR mergeable, never reset), call the decision script from T002, and act on its token: `start`/`wait` keep polling without merging; `merge` falls through to the existing `gh pr merge`; `stalled` does not merge and lets the poll's terminal `stage:stalled` check end `fail-incomplete`; `fail-conclusion` and `fail-timeout` end the attempt `fail-wrong-output` naming run id and conclusion/status, not as a stage that never reported (FR-007b, FR-007d, FR-008). No new limit; reuse `GATE_BLOCKED_ALLOWANCE_SECONDS`. No sleep-based ordering (FR-002).
- [x] T006 [US1] Create `.github/scripts/verify-auto-release-merge-waits-for-finalize-run.py`: executes the shipped poll step (extracted from `auto-release.yml`) against a `gh` stub with fixtures for: success merges within one poll (SC-004); no-op refresh; stale earlier completed run with later run in progress merges 0 times (SC-005); failure, cancelled, `timed_out`, `startup_failure` with and without `stage:stalled` (SC-006); stuck queued/in-progress past allowance (SC-007); no run visible. Include the pure-script unit table for T002.
- [x] T007 [US1] Register the new gate in the local gate registry used by `.github/scripts/run-local-gates.py` and `lint-workflows.yml` (follow how `verify-auto-release-gate-waits-for-stage.py` is registered, including any gate-number list and canonical-pointer rules such as gate 47).

**Checkpoint**: US1 is functional; run T006's gate and the existing `verify-auto-release-gate-waits-for-stage.py` and `verify-auto-release-e2e-gate-decisions.py`.

## Phase 4: User Story 2 - Finalize keeps its flip-first resilience (P2)

**Goal**: Prove finalize's step order is unchanged so `stage:review` is still written first.

**Independent Test**: A failing metadata push still leaves `stage:review` on the issue.

- [x] T008 [US2] Add a check to the T006 gate asserting `.github/workflows/finalize.yml` still orders "Flip stage label" before "Commit metadata (stage -> review)" and that the diff leaves `finalize.yml` untouched in this feature (FR-003, SC-002).
- [x] T009 [US2] Amend the "Post-PR contract" order in `specs/006-finalize-stage/contracts/finalize-workflow.md` to label flip → announcement → metadata commit → remaining-manual-work comment (FR-007c); run any gate that reads that contract.

## Phase 5: User Story 3 - Ordering enforced by a check (P3)

**Goal**: The gate fails on a harness that merges without waiting for the current finalize run.

**Independent Test**: Mutated `auto-release.yml` fixtures fail the gate naming the step; shipped passes.

- [x] T010 [US3] Add mutations to the T006 gate, each of which must fail it naming the offending step: remove the run lookup, merge on any token, ignore `status`, treat non-success as merge, drop the `displayTitle` issue match, drop the allowance bound, and a missing `run-name` on `wing-commander-6-finalize.yml` (FR-005, SC-003).

## Phase 6: Polish

- [x] T011 [P] Check `docs/reference.md` for any signal, default or limit this change alters (the poll's merge condition, `GATE_BLOCKED_ALLOWANCE_SECONDS` meaning) and update it, or leave it unchanged if none (FR-009).
- [x] T012 Run the changed-file gates by name, including the new gate, `verify-auto-release-gate-waits-for-stage.py`, `verify-auto-release-e2e-gate-decisions.py`, and the quickstart.md checks; workflow comments are load-bearing, so re-run any comment-compare gates after edits to `auto-release.yml`. Apply the `review-step-gating` skill to the `auto-release.yml` change.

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

## Review Gate Round 1 Findings

- [x] Review finding: Finalize poll classifies a failed run as fail-wrong-output using stale labels before stage:stalled is applied

  On a completed non-success finalize run, labels were read before the run list, so a stalled job that adds stage:stalled just after completion is missed and the verdict is fail-conclusion rather than fail-incomplete.

  - .github/workflows/auto-release.yml

  Detail: Re-read the issue labels once, or wait one more poll pass, before writing the verdict on fail-conclusion. research.md D5 accepts the skew, but SC-006 and the gate fixtures assume the label is already present.

- [x] Review finding: Decision-script crash or unparseable run list is treated as 'none visible' and never counted as a gate failure

  A jq parse failure or decision-script crash gives finalize_row='||', which reads as an empty status and waits quietly. gate_failures is only raised when gh run list itself fails.

  - .github/workflows/auto-release.yml

  Detail: Count a decision-script crash toward gate_failures and treat an unparseable list as an error. The counter also never resets on a successful list.

- [x] Review finding: Finalize run lookup uses gh run list --limit 100 with no server-side filter

  If more than 100 newer finalize runs exist in a shared fixture repo, this attempt's run falls outside the list and reads as none visible, ending in fail-timeout.

  - .github/workflows/auto-release.yml

  Detail: Filter server-side (--created or --event workflow_dispatch) or paginate with gh api.

- [x] Review finding: Finalize-run decision script does not validate numeric args; bad WAIT_SINCE/NOW/ALLOWANCE falls through to 'wait'

  A non-numeric or empty value makes the arithmetic or [ -ge ] test error, and with no -e the script prints wait, so an unspent allowance is assumed and the timeout never fires.

  - .github/actions/_shared/auto-release-e2e-finalize-run-decision.sh

  Detail: Validate that the three numeric arguments are integers and exit non-zero otherwise, as the sibling decision scripts do for missing arguments.

- [x] Review finding: Gate script reads the merges file with an unclosed open().read()

  The merge count leaves the file handle open, which can break rmtree cleanup on Windows. An early _Stop in suite() also leaves the remaining cases unrun in quiet mode.

  - .github/scripts/verify-auto-release-merge-waits-for-finalize-run.py

  Detail: Read the file in a with block.

## Review Gate Round 2 Findings

- [x] Review finding: Finalize-run lookup errors never reach the repeated-failure verdict; gate_failures reset each pass

  Merge decision at the top of each loop pass resets gate_failures[$prefix]=0, so the new error branches' +1 never accumulates to MAX_GATE_FAILURES; the run ends only at the poll budget as a generic timeout, contradicting research D8/quickstart.

  - .github/workflows/auto-release.yml

  Detail: Line ~1701 reset vs error branches; quickstart promises a 3x gh run list failure fixture that is missing.

- [x] Review finding: Stalled-label race only narrowed: single re-read can misclassify as fail-wrong-output

  A completed non-success run is re-read once for stage:stalled; if the label lands later the verdict is fail-wrong-output instead of fail-incomplete with no further pass.

  - .github/workflows/auto-release.yml

- [x] Review finding: Failed read_issue re-read in fail-conclusion branch silently treated as no stalled label

  The extra read_issue overwrites shared state/labels and the err file; a failed re-read falls through to fail-wrong-output with no rate-limit accounting or retry.

  - .github/workflows/auto-release.yml

- [x] Review finding: Verifier uses loose substring checks for run id in verdict text

  Assertions like '"7" in observed' can match unrelated digits, so a verdict dropping the run id could still pass the gate.

  - .github/scripts/verify-auto-release-merge-waits-for-finalize-run.py

- [x] Review finding: stage:stalled label match pasted a third time instead of single home

  The printf/grep stage:stalled check duplicates logic at line ~1883 and in the decision script, violating the one-home rule.

  - .github/workflows/auto-release.yml

## Review Gate Round 3 Findings

- [x] Review finding: Poll treats newest completed non-success finalize run as final before a refresh run appears

  A failed or cancelled finalize run that is superseded by a refresh dispatch ends the attempt with fail-wrong-output or fail-incomplete before the refresh run shows in the run list.

  - .github/workflows/auto-release.yml

  Detail: Run 7 completes failure, refresh run 8 is dispatched, and the poll lists runs before run 8 appears. It ends the attempt although run 8 would have succeeded.

- [x] Review finding: labels_have helper is not the single home for the stalled-label match

  The terminal check at line 1898 still uses its own printf/grep copy of the stalled-label match, and the decision script has a third copy.

  - .github/workflows/auto-release.yml

  Detail: Use labels_have stage:stalled at the terminal check, and comment why the decision script keeps its own copy.

- [x] Review finding: Stalled-label re-read ignores read failure and rate-limit accounting

  The bare read_issue call after fail-conclusion does no accounting and ignores a failed read. It overwrites shared state and labels, so stale labels can produce fail-wrong-output instead of fail-incomplete.

  - .github/workflows/auto-release.yml

  Detail: The run completed failure, stage:stalled is applied, and all three reads fail. The verdict is built from stale labels.

- [x] Review finding: Gate MUTATIONS list misses re-read, gate_failures accumulation and newest-run sort

  The verify gate has no mutations for the stalled-label re-read loop, the gate_finalize_failures accumulation or the sort_by newest-run choice. quickstart.md lists mutations the gate does not implement.

  - .github/scripts/verify-auto-release-merge-waits-for-finalize-run.py

  Detail: A change that makes sort_by pick the oldest run, or removes the re-read, keeps the suite green.

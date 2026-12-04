# Tasks: Backlog Line Recovery

**Input**: Design documents from `/specs/139-backlog-line-recovery/`

**Prerequisites**: plan.md, spec.md, research.md, data-model.md, contracts/line-recovery.md, quickstart.md

**Tests**: Fixtures for the decision table are required by FR-013 and live in `.github/scripts/verify-board-backlog-lines.py`. Write each story's fixtures first and see them fail.

**Organization**: Grouped by user story. All four stories edit the one rule, `decide_line_item()`, so they are mostly sequential; the fixtures and the workflow wiring are the parallel parts.

## Format: `[ID] [P?] [Story] Description`

## Path Conventions

Scripts in `.github/scripts/`, workflow in `.github/workflows/board-loop.yml`, contract in `specs/121-board-backlog-line-items/contracts/backlog-lines.md`.

## Phase 1: Setup

- [X] T001 Read `.github/scripts/board_backlog_lines.py` (`decide_line_item()`, `hold_for_keywords()`), `.github/scripts/board_item_marker.py`, `.github/scripts/board_backlog_edit.py` and the line-handling steps of `.github/workflows/board-loop.yml`, and note in the PR description where each rule input is read today.

## Phase 2: Foundational (blocking)

- [X] T002 Add the `recovered` let-go marker step to `.github/scripts/board_item_marker.py`, carrying the closed PR number, per data-model.md "Marker changes" and contract rule 1 (let-go set: stood-down, released, recovered, closed).
- [X] T003 Extend the `decide_line_item(request)` signature in `.github/scripts/board_backlog_lines.py` with the `pr_states` and `active_runs` inputs and the `claimed_outside[]`, `recover[]`, `unrecorded_holds[]` and `notes[]` outputs (empty by default, existing keys unchanged), per data-model.md "Inputs" and "Output additions". A PR absent from `pr_states` reads as unreadable.
- [X] T004 Add a helper in `.github/scripts/board_backlog_lines.py` that returns a line's newest loop-authored marker (bot login only, newest per line id wins) and classifies its step as qualifying or let-go (FR-001, contract rule 1). Later tasks use it; do not copy it elsewhere (FR-012).

**Checkpoint**: Inputs, outputs and marker classification exist; behaviour unchanged.

## Phase 3: User Story 1 - A line a session claimed is never taken over (P1) 🎯 MVP

**Goal**: The loop resumes an in-progress line only when a qualifying loop marker names it.

**Independent Test**: A claimed line with no loop marker is reported as claimed outside, not resumed, and the loop selects the next candidate as if it were absent.

- [X] T005 [US1] Add fixtures in `.github/scripts/verify-board-backlog-lines.py` for in-progress × (none, let-go, active) markers, including run 45552549538's shape (a session claim with an open session PR) and a later session claim over an older let-go marker (FR-001, FR-002, FR-013).
- [X] T006 [US1] In `decide_line_item()` (`.github/scripts/board_backlog_lines.py`) resume an unchecked in-progress line only on a qualifying marker; otherwise put its id in `claimed_outside[]`, exclude it from the current item and from the keep-the-board count, and never select, hold, tick or edit it (FR-001, FR-002).
- [X] T007 [US1] Make the loop's own claim stay recognisable when its first marker fails to post (FR-005): in `.github/workflows/board-loop.yml` and/or `board_backlog_lines.py`, either post the claiming marker in the same step or release the claim visibly in the same run. Add a fixture for it.
- [X] T008 [US1] In `.github/workflows/board-loop.yml` write the `claimed_outside` ids into the run summary once per run (FR-002, FR-014: line id named, no closing keyword).
- [X] T009 [P] [US1] Make the Board status renderer (find it under `.github/scripts/`, the script `board-status.yml` calls) list lines claimed outside the loop (FR-003), with a fixture or gate check.

**Checkpoint**: US1 complete and testable alone.

## Phase 4: User Story 2 - A closed-unmerged PR does not strand a line (P1)

**Goal**: A line whose recorded PR closed unmerged is released and re-triaged from main.

**Independent Test**: An awaiting-merge or handed-over line whose recorded PR reads closed is released with one `recovered` record; a second run does nothing.

- [X] T010 [US2] Add fixtures for in-progress × (awaiting-merge, handed-over, active, stalled) × (closed, unreadable, open), plus the second-attempt case and idempotence (FR-006, FR-007, FR-011).
- [X] T011 [US2] In `decide_line_item()` add `recover` action `release` when the newest qualifying marker's PR reads closed and not merged. Unreadable or open PRs go to `notes[]` and change nothing. A let-go marker never releases (FR-006, FR-017).
- [X] T012 [US2] In `.github/workflows/board-loop.yml` gather `pr_states` for the PRs the newest markers name (live `gh pr view`; a failed read marks the PR unreadable) and pass it to the decision.
- [X] T013 [US2] In `.github/workflows/board-loop.yml` execute `recover[]` `release` actions through `board_backlog_edit.py` (never a direct body edit), post one `recovered` marker/record naming the line id and PR with no closing keyword (FR-007, FR-014), and carry none of the closed attempt's PR, branch or round forward.

**Checkpoint**: US1 and US2 work independently.

## Phase 5: User Story 3 - A merged PR ticks a line the displaced run missed (P2)

**Goal**: Held, awaiting, handed-over, merged/prove and active-step lines whose recorded PR merged are ticked after the fact, with one recovery proof run.

**Independent Test**: A held line with a merged recorded PR and no active run is ticked "(fixed by #N)" once, with one directed recovery proof run.

- [X] T014 [US3] Add fixtures for line × marker × PR state = merged, with and without an active run, a merged PR the marker does not name, a held marker with no PR (unrecorded hold), and the merged/prove step (FR-008, FR-017, FR-018, FR-019).
- [X] T015 [US3] In `decide_line_item()` add `recover` action `tick` (with `proof` flag) when the recorded PR is merged and not in `active_runs`; hold back and add a note while a run is active; add unrecorded held markers to `unrecorded_holds[]` and move nothing (FR-008, FR-018, FR-019).
- [X] T016 [P] [US3] In `hold_for_keywords()` and every other place the loop posts a held-step (`stalled`) marker in `.github/scripts/board_backlog_lines.py` and `.github/workflows/board-loop.yml` (red gate suite, review not converged, keyword hold), record the open PR's number on the marker (FR-019).
- [X] T017 [US3] In `.github/workflows/board-loop.yml` gather `active_runs` from the run list the displacement step already reads, and execute `tick` actions through `board_backlog_edit.py` with "(fixed by #PR)" (FR-009, FR-014), whatever the backlog-lines switch says.
- [X] T018 [US3] In `.github/workflows/board-loop.yml` drive one directed recovery proof run per line and PR when no proof was observed (reusing spec 096's mechanism), record its outcome on the line, and record "not proven" if the outcome cannot be observed; never a second run (FR-010, FR-011, SC-007). Fold in today's after-the-fact tick of awaiting-merge and handed-over lines so one rule handles all.
- [X] T019 [US3] Report unrecorded holds and tick mismatches (merged PR the marker does not name) in the run summary (FR-008, FR-019).

**Checkpoint**: US1–US3 work independently.

## Phase 6: User Story 4 - One rule, one home, full table (P2)

**Goal**: The decision table is complete, gated and has a single home.

**Independent Test**: Removing any fixture cell, or copying the rule into a workflow `run:` block, turns a gate red.

- [X] T020 [US4] In `.github/scripts/verify-board-backlog-lines.py` generate the full product of line state (in-progress, held) × marker (none, active, awaiting-or-handed-over, held, merged-or-prove, let-go) × PR state (open, merged, closed, unreadable, none named); fail when a cell has no fixture or more than one expected outcome (FR-013, SC-005).
- [X] T021 [US4] Add a single-home check to the same gate: fail when `board-loop.yml` run blocks contain a second copy of the marker/PR-state decision instead of consuming `decide_line_item()` output (FR-012, CLAUDE.md "Shared logic has exactly one home").
- [X] T022 [US4] Add a gate check that recovery text names the line id and PR and carries no closing keyword (FR-014).

## Phase 7: Release operation and spec 121 contract (FR-003, FR-015)

- [X] T023 Extend `--op release` in `.github/scripts/board_backlog_edit.py` to release an unchecked in-progress line that no qualifying marker names, and one whose newest marker is held-step, exactly as a held line; still refuse an in-progress line named by another qualifying marker and a ticked line. Add fixtures for each accept and refuse case in `.github/scripts/verify-board-backlog-lines.py` (or the helper's existing gate).
- [X] T024 [P] Amend `specs/121-board-backlog-line-items/contracts/backlog-lines.md` so its release section matches T023 (a live contract; edit in the same change).

## Phase 8: Polish

- [X] T025 [P] Update `docs/reference.md` where it lists backlog-line states, markers or the release operation (see its rule on which changes must update it).
- [X] T026 Run the gates for the files changed, by name, with `python .github/scripts/run-local-gates.py <name>`, and fix failures. Also apply the `review-step-gating` skill to the `board-loop.yml` `if:` and `continue-on-error:` changes. The full suite runs after the agent step.

## Phase 9: Maintainer follow-up

- [ ] T027 [maintainer] After the final PR merges, tick `bl-ad6cd9df`, `bl-5f5db078` and `bl-d7ea1372` on the Maintenance backlog as fixed by the final PR, through `board_backlog_edit.py` (FR-016).
- [ ] T028 [maintainer] Prove after merge: re-drive one board-loop run and record on the lifecycle issue that it took the changed path (use the `prove-after-merge` skill).

## Dependencies & Execution Order

- Phase 2 blocks all stories. US1 first (MVP), then US2 (it needs T012's `pr_states`), then US3 (reuses T012 and the release/tick executor of T013), then US4 (completes the table over all stories).
- Phase 7 depends only on T004's marker classification and may run alongside US2 or US3.
- Within a story: fixtures, then the decision change, then workflow wiring.
- T009, T016, T024 and T025 touch different files from their neighbours and can run in parallel.

## Parallel Example

```text
After T004: T005 (fixtures) alongside T009 (Board status renderer)
After T015: T016 (hold markers record PR) alongside T024 (spec 121 contract amendment)
```

## Implementation Strategy

MVP is User Story 1 (T001–T009): it stops the takeover that already cost a run. Then US2 (stuck lines), then US3 (displaced merge ticks and proof), then US4 (full table and single-home gate), then the release operation. Run only the gates for changed files per task; the full suite runs after the agent step.

## Review Gate Round 1 Findings

- [X] Review finding: unclaim() treats a stand_down result as success, so a release can be reported when nothing was released

  board_backlog_lines.py exits 0 on stand_down; the board-loop unclaim helper then posts a recovered marker and a 'released' summary line although the line was not released.

  - .github/workflows/board-loop.yml

  Detail: A duplicated or just-ticked line gives recover-release stand_down with no write. unclaim still returns 0, and the let-go marker then hides the line from the PR-closed evidence.

- [X] Review finding: Active-run guard compares str(pr) against branch names, so a merged PR with a differently named branch gets ticked whil…

  active_runs holds only headBranch strings, so the PR-number comparison can never match. Only the exact branch fix/<issue>-<line_id> is guarded.

  - .github/scripts/board_backlog_lines.py

  Detail: A merge run still active on a review-fixup branch or an older-id branch does not match. The recovery tick and proof dispatch then race the merge run's own tick, and the proof can run twice.

- [X] Review finding: Closed-PR release clears the claim before posting the recovered marker; a failed comment leaves a stale marker for an i…

  If gh issue comment fails after unclaim succeeds, only a warning is printed. The old id's newest marker stays active with no line to act on.

  - .github/workflows/board-loop.yml

  Detail: Post the idempotent marker first, or record the failure where a later run reads it.

- [X] Review finding: --op release reads the newest loop marker once before edit()'s retries, so it can clear a live claim from a stale read

  The release closure judges a body fetched later against a marker read earlier. A loop claim made in between can be cleared.

  - .github/scripts/board_backlog_edit.py

  Detail: A person's release of an unmarked in-progress line can race the loop's first triage marker. The helper still holds marker=None and clears the live claim.

- [X] Review finding: loop_bot_login returns an empty string when no marker exists, so every in-progress line looks claimed outside the loop

  newest_marker and claimed_outside_lines treat an empty login as 'no marker'. Board status then lists the loop's own claims as outside claims, and release accepts them.

  - .github/scripts/board_backlog_lines.py

  Detail: This happens when the bot's comments are older than the first page or a fresh claim has no marker yet. It raises ValueError when two Bot accounts posted markers.

- [X] Review finding: LET_GO_STEPS is defined but unused; marker_class treats every non-qualifying step as let-go

  The comment says marker_class() reads LET_GO_STEPS, but nothing does. The two definitions of let-go can drift, and any unknown step silently becomes let-go.

  - .github/scripts/board_item_marker.py

- [X] Review finding: Recovery tick sets proof = (step != 'prove'), so a merged-step marker always re-requests a proof run

  A merge whose proof already ran but whose newest marker is 'merged' gets a second directed prove workflow.

  - .github/scripts/board_backlog_lines.py

  Detail: The marker record cannot show whether a proof ran.

## Review Gate Round 2 Findings

- [ ] Review finding: release op clears a live loop claim when the loop bot login cannot be resolved

  newest_marker returns None for an empty login, so release_allowed accepts any unchecked in-progress line and deletes the loop's claim.

  - .github/scripts/board_backlog_edit.py

  Detail: loop_bot_login returns empty when no loop marker is present; claimed_outside_lines stands down in that case but release does not.

- [ ] Review finding: tick recovery treats stand_down as a successful tick and may drive a second proof run

  board-loop tick step only checks the exit code; tick-fixed exits 0 on stand_down, so it logs ticked and dispatches the proof run anyway.

  - .github/workflows/board-loop.yml

  Detail: unclaim was fixed to require applied; the tick path was not.

- [ ] Review finding: try/except around edit() reports a marker-read error for every op

  Any fetch or write failure now prints 'cannot read the line's loop marker' even for ops that never read a marker, and hides the tracebacks.

  - .github/scripts/board_backlog_edit.py

- [ ] Review finding: _recover_lines notes every open-PR line each run and its PR-number test never matches

  str(pr) in active compares a PR number to headBranch names, so it can never match. A review-fixup branch without the line id is not seen as active.

  - .github/scripts/board_backlog_lines.py

- [ ] Review finding: marker_class imports unused step constants and its docstring disagrees with the code

  AWAITING_MERGE_STEP and HANDED_OVER_STEP are imported but unused; every step outside LET_GO_STEPS qualifies, so a new step qualifies silently.

  - .github/scripts/board_backlog_lines.py

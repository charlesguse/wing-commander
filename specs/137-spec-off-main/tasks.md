# Tasks: Keep a Feature's Spec Off Main Until the Feature Merges

**Input**: `/specs/137-spec-off-main/` (plan.md, spec.md, data-model.md, contracts/approval-point.md, research.md, quickstart.md)

**Tests**: Constitution VIII requires a checked-in fixture per failure branch and a registered `verify-*.py` gate for each new check, so gate and fixture tasks are included. Run only the gates for the files you changed, by name: `python .github/scripts/run-local-gates.py <name>`.

**Format**: `- [ ] ID [P?] [Story] description with path`. `[P]` means a different file and no dependency on an unfinished task.

Workflow comments are byte-compared by gates, so treat comment edits as code edits. Shared logic has one home: the approval-point logic lives only in `wc_approval_point.py` behind the composite action. A workflow that needs it calls the action and keeps at most a one-line fallback.

## Phase 1: Setup

- [x] T001 Create the composite action skeleton `.github/actions/wing-commander-approval-point/action.yml` with `record`, `verify` and `diff` modes that call `.github/scripts/wc_approval_point.py` (shell: bash)
- [x] T002 [P] Create the fixture directory `.github/scripts/fixtures/approval-point/` with a README line naming each failure branch from `contracts/approval-point.md`

## Phase 2: Foundational (blocks all stories)

- [x] T003 Implement `.github/scripts/wc_approval_point.py` `record`, `verify` and `diff` per `contracts/approval-point.md`. Hash raw bytes of `spec.md` from `refs/pull/N/head`. Use exit codes 0/2/3 for `record` and 0/10/11/1 for `verify`/`diff`. Cite `data-model.md` `approval.spec_sha256`, `approval.pr`, `approval.merge_commit`, `approval.merged_by`, `approval.merged_at` and `Justification.covers_spec_sha256`, `Justification.text`, `Justification.stage`, `Justification.at`
- [x] T004 Add `layout` and `spec_branch` handling for `spec-meta.json` in the shared spec-meta helper used by the stages (find it with Grep for `spec-meta.json` under `.github/scripts/`). Cite `data-model.md` `layout` and `spec_branch`; an absent `layout` means `main`
- [x] T005 [P] Create the fixtures for each `verify` state (`unchanged`, `changed-open`, `changed-cleared`, `unreadable`, `disagrees`, rebased branch, bot merger, conflicting second write) under `.github/scripts/fixtures/approval-point/`
- [x] T006 Write `.github/scripts/verify-approval-point.py` that runs `wc_approval_point.py` against every fixture and fails loudly on any unexpected state or on a missing fixture; register it in the gate registry used by `.github/scripts/run-local-gates.py` (depends on T003, T005)

**Checkpoint**: the approval-point tool and its gate pass.

## Phase 3: User Story 1 - Approving a spec without touching main (P1) 🎯 MVP

**Goal**: With the switch on, the draft spec PR is based on `spec/NNN-slug`, merging it starts plan, and `main` does not move.

**Independent Test**: In a repository with `WING_COMMANDER_SPEC_LAYOUT=series`, file a lifecycle, merge the draft PR, and confirm the base was the feature branch, main's head is unchanged and plan found the spec.

- [x] T007 [US1] Add the optional input `spec-layout` (default `main`) to `.github/workflows/intake.yml`. Under `series`, create `spec/NNN-slug` from the default branch before opening the draft PR, use it as the PR base, write `layout` and `spec_branch` into `spec-meta.json`, reuse an existing branch only when it belongs to this lifecycle, and otherwise stop and post on the lifecycle issue (FR-001, FR-021)
- [x] T008 [US1] Pass `vars.WING_COMMANDER_SPEC_LAYOUT` (default `main`) to intake in `.github/workflows/wing-commander-1-intake.yml`; no stage workflow reads `vars.*` for it
- [x] T009 [US1] Make `.github/workflows/wing-commander-3-plan.yml` start plan when a draft PR merges with base `main` or a base starting `spec/`, and keep the bot-never-merges and maintainer-only rules (FR-002, FR-004)
- [x] T010 [US1] In `.github/workflows/plan.yml`, read the spec and `spec-meta.json` from the feature branch when the recorded `layout` is `series`, and post where it looked if it cannot find the spec (FR-003, FR-021)
- [x] T011 [US1] Add a `record` step to the plan path (`.github/workflows/plan.yml`) that calls the `wing-commander-approval-point` action once after the draft PR merges, and posts the result or the failure on the lifecycle issue (FR-005, FR-006)
- [x] T012 [P] [US1] Update the other workflows that test the draft base or head prefix to accept a `spec/`-prefixed base: `.github/workflows/clarify.yml`, `tasks.yml`, `spec-pr-review.yml`, `watchdog.yml`, `pr-conversation.yml`; find any others with Grep for `spec-draft`
- [x] T013 [US1] Write `.github/scripts/verify-series-layout-wiring.py` with fixtures: the wrapper `if:` accepts both bases, intake's PR base follows the recorded layout, and `layout` is written. Register it in the gate registry
- [x] T014 [US1] Update the existing `verify-*.py` gates that name the draft prefix (list them with Grep for `spec-draft` under `.github/scripts/`) so they accept the series base, without duplicating their logic

## Phase 4: User Story 2 - One PR into main per feature (P1)

**Goal**: The final PR carries spec, plan, tasks and code, and is the lifecycle's only PR with base `main`.

**Independent Test**: Drive a series lifecycle to the final PR and confirm its diff adds the spec directory and the gate suite ran.

- [x] T015 [US2] In `.github/workflows/finalize.yml`, confirm the final PR's diff includes the feature's spec directory under `series` and that the gate suite triggers on its head; fix any filter that excludes it (FR-010)
- [x] T016 [US2] Add a check to `.github/scripts/verify-series-layout-wiring.py` that no stage PR other than the final PR is created with base `main` under `series`, excluding PR-conversation spin-off PRs (FR-010)

## Phase 5: User Story 3 - The approved spec stays a fixed reference (P1)

**Goal**: The final review reports whether the spec changed since approval, with the diff and any justification.

**Independent Test**: Approve a spec, edit `spec.md` during implement, open the final PR, and confirm the edit is reported as an open finding.

- [x] T017 [US3] In `.github/workflows/finalize.yml`, add a final-review step that calls the action's `verify` and `diff` modes for `series` lifecycles, posts the verdict on the lifecycle issue, and raises `changed-open`, `unreadable` and `disagrees` as open in-scope findings (FR-007, FR-008, FR-009). Skip it for legacy lifecycles
- [x] T018 [US3] Define the `approval-justifications.json` entry format in the implement and converge stage instructions so the agent writes one bound to the current `spec.md` hash (`data-model.md` `Justification.covers_spec_sha256`, `Justification.stage`); edit the stage prompt files that govern those stages
- [x] T019 [US3] Extend the fixtures and `.github/scripts/verify-approval-point.py` so a second edit after a justification re-opens the finding (FR-008) and a stage-agent edit to `approval` yields `disagrees` (FR-009)

## Phase 6: User Story 4 - Lifecycles in flight finish unchanged (P2)

**Goal**: A lifecycle with no `layout` finishes under today's behaviour.

**Independent Test**: With the switch on, drive a lifecycle whose spec is on `main` through to finalize.

- [x] T020 [US4] Add legacy fixtures to `.github/scripts/verify-series-layout-wiring.py` for a lifecycle with no `layout`, and for a draft PR open against `main` at switch time, asserting every stage takes the legacy path and the final review skips the approval check (FR-013)

## Phase 7: User Story 5 - A repository chooses the behaviour (P2)

**Goal**: Default behaviour is unchanged until opt-in, and a lifecycle keeps its recorded layout.

**Independent Test**: Run intake with the variable unset, then set, and compare the PR base.

- [x] T021 [US5] Add checks to `.github/scripts/verify-series-layout-wiring.py` that no stage workflow other than the wrapper reads `WING_COMMANDER_SPEC_LAYOUT`, that the input default is `main`, and that stages read `layout` from `spec-meta.json` (FR-011, FR-012)
- [x] T022 [P] [US5] Document the variable, the two layouts and the recorded `layout` field in `docs/reference.md` and `docs/setup.md`

## Phase 8: User Story 6 - Numbering, visibility, clean-up (P3)

**Goal**: No number collisions, approved-but-unbuilt specs listed, branches cleaned up.

**Independent Test**: Two approved specs on feature branches only; file a third and check its number, the listing and cleanup.

- [x] T023 [US6] Make the feature-number allocation in `.github/workflows/intake.yml` count `spec/NNN-*` branches as well as `specs/` directories on the default branch (FR-015)
- [x] T024 [P] [US6] Add an "Approved, unbuilt specs" section to `.github/workflows/board-status.yml` built from `spec/*` branches carrying `approval` with no merged final PR, with `branch`, `spec`, `approved_at`, `status`, `issue` (FR-016; `data-model.md` listing row)
- [x] T025 [US6] In `.github/workflows/cleanup.yml` and `wing-commander-7-cleanup.yml`, remove both `spec-draft/` and `spec/` branches when a draft PR closes unmerged under `series`, and keep and mark as abandoned the feature branch when the lifecycle issue closes with the final PR unmerged; report both on the lifecycle issue (FR-017, FR-018)
- [x] T026 [US6] Add fixtures and a gate check for the number scan, the listing and the two cleanup cases (extend `.github/scripts/verify-series-layout-wiring.py` or the existing cleanup gate; do not copy logic)

## Phase 9: Daily end-to-end schedule (FR-020)

- [x] T027 Change the daily end-to-end run's schedule so layout alternates each verification that actually runs and runner mode every two, covering all four combinations in four runs, adding no runs per day. When the container leg is paused, keep the layout alternation on the default runner and report that the four-combination obligation was dropped. Edit the workflow found with Grep for the existing runner-mode alternation (spec 054)
- [x] T028 Add or extend the gate for that schedule with fixtures: four-run coverage, two-run layout coverage, paused-container report (FR-020)

## Phase 10: Polish

- [x] T029 [P] Update `docs/reference.md` for the new input, variable, composite action, gates and the schedule change, as its own instructions require
- [x] T030 Walk through `quickstart.md` and reconcile any step that no longer matches what was built

## Phase 11: Maintainer follow-up

- [ ] T031 [maintainer] Open and merge the constitution amendment PR that rewrites the branch-conventions line to describe both layouts (FR-019); the switch stays off until it merges
- [ ] T032 [maintainer] After T031 merges, set the repository variable `WING_COMMANDER_SPEC_LAYOUT` to `series` (FR-014)
- [ ] T033 [maintainer] Post-merge proof: dispatch one series lifecycle and the daily end-to-end run, and record that the draft PR base was `spec/NNN-slug`, `main` did not move, and the final review reported the approval verdict

## Phase 12: Convergence

- [x] T034 Pass the layout derived by `detect` in `.github/workflows/auto-release.yml` (`needs.detect.outputs.layout`) to the end-to-end verification so the test repository's lifecycle actually runs under that layout, and record it in the verdict beside `mode`; today it is only derived and reported in the step summary per FR-020 (partial)

## Phase 13: Convergence

- [x] T035 In `.github/workflows/auto-release.yml`'s detect step, derive layout and runner mode from the index of completed scheduled verifications that actually ran (`layout = index % 2`, `mode = (index // 2) % 2`, research.md schedule decision) instead of days since the epoch, where today layout turns over every two days and mode daily, so the same layout can run two consecutive verifications; update `check_e2e_schedule` in `.github/scripts/verify-series-layout-wiring.py` and the runner-mode gate (`verify-auto-release-mode.py`) to match, with fixtures for two-run layout coverage, four-run combination coverage and skipped days per FR-020 (contradicts)

## Dependencies & Execution Order

- Phase 1 then Phase 2 block everything. T003 before T006; T005 before T006.
- US1 (T007-T014) is the MVP; T011 needs T001 and T003. T010 needs T007.
- US2 needs US1. US3 needs T003, T011 and T015. US4 and US5 need US1. US6 needs T007.
- Phase 9 needs US1 (a series lifecycle must exist to exercise). Phase 10 comes last, before the maintainer phase.
- Phase 11 runs in order T031, T032, T033, after all code merges.

## Parallel Opportunities

- T002 and T005 with T004; T012 beside T009-T011 (different files); T022, T024 and T029 each touch their own file.

## Implementation Strategy

MVP is Setup, Foundational and User Story 1, plus the approval point recording (T011). That gives a series draft PR that merges without moving `main`. Add US3 next so the reference is not lost, then US2, US4 and US5, then US6 and the schedule. The switch stays off here until the maintainer follow-up.

## Review Gate Round 1 Findings

- [x] Review finding: Series approval point is recorded on the default-branch checkout, where spec-meta.json doesn't exist

  plan.yml's Record approval point (series) step runs before the spec-branch checkout, so record fails with exit 1 and no approval is ever written or committed.

  - .github/workflows/plan.yml

  Detail: Record step near line 693; spec-branch checkout only at about line 790. read_meta raises FileNotFoundError, the composite swallows the exit code, and the final review reports unreadable.

- [x] Review finding: load_pr hardcodes maintainer=True so the merger-is-maintainer precondition never fails

  wc_approval_point.py never queries the merger's permission, and verify checks only the bot suffix, so any human who merges a draft spec PR gets a valid approval.

  - .github/scripts/wc_approval_point.py

  Detail: Line ~940 sets maintainer True. A non-maintainer with write access could merge and have the approval accepted, bypassing constitution V and FR-004.

- [x] Review finding: Finalize posts a changed-open/unreadable verdict only as a best-effort comment, not a blocking finding

  The finalize.yml verdict comment uses continue-on-error and an untruncated diff, so a failed post (GitHub's 65536-character limit) leaves no open finding and an unreviewed spec change can merge.

  - .github/workflows/finalize.yml

  Detail: Around line 1401. T017, the contract and the data model require an open in-scope finding. Truncate $DIFF and feed the verdict into the findings or merge-gate path.

- [x] Review finding: unbuilt_specs_snapshot reads branches with per_page=100 and no pagination

  Past 100 branches, spec/* branches are silently omitted from the Approved, unbuilt specs section, and each spec/ branch costs two extra API calls.

  - .github/scripts/wc_board_status.py

  Detail: Line ~1141. Paginate, or use the matching-refs endpoint for the spec/ prefix. Affects FR-016 and SC-008.

- [x] Review finding: Approval-point composite drops stderr, so refusal reasons never reach the plan report

  action.yml captures only stdout with out=$(python3 ...), while the tool's refusal messages go to stderr, so the report shows an empty reason.

  - .github/actions/wing-commander-approval-point/action.yml

  Detail: Line ~119. Capture with 2>&1 or append stderr to result.

- [x] Review finding: Detect mode step makes one unpaginated jobs API call per historical scheduled run

  auto-release.yml's mode step lists all completed scheduled runs with --paginate and calls .../jobs once per run, so cost grows without bound and a failed call under-counts the verification index.

  - .github/workflows/auto-release.yml

  Detail: Line ~1229. Bound the history or keep a persisted counter, and paginate the jobs read.

- [x] Review finding: record checks only that the draft PR base starts with spec/, not that it matches the head's slug

  A draft PR spec-draft/137-x merged into spec/200-y passes the check and records an approval for the wrong spec.

  - .github/scripts/wc_approval_point.py

  Detail: Line ~973. Require base_ref == SPEC_PREFIX + head_ref[len(DRAFT_PREFIX):], as cleanup.yml does.

- [x] Review finding: Unrelated edit changed '} >> "$GITHUB_OUTPUT"' to '}>> "$GITHUB_OUTPUT"' in the spec-meta composite

  A formatting-only change to a load-bearing line that gates byte-compare. Restore the space.

  - .github/actions/wing-commander-spec-meta/action.yml

  Detail: Line ~99.

## Review Gate Round 2 Findings

- [ ] Review finding: Daily layout/runner rotation stalls once scheduled-run history hits GitHub retention

  detect counts retained completed scheduled runs, which stays flat as old runs expire, so the same layout and mode repeat and the four-combination coverage never happens.

  - .github/workflows/auto-release.yml

  Detail: verified_index stays near the retention count (about 90) because one run is added and one expires each day.

- [ ] Review finding: Approval verdict is posted with continue-on-error, so a failed post lets an unreviewed spec change merge

  The finalize approval-verdict step is best-effort, and nothing consumes exit codes 10 or 11 as open in-scope findings.

  - .github/workflows/finalize.yml

  Detail: If the comment post fails, no open finding exists and the zero-open-findings condition passes.

- [ ] Review finding: plan workflow_dispatch re-run has no pr-number, so no approval point is recorded

  Record approval point is gated on inputs.pr-number != '', so the dispatch fallback records nothing and finalize later reports the approval as unreadable.

  - .github/workflows/plan.yml

  Detail: Resolve the merged draft PR by head ref spec-draft/<slug> when pr-number is empty.

- [x] Review finding: Maintainer check reads legacy permission field, so the maintain role is refused

  wc_approval_point.py accepts only admin or maintain from the collaborator permission endpoint's legacy field, which reports the maintain role as write.

  - .github/scripts/wc_approval_point.py

  Detail: Read role_name instead, or accept write. The fixtures set maintainer directly, so the real API shape is never exercised.

- [ ] Review finding: Unreadable or missing spec-meta layout falls through to legacy main and skips the approval check silently

  On a failed spec-meta read, plan and finalize treat the lifecycle as legacy main, so no approval is recorded or verified and nothing is reported.

  - .github/workflows/plan.yml
  - .github/workflows/finalize.yml

  Detail: finalize uses `jq ... || layout=`, which gives an empty layout and skips verify and diff.

- [x] Review finding: verify and diff do not require the merger to be a maintainer

  compute fails only on merged_by_is_bot and field mismatches, and the maintainer value from load_pr is ignored, so only record enforces the maintainer requirement.

  - .github/scripts/wc_approval_point.py

  Detail: Add `not pr.get('maintainer')` to the merge-state disagreement check.

- [ ] Review finding: Layout compared case-insensitively in prompts but case-sensitively in the stranded-publish bash

  Actions expressions match 'Series' as series, while bash `[ "${LAYOUT:-main}" = "series" ]` does not, so the two paths can disagree.

  - .github/workflows/intake.yml

  Detail: Normalise to lowercase and validate main|series once.

- [x] Review finding: Fixed heredoc delimiter WC_APPROVAL_EOF in the composite output can be injected through spec content

  The diff output contains spec.md text, so a line equal to WC_APPROVAL_EOF ends the result block early and the rest is read as extra output assignments.

  - .github/actions/wing-commander-approval-point/action.yml

  Detail: Use a random delimiter or write the result to a file.

- [ ] Review finding: Board status keeps a resumed series branch marked abandoned and shows stage values under status

  The abandoned flag is never cleared, and status falls back to meta.stage, so the row can show values outside active or abandoned.

  - .github/scripts/wc_board_status.py

  Detail: Clear .abandoned on resume, or derive status from the lifecycle issue state.

## Review Gate Round 3 Findings

- [ ] Review finding: Daily layout/runner rotation index counts retained runs, stalls once run history expires

  verified_index counts retained completed scheduled runs; once old runs expire the count plateaus so layout and mode stop alternating, with no error.

  - .github/workflows/auto-release.yml

  Detail: Under-count on unreadable jobs fallback also does not fail the step.

- [ ] Review finding: Approval verdict posted by continue-on-error step; exit 10/11 never become open findings

  If the verdict comment fails to post, a spec edited after approval can merge since no open finding exists.

  - .github/workflows/finalize.yml

  Detail: gh issue comment failure is swallowed; a triple-backtick line in the diff also breaks the fence.

- [ ] Review finding: Empty layout on spec-meta read failure silently skips series approval checks

  `|| layout=` yields an empty layout, so the verify, diff and report steps gated on layout == 'series' are skipped with no report.

  - .github/workflows/finalize.yml

- [ ] Review finding: Plan records approval only with a PR number, so workflow_dispatch re-runs record none

  A dispatched plan re-run has no pr-number, skips the Record step, and finalize then returns unreadable, blocking the lifecycle.

  - .github/workflows/plan.yml

- [ ] Review finding: Hardcoded 'spec/' prefix ignores configurable WING_COMMANDER_SPEC_PREFIX under series

  The plan wrapper if:, intake prompt, stranded-publish bash and the approval tool hardcode spec/, so a custom prefix stalls the lifecycle.

  - .github/workflows/wing-commander-3-plan.yml

- [ ] Review finding: Layout compared case-sensitively in bash but case-insensitively in expressions, unvalidated

  A value like 'Series' mixes main and series behaviour, so the PR base can disagree with the recorded layout.

  - .github/workflows/intake.yml

- [ ] Review finding: Board status shows raw stage for non-abandoned rows and never clears abandoned on resume

  The status field contradicts the contract's active|abandoned, and a resumed branch keeps its abandoned flag.

  - .github/scripts/wc_board_status.py

- [ ] Review finding: Cleanup deletes the series feature branch without checking it holds only the rejected draft

  The delete step is gated only on the base-ref prefix, so closing a re-opened draft can delete an approved feature branch.

  - .github/workflows/cleanup.yml

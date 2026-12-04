# Feature Specification: Order the final-PR merge after finalize's last write

**Feature Branch**: `143-finalize-merge-ordering`

**Created**: 2026-12-03

**Status**: Draft

**Input**: User description: Maintenance backlog line `bl-09cdab0a` (issue #889), routed to a spec by the board loop as issue #1365: "finalize.yml's 'Commit metadata (stage -> review)' pushes to `spec/<slug>` after 'Flip stage label', so the auto-release poll's wait for `stage:review` (#932) does not order the finalize merge after finalize's last write. If the merge lands first, the stage=review metadata commit goes onto the merged branch and never reaches the default branch. The poll's 30s sleep covers it in practice (found by the code review of #932)." The route agent's rationale: closing the race means either moving the `stage:review` label flip after the metadata push in finalize.yml, which gives up the deliberate flip-first resilience and touches step order and announcements, or changing what the merge waits for.

## Background

The finalize stage opens (or refreshes) the final pull request for a lifecycle, then does several things in a fixed order:

1. **Flips the stage label** on the lifecycle issue to `stage:review` and mirrors the issue's labels onto the PR. It does this first on purpose: everything after it can fail (the metadata push most plausibly, because rebase.yml force-pushes the same spec branch), and a re-dispatch of finalize skips this whole tail once a final PR exists, so a label not written here is never written.
2. Requests re-review, composes and posts the "review the implementation PR" announcement.
3. **Commits the spec metadata** (`spec-meta.json`: `stage = "review"`, `pending_re_review_from` cleared) directly onto the spec branch `spec/<slug>` and pushes it. This is finalize's last write to the branch the final PR merges.
4. Announces remaining manual work (or none) on the lifecycle issue.

The unattended end-to-end harness (auto-release.yml) merges the final PR on its own once the PR is mergeable. Since #932 it waits for the lifecycle issue to carry `stage:review` before merging, so that it never merges a PR the stage has not yet reported. That label is written at step 1, before step 3's push. Nothing therefore orders the harness's merge after the metadata push: if the harness's poll reads the label and merges in the seconds between step 1 and step 3, the metadata commit lands on a branch that has already merged (or fails to push), and the `stage = "review"` record and the cleared re-review list never reach the default branch. Today the harness's 30-second poll interval makes this unlikely, but nothing guarantees it.

## Clarifications

### Session 2026-12-04

- Q: Does the ordering guarantee cover only the harness's merge, or human merges too? → A: Harness only (auto-release.yml). (Option A)
- Q: Which mechanism closes the race? → A: The harness waits for that issue's finalize run to complete before it merges (Option D). The plan must make sure the harness finds the right finalize run, including re-runs and refresh runs, and that a stale run from earlier on the same issue cannot license a merge.
- Q: When the issue's current finalize run completes with a failure or cancelled conclusion, what does the harness do with the final PR? → A: It does not merge; it ends the attempt `fail-wrong-output` naming the finalize run and its conclusion (Option 1). See FR-007b.
- Q: FR-007 keeps flip-first, but the live specs/006 finalize-workflow contract orders the metadata commit before the flip; should this feature amend that contract? → A: Yes; this feature amends the 006 contract's post-PR order to the shipped flip-first order, since contracts are live and fixed like code (Option 1). See FR-007c.
- Q: Which point should SC-004's added-delay target be measured from? → A: From the finalize run's completion; the harness merges within one poll interval after it (Option 1). See SC-004.
- Q: When a failed finalize run leaves `stage:stalled` on the issue (which its stalled job always does), does the harness end the attempt with the existing `fail-incomplete` stall verdict or with FR-007b's `fail-wrong-output`? → A: The existing `stage:stalled` verdict (`fail-incomplete`) stands for such runs; FR-007b's `fail-wrong-output` applies only when the issue does not reach `stage:stalled` (for example a cancelled run). Both outcomes classify as a pipeline defect, the stall notice already links the failed run, and FR-008 and the poll's terminal check stay intact (Option 1/A). See FR-007b, US1 scenario 3, SC-006.
- Q: How does the harness end its attempt when the current finalize run completes with a conclusion other than success, failure or cancelled (e.g. `timed_out`, `startup_failure`)? → A: FR-007b covers any conclusion other than success: no merge, and `fail-wrong-output` naming the run and its conclusion (subject to the `stage:stalled` precedence above), so no unsuccessful run waits out the allowance silently (Option 1). See FR-007b, SC-006.
- Q: When the issue's current finalize run is still queued or in progress and never completes, when does the harness stop waiting and with which verdict? → A: The wait is bounded by the existing `GATE_BLOCKED_ALLOWANCE_SECONDS`, measured from when the issue first carries `stage:review` with the PR mergeable; when it runs out the harness does not merge and ends the attempt `fail-wrong-output`, naming the finalize run and its status (Option 1). See FR-007d, SC-007.
- Q: Should SC-004's one-poll-interval target apply only once the PR is otherwise mergeable under the harness's existing merge rule? → A: Yes; SC-004 is measured from the later of the finalize run's completion and the PR becoming mergeable with its checks reported. SC-004 bounds only the delay this feature adds; FR-008 keeps the existing merge rule (Option 1). See SC-004.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - The merged final PR always carries finalize's metadata (Priority: P1)

As the repository owner relying on the unattended pipeline, when the harness merges a final PR, the default branch must contain everything finalize wrote to that PR's branch, including the `stage = "review"` metadata commit, so that the record of the lifecycle on the default branch is complete and correct.

**Why this priority**: This is the defect. A lost metadata commit fails silently: no gate goes red, the merge succeeds, and the default branch quietly records a stale stage and possibly a stale re-review list.

**Independent Test**: Drive a finalize run against a harness that is ready to merge the instant the ready signal appears (no poll delay), and confirm the merged default branch's `spec-meta.json` for that lifecycle reads `stage = "review"` with an empty `pending_re_review_from`.

**Acceptance Scenarios**:

1. **Given** a finalize run that has written its ready signal and an auto-release harness that polls with no delay, **When** the harness merges the final PR at the first moment its merge rule allows, **Then** the merged commit includes finalize's metadata commit.
2. **Given** a finalize run whose metadata change is a no-op (a repeat refresh that already reads `stage = "review"` with nothing pending), **When** the harness merges, **Then** the merge is not delayed waiting for a push that will never come.
3. **Given** a finalize run whose metadata push fails (for example a concurrent force-push by rebase.yml), **When** the harness evaluates the PR, **Then** the finalize run completes failed and its stalled job adds `stage:stalled`, the harness does not merge the final PR, and its attempt ends with the existing `stage:stalled` verdict (`fail-incomplete`), whose stall notice links the failed run (FR-007b), never a silent merge of a branch missing the metadata.
4. **Given** a finalize run that is cancelled after the label flip and leaves the issue without `stage:stalled`, **When** it completes with a cancelled conclusion, **Then** the harness does not merge and ends its attempt `fail-wrong-output` naming the run and its conclusion (FR-007b).
5. **Given** a finalize run that completes with any other non-success conclusion (for example `timed_out` or `startup_failure`) and the issue does not carry `stage:stalled`, **When** the harness evaluates the PR, **Then** it does not merge and ends its attempt `fail-wrong-output` naming the run and its conclusion, without waiting out the allowance (FR-007b).
6. **Given** a lifecycle issue carrying `stage:review` with the final PR mergeable and its current finalize run still queued or in progress, **When** `GATE_BLOCKED_ALLOWANCE_SECONDS` passes (measured from when the issue first carried `stage:review` with the PR mergeable) without the run completing, **Then** the harness does not merge and ends its attempt `fail-wrong-output` naming the run and its status (FR-007d).

---

### User Story 2 - Finalize keeps its flip-first resilience (Priority: P2)

As the owner, I still want the lifecycle issue to reach `stage:review` even when a later finalize step (the metadata push, an announcement) fails, because a re-dispatch never gets a second chance at that label.

**Why this priority**: The flip-first order was a deliberate fix for a real failure (run 45649229707, #889). Closing the race must not reopen it.

**Independent Test**: Make the metadata push fail in a finalize run and confirm the lifecycle issue still ends with `stage:review` and the PR still carries the mirrored labels.

**Acceptance Scenarios**:

1. **Given** a finalize run whose metadata push fails, **When** the run ends, **Then** the lifecycle issue still carries `stage:review` (finalize's stalled job adds `stage:stalled` beside it and posts its notice, as today).
2. **Given** a finalize run where every step succeeds, **When** the run ends, **Then** the label, the announcement and the metadata commit are all present, as today.

---

### User Story 3 - The ordering is enforced by a check, not by timing (Priority: P3)

As a maintainer, I want a gate that fails if a later change lets the harness merge without waiting for the issue's current finalize run to complete, so the ordering does not depend on the poll interval or on someone remembering it.

**Why this priority**: The repository's rule is that a rule with no gate behind it lasts until the next session. The current protection is a 30-second sleep, which is incidental.

**Independent Test**: Introduce a deliberate regression (a harness merge path that no longer waits for the current finalize run to complete) in a fixture and confirm the gate fails naming it; revert and confirm it passes.

**Acceptance Scenarios**:

1. **Given** the shipped workflows, **When** the gate runs, **Then** it passes.
2. **Given** a mutated auto-release workflow whose merge no longer waits for the issue's finalize run to complete, **When** the gate runs, **Then** it fails and names the offending step.

### Edge Cases

- A finalize refresh run (final PR already open, review feedback folded) takes the same path; the harness may already have seen `stage:review` from an earlier finalize run on the same issue, so a stale ready signal from a previous run must not license a merge before the current run's last write.
- The metadata commit is a no-op (nothing staged): the ready condition must still become true.
- The metadata push is rejected because rebase.yml force-pushed the spec branch meanwhile.
- A human reviewer (not the harness) merges the final PR quickly; the guarantee does not cover human merges (FR-006), so this case is out of scope.
- A finalize run is re-run (a new attempt of the same run) or a refresh run starts after an earlier run completed; the harness must wait on the latest one (FR-007a).
- The harness's poll interval is shortened or removed in future; the guarantee must not depend on it.
- The finalize job is cancelled between the label flip and the metadata push: the run completes cancelled, so the harness does not merge and ends `fail-wrong-output` (FR-007b), unless the issue carries `stage:stalled`, in which case the existing stall verdict applies.
- The finalize run completes with a conclusion other than success, failure or cancelled (`timed_out`, `startup_failure` and the rest): treated like any other unsuccessful conclusion under FR-007b, never left to wait out the allowance.
- A failed finalize run leaves `stage:stalled` on the issue: the harness's existing `stage:stalled` verdict (`fail-incomplete`) takes precedence over `fail-wrong-output`.
- The current finalize run never completes (stuck queued or in progress): the harness waits at most `GATE_BLOCKED_ALLOWANCE_SECONDS` from when the issue first carries `stage:review` with the PR mergeable, then ends `fail-wrong-output` naming the run and its status (FR-007d).
- The finalize run completes before the PR is mergeable with its checks reported: the harness's existing merge rule still governs, and SC-004's one-poll-interval target runs from whichever comes later.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: The unattended harness MUST NOT merge a final PR before finalize's last write to that PR's branch (the `stage = "review"` metadata commit, or the decision that no commit was needed) has completed for the current finalize run.
- **FR-002**: The guarantee in FR-001 MUST NOT depend on the harness's poll interval or any other sleep.
- **FR-003**: The lifecycle issue MUST still receive `stage:review` when a finalize step after the label flip fails, as it does today (flip-first resilience preserved).
- **FR-004**: When finalize's metadata push fails, the outcome MUST be visible on the finalize run and in the harness verdict (FR-007b); the harness MUST NOT merge a branch whose finalize run did not complete successfully.
- **FR-005**: A deterministic gate MUST fail when the harness's merge no longer waits for the issue's current finalize run to complete (FR-007), and MUST pass on the shipped workflows.
- **FR-006**: The scope of the ordering guarantee MUST be the unattended harness's merge (auto-release.yml) only. A human reviewer who merges the final PR is not covered: this feature does not gate when the final PR becomes mergeable or is announced. (Clarified 2026-12-04, Q1 option A.)
- **FR-007**: The mechanism that orders the merge MUST be: the harness waits for that lifecycle issue's finalize run to complete before it merges the final PR, in addition to its existing wait for `stage:review`. Finalize's step order (label flip first, metadata push later) is unchanged. Because the wait is on run completion rather than on a particular write, it also covers any finalize write added later. (Clarified 2026-12-04, Q2 option D.)
- **FR-007a**: The harness MUST identify the correct finalize run for the issue — the most recent one, including re-runs of a run and finalize refresh runs — and a completed finalize run from earlier on the same issue MUST NOT license a merge while a later finalize run for that issue is queued or in progress.
- **FR-007b**: When the issue's current finalize run completes with any conclusion other than success (failure, cancelled, `timed_out`, `startup_failure` and the rest), the harness MUST NOT merge the final PR. If the lifecycle issue carries `stage:stalled` (as finalize's stalled job leaves it after a failed run), the harness MUST end the attempt with its existing `stage:stalled` verdict (`fail-incomplete`), unchanged; the stall notice already links the failed run. Otherwise (for example a cancelled run that never reached the stalled job) it MUST end the attempt with the `fail-wrong-output` verdict, naming the finalize run and its conclusion, without waiting out the allowance. This keeps FR-001 for the cancel case (a cancelled run may have stopped before its last write), leaves the poll's terminal `stage:stalled` check and FR-008 intact, and lets no unsuccessful run wait out the allowance silently. (Clarified 2026-12-04, Q1 option 1; refined 2026-12-04: `stage:stalled` precedence, any non-success conclusion.)
- **FR-007d**: While the issue's current finalize run is queued or in progress, the harness MUST NOT merge and MUST keep waiting, bounded by the existing `GATE_BLOCKED_ALLOWANCE_SECONDS` (no new limit), measured from when the issue first carries `stage:review` with the final PR mergeable. When the allowance runs out before the run completes, the harness MUST NOT merge and MUST end the attempt with the `fail-wrong-output` verdict, naming the finalize run and its status (queued or in progress). It MUST NOT label this case as a stage that never reported, since the run has already flipped the label. (Clarified 2026-12-04, round-3 Q1 option 1.)
- **FR-007c**: This feature MUST amend the live finalize-workflow contract (`specs/006-finalize-stage/contracts/finalize-workflow.md`) so that its post-PR order matches the shipped flip-first order (label flip before the metadata commit), since contracts under `specs/*/contracts/` are live and fixed like code. (Clarified 2026-12-04, Q2 option 1.)
- **FR-008**: Existing behaviour that does not concern ordering MUST be unchanged: the announcement text, the remaining-manual-work announcement, the re-review request, the PR label mirroring, and the harness's existing stall verdicts and allowances.
- **FR-009**: The reference documentation (docs/reference.md) MUST be updated if the change alters any signal, default or limit it lists.

### Key Entities

- **Ready signal**: what the harness reads to decide finalize has reported the final PR and finished writing to it: the `stage:review` label on the lifecycle issue AND successful completion of that issue's current finalize run (FR-007); any non-success completion ends the harness attempt instead, with the existing `stage:stalled` verdict when the issue carries `stage:stalled` and `fail-wrong-output` otherwise (FR-007b); a run that does not complete within the allowance ends the attempt `fail-wrong-output` (FR-007d).
- **Current finalize run**: the most recent finalize run (latest attempt, including refresh runs) for the lifecycle issue; an earlier completed run is stale once a later one exists.
- **Finalize's last write**: the `spec-meta.json` metadata commit pushed to `spec/<slug>`, or the run's determination that no commit was needed.
- **Final PR**: the pull request from `spec/<slug>` to the default branch that the harness or a reviewer merges.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: In a test where the harness merges at the earliest moment its rule allows, with no poll delay, 100% of merged final PRs contain finalize's metadata commit (0 lost metadata commits across the test runs).
- **SC-002**: In a finalize run whose metadata push is forced to fail, the lifecycle issue still ends at `stage:review` in 100% of runs.
- **SC-003**: The ordering gate fails on a fixture whose harness merge does not wait for the current finalize run to complete and passes on the shipped workflows.
- **SC-004**: When the issue's current finalize run completes successfully, the harness merges the final PR within one poll interval of the later of (a) that run's completion and (b) the PR becoming mergeable with its checks reported under the harness's existing merge rule. The added delay is measured from that point, not from the label flip or the PR's opening; SC-004 bounds only the delay this feature adds, and FR-008 keeps the existing merge rule. (Clarified 2026-12-04, Q3 option 1; refined 2026-12-04, round-3 Q2 option 1.)
- **SC-005**: In a test where an earlier finalize run on the issue has completed and a later finalize run (a re-run or a refresh) is still in progress, the harness merges 0 times until the later run completes.
- **SC-006**: In a test where the issue's current finalize run completes with any non-success conclusion (failure, cancelled, `timed_out`, `startup_failure`), the harness merges 0 times in 100% of runs; its attempt ends with the existing `stage:stalled` verdict (`fail-incomplete`) when the issue carries `stage:stalled`, and otherwise ends `fail-wrong-output` naming that run and its conclusion without waiting out the allowance.
- **SC-007**: In a test where the issue's current finalize run stays queued or in progress past `GATE_BLOCKED_ALLOWANCE_SECONDS` (measured from when the issue first carries `stage:review` with the PR mergeable), the harness merges 0 times and ends its attempt `fail-wrong-output` naming that run and its status.

## Assumptions

- The defect is a latent race, not an observed loss: the backlog line says the 30-second poll covers it in practice, so this is preventive work with no urgency beyond correctness.
- The metadata on the default branch matters as a record (later reads of `spec-meta.json` and the board's closed-without-landing checks read `.stage`), so losing it is a silent wrong reading rather than a cosmetic gap.
- rebase.yml's force-push of the spec branch remains the most likely cause of a failed metadata push, and this feature does not change rebase.yml.
- The harness's existing allowance (`GATE_BLOCKED_ALLOWANCE_SECONDS`) for a stage that never reports is reused for any new wait rather than introducing a new limit; for the wait on the current finalize run it is measured from when the issue first carries `stage:review` with the PR mergeable (FR-007d).
- #932's decision that the harness waits for the stage to report its PR before merging stands; this feature tightens what "reported" means rather than reversing it.

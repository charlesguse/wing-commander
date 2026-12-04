# Feature Specification: Keep a Feature's Spec Off Main Until the Feature Merges

**Feature Branch**: `spec-draft/137-spec-off-main`

**Created**: 2026-11-29

**Status**: Draft

**Input**: User description: "Keep a feature's spec off main until the feature merges (#1141). Owner direction, 2026-11-15: a feature's spec, and everything after it, should be written on branches away from `main` and reach `main` once, with the finished feature. Owner decision, 2026-11-22: use the series layout (the draft spec PR merges into the feature's own branch, the shape plan and tasks already use), and no change in who approves a spec."

## Context

Today a feature reaches `main` twice. Intake opens the draft spec PR (`spec-draft/NNN-slug`) against `main`, and merging it approves the spec and starts plan. Everything after that (plan, tasks, implement, converge) happens on the feature's own integration branch (`spec/NNN-slug`), and the final PR brings that branch to `main`. The spec is the only stage that merges into `main`.

Counts the owner read on 2026-11-15: in the 30 days to 2026-11-14, 18 of 48 merges into `main` were lifecycle merges (9 spec PRs, 9 final PRs). 110 spec PRs have merged against 101 final PRs, so some specs sit on `main` with no feature behind them. One of the last 12 releases (v2.7.20) was cut from two spec merges and nothing else. The gate suite does not run on a spec PR, so a spec merge moves `main` without the gate suite having run.

Decisions already made by the owner, which this spec does not reopen:

- **Series layout** (2026-11-22): the draft spec PR merges into the feature's own branch, `spec/NNN-slug`. It is not a single branch with no draft PR.
- **Approval is unchanged** (2026-11-22): a maintainer merging the draft spec PR still approves the spec and still starts plan.

## Clarifications

### Session 2026-11-29

- Q: What does the final review do when the spec changed after approval? → A: It raises the change as a finding the review round must clear, by a fix or a justification, before the PR can merge. No maintainer re-approval step. (User Story 3, FR-008)
- Q: What happens to an approved spec whose feature is abandoned? → A: The feature branch is kept as the record, marked or listed as abandoned. Nothing is deleted, in line with cleanup's "mark stalled, never destroy" rule. (User Story 6, FR-018)
- Q: Does this repository switch on ship, and is today's behaviour ever removed? → A: This repository switches to the new behaviour on ship, by the owner setting the switch. Today's behaviour stays indefinitely as the default for adopters; nothing is removed. (FR-014)

### Session 2026-12-03

- Q: Once this repository switches on, which layout or layouts must the daily end-to-end run (in its test repository) drive? → A: Both layouts, alternating by day, the way the run already alternates between the default runner and the container image. (FR-020)
- Q: Under FR-008, who may give the justification that clears a post-approval spec change, and where is it recorded? → A: The fold/implement agent writes the justification into the repository next to the approval point; the final review shows the diff and the justification and treats the change as cleared. (User Story 3, FR-008)
- Q: What event makes a feature "abandoned after its spec was approved"? → A: The lifecycle issue is closed while the final PR has not merged. (User Story 6, FR-018)

### Session 2026-12-04

- Q: Under FR-008, does a justification clear only the spec change it was written for, so a later further edit to spec.md is raised again as a new finding? → A: Yes. Each justification is bound to the spec version it covers; any later change to spec.md re-opens the finding until a new justification or a fix clears it. (User Story 3, FR-008)
- Q: Under FR-009, when the approval point is missing or unreadable, does that block the final PR merge as a finding the review round must clear? → A: Yes. It is an open in-scope finding that blocks the lifecycle merge until the approval point is restored or a maintainer merges by hand. (User Story 3, FR-009)
- Q: How should the approval point name the approved spec so the default rebase sync of the feature branch does not make it unreadable? → A: By content, not by a feature-branch commit: it names a hash of the approved `spec.md`, recoverable from the merged draft spec PR's refs, so it survives a rebase whatever sync method the repository chose. (User Story 3, FR-006)
- Q: Must the recorded approval point be protected from, or checked against, edits by the stage agents whose spec changes it exists to catch? → A: Checked. The final review checks the recorded approval point against GitHub's own record of the merged draft spec PR (merge commit, merger, time), which no stage agent can alter; a record that disagrees is treated like a missing one (FR-009). (User Story 3, FR-006, FR-009)
- Q: With layouts and runner mode both alternating by day, each layout always runs on the same runner mode; should the daily run cover all four layout x runner-mode combinations? → A: Yes. Cover all four combinations over a four-day cycle (layout alternates daily, runner mode every two days, or an equivalent schedule), still catching a break in either layout within two days and adding no daily cost. (FR-020)
- Q: Should FR-020's coverage guarantees count only the scheduled verifications that actually run and lapse while the container leg is paused, the way spec 054 SC-009 does, and does FR-020 knowingly replace spec 054's day-by-day runner-mode alternation? → A: Coverage is counted over consecutive scheduled verifications that actually run, not calendar days. While the container leg is paused, the four-combination obligation is dropped and each run reports that it was dropped. FR-020 replaces spec 054's day-by-day runner-mode alternation. (FR-020)

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Approving a spec without touching main (Priority: P1)

A maintainer reviews a draft spec PR for a new feature and merges it. The spec lands on the feature's own branch, plan starts as it does today, and `main` does not move.

**Why this priority**: This is the whole point of the change. Without it nothing else in this spec applies.

**Independent Test**: In a repository with the new behaviour switched on, file a lifecycle, let intake open the draft spec PR, merge it, and confirm that (a) the PR's base was the feature's branch, (b) `main`'s head did not change, and (c) plan started and found the spec.

**Acceptance Scenarios**:

1. **Given** the new behaviour is switched on and a lifecycle reaches intake, **When** intake opens the draft spec PR, **Then** the PR's base is the feature's own branch (`spec/NNN-slug`), and that branch exists at that moment, created from the default branch.
2. **Given** a draft spec PR whose base is the feature's branch, **When** a maintainer merges it, **Then** plan starts for that feature, reads the spec and its metadata from the feature's branch, and posts its status to the lifecycle issue exactly as it does today.
3. **Given** a draft spec PR whose base is the feature's branch, **When** it merges, **Then** no commit lands on `main` and no release is cut.
4. **Given** a draft spec PR whose base is the feature's branch, **When** someone other than a maintainer tries to merge it or the pipeline's bot is asked to merge it, **Then** the approval rules are those that hold today: only a maintainer's merge approves the spec, and the bot never merges a spec PR.

---

### User Story 2 - One pull request into main per feature (Priority: P1)

When a feature is finished, the final PR brings the spec, the plan, the tasks and the code to `main` together, in one merge, and the gate suite runs on it.

**Why this priority**: It is the second half of the owner's direction: `main` receives one PR per feature.

**Independent Test**: Drive one lifecycle under the new behaviour to the final PR and confirm the final PR's diff adds the feature's spec directory as well as the code, that the gate suite ran on its head, and that this is the only lifecycle merge into `main` for that feature.

**Acceptance Scenarios**:

1. **Given** a lifecycle that ran under the new behaviour, **When** finalize opens the final PR to `main`, **Then** the PR contains the feature's spec, plan, tasks and implementation.
2. **Given** that final PR, **When** checks run, **Then** the gate suite runs on its head, as it does on every final PR today.
3. **Given** a lifecycle that ran under the new behaviour from start to finish, **When** its history is read, **Then** exactly one of its pull requests has `main` as its base.

---

### User Story 3 - The approved spec stays a fixed reference (Priority: P1)

A reviewer of the final PR can see what the spec said when it was approved and whether it has changed since, even though the spec arrives on `main` as a new file.

**Why this priority**: Today the approved spec is already on `main`, so any later edit shows up as a diff in the final PR. Moving the spec off `main` loses that unless the approval point is recorded. Without this the change weakens review.

**Independent Test**: Approve a spec under the new behaviour, edit `spec.md` on the feature branch during implement, open the final PR, and confirm the final review reports the edit against the approved version.

**Acceptance Scenarios**:

1. **Given** a draft spec PR is merged into the feature's branch, **When** the merge completes, **Then** the pipeline records the approval point: which version of the spec was approved (named by a hash of the approved `spec.md`, not by a feature-branch commit), by whom and when, in a place later stages and the final review can read without the lifecycle issue's comments.
2. **Given** an approved spec whose `spec.md` is unchanged since approval, **When** the final review runs, **Then** it reports that the spec matches the approved version.
3. **Given** an approved spec whose `spec.md` changed after approval, **When** the final review runs, **Then** it shows the difference between the approved version and the current one, and raises the change as a finding the review round must clear, by a fix or a justification, before the PR can merge; no maintainer re-approval of the spec is required.
4. **Given** an approved spec whose `spec.md` changed after approval and a justification for the change written into the repository next to the approval point by the fold/implement agent, **When** the final review runs, **Then** it shows the difference and the justification together and treats the change as cleared, and later review rounds do not raise it again while `spec.md` stays at the version the justification covers.
5. **Given** a justification that cleared a post-approval change, **When** `spec.md` changes again after that justification, **Then** the final review re-opens the finding, and it stays open until a new justification for the current version or a fix clears it.
6. **Given** the approval point cannot be read (missing or unreadable), or disagrees with GitHub's own record of the merged draft spec PR, **When** the final review runs, **Then** it says so on the lifecycle issue, does not report the spec as unchanged, and raises an open in-scope finding that blocks the final PR's merge until the approval point is restored or a maintainer merges by hand.
7. **Given** an approved spec whose feature branch has since been rebased onto the default branch, **When** the final review runs, **Then** it still finds the approved version by its content hash and compares against it.
8. **Given** a recorded approval point that a stage agent edited, so it no longer agrees with GitHub's record of the merged draft spec PR (merge commit, merger, time), **When** the final review runs, **Then** it treats the approval point as missing under FR-009.

---

### User Story 4 - Lifecycles already in flight finish unchanged (Priority: P2)

A lifecycle whose spec already merged into `main` under today's behaviour keeps going to its final PR without anyone moving its spec.

**Why this priority**: Several lifecycles are in flight at any time. Stranding one would cost more than the change saves.

**Independent Test**: With the new behaviour switched on, take a lifecycle whose spec is already on `main` and drive it through plan, tasks, implement and finalize; confirm every stage finds its spec and the final PR merges normally.

**Acceptance Scenarios**:

1. **Given** a lifecycle whose spec merged into `main` before the switch, **When** any later stage runs after the switch, **Then** it finds the spec where it is (on `main` and on the feature's branch created from it) and completes as it would have before.
2. **Given** a lifecycle whose draft spec PR is open against `main` at the moment of the switch, **When** a maintainer merges it, **Then** plan starts as it does today; the pipeline does not require the PR to be re-opened against the feature branch.
3. **Given** a lifecycle whose spec is on `main`, **When** its final review runs, **Then** the spec's approved version is the one on `main`, and any later edit shows as a diff, as today.

---

### User Story 5 - A repository chooses the behaviour (Priority: P2)

A repository that pins the stages by release tag sees no change until it opts in. A repository that opts in gets the new behaviour on its next lifecycle.

**Why this priority**: The stages are a published contract that adopters pin; changing the default would break them.

**Independent Test**: Run intake in a repository that has not opted in and confirm the draft PR targets `main`; opt in and confirm the next draft PR targets the feature branch.

**Acceptance Scenarios**:

1. **Given** a repository that has not opted in, **When** a lifecycle runs, **Then** every stage behaves as it does today.
2. **Given** a repository that has opted in, **When** a new lifecycle reaches intake, **Then** it uses the new behaviour from intake to the final PR.
3. **Given** a repository that switches the setting while a lifecycle is mid-flight, **When** that lifecycle's next stage runs, **Then** it follows the layout the lifecycle started with, not the current setting.

---

### User Story 6 - Numbering, visibility and clean-up still work (Priority: P3)

Approved specs that live on branches for weeks do not collide on numbers, can still be found by other lifecycles and sessions, and are cleaned up when they are closed or abandoned.

**Why this priority**: These are the side effects the owner listed as things the change has to keep. Each one is small, but each one fails quietly if missed.

**Independent Test**: With two approved specs on feature branches and none on `main`, file a third lifecycle and confirm it gets a number neither of the others has; confirm both approved specs appear where approved-but-unbuilt specs are listed; close one draft unmerged and confirm the branches it left are cleaned up.

**Acceptance Scenarios**:

1. **Given** approved specs that exist only on feature branches, **When** intake allocates the next feature number, **Then** the number is not one any of those specs uses.
2. **Given** an approved spec whose feature has not merged, **When** a maintainer, a session or another lifecycle looks for the specs that exist, **Then** it can find that spec and the branch it lives on from one place the pipeline keeps current.
3. **Given** a draft spec PR closed without merging, **When** cleanup runs, **Then** the draft branch and any feature branch created for it are removed, and the lifecycle issue says so.
4. **Given** a feature abandoned after its spec was approved (its lifecycle issue is closed while its final PR has not merged), **When** cleanup runs, **Then** the feature branch is kept as the record of the approved spec and is marked or listed as abandoned; nothing is deleted, in line with cleanup's "mark stalled, never destroy" rule, and the lifecycle issue says so.

---

### Edge Cases

- The feature branch already exists when intake runs (a re-run, or a name collision): intake reuses it only when it belongs to this lifecycle, and otherwise stops and says so on the lifecycle issue.
- The default branch moves between the feature branch being created and the draft spec PR merging: the draft PR still merges into the feature branch, and later stages bring the branch up to date as they do today.
- The draft spec PR gets more review rounds after the feature branch exists: each round's edits land on the draft branch, never directly on the feature branch.
- A plan or later stage is dispatched by hand for a lifecycle under the new behaviour: it finds the spec on the feature branch, not on the default branch.
- A stage started by a merge into the feature branch runs that branch's copy of the triggering wrapper, not `main`'s: the feature branch must carry a wrapper that triggers on the draft spec PR's merge, and a stale copy on the branch must not silently skip plan.
- The daily end-to-end run must exercise both layouts, alternating run by run, so a break in either path is caught within two consecutive scheduled verifications that actually run, and must cover every layout x runner-mode combination over four consecutive such verifications, so a break that shows only on one runner mode in one layout is caught within four of them. Days on which no scheduled verification runs do not count toward either window.
- The container leg is paused: the four-combination obligation is dropped for as long as it stays paused, the layout alternation continues on the default runner, and each run reports that the four-combination coverage was dropped.
- The feature branch is rebased or otherwise rewritten after approval: the approval point names the approved spec by content, not by a feature-branch commit, so it stays readable. If the approved content still cannot be recovered from the merged draft spec PR's refs, the final review reports that the approved version cannot be found rather than comparing against nothing, and treats it as an unreadable approval point under FR-009 (a blocking finding).

## Requirements *(mandatory)*

### Functional Requirements

**Draft spec and approval**

- **FR-001**: When the new behaviour is on, intake MUST create the feature's own branch from the default branch before it opens the draft spec PR, and MUST open the draft spec PR with that branch as its base.
- **FR-002**: Merging a draft spec PR into the feature's branch MUST start plan for that feature, in the same way that merging it into `main` does today.
- **FR-003**: Plan and every later stage MUST read the spec and its metadata from the feature's branch when the lifecycle uses the new behaviour.
- **FR-004**: Who may approve a spec MUST NOT change: only a maintainer's merge of the draft spec PR approves it, and the pipeline's bot MUST NOT merge a spec PR under either behaviour.
- **FR-005**: Under the new behaviour, approving a spec MUST NOT add a commit to `main`.

**The approved spec as a reference**

- **FR-006**: When a draft spec PR merges into the feature's branch, the pipeline MUST record the approval point: the approved spec's version, the approving maintainer and the time, readable by later stages and by the final review from the repository itself. The version MUST be named by content (a hash of the approved `spec.md`, recoverable from the merged draft spec PR's refs), not by a feature-branch commit, so the approval point stays readable after the feature branch is rebased, whatever sync method the repository chose.
- **FR-007**: The final review MUST compare the feature's current spec against the recorded approval point and report whether it changed, showing the difference when it did.
- **FR-008**: When the spec changed after approval, the final review MUST raise the change as a finding the review round has to clear, by a fix or a justification, before the final PR can merge. It MUST NOT require a maintainer to re-approve the spec. The justification is written by the fold/implement agent into the repository next to the approval point; when one is present, the final review MUST show the difference together with the justification and treat the change as cleared, so later review rounds do not raise it again. Each justification MUST be bound to the spec version it covers: any later change to `spec.md` MUST re-open the finding until a new justification or a fix clears it.
- **FR-009**: The final review MUST check the recorded approval point, including its `spec.md` hash, against GitHub's own record of the merged draft spec PR (merge commit, merger, time, and the hash of the `spec.md` that PR carried), which no stage agent can alter; an approval point that disagrees with that record MUST be treated as missing. When the approval point is missing, cannot be read, or disagrees, the final review MUST say so on the lifecycle issue and MUST NOT report the spec as unchanged. It MUST raise this as an open in-scope finding that blocks the final PR's merge until the approval point is restored or a maintainer merges by hand.

**One merge into main**

- **FR-010**: Under the new behaviour, the final PR MUST carry the feature's spec directory together with its plan, tasks and code, and MUST be the only pull request of the lifecycle whose base is `main`. Here and in User Story 2 and SC-001, a lifecycle's pull requests are its stage pull requests (the draft spec, plan, tasks, implement and final PRs); a spin-off PR that a PR-conversation command opens to the default branch for an unrelated change is not one of them.

**Choice per repository and lifecycles in flight**

- **FR-011**: The behaviour MUST be a per-repository choice, and the default MUST be today's behaviour, so a repository that pins the stages sees no change until it opts in.
- **FR-012**: A lifecycle MUST keep the layout it started with until it ends, whatever the setting says later; the layout MUST be recorded with the lifecycle so each stage can read it.
- **FR-013**: A lifecycle whose spec is already on `main`, or whose draft spec PR is open against `main`, MUST finish under today's behaviour without manual steps.
- **FR-014**: This repository MUST switch to the new behaviour when the feature ships, by the owner setting the repository switch. Today's behaviour MUST stay, indefinitely, as the default for adopters; it is not removed.

**Numbering, visibility, clean-up**

- **FR-015**: Feature-number allocation MUST count specs that exist only on feature branches, for as long as those branches exist, so no two lifecycles share a number.
- **FR-016**: The pipeline MUST keep one place current, readable by maintainers, sessions and other lifecycles, that lists every approved spec whose feature has not merged and the branch it lives on.
- **FR-017**: Cleanup MUST remove both the draft branch and the feature branch when a draft spec PR is closed unmerged under the new behaviour, and MUST report what it removed on the lifecycle issue.
- **FR-018**: A feature is abandoned after its spec was approved when its lifecycle issue is closed while its final PR has not merged. Cleanup of such a feature MUST keep the feature branch as the record, mark or list it as abandoned, delete nothing, and report this on the lifecycle issue.

**Governance and verification**

- **FR-019**: The constitution's branch conventions, which name "draft spec PRs to main", MUST be amended to describe both behaviours before the new behaviour ships; the amendment is a human-merged PR, like every amendment.
- **FR-020**: Once this repository switches on, the daily end-to-end run MUST drive both layouts, alternating from one scheduled verification to the next. Over any four consecutive scheduled verifications that actually run, it MUST cover all four layout x runner-mode combinations (for example, layout alternating every run and runner mode every two runs, or an equivalent schedule), so no layout always runs on the same runner mode. It MUST exercise each layout at least once in any two consecutive scheduled verifications that actually run, and MUST NOT add runs to a day. Coverage is counted over scheduled verifications that actually run, not calendar days, following spec 054 SC-009. While the container leg is paused, the four-combination obligation is dropped (the layout alternation still holds) and each run MUST report that it was dropped. This schedule replaces spec 054's day-by-day runner-mode alternation.
- **FR-021**: Every stage that would start, or fail to start, because of the new branch layout MUST post its status on the lifecycle issue; a stage that cannot find the spec MUST say where it looked, never stall silently.

### Key Entities

- **Draft spec PR**: the pull request intake opens from `spec-draft/NNN-slug`. Its base is `main` today and the feature's branch under the new behaviour. A maintainer merging it approves the spec.
- **Feature branch**: `spec/NNN-slug`, the long-lived integration branch. Under the new behaviour it exists from intake onward and is where the approved spec first lands.
- **Approval point**: the record of which version of the spec was approved, by whom and when. Today the copy on `main` serves as this record; under the new behaviour it has to be recorded explicitly, naming the approved version by a hash of its `spec.md` and checked by the final review against GitHub's record of the merged draft spec PR. Any justification for a later spec change is recorded next to it and names the spec version it covers.
- **Lifecycle layout**: which of the two behaviours a lifecycle runs under, fixed when it starts.
- **Repository setting**: the per-repository switch that picks the layout for new lifecycles.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: For every lifecycle that runs under the new behaviour, exactly one of its pull requests merges into `main` (the final PR), where today there are two.
- **SC-002**: Under the new behaviour, no release is cut from spec approvals alone; the count of such releases goes from 1 in the last 12 to 0.
- **SC-003**: Every lifecycle merge into `main` under the new behaviour is one the gate suite ran on (100%, against 0 of the last 3 spec merges today).
- **SC-004**: In 100% of final reviews under the new behaviour, the reviewer is told whether the spec changed since approval, and sees the difference when it did.
- **SC-005**: Every lifecycle that was in flight when the switch happens reaches its final PR with no manual step to move its spec.
- **SC-006**: A repository that has not opted in sees no change in any stage's behaviour, confirmed by running the existing lifecycle end to end with the setting off.
- **SC-007**: No two lifecycles are given the same feature number while approved specs live only on feature branches.
- **SC-008**: Within one daily refresh, every approved-but-unbuilt spec is listed, with its branch, in the place the pipeline keeps for them.

## Assumptions

- The series layout and unchanged approval are settled by the owner (2026-11-22) and are not questions for clarify.
- The per-repository choice with today's behaviour as default was proposed by the session that filed #1141 and was confirmed by the owner in clarify (2026-11-29): today's behaviour stays the default for adopters indefinitely, and this repository opts in when the feature ships (FR-014).
- Plan, tasks and implement already work on the feature's branch; the change is mostly about where the draft spec PR merges, when the feature branch is created, and where later stages look for the spec.
- The approval point is recorded in the repository (for example alongside the spec's existing lifecycle metadata) rather than only in an issue comment, so deterministic code can read it; the exact form is a plan-stage decision.
- The "one place" that lists approved-but-unbuilt specs can be an existing tracking surface (such as the Roadmap or Board status report) rather than a new one; the choice is a plan-stage decision.
- Work starts only after #1143, #1142 and #1137 are through, per the owner's decision of 2026-11-22.
- The issue's list of touch points (intake, the plan wrapper's trigger, plan's lookup of the spec, the constitution, the wrapper copy on the merged-into branch, the nightly end-to-end run, and the 15 workflow files and 11 gates that name the draft branch prefix) is a pointer for the plan stage, not a requirement of this spec.

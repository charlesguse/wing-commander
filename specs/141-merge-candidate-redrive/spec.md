# Feature Specification: After Each Merge, Re-drive One Run That Reaches the Change and Record It as a Candidate Proof

**Feature Branch**: `141-merge-candidate-redrive`

**Created**: 2026-12-03

**Status**: Draft

**Input**: User description: "After each merge, re-drive one run that reaches the change and record it as a candidate proof" (lifecycle issue #1444)

**Layer**: consuming instrument (Principle VII). The feature is repository-only behaviour of this repository's own proof list and board status report; it adds nothing to the published contract of `workflow_call` stage workflows.

## Background

A fix to behaviour that only runs in Actions is proven after merge by re-driving one run and recording the evidence on the PR or the issue (constitution Principle X, CLAUDE.md). The board loop's `prove` step does this for the fix PRs the board loop merges itself. For a merge by a session or by the owner, nothing does it: the daily proof list (spec 124) classifies the merge, and a person or session has to come back to it. In practice "proof pending" records accumulate, and the proof is done late or not at all.

Spec 124 made the proof list read-only on purpose: it starts no run (its FR-014) and writes nothing but its report section (its FR-015). This feature adds a separate, per-merge step beside it that re-drives one run and records it as a **candidate**: a run of a workflow that reaches the change finished, on the merged commit. It never says the change is proven. A session, or the owner, reads the run and records the proof as today.

Decided by the owner (2026-12-02): the step records a candidate run and no more. Having an agent read the run and decide the proof is to be reconsidered after a few weeks of this approach, not built now. The owner also wants the proof list to show an entry whose proof attempt was made and set apart, so it does not read the same as one never tried.

## Clarifications

### Session 2026-12-04

- Q: Is a dispatched run of a stage that has an agent allowed, given it spends usage, or only runs with no agent? → A: Only runs that have no agent. A wrapper whose run would invoke an agent counts as not dispatchable and the PR gets FR-005's notice. Allowing at most one agent-bearing run per merge is to be revisited once there is a record of how many merges get the not-dispatchable notice. (FR-006)
- Q: After how long does an unconfirmed candidate show on the Board status report as waiting on a person? → A: After one day with no record comment. (FR-012)
- Q: Which credential does the dispatch and the comment use, and to which job is it scoped? → A: `GITHUB_TOKEN` with `actions: write` and `pull-requests: write`, granted only to the single dispatch-and-record job. (FR-016)
- Q: When the rule picks `board-loop.yml` for a merge with no board item, should this step dispatch a directed run, or treat `board-loop.yml` as not dispatchable? → A: Not dispatchable. A directed run needs a board item and its prove job closes issues, a durable action outside this step's candidate-only scope; the PR gets FR-005's notice with the reason "not dispatchable unattended". (FR-005)
- Q: In the proof list's names-only (shortened) form, does each state-4/5 entry keep its attempt status? → A: Yes. Each state-4/5 entry keeps a one-word attempt status (candidate / set apart / none) in the names-only form, and the live contract `specs/124-merge-proof-list/contracts/proof-list-report.md` is updated in the same change, so SC-005 holds at every report size. (FR-011)
- Q: Should a board-loop `prove`-step run that finished (success or failure) on the merge count as a candidate, not as set apart? → A: Yes. A finished run (success or failure) from either mechanism is a candidate; only not-started, unfinished, displaced, uncorrelated, group-busy, no-target, nothing-reaches, paused and agent-bearing outcomes are set apart, so the attempt status depends on the outcome and not on who merged. (FR-011)
- Q: Does a wrapper count as agent-bearing (FR-006) when it runs the agent action with no model credential, as `wing-commander-private-image-dogfood.yml`'s startup check does? → A: No. A job counts as agent-bearing when it passes a model credential to the agent action; the concern is usage spend, and a job with no model credential spends none, so such a wrapper is dispatchable. FR-006 states the test so deterministic code can apply it. (FR-006)
- Q: Are `board-loop.yml` and agent-bearing wrappers removed from the dispatchable set before `redrive_target` picks, or is the pick made first and the notice posted when it is excluded? → A: Narrow first. They are dropped from the dispatchable set passed to `redrive_target`, the way FR-002 already narrows by `is_safe_redrive_target`, so an eligible reaching wrapper is still dispatched; FR-005's "not dispatchable unattended" notice applies when only `board-loop.yml` reaches the change. This supersedes the earlier "when the rule picks `board-loop.yml`" wording. (FR-002, FR-005, FR-006)
- Q (from the spec review): Must the dispatched run be on the merge commit exactly? → A: No. Since a dispatch names a branch, not a commit, FR-002 requires a run on a commit that contains the merge, consistent with FR-007 and the edge cases. (FR-002)
- Q (from the spec review): Is a dispatched run that ends cancelled, timed_out, skipped or with any conclusion other than success or failure a candidate or set apart? → A: Set apart. A dispatched run is a candidate only when it ends success or failure; any other conclusion gets FR-008's set-apart notice with the board loop's reason, matching FR-011 and the board loop's existing taxonomy, so neither mechanism changes how it classes an outcome. (FR-007, FR-008, FR-011, US1 scenario 2)
- Q (from the spec review, round 4): FR-010 never named where a record goes when a PR comment would start a pipeline run, and FR-016's credential can't write an issue: drop the relocation, or name a place and widen the grant? → A: Drop the relocation. Every record and notice stays on the merged pull request: comments posted with `GITHUB_TOKEN` never start a workflow (`docs/setup.md`) and comment-triggered stages ignore bots (Principle V), so SC-004 still holds and FR-016 and FR-011 need no change. The round's other finding is folded in: US3 scenario 2 sets apart only a board-loop `prove`-step notice whose outcome is a set-apart one. (FR-010, US3 scenario 2, US5 scenario 3)
- Q (from the spec review, round 5): When the wrapper `redrive_target` would pick is paused but another eligible reaching wrapper is not, is the paused wrapper removed before the pick, or does the pick stand and the "paused" notice get posted? → A: Narrow first, matching the round-3 answer. Paused wrappers are removed from the dispatchable set before `redrive_target` picks, like `board-loop.yml` and agent-bearing wrappers, so an unpaused eligible reaching wrapper is still dispatched; the "paused" notice is posted only when every otherwise dispatchable reaching wrapper is paused. The round's other finding is folded in: FR-011 requires spec 124's live contract `proof-list-report.md` to cover, in both its full and names-only forms, the per-entry attempt status and the three attempt-status counts. (FR-002, FR-005, FR-011, US2 scenario 2)

## User Scenarios & Testing *(mandatory)*

### User Story 1 - A merge that needs a run gets one dispatched and a candidate recorded (Priority: P1)

A session or the owner merges a pull request that changes behaviour only Actions runs. Without anyone coming back to it, one run of a workflow that reaches the change is dispatched on the default branch and runs on a commit that contains the merge, and when that run finishes with success or failure a record appears on the merged pull request. The record links the run, names the workflow, gives its conclusion, and says plainly that it is a candidate: a run that reaches the change finished on the merged commit, and nobody has yet checked that it took the changed path. The person who confirms the proof reads that run instead of finding and dispatching one.

**Why this priority**: This is the gap the issue names. The proof list already shows which merges have nothing on record; a candidate run on each removes the slowest part of proving one, finding and starting the run.

**Independent Test**: Merge a pull request that changes a path a dispatchable wrapper reaches; confirm exactly one run of that wrapper is dispatched on the default branch and runs on a commit that contains the merge, and that once it finishes the pull request carries one candidate record linking it, with the wording that it is a candidate and not a proof.

**Acceptance Scenarios**:

1. **Given** a merge to the default branch whose changed paths need a run by the shared rule and are reached by a wrapper that can be dispatched unattended, **When** the merge lands, **Then** exactly one run of one such wrapper is dispatched on the default branch right after the merge (so it runs on a commit that contains the merge), chosen by the same rule the board loop's `prove` step uses over the narrowed dispatchable set (FR-002).
2. **Given** that dispatched run finishes with success or failure, **When** the step reads it, **Then** the merged pull request carries one candidate record that links the run, names its workflow, its conclusion and the commit it ran on, and states that it is a candidate and not a proof.
3. **Given** the dispatched run finishes with a failure, **When** the record is posted, **Then** the record still calls it a candidate run and gives the conclusion; it gives no verdict on the change (FR-009).
4. **Given** a merge whose changed paths need no run by the shared rule (for example only `docs/` or `specs/`), **When** the merge lands, **Then** nothing is dispatched and nothing is posted.

---

### User Story 2 - Where nothing can be dispatched, the PR says so (Priority: P1)

When a merge needs a run but no wrapper can dispatch one that reaches it — the change is reached only by an event, the only reaching wrapper cannot be dispatched unattended or would run an agent, or every otherwise dispatchable reaching workflow is paused — the merged pull request says so once, with the reason, and the proof stays manual.

**Why this priority**: Without it, a merge where nothing was dispatched reads the same as one the step never looked at, which is the confusion the proof list exists to remove.

**Independent Test**: Merge a change reached only by a workflow with no dispatch trigger; confirm nothing is dispatched and the pull request carries one notice naming that reason.

**Acceptance Scenarios**:

1. **Given** a merge that needs a run and whose reaching workflows have no unattended dispatch path, **When** the step runs, **Then** nothing is dispatched and the pull request carries one notice saying no run could be dispatched, which reaching workflows exist, and that the proof stays manual.
2. **Given** a merge whose every otherwise dispatchable reaching wrapper is paused by its kill switch, **When** the step runs, **Then** nothing is dispatched and the notice names the pause as the reason. When another eligible reaching wrapper is not paused, that one is dispatched instead and no "paused" notice is posted (FR-002, FR-005).
3. **Given** a merge that needs a run and that no workflow reaches at all, **When** the step runs, **Then** nothing is dispatched and the notice says no workflow reaches the change.
4. **Given** a merge whose only dispatchable reaching wrappers would invoke an agent, **When** the step runs, **Then** nothing is dispatched and the notice names "agent-bearing" as the reason (FR-006).
5. **Given** a merge with no board item that only `board-loop.yml` reaches, **When** the step runs, **Then** nothing is dispatched and the notice names "not dispatchable unattended" as the reason (FR-005).

---

### User Story 3 - The proof list shows candidates and set-apart attempts apart from untried entries (Priority: P2)

A reader of the proof list sees, among entries with nothing on record, which have a candidate run waiting to be confirmed, which had an attempt that was made and set apart (a run never started, displaced, uncorrelated, nothing dispatchable), and which were never tried. The Board status report shows the candidates nobody has confirmed, oldest first.

**Why this priority**: The owner asked for set-apart attempts to be visible (2026-12-02). Without this, the candidate records pile up unseen exactly as the "proof pending" records do today.

**Independent Test**: Build the proof list over a window holding one entry with a candidate record, one with a board-loop `prove` notice and one with neither; confirm each is shown with its own attempt status and none of the three counts as a proof.

**Acceptance Scenarios**:

1. **Given** an entry whose pull request carries a candidate record, **When** the proof list is built, **Then** the entry is not in state 2 by that record alone, and the report shows it as having a candidate run, linking it.
2. **Given** an entry whose pull request or board item carries a notice of an outcome FR-011 sets apart — a board loop `prove`-step notice only when its outcome is a set-apart one, or this step's FR-005 or FR-008 notice (a board-loop `prove`-step notice of a finished success or failure run is a candidate, scenario 4, not set apart) — **When** the proof list is built, **Then** the report shows that an attempt was made and set apart, with its reason, distinct from an entry with no attempt.
3. **Given** a candidate record older than the unconfirmed-candidate threshold (one day, FR-012) and no record comment naming a run for that entry, **When** the Board status report is built, **Then** it lists that candidate among what waits on a person.
4. **Given** an entry whose merge the board loop's `prove` step drove and whose dispatched run finished (success or failure), **When** the proof list is built, **Then** the report shows it as having a candidate run, the same as a finished run this step dispatched, and not as set apart.
5. **Given** the proof list's report is shortened to its names-only form, **When** a reader looks at a state-4/5 entry, **Then** the entry still carries a one-word attempt status (candidate / set apart / none).

---

### User Story 4 - One merge is driven once, whoever merged it (Priority: P2)

A merge the board loop made is driven by the board loop's `prove` step and not again by this step; a merge made by anyone else is driven by this step. Both use one rule, kept in one place, for what needs a run, which workflows reach it and which wrapper to dispatch.

**Why this priority**: Two dispatches of the same merge spend Actions minutes twice and leave two records that disagree about which run to read.

**Independent Test**: Merge one fix PR through the board loop and one by hand; confirm each gets exactly one dispatched run across both mechanisms.

**Acceptance Scenarios**:

1. **Given** a merge the board loop's `prove` step drives, **When** this step runs on the same merge, **Then** it dispatches nothing and posts nothing.
2. **Given** a merge made by a session or the owner, **When** this step runs, **Then** it dispatches at most one run, and the board loop's `prove` step dispatches none for it.
3. **Given** the same merge is seen twice by this step (a re-run, a retried trigger), **When** the second sees a dispatch or record already made for it, **Then** it dispatches nothing more and posts nothing more.

---

### User Story 5 - It is safe to leave running (Priority: P2)

The owner can leave the step on: it stops when its kill switch is set, acts only on merges to the default branch, never claims a proof, never starts a pipeline run with its comments, and holds write permission only where it needs it.

**Why this priority**: The step is the first part of the proof machinery outside the board loop that dispatches runs and posts comments, both of which spend and both of which can start other runs.

**Independent Test**: Set the kill switch and merge a change that needs a run; confirm nothing is dispatched or posted. Unset it and merge a final PR; confirm the record does not start a pipeline run.

**Acceptance Scenarios**:

1. **Given** the kill switch is set, **When** a merge lands, **Then** the step stands down with no dispatch and no comment.
2. **Given** a push to a branch other than the default branch, **When** it would trigger the step, **Then** the step does nothing.
3. **Given** a merged pull request where a person's comment would start a pipeline run (for example a final PR), **When** the step records a candidate or a notice on that pull request, **Then** no pipeline run starts because of it (FR-010).

---

### Edge Cases

- **Several merges land close together.** Each merge gets at most one dispatch of its own; a run dispatched for one merge is never recorded as the candidate of another, even when a later merge's commit contains it.
- **A later merge lands before the dispatched run starts.** The record names the commit the run actually ran on; when that is not the merge commit, the record says so, and it is still only a candidate.
- **The dispatched run never starts, is displaced, or cannot be correlated.** The pull request gets one notice with that reason (the reasons the board loop's `prove` step already distinguishes), and no candidate is recorded.
- **The dispatched run is still unfinished when the step stops waiting.** The pull request gets one notice that the run is unfinished, linking it; no candidate is recorded by the step.
- **The reaching wrapper runs an agent.** It is not dispatched (FR-006); the step treats it as not dispatchable and says so, naming the reason (Story 2).
- **The merged change is the step itself, or the proof list.** It is handled like any other merge by the rule as it stands in the merge's own tree.
- **A direct push to the default branch with no pull request.** There is no pull request to record on; the step dispatches nothing and the proof list shows it as today.
- **The merge is reverted before the run finishes.** The candidate is still recorded on the original pull request; it is a fact about a run, not a verdict.
- **A record comment from a person names the same run as a candidate.** The person's comment counts as a record under spec 124's rule; the candidate record itself never does.

## Requirements *(mandatory)*

### Functional Requirements

#### Deciding and dispatching

- **FR-001**: On each merge of a pull request to the default branch, the system MUST decide whether the change needs a run and which workflows reach it by the rule the board loop's `prove` step and the proof list already share (`board_prove.actions_only`, `reaching_workflows`), reused from its one home and not copied.
- **FR-002**: When a change needs a run, the system MUST pick the wrapper to dispatch by the same rule the board loop's `prove` step uses (`redrive_target`), applied to a dispatchable set narrowed before the pick: only targets `is_safe_redrive_target` accepts, with `board-loop.yml` (FR-005), wrappers paused by their kill switch (FR-005) and agent-bearing wrappers (FR-006) removed, so an eligible reaching wrapper is still dispatched when an excluded one also reaches the change. It MUST dispatch at most one run per merge, on the default branch right after the merge, and the run counts only when it ran on a commit that contains the merge; a dispatch names a branch, not a commit, so the run may land on a later commit, which FR-007's record names.
- **FR-003**: The system MUST NOT act on a merge the board loop's `prove` step drives, and the board loop's `prove` step MUST NOT act on a merge this step drives. Which mechanism drives a merge MUST be decided by one rule in one home that both consult.
- **FR-004**: The system MUST NOT dispatch a second run, or post a second record or notice, for a merge it has already acted on, including when the same merge is seen again by a re-run or retried trigger.
- **FR-005**: When no run can be dispatched — no workflow reaches the change, the change is reached only by an event, no reaching wrapper can be dispatched unattended, every otherwise dispatchable reaching wrapper is paused, or FR-006 rules it out — the system MUST dispatch nothing and post one notice on the merged pull request that names the reason and the reaching workflows, and says the proof stays manual. `board-loop.yml` is never dispatchable from this step (it is removed from the set before the pick, FR-002); when only `board-loop.yml` reaches the change, the notice names the reason "not dispatchable unattended": a directed board-loop run needs a board item and its prove job closes issues, a durable action outside this step's candidate-only scope (owner decision, 2026-12-04). A wrapper paused by its kill switch is likewise removed from the set before the pick (FR-002), so an unpaused eligible reaching wrapper is still dispatched; the notice names the reason "paused" only when every otherwise dispatchable reaching wrapper is paused (owner decision, 2026-12-04).
- **FR-006**: The system MUST dispatch only runs that invoke no agent. A wrapper is **agent-bearing** when any job its run would execute passes a model credential to the agent action; a job that runs the agent action with no model credential (for example `wing-commander-private-image-dogfood.yml`'s startup check) spends no usage and does not make its wrapper agent-bearing (owner decision, 2026-12-04). This test MUST be applied by deterministic code. An agent-bearing wrapper MUST NOT be dispatched: it is removed from the dispatchable set before the pick (FR-002), and when every otherwise dispatchable reaching wrapper is agent-bearing, the merge is treated as not dispatchable under FR-005 and the notice names that reason ("agent-bearing"). (Owner decision, 2026-12-04; allowing at most one agent-bearing run per merge is to be revisited once there is a record of how many merges get the not-dispatchable notice.)

#### Recording

- **FR-007**: When the dispatched run finishes with success or failure, the system MUST post one record on the merged pull request that links the run and names its workflow, its conclusion and the commit it ran on, and that states it is a **candidate**: a run of a workflow that reaches this change finished on the merged commit (or, when the run's commit differs, on which commit), and nobody has yet confirmed it took the changed path.
- **FR-008**: When the dispatched run never starts, is displaced, cannot be correlated, is still unfinished when the step stops waiting, or ends with any conclusion other than success or failure (for example cancelled, timed_out or skipped), the system MUST post one notice on the merged pull request naming that reason (using the board loop's outcome reasons, from their one home) and MUST NOT post a candidate record.
- **FR-009**: The system MUST NEVER claim a proof: no record or notice it posts says a change is proven or not proven, and none reads a run's conclusion as a verdict. The candidate record MUST carry a marker that the proof list sets apart, so that under spec 124's record rule (its FR-007) it never counts as a proof.
- **FR-010**: No record or notice the system posts MUST start a pipeline run. Every record and notice goes on the merged pull request itself, including a final PR; there is no relocation elsewhere. This holds because a comment posted with `GITHUB_TOKEN` (FR-016) starts no workflow (`docs/setup.md`) and comment-triggered stages ignore bot authors (Principle V) (owner decision, 2026-12-04).

#### The proof list and Board status

- **FR-011**: The proof list's report MUST show, for each entry in its states 4 and 5, whether a proof attempt is on record and what it was: a candidate run (linked), an attempt set apart with its reason (this step's notices of FR-005 and FR-008, and the board loop's `prove`-step notices), or no attempt. The report MUST give the count of entries in each of those three groups. A run that finished (success or failure) on the merge, dispatched by either this step or the board loop's `prove` step, is a candidate; only the not-started, unfinished, displaced, uncorrelated, group-busy, no-target, nothing-reaches, paused and agent-bearing outcomes, FR-005's "not dispatchable unattended", and a run that ended with any conclusion other than success or failure (FR-008, classed as the board loop classes it) are set apart, so the attempt status depends on the outcome and not on who merged (owner decision, 2026-12-04). In the report's names-only (shortened) form, each state-4/5 entry MUST keep a one-word attempt status (candidate / set apart / none), and the live contract `specs/124-merge-proof-list/contracts/proof-list-report.md` MUST be updated in the same change to describe, in both its full form and its names-only form, the per-entry attempt status and the three attempt-status counts, named so they are not read as spec 124's existing count of runs set apart (owner decision, 2026-12-04). The classification into spec 124's five states does not change.
- **FR-012**: The Board status report MUST list, oldest first, every candidate run that no record comment (spec 124's rule) has followed and that is older than one day (the unconfirmed-candidate threshold; owner decision, 2026-12-04), with the merged pull request, the run and the candidate's age.

#### Running and safety

- **FR-013**: The system MUST act only on merges to the default branch and MUST refuse any run whose ref is not the default branch before it dispatches or posts anything.
- **FR-014**: The system MUST carry a kill switch in the `WING_COMMANDER_*_PAUSED` family that stands it down with no dispatch and no comment. Creating the repository variable is the owner's.
- **FR-015**: The system MUST use no agent of its own; every decision it makes is deterministic code (Principle IX).
- **FR-016**: The dispatch and the comments MUST use `GITHUB_TOKEN` with `actions: write` and `pull-requests: write` (owner decision, 2026-12-04), and that write permission MUST be granted only to the single job that dispatches and records; every other job of the step runs read-only.
- **FR-017**: The daily proof list build keeps spec 124's FR-014 and FR-015 unchanged: it starts no run and writes nothing but its report section. Dispatching and posting belong only to this step.
- **FR-018**: `docs/reference.md` MUST list the new step with its trigger, kill switch, credential and what it posts, and its description of the board loop's prove step and of the proof list MUST be corrected where this feature changes them.

### Key Entities

- **Merge**: a pull request merged to the default branch — its merge commit, changed paths, who merged it, and whether the board loop drives it.
- **Dispatch**: the one run this step started for a merge — workflow, run id, the commit it ran on, the correlation it was found by.
- **Candidate record**: the comment that links a finished dispatched run and says it is a candidate, not a proof — the merge it belongs to, the run, its conclusion, its marker.
- **Set-apart notice**: a comment saying no candidate was recorded and why (nothing dispatchable, paused, never started, displaced, uncorrelated, unfinished, or a conclusion other than success or failure).
- **Attempt status**: per proof-list entry, one of candidate, set apart (with reason), or none — decided by the run's outcome, not by which mechanism dispatched it.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: Every merge by a session or the owner that needs a run ends with exactly one of: a candidate record, or one set-apart notice — on 100% of such merges over the first two weeks after the step is turned on.
- **SC-002**: No merge receives more than one dispatched run across this step and the board loop's `prove` step combined.
- **SC-003**: Zero records or notices posted by the step say a change is proven or not proven, and zero of them count as a proof in the proof list.
- **SC-004**: Zero pipeline runs are started by a comment the step posts.
- **SC-005**: A reader of the proof list can tell, for every entry in its states 4 and 5, whether it has a candidate, an attempt set apart, or no attempt, without opening a run or a pull request, at every report size, including the names-only form.
- **SC-006**: The rules for needing a run, reaching workflows, picking a wrapper and choosing which mechanism drives a merge each exist in exactly one place, and a gate fails if a copy of any reappears (CLAUDE.md "Shared logic has exactly one home").
- **SC-007**: A set kill switch, a non-default ref, a merge needing no run, a merge with nothing dispatchable, a merge reached only by agent-bearing wrappers, and a merge already acted on each end with no dispatch; each has a checked-in fixture.

## Assumptions

- **Trigger**: the step runs on each merge to the default branch (a push event per merge), separate from the proof list's daily build, which stays read-only as spec 124 requires. The issue's "extend the proof list" is read as extending the proof machinery and its report, not as giving the daily build write access.
- **Which merges**: only merges of a pull request; a direct push has nowhere to record and is left to the proof list as today.
- **Waiting**: how the step waits for the dispatched run to finish (in the same job, or by a later run that picks it up) is the plan's choice; the step stops waiting after a bounded time and then posts FR-008's "unfinished" notice.
- **Board-loop merges**: the default split is that the board loop keeps driving its own merges and this step drives everyone else's (FR-003); the plan decides how the shared "who drives this merge" rule reads that.
- **Outcome reasons** reuse the board loop's `prove`-step taxonomy (`OUTCOME_REASONS`) rather than inventing new ones, adding only what this step needs (for example "paused", "agent-bearing").
- **Proof confirmation** stays manual: a session or the owner reads the candidate run (for example with the `prove-after-merge` skill) and records the proof in the fixed form as today.

### Out of scope

- Deciding whether a run proves the change, by code or by agent (owner decision, 2026-12-02; to be reconsidered after a few weeks).
- Re-dispatching after a failed, displaced or unfinished candidate run.
- Changing spec 124's five states or its record rule, beyond setting the candidate marker apart (FR-009) and showing attempt status, including in the names-only form of its report contract (FR-011).
- Dispatching `board-loop.yml` from this step (FR-005).
- Proving direct pushes to the default branch.

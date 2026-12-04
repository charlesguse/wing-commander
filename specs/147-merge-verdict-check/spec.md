# Feature Specification: The Merge-Evidence Verdict Decides Merges, and a Check Carries It

**Feature Branch**: `147-merge-verdict-check`

**Created**: 2026-12-04

**Status**: Draft

**Input**: User description: "The merge-evidence verdict decides merges, and a check carries it" (lifecycle issue #1509)

**Layer**: consuming instrument (Principle VII). The feature changes this repository's own merge paths, its merge-evidence workflow and its audit, and ships a ruleset definition it does not apply; it adds nothing to the published contract of `workflow_call` stage workflows.

## Background

Spec 125 built the merge evidence audit in watching form. For every pull request into `main` it records a verdict on the exact head — the kind (`bump`, `board-fix`, `final`, `spec`, `maintainer`), each condition with its result, and the first unmet — and a daily audit lists each merge of the last 30 days with its verdict as of the merge. It decides nothing: no merge path reads the verdict (spec 125 FR-019), and the verdict never appears among a commit's checks or statuses (spec 125 FR-017). Spec 125 left "the merge jobs and the session fix-PR rule reading this verdict" and "requiring the verdict before any merge" to the owner once its watching period ended.

Today the conditions for a merge live in three places: the board loop's merge readiness (code), the lifecycle review gate's final-PR merge preconditions (code), and the rule for a session's own fix PR (prose in CLAUDE.md). `main` has no ruleset and no branch protection, so nothing stops a merge that none of those three would allow.

This feature is the next two steps of that design: every merger reads the one verdict, and the verdict is carried to GitHub as a check on the exact head that a ruleset can later require.

### Owner decisions (2026-12-04, recorded on #1509)

- The check is posted from the start by a separate posting App whose only permission is Commit statuses: write and whose key is held only by the posting job; there is no earlier phase in which the existing App or the workflow's `github.token` posts it, and so no later swap (Clarifications, round 2, as corrected). Reason: a ruleset trusts an App, not a token, and the existing App's key and full-permission tokens are present in jobs where agents and candidate code run, so they could post the check themselves.
- The posting job only posts. It never presses merge; the board loop, the final-PR gate, sessions and the owner keep merging as today.
- The owner's own merges pass by break-glass: switch the ruleset off, merge, switch it on, and the audit records it. There is no bypass list, because sessions act under the owner's account and a bypass for the owner would be a bypass for every session.

### Clarifications (2026-12-04, answered on #1509)

- Q: Commit status or check run? → A: A commit status; the posting App needs only `statuses: write`, matching the existing `lifecycle-review-gate` status (FR-008). Owner's answer.
- Q: While the existing App posts, is the status visible to existing "checks green" reads? → A: Post only a passing status, under the final name; nothing is posted for an unmet verdict, and the later swap is a credential change only (FR-012). Settled by precedent (this issue's scope items 2 and 3). *Narrowed in round 2: the poster is the separate posting App from the start, so there is no swap; and a head that was given a passing status gets it overwritten with failure when its verdict later fails.*
- Q: When a session's fix PR has a failing verdict but the standing fix-PR rule is met, which governs? → A: The verdict wins; the session does not merge (FR-007). Owner's answer; it changes CLAUDE.md's fix-PR merge rule from the owner's standing instruction of 2026-11-13.

#### Round 2 (2026-12-04, answered on #1509)

- Q: The existing App has no Commit statuses permission (docs/setup.md); who posts the status while no ruleset requires it? → A: A separate posting App, created now with only Commit statuses: write and confined to the posting job; there is no existing-App or `github.token` phase and so no later swap (FR-014, FR-015, SC-004). Owner's answer, corrected in chat on 2026-12-04 from the earlier choice of `github.token`.
- Q: When a head that already carries the passing status later gets a failing verdict, what happens to the status? → A: The posting job overwrites that status with a failing one under the same name, only on heads where it posted a passing status; a pull request that never passed still never turns red (FR-008, FR-012). Reviewer's recommendation, accepted under the owner's standing rule.
- Q: Does a merger read only the verdict, or does it also require the posting identity's status on the head? → A: The verdict only. Mergers do not read the status, so the posting job's kill switch never blocks a merge (FR-001, FR-002, Edge Cases). Reviewer's recommendation, accepted under the owner's standing rule.
- Q: The audit needs a credential with Administration read to see the ruleset's bypass list and switch-off history; add one, or narrow FR-019/FR-020? → A: Add a read-only credential with Administration read, used only by the audit job, documented in `docs/setup.md`, never reachable by an agent (FR-023). Owner's answer. *Narrowed in round 3: the credential is a dedicated GitHub App.*

#### Round 3 (2026-12-04, answered on #1509)

- Q: How should the audit report a merge made while the ruleset was active but its bypass list was not empty? → A: A fifth FR-019 state, "active (bypass list not empty)", reported as not enforced, so a bypassable merge is never called enforced (FR-019, User Story 4). Reviewer's recommendation, accepted under the owner's standing rule.
- Q: Should FR-023's read-only Administration credential be a dedicated GitHub App or a fine-grained token? → A: A dedicated GitHub App whose only permission is Administration: read, its key held only by the audit job; never a personal access token (FR-023; constitution Principle V). Settled by Principle V within the credential the owner already chose.
- Q: Once the shipped ruleset is applied, how should bot merges deal with a passing fresh verdict whose head does not carry the posted status yet? → A: The claim that the posting job never blocks a merge holds only before the ruleset is applied. Once it is applied, GitHub refuses a merge whose head lacks the status, and that refusal is handed to a maintainer under the existing board-merge contract (spec 115's refused-merge handling). Making the posting job run sooner (on pull request or check events) is left to the plan (Edge Cases, User Story 2 scenario 7). Reviewer's recommendation, accepted under the owner's standing rule.

#### Round 4 (2026-12-04, answered on #1509)

- Q: How does a session get the verdict for its fix PR's exact head before merging: compute it fresh, or read the stored hourly ledger record? → A: Compute it fresh, by running the shared merge-evidence code on a freshly fetched snapshot of the exact head through a command-line entry point the plan provides. Every merger, sessions included, follows the one "fresh verdict at merge time" rule; a stored ledger record never authorizes a merge, and the conditions keep one home (FR-007, User Story 1 scenario 5, Assumptions). Reviewer's recommendation, accepted under the owner's standing rule.
- Q: Is the lifecycle gate's kill switch (`WING_COMMANDER_LIFECYCLE_REVIEW_GATE_PAUSED`) a switch the merger keeps, like FR-001's board-loop switches, or a condition FR-004 moves into the verdict? → A: A switch the merger keeps. FR-002 names it beside `WING_COMMANDER_LIFECYCLE_AUTO_MERGE`, and FR-022's "solely from the verdict" covers the merge conditions, not the merger's own switches; pausing the gate never turns a final PR's status red, and the verdict stays about the head's evidence (FR-002, FR-022). Reviewer's recommendation, accepted under the owner's standing rule.

### Prior evidence

A probe of a ruleset against the owner's token on a scratch repository (2026-11-12, `experiments/merge_gate_enforcement_test.py` on branch `claude/project-thread-m3eoz9`) showed GitHub refuses the owner's merge, a direct push, a hand-posted status and a check from a workflow the pull request added, and that a token with administration permission can switch the ruleset off.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Every merger decides by the same verdict (Priority: P1)

The board loop's merge step, the lifecycle review gate's final-PR merge and a session about to merge its own fix PR each ask one question before merging: does the merge-evidence verdict, computed fresh, for this pull request's exact current head pass? They no longer each evaluate their own list of conditions. When the verdict passes they merge as they do today; when it does not, they stop and report the verdict's first unmet condition.

**Why this priority**: The conditions for a merge having one home is the point of the feature (CLAUDE.md, "Shared logic has exactly one home"). Until the mergers read the verdict, a check carrying it would describe a rule nobody follows.

**Independent Test**: With a board loop fix PR whose verdict passes at its head, confirm the board loop merges it; push a commit so the head changes and confirm the board loop does not merge until a verdict for the new head passes. Repeat for a final PR with the lifecycle merge switch on in a test setting. Confirm, by a gate, that the board loop's and the lifecycle gate's merge code contain no condition evaluation of their own beyond reading the verdict.

**Acceptance Scenarios**:

1. **Given** a board loop fix PR whose verdict for its current head passes, **When** the board loop's merge step runs with its merge switch on, **Then** it merges, and its merge record names the verdict it read and the head it was computed for.
2. **Given** a board loop fix PR whose verdict for its current head fails, **When** the merge step runs, **Then** it does not merge and reports the verdict's first unmet condition.
3. **Given** a final PR whose verdict passes at its current head, **When** the lifecycle review gate's merge job runs with its switch on, **Then** it merges; **Given** the verdict fails, **Then** it does not merge and reports the first unmet condition.
4. **Given** a pull request whose only verdict names an earlier head, **When** any merger decides, **Then** it treats the verdict as missing and does not merge.
5. **Given** a session about to merge its own fix PR, **When** it follows the fix-PR merge rule, **Then** the rule tells it to compute the verdict fresh for the exact head (never to read a stored ledger record) and how to act on the result (FR-007); **Given** that verdict fails while a separate session has validated the fix, **Then** the session does not merge.
6. **Given** each kind (`bump`, `board-fix`, `final`, `spec`, `maintainer`), **When** its verdict is computed, **Then** it requires the evidence spec 125 defines for that kind plus any merger condition FR-004 moves into it, and nothing else.

---

### User Story 2 - The verdict appears on the head commit as a check that cannot be forged from inside the pull request (Priority: P1)

When, and only when, the verdict for a pull request's exact head passes, one commit status appears on that head commit, posted by a job that runs from `main`'s own workflow definition and never checks out or runs the pull request's code. Anything short of a passing verdict for that exact head — no verdict, a stale verdict, a changed head, an unreadable or incomplete record — leaves no passing status. When a head that was given the passing status later gets a failing verdict, the posting job overwrites that status with a failing one under the same name; a pull request that never passed never gets a status at all.

**Why this priority**: A status or check on the head is the only form a GitHub ruleset can require. Without it, the merge conditions can be read but never enforced.

**Independent Test**: For a pull request whose verdict passes at its head, confirm the status appears on that head. Push a new commit and confirm the new head carries no passing status until its own verdict passes. For a pull request whose verdict fails, whose verdict is incomplete, or whose record cannot be read, confirm no passing status appears. Open a pull request that adds a workflow posting a status under the same name and confirm the status it posts is not from the posting identity.

**Acceptance Scenarios**:

1. **Given** a verdict that passes for head commit H, **When** the posting job runs, **Then** exactly one passing status with the feature's status name is posted on H by the posting identity.
2. **Given** a verdict that fails, or is marked incomplete, for head H on which the posting job never posted a passing status, **When** the posting job runs, **Then** no status of the feature's name — passing, failing or pending — is posted on H (FR-012).
3. **Given** head H carries the passing status the posting job posted, **When** a later verdict for H fails or is marked incomplete and the posting job runs, **Then** it overwrites that status on H with a failing status under the same name, and posts nothing else (FR-008).
4. **Given** the verdict was computed for H and the pull request's head is now H′, **When** the posting job runs, **Then** it posts no passing status on H′ until a verdict for H′ passes, and nothing on H (FR-010).
5. **Given** the verdict record cannot be read (missing, malformed, from an unconfirmed run), **When** the posting job runs, **Then** it posts no passing status and says why in its run log.
6. **Given** a pull request that changes the posting job's workflow file, **When** the posting job runs for that pull request, **Then** it runs the definition on `main`, not the one in the pull request.
7. **Given** the posting job's kill switch is set, **When** it starts, **Then** it posts nothing and says why; mergers, which read only the verdict, merge as they would otherwise while no ruleset is applied. Once the ruleset is applied, GitHub refuses a merge whose head lacks the passing status, and the merger hands that refusal to a maintainer (Edge Cases).

---

### User Story 3 - The owner can turn enforcement on by applying a shipped ruleset (Priority: P2)

The feature ships a ruleset definition for `main` — changes need a pull request, the posting identity's status is required, and the bypass list is empty — and written steps to create and confine the separate posting App, to apply the ruleset, and to merge by break-glass. It does not apply the ruleset or create the App. The posting job uses that App from the start (Clarifications, round 2, as corrected), so once the owner has created it, applying the ruleset is only a repository setting.

**Why this priority**: Enforcement is the owner's to switch on (it is a setting and a security boundary). The feature makes it a setting change rather than a project.

**Independent Test**: Read the shipped definition and confirm it targets `main`, requires a pull request, requires the feature's status from the posting identity, and lists no bypass actors. Follow the written steps on a scratch repository (or confirm they match the 2026-11-12 probe) and confirm a merge without the passing status is refused. Confirm the written App steps name the single permission the separate App needs and how its credential is confined to the posting job.

**Acceptance Scenarios**:

1. **Given** the repository as shipped, **When** its rulesets are listed, **Then** this feature has applied none.
2. **Given** the shipped ruleset definition, **When** it is read, **Then** it targets only `main`, requires changes through a pull request, requires the feature's status from the posting identity, and has an empty bypass list.
3. **Given** the written App steps, **When** they are read, **Then** they say how to create the separate posting App with only Commit statuses: write, name its credential, and say how it is confined to the posting job (FR-014, FR-015).
4. **Given** the written steps, **When** the owner follows the break-glass procedure, **Then** they switch the ruleset off, merge, and switch it on, and the audit records that merge as a break-glass merge (FR-019).

---

### User Story 4 - The daily audit shows whether each merge was enforced (Priority: P2)

The daily audit's entry for each merge into `main` also says whether the merged head carried the passing status from the posting identity at merge time, and, once a ruleset exists, whether the ruleset was active with an empty bypass list when the merge happened.

**Why this priority**: A check that nothing reads back can drift unnoticed. The audit is where a merge that skipped the check (break-glass, a ruleset switched off and left off) becomes visible.

**Independent Test**: In a window with one merge whose head carried the passing status and one whose head did not, run the audit and confirm each entry reports the status correctly. With no ruleset present, confirm entries say "no ruleset" rather than "active" or "inactive".

**Acceptance Scenarios**:

1. **Given** a merge whose head carried the passing status from the posting identity before the merge time, **When** the audit runs, **Then** the entry reports the status as present.
2. **Given** a merge whose head carried no passing status, or one from another identity, **When** the audit runs, **Then** the entry reports it as absent and names what was found.
3. **Given** no ruleset exists on `main`, **When** the audit runs, **Then** each entry reports "no ruleset".
4. **Given** a ruleset exists, **When** the audit runs, **Then** each entry reports whether it was active with an empty bypass list at the merge, a merge while it was inactive is marked as break-glass, and a merge while it was active with a non-empty bypass list is reported as "active (bypass list not empty)" and not as enforced.
5. **Given** the ruleset state at a merge cannot be read, **When** the audit runs, **Then** the entry says "not read" and does not report the merge as enforced.

---

### Edge Cases

- **Head changes between verdict and merge**: every merger re-reads the head immediately before merging and requires the verdict to name that head; a mismatch is "verdict missing". Mergers do not read the status (Clarifications, round 2), so while no ruleset is applied the posting job's kill switch or an outage of it never blocks a merge.
- **Ruleset applied, fresh verdict passes, status not yet posted**: once the owner applies the ruleset, GitHub refuses a merge whose head does not yet carry the passing status, even when the merger's fresh verdict passes. The merger does not post the status itself and does not retry around the refusal; it hands the refusal to a maintainer under its existing merge contract: the board loop under spec 115's board-merge contract (`specs/115-board-loop-self-merge/contracts/board-merge.md`, "Refused"), and the lifecycle review gate under spec 062's (`specs/062-lifecycle-review-gate/contracts/readiness-and-merge.md`, "On failure"). How soon the posting job runs after a head changes (for example on pull request or check events) is left to the plan (Clarifications, round 3).
- **Posting App not yet created**: until the owner creates the separate posting App and provides its credential, the posting job has no credential, fails visibly and posts nothing (see "Posting identity credential missing or refused"); mergers read only the verdict, so while no ruleset is applied merging is unaffected, and the audit reports the status as absent.
- **Passing status, then a failing verdict on the same head**: the posting job overwrites its passing status with a failing one under the same name (FR-008); it never posts a failing status on a head it did not first mark passing.
- **Verdict computed hourly**: the hourly stored verdict never authorizes a merge; a merger computes a fresh verdict for the current head at merge time from a freshly fetched snapshot (Assumptions, "Fresh verdict at merge time"; Principle X), and never merges on a verdict for an older head.
- **Spec PRs with no checks**: under spec 125 a spec PR reads unmet ("no checks on the head"). Spec PRs are merged by the owner, so in the watching phase nothing changes; once a ruleset is applied, a spec PR merges by break-glass until it carries the checks its kind needs.
- **Final PR's own gate status**: the lifecycle rule leaves the review gate's own `lifecycle-review-gate` status out of "checks green"; the posting job's status MUST likewise not count itself among the checks its verdict reads, or the verdict could depend on its own output.
- **Fork pull requests**: the posting job never checks out or runs the pull request's code, so a fork's head gets a verdict and, when it passes, a status, like any other.
- **Same status name from another poster**: a status of the same name posted by any identity other than the posting identity is ignored by the audit, and the ruleset requires the posting identity; mergers read no status at all.
- **Posting identity credential missing or refused**: the job fails visibly and posts nothing; it never falls back to another token.
- **A merger's verdict read fails (network, permission)**: the merger treats it as "no verdict" and does not merge.

## Requirements *(mandatory)*

### Functional Requirements

**One verdict, read by every merger**

- **FR-001**: The board loop's merge step MUST decide whether to merge a pull request solely from the merge-evidence verdict for its exact current head, and MUST NOT evaluate merge conditions of its own beyond that read. It MUST NOT read or require the merge-evidence status (FR-008); the verdict alone decides. Its existing switches (`WING_COMMANDER_BOARD_AUTO_MERGE` and the kill switches) keep deciding whether it merges at all.
- **FR-002**: The lifecycle review gate's final-PR merge MUST decide solely from the verdict for the final PR's exact current head, without reading the merge-evidence status. Its existing switches (`WING_COMMANDER_LIFECYCLE_AUTO_MERGE` and the kill switch `WING_COMMANDER_LIFECYCLE_REVIEW_GATE_PAUSED`) stay in the merger, unchanged, and keep deciding whether it merges at all; neither moves into the verdict, so pausing the gate never turns a final PR's status red and the verdict stays about the head's evidence.
- **FR-003**: The verdict each merger reads MUST be one computed by the merge-evidence code for that exact head commit. A verdict for any other commit, an incomplete verdict, or a verdict that cannot be read MUST be treated as not passing.
- **FR-004**: Each kind MUST keep the evidence spec 125 defines for it (`bump`, `board-fix`, `final`, `spec`, `maintainer`); this feature changes who reads the conditions, not what they are. Where a merger's existing conditions include something the verdict does not (for example a condition checked only at merge time), the condition MUST move into the verdict for that kind before the merger stops checking it, so no condition is dropped.
- **FR-005**: The merge condition logic MUST exist only in the merge-evidence code after this feature; a gate MUST fail if the board loop's or the lifecycle gate's merge code evaluates a condition the verdict already evaluates (CLAUDE.md, "Shared logic has exactly one home").
- **FR-006**: Each merger's record of a merge (or a refusal) MUST name the verdict it read, the head that verdict was computed for, and, on refusal, the first unmet condition.
- **FR-007**: The rule for a session's own fix PR MUST direct the session to compute the verdict fresh for the exact head before merging, by running the shared merge-evidence code on a freshly fetched snapshot of that head through a command-line entry point the plan provides; a stored ledger record (such as the hourly verdict) MUST NOT authorize a session's merge. When the verdict fails, the session MUST NOT merge, even when the owner's standing fix-PR instruction (2026-11-13, separate-session validation) would otherwise allow the merge: the verdict wins. A session's fix PR therefore also needs every condition its kind's verdict requires, including the shared reviewer's clean round on its exact head. Changing that rule changes the rules agents run under, so the wording is the owner's to approve in the feature's PR.

**The verdict as a status on the head**

- **FR-008**: A job running from `main`'s workflow definition MUST post one passing status with a fixed name (chosen by the plan) on a pull request's head commit when, and only when, the verdict for that exact head passes. When a later verdict for a head on which it posted that passing status fails or is incomplete, the job MUST overwrite the status on that head with a failing status under the same name; it MUST NOT post a failing or pending status on any head it never marked passing. The status MUST be posted as a commit status (not a check run), so the posting identity needs only `statuses: write`, the ruleset pins a commit status, and the form matches the `lifecycle-review-gate` status the repository already posts.
- **FR-009**: The posting job MUST NOT check out, build or run any code from the pull request, MUST NOT run an agent, and MUST run only from the default branch's definition; dispatched on any other ref, it MUST refuse before reading anything.
- **FR-010**: The posting job MUST fail closed: no verdict, a verdict for another commit, an incomplete verdict, a changed head, or an unreadable record MUST result in no passing status. It MUST never post a passing status on any other basis.
- **FR-011**: The posting job MUST NOT merge, approve, label, push or comment; posting the status is its only write.
- **FR-012**: Before any ruleset, the status is posted under its final name, and a failing status appears only as the overwrite FR-008 describes: nothing changes for a pull request whose verdict was never met (spec and maintainer PRs do not turn red while the verdict is only being watched), and applying the ruleset later never changes the status name. The status MUST NOT be counted by the verdict's own "checks green" condition in any case.
- **FR-013**: The posting job MUST carry a repository-level kill switch in the `WING_COMMANDER_*_PAUSED` family; while it is set, the job posts nothing.

**Posting identity**

- **FR-014**: The posting job MUST post only as a separate posting App whose sole repository permission is Commit statuses: write. It MUST NOT post with the workflow's `github.token` or with the pipeline's existing App, at any phase; there is no interim poster and no later swap of the posting identity.
- **FR-015**: The credential of the separate posting App MUST be available only to the posting job (for example through a protected environment), and to no job that runs an agent or candidate code. The written steps (FR-017) MUST say how to confine it.

**Ruleset, shipped but not applied**

- **FR-016**: The feature MUST ship a ruleset definition for `main` that requires changes through a pull request, requires the feature's status from the posting identity, and has an empty bypass list. The feature MUST NOT apply it.
- **FR-017**: The feature MUST ship written steps for: creating the separate posting App with only Commit statuses: write and confining its credential to the posting job, applying the ruleset, the break-glass merge (switch off, merge, switch on), and removing the ruleset.

**Audit of enforcement**

- **FR-018**: The daily audit MUST report, for each merge into `main` in its window, whether, at the merge, the newest status of the feature's name from the posting identity on the merged pull request's last head was passing; a passing status the posting job overwrote with failure before the merge (FR-008) counts as absent.
- **FR-019**: The daily audit MUST report, for each merge, whether a ruleset on `main` was active with an empty bypass list at the merge: "no ruleset", "active", "active (bypass list not empty)", "inactive (break-glass)", or "not read". Only "active" (active with an empty bypass list) counts as enforced; a merge in any other state, including "active (bypass list not empty)" and "not read", MUST NOT be reported as enforced.
- **FR-020**: When a ruleset exists, the audit MUST list every time it was switched off or its bypass list became non-empty inside the window, as its own entry.
- **FR-023**: To read the ruleset's bypass list and switch-off history (FR-019, FR-020), the audit job MUST use a dedicated GitHub App whose only repository permission is Administration: read (constitution Principle V: a dedicated GitHub App, never a personal access token or fine-grained token). Its key MUST be held only by the audit job, MUST never be available to a job that runs an agent or candidate code, and MUST be documented in `docs/setup.md`. When it is absent or refused, the audit reports the ruleset state as "not read" (FR-019) rather than failing silently.

**Documentation**

- **FR-021**: `docs/reference.md` MUST be updated: the "Merge classes" table and the paragraph about what the merge evidence audit records, the posting job with its kill switch and schedule, and "Known limits" (what enforcement still does not cover while no ruleset is applied).
- **FR-022**: Spec 125's live contract, `specs/125-merge-evidence-audit/contracts/merge-evidence-report.md`, MUST be amended where it says no record is a check run or commit status and no merge job reads any record (section 2), and where it lists the workflow's permissions as read-only (section 4), so it states what this feature changes. The live merge contracts whose condition evaluation FR-001, FR-002 and FR-005 move into the verdict, `specs/115-board-loop-self-merge/contracts/board-merge.md` (the `board_merge.py` interface and its condition name tuples) and `specs/062-lifecycle-review-gate/contracts/readiness-and-merge.md` (`lifecycle_merge_preconditions.py` and its ten conditions), MUST be amended the same way, so each says its merge decides solely from the verdict for the exact head. "Solely from the verdict" covers the merge conditions, not the merger's own switches: the lifecycle gate's kill-switch condition (spec 062's readiness condition 5, `WING_COMMANDER_LIFECYCLE_REVIEW_GATE_PAUSED`) stays in the merger as a switch (FR-002), as the board loop's switches do (FR-001).

### Key Entities

- **Verdict**: spec 125's per-head record — pull request, head commit, kind, each condition, first unmet, completeness — now read by every merger.
- **Merge-evidence status**: one status on a head commit, posted by the posting identity, meaning "the verdict for this exact commit passes".
- **Posting identity**: the separate posting App, with only Commit statuses: write, whose credential only the posting job holds.
- **Audit credential**: a dedicated GitHub App with only Administration: read, whose key only the audit job holds, used to read ruleset state.
- **Ruleset definition**: a file describing the `main` ruleset the owner may apply; never applied by the feature.
- **Enforcement entry**: per merge, the audit's record of status presence and ruleset state at the merge.
- **Break-glass merge**: a merge made while the ruleset was switched off, recorded by the audit.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: After the feature ships, 100% of merges by the board loop and the lifecycle review gate name a passing verdict for the exact merged head; zero merges by either happen on a failing, missing or stale verdict.
- **SC-002**: The merge conditions for each kind are evaluated in exactly one place; a gate fails on any second copy.
- **SC-003**: Across a test set covering pass, fail, incomplete, stale-head and unreadable verdicts, a passing status appears only on the pass case — zero passing statuses on any other.
- **SC-004**: 100% of merge-evidence statuses the posting job posts are attributed to the separate posting App; zero are posted with the workflow's `github.token` or the pipeline's existing App, and no step anywhere swaps the posting identity.
- **SC-005**: Every merge into `main` after the feature ships has an audit entry, within one day, that reports both status presence and ruleset state.
- **SC-006**: The feature adds zero agent turns to the shared usage window.
- **SC-007**: The repository has no ruleset applied by this feature on the day it ships.

## Assumptions

- **Builds on spec 125**: the verdict, its kinds, its record store, its hourly verdicts and its daily audit exist and are reused, not rebuilt.
- **Fresh verdict at merge time**: every merger, a session merging its own fix PR included (FR-007), computes the verdict at merge time by calling the shared merge-evidence code on a freshly fetched snapshot of the exact head it merges, as constitution Principle X requires of every bot merge; a stored record never authorizes a merge, and the conditions keep one home (FR-005).
- **Status name**: fixed by the plan.
- **Owners' settings out of scope**: creating the second App, its environment, the audit's read-only Administration App (FR-023) and applying the ruleset are owner settings; this feature ships only their definition and steps.
- **No separate session identity**: sessions keep acting under the owner's account; giving them their own identity is out of scope.
- **Only `main`**: branches other than `main` are not gated.
- **Merging stays where it is**: the posting job never merges; the board loop, the final-PR gate, sessions and the owner keep pressing merge.
- **Spec PRs**: still read unmet while they carry no checks (spec 125 FR-006); once a ruleset is applied they merge by break-glass until that changes.
- **Protected environment naming**: how the posting job names the protected environment that confines the separate App's credential (FR-015) is left to the plan.
- **Posting job timing**: when the posting job runs (schedule, pull request or check events), so that a head's status follows its passing verdict soon enough once a ruleset is applied, is left to the plan.
- **Session verdict entry point**: the command-line entry point a session runs to compute a fresh verdict for its fix PR's exact head (FR-007) is named and shaped by the plan.

# Feature Specification: Lifecycle review gate on the shared reviewer's memory

**Feature Branch**: `spec/151-gate-shared-reviewer-memory`

**Created**: 2026-12-25

**Status**: Draft

**Input**: Lifecycle issue #1652, "Lifecycle review gate: remember findings between rounds by moving onto the shared reviewer". The gate forgets between rounds: it identifies a finding by a fingerprint of its title and file, so a reworded finding counts as new, and it cannot record that a finding was looked at and refuted. Spec 127 built that memory for the shared reviewer and reserved the gate's move onto it for "its own later proposal"; this is that proposal. Carries #1110 (the convergence goal folded into spec 127) and the Roadmap's Stage C blocker "the review gate doesn't converge" (#890), which holds back `WING_COMMANDER_LIFECYCLE_AUTO_MERGE`.

## Context and evidence

- The lifecycle review gate ran 121 rounds on 23 lifecycles from 2026-11-20 to 2026-12-20. None ended clean. The 30 final PRs from #1087 to #1629 never had a clean round, so every one was merged by hand.
- On #1557 the same defect came back in rounds 2, 3 and 4 under three titles and three fingerprints (`a58cc19252b2`, `5aad04af68e8`, `d0d2b8a075ed`); the gate read it as new each time.
- The gate's convergence evaluation accepts dismissed findings but the gate never supplies any: it passes only resolved and pending findings.
- The shared reviewer (spec 127) already keeps the memory on fix PRs and the board loop's fix PRs: identity across rewording, recorded dismissals, an open set carried from round to round. Its final-PR kind is defined but not runnable (spec 127 FR-001, FR-009).

## Clarifications

### Session 2026-12-25

- Q1: Which requirements does the final PR's purpose question cover? → A: Every functional requirement in the lifecycle's spec.md. A requirement is deferred, not unmet, only when an unchecked `[maintainer]` task names its id and the checking job agrees it cannot be met before the merge; the tag alone never excuses buildable code, a requirement no task names is still asked about, and the round record lists every deferral (FR-004).
- Q2: What stands in for "check fails without the fix" on a final PR? → A: No third answer. `clean` needs the purpose answer upheld and no open finding; the round's own code run stays, a missing result makes the round `incomplete`, and the record states the gate suite's result on the reviewed head. Auto-merge stays off until the owner turns it on (FR-005, FR-012).
- Q3: Round budget and interim gate operation? → A: The budget stays at 5 rounds per final PR with two agent jobs per round; today's gate keeps running until the move merges and its findings are still fixed (FR-011).

## User Scenarios & Testing *(mandatory)*

### User Story 1 - A reworded or refuted finding is not raised as new on a final PR (Priority: P1)

The owner watches a lifecycle's final PR go through review rounds. A defect the reviewer found in round 1 and the pipeline fixed, or a candidate the checking job refuted, comes back in a later round under a different title or file. The round record shows it under its original identity and status, not as a new finding, and it does not hold the round back.

**Why this priority**: This is the defect the issue names. Without it no final PR reaches a clean round and auto-merge stays blocked.

**Independent Test**: Run two rounds on a seeded final PR. In round 1 the checking job dismisses one candidate with a reason. In round 2 the finding job re-raises the same defect under another title, citing round 1's id. Confirm round 2's record carries the original identity with status `dismissed` and counts nothing new for it. Repeat with the cited id omitted but the location overlapping, and confirm the new finding carries a "possible repeat of <id>" flag.

**Acceptance Scenarios**:

1. **Given** a final PR whose round 1 record holds finding F as `dismissed` with a reason, **When** round 2 re-raises F under a new title citing F's id without showing the dismissal was wrong, **Then** F stays `dismissed` and does not count toward round 2's verdict.
2. **Given** F was `upheld` in round 1 and its defect is fixed on the new head, **When** round 2 runs, **Then** F is recorded `resolved` under its original identity, not dropped silently and not re-raised as new.
3. **Given** the same defect as #1557 (three titles over three rounds), **When** it is replayed through the moved gate, **Then** it carries one identity in all three round records.
4. **Given** a dismissal-shaped comment on the final PR from anyone, the requester or owner included, **When** the next round assembles its earlier findings, **Then** the open set is unchanged (spec 127 FR-018 holds for final PRs).

---

### User Story 2 - A final PR can reach a clean round (Priority: P1)

A final PR whose remaining findings are all resolved or dismissed, and whose purpose question is answered as met, gets a `clean` verdict. That verdict is what the Stage C blocker on the Roadmap waits for.

**Why this priority**: A memory that never yields a clean verdict does not unblock anything.

**Independent Test**: Seed a final PR whose spec requirements are met and which has no defect. Run one round and confirm the record's verdict is `clean`, with the purpose answer recorded as upheld.

**Acceptance Scenarios**:

1. **Given** a final PR that meets the requirements its purpose question covers and has no upheld or reopened finding, **When** a round runs, **Then** the verdict is `clean`.
2. **Given** a final PR with one requirement in scope of the purpose question not met, **When** a round runs, **Then** the verdict is `findings`, naming that requirement.
3. **Given** a round in which the purpose question cannot be answered (spec text unreadable, no `tasks.md`), **When** the round ends, **Then** the verdict is `undetermined`, never `clean`.
4. **Given** a final PR whose only unmet requirement is named by an unchecked `[maintainer]` task and the checking job agrees it cannot be met before the merge, **When** a round runs, **Then** that requirement is recorded as deferred, the round record lists the deferral, and the verdict can be `clean`.
5. **Given** a final PR with a requirement that carries a `[maintainer]` task but that the branch could have built, or a requirement no task names and the change does not meet, **When** a round runs, **Then** the verdict is `findings`, naming that requirement.
6. **Given** a round whose own code run returns no result, **When** the round ends, **Then** the verdict is `incomplete`; when the code run does return, the record states the gate suite's result on the head reviewed.

---

### User Story 3 - The gate's own identity and convergence code is gone (Priority: P2)

A maintainer reading the repository finds one home for review memory. The gate's fingerprint-of-title-and-file identity and its separate convergence count are removed; the gate consumes the shared reviewer's records instead.

**Why this priority**: Two memories side by side diverge on the first fix to either (the repository's "shared logic has exactly one home" rule).

**Independent Test**: After the move, search the gate workflow and its helpers for the old finding-identity formula and convergence evaluation; none remains in use, and a gate fails if a copy reappears.

**Acceptance Scenarios**:

1. **Given** the move has landed, **When** the gate suite runs, **Then** a gate fails if the lifecycle review gate computes finding identity or convergence by any path other than the shared reviewer's records.
2. **Given** a final PR with round records written by the old gate before the move, **When** the first moved round runs, **Then** the old records are not read as shared-reviewer memory, and the round says in its record that it starts a fresh memory.

---

### User Story 4 - The not-converging stop and round budget still protect spend (Priority: P2)

The owner keeps the guard that stops a final PR from consuming rounds without progress. The stop counts only findings the memory says are new or reopened, so a reworded repeat no longer looks like lack of progress — but a final PR that keeps producing genuinely new findings still stops.

**Why this priority**: Spend is the owner's; the move must not remove the existing brake.

**Independent Test**: Replay a lifecycle whose rounds raised only reworded repeats; confirm the stop does not fire on repeats. Seed one whose rounds each raise a genuinely new upheld finding; confirm the stop fires at the same threshold as today.

**Acceptance Scenarios**:

1. **Given** rounds whose only findings are repeats the memory matched, **When** the not-converging check runs, **Then** it does not count them as new.
2. **Given** the round budget is spent, **When** another round would start, **Then** a hand-off record is written instead (spec 127's budget hand-off) and no agent runs.

---

### Edge Cases

- **The purpose source changes after the final PR opens** (spec amended on the feature branch): the round uses the spec as it stood at the final PR's base, and says in its record which version it used.
- **A finding cites only the lifecycle's own spec.md, plan.md, tasks.md or research.md**: it is not a defect, and is recorded `dismissed` with that reason; contracts under `specs/*/contracts/` stay reviewable.
- **An in-scope finding is folded into `tasks.md`**: it stays in the open set until its task is checked off on a later head; it leaves the open set when a round records it `resolved`, never on the fold alone (follows spec 116 FR-003's "pending, open, not folded again").
- **An out-of-scope finding** is routed as today (filed as its own item) and recorded in the round with that routing; it does not count toward the final PR's verdict.
- **Either agent job fails or returns malformed output**: the round's verdict is `incomplete`, it writes no dismissal, and it does not advance the not-converging count.
- **The shared reviewer is disabled by its kill switch**: the gate does not fall back to the removed identity code; the final PR waits, and the run summary says why.
- **A head moves mid-round**: the round is recorded against the head it reviewed; the next round reviews the new head.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: A lifecycle final PR MUST be reviewed by the shared reviewer's `final` kind, which this feature makes runnable. The refusal spec 127 placed on non-fix kinds MUST be lifted for `final` only; spec and plan PRs stay refused.
- **FR-002**: Each final-PR round MUST carry forward every finding from the PR's earlier confirmed shared-reviewer round records, with identity, status and reasons, exactly as spec 127 FR-015 to FR-018 define for fix PRs, including identity across rewording and the "possible repeat of <id>" flag.
- **FR-003**: The statement of purpose for a final PR MUST be its lifecycle's spec, read from a version that predates the change under review. The PR description MUST be presented only as the author's claim.
- **FR-004**: The final PR's purpose question MUST ask which requirements the change does not meet, over every functional requirement in the lifecycle's spec.md. A requirement counts as deferred, not unmet, only when an unchecked `[maintainer]` task in the lifecycle's `tasks.md` names its id and the checking job agrees that it cannot be met before the merge (for example, a proof that needs the change on main). The `[maintainer]` tag alone MUST NOT excuse code the branch could have built, and a requirement no task names MUST still be asked about. The round record MUST list every deferral.
- **FR-005**: A final PR's round MUST have no third answer in place of a fix PR's "check fails without the fix". The verdict is `clean` when the purpose answer is upheld (FR-004) and no finding is open; a final PR's rounds therefore can reach `clean` rather than reading `undetermined` by construction. The round's own code run stays: a missing result from it MUST make the round `incomplete`, and the round record MUST state the gate suite's result on the head it reviewed. The spec 133 post-agent gate verdict is not used as the stand-in (it is bound to the implement cycle's head, and finalize pushes another commit after it), nor is a per-requirement check named in `tasks.md` (a new feature's test fails on the base because the feature's files are absent, which the reviewer already refuses to count).
- **FR-006**: Only the checking job MAY dismiss a finding on a final PR, as on fix PRs. A maintainer dismissal is out of scope while spec 119's drop action is parked (#1066); the record format MUST stay able to carry one later without a format change.
- **FR-007**: An in-scope finding folded into `tasks.md` MUST stay in the open set until a later round records it `resolved`; the fold alone MUST NOT remove it. A pending fold MUST NOT be folded again.
- **FR-008**: The gate's not-converging stop MUST count only findings the memory records as new or reopened in a round; matched repeats, dismissals and resolved findings MUST NOT count. Its threshold is unchanged.
- **FR-009**: The gate's own finding-identity and convergence code MUST be removed, not kept beside the shared reviewer's. A gate MUST fail if the lifecycle review gate computes finding identity or convergence by another path.
- **FR-010**: Round records written by the gate before the move MUST NOT be read as shared-reviewer memory. The first moved round on a PR MUST say in its record that it starts a fresh memory.
- **FR-011**: The round budget MUST stay at 5 rounds per final PR, each round now running two agent jobs (finding and checking). The current lifecycle review gate MUST keep running until the move merges, and its findings are still fixed even though none of its rounds has ended clean.
- **FR-012**: The gate's folding of in-scope findings, its filing of out-of-scope findings and its `WING_COMMANDER_LIFECYCLE_AUTO_MERGE` behaviour MUST keep their current contracts, now fed by the shared reviewer's verdict and open set. This feature does not turn auto-merge on.
- **FR-013**: `docs/reference.md` MUST be updated for any loop, default, limit or switch this move changes (the gate's round budget, the shared reviewer's runnable kinds, the not-converging count).

### Key Entities

- **Final-PR review request**: the final PR number, the `final` kind, the lifecycle issue and spec directory as the purpose source, and the version of the spec used.
- **Round record (final kind)**: the shared reviewer's round record, carrying the purpose answer for the final PR's requirements with every deferral (FR-004), the gate suite's result on the reviewed head (FR-005), the finding list with identities and statuses, and the verdict (`clean`, `findings`, `undetermined`, `incomplete`).
- **Open set**: the findings whose status is `upheld` or `reopened` after the last confirmed round, including folded-but-unbuilt ones (FR-007).
- **Not-converging count**: the per-round count of findings the memory records as new or reopened (FR-008).

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: Replaying #1557's three rounds through the moved gate yields one finding identity for the defect that previously had three fingerprints.
- **SC-002**: In a seeded test, a final PR with no defect and met requirements reaches a `clean` verdict in one round.
- **SC-003**: Within the first 10 lifecycle final PRs reviewed after the move, at least one reaches a clean round (against 0 of 30 before it).
- **SC-004**: In a seeded test, the checking job dismisses at least one candidate on a final PR, and a later round re-raising it under a new title does not count it.
- **SC-005**: After the move, no copy of the gate's old finding-identity or convergence code is in use, and the single-home gate fails when one is reintroduced.

## Assumptions

- Spec 127's memory, record format and checking-job dismissal rules apply to final PRs unchanged except where this spec says otherwise; its FR-009 already reserved room in the record for a feature's purpose question.
- Dismissal authority stays with the checking job (FR-006), following spec 127's fix-PR rule; maintainer dismissal waits for #1066.
- Folded findings stay open until resolved (FR-007), following spec 116 FR-003's treatment of pending folds.
- The not-converging stop keeps its threshold and counts only memory-new findings (FR-008); this narrows what counts without loosening the brake on genuinely new findings.
- Old gate round records are not migrated (FR-010): their fingerprint identity cannot be mapped onto the shared reviewer's identity reliably, and a fresh memory per PR costs at most one round.
- Turning on `WING_COMMANDER_LIFECYCLE_AUTO_MERGE` remains the owner's decision after this lands; this feature only removes the blocker.
- Spec, plan and board-loop review moves remain separate proposals.

[NEEDS CLARIFICATION: Under the series layout, which spec version is the final PR's purpose source, and does the approval-point finding stay in the moved gate?]
[NEEDS CLARIFICATION: Does a final PR's clean verdict require no open finding at all, or no open in-scope (blocking) finding?]
[NEEDS CLARIFICATION: When a final PR's code run returns no result, does a blocking finding or an unmet requirement still give findings (spec 127 FR-014's order), or is the round always incomplete?]
[NEEDS CLARIFICATION: Which not-converging rules apply to final PRs after the move, and where are they computed?]
[NEEDS CLARIFICATION: How should SC-001 and Story 1 scenario 3 be made testable, given identity carries over only on a verified citation?]

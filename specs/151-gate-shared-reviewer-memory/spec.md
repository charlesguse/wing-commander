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
- Q4: Under the series layout, which spec version is the purpose source, and does the approval-point finding stay? → A: Under the series layout, the approved `spec.md` recovered from GitHub's record of the merged draft spec PR as `wc_approval_point.py` verifies it, never `spec-meta.json` alone; under the main layout, the final PR's merge base. No recoverable approved text means no purpose source and never `clean`. The approval-point finding stays as a deterministic, open, in-scope, blocking finding with one stable identity that neither agent job may dismiss or resolve, cleared only by a passing check, and exempt from the spec-documents dismissal edge case (FR-003, FR-014).
- Q5: Does `clean` require no open finding at all, or no open in-scope finding? → A: No in-scope finding open (`upheld` or `reopened`), whether or not its failing case was shown reachable (constitution X's "zero open in-scope findings"); `final` kind only, fix-PR verdicts unchanged (FR-005).
- Q6: When the code run returns no result, does a blocking finding or unmet requirement still give `findings`? → A: Yes, spec 127 FR-014's order holds: open in-scope finding or unmet requirement gives `findings`, and only then does a missing code run give `incomplete`. The present `compute_verdict` order for a purpose answer is corrected, with a test that fails on the present order (FR-005, FR-015).
- Q7: Which not-converging rules apply to final PRs, and where are they computed? → A: All five rules and their thresholds, from round 3, computed in `wc_convergence` (their one home) from the shared reviewer's records. The count is in-scope findings newly upheld or reopened in the round; a recurrence is an in-scope finding reopened from `resolved`, or still open after its folded task was checked off; one reopened from `dismissed` counts as new, not a recurrence. FR-009 removes the gate's title-and-file identity and its own round records, not `wc_convergence` (FR-008, FR-009).
- Q8: How are SC-001 and Story 1 scenario 3 made testable? → A: A seeded replay of #1557's three findings where the later two cite the first's id gives one identity in all three records; an uncited variant seeded with a line range overlapping the first gets a new identity and a "possible repeat of <id>" flag (the recorded findings sit on different single lines, 1252, 1266 and 1255 of `auto-release.yml`, so the variant needs a seeded range) (SC-001).
- Q9: With the gate's own round records removed, where do the not-converging stop's re-arm fingerprint (#994) and growth's stored diff size come from? → A: A `final` round record also carries the diff size and the diff fingerprint of the head it reviewed, measured by `wc_convergence`'s own functions and left out when git cannot measure them. The re-arm and growth rules read them from the confirmed shared records and behave as today; a missing fingerprint falls back to "the head moved". `read_round_records` still never returns a shared record (FR-008).
- Q10: How does the shared reviewer handle a final-kind dispatch that carries a non-empty `dismissals` input? → A: It is refused in `prepare`, with a run-summary line, no agent run and no record. On a fix PR spec 127 also lets the requester dismiss; on a final PR only the checking job may (FR-006).
- Q11: Is the approval-point finding folded into `tasks.md` once or re-folded each round? → A: Once, and not again while its task is unchecked. If the task is checked off and the check still fails, it is a recurrence (FR-008) and is folded again, so implement always has a task to work. This feature amends the review-finding line of `specs/137-spec-off-main/contracts/approval-point.md`, whose round number in the title exists only to force a new fold every round (FR-007, FR-014).
- Q12: For a final PR in flight when the move merges, do its earlier gate rounds count against the 5-round budget? → A: Yes. Its completed gate rounds from before the move count toward its 5; only their number is read, never their findings, so the fresh memory holds. A PR that has already spent its 5 gets the hand-off and no agent run (FR-010, FR-011).
- Q13: Must a `final` shared-reviewer round, however started, be stopped while `WING_COMMANDER_LIFECYCLE_REVIEW_GATE_PAUSED` is set? → A: Yes. A `final` round, however it was started, is refused in `prepare` while `WING_COMMANDER_LIFECYCLE_REVIEW_GATE_PAUSED` or `WING_COMMANDER_SHARED_REVIEWER_PAUSED` is set, with a run-summary line naming the switch, no agent run and no round record. The gate's switch never stops a fix-PR round. A round refused this way is not a failed round and does not count toward the budget; the gate treats it as paused. `docs/reference.md` says so for both switches (FR-016, FR-013).
- Q14: For a final PR in flight at the move, do the not-converging rules' "from round 3" and round numbers include its pre-move gate rounds? → A: No. The not-converging rules, their "from round 3" and the round numbers count only the PR's confirmed shared rounds, starting at 1. Pre-move rounds are added only to the budget count: rounds used are the completed pre-move gate rounds plus the confirmed shared rounds, and that sum is what the budget check, the hand-off and the gate's re-selection compare with 5; the pre-move count stays readable after the first moved round. For a PR the old gate had stopped as not converging, the diff fingerprint stored with that stop is also read, for the re-arm check (#994) only; old findings are still never read (FR-008, FR-010, FR-011).
- Q15: On a final PR, which findings does the not-converging self-inflicted (attribution) rule read? → A: The same findings as the count: the in-scope findings newly upheld or reopened in the round. A round with none has no share. The recurrence rule and the hand-off's list keep reading the whole in-scope open set (FR-008).
- Q16: After the move, which model and turn limits does a final-PR round use, and what becomes of `WING_COMMANDER_LIFECYCLE_REVIEW_GATE_MODEL`? → A: A `final` round uses the shared reviewer's own find and check model and turn variables, with the same defaults as a fix PR (Sonnet, up to 40 turns for each of the two agents). `WING_COMMANDER_LIFECYCLE_REVIEW_GATE_MODEL` is retired: nothing reads it after the move. `docs/reference.md`, `docs/setup.md` and the model and turn lines of `specs/062-lifecycle-review-gate/contracts/review-and-findings.md` are updated in the same feature (owner's choice, 2026-12-25) (FR-017, FR-013).
- Q17 (raised with the reply): Is an unmet requirement folded into `tasks.md`? → A: Yes. An unmet requirement (FR-005) is folded like an in-scope finding, identified by its requirement id, under the same rules; otherwise a round whose only problem is an unmet requirement folds nothing and the PR waits with no next step (FR-007).
- Q18 (raised with the reply): Does a `final` round the gate evaluates need a constitution amendment? → A: No. It is the gate's own round under constitution X, so no amendment is made (Assumptions).

## User Scenarios & Testing *(mandatory)*

### User Story 1 - A reworded or refuted finding is not raised as new on a final PR (Priority: P1)

The owner watches a lifecycle's final PR go through review rounds. A defect the reviewer found in round 1 and the pipeline fixed, or a candidate the checking job refuted, comes back in a later round under a different title or file. The round record shows it under its original identity and status, not as a new finding, and it does not hold the round back.

**Why this priority**: This is the defect the issue names. Without it no final PR reaches a clean round and auto-merge stays blocked.

**Independent Test**: Run two rounds on a seeded final PR. In round 1 the checking job dismisses one candidate with a reason. In round 2 the finding job re-raises the same defect under another title, citing round 1's id. Confirm round 2's record carries the original identity with status `dismissed` and counts nothing new for it. Repeat with the cited id omitted but the location overlapping, and confirm the new finding carries a "possible repeat of <id>" flag.

**Acceptance Scenarios**:

1. **Given** a final PR whose round 1 record holds finding F as `dismissed` with a reason, **When** round 2 re-raises F under a new title citing F's id without showing the dismissal was wrong, **Then** F stays `dismissed` and does not count toward round 2's verdict.
2. **Given** F was `upheld` in round 1 and its defect is fixed on the new head, **When** round 2 runs, **Then** F is recorded `resolved` under its original identity, not dropped silently and not re-raised as new.
3. **Given** a seeded replay of #1557's three findings (three titles over three rounds) in which the later two cite the first one's id, **When** it is replayed through the moved gate, **Then** it carries one identity in all three round records; **and given** an uncited variant seeded so that its line range overlaps the first finding's, **Then** that variant gets a new identity carrying a "possible repeat of <id>" flag.
4. **Given** a dismissal-shaped comment on the final PR from anyone, the requester or owner included, **When** the next round assembles its earlier findings, **Then** the open set is unchanged (spec 127 FR-018 holds for final PRs).

---

### User Story 2 - A final PR can reach a clean round (Priority: P1)

A final PR whose remaining findings are all resolved or dismissed, and whose purpose question is answered as met, gets a `clean` verdict. That verdict is what the Stage C blocker on the Roadmap waits for.

**Why this priority**: A memory that never yields a clean verdict does not unblock anything.

**Independent Test**: Seed a final PR whose spec requirements are met and which has no defect. Run one round and confirm the record's verdict is `clean`, with the purpose answer recorded as upheld.

**Acceptance Scenarios**:

1. **Given** a final PR that meets the requirements its purpose question covers and has no in-scope finding open (`upheld` or `reopened`), whether or not any such finding's failing case was shown reachable, **When** a round runs, **Then** the verdict is `clean`; one open in-scope finding of either kind makes it `findings`.
2. **Given** a final PR with one requirement in scope of the purpose question not met, **When** a round runs, **Then** the verdict is `findings`, naming that requirement.
3. **Given** a round in which the purpose question cannot be answered (spec text unreadable, no `tasks.md`), **When** the round ends, **Then** the verdict is `undetermined` unless an open in-scope finding (the approval-point finding included, FR-014) makes it `findings` (FR-005), and never `clean`.
4. **Given** a final PR whose only unmet requirement is named by an unchecked `[maintainer]` task and the checking job agrees it cannot be met before the merge, **When** a round runs, **Then** that requirement is recorded as deferred, the round record lists the deferral, and the verdict can be `clean`.
5. **Given** a final PR with a requirement that carries a `[maintainer]` task but that the branch could have built, or a requirement no task names and the change does not meet, **When** a round runs, **Then** the verdict is `findings`, naming that requirement.
6. **Given** a round whose own code run returns no result, **When** the round ends, **Then** the verdict is `findings` if an in-scope finding is open or a requirement is unmet, and otherwise `incomplete` (spec 127 FR-014's order); when the code run does return, the record states the gate suite's result on the head reviewed.
7. **Given** a series-layout final PR whose approved spec text cannot be recovered, or whose approval-point check fails, **When** a round runs, **Then** the approval-point finding is open in the round under its one stable identity and the verdict is never `clean`.

---

### User Story 3 - The gate's own identity and convergence code is gone (Priority: P2)

A maintainer reading the repository finds one home for review memory. The gate's fingerprint-of-title-and-file identity and its own round records are removed; `wc_convergence` stays as the one home of the not-converging rules, and the gate feeds it and its verdict from the shared reviewer's records instead.

**Why this priority**: Two memories side by side diverge on the first fix to either (the repository's "shared logic has exactly one home" rule).

**Independent Test**: After the move, search the gate workflow and its helpers for the old finding-identity formula and convergence evaluation; none remains in use, and a gate fails if a copy reappears.

**Acceptance Scenarios**:

1. **Given** the move has landed, **When** the gate suite runs, **Then** a gate fails if the lifecycle review gate computes finding identity or convergence by any path other than the shared reviewer's records.
2. **Given** a final PR with round records written by the old gate before the move, **When** the first moved round runs, **Then** the old records are not read as shared-reviewer memory, and the round says in its record that it starts a fresh memory; only the number of completed old rounds is read, toward the round budget and never toward the not-converging round numbers (FR-011, FR-008), plus, for a PR the old gate had stopped as not converging, the diff fingerprint stored with that stop, for the re-arm check only (FR-010).

---

### User Story 4 - The not-converging stop and round budget still protect spend (Priority: P2)

The owner keeps the guard that stops a final PR from consuming rounds without progress. The stop counts only findings the memory says are new or reopened, so a reworded repeat no longer looks like lack of progress — but a final PR that keeps producing genuinely new findings still stops.

**Why this priority**: Spend is the owner's; the move must not remove the existing brake.

**Independent Test**: Replay a lifecycle whose rounds raised only reworded repeats; confirm the stop does not fire on repeats. Seed one whose rounds each raise a genuinely new upheld finding; confirm the stop fires at the same threshold as today.

**Acceptance Scenarios**:

1. **Given** rounds whose only findings are repeats the memory matched, **When** the not-converging check runs, **Then** it does not count them as new.
2. **Given** the round budget is spent, counting a final PR's completed gate rounds from before the move (FR-010), **When** another round would start, **Then** a hand-off record is written instead (spec 127's budget hand-off) and no agent runs.
3. **Given** a confirmed shared round record carrying its reviewed head's diff size and diff fingerprint, **When** the not-converging stop's re-arm (#994) and growth rules run on the next round, **Then** they read those values from the shared record and behave as today; when the fingerprint is missing, re-arm treats the head as moved.
4. **Given** an in-scope finding reopened from `resolved`, or still open after its folded task was checked off, **When** the not-converging check runs from round 3, **Then** it counts as a recurrence; a finding reopened from `dismissed` counts as new, not as a recurrence.
5. **Given** a final PR that had 2 completed gate rounds before the move, **When** its first and second moved rounds run, **Then** they are rounds 1 and 2 for the not-converging rules (which do not apply yet), while the budget counts 3 and 4 rounds used of 5.
6. **Given** `WING_COMMANDER_LIFECYCLE_REVIEW_GATE_PAUSED` or `WING_COMMANDER_SHARED_REVIEWER_PAUSED` is set, **When** a `final` round is started by any route, **Then** it is refused in `prepare` with a run-summary line naming the switch, no agent runs, no round record is written and the budget count does not change; a fix-PR round is not stopped by the gate's switch.

---

### Edge Cases

- **The purpose source changes after the final PR opens** (spec amended on the feature branch): the round uses the approved spec (FR-003) — under the series layout the text recovered from the merged draft spec PR, under the main layout the final PR's merge base — never the branch's copy, and says in its record which version it used.
- **A finding cites only the lifecycle's own spec.md, plan.md, tasks.md or research.md**: it is not a defect, and is recorded `dismissed` with that reason; contracts under `specs/*/contracts/` stay reviewable. The approval-point finding (FR-014) is exempt from this dismissal.
- **An in-scope finding is folded into `tasks.md`**: it stays in the open set until its task is checked off on a later head; it leaves the open set when a round records it `resolved`, never on the fold alone (follows spec 116 FR-003's "pending, open, not folded again").
- **An out-of-scope finding** is routed as today (filed as its own item) and recorded in the round with that routing; it does not count toward the final PR's verdict.
- **Either agent job fails or returns malformed output**: the round's verdict is `incomplete`, it writes no dismissal, and it does not advance the not-converging count.
- **The shared reviewer or the gate is disabled by its kill switch** (`WING_COMMANDER_SHARED_REVIEWER_PAUSED` or `WING_COMMANDER_LIFECYCLE_REVIEW_GATE_PAUSED`): a `final` round, however started, is refused in `prepare` with a run-summary line naming the switch, no agent run and no round record (FR-016); the gate does not fall back to the removed identity code; the final PR waits as paused, and the refused round does not count toward the budget. The gate's switch never stops a fix-PR round.
- **A head moves mid-round**: the round is recorded against the head it reviewed; the next round reviews the new head.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: A lifecycle final PR MUST be reviewed by the shared reviewer's `final` kind, which this feature makes runnable. The refusal spec 127 placed on non-fix kinds MUST be lifted for `final` only; spec and plan PRs stay refused.
- **FR-002**: Each final-PR round MUST carry forward every finding from the PR's earlier confirmed shared-reviewer round records, with identity, status and reasons, exactly as spec 127 FR-015 to FR-018 define for fix PRs, including identity across rewording and the "possible repeat of <id>" flag.
- **FR-003**: The statement of purpose for a final PR MUST be its lifecycle's approved spec, read from a version that predates the change under review. Under the series layout it MUST be the approved `spec.md` recovered from GitHub's record of the merged draft spec PR, as `wc_approval_point.py` verifies it, never `spec-meta.json` alone (the branch can edit it). Under the main layout it MUST be the spec at the final PR's merge base. When the approved text cannot be recovered there is no purpose source, and the round MUST NOT be `clean`. The PR description MUST be presented only as the author's claim.
- **FR-004**: The final PR's purpose question MUST ask which requirements the change does not meet, over every functional requirement in the lifecycle's spec.md. A requirement counts as deferred, not unmet, only when an unchecked `[maintainer]` task in the lifecycle's `tasks.md` names its id and the checking job agrees that it cannot be met before the merge (for example, a proof that needs the change on main). The `[maintainer]` tag alone MUST NOT excuse code the branch could have built, and a requirement no task names MUST still be asked about. The round record MUST list every deferral.
- **FR-005**: A final PR's round MUST have no third answer in place of a fix PR's "check fails without the fix". The verdict is `clean` when the purpose answer is upheld (FR-004) and no in-scope finding is open (`upheld` or `reopened`), whether or not its failing case was shown reachable (constitution X's "zero open in-scope findings"); a final PR's rounds therefore can reach `clean` rather than reading `undetermined` by construction. This rule applies to the `final` kind only; fix-PR verdicts do not change. The round's own code run stays, and spec 127 FR-014's order holds: an open in-scope finding or an unmet requirement MUST give `findings`, and only otherwise MUST a missing code-run result make the round `incomplete`. The round record MUST state the gate suite's result on the head it reviewed. The spec 133 post-agent gate verdict is not used as the stand-in (it is bound to the implement cycle's head, and finalize pushes another commit after it), nor is a per-requirement check named in `tasks.md` (a new feature's test fails on the base because the feature's files are absent, which the reviewer already refuses to count).
- **FR-006**: Only the checking job MAY dismiss a finding on a final PR (on a fix PR spec 127 also lets the requester dismiss; on a final PR the requester may not). A `final` dispatch with a non-empty `dismissals` input MUST be refused in `prepare`, with a run-summary line, no agent run and no round record. A maintainer dismissal is out of scope while spec 119's drop action is parked (#1066); the record format MUST stay able to carry one later without a format change.
- **FR-007**: An in-scope finding folded into `tasks.md` MUST stay in the open set until a later round records it `resolved`; the fold alone MUST NOT remove it. A pending fold MUST NOT be folded again. This applies to the approval-point finding's stable identity too (FR-014): it is folded once and not again while its task is unchecked; if its task is checked off and the check still fails, it is a recurrence (FR-008) and is folded again. An unmet requirement (FR-004, FR-005) MUST be folded into `tasks.md` like an in-scope finding, identified by its requirement id, under the same rules (it stays unmet until a later round finds it met, and a pending fold is not folded again), so a round whose only problem is an unmet requirement still leaves implement a task to work.
- **FR-008**: All five of the gate's not-converging rules MUST keep applying to final PRs with their current thresholds, from round 3, where the round numbers and "from round 3" count only the PR's confirmed shared rounds, starting at 1 (rounds from before the move are never part of that history; FR-010), computed in `wc_convergence` (their one home, also used by the board loop and the spec PR review) from the shared reviewer's records. The count is the in-scope findings newly upheld or reopened in the round; matched repeats, dismissals and resolved findings MUST NOT count. A recurrence is an in-scope finding reopened from `resolved`, or one still open after its folded task was checked off; a finding reopened from `dismissed` counts as new and MUST NOT count as a recurrence. The self-inflicted (attribution) rule MUST read the same findings as the count, the in-scope findings newly upheld or reopened in the round; a round with none has no self-inflicted share. The recurrence rule and the hand-off's list MUST keep reading the whole in-scope open set. Each `final` round record MUST also carry the diff size and the diff fingerprint of the head it reviewed, measured by `wc_convergence`'s own functions and left out when git cannot measure them; the not-converging stop's re-arm rule (#994) and the growth rule MUST read them from the confirmed shared records and behave as today, and a missing fingerprint MUST fall back to "the head moved". `read_round_records` MUST still never return a shared record.
- **FR-009**: The gate's own title-and-file finding identity and its own round records MUST be removed, not kept beside the shared reviewer's; `wc_convergence` stays as the one home of the not-converging rules (FR-008). This feature amends, to match, the lifecycle-gate passages of `specs/116-review-convergence-analyze/contracts/convergence-signals.md` (the gate's own round records, its `folded_fingerprints` ledger, and `rearmed_after_stop` reading them) and `specs/127-shared-pr-reviewer/contracts/round-record.md` (FR-006's `final` refusal in Dispatch, FR-008's added record fields), and `specs/062-lifecycle-review-gate/contracts/lifecycle-review-gate-workflow.md` (the gate's own reviewer step, `disposition`'s dedupe against `folded_fingerprints`, and the "Round budget" section's count of the `review_gate` marker's round, FR-001, FR-011). A gate MUST fail if the lifecycle review gate computes finding identity, or feeds convergence, by any path other than the shared reviewer's records.
- **FR-010**: Round records written by the gate before the move MUST NOT be read as shared-reviewer memory. The first moved round on a PR MUST say in its record that it starts a fresh memory. The number of the PR's completed gate rounds from before the move MUST count toward its round budget (FR-011) and only toward it, never toward the not-converging rules' round numbers (FR-008); only their number is read, never their findings, and that number MUST stay readable after the first moved round. One exception keeps #994 holding across the move: for a PR the old gate had stopped as not converging, the diff fingerprint stored with that stop MUST also be read, for the re-arm check only.
- **FR-011**: The round budget MUST stay at 5 rounds per final PR, each round now running two agent jobs (finding and checking). A final PR's completed gate rounds from before the move count toward its 5 (FR-010): rounds used are those pre-move rounds plus its confirmed shared rounds, and that sum is what the budget check, the hand-off and the gate's own re-selection compare with 5; a PR that has already spent its 5 MUST get the budget hand-off and no agent run. The current lifecycle review gate MUST keep running until the move merges, and its findings are still fixed even though none of its rounds has ended clean.
- **FR-012**: The gate's folding of in-scope findings, its filing of out-of-scope findings and its `WING_COMMANDER_LIFECYCLE_AUTO_MERGE` behaviour MUST keep their current contracts, now fed by the shared reviewer's verdict and open set. This feature does not turn auto-merge on.
- **FR-013**: `docs/reference.md` MUST be updated for any loop, default, limit or switch this move changes (the gate's round budget, the shared reviewer's runnable kinds, the not-converging count, what `WING_COMMANDER_LIFECYCLE_REVIEW_GATE_PAUSED` and `WING_COMMANDER_SHARED_REVIEWER_PAUSED` each stop, FR-016, and the final-PR round's model and turn limits with the retirement of `WING_COMMANDER_LIFECYCLE_REVIEW_GATE_MODEL`, FR-017).
- **FR-014**: The approval-point finding MUST stay in the moved gate. Deterministic code MUST add it to the round as an open, in-scope, blocking finding with one stable identity across rounds whenever the approval-point check does not pass (including when the approved text cannot be recovered). Neither agent job MAY dismiss or resolve it; only a passing check clears it. It is exempt from the edge case that dismisses findings citing only the lifecycle's own spec documents. It is folded into `tasks.md` as FR-007 says (once per unchecked task, again on a recurrence), and this feature amends the review-finding line of `specs/137-spec-off-main/contracts/approval-point.md`, whose round number in the title exists only to force a new fold every round, to match.
- **FR-015**: The shared reviewer's verdict computation MUST follow FR-005's order for a purpose answer (an unmet requirement gives `findings` before a missing code run gives `incomplete`), correcting the present order that tests the missing code run first, with a test that fails on the present order.
- **FR-016**: A `final` round, however it was started, MUST be refused in `prepare` while `WING_COMMANDER_LIFECYCLE_REVIEW_GATE_PAUSED` or `WING_COMMANDER_SHARED_REVIEWER_PAUSED` is set, with a run-summary line that names the switch, no agent run and no round record. `WING_COMMANDER_LIFECYCLE_REVIEW_GATE_PAUSED` MUST NOT stop a fix-PR round. A round refused this way is not a failed round, MUST NOT count toward the round budget (FR-011), and the gate treats the PR as paused.
- **FR-017**: A `final` round MUST use the shared reviewer's own find and check model and turn variables, with the same defaults as a fix PR (Sonnet, up to 40 turns for each of the two agent jobs). `WING_COMMANDER_LIFECYCLE_REVIEW_GATE_MODEL` MUST be retired: nothing reads it after the move. `docs/reference.md`, `docs/setup.md` and the model and turn lines of `specs/062-lifecycle-review-gate/contracts/review-and-findings.md` MUST be updated in the same feature.

### Key Entities

- **Final-PR review request**: the final PR number, the `final` kind, the lifecycle issue and spec directory as the purpose source, and the version of the spec used.
- **Round record (final kind)**: the shared reviewer's round record, carrying the purpose answer for the final PR's requirements with every deferral (FR-004), the gate suite's result on the reviewed head (FR-005), the finding list with identities and statuses, and the verdict (`clean`, `findings`, `undetermined`, `incomplete`).
- **Open set**: the findings whose status is `upheld` or `reopened` after the last confirmed round, including folded-but-unbuilt ones (FR-007).
- **Not-converging count**: the per-round count of in-scope findings the memory records as newly upheld or reopened, with recurrences as FR-008 defines them; the self-inflicted rule reads the same newly upheld or reopened findings, evaluated by `wc_convergence` (FR-008).
- **Approval-point finding**: a deterministic, blocking, in-scope finding with one stable identity, present while the approval-point check does not pass (FR-014).

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: A seeded replay of #1557's three findings, where the later two cite the first one's id, yields one finding identity in all three round records for the defect that previously had three fingerprints; an uncited variant seeded with a line range overlapping the first gets a new identity and a "possible repeat of <id>" flag.
- **SC-002**: In a seeded test, a final PR with no defect and met requirements reaches a `clean` verdict in one round.
- **SC-003**: Within the first 10 lifecycle final PRs reviewed after the move, at least one reaches a clean round (against 0 of 30 before it).
- **SC-004**: In a seeded test, the checking job dismisses at least one candidate on a final PR, and a later round re-raising it under a new title does not count it.
- **SC-005**: After the move, no copy of the gate's old finding-identity or convergence code is in use, and the single-home gate fails when one is reintroduced.

## Assumptions

- Spec 127's memory, record format and checking-job dismissal rules apply to final PRs unchanged except where this spec says otherwise; its FR-009 already reserved room in the record for a feature's purpose question. The record format is unchanged except that a `final` round record also carries the reviewed head's diff size and diff fingerprint, each left out when git cannot measure it (FR-008).
- Dismissal authority on a final PR rests with the checking job alone (FR-006); unlike on fix PRs, the requester may not dismiss, and maintainer dismissal waits for #1066.
- Folded findings stay open until resolved (FR-007), following spec 116 FR-003's treatment of pending folds.
- The not-converging stop keeps its threshold and counts only memory-new findings (FR-008); this narrows what counts without loosening the brake on genuinely new findings.
- Old gate round records are not migrated (FR-010): their fingerprint identity cannot be mapped onto the shared reviewer's identity reliably, and a fresh memory per PR costs at most one round.
- Turning on `WING_COMMANDER_LIFECYCLE_AUTO_MERGE` remains the owner's decision after this lands; this feature only removes the blocker.
- Spec, plan and board-loop review moves remain separate proposals.
- A `final` round the gate evaluates is the gate's own round under constitution X, so this feature makes no constitution amendment.
- A final-PR round runs on the shared reviewer's model and turn variables and defaults (FR-017); the gate keeps no model variable of its own.

[NEEDS CLARIFICATION: Does a final-PR round's budget come from a fixed 5 or from WING_COMMANDER_SHARED_REVIEW_ROUND_BUDGET?]
[NEEDS CLARIFICATION: Does FR-015's correction of compute_verdict's order also apply to fix PRs (negative purpose answer before missing code run)?]

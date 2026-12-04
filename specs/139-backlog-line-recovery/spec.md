# Feature Specification: One Rule for Recovering a Backlog Line the Board Loop Did Not Just Work

**Feature Branch**: `spec-draft/139-backlog-line-recovery`

**Created**: 2026-12-03

**Status**: Draft

**Input**: User description: "Board loop: one rule for recovering a backlog line it did not just work (claimed, closed-unmerged, displaced) (#1475). Three open Maintenance backlog lines about how the board loop recovers a backlog line whose work was interrupted or finished outside the loop's own run, each filed as its own proposal (#1348, #1398, #1406); the owner chose on 2026-12-03 to carry them as one spec, since they change the same state machine (spec 121's line states in `board_backlog_lines.py` and the board loop's line handling). From #1348 (`bl-ad6cd9df`): `decide_line_item()` resumes any unchecked `in-progress` line as the loop's own current item without checking that a loop marker names it; a session that claims a line through `board_backlog_edit.py --op claim` gets the same token, so the next tick resumes work the loop never started (run 45552549538 took `bl-8668fd13` while a session's PR #1226 held it, ran its own fixer, failed the gate suite and held the line). Resume a claimed line only when the newest loop marker names it, and tell a session claim apart from a loop claim. From #1398 (`bl-5f5db078`): a line whose awaiting-merge or handed-over PR closed unmerged stays in progress and is never resumed or reclaimed. From #1406 (`bl-d7ea1372`): a held line whose human merge's own run was displaced is never ticked; there is no directed recovery for lines (FR-021). Wanted: one consistent rule for when the board loop may resume, release or tick a backlog line that it did not just work itself. No line should stay stuck in a state nothing will ever move it out of, and none should be resumed or ticked on evidence the loop cannot check. The three backlog lines stay open on #889 until this is built."

## Clarifications

### Session 2026-12-04

- Q: What moves a session-claimed line that its session abandoned? → A: Nothing automatic. The loop reports it in its run summary and Board status lists it; a person releases it with `board_backlog_edit.py --op release` (FR-003).
- Q: In which state does a line end when the loop's PR for it closes unmerged? → A: Released back to a candidate with the closed attempt recorded, and triaged again from current main like an issue (Constitution X, spec 096) (FR-007).
- Q: How is the proof of a merged fix handled when the line is ticked after the fact? → A: One directed recovery proof run (spec 096's bound: one retry, only when no proof could be observed), for held lines and for awaiting-merge (and handed-over) lines, with the outcome recorded on the line (FR-010).
- Q: How does a person release an in-progress line claimed outside the loop, given that `--op release` today refuses anything but a held line? → A: Option 1. Extend `board_backlog_edit.py --op release` to also release an unchecked in-progress line that no qualifying loop marker names, amending spec 121's backlog-lines contract (`specs/121-board-backlog-line-items/contracts/backlog-lines.md`), so every backlog edit stays inside the helper (FR-003, FR-015).
- Q: Does FR-010's one directed recovery proof run also apply to a handed-over line ticked after the fact, or only to awaiting-merge and held lines? → A: Option 1. It applies to handed-over lines too: today's after-the-fact tick and FR-006/FR-013 already treat awaiting merge and handed over as one class (FR-010).
- Q: What does the loop do with an unchecked in-progress line whose newest loop marker is at the held (stalled) step, when its PR is open or merged? → A: Option 1. Treat it like a held line: it is the loop's own hold whose annotation did not land, so it waits without keeping the board, FR-008 ticks it when its recorded PR merges, and FR-006 releases it when its PR closes unmerged; FR-013 carries that expected outcome for in-progress × held (FR-017).
- Q: Does FR-010's one directed recovery proof run also apply to an active-step line ticked after the fact because a person merged the loop's open PR and the merge's run was displaced? → A: Option 1. FR-010's one directed recovery proof run extends to every line ticked after the fact, active-step lines included, matching SC-007; FR-006 already treats a person closing an active-step PR like an awaiting-merge close (FR-010).
- Q: Should an unchecked in-progress line whose newest loop marker is merged or prove (the loop's own merge whose tick failed) count as a qualifying marker the loop ticks after the fact, rather than a let-go step read as claimed outside the loop? → A: Option 1. Merged and prove are qualifying steps: the loop ticks the line on its recorded merged PR (FR-008's checks, FR-010's one recovery proof run), and FR-013's marker axis gains them. This keeps today's resume tick for a failed merge tick and FR-005's rule that a loop claim never reads as claimed outside the loop (FR-001, FR-018).
- Q: Does `board_backlog_edit.py --op release` accept an unchecked in-progress line whose newest loop marker is at the held step (FR-017), as it accepts a held line? → A: Option 1. The release releases it like a held line, and the next run's release_attempt ends its attempt, closing its open PR; FR-017 already treats the line as a held line that is not the loop's current work (FR-015, FR-017).
- Q: How does the loop identify a held line's PR (FR-008, and FR-006 for FR-017 lines) when today's hold markers for review stalls and keyword holds name no PR? → A: Option 1. Every loop hold of a line that leaves a PR open records that PR on its held-step marker. Holds made before this feature without one are reported and left for a person to release. This keeps the single evidence rule (newest loop marker, SC-004) and makes User Story 3 reachable for review-stall holds (FR-008, FR-019).

## User Scenarios & Testing *(mandatory)*

### User Story 1 - A line a session claimed is never taken over by the loop (Priority: P1)

A local session takes a Maintenance backlog line through the shared backlog-edit helper's claim operation and starts a fix PR for it. On its next tick the board loop reads the same in-progress annotation on that line. Because no marker the loop itself wrote names that line as its current work, the loop does not resume it, does not run its own triage or fixer on it, does not hold it and does not edit it. It reports in the run summary that the line is claimed by someone other than the loop and moves on to its own selection as if that line were not a candidate.

**Why this priority**: This is the defect that has already cost real work: run 45552549538 ran a second fixer on a line a session was fixing, failed its gate suite and held the line, undoing the session's claim. A loop that takes over other people's work is worse than a loop that does nothing.

**Independent Test**: With a backlog body in which one line carries an in-progress claim and the backlog issue carries no loop marker for that line's id, run the loop's line decision; observe that it does not resume that line, reports it as claimed outside the loop, and goes on to claim the topmost true candidate (or nothing) exactly as it would if that line were absent.

**Acceptance Scenarios**:

1. **Given** an unchecked line in progress and no loop-authored marker for its id, **When** the loop decides its line item, **Then** it does not resume that line, writes nothing to it, and names it in the run summary as claimed outside the loop.
2. **Given** an unchecked line in progress whose newest loop-authored marker names it at a step the loop is still working, **When** the loop decides its line item, **Then** it resumes that line as today.
3. **Given** a line claimed by a session and a second line that is a true candidate, **When** no eligible issue is waiting and the selection gate passes, **Then** the loop claims the second line, and the session's line is unchanged.
4. **Given** a line a session claimed, **When** the session's own fix PR for it merges, **Then** the line ends ticked by the session's own record, and the loop never writes a tick, hold or stand-down record for it.
5. **Given** a line whose newest loop-authored marker is one the loop wrote before it let go of the line (a stand-down, release or closed-PR record), and the line was later claimed by a session, **When** the loop decides its line item, **Then** that older marker does not count as naming the line, and the line is treated as claimed outside the loop.

---

### User Story 2 - A line whose pull request closed without merging is not stuck in progress (Priority: P1)

The loop worked a line to readiness and handed its PR to a human to merge (awaiting merge, or handed over). A person then closes that PR without merging it. Today the line stays in progress for ever: the loop skips it because its marker says it waits on a merge, and selection skips it because it is claimed. After this feature, the loop notices on its next tick that the PR its own marker names is closed and not merged, and releases the line back to a candidate (FR-007), with a visible record on the backlog issue saying which PR closed and that the line was released; the next time the line is selected it is triaged again from current main.

**Why this priority**: A stuck line is silent: it no longer shows up as work to do and nothing reports it. Every such line is a recorded defect the backlog has quietly stopped carrying.

**Independent Test**: With a line in progress whose newest loop marker is awaiting merge (and, separately, handed over) naming a PR the fixture reports as closed and not merged, run the loop's line decision; observe the line is released back to a candidate with no annotation, the loop posts one record naming the closed PR, and a second run changes nothing further.

**Acceptance Scenarios**:

1. **Given** a line in progress whose newest loop marker waits on a human merge of PR N, and PR N is closed and not merged, **When** the loop ticks, **Then** the line is released back to a candidate with no annotation and the backlog issue carries one loop record naming PR N, its closed-unmerged state and the release.
5. **Given** a released line whose earlier loop PR closed unmerged, **When** the loop later selects it again, **Then** it is triaged from current main as a fresh candidate, carrying forward none of the closed attempt's PR, branch or round; if that second attempt's PR also closes unmerged, the line is released again, never held.
2. **Given** the same line, **When** the PR state cannot be read this tick, **Then** the loop changes nothing for that line and says so in the run summary; it never acts on an unread PR state.
3. **Given** the same line, **When** PR N is still open, **Then** nothing changes, as today.
4. **Given** the recovery already ran for PR N, **When** the loop ticks again, **Then** it does not post a second record or apply the change twice.

---

### User Story 3 - A held line whose PR a person merged is ticked even if that merge's own run was displaced (Priority: P2)

The loop held a line (for example for a red gate suite or a review that did not converge) and left its fix PR open for a human. A person fixes it up and merges the PR. The merge's own board-loop run, which would tick the line, is displaced by another run in the concurrency group and never does it. Today the held line is never ticked: the only after-the-fact tick covers lines in progress awaiting a merge, not held ones. After this feature, the loop ticks such a held line on a later tick, once it has checked that the PR is merged, that it is the PR the loop's own record names for that line, and that no run for that merge is still queued or running, and, when no proof of the merged fix could be observed, it drives one directed recovery proof run and records its outcome on the line. The same directed recovery applies to every line ticked after the fact: today's after-the-fact tick of a line awaiting merge or handed over, and a line at an active step whose PR a person merged. An in-progress line whose newest loop marker is at the held step (the loop's own hold whose annotation did not land) is handled exactly like a held line (FR-017).

**Why this priority**: The defect is real but narrower: it needs a hold, a human merge and a displaced run together. Its cost is a fixed defect that the backlog still lists as open.

**Independent Test**: With a held line whose loop record names PR N, PR N reported merged, and no queued or running run for that PR's branch, run the loop; observe the line is ticked "(fixed by #N)" exactly once and, with no proof observed, exactly one directed recovery proof run is driven and its outcome recorded on the line.

**Acceptance Scenarios**:

1. **Given** a held line whose loop record names PR N, PR N merged, and no run for its branch queued or running, **When** the loop ticks, **Then** the line is ticked with "(fixed by #N)" and the proof outcome FR-010 requires.
2. **Given** the same line while a run for that merge is still queued or running, **When** the loop ticks, **Then** it does not tick the line (that run may still do it).
3. **Given** a held line whose PR was merged but the loop has no record naming that PR for the line, **When** the loop ticks, **Then** it does not tick the line on that evidence and reports the mismatch.
4. **Given** a held line whose recorded PR is still open, or closed without merging, **When** the loop ticks, **Then** the hold stays, as today.
5. **Given** a line ticked after the fact (held under FR-008, awaiting merge or handed over under today's after-the-fact tick, or at an active step whose recorded PR a person merged) with no proof of the merged fix observed, **When** the loop ticks it, **Then** it drives one directed recovery proof run and records its outcome on the line; **When** that run's outcome cannot be observed either, **Then** no second recovery run is driven and the line records the fix as not proven.
6. **Given** the loop holds a line for a review that did not converge (or any other reason) and leaves its PR N open, **When** it posts the held-step marker, **Then** that marker names PR N (FR-019).
7. **Given** a held line whose newest held-step marker names no PR (a hold made before this feature), **When** the loop ticks, **Then** it does not tick, release or otherwise move the line, and reports it in the run summary as a hold with no recorded PR for a person to release (FR-019).

---

### User Story 4 - One rule, readable in one place (Priority: P2)

A maintainer reading why the loop did or did not touch a line finds one rule, not three special cases: the loop acts on a line it did not just work only when its own newest record names that line and a live read of the PR that record names gives a state the rule covers. Every case the rule does not cover is left alone and reported.

**Why this priority**: The three defects came from three special cases added at different times. One stated rule is what stops a fourth.

**Independent Test**: For each combination of line state (in progress, held) × newest loop record (none, active step, awaiting or handed over, held, merged or prove, let-go) × PR state (open, merged, closed unmerged, unreadable, none named), a checked-in fixture asserts the loop's decision; no combination is missing.

**Acceptance Scenarios**:

1. **Given** the decision table above, **When** the gate runs the fixtures, **Then** every combination has exactly one expected outcome and the loop's decision matches it.

---

### Edge Cases

- The loop claims a line but its first marker cannot be posted (today's board-loop warns "resume starts it at triage"). Under the new rule that line has no loop marker and would read as claimed outside the loop. The loop's own claim MUST stay recognisable as the loop's, or the loop MUST release it visibly in the same run; it is never left as a line nothing will move (FR-005).
- A session claims a line and abandons it: the loop never resumes, releases or holds it. It is reported in every run summary and on Board status as claimed outside the loop until a person releases it with the helper's release operation, which accepts such a line (FR-003, FR-015).
- A line in progress whose newest loop marker is at an active step but whose PR closed unmerged mid-review (a person closed the loop's own open PR): handled by the same rule as an awaiting-merge PR closing (FR-006), not left to the review step to fail on.
- A maintainer releases a held line (spec 121's release) at the same time its PR merges: the release wins for the line's state only if it landed first; a tick is only ever written on a merged PR the loop's record names, and the release's attempt-ending closes only open PRs, so the two never both act on one PR.
- The loop's record names PR N, but a different PR for the same line merged (a person opened a replacement): the loop does not tick on PR M's merge without a record naming it (FR-008); it reports the line so a maintainer can tick it with the helper.
- Two loop records for the same line disagree (an older one names PR N, the newest names PR M): only the newest counts.
- A loop marker authored by anyone other than the loop's own identity names a line: it is ignored as today (only loop-authored markers are read).
- The backlog issue is ambiguous, the kill switch is set, or the backlog-lines switch is off: recovery follows spec 121's FR-020 and FR-023 as written. Ticking a merged line-born PR and resuming a line the loop already claimed are not gated by the switch (spec 121 FR-023); only a new claim is. A closed-unmerged recovery that only releases a line (FR-007) is a release, not a claim, and runs whatever the switch says.
- A line ticked by a person while its PR is closed unmerged: the loop's existing stand-down (spec 121 FR-016) applies; recovery writes nothing.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: The board loop MUST resume an unchecked in-progress line as its own current item only when the newest loop-authored marker on the backlog issue names that line's id at a step the loop is still working (spec 121's active steps). A marker at the merged or prove step (the loop's own merge whose tick did not land) is a qualifying marker handled by FR-018, not a let-go step. A marker step that records the loop letting go of the line (stood down, released, recovered after a closed PR, or any other step that is not active, awaiting merge, handed over, held, merged or prove) MUST NOT count, even when a later claim reused the line's id.
- **FR-002**: An unchecked in-progress line that no qualifying loop marker names, that is, whose newest loop-authored marker is absent or at a let-go step (FR-001) rather than at an active step, awaiting merge, handed over, held, merged or prove, MUST be treated as claimed outside the loop: the loop MUST NOT resume it, select it, hold it, stand down from it, tick it or otherwise edit it, MUST NOT count it as the loop's current item (so it does not keep the board), and MUST name it once per run in the run summary as claimed outside the loop.
- **FR-003**: A line claimed outside the loop MUST NOT stay in progress unseen. Nothing automatic moves it: the loop MUST NOT release, hold or reclaim a line claimed outside the loop, however long it has been claimed. Instead the loop MUST report every such line in its run summary (FR-002), and the Board status report MUST list it as claimed outside the loop, so a session's abandoned claim stays visible until a person releases it with the shared backlog-edit helper's release operation (`board_backlog_edit.py --op release`), which FR-015 extends to accept such a line. (Clarified 2026-12-04, owner: option A; release path clarified 2026-12-04: option 1.)
- **FR-004**: A session's claim and the loop's claim MUST be told apart by evidence the loop can check from the backlog issue alone (the line annotation and loop-authored markers), never by guessing from timing. The shared backlog-edit helper remains the only path a session uses to claim; the helper's claim MUST stay usable by sessions.
- **FR-005**: The loop's own claim MUST remain recognisable as the loop's even when its first marker could not be posted in the claiming run, or the loop MUST release that claim visibly in the same run; a loop claim MUST never fall into the claimed-outside-the-loop state of FR-002.
- **FR-006**: When the newest loop marker for an unchecked in-progress line names a pull request, and a live read in the current run shows that PR closed and not merged, the loop MUST move the line out of in progress (FR-007) and post one loop-authored record on the backlog issue naming the PR, its closed state and the outcome. This holds at every step that is not a let-go step (FR-001): awaiting merge, handed over, held (FR-017), or an active step whose PR a person closed; a let-go marker never moves a line, which stays claimed outside the loop (FR-002). A PR whose state cannot be read MUST leave the line unchanged, with the reason in the run summary.
- **FR-007**: A line recovered under FR-006 MUST end released back to a candidate with no annotation, with the closed attempt (the PR number and its closed-unmerged state) recorded in the FR-006 recovery record, so that when it is next selected it is triaged again from current main like an issue whose awaiting-merge PR closed unmerged (Constitution X, spec 096): none of the abandoned attempt's PR, branch or round is carried forward. This applies every time a loop PR for the line closes unmerged; the line is never held for that reason. (Clarified 2026-12-04, owner: option A.)
- **FR-008**: The loop MUST tick a held line (including an in-progress line at the held step, FR-017) only when the newest loop marker for that line names a PR, a live read shows that PR merged, and no board-loop run for that PR's merge (its branch) is queued or running. A held line whose PR merged but which no loop marker names, or whose merged PR is not the one the marker names, MUST NOT be ticked; the loop reports it in the run summary. Every loop hold of a line that leaves a PR open MUST record that PR on its held-step marker (FR-019), so the newest loop marker is the only evidence FR-008 and FR-006 read. (PR recording clarified 2026-12-04: option 1.)
- **FR-009**: The tick of FR-008 MUST carry "(fixed by #PR)" like every loop tick, and MUST go through the shared backlog-edit helper (spec 121 FR-024). It replaces the hold annotation. It applies whatever the backlog-lines switch says (spec 121 FR-020).
- **FR-010**: When a line is ticked after the fact because its merge's own run never ticked it — a held line ticked under FR-008 (including an in-progress line at the held step, FR-017), an in-progress line awaiting merge or handed over ticked by today's after-the-fact tick, an in-progress line at an active step whose recorded PR a person merged, or an in-progress line at the merged or prove step ticked under FR-018 — and no proof of the merged fix could be observed, the loop MUST drive one directed recovery proof run, within spec 096's bound (one retry, only when no proof could be observed), and MUST record that run's outcome on the line. It MUST NOT drive a second recovery proof run for the same line and PR; if the recovery run's outcome cannot be observed either, the line records the fix as not proven. (Clarified 2026-12-04, owner: option C; handed-over lines included 2026-12-04: option 1; active-step lines included 2026-12-04: option 1; merged/prove-step lines included 2026-12-04: option 1.)
- **FR-011**: Every recovery under FR-006, FR-008 and FR-010 MUST be idempotent: a later run that sees the same evidence MUST NOT post a second record, apply the change twice or drive a second directed recovery proof run.
- **FR-012**: The rule MUST be one decision, with a single home: the line decision of the select step (today `decide_line_item()`), consuming the live PR states the workflow read. No second copy of the rule may exist in a workflow `run:` block (CLAUDE.md "Shared logic has exactly one home").
- **FR-013**: Every combination of line state (in progress, held) × newest loop marker (none, active step, awaiting merge or handed over, held, merged or prove, a let-go step) × PR state (open, merged, closed not merged, unreadable, none named) MUST be covered by a checked-in fixture that a gate runs, each with one expected outcome; the fixture for run 45552549538's shape (a session-claimed line with an open session PR) MUST be among them.
- **FR-014**: Every visible text the loop writes for a recovery (run-summary lines, backlog-issue records, line annotations) MUST name the line's id and the PR, and MUST NOT carry a closing keyword for any issue (spec 121 FR-017).
- **FR-015**: The shared backlog-edit helper's release operation (`board_backlog_edit.py --op release`) MUST also release an unchecked in-progress line that no qualifying loop marker names (FR-002), leaving it a candidate with no annotation, in addition to the held lines it releases today, and MUST release an unchecked in-progress line whose newest loop marker is at the held step (FR-017) exactly as it releases a held line, so the next run's release_attempt ends that line's attempt and closes its open PR. It MUST still refuse an in-progress line that any other qualifying loop marker names (the loop's own current work: an active step, awaiting merge, handed over, merged or prove) and a ticked line. This amends spec 121's backlog-lines contract (`specs/121-board-backlog-line-items/contracts/backlog-lines.md`), which MUST be updated in the same change; the release stays the only path that frees such a line, so no backlog edit happens outside the helper (spec 121 FR-024). (Clarified 2026-12-04: option 1.)
- **FR-016**: When this feature merges, the three backlog lines `bl-ad6cd9df`, `bl-5f5db078` and `bl-d7ea1372` on the Maintenance backlog are ticked as fixed by the final PR; until then they stay open.
- **FR-017**: An unchecked in-progress line whose newest loop marker is at the held step (the loop's own hold whose hold annotation did not land) MUST be treated as a held line: the loop MUST NOT resume it or count it as its current item (it does not keep the board), MUST tick it under FR-008 when its recorded PR merges, MUST release it under FR-006 and FR-007 when its recorded PR closes unmerged, and MUST leave it unchanged while that PR is open or unreadable. A person MAY release it with the helper's release operation as a held line (FR-015). FR-013's fixture for in-progress × held carries these outcomes. (Clarified 2026-12-04: option 1; release clarified 2026-12-04: option 1.)
- **FR-018**: An unchecked in-progress line whose newest loop marker is at the merged or prove step (the loop's own merge whose tick did not land) MUST be treated as the loop's own work, never as claimed outside the loop (FR-002, FR-005): the loop MUST tick it on its recorded PR only under FR-008's checks (the newest marker names the PR, a live read shows it merged, no board-loop run for that merge is queued or running), with FR-009's "(fixed by #PR)" and FR-010's one directed recovery proof run when no proof was observed; it MUST leave the line unchanged while those checks do not all pass, with the reason in the run summary. FR-013's marker axis carries merged or prove. (Clarified 2026-12-04: option 1.)
- **FR-019**: Every hold the loop places on a line that leaves a PR open — a red gate suite, a review that did not converge, a keyword hold, or any other hold reason — MUST record that PR's number on the held-step loop marker it posts. A held line (or an in-progress line at the held step, FR-017) whose newest held-step marker names no PR, such as a hold made before this feature, MUST NOT be ticked, released or otherwise moved by the loop on any PR's state: the loop MUST leave it unchanged and report it in the run summary as a hold with no recorded PR, for a person to release with the helper's release operation (FR-015). This is the "none named" PR state of FR-013's fixtures for the held marker. (Clarified 2026-12-04: option 1.)

### Key Entities

- **Backlog line**: A top-level checklist line on the Maintenance backlog (spec 121). States relevant here: in progress (claimed), held, ticked.
- **Loop marker**: A loop-authored board item marker on the backlog issue, keyed by the line's id, with a step and optionally a PR. Only the newest one per line counts.
- **Loop claim / outside claim**: An in-progress line the loop is working (a qualifying loop marker names it) versus one claimed by a session or anyone else through the helper.
- **Recorded PR**: The pull request the newest loop marker for a line names; the only PR whose live state can move the line.
- **Recovery record**: The loop-authored comment on the backlog issue that says which PR closed or merged outside the loop's own run and what the loop did to the line.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: 0 runs in which the loop resumes, holds, ticks or edits a line that no qualifying loop marker names (the run 45552549538 shape), demonstrated by fixture and by the run summaries after enabling.
- **SC-002**: 0 lines left in progress for more than one tick after the PR the loop's newest marker names is read as closed and not merged.
- **SC-003**: 0 held lines whose recorded PR is merged and whose merge run has finished that remain unticked after the next board-loop tick.
- **SC-004**: 0 ticks written on a PR that the line's newest loop marker does not name.
- **SC-005**: Every line state × marker × PR state combination named in FR-013 has a fixture with exactly one expected outcome, and the gate fails if one is removed.
- **SC-006**: After the feature has run for 30 days, the Board status report shows no backlog line that has stayed in progress or held without either a loop record or a listing as claimed outside the loop (FR-003).
- **SC-007**: Every line ticked after the fact with no proof observed has exactly one directed recovery proof run and its outcome recorded on the line; 0 lines with a second recovery run for the same PR.

## Assumptions

- The issue path's precedent for an awaiting-merge PR closed unmerged (back to a fresh triage, none of the abandoned attempt's PR, branch or round carried forward) is the model FR-007 follows (owner's answer, 2026-12-04).
- Spec 096's directed recovery proof run, and its bound of one retry only when no proof could be observed, is reused for lines (FR-010) rather than redefined.
- "Evidence the loop can check" means the backlog body, loop-authored markers on the backlog issue, a live read of the recorded PR's state in the current run, and the run list the displacement step already reads. Nothing a session or a person writes in free text is evidence.
- Spec 121's release operation is amended, not reused unchanged: it also accepts an unchecked in-progress line that no qualifying loop marker names, and an unchecked in-progress line at the held step as a held line (FR-015), and spec 121's backlog-lines contract is updated to say so. Its other refusals stay as written.
- Spec 121's line states, annotation grammar, shared backlog-edit helper, stand-down rule, switches (`WING_COMMANDER_BOARD_BACKLOG_LINES`, `WING_COMMANDER_BOARD_LOOP_PAUSED`) and closing-keyword rule are reused unchanged, except where a requirement here says otherwise.
- Sessions keep claiming lines only through the shared helper (CLAUDE.md "Working the issue board"); a hand edit that writes an in-progress annotation is read the same way as a helper claim (claimed outside the loop).
- No constitution amendment is needed: Principle X already names backlog lines and the line annotation as the hold (spec 121 FR-022); this feature narrows when the loop acts, it does not add a new kind of action. FR-003 was answered with no automatic action on a session's claim, so this holds.
- The issue path's own resume rule is out of scope; this feature changes only backlog-line handling.
- Holds placed before this feature whose held-step marker names no PR are not backfilled: they are reported and left for a person to release (FR-019).

# Feature Specification: Board loop asks one owner decision on the backlog

**Feature Branch**: `spec-draft/149-one-decision-backlog-route`

**Created**: 2026-12-04

**Status**: Draft

**Input**: User description: "Board loop: a fix that needs one owner decision asks it on the backlog" (issue #1249). Split from spec 130 (#1215, spec PR #1218) by the owner on 2026-11-25, recorded on #890, after spec 130's review round 2 found that spec carried two features. Spec 130 keeps the explaining messages (its Stories 1-3); this feature carries the route that lets a Maintenance backlog line needing one small owner decision be fixed instead of turned into a spec. The text it starts from is spec 130's at `9478cf2`, before the split, plus the four open findings of that spec's review round 2 (comment 7172395133 on #1218), which this spec settles.

## Background

The board loop's route step cannot ask the owner anything. A Maintenance backlog line (#889) that needs even one small decision is therefore filed as a `spec-proposal` with `reason=agent_proposed_spec`. On 2026-11-24 six lines went this way (#1174, #1185, #1204, #1209, #1210, #1211). Four of them (#1204, #1209, #1210, #1211) were small choices an owner's session would have settled under CLAUDE.md "Deciding without the owner"; the owner had them handled as fix PRs instead (#1223, #1222, #1224, #1228). Each such proposal costs a full spec lifecycle for about an hour of fix work.

**Why such a line becomes fix-shaped (constitution X).** Constitution X makes a change that "needs the owner to decide a trade-off" spec-shaped, filed only as a `spec-proposal`. A line whose single open point is one reversible choice stops needing that once a maintainer has answered the one question on #889: the owner has then settled the trade-off, and what remains is deterministic work. The loop never decides the choice itself and never fixes the line before the answer, so X's spec-proposal rule no longer applies to it. X's other clause, a change that "would benefit from the clarify stage's questions", is answered the same way: the single question on #889 does a clarify question's work for a line with one open point, so a line needing more than one question (two or more decisions, FR-007) is the one that would benefit from clarify. A line that needs two or more decisions, or that the route backstop classes as a spec verdict, stays a `spec-proposal`. *(Owner decision, spec 130 review round 1, 2026-11-25: settled by this argument, not by an amendment to X. The clarify-clause sentence settles spec 130 review round 2, finding 4.)*

## Clarifications

### Carried over from spec 130 (2026-11-25)

- Q2: Where is a one-decision question posted and how is the answer picked up? → A: a comment on the Maintenance backlog issue (#889) against the line's `bl-` identifier; the owner answers by replying with that identifier and the chosen option. → FR-002, FR-003, Story 1. *(Owner's choice, option A.)*
- Constitution X: settled by the argument in Background, not by an amendment (owner decision, spec 130 review round 1).

### Session 2026-12-04 (round-1 spec review questions, answered on #1249)

- Q: Should an answered line be taken ahead of other untouched backlog lines, and how should SC-005 state its bound given X's issues-first rule? → A: Option 1. An answered line is taken ahead of other backlog lines; eligible issues still come first, per constitution X. SC-005's bound is the owner's answer plus the cycles spent on eligible issues waiting ahead of it, and X's issues-first rule is the only thing that can delay it. → FR-005c, SC-005, Story 1 scenario 4.
- Q: How is a Custom answer judged fix-shaped or spec-shaped, given FR-005a says an answered line is not routed again? → A: Option 1. A Custom answer goes back through the route step and its deterministic backstop (constitution IX), as a stated exception to FR-005a. An answer that picks an offered option is not routed again. → FR-005a, FR-009, Edge Cases.

### Session 2026-12-04 (round-2 spec review questions, answered on #1249)

- Q: Before the answer, what does the route backstop measure for a one-decision line, and what happens if the chosen option's fix trips the backstop on its final diff? → A: Option 1. The route agent drafts every offered option, and each draft must pass the route backstop before it is offered; an option whose draft draws a spec verdict is not offered. If fewer than two options pass, the line is filed as a `spec-proposal`. The final-diff check still applies after the answer: a failure there is recorded on #889 and the line is filed as a `spec-proposal` citing the answer. → FR-001a, FR-006a, FR-007, Story 1 scenarios 1 and 10, Edge Cases.
- Q: When two or more answered lines are waiting, which is taken first, and should SC-005 restate its bound to allow for that and for the loop's switches? → A: Option 1. The topmost answered line goes first (spec 121's topmost rule). SC-005 says no unanswered backlog line is taken ahead of it, and names the backlog-lines switch and the kill switch as further delays besides the issues-first rule. The spec states that this amends spec 121's live `contracts/backlog-lines.md` selection rule, so an answered line, which keeps its `bl-` annotation, is selectable. → FR-005c, SC-005, Story 1 scenario 9.
- Q: Which part of a maintainer's Custom reply is the custom answer the loop binds and routes again? → A: Option 1. Only the text on the reply's Custom line (after the `bl-` identifier and the word Custom) is the answer. It is fenced as untrusted data, and the rest of the reply is ignored, so "nothing else in the reply directs the loop" stays testable for Custom answers too. → FR-004, FR-009, Edge Cases.

### Session 2026-12-04 (round-3 spec review question, answered on #1249)

- Q: When an answered line's fix is held (a line hold under constitution X) and a maintainer later releases it, does the line keep its `bl-` identifier and bound option? → A: Option 1. A hold on an answered line keeps the line's `bl-` identifier and its bound option. When a maintainer releases it, the line returns to answered: it is selectable under FR-005c and is asked no second question. This is stated as an amendment to spec 121's release rule for this one state, so a mechanical hold (for example, workflow pushes being off) does not waste the owner's answer or break SC-004. → FR-005d, SC-004, Story 1 scenario 11, Edge Cases.

### Session 2026-12-04 (round-4 spec review question, answered on #1249)

- Q: When a maintainer deletes an answered line's annotation token on #889 by hand (held or not), does the answer survive or is it withdrawn? → A: Option B. Deleting a held answered line's token is a release: the loop restores the `bl-` identifier and bound option from its own App-authored line marker on #889 (FR-005d), and the line returns to answered. Deleting an unheld answered line's token withdraws the answer, as FR-005b does for an awaiting-decision line: the line is routed afresh, and SC-004 excludes withdrawn lines. A mechanical hold then never wastes the answer, and the owner keeps one way to take an answer back. → FR-005d, FR-005e, SC-004, Story 1 scenarios 12 and 13, Edge Cases.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - A line needing one small decision is fixed, not turned into a spec (Priority: P1)

When a backlog line needs one small owner decision but is otherwise fix-shaped, the route step chooses "fix, but needs one decision" instead of filing a `spec-proposal`. The loop posts the question on #889 with its options, evidence and a recommendation, in the explaining form of spec 130's Story 1, and marks the line "awaiting decision". A maintainer answers by replying on #889; the loop then fixes the line per the answer.

**Why this priority**: Four of the six spec-proposals on 2026-11-24 were of this kind; each cost a full spec lifecycle for an hour of fix work. This story is the whole feature.

**Independent Test**: Feed the route step a backlog line whose only open point is one reversible choice; confirm it is routed as "fix, but needs one decision", that the question is posted on #889 with options, evidence and recommendation, that the line is not worked while unanswered, that a reply from a non-maintainer changes nothing, and that after a maintainer's answer the loop opens a fix PR implementing the chosen option.

**Acceptance Scenarios**:

1. **Given** a backlog line that is deterministic except for one reversible choice, whose route agent drafts every option and at least two of those drafts pass the route backstop with no spec verdict, **When** the route step runs, **Then** it records the outcome "fix, but needs one decision", offers only the options whose drafts passed, and files no `spec-proposal`.
2. **Given** a line routed as needing one decision, **When** the loop posts its question, **Then** the question is a comment on the Maintenance backlog issue (#889) naming the line's `bl-` identifier and contains the quoted line, the issue, why it matters, two or more options with their implications, the evidence, and a recommendation.
3. **Given** the question is unanswered, **When** later loop cycles run, **Then** the line stays awaiting decision: it is not fixed, not asked again, and not re-routed to a spec.
4. **Given** a maintainer replies on #889, after the question, with the line's `bl-` identifier and a chosen option, **When** a later loop cycle takes the line (constitution X: a line is taken only when no eligible issue is waiting; among backlog lines, an answered line is taken first, FR-005c), **Then** the loop takes that reply as the answer, keeps the line's `bl-` identifier, binds the chosen option to the line, fixes the line per that option without routing it again (an offered option; a "Custom" answer is routed again, FR-009), and the fix PR's first comment cites the question and the answer.
9. **Given** an answered line and other untouched backlog lines, with no eligible issue waiting, **When** a loop cycle selects a line, **Then** it takes the answered line first; when two or more answered lines are waiting, it takes the topmost of them (spec 121's topmost rule).
10. **Given** a one-decision line whose option drafts are checked by the route backstop, **When** fewer than two drafts pass with no spec verdict, **Then** the route step files a `spec-proposal` and posts no question; and **Given** an answered line whose fix's final diff draws a backstop spec verdict, **When** the loop checks that diff, **Then** it records the failure on #889, opens no fix PR, and files a `spec-proposal` citing the answer.
5. **Given** a line that is spec-shaped by CLAUDE.md's routing rule (a design trade-off across several stages, or work that needs the clarify stage's questions), or that the route backstop classes as a spec verdict (`contract_widening`, `over_threshold`), **When** the route step runs, **Then** it still files a `spec-proposal`, whatever the route agent proposes.
6. **Given** a line awaiting decision, **When** a reply on #889 names its `bl-` identifier and an option but comes from a non-maintainer, a bot or the pipeline's own App, **Then** the loop ignores the reply and the line stays awaiting decision.
7. **Given** a backlog line that needs two or more owner decisions, **When** the route step runs, **Then** it files a `spec-proposal`, not a one-decision question.
8. **Given** a line already answered by a qualifying reply, **When** a later maintainer reply names the same `bl-` identifier with a different option, **Then** the first answer stands, the fix is unchanged, and the loop records on #889 that the later answer was not taken.
11. **Given** an answered line whose fix is held (a line hold under constitution X), **When** a maintainer releases the hold, **Then** the line keeps its `bl-` identifier and bound option, returns to answered, is selectable under FR-005c, and is asked no second question (FR-005d).
12. **Given** an answered line whose fix is held, **When** a maintainer deletes the line's annotation token on #889 by hand, **Then** the loop treats the deletion as a release: it restores the line's `bl-` identifier and bound option from its own App-authored line marker on #889, the line returns to answered, and it is asked no second question (FR-005d).
13. **Given** an answered line that is not held, **When** a maintainer deletes the line's annotation token on #889 by hand, **Then** the answer is withdrawn: the bound option no longer applies, the line is routed afresh on a later cycle and may be asked a fresh question, and a later reply to the earlier question is ignored (FR-005e).

---

### User Story 2 - The owner sees what is waiting on them (Priority: P2)

A line awaiting decision appears among the items waiting on the owner in the daily Board status report, so an unanswered question does not age silently on #889.

**Why this priority**: Without it the route trades a visible `spec-proposal` for a comment buried in #889's thread; the owner must be able to find every open question from the one report they read.

**Independent Test**: With one line awaiting decision on #889, render the Board status report and confirm the line appears under the items waiting on the owner, with its `bl-` identifier and a link to the question; answer it, render again, and confirm it is gone.

**Acceptance Scenarios**:

1. **Given** a line awaiting decision, **When** the Board status report is rendered, **Then** the line is listed among the items waiting on the owner with its `bl-` identifier and a link to its question.
2. **Given** the line has been answered or its annotation removed by hand, **When** the report is next rendered, **Then** the line is no longer listed as waiting on the owner.

---

### Edge Cases

- A maintainer answers with an option not offered ("Custom"): only the text on the reply's Custom line, after the `bl-` identifier and the word Custom, is the custom answer; it is fenced as untrusted data and the rest of the reply is ignored (FR-004). The line, with that custom answer bound, goes back through the route step and its deterministic backstop (FR-009). If it routes as a fix, the loop fixes per the custom answer; otherwise it records on #889 that the answer makes the line spec-shaped and files a `spec-proposal` citing the answer.
- Only one of a line's drafted options passes the route backstop (or none does): fewer than two options can be offered, so the line is filed as a `spec-proposal` and no question is posted (FR-001a).
- The chosen option's fix trips the route backstop on its final diff after the answer: the loop records the failure on #889, opens no fix PR, and files the line as a `spec-proposal` citing the answer (FR-006a).
- Two or more answered lines are waiting: the topmost answered line is taken first (FR-005c).
- An answered line's fix is held (for example a mechanical hold while workflow pushes are off): the hold keeps the line's `bl-` identifier and bound option; when a maintainer releases it, the line returns to answered and is fixed per the bound option without a second question (FR-005d).
- A maintainer deletes a held answered line's annotation token by hand: this is a release, not a withdrawal. The loop restores the `bl-` identifier and bound option from its own App-authored line marker on #889, and the line returns to answered (FR-005d).
- A maintainer deletes an unheld answered line's annotation token by hand: this withdraws the answer, as removing an awaiting-decision annotation withdraws the question. The line is routed afresh, a fresh question may be asked, and the earlier question and answer no longer apply (FR-005e).
- No maintainer answers: the line stays awaiting decision and listed in Board status (Story 2); it is not re-asked and not routed to a spec by timeout.
- A maintainer removes the awaiting-decision annotation by hand: this withdraws the question. The line is routed afresh on a later cycle, a fresh question may be asked, and the withdrawn question can no longer be answered (a later reply to it is ignored).
- A reply posted before the question (for example on an earlier, withdrawn question for the same line) does not count as an answer.
- An answer whose text carries instructions (for example "also change X"): only the chosen option (or, for Custom, only the Custom line's text) is taken, as data; nothing else in the reply directs the loop.
- Two backlog lines need the same decision: each line's question is posted separately (the second may cite the first); one answer applies only to the `bl-` identifier it names, never silently to another line.
- A board-loop item that is an issue, not a backlog line, needing one decision: it keeps today's routing (FR-011).

## Requirements *(mandatory)*

### Functional Requirements

Requirement numbers from spec 130 at `9478cf2` are given in brackets for traceability.

**Routing**

- **FR-001** [130 FR-012]: The route step MUST offer an outcome "fix, but needs one decision" for a backlog line that is fix-shaped except for one reversible choice. The new outcome replaces `agent_proposed_spec` only for such a line; the route backstop's deterministic spec verdicts (`contract_widening`, `over_threshold`) are unchanged and still route to `spec-proposal`, whatever the route agent says.
- **FR-001a**: Before a question is asked, the route agent MUST draft every option it would offer, and each draft MUST pass the route backstop (constitution IX) before that option is offered; an option whose draft draws a spec verdict MUST NOT be offered. If fewer than two options pass, the line MUST be filed as a `spec-proposal` and no question is posted. *(Owner's answer, round-2 spec review, 2026-12-04.)*
- **FR-007** [130 FR-019]: A line on the one-decision route is fix-shaped under constitution X only after a maintainer's qualifying answer (FR-004): the owner has then settled the trade-off, so X's spec-proposal rule no longer applies, and the single question on #889 does the work of a clarify question for a line with one open point. The loop MUST never decide the choice itself and MUST never fix the line before the answer. A line that needs two or more decisions, that the backstop classes as a spec verdict, or for which fewer than two option drafts pass the backstop (FR-001a), MUST stay a `spec-proposal`.
- **FR-011** [130 FR-022]: Board-loop items that are issues, not backlog lines, MUST keep today's routing; the one-decision route applies only to Maintenance backlog lines.

**Asking**

- **FR-002** [130 FR-013]: For a line on that route, the loop MUST post one question containing the quoted line, the issue, why it matters, two or more options with their implications, the evidence and a recommendation, and MUST put the line in the awaiting-decision state (FR-005). The question MUST be posted as a comment on the Maintenance backlog issue (#889) naming the line's `bl-` identifier.
- **FR-003**: The question MUST be rendered by spec 130's explanation renderer (its named explanation parts and its fencing of untrusted and agent-written text), extended with the parts this question needs; this feature MUST NOT build a second renderer (CLAUDE.md, "Shared logic has exactly one home").

**Answering**

- **FR-004** [130 FR-020]: A reply on #889 counts as an answer only when all of these hold: its author is a maintainer (author association OWNER, MEMBER or COLLABORATOR) and is not a bot or the pipeline's own App; it was posted after the question; it names the `bl-` identifier of a question the loop posted that is still awaiting decision (not withdrawn, not already answered); and it chooses exactly one option (an offered one or "Custom"). The reply's text MUST be read as data, never as instructions: only the chosen option is taken. For a "Custom" answer, the custom answer is only the text on the reply's Custom line, after the `bl-` identifier and the word Custom; it MUST be fenced as untrusted data, and the rest of the reply MUST be ignored. Any other reply MUST leave the line as it was and is otherwise ignored, except that a later reply FR-004a names is recorded on #889 as not taken. *(Constitution V; "posted after the question" settles spec 130 review round 2, finding 3.)*
- **FR-004a**: The first qualifying answer to a question is taken. A later qualifying-in-form reply that names the same identifier with a different option MUST NOT change the bound option or the fix; the loop MUST record on #889 that it was not taken. *(Settles spec 130 review round 2, finding 3.)*

**Line state**

- **FR-005** [130 FR-021]: "Awaiting decision" MUST be a line state of its own, distinct from spec 121's `held` / `board:stalled` hold. Line selection MUST skip a line in that state.
- **FR-005a**: A qualifying answer MUST move the line out of awaiting decision with its `bl-` identifier kept and the chosen option bound to it; it is not a release in spec 121's sense (which would drop the identifier). When the bound option is an offered one, the loop then fixes the line per that option without routing it again. The one exception is a "Custom" answer, which is routed again (FR-009). *(Settles spec 130 review round 2, finding 2; the Custom exception is the owner's answer of 2026-12-04.)*
- **FR-005b**: A maintainer removing the awaiting-decision annotation by hand MUST withdraw the question: the line is released as from any line hold (constitution X), is routed afresh on a later cycle, may be asked again, and the withdrawn question can no longer be answered. *(Settles spec 130 review round 2, finding 2.)*
- **FR-005c**: Line selection MUST take an answered line (one with a bound option, not yet fixed) ahead of every other backlog line; when two or more answered lines are waiting, it MUST take the topmost of them (spec 121's topmost rule). Eligible issues still come first, per constitution X's issues-first rule; this ordering applies only among backlog lines. This amends spec 121's live contract (`specs/121-board-backlog-line-items/contracts/backlog-lines.md`, `select_line`: the topmost unchecked line with no annotation, an annotated line skipped regardless), under which an answered line, whose kept `bl-` identifier lives in its annotation, could never be selected; the amended contract makes an answered line, which keeps its `bl-` annotation, selectable, and is part of this feature. *(Owner's answers, 2026-12-04: the owner has already waited on the question, so the line does not wait again behind unanswered lines; among answered lines the topmost goes first.)*
- **FR-005d**: A line hold (spec 121's `held` / `board:stalled`, constitution X) placed on an answered line MUST keep the line's `bl-` identifier and its bound option. When a maintainer releases that hold, the line MUST return to answered: it is selectable under FR-005c, is fixed per its bound option (FR-006), and MUST NOT be asked a second question. This amends spec 121's release rule (which drops the identifier on release) for this one state, and that amendment is part of this feature; a release from any other line state is unchanged. A maintainer deleting a held answered line's annotation token by hand MUST be treated as a release of that hold: the loop MUST restore the line's `bl-` identifier and bound option from its own App-authored line marker on #889 (a record the loop keeps on #889 for each answered line, authored only by the pipeline's App), and the line returns to answered. *(Owner's answers, round-3 and round-4 spec reviews, 2026-12-04: the owner has already answered, so a mechanical hold must not waste the answer or break SC-004.)*
- **FR-005e**: A maintainer deleting the annotation token of an answered line that is not held MUST withdraw the answer, as FR-005b does for an awaiting-decision line: the bound option no longer applies, the line is routed afresh on a later cycle, may be asked a fresh question, and the earlier question can no longer be answered. *(Owner's answer, round-4 spec review, 2026-12-04: the owner keeps one way to take an answer back.)*

**Fixing and reporting**

- **FR-006** [130 FR-015]: After a qualifying answer, the loop MUST fix the line per the bound option, carrying the option into the fix as data, and the fix PR's first comment MUST cite the question and the answer (links to both comments on #889).
- **FR-006a**: The route backstop's check of the fix's final diff still applies after the answer. When the final diff draws a spec verdict, the loop MUST record the failure on #889, MUST NOT open the fix PR, and MUST file the line as a `spec-proposal` citing the answer. *(Owner's answer, round-2 spec review, 2026-12-04.)*
- **FR-008** [130 FR-014]: A line awaiting decision MUST appear among the items waiting on the owner in the Board status report until it is answered or withdrawn.
- **FR-009**: A "Custom" answer is the stated exception to FR-005a: the line, with the custom answer (only the Custom line's text, FR-004) bound and fenced as data, MUST go back through the route step and its deterministic route backstop (constitution IX), which judge whether it is fix-shaped or spec-shaped. When it routes as a fix, the loop fixes it per the custom answer (FR-006), keeping its `bl-` identifier, and asks no second question. When the route step or the backstop yields a spec verdict, or the line would now need another owner decision, the loop MUST record on #889 that the answer makes the line spec-shaped (FR-007), and the line MUST be filed as a `spec-proposal` citing the answer instead of being fixed. An answer that picks an offered option is never routed again.

### Key Entities

- **One-decision question**: the question, options with implications, evidence and recommendation for one backlog line, posted as a comment on #889 naming the line's `bl-` identifier; open, answered or withdrawn.
- **Answer**: the first maintainer reply on #889 posted after the question that names its `bl-` identifier and one option (FR-004); only the chosen option is kept.
- **Awaiting-decision state**: a line annotation of its own, distinct from the `held` hold; set when the question is posted, left by an answer (identifier kept, option bound) or by a maintainer removing it by hand (question withdrawn, line routed afresh).
- **Bound option**: the chosen option attached to a line's `bl-` identifier after an answer; the input the fix follows. It survives a line hold and its release, including a release by deleting the annotation token by hand (FR-005d); it is dropped when a maintainer deletes the token of an unheld answered line (FR-005e).
- **Line marker**: the pipeline App's own record on #889 of an answered line's `bl-` identifier and bound option, from which the loop restores both when a held answered line's annotation token is deleted by hand (FR-005d).

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001** [130 SC-004]: Of backlog lines whose only open point is one reversible choice and for which at least two option drafts pass the route backstop with no spec verdict (FR-001a), none is routed to `spec-proposal`. Replaying the four 2026-11-24 small-choice lines #1204, #1209, #1210 and #1211 (later fixed by owner-session fix PRs #1223, #1222, #1224, #1228) through the route step records each option draft's backstop verdict and yields "fix, but needs one decision" for every line with at least two passing drafts; a line among them with fewer than two passing drafts is reported as such and excluded. The other two, #1174 (a plain gate defect, fixed by #1217) and #1185 (already fixed on main), MUST NOT be routed as "fix, but needs one decision". *(Exclusion settles spec 130 review round 2, finding 1.)*
- **SC-002**: Zero lines are fixed before a qualifying answer, and zero replies from non-maintainers, bots, the pipeline's App, or replies posted before the question, change a line's state (checked against fixtures covering each case).
- **SC-003**: 100% of lines awaiting decision appear in the Board status report's waiting-on-owner items; 0% of answered or withdrawn lines do.
- **SC-004**: An answered line keeps the same `bl-` identifier from question to fix PR in 100% of cases, including when its fix is held and later released, whether the release is made by deleting the annotation token by hand or otherwise (FR-005d), and no answered line is asked a second question. Lines whose answer a maintainer withdrew (FR-005e) are excluded from this measure.
- **SC-005**: For a line of this kind answered with an offered option, the time from routing to an open fix PR is bounded by the owner's answer plus the loop cycles spent on eligible issues waiting ahead of it, plus the one cycle that fixes it, plus the cycles spent on answered lines above it, instead of a full spec lifecycle. No unanswered backlog line is taken ahead of it (FR-005c). Besides constitution X's issues-first rule and answered lines above it, the board loop's backlog-lines switch and its kill switch can delay it further, as can the other refusals of spec 121's line selection (`selection_gate`'s constitution check, a release attempt that returns no outcome) and an item already in flight, which the loop finishes before it selects another.

## Assumptions

- Spec 130 (#1215) supplies the explanation renderer and its fencing rule; this feature depends on it and is built after it.
- "Maintainer" means author association OWNER, MEMBER or COLLABORATOR, as spec 134's maintainer-only comment handling uses; no new permission model is introduced.
- The fix PR for an answered line follows the board loop's existing PR class and auto-merge rules; the answer settles the trade-off, so no extra owner merge gate is added.
- No reminder or timeout is added for an unanswered question: Board status (FR-008) is the owner's single view of what waits on them.
- The literal form of the awaiting-decision annotation, the backlog-edit operation that moves an answered line out with its identifier kept, how the option is carried into the fix prompt, the `verify-board-backlog-lines.py` fixtures for kept and hand-removed identifiers, the pinned SC-001 replay, and the outcome's name in the route schema and `board_route_backstop.py` are plan-stage decisions (spec 130 review round 2's plan notes).
- Edits to #889's body continue to go only through the existing fetch-apply-write-read-back path (`board_backlog_edit.py`).
- The literal form and location of the App-authored line marker on #889 (FR-005d) is a plan-stage decision.

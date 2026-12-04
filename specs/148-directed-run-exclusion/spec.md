# Feature Specification: Directed Board-Loop Runs Honour Board Exclusion

**Feature Branch**: `spec-draft/148-directed-run-exclusion`

**Created**: 2026-12-04

**Status**: Draft

**Input**: Lifecycle issue #1231, routed from Maintenance backlog #889 line
`bl-0ad72b6c` (found by the code review of #981): "A directed board-loop run
(`workflow_dispatch` with `directed-stage=triage` and `directed-issue=N`)
takes the issue number from its inputs and skips `is_excluded()`, so it can
still triage and close an excluded issue, `auto-release:failed` included.
Directed runs should honour `is_excluded()`." The route agent judged it
spec-shaped because it changes the directed-proof-run contract
(`specs/060-self-redrive-concurrency/contracts/directed-proof-run.md`),
which skips the select step by design, and needs a per-stage decision
because the directed prove recovery path also uses it.

## Background

An ordinary board-loop run only ever acts on an issue that the board's
single exclusion rule admits: the rule leaves out closed issues, stalled
issues, issues carrying a settled disposition, lifecycle issues
(`stage:*`, `spec:*`, `spec-proposal`, `spec-request`) and issues a
pipeline stage manages for itself (`auto-update:tracking`,
`auto-release:failed`). Those self-managed trackers were added to the rule
precisely because the loop once closed one and broke the stage that owns it.

A directed run is the board loop aimed at one stage (triage, review,
readiness or prove) and one caller-supplied issue, so that a merged fix
can be proved against real behaviour. It never passes through the select
step, and the select step is the only place the exclusion rule is
consulted. A directed triage run therefore acts on whatever issue number
it is handed. Triage can close an issue, so a directed triage run can close
an issue the board is meant never to touch, including the one open
`auto-release:failed` tracker.

## Clarifications

### Session 2026-12-04

- Q: Which aimable stages honour the exclusion rule on a directed run? →
  A: Triage, review and readiness honour it; prove, including the
  stranded-proof recovery dispatch, stays exempt (listed in the per-stage
  table with its reason: an ordinary prove never consults the rule and
  admits its target by its own checks, so spec 096's recovery contract is
  unchanged). (Option B, answered on #1231.)
- Q: When a maintainer hand-merges a stalled board item's PR and the
  proving issue still carries `board:stalled`, should the directed proof
  run stand down or go ahead? → A: A directed triage, review or readiness
  proof run stands down (a directed prove run is exempt and goes ahead; see
  the round-4 answer below). The prove step records
  the not-proven-on-exclusion outcome naming `board:stalled` and leaves the
  issue open; to prove the fix, the maintainer removes `board:stalled`
  (before or after the hand merge) and re-dispatches the proof. Removing
  the label stays the only way to clear a stall and re-admit the item
  (spec 057's labels contract, spec 100's readmission invariants); the
  prove step never clears it. (Option A, answered on #1231.)
- Q: When a directed run that the prove step dispatched fails because it
  could not read its target issue (FR-004), what proof outcome does the
  prove step record? → A: The same not-proven-on-exclusion outcome this
  spec adds, with the reason `unreadable` (not `failure`). The comment
  says the proof did not run and why, the fix is not blamed for a run that
  never exercised it, and SC-004 holds; the reason is named in FR-004,
  FR-005 and the amendment to spec 060's `proof-outcome-taxonomy.md`.
  (Option 1, answered on #1231.)
- Q: When a hand-merged stalled item's proof is aimed at the prove stage,
  which is exempt, should the directed prove run stand down on
  `board:stalled` or go ahead as today? → A: It goes ahead as today. The
  `board:stalled` stand-down in FR-005, the Edge Cases and the
  Clarifications applies to directed triage, review and readiness runs
  only. A directed prove run stays exempt (the first answer above), just as
  an ordinary prove never checks `board:stalled`, and spec 096's recovery
  contract is unchanged. (Option 1, answered on #1231.)

## User Scenarios & Testing *(mandatory)*

### User Story 1 - A directed triage never closes an excluded issue (Priority: P1)

The maintainer relies on the board loop never acting on an issue the
exclusion rule leaves out. When a directed triage run is dispatched at an
issue that the rule excludes, the run does not triage it: it reads nothing
into the issue, closes nothing, labels nothing, and says on the run why it
stood down.

**Why this priority**: This is the defect itself. Closing a self-managed
tracker silently breaks the stage that owns it (the precedent is the
auto-update tracker, closed as a duplicate on 2026-10-01), and nothing
turns red when it happens.

**Independent Test**: Dispatch a directed triage run at an open issue
carrying `auto-release:failed` (or exercise the same decision with a
fixture). The issue is still open with the same labels and no new
comments afterwards, and the run's summary names the exclusion reason.

**Acceptance Scenarios**:

1. **Given** an open issue carrying `auto-release:failed`, **When** a
   directed triage run is dispatched at it, **Then** the issue is left
   open, unlabelled and uncommented by triage, and the run records that it
   stood down because the issue is excluded, naming the reason.
2. **Given** an issue the exclusion rule admits, **When** a directed triage
   run is dispatched at it, **Then** triage runs exactly as it does today.
3. **Given** an issue that the duplicate re-admission carve-out re-admits
   (its only exclusion label is the duplicate disposition and its linked
   spec-request is closed), **When** a directed triage run is dispatched at
   it, **Then** it is treated as admitted, exactly as the select step
   would treat it.

---

### User Story 2 - A stood-down directed run never reads as a passed proof (Priority: P1)

The prove step dispatches a directed run to show a merged fix working, and
treats the directed run finishing successfully as proof. A directed run
that stood down because its issue is excluded did not exercise the fix,
so the prove step must record that it proved nothing, leave the issue
open, and say why, instead of closing the issue as proven.

**Why this priority**: Without it, User Story 1 turns a wrong close into a
wrong "proven": the stand-down concludes successfully, and the proof is
recorded on evidence that never ran. That is a silent wrong decision.

**Independent Test**: With a fixture where the directed run stood down on
exclusion, the prove step's recorded outcome is a named not-proven outcome,
the proving issue stays open, and the metrics record label names the
condition.

**Acceptance Scenarios**:

1. **Given** a merged fix whose directed proof run stood down on
   exclusion, **When** the prove step records its outcome, **Then** the
   issue stays open and the comment states, in words a maintainer can act
   on without opening the Actions tab, that the directed run did not act
   because the target issue is excluded, naming the reason.
2. **Given** a directed proof run that did act and succeeded, **When** the
   prove step records its outcome, **Then** the outcome is unchanged from
   today.

---

### User Story 3 - The rule is applied per stage, decided once (Priority: P2)

Each aimable stage (triage, review, readiness, prove) either consults the
exclusion rule on a directed run or is listed as exempt with its reason, in
one place the gates can read, so a later stage added to the aimable set has
to take a side.

**Why this priority**: Triage is the only aimable stage that closes an
issue today, but review and readiness also comment on the issue, so all
three honour the rule on a directed run; prove, including the stranded-proof
recovery path, is exempt because an ordinary prove never consults the rule
and admits its target by its own checks. A per-stage table stops the next
aimable stage from inheriting the gap.

**Independent Test**: A gate fails when an aimable stage is neither gated
on the exclusion rule for directed runs nor listed as exempt.

**Acceptance Scenarios**:

1. **Given** the aimable stage set, **When** the gate suite runs, **Then**
   every aimable stage is either exclusion-checked on a directed run or
   named as exempt with a reason.
2. **Given** a change that adds a stage to the aimable set without taking a
   side, **When** the gate suite runs, **Then** it fails naming that stage.
3. **Given** an excluded issue, **When** a directed review or readiness run
   is dispatched at it, **Then** the run stands down without commenting on,
   labelling or closing the issue and records the exclusion reason, as a
   directed triage run does.
4. **Given** the per-stage table, **When** it is read, **Then** prove is
   listed as exempt with the reason that an ordinary prove never consults
   the exclusion rule, and a directed prove run (including a stranded-proof
   recovery run) behaves exactly as today.

---

### Edge Cases

- The directed issue is closed when the directed run starts: it is
  excluded ("closed"), so the run stands down; the prove step records this
  as not proven, never as success.
- A maintainer hand-merges a stalled board item's PR and the proving
  issue still carries `board:stalled`: the issue is excluded ("stalled"),
  so a directed triage, review or readiness proof run stands down and the
  prove step records the not-proven-on-exclusion outcome naming
  `board:stalled` (FR-005). The maintainer removes `board:stalled` and
  re-dispatches the proof. When the proof is aimed at the prove stage, the
  directed prove run is exempt (FR-003) and goes ahead as today, without
  checking `board:stalled`.
- The issue's labels change between the dispatch and the directed run's
  start: the decision is made on the issue's live state when the directed
  run starts, not on the state the dispatcher saw.
- The issue cannot be read (API error, deleted issue): the directed run
  does not act and fails visibly; it never treats an unreadable issue as
  admitted. When the prove step dispatched that run, it records the
  not-proven-on-exclusion outcome with the reason `unreadable`, never
  `failure` (FR-005).
- The directed issue number names a pull request or is not a number: a
  directed triage, review or readiness run does not act and fails visibly;
  it never treats the input as an admitted issue. A directed prove run is
  exempt (FR-003) and handles a bad input exactly as today.
- A directed run carrying the recovery flag (stranded-proof recovery) is
  a directed prove run and is exempt with it (FR-003); it is not a separate
  path and gains no exclusion check of its own.
- A manual `workflow_dispatch` with the directed inputs filled in by a
  person is treated exactly like a pipeline-dispatched one: there is no
  override input.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: A directed board-loop run MUST decide whether its directed
  issue is excluded using the same exclusion rule the select step uses,
  including the duplicate re-admission carve-out; it MUST NOT carry a
  second copy of the rule.
- **FR-002**: A directed triage run whose directed issue is excluded MUST
  NOT triage, close, label or comment on that issue, and MUST record in
  the run's own summary that it stood down and the exclusion reason.
- **FR-003**: The stages that consult the exclusion rule on a directed run
  MUST be triage, review and readiness: an ordinary run reaches each of
  them only after the select step admits the issue, so a directed run of
  them, which skips select, MUST apply the same check. A directed review or
  readiness run whose directed issue is excluded MUST stand down exactly as
  FR-002 states for triage (no comment, label or close on that issue, and
  the stand-down and its reason recorded in the run's summary). Prove,
  including the stranded-proof recovery dispatch, MUST stay exempt: an
  ordinary prove never consults the exclusion rule and admits its target by
  its own checks (a merged `board:owned` PR, a loop marker, the
  closed-issue stop check), so exempting it keeps prove as it runs today
  and leaves spec 096's recovery contract unchanged. Every aimable stage
  MUST be listed, in the one per-stage table FR-008's gate reads, as
  exclusion-checked or as exempt with its reason; prove's row carries the
  reason above.
- **FR-004**: The exclusion decision MUST be made against the issue's live
  state when the directed run starts. An issue whose state cannot be read
  MUST be treated as not admitted, with the reason `unreadable`, and the
  run MUST fail visibly rather than act.
- **FR-005**: When a directed run dispatched by the prove step stood down
  because its issue is excluded, the prove step MUST NOT record the proof
  as passed and MUST NOT close the proving issue on that run's success. It
  MUST record a named not-proven outcome distinct from every existing
  outcome, leave the issue open, and state the exclusion reason on the
  issue (the attribution rule for directed runs still applies). This
  includes a proving issue that still carries `board:stalled` after a
  maintainer hand-merged the stalled item's PR: a directed triage, review
  or readiness run stands down, the outcome names `board:stalled` as the
  reason, and the comment tells the maintainer to remove `board:stalled`
  and re-dispatch the proof. Only those three aimed stages stand down; a
  directed prove run is exempt (FR-003) and goes ahead as today, as an
  ordinary prove does, never checking `board:stalled`.
  The prove step MUST NOT remove `board:stalled` or any other excluding
  label itself. When the directed run it dispatched failed because it
  could not read its target issue (FR-004), the prove step MUST record
  this same not-proven-on-exclusion outcome with the reason `unreadable`,
  not the `failure` outcome, so the comment states that the proof did not
  run and why and the fix is not blamed for a run that never exercised it.
- **FR-006**: The metrics record for a prove run whose directed run stood
  down on exclusion MUST carry a label naming that condition, distinct from
  the labels the existing proof outcomes use.
- **FR-007**: Ordinary (non-directed) runs MUST behave exactly as they do
  today; the select step's own exclusion behaviour is unchanged.
- **FR-008**: A gate MUST fail when an aimable stage is neither
  exclusion-checked on a directed run nor listed as exempt, and when a
  directed run's exclusion check is present but not the shared rule.
- **FR-009**: The directed-proof-run contract and the proof outcome
  taxonomy MUST be updated to state the per-stage exclusion decision and
  the new not-proven outcome, including its `unreadable` reason (the
  amendment to spec 060's `proof-outcome-taxonomy.md` names it), and
  `docs/reference.md` MUST be updated if it
  lists the directed-run behaviour or the outcome set.

### Key Entities

- **Directed run**: a board-loop dispatch aimed at one aimable stage and one
  caller-supplied issue (and, for prove, a PR); never passes through select.
- **Exclusion rule**: the board's single decision of which issues the loop
  never acts on, with its reason (closed, stalled, settled disposition,
  lifecycle label, self-managed tracker label), plus the duplicate
  re-admission carve-out.
- **Per-stage exclusion table**: for each aimable stage, whether a directed
  run of it honours the exclusion rule, or why it is exempt.
- **Not-proven-on-exclusion outcome**: the prove step's named outcome when
  the directed run it dispatched stood down because its target was
  excluded, or failed because its target could not be read (reason
  `unreadable`).

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: A directed triage, review or readiness run aimed at any issue
  the exclusion rule excludes changes that issue in zero ways (state, labels, comments) in
  100% of fixture cases covering every exclusion reason.
- **SC-002**: A directed run aimed at an admitted issue produces the same
  result as today in 100% of the existing directed-run fixtures.
- **SC-003**: No proving issue is closed as proven on a directed run that
  stood down on exclusion: 0 such closures across the fixture set.
- **SC-004**: A maintainer reading the proving issue can tell, from the
  comment alone, that the proof did not run and why, without opening the
  Actions tab.
- **SC-005**: Adding a new aimable stage without deciding its exclusion
  behaviour turns the gate suite red on the pull request that adds it.

## Assumptions

- The exclusion rule itself (which labels and states exclude an issue) is
  not changed by this feature; only where it is consulted.
- The directed inputs stay internal-use; no override input is added for a
  person who wants to force a directed run at an excluded issue. A person
  who needs that removes the excluding label first. The named case is a
  hand-merged stalled board item: the maintainer removes `board:stalled`
  (before or after the hand merge) and re-dispatches the proof; that
  removal is already the sole re-admission path for a stalled item (spec
  057, spec 100), so the proof gains no second way to clear it.
- Line-born merges (Maintenance backlog line items) are already never
  re-driven by a directed run (spec 121) and stay that way; this feature
  does not change that path.
- The prove step's own early stop on a closed proving issue stays in
  place; FR-005 covers the window where the issue becomes excluded after
  that check but before the directed run starts (FR-004 decides on the issue's state at that moment, so a change after it is not seen).
- The new outcome is added to the proof outcome taxonomy as a new row
  rather than folded into an existing one (for example `no-target`),
  because the maintainer's next action differs: `no-target` points at the
  mechanism's reach, this one points at the target issue's state.

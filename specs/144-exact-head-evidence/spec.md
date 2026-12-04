# Feature Specification: Readiness and the Merge Audit Read Only Evidence for the Exact Head

**Feature Branch**: `144-exact-head-evidence`

**Created**: 2026-12-04

**Status**: Draft

**Input**: User description: "Readiness and the merge audit read only evidence for the exact head (#1503). The board loop merges its own fix PRs, and spec 125's merge-evidence audit is meant to say which merges had evidence. Four open proposals show ways either can report 'reviewed' or 'ready' for a commit nothing reviewed, with no error. They share one rule: a readiness verdict or an audit condition counts only evidence recorded for the exact head being judged. Carries #1473 (readiness never compares the head it reports ready with the head the last converged review covered), #1459 (a dispatch of the gate-suite workflow on a non-default branch leaves a SKIPPED `lint` aggregate check, which readiness reads as green), #1471 (the review job checks the round budget only when findings remain, so converging re-reviews past the budget are unbounded), #1495 (a directed review that converges writes a readiness marker without a not-ready record, clearing a durable not-ready hold). #1458 (no merge-evidence audit condition for the decided-alert register) is a separate fix PR, not part of this spec. Out of scope: making the merge-evidence verdict a required check."

## Background

The board loop reviews, readies and merges its own fix pull requests. Two
things report on that work: the **readiness verdict** (is this PR ready to
merge now?) and the **merge-evidence audit** (spec 125: did this merge have
the evidence it needed?). Both are meant to answer a question about one
commit — the PR's head at the moment of judgement. Four known defects let
either report "reviewed" or "ready" for a head that no review, no gate run
or no hold-clearing decision actually covered, and none of them produces an
error, a red check or an "unreadable" result. This spec closes all four
under one rule.

**The rule**: a readiness verdict, and each merge-evidence audit condition,
counts only evidence that was recorded for the exact head commit being
judged. Evidence for any other commit — an earlier head, a later head, or no
identifiable commit — does not count, and its absence is reported, never
silently treated as satisfied.

## Clarifications

### Session 2026-12-04

- Q: For #1459, should the fix stop reading a skipped aggregate as green,
  stop an off-default dispatch from creating a skipped aggregate at all, or
  both? → A: Stop reading a SKIPPED `lint` aggregate as green only; the
  gate-suite workflow is left unchanged (the live contract
  `specs/129-parallel-pr-lint/contracts/lint-workflow-layout.md` item 9
  skips the aggregate on purpose). SKIPPED entries for a head are passed
  over: the newest non-SKIPPED aggregate entry for that head decides the
  gate-suite condition, so an off-default dispatch after a real run does
  not turn readiness falsely not-ready.
- Q: For #1471, does a converged re-review past the budget stall the PR, or
  does convergence end the round count? → A: The budget is a hard cap. Past
  the budget the PR stalls and is handed off to a person, converged or not;
  a person resumes it manually and the budget is not reset (precedent: spec
  093 SC-009, the #717 answer, and the spec 123 Q2 decision on #890).
- Q: For #1495, may a converged directed review ever clear a durable
  not-ready hold, or may only a person clear it? → A: A directed review may
  clear only self-clearing not-ready records. A durable hold lifts only when
  the head moves or a person clears it; a directed review never changes
  hold state (precedent: spec 093 FR-004(b) and its directed-proof
  contract — a directed run leaves "no record, no count and no handover").

### Session 2026-12-04 (round 2)

- Q: After a budget-spent stall a person resumes, should the PR get a fresh
  round budget (live clause 2b), one more review round, or no review at
  all? → A: Keep resume-recovery.md clause 2b: a person's resume starts a
  fresh round budget. FR-007's hard cap applies to the rounds the loop
  starts on its own. This supersedes the round-1 note above that the budget
  is not reset on a manual resume (consistent with spec 100 FR-009 and the
  #885 decision: a person who removes `board:stalled` gets a fresh budget).
- Q: Should FR-004 only pass over SKIPPED entries and keep
  latest_per_check's per-run rule for the rest, or let the newest
  non-SKIPPED entry across runs decide? → A: Pass over SKIPPED entries
  only; the remaining aggregate entries are read under the existing
  per-run `latest_per_check` rule, so a later run can never mask an
  earlier run's failure. This supersedes the round-1 note above that the
  newest non-SKIPPED entry across runs decides.
- Q: When readiness is not-ready because the head differs from the
  reviewed head, what happens next? → A: The item is routed back to review
  at round + 1, as resume clause 0.5b does for a moved head. New commits no
  review covered need a review, not a hold.
- Q: Does "readiness marker" in FR-008 mean a judged-ready (awaiting-merge)
  record or the loop's readiness-step item marker? → A: The loop's
  readiness-step item marker. FR-008 forbids any path writing one that
  drops an unresolved durable not-ready record (the #1495 defect).
- Q: Are directed reviews checked against and counted toward the hard
  round budget? → A: Directed reviews are exempt from the count, and they
  MUST NOT write a marker that changes the round count, so SC-003 stays
  measurable. Directed reviews do not change hold state.
- Q: On a PR under a durable hold, should a converged directed review write
  no marker at all, or write its marker carrying the hold's record
  unchanged? → A: Write the converged marker carrying the existing
  `nr_head_sha` / `nr_class` / `nr_count` unchanged, so the hold survives
  (spec 093's carry rule); it never clears the hold.
- Which action clears a durable hold by hand, and whose account counts, is
  left to the plan stage.

### Session 2026-12-04 (round 3)

- Q: When a person removes `board:stalled` from a not-ready handover
  (resume clause 0.5a, head moved), does the PR get a fresh round budget
  like clause 2b, or keep round + 1 under the hard cap? → A: A fresh round
  budget. Every resume a person makes by removing `board:stalled` starts a
  fresh round budget, clause 0.5a included, so one label removal always
  buys a review. This feature amends resume-recovery.md clause 0.5a's
  "round + 1" accordingly (FR-007).
- Folded review finding: in US2 scenario 5, a cancelled entry that
  `latest_per_check` sets aside (a later non-skipped run of the same job
  ran) does not make the gate-suite condition unmet; only entries
  `latest_per_check` keeps count (FR-004).
- Folded review finding: the audit's judged head is the PR's last head
  before the merge (spec 125's `last_head`), never the squash commit on
  `main`; FR-003, SC-002 and US1 scenario 4 compare against it.

### Session 2026-12-04 (round 4)

- Q: Should FR-004's rule (a SKIPPED `lint` aggregate is never green)
  apply through the shared gate-suite reader to every caller, including
  the lifecycle merge gate, or only to board readiness and the audit?
  → A: Every caller. `board_readiness.gate_suite_green` is the single
  reader that `lifecycle_readiness` and `lifecycle_merge_preconditions`
  (the final-PR merge gate) already call, and shared logic has exactly one
  home, so the fix changes that one reader and never forks a board-only
  copy. The lifecycle merge gate has the same silent false-green from an
  off-default dispatch's SKIPPED aggregate (#1459), so it stops reading it
  as green too. Each caller's existing behaviour for an aggregate that has
  not reported (`gate_suite_pending`) is unchanged (FR-004, US2
  scenario 8).
- Folded review finding: a durable hold lifts when the live head
  **differs from** the head it was recorded for (spec 093's
  `not_ready_head_moved` rule), not only when it "moves past" it, so a
  force-pushed head that is not a descendant also lifts the hold (FR-009,
  Edge Cases).

## User Scenarios & Testing *(mandatory)*

### User Story 1 - A push after the last converged review is never reported ready (Priority: P1)

The owner relies on "ready" meaning "the code being merged is the code that
was reviewed". Today a commit pushed between the last converged review and
the readiness check is reported ready even though no review saw it (#1473).

**Why this priority**: It is the most direct way for unreviewed code to be
merged by the loop, and it underlies every later step that lets code decide
a merge.

**Independent Test**: Take a PR whose last converged review covered head A,
push head B, run the readiness evaluation, and confirm it reports not-ready
naming the head mismatch; the merge-evidence audit of a merge of B reports
the review condition unmet.

**Acceptance Scenarios**:

1. **Given** a PR whose last converged review covered head A and whose
   current head is A, with every other condition met, **When** readiness is
   evaluated, **Then** it reports ready.
2. **Given** a PR whose last converged review covered head A and whose
   current head is B (B ≠ A), **When** readiness is evaluated, **Then** it
   reports not-ready, the reason names both A and B, and the item is
   routed back to review at round + 1 (not held).
3. **Given** a PR with no converged review recorded against any identifiable
   head, **When** readiness is evaluated, **Then** it reports not-ready
   (absence of a reviewed head is never read as a match).
4. **Given** a merge whose judged head (the PR's last head before the
   merge, not the squash commit) differs from the head the last
   converged review covered, **When** the merge-evidence audit runs,
   **Then** the review condition for that merge is reported unmet.

---

### User Story 2 - A skipped gate-suite aggregate is not read as a green gate suite (Priority: P1)

A dispatch of the gate-suite workflow on a non-default branch can leave the
`lint` aggregate check in a SKIPPED state on the PR's head. Readiness today
reads SKIPPED as green, so a head whose gate suite never ran is reported as
having a green gate suite (#1459).

**Why this priority**: A gate suite that did not run is the same as no
evidence; reading it as green bypasses every gate silently.

**Independent Test**: Build a check rollup for a head where the only gate
suite aggregate entry is SKIPPED, evaluate readiness and audit the merge,
and confirm neither reports the gate suite green.

**Acceptance Scenarios**:

1. **Given** a head whose gate-suite aggregate results are all SKIPPED (or
   that has none), **When** readiness
   is evaluated, **Then** the gate-suite condition is unmet and the verdict
   is not-ready.
2. **Given** the same head, **When** the merge-evidence audit evaluates the
   gate-suite condition for a merge of it, **Then** the condition is
   reported unmet.
3. **Given** a head with a SKIPPED aggregate from an off-default dispatch
   and a later successful aggregate from the PR's own run, **When**
   readiness is evaluated, **Then** the gate-suite condition is met.
4. **Given** a head with a successful aggregate from the PR's own run and a
   later SKIPPED aggregate from an off-default dispatch, **When** readiness
   is evaluated, **Then** the SKIPPED entry is passed over, the success is
   the only remaining entry, and the gate-suite condition is met.
5. **Given** a head where any remaining (non-SKIPPED, not superseded within
   its own run, not set aside by the existing `latest_per_check` rule) aggregate result is a failure, cancelled or pending,
   **When** readiness is evaluated, **Then** the gate-suite condition is
   unmet, whatever SKIPPED entries follow it. A cancelled entry that
   `latest_per_check` sets aside (a later non-skipped run of the same job
   ran) does not make the condition unmet; only the entries
   `latest_per_check` keeps count.
6. **Given** a head with a failed aggregate from one run and a later
   successful aggregate from a different run, **When** readiness is
   evaluated, **Then** the gate-suite condition is unmet: under the
   per-run `latest_per_check` rule a later run never masks an earlier
   run's failure.
7. **Given** an off-default dispatch of the gate-suite workflow, **When** it
   runs, **Then** it behaves exactly as today (it may still leave a SKIPPED
   aggregate); this feature does not change the gate-suite workflow.
8. **Given** a lifecycle final PR whose only `lint` aggregate entry for its
   head is SKIPPED, **When** the lifecycle merge gate
   (`lifecycle_merge_preconditions`) or `lifecycle_readiness` evaluates it,
   **Then** the gate-suite condition is unmet and the PR is not mergeable;
   a head whose aggregate has not yet reported is handled as today
   (`gate_suite_pending`).

---

### User Story 3 - Review rounds stay bounded whether or not a round converges (Priority: P2)

Each PR has a review round budget. Today the budget is checked only when a
review leaves findings open, so re-reviews that keep converging can run past
the budget without limit (#1471).

**Why this priority**: An unbounded loop spends the shared usage window and
can keep producing fresh "converged" evidence for heads the budget meant to
stop at; it is a cost and an evidence-integrity concern but does not by
itself merge unreviewed code.

**Independent Test**: Drive a PR to its round budget with every round
converging, request one more review, and confirm the budget outcome applies
exactly as specified below.

**Acceptance Scenarios**:

1. **Given** a PR that has used fewer rounds than its budget, **When** a
   re-review converges, **Then** the round is counted and the review
   proceeds as today.
2. **Given** a PR that has used its full round budget, **When** another
   review is requested, **Then** the budget is checked whether or not the
   previous round converged, no further review round runs, and the PR
   stalls and is handed off to a person — converged or not. The stall and
   hand-off are recorded on the PR.
3. **Given** any PR, **When** its review rounds are counted, **Then** the
   count is the same regardless of whether earlier rounds converged or left
   findings.
4. **Given** a PR stalled at its round budget, **When** a person resumes it
   (resume-recovery.md clause 2b), **Then** the PR starts a fresh round
   budget; the hard cap applies again to the rounds the loop starts on its
   own after the resume.
5. **Given** any PR, **When** a directed review runs on it, converged or
   not, **Then** it is not counted toward the round budget and writes no
   marker that changes the round count.
6. **Given** a PR handed over not-ready whose head then moved, **When** a
   person removes `board:stalled` (resume-recovery.md clause 0.5a),
   **Then** the PR starts a fresh round budget, as in scenario 4, so the
   resume always buys a review; clause 0.5a no longer resumes at
   round + 1 under the old budget.

---

### User Story 4 - A durable not-ready hold is cleared only by an allowed actor for the exact head (Priority: P2)

A durable not-ready hold records that a PR must not be readied until
something changes. Today a directed review that converges writes its marker without
the hold's not-ready record, which silently clears the durable hold
(#1495).

**Why this priority**: A hold that can be cleared by an unintended path
gives no protection; but it applies only to PRs already under a hold.

**Independent Test**: Put a PR under a durable not-ready hold, run a
directed review that converges, and confirm the hold is unchanged (the
directed review's converged marker carries the hold's record unchanged);
then move the head or have a person clear
the hold, and confirm the clearing is recorded against the exact head.

**Acceptance Scenarios**:

1. **Given** a PR under a durable not-ready hold, **When** a directed review
   converges, **Then** it writes its converged marker carrying the
   existing `nr_head_sha`, `nr_class` and `nr_count` unchanged (spec 093's
   carry rule), so the hold is unchanged; the directed run adds no new
   not-ready record, no round count and no handover.
2. **Given** a PR with only a self-clearing not-ready record, **When** a
   directed review converges on the same head, **Then** the self-clearing
   record may be cleared as today.
3. **Given** a PR under a durable not-ready hold recorded for head A,
   **When** the head moves to B, or a person clears the hold for A, **Then**
   the hold no longer blocks readiness, and the clearing is recorded with
   who or what cleared it and the exact head.
4. **Given** a PR under a durable not-ready hold, **When** any path writes
   the loop's readiness-step item marker, **Then** that path either carries
   the unresolved durable not-ready record forward or records how the hold
   was resolved for that exact head — no path writes a readiness-step item
   marker that drops an unresolved durable not-ready record.
5. **Given** a hold that a person cleared for head A, **When** the head
   moves to B, **Then** that clearing is a record for A only; any not-ready
   record later made for B is judged on its own and is not cleared by the
   record for A.

---

### Edge Cases

- The head moves while readiness is being evaluated: the verdict is computed
  against one head read once, and the reviewed head, the check results and
  the hold state are all compared to that same head.
- The reviewed-head record is present but malformed or names no commit:
  treated as no reviewed head (not-ready, reason stated), never as a match.
- A head rewritten by force-push to a commit with the same tree as the
  reviewed one: a different commit is a different head; it does not match.
- A durable hold recorded for head A when the head is force-pushed to a
  commit that is not a descendant of A: the live head differs from A, so
  the hold lifts (spec 093's `not_ready_head_moved` rule); the hold lifts
  on any difference, not only on a head that moves past A.
- More than one gate-suite aggregate result exists for the head (re-runs,
  dispatches): SKIPPED results are passed over and the rest are read under
  the per-run `latest_per_check` rule (a re-run attempt supersedes an
  earlier attempt of the same run; a later run never masks an earlier
  run's failure); a head with only SKIPPED results has an unmet gate-suite
  condition.
- A merge made before this feature ships is audited: the audit applies the
  same exact-head rule and reports any condition it cannot tie to the
  judged head (the PR's last head before the merge) as unmet or unreadable, never as met.
- A merge whose PR has no recorded review rounds at all: the review
  condition is unmet, not vacuously satisfied.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: The readiness verdict MUST compare the PR's current head with
  the head the last converged review covered, and MUST report not-ready
  when they differ or when no reviewed head can be identified. When they
  differ, or when no reviewed head can be identified (spec 100's safe
  default: no converged head reads as moved), the item MUST be routed back
  to review at round + 1 (as resume
  clause 0.5b does for a moved head), not held.
- **FR-002**: A not-ready verdict caused by FR-001 MUST state the current
  head and the reviewed head (or that none was found) in its reason.
- **FR-003**: For a board-loop fix merge (spec 125 kind `board-fix`), the merge-evidence audit's review condition MUST be met only
  when the last converged review covered exactly the audit's judged head:
  the PR's last head before the merge (spec 125's `last_head`), never the
  squash commit on `main`.
- **FR-004**: Neither readiness nor the merge-evidence audit MUST treat a
  SKIPPED gate-suite aggregate result as a green gate suite. SKIPPED
  entries for the judged head MUST be passed over; the remaining
  aggregate entries MUST be read under the existing per-run
  `latest_per_check` rule, so a later run never masks an earlier run's
  failure. A head with no non-SKIPPED entry has an unmet gate-suite
  condition. The rule MUST be implemented once, in the shared gate-suite
  reader (`board_readiness.gate_suite_green`), and so MUST apply to every
  caller of that reader: board readiness, the merge-evidence audit,
  `lifecycle_readiness` and the lifecycle merge gate
  (`lifecycle_merge_preconditions`); no caller MUST keep or fork a copy
  that reads SKIPPED as green. Each caller's existing handling of an
  aggregate that has not reported (`gate_suite_pending`) MUST be
  unchanged.
- **FR-005**: This feature MUST NOT change the gate-suite workflow: an
  off-default-branch dispatch may still produce a SKIPPED aggregate (the
  live contract `specs/129-parallel-pr-lint/contracts/lint-workflow-layout.md`
  item 9), and only the reading of that result changes (FR-004).
- **FR-006**: The review job MUST check the round budget before every
  review round, whether or not the previous round converged.
- **FR-007**: The round budget MUST be a hard cap on the rounds the loop
  starts on its own: a review the loop requests past it MUST NOT run,
  whether or not the previous round converged; the PR MUST stall and be
  handed off to a person, and the stall MUST be recorded on the PR. Every
  resume a person makes by removing `board:stalled` MUST start a fresh
  round budget (resume-recovery.md clause 2b, spec 100 FR-009), including
  a resume of a not-ready handover whose head moved (clause 0.5a); this
  feature amends clause 0.5a's "round + 1" to a fresh budget, so one label
  removal always buys a review.
- **FR-008**: No path MUST write the loop's readiness-step item marker in a
  way that drops an unresolved durable not-ready record; a path that
  resolves the hold MUST record the resolution, who or what resolved it,
  and the exact head it applies to.
- **FR-009**: A directed review MUST NOT resolve or otherwise change a
  durable not-ready hold, converged or not; it may clear only self-clearing
  not-ready records. On a PR under a durable hold, a converged directed
  review MUST write its converged marker carrying the existing
  `nr_head_sha`, `nr_class` and `nr_count` unchanged (spec 093's carry
  rule). A durable hold MUST lift only when the PR's live head differs
  from the head it was recorded for (spec 093's `not_ready_head_moved`
  rule — a force-pushed head that is not a descendant also lifts it), or
  when a person clears it.
- **FR-014**: Directed reviews MUST be exempt from the round budget count,
  and MUST NOT write a marker that changes the round count.
- **FR-010**: Every condition the readiness verdict and the merge-evidence
  audit evaluate MUST be tied to the single head read for that evaluation;
  evidence recorded for any other commit MUST NOT satisfy a condition.
- **FR-011**: When evidence for a condition is missing or cannot be tied to
  the judged head, the result MUST say so (unmet or unreadable with a
  stated reason); it MUST NOT be silently treated as met.
- **FR-012**: Each of the four defects (#1473, #1459, #1471, #1495) MUST
  have at least one automated check that fails on the behaviour before this
  feature and passes after it.
- **FR-013**: The decided-alert-register audit condition (#1458) and making
  the merge-evidence verdict a required check are out of scope; this
  feature MUST NOT change either.

### Key Entities

- **Judged head**: the single PR head commit read once at the start of a
  readiness evaluation, or, for an audit, the pull request's last head before the merge (spec 125's `last_head`, never the squash commit on `main`); every condition
  is evaluated against it.
- **Reviewed head**: the head commit recorded by the loop's newest review
  verdict for the PR, when that verdict is a converged one (spec 100's
  reviewed-head determination,
  `specs/100-stalled-item-re-admission/contracts/reviewed-head-determination.md`);
  a newer budget-spent or inconclusive verdict leaves no reviewed head.
- **Gate-suite aggregate result**: the `lint` aggregate check result of the
  gate-suite workflow for a given commit, with its state (success, failure,
  skipped, cancelled, pending).
- **Review round budget**: the maximum number of review rounds a PR may
  receive, and the count of rounds used so far.
- **Durable not-ready hold**: a recorded verdict that a PR must not be
  readied until it is resolved; carries the head it was recorded for.
- **Readiness marker**: the loop's readiness-step item marker, naming the
  head it was written for and carrying any unresolved not-ready record.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: In a replay of the four defect scenarios (#1473, #1459,
  #1471, #1495), 0 of 4 produce a "ready" verdict or a "met" audit
  condition for a head no qualifying evidence covered; before this feature,
  4 of 4 do.
- **SC-002**: For every PR the board loop merges after this feature ships,
  the readiness marker, the last converged review and the green gate-suite
  result all name the same commit as the PR's last head before the merge
  (spec 125's `last_head`, not the squash commit) (100% of merges).
- **SC-003**: No PR receives more loop-started review rounds than its
  budget allows between a person's resumes (a hard cap, converged or not;
  directed reviews are not counted), measured across all board-loop PRs
  for 30 days after release.
- **SC-004**: Every readiness or audit result that is not met states which
  evidence was missing or for which head it was recorded, so a reader can
  identify the cause without re-running anything (100% of not-ready /
  unmet results).
- **SC-005**: Re-auditing the merges the existing merge-evidence audit
  corpus covers produces no newly "met" condition; any change is from met
  to unmet or unreadable.

## Assumptions

- The PR head commit identifier is the unit of identity: two different
  commits are different heads even if their contents match.
- The review job already records, or can record, the head each converged
  review covered; this feature uses that record rather than inferring it.
- The existing self-clearing versus durable classification of not-ready
  records (spec 093) is kept; this feature only adds the exact-head rule and
  the hold-clearing rule to it.
- The #1458 decided-alert-register audit condition ships as its own fix PR
  and is not a dependency of this feature.
- Making the merge-evidence verdict a required check is filed separately
  and depends on this feature, not the reverse.
- The `docs/reference.md` entries for readiness, the review round budget
  and the merge-evidence audit are updated wherever their documented
  behaviour changes.
- Which action clears a durable hold by hand, and whose account counts as
  "a person", is decided at the plan stage.
- `resume-recovery.md` clause 0.5a is amended so a person's resume of a
  not-ready handover starts a fresh round budget, as clause 2b does
  (FR-007).

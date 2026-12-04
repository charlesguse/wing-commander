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
   reports not-ready, and the reason names both A and B.
3. **Given** a PR with no converged review recorded against any identifiable
   head, **When** readiness is evaluated, **Then** it reports not-ready
   (absence of a reviewed head is never read as a match).
4. **Given** a merge whose merged head differs from the head the last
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

1. **Given** a head whose newest gate-suite aggregate result is SKIPPED and
   no successful aggregate result exists for that head, **When** readiness
   is evaluated, **Then** the gate-suite condition is unmet and the verdict
   is not-ready.
2. **Given** the same head, **When** the merge-evidence audit evaluates the
   gate-suite condition for a merge of it, **Then** the condition is
   reported unmet.
3. **Given** a head with a SKIPPED aggregate from an off-default dispatch
   and a later successful aggregate from the PR's own run, **When**
   readiness is evaluated, **Then** the gate-suite condition is met.
4. Behaviour for the off-default dispatch itself is
   [NEEDS CLARIFICATION: For #1459, should the fix stop reading a skipped aggregate as green, stop an off-default dispatch from creating a skipped aggregate at all, or both?]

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
   previous round converged, and the outcome is
   [NEEDS CLARIFICATION: For #1471, does a converged re-review past the budget stall the PR (budget is a hard cap), or does convergence end the round count (a converged head resets or closes the budget)?]
3. **Given** any PR, **When** its review rounds are counted, **Then** the
   count is the same regardless of whether earlier rounds converged or left
   findings.

---

### User Story 4 - A durable not-ready hold is cleared only by an allowed actor for the exact head (Priority: P2)

A durable not-ready hold records that a PR must not be readied until
something changes. Today a directed review that converges writes a readiness
marker without a matching not-ready record, which silently clears the
durable hold (#1495).

**Why this priority**: A hold that can be cleared by an unintended path
gives no protection; but it applies only to PRs already under a hold.

**Independent Test**: Put a PR under a durable not-ready hold, run a
directed review that converges, and confirm the hold's state afterwards
matches the rule chosen below and that any clearing is recorded against the
exact head.

**Acceptance Scenarios**:

1. **Given** a PR under a durable not-ready hold, **When** a directed review
   converges, **Then** the hold is
   [NEEDS CLARIFICATION: For #1495, may a converged directed review ever clear a durable not-ready hold (and if so for which head), or may only a person clear it?]
2. **Given** a PR under a durable not-ready hold, **When** any path writes a
   readiness marker, **Then** that path either also records how the hold
   was resolved for that exact head, or it does not write the marker — a
   readiness marker never appears beside an unresolved durable hold.
3. **Given** a hold that was cleared for head A, **When** the head moves to
   B, **Then** the clearing does not carry over to B unless the chosen rule
   above says otherwise and the record names B.

---

### Edge Cases

- The head moves while readiness is being evaluated: the verdict is computed
  against one head read once, and the reviewed head, the check results and
  the hold state are all compared to that same head.
- The reviewed-head record is present but malformed or names no commit:
  treated as no reviewed head (not-ready, reason stated), never as a match.
- A head rewritten by force-push to a commit with the same tree as the
  reviewed one: a different commit is a different head; it does not match.
- More than one gate-suite aggregate result exists for the head (re-runs,
  dispatches): only the newest result for that head counts, and a SKIPPED
  newest result is not green (subject to the #1459 answer for how an
  earlier SUCCESS is weighed).
- A merge made before this feature ships is audited: the audit applies the
  same exact-head rule and reports any condition it cannot tie to the
  merged head as unmet or unreadable, never as met.
- A merge whose PR has no recorded review rounds at all: the review
  condition is unmet, not vacuously satisfied.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: The readiness verdict MUST compare the PR's current head with
  the head the last converged review covered, and MUST report not-ready
  when they differ or when no reviewed head can be identified.
- **FR-002**: A not-ready verdict caused by FR-001 MUST state the current
  head and the reviewed head (or that none was found) in its reason.
- **FR-003**: The merge-evidence audit's review condition MUST be met only
  when the last converged review covered exactly the merged head.
- **FR-004**: Neither readiness nor the merge-evidence audit MUST treat a
  SKIPPED gate-suite aggregate result as a green gate suite; a head whose
  only or newest aggregate result is SKIPPED has an unmet gate-suite
  condition.
- **FR-005**: The handling of off-default-branch dispatches that produce a
  SKIPPED aggregate MUST follow the answer to the #1459 clarification
  (User Story 2, scenario 4).
- **FR-006**: The review job MUST check the round budget before every
  review round, whether or not the previous round converged.
- **FR-007**: A review requested past the round budget MUST have the outcome
  chosen in the #1471 clarification (User Story 3, scenario 2), and that
  outcome MUST be recorded on the PR.
- **FR-008**: No path MUST write a readiness marker for a PR that has an
  unresolved durable not-ready hold; a path that resolves the hold MUST
  record the resolution, who or what resolved it, and the exact head it
  applies to.
- **FR-009**: Whether a converged directed review may resolve a durable
  not-ready hold MUST follow the answer to the #1495 clarification (User
  Story 4, scenario 1).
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
  readiness evaluation, or the merged commit for an audit; every condition
  is evaluated against it.
- **Reviewed head**: the head commit the last converged review covered, as
  recorded by the review job.
- **Gate-suite aggregate result**: the `lint` aggregate check result of the
  gate-suite workflow for a given commit, with its state (success, failure,
  skipped, cancelled, pending).
- **Review round budget**: the maximum number of review rounds a PR may
  receive, and the count of rounds used so far.
- **Durable not-ready hold**: a recorded verdict that a PR must not be
  readied until it is resolved; carries the head it was recorded for.
- **Readiness marker**: the record that a PR was judged ready, naming the
  head it was judged ready at.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: In a replay of the four defect scenarios (#1473, #1459,
  #1471, #1495), 0 of 4 produce a "ready" verdict or a "met" audit
  condition for a head no qualifying evidence covered; before this feature,
  4 of 4 do.
- **SC-002**: For every PR the board loop merges after this feature ships,
  the readiness marker, the last converged review and the green gate-suite
  result all name the same commit as the merged head (100% of merges).
- **SC-003**: No PR receives more review rounds than its budget allows
  under the rule chosen for #1471, measured across all board-loop PRs for
  30 days after release.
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

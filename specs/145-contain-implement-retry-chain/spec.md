# Feature Specification: Contain Implement's Retry Chain

**Feature Branch**: `spec-draft/145-contain-implement-retry-chain`

**Created**: 2026-12-04

**Status**: Draft

**Input**: User description: "Contain implement's retry chain (#1504). Spec 095 (#737, PR #990) moved implement's main gate-suite run into a credential-free job after the agent, and deferred the retry leg because containing it means moving the whole retry chain into its own job. The deferral is waived in `EXEMPT_GATE_SUITE_SITES` citing #1464. Carries #1464, #1465, #1368, #1467 and #1371. Goal: no step that runs code an agent wrote holds a write token, on the retry leg as on the main leg, and the waiver in `EXEMPT_GATE_SUITE_SITES` is removed."

## Context

Spec 095 (agent-code credential containment) established the rule that code an
agent wrote runs only where no write credential is reachable. It moved the
implement stage's main gate-suite run into a credential-free job that runs
after the agent and hands its verdict to a later job. It deferred the
escalation-retry leg: the retry chain (retry agent, retry gate suite, retry
verdict) still runs inside the implement job that holds the App token, and the
deferral is recorded as the single entry in `EXEMPT_GATE_SUITE_SITES`.

Five open proposals are pieces of that same chain. This spec carries them as
one feature:

- **#1464** — contain the escalation-retry gate-suite site.
- **#1465** — the implement agent and the pr-conversation `act` agent still run
  their own push; the implement agent can run the gate suite with the token in
  its environment; non-push git calls made after an agent ran are not hardened
  (spec 095 FR-015).
- **#1368** — the retry-leg gate suite has no time budget of its own, and a
  step timeout is recorded as `skipped` rather than as a named timeout.
- **#1467** — spec 095's gate-suite jobs have no concurrency, lifecycle or
  guard checks of their own, and the review-fixup publish job does not
  re-check the kill switch.
- **#1371** — when a gate-suite prerequisite is missing, implement leaves the
  gate-run tasks unchecked every cycle instead of failing or escalating once.

## Clarifications

### Session 2026-12-04

- Q: Does the agent's own push move to a post-agent job, or stay in the
  agent's step with a narrowed grant? → A: Move it to a separate post-agent
  job that publishes the agent's commits (precedent: spec 095 / #737 Q1 B,
  Q2 A; only option meeting "no step that runs code an agent wrote holds a
  write token").
- Q: Is the retry-leg budget a fixed limit of its own, or a share of one
  budget with the main leg? → A: A fixed limit of its own, with a named
  timeout outcome (precedent: spec 133 FR-007 / research D6).
- Q: Does a missing gate prerequisite fail the cycle outright, or escalate
  once and stop further cycles? → A: Escalate once to the owner and stop
  further implement cycles for that lifecycle; a manual dispatch clears the
  stop (precedent: spec 123 Q2 a, spec 117 Q1 c).

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Retry-leg gate suite runs without a write credential (Priority: P1)

As the repository owner, I want the gate suite that implement runs on its
escalation-retry leg to run where no write token, private key or id-token is
reachable, exactly as the main leg already does, so that code a retry agent
wrote cannot use the pipeline's credentials, and the recorded waiver for that
site can be deleted.

**Why this priority**: This is the stated goal of the feature and the open
security exemption. Every other story is hardening around it.

**Independent Test**: Run the credential-containment gate against the shipped
workflows with `EXEMPT_GATE_SUITE_SITES` empty; it passes. Drive an implement
cycle that escalates to the retry leg and confirm from the run that the retry
gate suite ran in a job with no write credential and its verdict was read by a
later job.

**Acceptance Scenarios**:

1. **Given** an implement cycle whose first pass fails the gate suite and
   escalates, **When** the retry agent finishes, **Then** the retry gate suite
   runs in a job that holds no App token, App private key, scratch-repository
   token or id-token, and the job that publishes the retry result reads its
   verdict rather than re-running the suite.
2. **Given** the shipped workflows, **When** the credential-containment gate
   runs, **Then** `EXEMPT_GATE_SUITE_SITES` contains no entry and the gate
   passes.
3. **Given** a change that moves a gate-suite run back into a job holding a
   write credential, on either leg, **When** the gate runs, **Then** it fails
   naming that step.

---

### User Story 2 - Agents do not push for themselves (Priority: P1)

As the repository owner, I want neither the implement agent nor the
pr-conversation `act` agent to hold a credential that lets it push, and I want
any git call the workflow makes after an agent ran to be hardened against
configuration or hooks the agent left behind, so that agent-written code
cannot reach a write credential through git.

**Why this priority**: The agent's own push is the remaining path by which
agent-controlled execution holds a write grant; without closing it, removing
the gate-suite waiver alone does not meet the goal.

**Independent Test**: Inspect the shipped implement and pr-conversation
workflows: no agent step's environment or git configuration carries a write
token, and every git call after an agent step is hardened. Drive one implement
cycle and one `act` command and confirm the commits reached the branch.

**Acceptance Scenarios**:

1. **Given** an implement cycle, **When** the agent runs, **Then** the
   push that publishes the agent's commits is performed by a separate
   post-agent job that holds no App token while any agent-written code runs
   (as the board loop's fix-agent does); the agent's own step holds no
   credential that can push, narrowed or otherwise.
2. **Given** a pr-conversation `act` command, **When** its agent runs, **Then**
   the same rule as scenario 1 applies.
3. **Given** the implement agent's environment, **When** the agent invokes the
   gate suite itself, **Then** no write token is present in that environment.
4. **Given** any git command the workflow runs after an agent step in the same
   job (fetch, rev-parse, diff, log, status and similar, not only push),
   **When** it runs, **Then** it ignores repository-local hooks and
   configuration the agent could have written, and a gate fails if such a call
   is added unhardened.

---

### User Story 3 - Retry-leg suite has its own budget and a named timeout (Priority: P2)

As the repository owner, I want the retry-leg gate suite to have a time budget
of its own and, when it runs out, to report a named timeout outcome, so that I
can tell a slow suite from a skipped one.

**Why this priority**: Today a timeout is recorded as `skipped`, which reads as
"nothing to check" and can hide a real failure. It is a wrong reading, not a
crash.

**Independent Test**: Force the retry-leg suite past its budget in a harness
and confirm the recorded outcome is the named timeout value and the cycle does
not report the suite as passed or skipped.

**Acceptance Scenarios**:

1. **Given** a retry-leg gate suite that exceeds its budget, **When** the
   verdict is recorded, **Then** the outcome is a distinct, named timeout
   value, never `skipped` and never `pass`.
2. **Given** the retry-leg budget, **When** it is configured, **Then** it is
   a fixed limit of its own, independent of the main leg's budget and set
   below its job's timeout, so a slow suite yields the named timeout outcome
   (naming the budget) rather than a job-level cancellation, and it is listed
   in `docs/reference.md`.

---

### User Story 4 - Gate-suite jobs honour the pipeline's guards (Priority: P2)

As the repository owner, I want every job spec 095 and this spec create to
run a gate suite or publish its result to carry the same concurrency,
lifecycle and kill-switch checks as the job it was split from, so that
splitting a job never drops a guard.

**Why this priority**: A split job that skips the kill switch or races a
newer run can publish after the owner stopped the pipeline or overwrite a
newer result.

**Independent Test**: For each gate-suite or publish job, confirm it declares
the concurrency group and lifecycle/kill-switch checks of its parent, and that
setting the kill switch between the agent and the publish job stops the
publish.

**Acceptance Scenarios**:

1. **Given** the kill switch is set after the agent job finished, **When** the
   review-fixup publish job (or any other publish job reading a gate verdict)
   starts, **Then** it re-checks the kill switch and publishes nothing.
2. **Given** a gate-suite job, **When** a newer run for the same lifecycle
   starts, **Then** the job's concurrency matches its parent job's, so the
   older result is not published over the newer one.
3. **Given** a gate-suite job for a lifecycle that is closed, parked or held,
   **When** it would start, **Then** it does not run, as its parent would not.
4. **Given** a new split job that omits one of these guards, **When** the
   gates run, **Then** a gate fails naming the job and the missing guard.

---

### User Story 5 - A missing gate prerequisite is reported once (Priority: P3)

As the repository owner, I want a cycle that cannot run the gate suite because
a prerequisite is missing to say so once and stop, rather than leaving the
gate-run tasks unchecked every cycle and burning implement cycles on work that
cannot converge.

**Why this priority**: It wastes cycles and hides the cause, but no unsafe
publish follows from it.

**Independent Test**: Run an implement cycle on a runner missing a gate-suite
prerequisite (for example pyyaml) in a repository that has the gate-suite
script (a repository with no gate-suite script has no suite, is not missing
a prerequisite, and still converges on tasks alone per spec 133); confirm the prescribed outcome happens once and a second
cycle does not repeat it silently.

**Acceptance Scenarios**:

1. **Given** a cycle whose gate-suite prerequisite is missing, **When** the
   preflight detects it, **Then** the cycle escalates once to the owner on the
   lifecycle issue, naming the missing prerequisite, and stops further
   implement cycles for that lifecycle (no further cycle is dispatched).
2. **Given** that outcome has already happened for this lifecycle, **When**
   nothing has changed, **Then** no further implement cycle is spent re-running
   into the same missing prerequisite.
3. **Given** a lifecycle stopped by that escalation, **When** a person
   dispatches implement manually, **Then** the stop is cleared and the cycle
   runs (as with spec 123's stalled hand-off).

---

### Edge Cases

- The retry agent produces no commits: the retry gate-suite job still records
  a verdict (or a named "nothing to check") rather than leaving the publish job
  without one.
- The credential-free gate-suite job is cancelled or the runner is lost: the
  publish job treats a missing verdict as a failure, never as a pass.
- The retry agent rewrites files under `.github/scripts/` or the gate-suite
  runner itself: the retry suite runs the snapshot taken before any agent ran,
  as the main leg does.
- The main leg and retry leg both time out: each records its own named
  timeout; neither overwrites the other's outcome.
- An agent leaves a git hook, `core.hooksPath`, `includeIf` or credential
  helper in the repository config: no later git call in a credential-bearing
  job honours it.
- A board-loop or other workflow outside implement already runs its suite
  credential-free: this feature does not change it.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: The implement stage's escalation-retry gate suite MUST run in a
  job that holds no App token, App private key, scratch-repository token or
  id-token, and the step that consumes its result MUST read the verdict from
  that job rather than running the suite itself.
- **FR-002**: The retry chain (retry agent, retry gate suite, retry verdict,
  retry publish) MUST be laid out so that no step executing agent-written code
  shares a job with a write credential.
- **FR-003**: `EXEMPT_GATE_SUITE_SITES` MUST be empty when this feature ships,
  and the credential-containment gate MUST pass against the shipped workflows
  with no exemption.
- **FR-004**: The Maintenance backlog waiver citation for the retry-leg site
  MUST be removed in the same change that empties the exemption, so no waiver
  register cites a closed item (Gate 124).
- **FR-005**: Neither the implement agent nor the pr-conversation `act` agent
  MUST hold a credential that lets it push from within its own execution;
  their commits MUST be published by a separate post-agent job, per User
  Story 2, scenario 1.
- **FR-006**: No write token MUST be present in the environment from which an
  agent can invoke the gate suite.
- **FR-007**: Every git command the workflow runs after an agent step, in a job
  that holds a credential, MUST be hardened against repository-local hooks and
  configuration (spec 095 FR-015 extended from pushes to all git calls), and a
  gate MUST fail when an unhardened call is added.
- **FR-008**: The retry-leg gate suite MUST have a fixed time budget of its
  own, separate from the main leg's and below its job's timeout (User Story
  3), and exceeding it MUST be recorded as a named timeout outcome distinct from
  `skipped`, `pass` and `fail`.
- **FR-009**: A timeout outcome MUST never let a cycle be read as converged.
- **FR-010**: Every job that runs a gate suite or publishes a gate verdict MUST
  carry the concurrency group, lifecycle checks and kill-switch check of the
  job it was split from; the review-fixup publish job MUST re-check the kill
  switch before publishing.
- **FR-011**: A gate MUST fail when a gate-suite or publish job lacks any of
  the guards FR-010 names.
- **FR-012**: A missing gate-suite prerequisite MUST escalate once to the
  owner on the lifecycle issue, naming what is missing, and stop further
  implement cycles for that lifecycle until a manual dispatch clears the stop
  (User Story 5); it MUST NOT leave gate-run tasks unchecked silently across
  cycles.
- **FR-013**: Every new default, limit or outcome value this feature
  introduces MUST be listed in `docs/reference.md`.
- **FR-014**: Each requirement above MUST be held by a gate with a self-test
  that fails when the requirement is reverted, extending the existing
  credential-containment, snapshot-integrity and gate-suite-preflight gates
  rather than adding parallel copies of their logic.

### Key Entities

- **Gate-suite site**: a (workflow, job, step) that runs the gate suite, and
  the job that reads its verdict. Registered in the gate-suite sites module.
- **Exemption**: an entry in `EXEMPT_GATE_SUITE_SITES` recording a site that
  still runs inside a credential-bearing job, with its tracking issue. This
  feature removes the last one.
- **Gate verdict**: the outcome a credential-free gate-suite job hands to a
  later job: pass, fail, named timeout, or missing prerequisite.
- **Retry chain**: the escalation-retry agent run and everything that consumes
  its output within one implement cycle.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: Zero steps across the implement and pr-conversation workflows
  run agent-written code in a job holding a write credential, as reported by
  the credential-containment gate.
- **SC-002**: `EXEMPT_GATE_SUITE_SITES` has zero entries on main after merge.
- **SC-003**: One re-driven implement cycle that reaches the retry leg after
  merge completes with its retry verdict produced by a credential-free job and
  its commits published, with the evidence recorded on the lifecycle issue.
- **SC-004**: A forced retry-leg timeout is recorded as the named timeout in
  100% of harness runs, never as `skipped`.
- **SC-005**: Setting the kill switch between agent and publish stops 100% of
  publish jobs, including review-fixup publish.
- **SC-006**: A missing gate prerequisite costs at most one implement cycle
  before its escalation is visible on the lifecycle issue, and zero further
  cycles until a manual dispatch.
- **SC-007**: The five carried proposals (#1464, #1465, #1368, #1467, #1371)
  can be closed citing this feature's merged PR.

## Assumptions

- Spec 095's main-leg design (credential-free gate-suite job after the agent,
  verdict read by a later job, helper-script snapshot taken before any agent
  runs) is the pattern the retry leg follows; this spec does not redesign it.
- The board loop's fix-agent job already publishes from a post-agent job and is
  the reference layout for any post-agent push.
- Workflows outside implement and pr-conversation that already run their gate
  suite credential-free are out of scope except where FR-010's guards are
  missing from a spec 095 job.
- Additional jobs add some runner minutes per cycle; the per-job minute floor
  (spec 058) applies and is accepted.
- Gate numbering, file names and job names are left to the plan stage.

[NEEDS CLARIFICATION: The retry-leg suite gates the cycle agent's head and feeds the retry agent's prompt; how should it be contained?]
[NEEDS CLARIFICATION: Should a retry-leg timeout be its own verdict outcome (amending spec 095's gate-verdict schema), or a fail whose reason names the budget, as spec 133 FR-007 records it?]
[NEEDS CLARIFICATION: What may the implement and act agent steps hold for their GitHub writes (gh issue comment; gh pr create/comment, gh issue create, gh api) once they cannot push?]

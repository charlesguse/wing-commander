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
escalation-retry leg: the retry chain (retry gate suite, retry agent, retry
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
- Q: The retry-leg suite gates the cycle agent's head and feeds the retry
  agent's prompt; how should it be contained? → A: Keep it. Run it in a
  credential-free job after the cycle-agent job, and move the retry agent
  into a later job that reads that job's verdict for its prompt.
- Q: Should a retry-leg timeout be its own verdict outcome (amending spec
  095's gate-verdict schema), or a fail whose reason names the budget? → A:
  A fail whose reason names the timeout and the budget (spec 133 FR-007
  precedent; spec 095's gate-verdict schema is unchanged). The same holds for
  a missing prerequisite. The watchdog record keeps both distinct from
  `skipped`.
- Q: What may the implement and act agent steps hold for their GitHub writes
  once they cannot push? → A: The implement agent's step holds no write token.
  The `act` agent's step keeps a narrowed token with no contents write, for
  its comment and pull-request tools. (Owner, 2026-12-04.)
- Review fold (round 1, finding 4): a repository with no gate-suite script is
  not missing a prerequisite. Under spec 133's post-agent-verdict contract it
  still converges on tasks alone; User Story 5 and FR-012 apply only when a
  suite is configured but something it needs is missing.
- Q: Must every git call after an agent step be hardened and gated, or only
  those in a job that holds a credential? → A: Only those in a job that holds
  a credential (matches spec 095 FR-015; a credential-free job has nothing for
  agent-left hooks or configuration to reach). User Story 2 is narrowed to
  match FR-007 and the git-hook edge case. (Owner, 2026-12-04.)
- Review fold (round 2): when the cycle agent rewrites `.github/scripts/`, the
  retry-leg suite works as the main leg does — it runs the head's own gate
  suite in a separate worktree and takes only the verdict writer and the
  suite-existence check from the trusted copy; it does not run a pre-agent
  snapshot of the gates. When the cycle agent produces no commits, the suite
  gives a `pass` or `fail` verdict on the unchanged head; there is no "nothing
  to check" outcome, which spec 095's pass|fail verdict schema cannot hold.
- Q: After the retry agent leaves the implement job, which head does spec
  133's post-agent suite gate? → A: The head that is actually published: the
  retry publish job's head when a retry ran, otherwise implement's own head.
  This feature amends spec 133's post-agent-verdict contract and Gate 193 in
  the same change.
- Q: Must the whole job running an agent be free of write credentials, or
  only the agent's step? → A: The whole job, for the implement cycle agent
  and the retry agent: neither job holds an App token, an App private key or
  `contents: write`. The model's OIDC credential stays, because `use-bedrock`
  needs it, and is named as such. The pr-conversation `act` agent keeps its
  narrowed token as a named exception in SC-001, checked by a gate. This
  closes the `$GITHUB_ENV` and leftover-hook routes from an agent's step to
  later steps in the same job. (Owner, 2026-12-04.)
- Q: For act's small-unrelated-change and needs-permission routes, which job
  opens the PR? → A: The post-agent publish job pushes the branch and opens
  the PR from the title and body the agent drafted. The `act` agent keeps its
  comment tools but loses `gh pr create` and every label grant.
- Q: Does a new gate check which credential an agent step holds, or is spec
  095's boundary amended? → A: Extend Gate 181
  (`verify-agent-credential-scrub.py`), which already checks which token an
  agent step holds. No new gate, and spec 095's boundary is not amended.
- Q: A token that can comment can also label, and `pull-requests: write` can
  open PRs; how are act's "no `gh pr create`, no label" limits enforced? → A:
  The token level limits act to `issues: write` and `pull-requests: write`
  with no `contents: write`. The act agent's tool allowlist enforces
  "comments only": it grants only `gh issue comment`, `gh pr comment` and the
  read-only `gh` calls it needs, with no `Bash(gh api:*)`, `gh pr create`,
  `gh issue create`, `gh issue edit`, `gh pr edit` or `gh label`. The
  extended Gate 181 checks act's allowlist as well as which token the job
  holds (FR-006, SC-001). (Owner, 2026-12-04.)
- Q: Who performs act's new-spec route and its manual-step route once act
  loses those grants? → A: The post-agent publish job, as for PR opening. The
  act agent drafts the issue title and body (and the `spec-request` label
  where that route applies it today) into its output, and the publish job
  creates the issue and applies the label. For manual steps the agent drafts
  each write it would have made; the publish job performs only writes from a
  fixed, recognised set and posts anything else as a comment for the owner
  instead of performing it (FR-016). (Owner, 2026-12-04.)
- Q: Is act's limit job-level (User Story 2) or step-level (FR-006)? → A:
  Job-level. The act agent's job holds at most its narrowed token, with no App
  token, no App private key and no `contents: write`; every later write that
  job makes today moves to the publish job. This closes the `$GITHUB_ENV` and
  leftover-hook routes for act too. (Owner, 2026-12-04.)
- Q: The agent jobs' "only credential is the model's OIDC credential"
  contradicts the documented OAuth and API-key model credentials. → A: The
  agent jobs hold the model credential the adopter configured (the OIDC role
  when `use-bedrock` is set, otherwise `CLAUDE_CODE_OAUTH_TOKEN` or
  `ANTHROPIC_API_KEY` as `docs/setup.md` documents), plus a read-only
  `github.token` for checkout, and nothing else; the gate allows exactly that
  set. This supersedes the OIDC-only wording of the whole-job answer above.
  (Owner, 2026-12-04.)
- Review fold (round 4, finding 5): FR-012 declares its amendment the way
  FR-015 does: it amends spec 133's post-agent-verdict data-model row for a
  missing prerequisite (below the cap, after the escalation, the cycle stops
  rather than dispatching another), and spec 133's live contract and Gate 193
  are updated in the same change. (Owner, 2026-12-04.)
- Q: May the agent jobs keep the documented container-registry credential
  alongside the model credential and read-only `github.token`? → A: Yes. An
  agent job may also hold `WING_COMMANDER_CONTAINER_REGISTRY_PASSWORD`, but
  only as `container.credentials`, as `docs/setup.md` documents it: the
  runner consumes it to pull the image and it never reaches a step's
  environment. Gate 181 allows exactly that placement and nowhere else (the
  same allowlist shape spec 136 uses for candidate jobs). (Owner, 2026-12-04.)
- Review fold (round 5, finding 2): FR-006's limit on act's allowlist covers
  only the `gh` and network surface. Act's allowlist keeps the file-edit and
  local `git` tools its routes need (editing, `git add`, `git commit`, and
  writing its section file for the fold route). It grants no `git push`, no
  `Bash(gh api:*)`, no `gh pr create`, no `gh issue create`, no
  `gh issue edit`, no `gh pr edit` and no `gh label`; for `gh` it grants only
  `gh issue comment`, `gh pr comment` and the read-only calls it needs. The
  extended Gate 181 checks for exactly those denials. The publish job pushes
  act's local commits (FR-005, FR-016). (Owner, 2026-12-04.)
- Q: For act's manual-step route, does the publish job perform a fixed set
  of drafted writes, or does spec 146's rule stand? → A: Spec 146's rule
  stands; the manual-step executor in the publish job is dropped. Manual
  steps keep the routing spec 033's live contract and spec 146 FR-004
  already define: a step act's own allowlist covers is performed, and any
  other step goes to needs-permission or `performed: false`. Under
  constitution IV every surviving manual step reaches the lifecycle issue as
  it does today. FR-016 moves only PR opening and the new-spec issue and
  label to the publish job; spec 033 and spec 146 are not amended. This
  supersedes the manual-step half of the "Who performs act's new-spec route
  and its manual-step route" answer above. (Owner, 2026-12-04.)
- Q: Under FR-006's job-level limit on act, where do the job's pre-agent
  writes and its no-agent stop-leg writes go? → A: Split by when they run.
  The relay-risk marker posted before the agent moves into a pre-agent job
  that holds the App token and runs no agent code, so the marker stays
  authored by the App's bot login and both relay readers keep matching it.
  The stop leg runs no agent; it keeps its own job with `actions: write` for
  `gh run cancel` and the implement dispatch. Only the job that runs the act
  agent is limited to the narrowed token. (Owner, 2026-12-04.)

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Retry-leg gate suite runs without a write credential (Priority: P1)

As the repository owner, I want the gate suite that implement runs on its
escalation-retry leg to run where no write token, private key or id-token is
reachable, exactly as the main leg already does, so that code an agent wrote
cannot use the pipeline's credentials, and the recorded waiver for that site
can be deleted.

**Why this priority**: This is the stated goal of the feature and the open
security exemption. Every other story is hardening around it.

**Independent Test**: Run the credential-containment gate against the shipped
workflows with `EXEMPT_GATE_SUITE_SITES` empty; it passes. Drive an implement
cycle that escalates to the retry leg and confirm from the run that the
retry-leg gate suite ran on the cycle agent's head in a job with no write
credential, and that the retry agent ran in a later job that read its verdict.

**Acceptance Scenarios**:

1. **Given** an implement cycle that escalates to the retry leg, **When** the
   cycle-agent job finishes, **Then** the retry-leg gate suite runs on the
   cycle agent's head in a separate job that holds no App token, App private
   key, scratch-repository token or id-token, and gates that head before the
   retry agent runs; the retry agent runs in a later job that reads that
   verdict for its prompt rather than re-running the suite.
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
any git call the workflow makes after an agent ran, in a job that holds a
credential, to be hardened against configuration or hooks the agent left
behind, so that agent-written code cannot reach a write credential through
git.

**Why this priority**: The agent's own push is the remaining path by which
agent-controlled execution holds a write grant; without closing it, removing
the gate-suite waiver alone does not meet the goal.

**Independent Test**: Inspect the shipped implement and pr-conversation
workflows: the jobs running the implement cycle agent and the retry agent
hold no App token, App private key or `contents: write`, only the model
credential the adopter configured, a read-only `github.token` and, where
configured, the container-registry password as `container.credentials`; the `act`
agent's job carries at most its named, narrowed token (`issues: write` and
`pull-requests: write`, no `contents: write`) and no App token or App private
key, and the `act` agent's tool allowlist grants, among `gh` commands, only
comment commands and read-only calls, and no `git push`; and every git call after an agent step in a job that
holds a credential is hardened. Drive one implement cycle and one `act`
command and confirm the commits reached the branch and, on an `act` route
that opens a PR or an issue, that the publish job opened it.

**Acceptance Scenarios**:

1. **Given** an implement cycle, **When** the agent runs, **Then** the
   push that publishes the agent's commits is performed by a separate
   post-agent job, and the job running the agent (cycle agent or retry agent)
   holds no App token, App private key or `contents: write` in any step; it
   holds only the model credential the adopter configured (the OIDC role when
   `use-bedrock` is set, otherwise `CLAUDE_CODE_OAUTH_TOKEN` or
   `ANTHROPIC_API_KEY`, as `docs/setup.md` documents), a read-only
   `github.token` for checkout and, where configured,
   `WING_COMMANDER_CONTAINER_REGISTRY_PASSWORD` only as
   `container.credentials`. The board loop is the reference for the push layout only: in `board-loop.yml`
   a separate fix job pushes the fix agent's commits, but that loop's fixer
   step still holds the App token, so it is not the reference for the agent
   step's credentials.
2. **Given** a pr-conversation `act` command, **When** its agent runs, **Then**
   its commits are published by a separate post-agent job; the agent's whole
   job holds at most a token narrowed to `issues: write` and
   `pull-requests: write`, with no `contents: write`, no App token and no App
   private key, so it cannot push; and the agent's tool allowlist grants, among
   `gh` commands, only `gh issue comment`, `gh pr comment` and the read-only
   `gh` calls it needs (no `git push`, `Bash(gh api:*)`, `gh pr create`,
   `gh issue create`, `gh issue edit`, `gh pr edit` or `gh label`), so it
   cannot open a PR or an issue or label one, even though its token level
   would allow it. The allowlist keeps the file-edit and local `git` tools
   (`git add`, `git commit`, writing its section file for the fold route)
   its routes need. This narrowed token is the one named exception SC-001
   allows, and Gate 181 checks both the token the job holds and the
   allowlist's denials.
3. **Given** an `act` route that opens a PR (small unrelated change or needs
   permission), **When** the agent has drafted the PR's title and body,
   **Then** the post-agent publish job pushes the branch and opens the PR
   from that draft.
4. **Given** `act`'s new-spec route, **When** the agent has drafted the
   issue's title and body (and the `spec-request` label where that route
   applies it today), **Then** the post-agent publish job creates the issue
   and applies the label.
5. **Given** `act`'s manual-step route, **When** a manual step comes up,
   **Then** it keeps the routing spec 033's live contract and spec 146
   FR-004 define: a step act's own allowlist covers is performed, any other
   step goes to needs-permission or `performed: false`, and every surviving
   manual step reaches the lifecycle issue as it does today. The publish job
   performs no manual steps.
6. **Given** a pr-conversation run, **When** the relay-risk marker is posted
   before the agent, **Then** it is posted by a pre-agent job that holds the
   App token and runs no agent code, so the marker stays authored by the
   App's bot login and the relay readers keep matching it; **and when** the
   stop leg runs, **Then** it runs in its own job, which runs no agent and
   holds `actions: write` for `gh run cancel` and the implement dispatch.
7. **Given** the implement agent's environment, **When** the agent invokes the
   gate suite itself, or writes to `$GITHUB_ENV` or leaves a hook for a later
   step, **Then** no write token is present in that environment or anywhere
   else in its job.
8. **Given** any git command the workflow runs after an agent step in a job
   that holds a credential (fetch, rev-parse, diff, log, status and similar,
   not only push), **When** it runs, **Then** it ignores repository-local
   hooks and configuration the agent could have written, and a gate fails if
   such a call is added unhardened. Git calls in a credential-free job are
   neither required to be hardened nor gated: there is no credential there for
   agent-left hooks or configuration to reach.

---

### User Story 3 - Retry-leg suite has its own budget and a named timeout (Priority: P2)

As the repository owner, I want the retry-leg gate suite to have a time budget
of its own and, when it runs out, to record a fail whose reason names the
timeout and the budget, so that I can tell a slow suite from a skipped one.

**Why this priority**: Today a timeout is recorded as `skipped`, which reads as
"nothing to check" and can hide a real failure. It is a wrong reading, not a
crash.

**Independent Test**: Force the retry-leg suite past its budget in a harness
and confirm the recorded verdict is `fail` with a reason naming the timeout and
the budget, that the watchdog record keeps it distinct from `skipped`, and that
the cycle does not report the suite as passed or skipped.

**Acceptance Scenarios**:

1. **Given** a retry-leg gate suite that exceeds its budget, **When** the
   verdict is recorded, **Then** it is `fail` with a reason naming the timeout
   and the budget, never `skipped` and never `pass`, using spec 095's existing
   gate-verdict outcomes, and the watchdog record distinguishes it from
   `skipped`.
2. **Given** the retry-leg budget, **When** it is configured, **Then** it is
   a fixed limit of its own, independent of the main leg's budget and set
   below its job's timeout, so a slow suite yields that timeout fail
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

As the repository owner, I want a cycle that cannot run a configured gate
suite because a prerequisite is missing to say so once and stop, rather than
leaving the gate-run tasks unchecked every cycle and burning implement cycles
on work that cannot converge.

**Why this priority**: It wastes cycles and hides the cause, but no unsafe
publish follows from it.

**Independent Test**: Run an implement cycle on a runner missing a gate-suite
prerequisite (for example pyyaml) in a repository that has the gate-suite
script; confirm the prescribed outcome happens once and a second cycle does
not repeat it silently. Separately, run a cycle in a repository with no
gate-suite script and confirm it is not treated as a missing prerequisite: it
still converges on tasks alone, per spec 133.

**Acceptance Scenarios**:

1. **Given** a cycle in a repository with a gate suite configured, whose
   gate-suite prerequisite is missing, **When** the preflight detects it,
   **Then** the verdict is `fail` with a reason naming the missing
   prerequisite, and the cycle escalates once to the owner on the lifecycle
   issue, naming it, and stops further implement cycles for that lifecycle
   (no further cycle is dispatched).
2. **Given** that outcome has already happened for this lifecycle, **When**
   nothing has changed, **Then** no further implement cycle is spent re-running
   into the same missing prerequisite.
3. **Given** a lifecycle stopped by that escalation, **When** a person
   dispatches implement manually, **Then** the stop is cleared and the cycle
   runs (as with spec 123's stalled hand-off).
4. **Given** a repository with no gate-suite script, **When** an implement
   cycle runs, **Then** no missing-prerequisite escalation happens and the
   cycle converges on tasks alone, as spec 133's post-agent-verdict contract
   prescribes.

---

### Edge Cases

- The cycle agent produces no commits: the retry-leg gate-suite job still
  records a `pass` or `fail` verdict on the unchanged head, in spec 095's
  unchanged schema, rather than leaving the retry agent's job without one;
  there is no "nothing to check" outcome.
- The credential-free retry-leg gate-suite job is cancelled or the runner is
  lost: the retry agent's job and any publish job treat a missing verdict as a
  failure, never as a pass.
- The cycle agent rewrites files under `.github/scripts/` or the gate-suite
  runner itself: as on the main leg, the retry-leg suite runs the head's own
  suite in a separate worktree, while the verdict writer and the suite's
  existence check come from the trusted checkout read before the head is; it
  does not run a pre-agent snapshot of the gates. The agent's edits can shape
  the verdict but never reach a credential.
- The main leg and retry leg both time out: each records its own `fail` whose
  reason names its own timeout and budget; neither overwrites the other's
  verdict.
- An agent leaves a git hook, `core.hooksPath`, `includeIf` or credential
  helper in the repository config: no later git call in a credential-bearing
  job honours it.
- A board-loop or other workflow outside implement already runs its suite
  credential-free: this feature does not change it.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: The implement stage's escalation-retry gate suite MUST run in a
  job that holds no App token, App private key, scratch-repository token or
  id-token, and the job that consumes its result MUST read the verdict from
  that job rather than running the suite itself.
- **FR-002**: The retry chain MUST be laid out so that no step executing
  agent-written code shares a job with a write credential: the retry-leg gate
  suite runs in a credential-free job after the cycle-agent job and gates the
  cycle agent's head before the retry agent runs; the retry agent runs in a
  later job that reads that verdict for its prompt; the retry agent's commits
  are published by a separate post-agent job (FR-005).
- **FR-003**: `EXEMPT_GATE_SUITE_SITES` MUST be empty when this feature ships,
  and the credential-containment gate MUST pass against the shipped workflows
  with no exemption.
- **FR-004**: The Maintenance backlog waiver citation for the retry-leg site
  MUST be removed in the same change that empties the exemption, so no waiver
  register cites a closed item (Gate 124).
- **FR-005**: Neither the implement agent nor the pr-conversation `act` agent
  MUST hold a credential that lets it push from within its own execution;
  their commits MUST be published by a separate post-agent job, per User
  Story 2, scenarios 1 and 2.
- **FR-006**: The whole job running the implement cycle agent, and the whole
  job running the retry agent, MUST hold no App token, App private key or
  `contents: write` in any step, so no write token is present in the
  environment from which the agent can invoke the gate suite, nor reachable
  through `$GITHUB_ENV` or a hook the agent leaves for a later step in that
  job. Those jobs MUST hold only the model credential the adopter configured
  (the OIDC role when `use-bedrock` is set, otherwise
  `CLAUDE_CODE_OAUTH_TOKEN` or `ANTHROPIC_API_KEY`, as `docs/setup.md`
  documents), a read-only `github.token` for checkout and, where the adopter
  configured a private-registry image,
  `WING_COMMANDER_CONTAINER_REGISTRY_PASSWORD` only as
  `container.credentials` (consumed by the runner to pull the image, never in
  a step's environment), and nothing else.
  The whole job running the `act` agent MAY hold at most a token narrowed to
  `issues: write` and `pull-requests: write`, with no `contents: write`, no
  App token and no App private key (besides the same model credential and
  container credential); every later write that job makes today moves to the
  post-agent publish job (FR-016). Because that token level still permits
  labelling and opening PRs, the `act` agent's tool allowlist MUST grant,
  among `gh` commands, only `gh issue comment`, `gh pr comment` and the
  read-only `gh` calls it needs, and MUST NOT grant `git push`,
  `Bash(gh api:*)`, `gh pr create`, `gh issue create`, `gh issue edit`,
  `gh pr edit` or `gh label`. This limit covers only the `gh` and network
  surface: the allowlist keeps the file-edit and local `git` tools act's
  routes need (editing, `git add`, `git commit`, and writing its section
  file for the fold route), and the publish job pushes act's local commits
  (FR-005, FR-016). This narrowed token, limited by that allowlist, is the
  named exception in SC-001; Gate 181 checks both the token the job holds
  and exactly those allowlist denials, and allows exactly the credential set
  above, with the container credential only in `container.credentials`.
  Only the job that runs the `act` agent is limited this way: the relay-risk
  marker act's workflow posts before the agent moves into a pre-agent job
  that holds the App token and runs no agent code, so the marker stays
  authored by the App's bot login and the relay readers keep matching it;
  the stop leg, which runs no agent, keeps its own job with `actions: write`
  for `gh run cancel` and the implement dispatch.
- **FR-007**: Every git command the workflow runs after an agent step, in a job
  that holds a credential, MUST be hardened against repository-local hooks and
  configuration (spec 095 FR-015 extended from pushes to all git calls), and a
  gate MUST fail when an unhardened call is added.
- **FR-008**: The retry-leg gate suite MUST have a fixed time budget of its
  own, separate from the main leg's and below its job's timeout (User Story
  3), and exceeding it MUST be recorded as a `fail` verdict whose reason names
  the timeout and the budget, using spec 095's gate-verdict schema unchanged;
  the watchdog record MUST keep it distinct from `skipped`.
- **FR-009**: A timeout MUST never let a cycle be read as converged.
- **FR-010**: Every job that runs a gate suite or publishes a gate verdict MUST
  carry the concurrency group, lifecycle checks and kill-switch check of the
  job it was split from; the review-fixup publish job MUST re-check the kill
  switch before publishing.
- **FR-011**: A gate MUST fail when a gate-suite or publish job lacks any of
  the guards FR-010 names.
- **FR-012**: When a gate suite is configured and one of its prerequisites is
  missing, the verdict MUST be `fail` with a reason naming what is missing,
  and the cycle MUST escalate once to the owner on the lifecycle issue,
  naming it, and stop further implement cycles for that lifecycle until a
  manual dispatch clears the stop (User Story 5); it MUST NOT leave gate-run
  tasks unchecked silently across cycles. This feature amends spec 133's
  post-agent-verdict data-model row for a missing prerequisite: below the
  cap, after the escalation, the cycle now stops rather than dispatching
  another cycle. Spec 133's live contract and Gate 193 are updated in the
  same change. A repository with no gate-suite
  script is not missing a prerequisite and MUST still converge on tasks alone
  (spec 133).
- **FR-013**: Every new default, limit or verdict reason this feature
  introduces MUST be listed in `docs/reference.md`.
- **FR-014**: Each requirement above MUST be held by a gate with a self-test
  that fails when the requirement is reverted, extending the existing
  credential-containment, snapshot-integrity and gate-suite-preflight gates
  rather than adding parallel copies of their logic. FR-006, including the
  `act` agent's named exception, is held by extending Gate 181
  (`verify-agent-credential-scrub.py`); no new gate is added for it, and spec
  095's boundary is not amended.
- **FR-015**: Spec 133's post-agent suite MUST gate the head that is actually
  published: the retry publish job's head when a retry ran, otherwise the
  implement cycle's own head. This feature amends spec 133's
  post-agent-verdict contract and Gate 193 in the same change.
- **FR-016**: For the `act` routes that open a PR (small unrelated change and
  needs permission), the post-agent publish job MUST push the branch and open
  the PR from the title and body the agent drafted. For `act`'s new-spec
  route, the publish job MUST create the issue from the title and body the
  agent drafted and apply the `spec-request` label where that route applies
  it today. The publish job performs nothing else for `act`: manual steps
  keep the routing spec 033's live contract and spec 146 FR-004 define (a
  step act's own allowlist covers is performed; any other step goes to
  needs-permission or `performed: false`), and under constitution IV every
  surviving manual step reaches the lifecycle issue as it does today. This
  feature does not amend spec 033 or spec 146. The `act` agent's tool
  allowlist MUST NOT grant `gh pr create`, `gh issue create` or any label
  command (FR-006).
- **FR-017**: Any deterministic step that acts on a PR the publish job opens
  (such as spec 146's `permission-request` label on the needs-permission PR)
  MUST run in or after that publish job, never in the agent's job.

### Key Entities

- **Gate-suite site**: a (workflow, job, step) that runs the gate suite, and
  the job that reads its verdict. Registered in the gate-suite sites module.
- **Exemption**: an entry in `EXEMPT_GATE_SUITE_SITES` recording a site that
  still runs inside a credential-bearing job, with its tracking issue. This
  feature removes the last one.
- **Gate verdict**: the outcome a credential-free gate-suite job hands to a
  later job, in spec 095's unchanged schema; a timeout or a missing
  prerequisite is a `fail` whose reason names it.
- **Retry chain**: within one implement cycle, the retry-leg gate suite on the
  cycle agent's head, the retry agent that reads its verdict, and everything
  that consumes the retry agent's output.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: Zero steps across the implement and pr-conversation workflows
  run agent-written code in a job holding a write credential, as reported by
  the credential-containment gate and Gate 181. The single named exception is
  the pr-conversation `act` agent's job-level narrowed token (`issues: write`
  and `pull-requests: write`, no `contents: write`, no App token or private
  key), limited to comments by the `act` agent's tool allowlist (no
  `Bash(gh api:*)`, `gh pr create`, `gh issue create`, `gh issue edit`,
  `gh pr edit` or `gh label`, and no `git push`); Gate 181 checks both. The
  model credential the adopter configured (OIDC role,
  `CLAUDE_CODE_OAUTH_TOKEN` or `ANTHROPIC_API_KEY`), a read-only
  `github.token` and the container-registry password held only as
  `container.credentials` are not write credentials for this count. Jobs
  that run no agent code (act's pre-agent marker job and its stop leg) are
  outside this count.
- **SC-002**: `EXEMPT_GATE_SUITE_SITES` has zero entries on main after merge.
- **SC-003**: One re-driven implement cycle that reaches the retry leg after
  merge completes with its retry-leg verdict produced by a credential-free job
  and its commits published, with the evidence recorded on the lifecycle issue.
- **SC-004**: A forced retry-leg timeout is recorded as a `fail` naming the
  timeout and budget in 100% of harness runs, never as `skipped`.
- **SC-005**: Setting the kill switch between agent and publish stops 100% of
  publish jobs, including review-fixup publish.
- **SC-006**: A missing prerequisite of a configured gate suite costs at most
  one implement cycle before its escalation is visible on the lifecycle issue,
  and zero further cycles until a manual dispatch.
- **SC-007**: The five carried proposals (#1464, #1465, #1368, #1467, #1371)
  can be closed citing this feature's merged PR.

## Assumptions

- Spec 095's main-leg design (credential-free gate-suite job after the agent,
  verdict read by a later job, helper-script snapshot taken before any agent
  runs) is the pattern the retry leg follows; this spec does not redesign it.
- The board loop's layout, where a separate fix job pushes the fix agent's
  commits, is the reference for any post-agent push. Its fixer step still
  holds the App token, so it is not the reference for what an agent step may
  hold; FR-006 governs that.
- Workflows outside implement and pr-conversation that already run their gate
  suite credential-free are out of scope except where FR-010's guards are
  missing from a spec 095 job.
- Additional jobs add some runner minutes per cycle; the per-job minute floor
  (spec 058) applies and is accepted.
- Gate numbering, file names and job names are left to the plan stage.
- Spec 146's deterministic step that applies `permission-request` to the
  needs-permission PR moves with the opening of that PR into the post-agent
  publish job (FR-017); where exactly is left to the plan stage.

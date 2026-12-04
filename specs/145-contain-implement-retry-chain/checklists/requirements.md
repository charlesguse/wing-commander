# Specification Quality Checklist: Contain Implement's Retry Chain

**Purpose**: Validate specification completeness and quality before proceeding to planning
**Created**: 2026-12-04
**Feature**: [spec.md](../spec.md)

## Content Quality

- [x] No implementation details (languages, frameworks, APIs)
- [x] Focused on user value and business needs
- [x] Written for non-technical stakeholders
- [x] All mandatory sections completed

## Requirement Completeness

- [x] No [NEEDS CLARIFICATION] markers remain
- [x] Requirements are testable and unambiguous
- [x] Success criteria are measurable
- [x] Success criteria are technology-agnostic (no implementation details)
- [x] All acceptance scenarios are defined
- [x] Edge cases are identified
- [x] Scope is clearly bounded
- [x] Dependencies and assumptions identified

## Feature Readiness

- [x] All functional requirements have clear acceptance criteria
- [x] User scenarios cover primary flows
- [x] Feature meets measurable outcomes defined in Success Criteria
- [x] No implementation details leak into specification

## Notes

- The three clarification markers (agent push placement, retry-leg budget,
  missing-prerequisite outcome) were resolved from the reply on #1504
  (2026-12-04): post-agent publish job; a fixed retry-leg budget of its own
  with a named timeout; escalate once and stop cycles until a manual
  dispatch. See the spec's Clarifications section.
- The round-1 review markers (retry-leg containment, timeout outcome,
  agent-step credential) were resolved from the second reply on #1504
  (2026-12-04): the retry-leg suite runs credential-free after the
  cycle-agent job and gates its head before a later retry-agent job; a
  timeout or missing prerequisite is a `fail` naming the cause (spec 095's
  verdict schema unchanged); the implement agent holds no write token and the
  `act` agent a narrowed token with no contents write. The fourth review
  finding (no gate-suite script is not a missing prerequisite) is folded into
  User Story 5 and FR-012.
- The round-2 review marker (which post-agent git calls are hardened and
  gated) was resolved from the third reply on #1504 (2026-12-04): only those
  in a job that holds a credential; User Story 2's intro, independent test and
  scenario 4 were narrowed to match FR-007 and the git-hook edge case. The
  round's two other findings were folded into the edge cases: the retry-leg
  suite runs the head's own suite in a separate worktree (no pre-agent gate
  snapshot), and a no-commits cycle still gets a `pass` or `fail` verdict.
- The round-3 review markers were resolved from the fourth reply on #1504
  (2026-12-04): spec 133's post-agent suite gates the published head (retry
  publish head when a retry ran), amending its contract and Gate 193 (FR-015);
  the whole cycle-agent and retry-agent jobs hold no App token, private key
  or `contents: write`, only the model's OIDC credential, with the `act`
  agent's narrowed token as SC-001's named exception (owner's answer;
  FR-006, User Story 2); the post-agent publish job pushes and opens `act`'s
  PRs, and `act` loses `gh pr create` and label grants (FR-016, FR-017);
  Gate 181 is extended to check agent credentials, with no new gate and no
  amendment to spec 095's boundary (FR-014).
- The round-4 review markers were resolved from the fifth reply on #1504
  (2026-12-04): act's token is limited at the token level to `issues: write`
  and `pull-requests: write` with no `contents: write`, and its tool
  allowlist enforces comments only (no `gh api`, `gh pr create`,
  `gh issue create`, `gh issue edit`, `gh pr edit` or `gh label`), with
  Gate 181 checking both (FR-006, SC-001); act's new-spec and manual-step
  routes move to the post-agent publish job, which performs only a fixed,
  recognised set of writes and posts anything else as a comment (FR-016,
  User Story 2 scenarios 4-5); act's limit is job-level (FR-006 now matches
  User Story 2); the agent jobs hold the adopter's configured model
  credential (OIDC role, OAuth token or API key) plus a read-only
  `github.token` and nothing else. The round's fifth finding was folded into
  FR-012, which now declares its amendment of spec 133's post-agent-verdict
  data-model row, live contract and Gate 193.
- The round-5 review markers were resolved from the sixth reply on #1504
  (2026-12-04): agent jobs may also hold
  `WING_COMMANDER_CONTAINER_REGISTRY_PASSWORD`, only as
  `container.credentials`, and Gate 181 allows exactly that placement
  (FR-006, SC-001); act's allowlist limit covers only the `gh` and network
  surface, keeping its file-edit and local `git` tools but no `git push`
  (FR-006, User Story 2 scenario 2); the publish job's manual-step executor
  is dropped and manual steps keep spec 033's and spec 146 FR-004's routing,
  unamended (FR-016, User Story 2 scenario 5, superseding the round-4
  manual-step answer); act's relay-risk marker moves to a pre-agent job
  holding the App token and running no agent code, and the stop leg keeps
  its own `actions: write` job (FR-006, User Story 2 scenario 6).
- The subject of this feature is CI infrastructure, so workflow, job and
  credential names are the domain vocabulary, not implementation choices.
  Gate numbers, file names and job layout are left to the plan.
- Items marked incomplete require spec updates before `/speckit-clarify` or `/speckit-plan`

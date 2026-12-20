# Specification Quality Checklist: Resolve runbook-covered code-scanning alerts

**Purpose**: Validate specification completeness and quality before proceeding to planning
**Created**: 2026-12-09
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

- All three clarifications were answered by the owner on issue #1610 (2026-12-09) and folded in: all four runbook cases become register entries, with each public dismissal note approved in the plan (FR-004); proposals land only as draft pull requests with no alert numbers, "needs the owner" only as a count (FR-013); pipeline model tier with a structural cap of 10 classes per run, one daily run, a ~40-turn budget and per-class proposals (FR-007, FR-012, FR-015).
- The seven spec-pr-review round 1 questions were answered on issue #1610 (2026-12-10) and folded in: workflow-file remediations are held as "needs the owner" with no new credential (FR-011, Edge Cases); new precondition scripts are allowed and run against the proposal's tree in a credential-free job whose verdict the publisher reads as data (FR-010(d), FR-011); reopened alerts stay out of the agent's input (Edge Cases, Unmatched alert); the runbook's generic parts are published in the repository, per-alert detail stays private (Assumptions); the no-alert-number rule covers the agent layer only (FR-013, Run outcome); a class's location is step, else job, else file (FR-007, Alert class); the manual-dispatch extra run is a usage expectation, not counted (FR-015).
- The three spec-pr-review round 2 questions were answered on issue #1610 (2026-12-10) and folded in: "needs the owner" classes are kept in a deterministic settled-class record (rule, location, alert-set fingerprint, no alert numbers) in a run-to-run artifact and skipped until the fingerprint changes, with unsettled classes taken never-seen first, then oldest-alert first (FR-012a, User Story 3 scenarios 4a/4b, Settled-class record); the no-alert-number rule covers run artifacts too, and the reader job hands on classes without alert numbers (FR-010(a), FR-013, SC-005); the turn budget is 40 turns per class, one agent call per class, hard stop 2.5 × 40 per call through `wing-commander-turn-ceiling`, owner-confirmed (FR-015).
- The five spec-pr-review round 3 questions were answered on issue #1610 (2026-12-10) and folded in: a draft proposal the owner closes without merging is recorded as settled under its fingerprint and skipped until the fingerprint changes (FR-012a, User Story 3 scenario 4c, Settled-class record); the reader job keeps `security-events: read` only and hands on fingerprint and oldest-alert time, and a separate selection job with only `actions: read` and `pull-requests: read` applies FR-012/FR-012a (FR-010(a1), User Story 4 scenario 1); the alert agent follows Principle II's implementation tier, `claude-sonnet-5-5` by default with Opus by its own `WING_COMMANDER_*_MODEL` opt-in, no amendment, caps unchanged (FR-015, FR-018, Assumptions); a failing location entry keeps only its own alerts open, narrowing spec 138's FR-005 (FR-003a, FR-006, User Story 2 scenario 4); SC-006 is a reported share of classes ending in a draft proposal (SC-006, Run outcome).
- The spec-pr-review round 4 question was answered on issue #1610 (2026-12-10) and folded in: a class whose agent call failed, timed out, hit the hard stop or returned malformed output is retried once on the next run, after never-seen classes, and settled as "needs the owner" on a second failure under the same fingerprint, with the failure count kept in the settled-class record and no new permission or credential (FR-012b, FR-016, User Story 3 scenarios 4d/5, Edge Cases, Settled-class record).
- The two spec-pr-review round 5 questions were answered on issue #1610 (2026-12-10) and folded in: FR-012b's retry-once covers only call failures (model error, timeout, hard stop) and output that cannot be parsed at all, while any shape refusal settles the class as "needs the owner" at once (FR-012b, User Story 3 scenarios 4d/5, Edge Cases, FR-016); a model error, timeout or hard stop marks the run visibly unsuccessful, as malformed output does, and the run moves on to the next class (FR-012b, User Story 3 scenario 5a, Edge Cases, FR-016). No [NEEDS CLARIFICATION] marker remains.
- The owner accepted that the four-entry scope may need more than the usual four spec review rounds; the spec is not to be split for that reason.
- The issue's fourth owner decision (kill switch) is taken as its proposed default in Assumptions; the owner still creates the variable.
- Permission names (`security-events: read/write`) and trigger names are kept because they are the owner's stated safety boundary, not implementation choices.
- Items marked incomplete require spec updates before `/speckit-clarify` or `/speckit-plan`

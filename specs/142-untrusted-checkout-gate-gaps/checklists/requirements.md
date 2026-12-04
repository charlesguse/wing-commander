# Specification Quality Checklist: Close the untrusted-checkout gate's fail-open gaps

**Purpose**: Validate specification completeness and quality before proceeding to planning
**Created**: 2026-12-03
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

- FR-003 (what restores trust in a nested trusted copy after a non-cleaning enclosing placement) was resolved by the owner on 2026-12-04 in reply to the clarification on lifecycle issue #1316: option B — only a later cleaning checkout of the trusted copy or a run of the recognised integrity guard (#611) restores it. Acceptance scenario 1.5, FR-004 and the git-checkout assumption were updated to match.
- Four follow-up clarifications were resolved by the owner on 2026-12-04 (option 1 on each), posted on lifecycle issue #1316:
  - Q1: the #611 guard restores trust only for the `.wing-commander-pipeline/` sidecar and only after git checkout-style placements it can detect; every other placement kind needs a cleaning re-checkout (FR-003, scenario 1.5, FR-004, assumptions).
  - Q2: a restoring step counts only when its `if:` is absent or equals the tainting placement's own and it is not `continue-on-error: true` (FR-003, FR-004, edge cases).
  - Q3: an unresolved placement target is applied at the workspace root `.`; `runner.temp`/`RUNNER_TEMP`-prefixed targets are outside the workspace (new FR-016, edge cases, FR-014, FR-015).
  - Q4: FR-005 adds `cp` with any flags, `mv` and `rsync`; FR-002 and User Story 1 say "copy or move"; FR-014 has the contract name the remaining limit explicitly.
- The feature is a gate over workflow files, so its subject matter (workflow steps, action names, git commands) is named in requirements as the domain, not as an implementation choice. How the gate is built is left to the plan.
- Items marked incomplete require spec updates before `/speckit-clarify` or `/speckit-plan`.

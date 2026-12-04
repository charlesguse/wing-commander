# Specification Quality Checklist: Run a candidate Spec Kit release only in jobs that hold no credential for this repository

**Purpose**: Validate specification completeness and quality before proceeding to planning
**Created**: 2026-11-29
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

- All three clarifications were resolved on 2026-11-29 (lifecycle issue #1350): FR-007 moves the scratch push to a separate credentialed job fed by an artifact, FR-010 covers every workflow that can run an unadopted Spec Kit release, and FR-011 accepts any number of extra jobs on candidate runs.
- Three more clarifications from spec review round 1 were resolved on 2026-12-01 (lifecycle issue #1350): FR-002/FR-008 forbid only agent sessions that drive candidate code or read candidate results (`evaluate-path` and `comment-reply` unchanged); FR-004 matches the attempt the producing job reports, so a re-run proceeds on a carried-over result and refuses a leftover earlier-attempt artifact; FR-003 lets a credentialed job read candidate job outputs in `if:`/`env:` (never in `run:` text), validated against a fixed set and treated as a claim, not proof. FR-001 also excludes `id-token: write` from candidate jobs.
- Two clarifications from spec review round 2 were resolved on 2026-12-03 (lifecycle issue #1350): FR-003 says an output alone never triggers an action — a credentialed job acts on a pass only when the FR-004-validated artifact records the same outcome and refuses visibly when they disagree (new User Story 2 scenario 5 and SC-004 case); FR-009/SC-005 count only jobs that run, so a run with no candidate runs no job and spends no Actions minutes beyond today (precedent: #1433's skipped jobs). The Assumptions' starting point now records #1432, #1442 and #1433 as merged and names what remains to build.
- Two clarifications from spec review round 3 were resolved on 2026-12-04 (lifecycle issue #1350): new FR-013 sends every refusal (FR-003/FR-004) or diff rejection (FR-005), whichever job detects it, down today's failure arm (`auto-update:failed` label and `failed=<version>` hold until a maintainer removes the label); FR-007 makes `e2e-stage`'s refusal of `e2e-agent`'s pass claim gating, so `verify`'s end-to-end tier fails, and FR-012's amendment of spec 034's contract includes that change (new User Story 2 scenario 6, SC-004 and Edge Cases updated).
- The feature is about CI job boundaries and credentials, so job, artifact and token vocabulary is the domain language here, not an implementation choice. Which gate holds the rule and how jobs are classified is left to the plan.
- Items marked incomplete require spec updates before `/speckit-clarify` or `/speckit-plan`

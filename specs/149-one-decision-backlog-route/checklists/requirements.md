# Specification Quality Checklist: Board loop asks one owner decision on the backlog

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

- The spec names existing repository artefacts (#889, `bl-` identifiers, the route backstop's verdict names, Board status) because they are the surfaces the owner works with; build details (annotation literal, edit op, fixtures, schema names) are deferred to the plan stage in Assumptions.
- The four open findings of spec 130's review round 2 are settled in FR-004, FR-004a, FR-005a, FR-005b, SC-001 and the Background's clarify-clause sentence.
- No open clarification questions: the owner's Q2 answer and constitution X decision carry over from spec 130, and the two round-1 spec review questions were answered on #1249 (2026-12-04): an answered line is taken ahead of other backlog lines (FR-005c, SC-005), and a Custom answer is routed again through the route step and backstop as a stated exception to FR-005a (FR-009).
- The three round-2 spec review questions were answered on #1249 (2026-12-04): every offered option's draft must pass the route backstop before it is offered, fewer than two passing options means a `spec-proposal`, and a final-diff backstop failure after the answer is recorded on #889 and filed as a `spec-proposal` citing the answer (FR-001a, FR-006a, FR-007); the topmost answered line goes first, SC-005 names the backlog-lines switch and kill switch as further delays, and FR-005c states the amendment to spec 121's `contracts/backlog-lines.md` selection rule; a Custom answer is only the Custom line's text, fenced as untrusted data, with the rest of the reply ignored (FR-004, FR-009).
- The round-3 spec review question was answered on #1249 (2026-12-04): a line hold on an answered line keeps its `bl-` identifier and bound option, and its release returns the line to answered with no second question, as an amendment to spec 121's release rule for this one state (FR-005d, SC-004, Story 1 scenario 11).
- The round-4 spec review question was answered on #1249 (2026-12-04, option B): deleting a held answered line's annotation token by hand is a release, and the loop restores the `bl-` identifier and bound option from its App-authored line marker on #889 (FR-005d); deleting an unheld answered line's token withdraws the answer and the line is routed afresh (FR-005e); SC-004 excludes withdrawn lines (Story 1 scenarios 12 and 13). No [NEEDS CLARIFICATION] markers remain.

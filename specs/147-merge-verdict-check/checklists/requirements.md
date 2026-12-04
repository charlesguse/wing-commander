# Specification Quality Checklist: The Merge-Evidence Verdict Decides Merges, and a Check Carries It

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

- The three clarification questions (FR-007 session fix-PR conflict, FR-008 status vs check run, FR-012 visibility while the existing App posts) were answered on #1509 on 2026-12-04 and folded into the spec: the verdict wins over the standing fix-PR rule, the status is a commit status, and only a passing status is posted, under the final name.
- The four round-2 questions were answered on #1509 on 2026-12-04 and folded in: the status is posted by a separate posting App with only Commit statuses: write from the start, with no `github.token` or existing-App phase and no later swap (FR-014, SC-004; the owner's correction of the round-2 Q1 answer, made in chat on 2026-12-04, replaced the earlier `github.token` choice); a passing status is overwritten with failure when the same head's verdict later fails, only on heads once marked passing (FR-008, FR-012); mergers read the verdict only, never the status (FR-001, FR-002, Edge Cases); and the audit gets a dedicated read-only Administration credential documented in `docs/setup.md` (FR-023). No markers remain. Protected-environment naming is left to the plan.
- The three round-3 questions were answered on #1509 on 2026-12-04 and folded in: FR-019 gains a fifth state, "active (bypass list not empty)", never reported as enforced; FR-023's credential is a dedicated GitHub App with only Administration: read, its key held only by the audit job (Principle V); and the claim that the posting job never blocks a merge is limited to before the ruleset is applied, after which a GitHub refusal is handed to a maintainer under spec 115's board-merge contract (Edge Cases). The posting job's timing is left to the plan. The round's two other findings (fresh verdict at merge time; FR-018 counting an overwritten status as absent) were already in the spec. No markers remain.
- The round-4 question was answered on #1509 on 2026-12-04 and folded in: a session computes its fix PR's verdict fresh, by running the shared merge-evidence code on a freshly fetched snapshot of the exact head through a command-line entry point the plan provides, and a stored ledger record never authorizes its merge (FR-007, User Story 1 scenario 5, Assumptions). The entry point's name and shape are left to the plan. No markers remain.
- The second round-4 question was answered on #1509 on 2026-12-04 and folded in: the lifecycle gate's kill switch (`WING_COMMANDER_LIFECYCLE_REVIEW_GATE_PAUSED`) stays in the merger as a switch, named in FR-002 beside `WING_COMMANDER_LIFECYCLE_AUTO_MERGE`, and FR-022's "solely from the verdict" covers merge conditions, not the merger's own switches. The round's out-of-scope note was also folded: the "Ruleset applied, fresh verdict passes, status not yet posted" edge case now cites spec 062's `readiness-and-merge.md` ("On failure") for the lifecycle gate's refusals and spec 115's board-merge contract only for the board loop's. No markers remain.
- The feature's subject is GitHub merge enforcement, so GitHub concepts (commit status, check run, ruleset, App) are the domain, not an implementation choice; names of files, scripts and the status itself are left to the plan.

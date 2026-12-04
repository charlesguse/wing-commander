# Specification Quality Checklist: Agent grants that cannot write under .git or apply labels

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

- Both clarifications resolved on 2026-12-04 (#1505): FR-002 is both removal and routing through the read-only wrapper (Q1: C, from precedent); FR-005 moves the new-spec route's issue creation and labelling into a deterministic post-agent step (Q2: C, owner's choice). See the spec's Clarifications section.
- Round-1 review questions resolved on 2026-12-04 (#1505), all Option 1: intake's root-lifecycle labelling moves to deterministic steps and its agent loses `gh issue edit`/`gh label create` (FR-006); FR-002 covers only git commands with a write-to-file option (log, diff, show and similar), and status/ls-tree/branch may stay raw (FR-002); denies are appended after composition so adopter `extra-allowed-tools`/`allowed-tools-override` cannot reopen them (FR-001, FR-004); FR-007 renders the three denies for every caller, replacing spec 090's write-boundary-mechanism §2 empty-list rendering and spec 114's root-lifecycle clause, with both contracts and Gate 133's empty fixtures updated in the same change.
- Round-2 review questions resolved on 2026-12-04 (#1505), all Option 1: FR-005's deterministic post-agent step also applies `permission-request` to the needs-permission route's PR, and the act agent's `gh pr edit`/`gh pr create --label` grants are confined or removed (FR-004, FR-005, SC-003); the adopter-input guarantee covers re-grants of the named command prefixes only, with broad grants (bare `Bash`, `Bash(git:*)`, `Bash(gh:*)`) recorded as an accepted residual gap (FR-001, FR-004, Assumptions); FR-006's `spec-request` check covers issue labels only.
- Round-3 review questions resolved on 2026-12-04 (#1505): a manual-step-permission step that needs a command FR-004 removes is no longer `performed:true` and routes to `needs-permission` or `performed:false` with a reason, with SC-005 recording the narrower performed set as intended (FR-004, SC-005); FR-006's intake `gh issue edit`/`gh label create` denies are appended after composition on every intake run, root and subfolder, so adopter re-grants cannot reopen them, with broad grants the accepted residual gap (FR-006).
- The feature is about the pipeline's own tool grants. Naming the commands, labels and paths being bounded (`git log --output`, `spec-request`, `.git/`) states the requirement itself, not an implementation choice. Gate names, file layout and how the pristine wrapper copy reaches write-capable stages are left to the plan.
- The third in-scope item was confirmed against main on 2026-12-04. In `wing-commander-tool-args/action.yml` the three root denies are added only under the subfolder-project branch. FR-007/FR-008 therefore stand without a clarification.
- `.specify/feature.json` was not written: the CI intake run may not edit files outside the spec directory.

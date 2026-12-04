# Specification Quality Checklist: Directed Board-Loop Runs Honour Board Exclusion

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

- The one clarification (FR-003: which aimable stages honour the exclusion
  rule on a directed run) was answered on lifecycle issue #1231: triage,
  review and readiness honour it; prove, including the stranded-proof
  recovery dispatch, is exempt.
- The round-2 clarification (a hand-merged stalled item whose proving
  issue still carries `board:stalled`) was answered on #1231 with option
  A: the directed proof run stands down, the prove step records the
  not-proven-on-exclusion outcome naming `board:stalled`, and the
  maintainer removes the label and re-dispatches the proof. Folded into
  FR-005, the Edge Cases and the Assumptions.
- The round-3 clarification (the outcome when a prove-dispatched directed
  run fails because it cannot read its issue) was answered on #1231 with
  option 1: the prove step records the not-proven-on-exclusion outcome
  with the reason `unreadable`, not `failure`. Folded into FR-004, FR-005,
  FR-009, the Edge Cases and the Key Entities.
- The round-4 clarification (whether a directed prove run aimed at a
  stalled proving issue stands down on `board:stalled`) was answered on
  #1231 with option 1: the `board:stalled` stand-down applies only to
  directed triage, review and readiness runs; a directed prove run stays
  exempt and goes ahead as today. Folded into FR-005, the Edge Cases and
  the Clarifications. No markers remain.
- The spec names existing repository concepts (aimable stages, the
  exclusion rule, label names) because they are the domain vocabulary of
  this feature, not implementation choices.

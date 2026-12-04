# Specification Quality Checklist: Order the final-PR merge after finalize's last write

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

- Both clarifications resolved 2026-12-04 (#1365): FR-006 scope is harness-only (option A); FR-007 mechanism is that the harness waits for the issue's current finalize run to complete (option D), with FR-007a requiring the right run (re-runs, refresh runs) and no stale-run license.
- Three further clarifications resolved 2026-12-04 (#1365): a failed or cancelled current finalize run means no merge and a `fail-wrong-output` verdict naming the run and its conclusion (FR-007b, SC-006); this feature amends the live specs/006 finalize-workflow contract to the shipped flip-first order (FR-007c); SC-004's added delay is measured from the finalize run's completion (within one poll interval). 
- Two further clarifications resolved 2026-12-04 (#1365): when a failed finalize run leaves `stage:stalled`, the harness's existing stall verdict (`fail-incomplete`) stands and FR-007b's `fail-wrong-output` applies only when the issue does not reach `stage:stalled` (US1 scenario 3, SC-006); FR-007b and SC-006 cover any non-success conclusion (`timed_out`, `startup_failure` and the rest), so no unsuccessful run waits out the allowance.
- Two round-3 clarifications resolved 2026-12-04 (#1365): a current finalize run that never completes is waited on for at most `GATE_BLOCKED_ALLOWANCE_SECONDS`, measured from when the issue first carries `stage:review` with the PR mergeable, then the attempt ends `fail-wrong-output` naming the run and its status (FR-007d, US1 scenario 6, SC-007); SC-004 is measured from the later of the finalize run's completion and the PR becoming mergeable with its checks reported. The reviewer's note about a row for the new verdict in the specs/055 verdict-extension contract is left for the plan stage. No [NEEDS CLARIFICATION] markers remain.
- The feature is pipeline plumbing, so the spec names the workflows, labels and files it concerns; those are the subject of the feature, not implementation choices. How the harness finds the current finalize run is left to the plan.

# Specification Quality Checklist: After Each Merge, Re-drive One Run That Reaches the Change and Record It as a Candidate Proof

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

- The three clarifications posted to lifecycle issue #1444 are resolved (owner's answers, 2026-12-04): FR-006 dispatches only runs with no agent; FR-012 lists an unconfirmed candidate after one day; FR-016 uses `GITHUB_TOKEN` with `actions: write` and `pull-requests: write` on the single dispatch-and-record job. See the spec's Clarifications section.
- The second round of three clarifications on #1444 is resolved (answers of 2026-12-04): FR-005 treats `board-loop.yml` as not dispatchable unattended; FR-011 keeps a one-word attempt status in the names-only form and requires spec 124's live contract `proof-list-report.md` to be updated in the same change; FR-011 counts a finished run from either mechanism as a candidate. No [NEEDS CLARIFICATION] markers remain.
- The third round of two clarifications on #1444 is resolved (answers of 2026-12-04): FR-006 defines agent-bearing as a job passing a model credential to the agent action; FR-002 narrows the dispatchable set (removing `board-loop.yml` and agent-bearing wrappers) before `redrive_target` picks, and FR-005's "not dispatchable unattended" applies when only `board-loop.yml` reaches the change. The spec review's third finding is folded in: FR-002 requires a run on a commit that contains the merge. No [NEEDS CLARIFICATION] markers remain.
- The spec review's round-3 question on #1444 is resolved (answer of 2026-12-04): a dispatched run is a candidate only when it ends success or failure; any other conclusion (cancelled, timed_out, skipped, …) gets FR-008's set-apart notice, and FR-007, FR-011, the Set-apart notice entity and US1 scenario 2 say so. The round's other finding is folded in: US1's narrative says the run is on a commit that contains the merge, matching FR-002. No [NEEDS CLARIFICATION] markers remain.
- The spec review's round-4 question on #1444 is resolved (answer of 2026-12-04): FR-010 drops the relocation branch and keeps every record and notice on the merged pull request, since `GITHUB_TOKEN` comments start no workflow and comment-triggered stages ignore bots; FR-016 and FR-011 are unchanged. The round's other finding is folded in: US3 scenario 2 sets apart only a board-loop `prove`-step notice whose outcome is a set-apart one. No [NEEDS CLARIFICATION] markers remain.
- The spec review's round-5 question on #1444 is resolved (answer of 2026-12-04): paused wrappers are removed from the dispatchable set before `redrive_target` picks (FR-002, FR-005), and the "paused" notice is posted only when every otherwise dispatchable reaching wrapper is paused (US2 scenario 2). The round's other finding is folded in: FR-011 requires spec 124's live contract `proof-list-report.md` to cover the per-entry attempt status and the three attempt-status counts in both its full and names-only forms. No [NEEDS CLARIFICATION] markers remain.
- The issue's fifth clarify item (show set-apart attempts in the proof list) is resolved by FR-011 from the owner's stated wish (2026-12-02); its fourth (sharing one home with the board loop's prove step) is given a default in FR-003 and Assumptions.
- Names of existing shared helpers (`board_prove.actions_only`, `reaching_workflows`, `redrive_target`, `is_safe_redrive_target`) are cited only to require reuse from their one home, as spec 124 does; this is accepted in this repository's specs.

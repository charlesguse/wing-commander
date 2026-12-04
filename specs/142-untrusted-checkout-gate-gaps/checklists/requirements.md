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
- Two further clarifications were resolved on 2026-12-04, posted on lifecycle issue #1316:
  - Q1 (live `cp`/`mv` steps writing to environment-variable targets): option 2. FR-016 now resolves variables with a literal value in a step, job or composite `env:` before falling back to `.`, and stays fail-closed for the rest. FR-013 has the plan stage report the remaining flagged-job count before implement starts. FR-014, FR-015, the edge cases and the assumptions were updated.
  - Q2 (owner's answer, option 3): after a non-git placement, a cleaning re-checkout restores trust only when a recognised removal of the nested copy's directory comes first, so a planted `.git/` config or hooks cannot survive. After git checkout-style placements, FR-003 (i) and (ii) stand. FR-003, scenario 1.5, FR-004, FR-014 and the assumptions were updated.
- Three round-3 clarifications were resolved on 2026-12-04 (option 1 on each), posted on lifecycle issue #1316:
  - Q1: a restore counts for a later `./` step only when that step's `if:` carries no `always()`, `!cancelled()` or `failure()`, or is gated on the restoring step's success (FR-003, scenario 1.5, FR-004, FR-014, edge cases).
  - Q2: the removal-before-re-checkout rule after a non-git placement applies to every copy, the workspace root included (FR-003, scenario 1.5, FR-004, FR-014, the `.` cleaning-checkout edge case).
  - Q3: an `env:` literal is not used, and the variable is treated as unresolved, when the `run:` script reassigns it or an earlier step in the job writes `$GITHUB_ENV` (FR-016, FR-014, FR-015, edge cases, assumptions).
  - The reply also folded the composite path mapping: a `./` composite path inside a trusted copy resolves against the checked-in tree relative to that copy's root (FR-010); the exact rule and SC-003's audit listing are plan-stage notes.
- Two round-4 clarifications were resolved on 2026-12-04 (option 1 on each), posted on lifecycle issue #1316:
  - Q1: a restore counts for a later `./` step only when that step's `if:` has no status check other than `success()` (no `cancelled()`, no negated or compared `success()`, and none of `always()`, `!cancelled()`, `failure()`), or it is gated on the restoring step's success (FR-003, scenario 1.5, FR-004, edge cases).
  - Q2: only steps whose own `run:` text (or a walked composite step's) names `GITHUB_ENV` count as writing `$GITHUB_ENV`; writes from called scripts and remote actions are a known limit the contract names (FR-016, FR-014, edge cases, assumptions).
- One round-5 clarification was resolved on 2026-12-04 (option 1), posted on lifecycle issue #1316:
  - A later `./` step whose `if:` carries `always()` or another status check must be gated on the success of every restoring step: both the recognised removal and the cleaning re-checkout after a non-git placement, the guard alone under (ii). Gating on only one of the two does not count (FR-003, scenario 1.5, FR-004, edge cases).
- The feature is a gate over workflow files, so its subject matter (workflow steps, action names, git commands) is named in requirements as the domain, not as an implementation choice. How the gate is built is left to the plan.
- Items marked incomplete require spec updates before `/speckit-clarify` or `/speckit-plan`.

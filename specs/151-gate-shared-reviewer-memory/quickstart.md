# Quickstart: validating the move

Prerequisites: repository checkout, Python 3.

1. Unit and replay tests:
   `python .github/scripts/run-local-gates.py verify-script-unit-tests`
   Expect: #1557 replay gives one id in three records (SC-001); the uncited overlapping variant gets a new id and "possible repeat of <id>"; a seeded no-defect final PR is `clean` in one round (SC-002); a dismissed candidate re-raised under a new title is not counted (SC-004).
2. Verdict order: the test fails on the old order for `fix` and `final` (FR-015).
3. Budget: set `WING_COMMANDER_SHARED_REVIEW_ROUND_BUDGET` to another value; a `final` round still stops at 5, with pre-move rounds counted (FR-011).
4. Pause and dismissals: a `final` dispatch with either pause variable, or a non-empty `dismissals`, is refused with a summary line and no record (FR-006, FR-016).
5. Single home: `python .github/scripts/run-local-gates.py verify-lifecycle-gate-single-memory` passes, and fails when an old identity import is reintroduced (SC-005).
6. Full gate suite: `python .github/scripts/run-local-gates.py --jobs 4`.
7. After merge: `prove-after-merge` re-drives one gate run on a final PR and checks the shared record appears; SC-003 is read over the next 10 final PRs.

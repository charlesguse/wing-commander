# Quickstart: Validating Directed-Run Exclusion

Prerequisites: a checkout of the branch; Python 3.

1. Unit decision: run the fixture verifier for
   `board_eligibility.directed_admission()`:
   `python .github/scripts/run-local-gates.py verify-directed-run-exclusion`
   Expect: every exclusion reason (closed, `board:stalled`, a disposition,
   a lifecycle label, `auto-release:failed`, `auto-update:tracking`) is
   stood down; an admitted issue and a re-admitted duplicate proceed;
   unreadable/PR/non-numeric inputs fail.
2. Outcome: `python .github/scripts/run-local-gates.py verify-board-prove`
   Expect: `excluded` is chosen for stood-down and unreadable cases, never
   `success`; existing cases unchanged.
3. Table gate: add a stage to `aimable_jobs` in a scratch copy; the gate
   must fail naming it.
4. Live proof after merge (`prove-after-merge` skill): dispatch
   `board-loop.yml` with `directed-stage=triage` at an open
   `auto-release:failed` issue (or a fixture issue); expect the issue
   unchanged and a summary naming the reason.

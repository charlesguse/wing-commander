# Quickstart: validating feature health diagnosis

Prerequisites: a checkout of the branch; Python 3.

1. Run the gate against the checked-in fixtures:
   `python .github/scripts/run-local-gates.py verify-feature-diagnosis`
   Expect it to pass for SC-001 (two records over the five/two/three-build fixture), SC-004 (a second run adds none), SC-005 (permission fixtures fail), SC-006, SC-007, SC-008, SC-009 and SC-010.
2. Dry run on fixtures: the gate drives `plan_run` and `post_records` build by build from `.github/scripts/fixtures/feature-diagnosis/reports/sequences.json`; it lists only the failing feature as due, and not the healthy one. (The `due` subcommand itself reads reports and the episode record from GitHub; it is for the workflow, not for fixtures.)
3. After merge, dispatch `wing-commander-feature-diagnosis` with `gh workflow run`. Expect no repeat records on a second dispatch, and that the agent step does not run twice in a UTC day (see the `prove-after-merge` skill).
4. Set `WING_COMMANDER_FEATURE_DIAGNOSIS_PAUSED` (owner) and confirm that Board status shows "paused" and that the staleness job still runs.

Contracts: [contracts/diagnosis-record.md](contracts/diagnosis-record.md); entities: [data-model.md](data-model.md).

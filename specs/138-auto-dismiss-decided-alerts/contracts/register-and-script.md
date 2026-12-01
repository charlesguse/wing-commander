# Contract: register file and dismissal script

## Register file

Path `.github/decided-alert-classes.json`; JSON array; entry shape as in
`data-model.md`. Ships as `[]`. Any change to it is owner-merged (FR-011).

## Script `.github/scripts/dismiss_decided_alerts.py`

Environment: `GH_TOKEN` (the workflow's `GITHUB_TOKEN`), `GITHUB_REPOSITORY`,
`WING_COMMANDER_DECIDED_ALERTS_PAUSED`, `GITHUB_STEP_SUMMARY`.
Flags (test-only): `--register PATH`, `--alerts-json PATH` (replaces the
API listing), `--dry-run` (no writes).

Exit codes: `0` ok, paused or empty register; `1` any failure in
`data-model.md`'s "failed" rule. Output: markdown run summary listing, per
registered rule with open alerts, the alerts, precondition outcome and each
alert's disposition, plus the unregistered-untouched count (FR-012).

Writes: only `PATCH /repos/{repo}/code-scanning/alerts/{n}` with
`state=dismissed`, `dismissed_reason`, `dismissed_comment` = entry `note`.
No other write call. Alerts not `open` or of unregistered rules get none.

## Workflow `.github/workflows/dismiss-decided-alerts.yml`

Triggers: `workflow_run` (CodeQL, completed), `schedule` daily,
`workflow_dispatch`. One job, checkout of main, no PR code.
`security-events: write` on that job only. `run:` is a single script call.
Kill switch `WING_COMMANDER_DECIDED_ALERTS_PAUSED`.

## Gate

A new `verify-dismiss-decided-alerts.py` checks: the permission appears in
one job only; no checkout of `github.event.workflow_run.head_*`; the
register validates; the workflow has no inline dismissal logic. Registered
in the gate registry.

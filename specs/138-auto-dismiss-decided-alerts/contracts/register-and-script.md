# Contract: register file and dismissal script

## Register file

Path `.github/decided-alert-classes.json`; JSON array; entry shape as in
`data-model.md`. Ships as `[]`. Any change to it is owner-merged (FR-011).
The path has one home, `REGISTER_PATH` in
`.github/scripts/wc_decided_alert_register.py`; the script and the gate import
it, and no other script or workflow quotes it (Gate 112).

## Script `.github/scripts/dismiss_decided_alerts.py`

Environment: `GH_TOKEN` (the workflow's `GITHUB_TOKEN`), `GITHUB_REPOSITORY`,
`DECIDED_ALERTS_PAUSED` (the workflow sets it from
`vars.WING_COMMANDER_DECIDED_ALERTS_PAUSED == 'true'`; only `true` pauses),
`GITHUB_STEP_SUMMARY`.
Flags (test-only): `--register PATH`, `--alerts-json PATH` (replaces the
API listing), `--dry-run` (no writes).

Exit codes: `0` ok, paused or empty register; `1` any failure in
`data-model.md`'s "failed" rule. Output: markdown run summary listing, per
registered rule with open alerts, the alerts, precondition outcome and each
alert's disposition, plus the unregistered-untouched count (FR-012).

Writes: only `PATCH /repos/{repo}/code-scanning/alerts/{n}` with
`state=dismissed`, `dismissed_reason`, `dismissed_comment` = entry `note`.
No other write call, and no re-run of any check or workflow. Alerts not
`open` or of unregistered rules get none.

Check report: after dismissing, for each pull request whose alerts were
dismissed (`most_recent_instance.ref` = `refs/pull/N/merge`), the script
reads that pull request's head and the conclusions of its code-scanning
check runs (those of the `github-advanced-security` app, named after the
tool, e.g. `CodeQL`, and shown under the "Code scanning results" heading),
and adds one summary line with that state ("failure" when any failed, "in
progress" while one has no conclusion, or "not readable"). The line never
changes the exit code.

Precondition environment: the script's own environment without the
variables `gh` reads a token from (`TOKEN_VARS`: `GH_TOKEN`,
`GITHUB_TOKEN`, `GH_ENTERPRISE_TOKEN`, `GITHUB_ENTERPRISE_TOKEN`), so a
precondition never carries the job's token (owner decision, 2026-12-02).
Preconditions are offline gates; one that needs the token fails or is
unevaluable, and the run fails. The script's own API calls keep the token.
The precondition runs as the same user as the script, whose environment
still holds the token, so this keeps the token out of a precondition's way,
not out of its reach.

Time: each precondition runs for at most 600 s, and all of a run's
preconditions and `gh` calls together for at most 15 minutes (`RUN_BUDGET`,
counted from the script's start); a precondition reached after that is not
run and is unevaluable, and a `gh` call reached after it is not made and
fails (a listing, re-read or dismissal failure; the check report line reads
"not readable"), so the summary is still written before the job's 20-minute
timeout.

## Workflow `.github/workflows/dismiss-decided-alerts.yml`

Triggers: `schedule` daily and `workflow_dispatch`, and no other.
`permissions: {}` at workflow level. One job, checkout of main, no PR code;
its permissions are exactly `contents: read` and `security-events: write`.
`run:` is a single script call.
A dispatch from a branch other than the default branch is refused: the step
after the checkout is `./.github/actions/wing-commander-watch-guard`
(`default-branch: ${{ github.event.repository.default_branch }}`, no `refuse-on`,
no `switch-value`; the script reads the kill switch itself), and it ends the run
with a one-line error before the script step, so nothing is dismissed. The job
has no job-level `if:`, because a skipped job writes no message.
Kill switch `WING_COMMANDER_DECIDED_ALERTS_PAUSED`.

## Gate

A new `verify-dismiss-decided-alerts.py` checks: the triggers are exactly
`schedule` and `workflow_dispatch`; workflow-level permissions are `{}`;
the workflow has one job, and its permissions are exactly `contents: read`
and `security-events: write`; no checkout of
`github.event.workflow_run.head_*` or a pull-request ref; the register
validates; the workflow has no inline dismissal logic and no
`continue-on-error`; the job refuses a run off the default branch with the
`wing-commander-watch-guard` step, once, after the checkout, before the script
step, with no `if:` on the step, passing the default branch and not narrowed by
`refuse-on`, and the job has no job-level `if:`; the job's timeout leaves
at least 5 minutes after the script's precondition budget; every
`env:` variable in the workflow that carries the token or a secret (Gate
152's matcher) is in `TOKEN_VARS`; every process launch in the script other
than `Api._gh` passes `env=precondition_env()`, with `TOKEN_VARS` naming
`GH_TOKEN` and `GITHUB_TOKEN`; the script step's own `timeout-minutes`, if
any, leaves the same room; and lint-workflows.yml's `pull_request: paths:` filter matches the register, read in order so a
later `!` entry excludes it. Each rule has a mutation that fails without it.
Registered in the gate registry.

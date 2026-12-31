# Contract: register file and dismissal script

## Register file

Path `.github/decided-alert-classes.json`; JSON array; entry shape as in
`data-model.md`. Ships as `[]`. Any change to it is owner-merged (FR-011).
The path has one home, `REGISTER_PATH` in
`.github/scripts/wc_decided_alert_register.py`; the script and the gate import
it, and no other script or workflow quotes it (Gate 112).

## Scripts

Two halves, one per job (owner decision, 2026-12-03). The register's path,
its format (`read_register`, `validate_register`) and the verdicts file
(`verdicts_document`, `read_verdicts`) have one home,
`.github/scripts/wc_decided_alert_register.py`; neither half defines its
own.

### `.github/scripts/decided_alert_preconditions.py` (the `preconditions` job)

Environment: `VERDICTS_DIR` (the workflow sets it under `runner.temp`),
`CHECKOUT_COMMIT` (the checkout step's `commit` output),
`DECIDED_ALERTS_PAUSED`, `GITHUB_STEP_SUMMARY`; no token.
Flags (test-only): `--register PATH`, `--out PATH` (replaces
`$VERDICTS_DIR/verdicts.json`).

Runs every valid entry's precondition (argv, no shell, from the repository
root, output discarded, its process group killed when it ends): exit 0 is
`pass`, exit 1 is `fail`, exit 3 (`UNPROVEN_EXIT`) is `unproven` -- the
precondition ran and could not prove its fact either way, which is never a
pass and holds the class for the owner (spec 150, T-MF69) -- and a program
that cannot start, a timeout, a lost exit status or any other status is
`unevaluable`. Each runs for at most
600 s, and all of them together for at most 15 minutes
(`PRECONDITION_BUDGET`); one reached after that is not run and is
`unevaluable`, so the verdicts file and the summary are written before the
job's 20-minute timeout. Invalid entries are not run. Writes the verdicts
file (`data-model.md`) and a summary listing each verdict.

Exit codes: `0` whenever the verdicts file was written, whatever the
verdicts (a failed precondition is the `dismiss` job's to report; failing
here would skip the dismissals other entries earned); also `0` while
paused, when it runs nothing and writes an empty verdicts file. `1` when the
register cannot be read (not paused), `CHECKOUT_COMMIT` is not a commit SHA
(not paused), or the file cannot be written: the `dismiss` job is then
skipped and the run is red.

The boundary is the job, not the process: this job holds `contents: read`
and no credential, so a precondition cannot reach the write token, which
only the `dismiss` job holds. A precondition's verdict is only as
trustworthy as the owner-merged command itself; what the split guarantees
is that nothing the `preconditions` job produces reaches the write token
except as validated data about entries in the `dismiss` job's own read of
the register.

### `.github/scripts/dismiss_decided_alerts.py` (the `dismiss` job)

Environment: `GH_TOKEN` (the workflow's `GITHUB_TOKEN`), `GITHUB_REPOSITORY`,
`VERDICTS_DIR`, `CHECKOUT_COMMIT` (the checkout step's `commit` output),
`DECIDED_ALERTS_PAUSED` (the workflow sets it from
`vars.WING_COMMANDER_DECIDED_ALERTS_PAUSED == 'true'`; only `true` pauses),
`GITHUB_STEP_SUMMARY`.
Flags (test-only): `--register PATH`, `--verdicts PATH`, `--alerts-json
PATH` (replaces the API listing), `--dry-run` (no writes).

Runs no register command: its only process launch is the `gh` call in
`Api._gh`. It reads the register itself, validates it, and reads the
verdicts file with `read_verdicts`. An open alert is dismissed only when its
entry is valid in this read, the file's `register_sha256` matches this
read's register, its `commit` matches this job's own checkout, and the
entry's record says `pass`. A valid entry with no record is `unevaluable`.
An `unproven` entry's open alerts are left open as
`left-open:precondition-unproven`, for the owner. The summary names it as
held for the owner and it does not fail the run (spec 150 T-MF106).
A `fail` or `unevaluable` entry fails the run whether or not its rule has
an open alert (FR-005, SC-004). A missing, unreadable or malformed file, a record
naming no valid entry, an extra key, a wrong type, a duplicate record, a
hash mismatch or a commit mismatch (`main` moved between the jobs, or
moved before a "Re-run failed jobs" handed this job an earlier attempt's
verdicts; with `main` unmoved those verdicts are this commit's and stand)
rejects the whole file: every entry is `unevaluable`, nothing
is dismissed, the summary says why and the run fails.

Exit codes: `0` ok, paused, or empty register with a valid verdicts file;
`1` any failure in `data-model.md`'s "failed" rule. Output: markdown run
summary listing, per registered rule with open alerts, the alerts,
precondition outcome (the verdict, with its detail when not `pass`) and
each alert's disposition, plus the unregistered-untouched count (FR-012).

Writes: only `PATCH /repos/{repo}/code-scanning/alerts/{n}` with
`state=dismissed`, `dismissed_reason`, `dismissed_comment` = entry `note`.
No other write call, and no re-run of any check or workflow. Alerts not
`open` or of unregistered rules get none. An alert that is only on a pull
request has a null `state` when read by number: it counts as `open` only
when `dismissed_at` is null and `most_recent_instance.state` is `open`.

Check report: after dismissing, for each pull request whose alerts were
dismissed (`most_recent_instance.ref` = `refs/pull/N/head` or
`refs/pull/N/merge`), the script
reads that pull request's head and the conclusions of its code-scanning
check runs (those of the `github-advanced-security` app, named after the
tool, e.g. `CodeQL`, and shown under the "Code scanning results" heading),
and adds one summary line with that state ("failure" when any failed, "in
progress" while one has no conclusion, or "not readable"). The line never
changes the exit code.

Time: all of the run's `gh` calls together take at most 10 minutes
(`DISMISS_BUDGET`, counted from the script's start), each at most 120 s; a
call reached after that is not made and fails (a listing, re-read or
dismissal failure; the check report line reads "not readable"), so the
summary is still written before the job's 15-minute timeout.

## Workflow `.github/workflows/dismiss-decided-alerts.yml`

Triggers: `schedule` daily and `workflow_dispatch`, and no other.
`permissions: {}` at workflow level. Exactly two jobs, each checking out
main (`ref: ${{ github.event.repository.default_branch }}`,
`persist-credentials: false`), no PR code:

- `preconditions`: permissions exactly `contents: read`; no token, secret
  or id-token anywhere in it, no `environment:`, no `outputs:`. Steps:
  checkout, refusal, one `run:` calling `decided_alert_preconditions.py`,
  then `actions/upload-artifact` of `verdicts.json` as
  `decided-alert-verdicts` (`if-no-files-found: error`, `overwrite: true`
  so a "Re-run all jobs" can upload again under the same name). 20-minute timeout.
- `dismiss`: `needs: preconditions`; permissions exactly `contents: read`
  and `security-events: write`. Steps: checkout, refusal,
  `actions/download-artifact` of `decided-alert-verdicts` into
  `${{ runner.temp }}/decided-alert-verdicts` (never the checkout), one
  `run:` calling `dismiss_decided_alerts.py`. 15-minute timeout. The
  same-run download needs no `actions: read`: download-artifact reads the
  current run's artifacts by default without `github-token` (its README),
  as `auto-update-spec-kit.yml`'s `contents: read` `verify` job does.

A dispatch from a branch other than the default branch is refused in each
job: the step after the checkout is
`./.github/actions/wing-commander-watch-guard`
(`default-branch: ${{ github.event.repository.default_branch }}`, no
`refuse-on`, no `switch-value`; the scripts read the kill switch
themselves), and it ends the job with a one-line error before its script
step, so nothing runs or is dismissed. No job and no step has an `if:`: a
skipped job writes no message, and the default `success()` is what keeps
`dismiss` from running after a failed or cancelled `preconditions` job.
Kill switch `WING_COMMANDER_DECIDED_ALERTS_PAUSED`.

## Gate

`verify-dismiss-decided-alerts.py` checks: the triggers are exactly
`schedule` and `workflow_dispatch`; workflow-level permissions are `{}`;
the jobs are exactly `preconditions` and `dismiss`, with exactly the
permissions above, so only `dismiss` holds a write permission;
`preconditions` is credential-free by Gate 152's own rule
(`credential_problems`; Gate 152's `CREDENTIAL_FREE_JOBS` holds it too) and
declares no `outputs:`; `dismiss` needs `preconditions`; no job and no step
has an `if:`; each job's only `run:` step is one call to its own half;
`dismiss` downloads under `${{ runner.temp }}`; no checkout of
`github.event.workflow_run.head_*` or a pull-request ref; each job refuses
a run off the default branch with the `wing-commander-watch-guard` step,
once, after the checkout, before its script step, passing the default
branch and not narrowed by `refuse-on`; no `continue-on-error`; each job's
timeout (and its script step's, if any) leaves at least 5 minutes after
its half's time budget; each job's script step takes `CHECKOUT_COMMIT` from
that job's own checkout step's `commit` output, its one checkout of the
default branch by name (never `github.sha`, which a re-run keeps); the upload has
`overwrite: true`; `dismiss_decided_alerts.py` launches no process
outside `Api._gh`, which launches only `gh`, and neither imports the
preconditions half nor names `run_precondition`; neither half defines its
own register reader or validator; the register validates; and
lint-workflows.yml's `pull_request: paths:` filter matches the register,
read in order so a later `!` entry excludes it; every `WING_COMMANDER_*_PAUSED`
switch the workflow reads has its row in `docs/setup.md` §3. Each rule has a mutation
that fails without it, with that rule's own message. Registered in the
gate registry.

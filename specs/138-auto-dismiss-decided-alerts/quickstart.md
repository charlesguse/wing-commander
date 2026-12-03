# Quickstart: 138-auto-dismiss-decided-alerts

Prerequisite: FR-011e's prerequisite PRs are on main.

1. Fixture tests (one per failure branch, FR-015): run the new test module
   through `python .github/scripts/run-local-gates.py <name>` for the
   dismissal script's gate. Expect: pass-and-dismiss, failed precondition,
   unevaluable precondition (missing script, crash, timeout), malformed
   entry, duplicate rule, failed listing, refused dismissal, unregistered
   rule, not-open alert, possibly-reopened alert, empty register, paused;
   a missing verdict, and a rejected verdicts file (missing, unreadable,
   hash mismatch, unknown rule, extra key, wrong type); and the dismissal
   half running no precondition even when the register names one.
2. Both halves against fixtures:
   `CHECKOUT_COMMIT=$(git rev-parse HEAD) python .github/scripts/decided_alert_preconditions.py --register <fixture> --out <dir>/verdicts.json`,
   then
   `CHECKOUT_COMMIT=$(git rev-parse HEAD) python .github/scripts/dismiss_decided_alerts.py --dry-run --register <fixture> --verdicts <dir>/verdicts.json --alerts-json <fixture>`,
   and read both summaries against `contracts/register-and-script.md`.
3. After the owner merges the final PR, `gh workflow run
   dismiss-decided-alerts.yml` with the empty register: expect a green run
   whose `preconditions` job uploads an empty verdicts file and whose
   `dismiss` job says nothing to dismiss.
   Then dispatch it from another branch (`gh workflow run
   dismiss-decided-alerts.yml --ref <other-branch>`): expect the
   `preconditions` job to fail at its "Refuse a run off the default branch"
   step with the one-line error naming the ref, no later step to run, and
   `dismiss` to be skipped.
4. Live proof (`prove-after-merge`), once the owner adds an entry: dispatch
   the workflow (or wait for the daily run) and check the alert shows a
   dismissal with the entry id in its note, reopening it keeps it open on
   the next run, and the summary's line for the pull request reports its
   code-scanning check state (green by itself, per R5; the run re-runs
   nothing).

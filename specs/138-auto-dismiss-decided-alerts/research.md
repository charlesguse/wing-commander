# Research: 138-auto-dismiss-decided-alerts

No `[NEEDS CLARIFICATION]` markers remain in spec.md. Decisions below are
the plan stage's own; those marked **(plan decision)** were made without
clarification and are listed on the lifecycle issue.

## R1. Trigger after analysis (FR-002)

- Decision: `workflow_run` on the code-scanning analysis workflow
  (`completed`), plus `schedule` (daily, 05:23 UTC, off the hour) and
  `workflow_dispatch`. **(plan decision)**
- Rationale: `workflow_run` always executes the workflow file from the
  default branch, with a token the pull request cannot influence. This is
  what FR-009 needs. The repository has no CodeQL workflow file (a search of
  `.github/` finds none), so analysis is the default setup, which runs as a
  dynamic workflow named `CodeQL`. The `workflow_run.workflows` list names
  it. Whether GitHub fires `workflow_run` for dynamic workflows is
  verified after merge (`prove-after-merge`); the daily schedule is the
  safety net either way (FR-002 already says so).
- Alternatives: `check_suite`/`code_scanning_alert` events (the latter has
  no PR-head context and fires per alert, so it multiplies runs); schedule
  only (slow: red PR check for up to a day).

## R2. Single job, main only, own token (FR-009)

- Decision: one job `dismiss`, `actions/checkout` of the default branch
  (`ref: main`, `persist-credentials: false`), permissions
  `contents: read`, `security-events: write`, `actions: write` only if R5's
  fallback is needed. Dismissal uses `GITHUB_TOKEN`. Summary-only steps
  need nothing else. **(plan decision)**
- Rationale: matches the owner decision in FR-009. A `workflow_run` job
  never checks out `github.event.workflow_run.head_*`.
- Alternatives: a second reporting job (rejected: FR-009 says no other job
  holds the permission, and one job keeps the summary and the writes in the
  same run).

## R3. Shared logic home: one Python script

- Decision: all logic lives in `.github/scripts/dismiss_decided_alerts.py`
  (stdlib only). The workflow's `run:` is one line invoking it. The script
  does register validation, alert listing, precondition execution,
  dismissal, and the summary. Alert I/O goes through `gh api` (the
  `GITHUB_TOKEN` is passed as `GH_TOKEN`), behind a small function that
  tests replace. **(plan decision)**
- Rationale: CLAUDE.md "Shared logic has exactly one home"; Principle IX
  (deterministic code decides, FR-008); testable with fixtures (FR-015).
- Alternatives: inline jq/shell in the workflow (untestable; a pasted-copy
  risk).

## R4. Register format and location (FR-001, FR-010)

- Decision: `.github/decided-alert-classes.json`, a JSON array of entries
  `{id, rule_id, precondition, reason, note}`. `precondition` is an argv
  list run from the repository root with a 600 s timeout and no shell;
  exit 0 means proven. Valid `reason` values: `false positive`,
  `won't fix`, `used in tests` (the three the API accepts). The note must
  contain the entry `id` so the dismissal names its entry (FR-007) and
  must be at most 280 characters (the API's comment limit). **(plan
  decision)**
- Rationale: JSON matches the other `*-waivers.json` registers and needs no
  YAML dependency. Argv-without-shell removes injection from a public file.
- Initial contents: the spec says "the classes that motivated the issue"
  but does not name them. The register ships as an empty array `[]`
  (FR-012 covers "register is empty"); the owner adds entries on their word
  (FR-011). **(plan decision)**
- Alternatives: YAML (new dependency); register inside the workflow file
  (mixes data and logic, and a workflow edit is not a register-path edit
  for FR-011).

## R5. Does a dismissal re-evaluate the PR's red check? (FR-016)

- Decision: assume yes, then prove it, with a built-in fallback.
  **(plan decision)** GitHub documents that the "Code scanning results"
  check on a pull request reflects the state of the alerts it reports, and
  that dismissing an alert there stops it counting. It cannot be proven from
  this checkout without live alerts, so the plan makes proof part of the
  deliverable: after dismissing, the script re-reads the check runs named
  "Code scanning results" on the PR heads of the dismissed alerts (alert
  `most_recent_instance.ref` of the form `refs/pull/N/merge`). If one is
  still `failure`, it reports it in the summary (visible, non-fatal) and
  `RERUN_ON_STALE_CHECK` (default on) re-runs the analysis run via
  `gh run rerun --failed`, which needs `actions: write` in that same job.
  Quickstart records the live run that settles which path happens.
- Rationale: FR-016 requires the workflow to cause re-evaluation if
  dismissal alone does not. Doing the check and rerun in code settles it
  without a manual step.
- Alternatives: always rerun (costly, unneeded if GitHub re-evaluates);
  never rerun (may leave PRs red, violating FR-016).

## R6. Sticky reopen (FR-011a, Story 3.3)

- Decision: the alert API exposes no dismissal history once an alert is
  reopened (`dismissed_at` and `dismissed_by` go null), and FR-009 forbids
  any write permission for a durable ledger. So the script uses a
  conservative signal: an open alert whose `updated_at` is later than its
  `created_at` while `dismissed_at` is null may have been reopened, and is
  skipped and reported as "possibly reopened by a maintainer". A fresh
  alert (`updated_at == created_at`) is dismissable. This errs toward
  leaving an alert open and can never re-dismiss a reopened one.
  **(plan decision)**
- Rationale: the safe direction for a heuristic is leaving an alert open,
  which the summary names so the owner can dismiss by hand.
- Risk R-1: `updated_at` may also move when a later analysis adds an
  instance, so some never-dismissed alerts are skipped and reported (a
  loud, safe failure: the owner dismisses by hand as today). The
  quickstart measures this on a live alert; if it is common, the follow-up
  is a maintenance item. The implement stage must confirm the field
  behaviour against the live API before relying on it.
- Alternatives: persist a ledger (needs write access FR-009 forbids).

## R7. Failure visibility (FR-005, FR-013)

- Decision: any failed or unevaluable precondition, malformed or duplicate
  entry, listing failure, or refused dismissal makes the script exit 1 after
  finishing all other rules, so the job is red. The summary is written to
  `GITHUB_STEP_SUMMARY`. The step has no `continue-on-error`, so the job
  result is the visible signal. **(plan decision)**
- Alternatives: warning annotations only (rejected by Story 2.3).

## R8. Kill switch (FR-014)

- Decision: `WING_COMMANDER_DECIDED_ALERTS_PAUSED`, read from `vars` in the
  job's `if:`-free step env; the script prints "paused" to the summary and
  exits 0. Reading it in the script (not a job `if:`) lets the summary say
  so. **(plan decision)**

## R9. Merge-path refusals (FR-011, FR-011b-e)

- Decision: out of scope. Per FR-011e the refusal PR and amendment PR are a
  second feature already on main; this plan creates no change to merge
  paths, CLAUDE.md or the constitution. The register file ships in the
  final PR, which the owner merges.

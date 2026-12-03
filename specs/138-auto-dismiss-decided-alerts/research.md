# Research: 138-auto-dismiss-decided-alerts

No `[NEEDS CLARIFICATION]` markers remain in spec.md. Decisions below are
the plan stage's own; those marked **(plan decision)** were made without
clarification and are listed on the lifecycle issue.

## R1. When the workflow runs (FR-002)

- Decision: `schedule` (daily, 05:23 UTC, off the hour) and
  `workflow_dispatch`, and no other trigger. A session or the owner
  dispatches the workflow when a pull request's code-scanning check is
  red; otherwise the daily run catches the alert. **(owner decision,
  2026-12-02)**
- Rationale: this repository uses GitHub's default code-scanning setup,
  which has no workflow file (a search of `.github/` finds none), so there
  is no analysis workflow for a `workflow_run` trigger to name: Gate 2
  fails on `workflows: ["CodeQL"]` because no workflow has that name, the
  zizmor gate flags `workflow_run` as a dangerous trigger with no waiver,
  and nobody knows whether the event fires for the default setup's
  dynamic workflow. The plan's first decision (`workflow_run` on `CodeQL`,
  plus the schedule as a safety net) could not pass the gate suite, and the
  implement stage hit its cycle cap on it. Whether `workflow_run` fires for
  the default setup may be tested later, separately; this feature does not
  depend on it.
- Alternatives: `workflow_run` on the analysis (rejected above);
  `check_suite`/`code_scanning_alert` events (the latter has no PR-head
  context and fires per alert, so it multiplies runs); schedule only
  (rejected: a red pull request would wait up to a day with no way to
  start a run).

## R2. Two jobs, main only, own token (FR-009)

- Decision: two jobs, each with `actions/checkout` of the default branch
  (`ref: ${{ github.event.repository.default_branch }}`, `persist-credentials: false`),
  nothing at workflow level (`permissions: {}`). **(owner decision,
  2026-12-01; narrowed 2026-12-02: no `actions: write`; split 2026-12-03)**
  - `preconditions`: `contents: read` only, no token, secret or id-token
    in any env, no `environment:`. Runs every valid entry's precondition
    and uploads the verdicts file (data-model.md), tied to the register's
    sha256, as the artifact `decided-alert-verdicts`.
  - `dismiss`: `needs: preconditions`; exactly `contents: read` and
    `security-events: write`. Runs no register command; downloads the
    verdicts file into `runner.temp`, reads it strictly as data, and
    dismisses with `GITHUB_TOKEN`. The same-run download needs no
    `actions: read`: download-artifact's README says that by default it can
    "only download Artifacts within the current workflow run", needing
    `github-token` (with `actions: read`) only for another run or
    repository, and `auto-update-spec-kit.yml`'s `contents: read` `verify`
    job already downloads a same-run artifact that way.
- Rationale: matches the owner decision in FR-009. In one job, a
  precondition ran as the same user as the script holding the write token;
  stripping the token variables from its environment (2026-12-02) kept the
  token out of its way, not out of its reach. A job boundary does: the
  `preconditions` job's runner never holds the write token. No
  pull-request event starts the workflow, and both jobs check out `main`,
  so the scripts and register that run are main's. A precondition's
  verdict is only as trustworthy as the owner-merged command itself; the
  `dismiss` job accepts the file only for entries in its own read of the
  same register, so nothing the `preconditions` job produces can widen what
  is dismissed beyond that register.
- Alternatives: one job with the precondition's environment scrubbed
  (rejected 2026-12-03: same user, same runner as the token); a third
  reporting job (rejected: the two scripts write their own summaries, and
  the default `success()` gating already ends a run red without verdicts).

## R3. Shared logic home: one script per job, one register module

- Decision: the logic lives in two stdlib scripts, one per job:
  `.github/scripts/decided_alert_preconditions.py` (register validation,
  precondition execution, the verdicts file) and
  `.github/scripts/dismiss_decided_alerts.py` (register validation, reading
  the verdicts, alert listing, dismissal and the summary; its only process
  launch is `gh`). The register's format and the verdicts file live in
  `wc_decided_alert_register.py`, beside the register path. Each job's
  `run:` is one line invoking its script. Alert I/O goes through `gh api` (the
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

- Decision: yes, observed; the workflow re-runs nothing. **(owner
  decision, 2026-12-02)** On 2026-12-01 and 2026-12-02, after the alerts on
  a pull request's head were dismissed, that pull request's "Code scanning
  results" check turned green by itself, with no re-run and no new push.
  After dismissing, the script reads the check run named "Code scanning
  results" on the head of each pull request whose alerts it dismissed
  (alert `most_recent_instance.ref` of the form `refs/pull/N/merge`) and
  reports its state in the summary. A still-red check is reported only:
  it never changes what the run does or its outcome.
- Rationale: the owner approved `security-events: write` for this job and
  nothing more, so the re-run fallback the plan first chose
  (`RERUN_ON_STALE_CHECK`, `gh run rerun --failed`, which needed
  `actions: write`) is removed. The summary line costs two read calls and
  keeps the observation checkable on every run.
- Alternatives: re-run the analysis when the check is still red (rejected
  by the owner: it needs `actions: write`); no report (rejected: the report
  is cheap and shows if the observation ever stops holding).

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

- Decision: `WING_COMMANDER_DECIDED_ALERTS_PAUSED`, read from `vars` in
  each job's `if:`-free step env; each script prints "paused" to its
  summary and exits 0 (the `preconditions` job runs nothing and uploads an
  empty verdicts file). Reading it in the script (not a job `if:`) lets the summary say
  so. **(plan decision)**

## R9. Merge-path refusals (FR-011, FR-011b-e)

- Decision: out of scope. Per FR-011e the refusal PR and amendment PR are a
  second feature already on main; this plan creates no change to merge
  paths, CLAUDE.md or the constitution. The register file ships in the
  final PR, which the owner merges.

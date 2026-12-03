# Tasks: Dismiss owner-decided code-scanning alert classes automatically

**Input**: `specs/138-auto-dismiss-decided-alerts/` (plan.md, spec.md, research.md, data-model.md, contracts/register-and-script.md, quickstart.md)

**Tests**: Required. FR-015 demands a checked-in fixture for every failure branch (Principle VIII). Write each fixture test before the code it covers and see it fail first.

**Scope**: Only the dismissal workflow, script, gate, register file and docs row. The merge-path refusals, the CLAUDE.md "Ask first" line and the Principle X amendment are already on main (FR-011e); do not touch merge paths, CLAUDE.md or the constitution.

**Standing guidance (prose, not tasks)**: Before pushing, run the gates for each changed file by name (`python .github/scripts/run-local-gates.py <name>`); the full suite runs after the agent step. Workflow comments are load-bearing, so treat comment edits as code edits. Logic lives only in the script (single home); the workflow `run:` is one script call. Field constraints are defined in `data-model.md` and are cited, not restated.

## Format: `[ID] [P?] [Story] Description`

## Phase 1: Setup

- [x] T001 Create the register file `.github/decided-alert-classes.json` containing exactly `[]` (R4, FR-010)
- [x] T002 [P] Create the fixture directory `.github/scripts/tests/fixtures/dismiss-decided-alerts/` with a README-free set of JSON fixtures added by later tasks; confirm where existing script tests live with Glob and follow that convention for the test file path used below

---

## Phase 2: Foundational (blocks all stories)

**Purpose**: register validation, alert listing and the I/O seam every story uses.

- [x] T003 Write failing unit tests in `.github/scripts/test_dismiss_decided_alerts.py` for register validation: valid entry; missing/wrong-typed field; `reason` outside the set; `note` lacking `id`; `note` too long; duplicate `id`; duplicate `rule_id` (both entries invalid). Constraints per `data-model.md` `Register entry.id`, `Register entry.rule_id`, `Register entry.precondition`, `Register entry.reason`, `Register entry.note` (FR-013, FR-015)
- [x] T004 Create `.github/scripts/dismiss_decided_alerts.py` (stdlib only) with `--register`, `--alerts-json`, `--dry-run` flags, the register loader and validator satisfying T003; an unreadable register fails the run and dismisses nothing (contract: Script)
- [x] T005 [P] Add to `.github/scripts/dismiss_decided_alerts.py` the alert listing through `gh api` with full pagination behind one replaceable function; a listing error or partial page fails the run instead of returning an empty list; `--alerts-json` replaces it. Reads `Alert` fields from `data-model.md` (`number`, `state`, `rule.id`, `created_at`, `updated_at`, `dismissed_at`, `most_recent_instance.ref`) (FR-003)
- [x] T006 Write failing tests in `.github/scripts/test_dismiss_decided_alerts.py` for the listing-failure branch (API error, pagination failure) asserting exit 1 and no "nothing to dismiss" summary (FR-003, FR-015), then make them pass in the script
- [x] T007 Add the kill switch to the script: when `WING_COMMANDER_DECIDED_ALERTS_PAUSED` is set, write "paused" to `GITHUB_STEP_SUMMARY`, dismiss nothing, exit 0; add a test (FR-014, R8)
- [x] T008 Add the summary writer to the script: per registered rule with open alerts, the alerts, precondition outcome and each alert's disposition (`Alert disposition` in `data-model.md`), plus the unregistered-untouched count; empty register says so and exits 0; add tests (FR-012)

**Checkpoint**: validator, listing, pause and summary work with fixtures.

---

## Phase 3: User Story 1 - A decided alert is dismissed while its reason still holds (P1) 🎯 MVP

**Goal**: A passing precondition dismisses every open alert of the registered rule with the registered reason and note.

**Independent Test**: Fixture register with one entry whose precondition is `["true"]`-equivalent argv, fixture alerts of that rule; dry-run and fake-writer runs show the PATCH payload equals the entry's `reason` and `note`, and the summary lists the alerts as dismissed.

- [x] T009 [US1] Write failing tests in `.github/scripts/test_dismiss_decided_alerts.py`: passing precondition dismisses all open alerts of the rule (acceptance 1 and 3); PATCH body is `state=dismissed`, `dismissed_reason` from `Register entry.reason`, `dismissed_comment` from `Register entry.note`; no other write call is made (FR-004, FR-007)
- [x] T010 [US1] Implement in `.github/scripts/dismiss_decided_alerts.py` the precondition runner: argv from `Register entry.precondition`, no shell, repo-root cwd, 600 s timeout, exit 0 = pass; evaluated once per rule per run (FR-004, FR-008) (superseded by the two-job split, T031)
- [x] T011 [US1] Implement the dismissal write: only `PATCH /repos/{repo}/code-scanning/alerts/{n}`, replaceable seam for tests, honouring `--dry-run`; skip an alert whose state is no longer open when re-read just before the write, so a maintainer's concurrent dismissal is not overwritten (edge case, FR-006)
- [x] T012 [US1] Implement the post-dismissal check report from research R5: for dismissed alerts whose `most_recent_instance.ref` is `refs/pull/N/merge`, read that pull request's "Code scanning results" check run and add its state to the summary (still failing, another conclusion, or not readable); report only, never re-run anything or change the outcome; add tests with a fake API that has no re-run method, plus a test that the script carries no re-run call (FR-016, owner decision 2026-12-02)

**Checkpoint**: US1 works end to end against fixtures.

---

## Phase 4: User Story 2 - Refuse to dismiss once the reason stops holding (P1)

**Goal**: A failing or unevaluable precondition leaves the rule's alerts open and turns the run red.

**Independent Test**: Fixture register with a failing precondition and an open alert; alert untouched, summary names rule/alert/outcome, exit code 1.

- [x] T013 [US2] Write failing tests in `.github/scripts/test_dismiss_decided_alerts.py` for: precondition exits non-zero; precondition missing script; precondition crashes; precondition times out (use a short injected timeout). Each leaves all alerts of the rule open, names rule, alerts and outcome (`fail` vs `unevaluable`) in the summary, and exits 1 after finishing other rules (FR-005, FR-015, R7)
- [x] T014 [US2] Implement the failure dispositions `left-open:precondition-failed` and `left-open:precondition-unevaluable`, and the overall `failed` rule from `data-model.md` (`Run outcome`), in `.github/scripts/dismiss_decided_alerts.py`
- [x] T015 [US2] Write a failing test and implement `left-open:dismissal-refused`: a refused PATCH leaves the alert open, names the alert in the summary and exits 1 while other alerts are still processed (edge case, FR-015)
- [x] T016 [US2] Write a failing test and implement `left-open:malformed-entry`: a malformed or duplicate entry dismisses nothing for the rule it names, is reported as a failure, and does not stop other valid entries (FR-013, acceptance US4.2)

**Checkpoint**: every failure branch exits 1 with alerts left open.

---

## Phase 5: User Story 3 - Alerts outside the register are never touched (P1)

**Goal**: No write to unregistered, non-open, or maintainer-reopened alerts.

**Independent Test**: Mixed fixture; the fake writer receives calls only for registered open alerts with a passing precondition.

- [x] T017 [US3] Write failing tests in `.github/scripts/test_dismiss_decided_alerts.py`: unregistered open alert gets no write and is counted as `untouched:unregistered`; dismissed and fixed alerts get no write (`untouched:not-open`) even when their rule is registered (FR-006, FR-015)
- [x] T018 [US3] Implement the dispositions `untouched:unregistered` and `untouched:not-open` and the untouched count in the summary in `.github/scripts/dismiss_decided_alerts.py`
- [x] T019 [US3] Write failing tests and implement the sticky-reopen heuristic from research R6: an open alert with `dismissed_at` null and `updated_at` later than `created_at` is `left-open:possibly-reopened`, listed in the summary as reopened by a maintainer, and does not make the run fail; a fresh alert (`updated_at == created_at`) is dismissable (FR-011a, acceptance 3.3)

**Checkpoint**: only registered, open, fresh, proven alerts are ever written.

---

## Phase 6: User Story 4 - The owner adds a new decided class (P2)

**Goal**: The workflow, gate and docs make a register entry effective on the next run and keep the dismissal path constrained.

**Independent Test**: Workflow dispatch with a register entry takes effect; the verify gate passes on the repo and fails on mutated copies.

- [x] T020 [US4] Create `.github/workflows/dismiss-decided-alerts.yml`: triggers `schedule` daily at `23 5 * * *` and `workflow_dispatch`, and no other (owner decision 2026-12-02); `permissions: {}` at workflow level; one job `dismiss`; `actions/checkout` with `ref: ${{ github.event.repository.default_branch }}` (the gate `verify-untrusted-checkout-local-uses.py` trusts that ref, not a literal `main`, for the local composite) and `persist-credentials: false`; job permissions exactly `contents: read` and `security-events: write`; no checkout of any pull-request ref; a single `run:` calling `python .github/scripts/dismiss_decided_alerts.py` with env `GH_TOKEN` (`GITHUB_TOKEN`), `WING_COMMANDER_DECIDED_ALERTS_PAUSED` from `vars`; no `continue-on-error`; the step after the checkout is `./.github/actions/wing-commander-watch-guard` (default branch passed, no `switch-value`), which refuses a dispatch off the default branch before the script step, and the job has no job-level `if:` (FR-002, FR-009, R1, R2, R7, R8) (superseded by the two-job split, T033)
- [x] T021 [P] [US4] Create the gate `.github/scripts/verify-dismiss-decided-alerts.py` per the contract Gate section: triggers are exactly `schedule` and `workflow_dispatch`; workflow-level permissions are `{}`; one job, whose permissions are exactly `contents: read` and `security-events: write`; `security-events: write` appears in exactly one job; no checkout of `github.event.workflow_run.head_*` or PR refs; `.github/decided-alert-classes.json` validates through the script's validator; the workflow `run:` has no inline dismissal logic (a single script call); no `continue-on-error` on the script step; the job refuses a run off the default branch with the `wing-commander-watch-guard` step after the checkout and before the script step, and has no job-level `if:` (superseded by the two-job split, T034)
- [x] T022 [US4] Register the gate in the gate registry (find it with Grep for a sibling `verify-*.py` name, then add the entry the same way) and add a mutation test per check in the gate showing each fails on a broken copy with that check's own message, so the gate can fail its subject
- [x] T023 [P] [US4] Add the docs row to `docs/reference.md`: workflow name, triggers and daily schedule, kill switch `WING_COMMANDER_DECIDED_ALERTS_PAUSED`, register location `.github/decided-alert-classes.json`, that a session or the owner dispatches it when a pull request's code-scanning check is red, and that it re-runs nothing; follow that document's own update rule (FR-018)
- [x] T024 [US4] Add a test in `.github/scripts/test_dismiss_decided_alerts.py` that the shipped register `[]` yields exit 0 with the empty-register summary (FR-012)

**Checkpoint**: workflow, gate, docs and register complete.

---

## Phase 7: Polish

- [x] T025 [P] Run the gates for every changed file by name, including the new gate and any workflow-comment or reference-doc gates, and fix failures; the workflow touches `permissions` and has no `if:` (the refusal is a composite step, not an `if:`), so confirm whether the `review-step-gating` skill applies and apply it if any `if:` was added
- [x] T026 Walk `quickstart.md` against the fixtures and confirm each scenario is covered by a test; add any missing fixture

---

## Phase 7b: Two-job split (owner decision, 2026-12-03)

The precondition ran in the job that holds `security-events: write`, as the
same user as the script; stripping the token variables kept the token out
of its way, not out of its reach. The owner decided to split the workflow
into a credential-free `preconditions` job and a `dismiss` job that runs no
register command (FR-009, research R2).

- [x] T030 Move the register's format (`read_register`, `validate_register`) into `.github/scripts/wc_decided_alert_register.py`, beside `REGISTER_PATH`, and add the verdicts file there (`verdicts_document`, `read_verdicts`: exact keys and types, `detail` limited to the forms the runner writes, records only for valid entries, the register's sha256 must match) (data-model.md)
- [x] T031 Create `.github/scripts/decided_alert_preconditions.py`: pause, read and validate the register, run every valid entry's precondition (the runner moved from the dismissal script: argv, no shell, 600 s, process-group kill, lost exit status unevaluable) within `PRECONDITION_BUDGET` (15 minutes), write `$VERDICTS_DIR/verdicts.json` and a summary; exit 0 whenever the file was written, 1 when the register cannot be read or the file cannot be written (contracts/register-and-script.md)
- [x] T032 Reduce `.github/scripts/dismiss_decided_alerts.py` to the dismissal half: read its own register, read the verdicts file through `read_verdicts`, dismiss only for a valid entry whose verdict is `pass` (a missing record is unevaluable; a rejected file makes every entry unevaluable and fails the run); its only process launch is `Api._gh`; its `gh` calls share `DISMISS_BUDGET` (10 minutes); remove `precondition_env` and `TOKEN_VARS`, which no longer hold the boundary
- [x] T033 Split `.github/workflows/dismiss-decided-alerts.yml` into `preconditions` (`contents: read`, no credential, uploads the verdicts artifact, 20-minute timeout) and `dismiss` (`needs: preconditions`, `contents: read` + `security-events: write`, downloads the artifact under `runner.temp`, 15-minute timeout); the refusal in both jobs; no `if:` and no job outputs
- [x] T034 Rewrite `.github/scripts/verify-dismiss-decided-alerts.py` for the two-job shape (contract Gate section), each rule with a mutation that fails with its own message, and register `preconditions` in Gate 152's `CREDENTIAL_FREE_JOBS`
- [x] T035 Tests in `.github/scripts/test_dismiss_decided_alerts.py` for both halves: each verdict, a missing record, a rejected verdicts file (missing, unreadable, hash mismatch, stale register, unknown rule, a record for a malformed entry, extra keys, wrong types, duplicate record), the dismissal half running no precondition even when the register names one, and the preconditions half's records, empty register, pause, malformed entry, budget and failure exits
- [x] T036 Update docs/reference.md's row and spec.md FR-009 with a 2026-12-03 clarification; plan.md, research.md, data-model.md, quickstart.md and the contract to match

## Phase 8: Maintainer follow-up

- [ ] T027 [maintainer] After merge, dispatch one run with `gh workflow run dismiss-decided-alerts.yml` and record, per the `prove-after-merge` skill, that it ran green on `main` with the empty register: the `preconditions` job uploaded an empty verdicts file and the `dismiss` job, downloading it with no `actions: read`, said nothing to dismiss (quickstart step 3). Whether `workflow_run` fires for the default code-scanning setup is not part of this feature (R1)
- [ ] T028 [maintainer] Record on a live alert whether `updated_at` moves after a new analysis instance (R6, Risk R-1), and that the summary's check line for a pull request whose alerts were dismissed reports its code-scanning check state (R5), as quickstart describes
- [ ] T029 [maintainer] Merge this feature's final PR (the register file is owner-merged by FR-011)

---

## Dependencies & Execution Order

- Phase 1 then Phase 2 (T003 → T004 → T005..T008; T006 follows T005). All stories depend on Phase 2.
- US1 (T009–T012) is the MVP and builds the runner and writer that US2 and US3 extend, so US2 and US3 follow US1 in the same script file (same-file edits are sequential, not [P]).
- US4: T020 depends on the script existing (T004); T021 depends on T020; T022 on T021; T023 and T024 are independent of T021.
- Polish after all stories; Maintainer follow-up after merge.

## Parallel Opportunities

- T002 alongside T001; T005 alongside T003/T004 is not safe (same file), so run in order.
- T021 and T023 can proceed in parallel once T020 exists.

## Implementation Strategy

MVP = Phases 1–3 (register validator, listing, runner, dismissal). However US2 and US3 are P1 safety bounds, so do not ship the workflow (T020) before Phases 4 and 5 are complete. Then US4 (workflow, gate, docs), polish, and the maintainer proof.

**Totals**: 29 tasks. Setup 2, Foundational 6, US1 4, US2 4, US3 3, US4 5, Polish 2, Maintainer 3.

## Review Gate Round 1 Findings

- [x] Review finding: Dispatch from a non-default branch runs that branch's workflow YAML with security-events: write

  The workflow has no guard that github.ref is refs/heads/main, so a branch-edited run step executes with the write-scoped token, and the verify gate only inspects main's file.

  - .github/workflows/dismiss-decided-alerts.yml

  Detail: Other wrappers refuse non-default-branch dispatch; add a ref guard and have verify-dismiss-decided-alerts.py check for it.

- [x] Review finding: possibly_reopened treats any updated_at > created_at as a maintainer reopen

  Later analysis instances can bump updated_at, so alerts get labelled left-open:possibly-reopened, skipped, and the run exits 0 with the PR check still red.

  - .github/scripts/dismiss_decided_alerts.py

  Detail: The spec marks this field's behaviour as unverified (R6 Risk R-1).

- [x] Review finding: Failed get_alert re-read is reported as untouched:not-open

  A transient API error returns None, which is labelled 'not open'. The run stays green and the alert is never dismissed.

  - .github/scripts/dismiss_decided_alerts.py

  Detail: Distinguish read failure from not-open and set failed=True with left-open:reread-failed.

- [x] Review finding: Summary lists every historical non-open alert of a rule

  The unbounded list of untouched:not-open lines can exceed the step-summary size cap and hide the real dispositions.

  - .github/scripts/dismiss_decided_alerts.py

  Detail: Count non-open alerts instead of listing them.

- [x] Review finding: Precondition timeout can hang on grandchild processes holding the pipes

  subprocess.run with timeout kills only the direct child, so communicate() can block until the grandchildren exit and the job hits its 20-minute limit.

  - .github/scripts/dismiss_decided_alerts.py

  Detail: Use Popen with start_new_session=True and kill the process group, or redirect output to a file.

- [x] Review finding: pr_check_conclusion reads only the first page and takes the first match

  With more than 100 check runs, or with re-runs, the check may be missing or stale, so the report says 'not readable' or shows an old state.

  - .github/scripts/dismiss_decided_alerts.py

  Detail: Paginate, or use ?check_name= with filter=latest.

- [x] Review finding: ID_RE with $ accepts a trailing newline

  The pattern ^[a-z0-9-]+$ lets an id like 'ex\n' validate, against the [a-z0-9-]+ rule in the data model.

  - .github/scripts/dismiss_decided_alerts.py

  Detail: Use re.fullmatch or \Z.

- [x] Review finding: Head-ref gate strips refs/pull/ before scanning, so the HEAD_REF alternative never matches

  A run step that fetches refs/pull/N/merge is not caught, and comments mentioning the banned patterns trip the gate.

  - .github/scripts/verify-dismiss-decided-alerts.py

  Detail: Scan run: strings and with: values separately, and don't strip the pattern being searched for.

- [x] Review finding: Empty GITHUB_REPOSITORY is not rejected

  Without the env var, calls go to repos//code-scanning/..., and get_alert and pr_check_conclusion turn the errors into misleading not-open or not-readable lines.

  - .github/scripts/dismiss_decided_alerts.py

  Detail: Fail fast in main when GITHUB_REPOSITORY is empty and no fixture is supplied.

## Review Gate Round 2 Findings

- [x] Review finding: Alert listing omits PR refs

  code-scanning/alerts is called with no ref, so it defaults to the default branch and may miss alerts that exist only on refs/pull/N/merge, which the workflow exists to dismiss.

  - .github/scripts/dismiss_decided_alerts.py

  Detail: A PR-only alert is not listed, so the run reports 'Nothing to dismiss' and exits 0 while the PR check stays red.

- [x] Review finding: updated_at > created_at treated as possibly reopened (spec-bound: FR-011a/T019 fix the heuristic and make it non-failing; the summary already notes the PR check may stay red; a stronger signal needs the live R-1 evidence in T028)

  Any re-analysed alert has updated_at later than created_at, so it is skipped as 'possibly-reopened' and never dismissed, while the run stays green.

  - .github/scripts/dismiss_decided_alerts.py

  Detail: Needs a stronger reopen signal, such as the alert's state history, or the skip should count as a visible failure.

- [x] Review finding: Precondition exit 1 labelled precondition-failed (contract: exit 1 is "the reason does not hold"; any other status, a timeout or a missing program is unevaluable; a crash that exits 1 cannot be told apart, and both outcomes leave alerts open and fail the run)

  A crashing precondition script also exits 1, so a check that never ran is reported as a false repository fact.

  - .github/scripts/dismiss_decided_alerts.py

- [x] Review finding: Process group reaped only on timeout

  A precondition that exits normally can leave grandchildren running, because os.killpg runs only on timeout.

  - .github/scripts/dismiss_decided_alerts.py

- [x] Review finding: Gate tests continue-on-error by substring

  The text test over the whole workflow file also matches comments, so a comment mentioning it turns the gate red.

  - .github/scripts/verify-dismiss-decided-alerts.py

- [x] Review finding: gh api calls have no timeout

  Api._gh runs subprocess.run with no timeout, so a hung gh call blocks until the 20-minute job timeout.

  - .github/scripts/dismiss_decided_alerts.py

## Review Gate Round 4 Findings

- [x] Review finding: One PR with no code-scanning analysis fails the whole dismissal run

  list_alerts raises ListingError on any non-zero gh api exit for a per-PR ref, so a 404 for a PR with no analysis yet aborts the run and nothing is dismissed.

  - .github/scripts/dismiss_decided_alerts.py

  Detail: Treat a no-analysis 404 on a per-PR listing as an empty list, or tolerate per-PR failures.

- [x] Review finding (spec-bound: FR-011a/T019 fix the heuristic and make it non-failing; the summary notes the PR check can stay red; a stronger signal needs the live R-1 evidence in T028): possibly_reopened skip can leave an alert open on every run with a green result

  An alert whose updated_at is after created_at is skipped as possibly reopened, but a later analysis can bump updated_at without any reopening, so the alert stays open and the PR check stays red while the job exits 0.

  - .github/scripts/dismiss_decided_alerts.py

  Detail: Use a stronger reopen signal such as dismissed_at cleared or alert history, or count the skip as a warning.

- [x] Review finding: setdefault keeps the main-branch copy of an alert, hiding the PR ref from the check report

  alerts.setdefault keeps the refs/heads/main copy, so check_report_step never sees the PR ref and omits that PR's code-scanning check from the summary.

  - .github/scripts/dismiss_decided_alerts.py

- [x] Review finding: killpg after the leader is reaped can hit a reused pid

  After proc.wait() reaps the precondition, os.killpg(proc.pid, SIGKILL) could signal an unrelated process group if the pid was reused.

  - .github/scripts/dismiss_decided_alerts.py

- [x] Review finding: Summary says check still failing right after dismissal before GitHub recomputes it

  The PR check is read immediately after dismissing, so a stale failure is reported as still failing after dismissal, which can mislead.

  - .github/scripts/dismiss_decided_alerts.py

  Detail: Reword to say 'at the time of the run'.

- [x] Review finding: Test leaks a temp dir and a sleeping grandchild on failure

  test_normal_exit_reaps_leftover_grandchild uses mkdtemp without cleanup and leaves the sleeper running if the assertion fails.

  - .github/scripts/test_dismiss_decided_alerts.py

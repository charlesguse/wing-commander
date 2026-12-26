# Tasks: Feature Health Diagnosis

**Input**: Design documents from `/specs/152-feature-health-diagnosis/`

**Prerequisites**: plan.md, spec.md, research.md, data-model.md, contracts/diagnosis-record.md, quickstart.md

**Tests**: The spec's success criteria (SC-001 to SC-010) are fixture-driven and checked by one gate, `verify-feature-diagnosis.py`. Fixture and gate tasks are therefore included, per story.

**Organization**: Tasks are grouped by user story. Paths follow plan.md's Source Code section. The implement stage runs only the gates for files it changed, by name (`python .github/scripts/run-local-gates.py <name>`); the full suite runs after the agent step. A change to an `if:` or `continue-on-error:` in the new workflow also needs a `review-step-gating` pass, and the `container:` rule of `container-shell-safety` applies if a job adds one.

## Format: `[ID] [P?] [Story] Description`

## Phase 1: Setup

- [x] T001 Create `.github/scripts/wc_feature_diagnosis.py` (stdlib only, like `wc_feature_health.py`) with a subcommand skeleton: `due`, `gather`, `validate-agent`, `post`, `stale-check`
- [x] T002 [P] Create the fixture directory `.github/scripts/fixtures/feature-diagnosis/` with a README-free layout: `reports/`, `runs/`, `episodes/`, `agent/`, `board-body/`
- [x] T003 [P] Create `.github/scripts/verify-feature-diagnosis.py` as a fixture-driven gate skeleton that loads the fixtures and the script's subcommands
- [x] T004 Add the per-entry `"records"` read location (where a feature's own records are read) to the entries in `.github/scripts/feature-health-registry.json`, naming the board loop's markers on the Maintenance backlog issue for the board loop entry (FR-004)

---

## Phase 2: Foundational (blocking)

**Purpose**: shared pieces every story uses.

- [x] T005 Implement the episode record read/write in `.github/scripts/wc_feature_diagnosis.py` per data-model.md `EpisodeRecord` (`version` = 1, `episodes`, `clean_builds` held to 0 to 2 per `EpisodeRecord.clean_builds`, `stale`, `diagnosed`, `record_url`, `start`, `state`), reading `episodes.json` from the metrics branch
- [x] T006 Implement the missing-file rule in `.github/scripts/wc_feature_diagnosis.py`: empty only when no `wc-diagnosis-record` marker exists on the Board status issue, otherwise unreadable; incomplete marker reads make it unreadable (FR-007, data-model.md `EpisodeRecord` missing-file rule)
- [x] T007 Implement the inert-text function in `.github/scripts/wc_feature_diagnosis.py` neutralising `@` mentions, `<!--`, pipeline markers and closing keywords before `#N` (FR-005, contracts/diagnosis-record.md)
- [x] T008 Create `.github/workflows/wing-commander-feature-diagnosis.yml` skeleton: `schedule` `53 7 * * *`, `workflow_dispatch` with the `fresh_episode_record` input, a concurrency group that never overlaps runs, least-privilege `permissions:`, and the `wing-commander-watch-guard` composite plus the `WING_COMMANDER_FEATURE_DIAGNOSIS_PAUSED` check (FR-008, FR-013)

**Checkpoint**: skeleton gate and script load; story work can begin.

---

## Phase 3: User Story 1 - A called-out feature comes with its evidence already gathered (P1) 🎯 MVP

**Goal**: one record per due feature holding the FR-004 evidence for its state.

**Independent Test**: from fixtures of run history and two consecutive reports (one *failing*, one *healthy*), exactly one record is produced, for the failing feature, with every FR-004 item.

- [x] T009 [P] [US1] Add fixtures in `.github/scripts/fixtures/feature-diagnosis/` for *failing*, *not running*, *quiet*, *unreadable*, no-last-good-run, and an unreadable evidence item (SC-002, SC-007)
- [x] T010 [US1] Implement the `due` subcommand in `.github/scripts/wc_feature_diagnosis.py`: the two newest existing reports, diagnosable states only (never *paused*, *not configured*, *idle*, *healthy*), a missed day neither counting nor breaking (FR-001, FR-002, FR-003)
- [x] T011 [US1] Implement `gather` for *failing* in `.github/scripts/wc_feature_diagnosis.py`: last good and first bad run with links and start times, job conclusions in both, error annotations, default-branch commits between them, using only the registry workflow that made the feature called out (FR-004, spec 126 FR-018)
- [x] T012 [P] [US1] Implement `gather` for *not running*, *quiet* and *unreadable* in `.github/scripts/wc_feature_diagnosis.py` (FR-004 per-state lists), including "no last good run in the window" (acceptance scenario 5)
- [x] T013 [US1] Implement the all-states evidence in `.github/scripts/wc_feature_diagnosis.py`: the feature's own records from the registry `"records"` location, open pull requests naming the workflow, `unreadable_items`, and the `links` allowlist (data-model.md `Evidence`, FR-005)
- [x] T014 [US1] Implement the record renderer in `.github/scripts/wc_feature_diagnosis.py` following contracts/diagnosis-record.md items 1 to 7 (marker first, `Called out since:`, `unreadable: <item> — <reason>`, owner mention added last by code)
- [x] T015 [US1] Add the `gather` job to `.github/workflows/wing-commander-feature-diagnosis.yml`, listing only the due features' workflows to fit a 15-minute limit, and uploading `evidence.json` and `diagnosis-status.json`
- [x] T016 [US1] Add the `agent` job to `.github/workflows/wing-commander-feature-diagnosis.yml`: `claude-code-action` with `claude-sonnet-5-5`, `--max-turns 8`, no write token, no web tools, evidence framed as untrusted data (FR-005, FR-008)
- [x] T017 [US1] Implement `validate-agent` in `.github/scripts/wc_feature_diagnosis.py`: strict JSON for the given features only, links kept only when in that feature's `links[]`, a failing entry loses only that feature's cause (data-model.md `AgentResult`, SC-010)
- [x] T018 [US1] Add the `post` job to `.github/workflows/wing-commander-feature-diagnosis.yml` and the `post` subcommand: comment on the Board status issue, and a failed or rate-limited agent step still writes the evidence record saying the cause was not worked out (FR-005, SC-009)
- [x] T019 [US1] Add the verify cases for SC-002, SC-007 (unreadable reports, unreadable evidence item) and SC-010 to `.github/scripts/verify-feature-diagnosis.py`

**Checkpoint**: a failing feature yields one complete record from fixtures.

---

## Phase 4: User Story 2 - One record per episode, never a repeat (P1)

**Goal**: at most one record per episode, across builds and reruns.

**Independent Test**: five *failing*, two *healthy*, three *failing* builds give exactly two records (SC-001); a second run over the same inputs gives none (SC-004).

- [x] T020 [P] [US2] Add fixtures for the SC-001 build sequence, a state change within an episode, a first run, a lost episode record, and unreadable posted-record proof (SC-001, SC-007)
- [x] T021 [US2] Implement episode open/close in `.github/scripts/wc_feature_diagnosis.py`: open at the first called-out build, close after two consecutive non-called-out builds counted in `EpisodeRecord.clean_builds`, a change between diagnosable states or into or out of *paused* never closing it (FR-006, data-model.md State transitions)
- [x] T022 [US2] Implement the posted-record proof read from `wc-diagnosis-record:<feature>:<start>` markers on the Board status issue, kept apart from `episodes.json`, so the diagnosis creates the episode record before it posts any record (FR-007, data-model.md Markers)
- [x] T023 [US2] Implement the skipped notices in `.github/scripts/wc_feature_diagnosis.py`: no record for any feature when reports or the episode record cannot be read, and for a missing record the notice names the `fresh_episode_record` way back (FR-011, FR-007a)
- [x] T024 [US2] Implement the `fresh_episode_record` input handling in `.github/workflows/wing-commander-feature-diagnosis.yml` and the script: only a manual dispatch sets it, a fresh start writes one new record per due feature, *paused* gets none (FR-007a)
- [x] T025 [US2] Implement the agent-day rule in `.github/scripts/wc_feature_diagnosis.py` and the `post` job: `wc-diagnosis-agent-day:<UTC date>` proof, no agent run when a prior invocation started or when it cannot be told, cap of 5 features longest-called-out first, uncovered records saying the cause was not worked out because of the daily limit (FR-008, SC-009)
- [x] T026 [US2] Implement the Maintenance backlog line in `.github/scripts/wc_feature_diagnosis.py` via `.github/scripts/board_backlog_edit.py` only, with none for the board loop and a named failure in the record when the line cannot be written (FR-009, contracts/diagnosis-record.md Backlog line)
- [x] T027 [US2] Add verify cases for SC-001, SC-004, SC-007 (first run, lost record, unreadable proof) and SC-009 to `.github/scripts/verify-feature-diagnosis.py`

**Checkpoint**: repeat-free and idempotent.

---

## Phase 5: User Story 3 - The diagnosis observes; it never acts (P1)

**Goal**: only the FR-010 writes happen, and the kill switch stops the diagnosis's own writes.

**Independent Test**: the gate fails on a fixture workflow with an extra write permission, an agent step holding a write token, or a disallowed write (SC-005).

- [x] T028 [P] [US3] Add negative fixtures in `.github/scripts/fixtures/feature-diagnosis/` for an extra write permission, a write token on the agent job, and a disallowed write (SC-005)
- [x] T029 [US3] Add the permission and write-allowlist checks to `.github/scripts/verify-feature-diagnosis.py` against `.github/workflows/wing-commander-feature-diagnosis.yml` (FR-010, SC-005)
- [x] T030 [US3] Implement the paused state in `.github/scripts/wc_feature_diagnosis.py`: no records, backlog lines or episode record writes, and the notice for the diagnosis block (FR-013)
- [x] T031 [US3] Add the diagnosis block to `.github/scripts/wc_board_status.py`: one line per open episode (`<feature> — <state> — <record link | not yet diagnosed>`), plus the skipped, paused and cause-not-worked-out notices, leaving spec 126's section unchanged (FR-009, contracts/diagnosis-record.md)
- [x] T032 [US3] Check whether a comment by the bot account notifies the owner and set the owner-mention rule in the record renderer accordingly (FR-009, research.md)
- [x] T033 [US3] Add the kill-switch and agent-failure verify cases (SC-007, SC-009) to `.github/scripts/verify-feature-diagnosis.py`

**Checkpoint**: observe-only holds and is gated.

---

## Phase 6: User Story 4 - The watcher can be seen to stop (P2)

**Goal**: stale builders are shown and diagnosed, and a stalled Board status is noticed.

**Independent Test**: fixtures with feature health's last good build older than 2 days give one "Waiting on you" row and a record for feature health (SC-006); a stale Board status "Updated" line gives one Roadmap comment (SC-008).

- [x] T034 [P] [US4] Add fixtures for a stale builder (run since last good, not run since), a builder with its kill switch set, a five-day stale builder with the feature reading *idle*, unreadable reports with a stale builder, and Board status bodies with a 1-day and a 3-day "Updated" gap (SC-006, SC-008)
- [x] T035 [US4] Check `.github/scripts/wc_board_status.py` on main for the existing stale-report row from #1654 and add the "Waiting on you" row (cadence plus one interval, more than 2 days) only if it is not there, never a second row (FR-012)
- [x] T036 [US4] Implement staleness from the builder's own run history in `.github/scripts/wc_feature_diagnosis.py` for feature health, the proof list and the merge evidence audit, as a signal of the registry feature sharing its episode, never ending the episode while stale and not counting toward `EpisodeRecord.clean_builds` (FR-006, FR-012)
- [x] T037 [US4] Make the stale builder skip the unreadable-reports skip in `.github/scripts/wc_feature_diagnosis.py` while an unreadable episode record still stops it (FR-011, acceptance scenario 3)
- [x] T038 [US4] Implement `stale-check` in `.github/scripts/wc_feature_diagnosis.py`: read the Board status body's "Updated" line (never `updated_at`), comment once per stoppage with `wc-board-stale:<date>` and once on recovery with `wc-board-recovered:<date>` on the Roadmap issue, stand down only on `WING_COMMANDER_BOARD_STATUS_PAUSED` (FR-015)
- [x] T039 [US4] Add the `staleness` job to `.github/workflows/wing-commander-feature-diagnosis.yml` with a schedule of `47 17 * * *`, depending on neither report, not gated by the diagnosis kill switch, with only the `issues` write it needs (FR-015, FR-013)
- [x] T040 [US4] Add verify cases for SC-006 and SC-008 to `.github/scripts/verify-feature-diagnosis.py`

**Checkpoint**: all stories work.

---

## Phase 7: Polish & Cross-Cutting

- [x] T041 Wire the gate into `.github/scripts/run-local-gates.py` and `.github/workflows/lint-workflows.yml`
- [x] T042 [P] Update `docs/reference.md` in the "Housekeeping and observability" entry for feature health: the diagnosis, both schedules, `WING_COMMANDER_FEATURE_DIAGNOSIS_PAUSED`, the agent step's model, turn budget 8 and cap of 5, where records go, the FR-015 check, the new workflow, and the gap that nothing notices if GitHub Actions as a whole stops (FR-014)
- [x] T043 Add the single-home checks the repository requires to the nearest existing gate where logic is shared (no pasted copy of the cost line or backlog edit), and re-run the gates for the files changed by name: `python .github/scripts/run-local-gates.py verify-feature-diagnosis` and the gates touching `wc_board_status.py`, the new workflow and `docs/reference.md`
- [x] T044 Walk through `specs/152-feature-health-diagnosis/quickstart.md` against the fixtures and fix any mismatch

---

## Phase 8: Maintainer follow-up

- [ ] T045 [maintainer] Create the repository variable `WING_COMMANDER_FEATURE_DIAGNOSIS_PAUSED` (kill switch) when wanted; reading or changing repository variables is the owner's
- [ ] T046 [maintainer] After merge, dispatch the diagnosis workflow once and record the evidence on the pull request (`prove-after-merge`); dispatch it once with `fresh_episode_record` only if the episode record is ever lost

---

## Phase 9: Convergence

- [x] T047 Fill the *quiet* and *unreadable* evidence in `.github/scripts/wc_feature_diagnosis.py` from the feature-health reports: `last_signal` and `last_readable_build` are placeholders ("see the feature health report", "not known") because `cmd_due` does not yet carry them into the due entry; read the signal date from the call-out line and the newest earlier report in which the feature was not *unreadable*, and cover both in `verify-feature-diagnosis.py` per FR-004 (partial)
- [x] T048 Drive `cmd_due`, `cmd_post` and `cmd_stale_check` in `.github/scripts/wc_feature_diagnosis.py` from a `gh` stub in `verify-feature-diagnosis.py` so the runtime half (markers read, episode file write, backlog edit, Roadmap comment) is exercised before the first live run, per FR-007, FR-010 and FR-015 (partial)

---

## Dependencies & Execution Order

- Phase 1 then Phase 2, which blocks all stories.
- US1 (T009 to T019) is the MVP. US2 depends on US1's record renderer (T014) and `post` job (T018). US3's gate checks (T029) need the workflow from T008, T015, T016, T018, T039. US4 can start after Phase 2, but its record uses US1's gather and renderer.
- Polish after the stories; the maintainer phase after merge.
- Within a story: fixtures, then script functions, then workflow jobs, then verify cases.
- Same-file tasks (`wc_feature_diagnosis.py`, the workflow, the gate) are sequential; [P] marks tasks in different files.

## Parallel Example

```text
T002 fixture directory, T003 gate skeleton, T004 registry records
T009 US1 fixtures, T012 gather for other states (after T011's shared helpers)
T028 US3 negative fixtures, T034 US4 fixtures, T042 docs
```

## Implementation Strategy

MVP: Phases 1 to 3 (US1), checked by T019. Then US2 to stop repeats before enabling the schedule, since an MVP without it would post a record every night. Then US3 and US4, then Polish. Stop at each checkpoint and run the named gates for changed files.

## Phase 10: Maintainer Feedback

- [x] MF-001 (FR-012, SC-006) Remove `stale_report_rows()`, `STALE_REPORT_DAYS` and `STALE_REPORTS`; rely on `stopped_reports()` from #1664.
- [x] MF-002 Make the SC-006 fixture count the rows in the rendered body so a second row fails (case in verify-feature-diagnosis.py or verify-board-status.py).

## Phase 11: Maintainer Feedback (round 2)

- [x] MF-003 (FR-012) Replace the newest `status=success` run in `read_builders()` with the Board status reading (`section_snapshot()` + `_build_step_ok()` + audit run titles, via `proof_list_snapshot`, `merge_evidence_snapshot`, `feature_health_snapshot` or their `last_good_at`).
- [x] MF-004 Add a verify-feature-diagnosis.py case where hourly green verdict runs exist but the audit has not built since 2026-12-01; it must fail without the fix.

## Phase 12: Maintainer Feedback (round 3)

- [x] MF-005 (FR-004, FR-012) In `gather_one()`, stop dropping `cancelled` runs for a stale builder; any run after the last good build that did not build the report is the bad run; derive first bad run and commit range from it.
- [x] MF-006 Use the merge evidence audit's run titles so an hourly verdict run is not taken for the audit.
- [x] MF-007 Add a case with nightly cancelled runs that fails without the fix.

## Phase 13: Maintainer Feedback (round 4)

- [x] MF-008 (FR-012) In `compute_due()`, do not set state to `quiet` for a stale builder even when the newest report says quiet.
- [x] MF-009 Stale builder with a run since its last good build carries failing evidence; without one, not-running evidence.
- [x] MF-010 Add a failing-without-fix case (merge evidence audit reported quiet while stale).

## Phase 14: Maintainer Feedback (round 5)

- [x] MF-011 (FR-004) For `quiet`, read commits since the last output signal, not the last run.
- [x] MF-012 (FR-004) For `quiet` and `not running`, limit commit reads to the feature's own workflow or script files.
- [x] MF-013 Add cases: hourly loop silent for three days lists the breaking commit; unrelated commits are excluded.

## Phase 15: Maintainer Feedback (round 6)

- [x] MF-014 (FR-009) `_backlog_edit()` must inspect the return of `board_backlog_edit.edit()`; anything other than `APPLIED` is named in the record rather than shown as filed.
- [x] MF-015 Add a case where edit() returns FAILED without raising; it must fail without the fix.

## Phase 16: Maintainer Feedback (round 7)

- [x] MF-016 (FR-005, FR-008) Cap list lengths so a record stays under 65,536 characters, stating how many items were left out.
- [x] MF-017 `post_records()` continues with remaining records when one cannot be posted, saves the episode record, and ends the run red.
- [x] MF-018 Add cases for an oversized record and a refused post followed by a good record.

## Phase 17: Maintainer Feedback (round 8)

- [x] MF-019 Replace `"signal": null` on the diagnosis's registry entry with a signal only the diagnosis produces (e.g. date of the status it last built, shown in the diagnosis block) and a short `quiet_days`.
- [x] MF-020 Add a case where the diagnosis stops building while the staleness run stays green; it must read as quiet.

## Phase 18: Maintainer Feedback (round 9)

- [x] MF-021 (FR-002) `read_reports()` keeps the newest report per day so a manual build after the scheduled one is not counted as two consecutive daily builds.
- [x] MF-022 (FR-004) A stale builder's episode starts on the day the diagnosis first saw it stale, not the older report's date.
- [x] MF-023 Add cases for both that fail without the fixes.

## Phase 19: Maintainer Feedback (round 10)

- [x] MF-024 (FR-005) In `wing-commander-feature-diagnosis.yml`, replace the agent's `Write(/${{ steps.out.outputs.path }})` allow rule with `Edit(/${{ steps.out.outputs.path }})`, keep the bare `Edit` in the disallowed list, and point the comment at `propose-alert-resolutions.yml`'s canonical comment instead of copying it (Gate 47 pointers).
- [x] MF-025 (FR-005) Gate the agent-output upload step on `steps.agent-verdict.outputs.verdict == 'healthy'`, so an agent that wrote its file and then failed produces no cause (run the `review-step-gating` skill on this `if:` change).
- [x] MF-026 Extend `verify-feature-diagnosis.py` to fail on a `Write(<path>)` allow rule and on an upload not conditioned on a healthy agent verdict, with tests that fail without the fix.
- [x] MF-027 Confirm the `stage-interfaces.md` contract row already says `Edit(...)` and matches; fix `lint-shard-2` (Gate 27) red on 6a1e1fd6 and run the affected gates by name.

## Phase 20: Maintainer Feedback (round 11)

- [x] MF-028 (FR-004, FR-012) In `gather_one()`, for a stale builder read further run pages back to the last good build date from `read_builders()`, with a bound. Take the first bad run, last good run and commit range from there. When the bound is hit first, label it "oldest failing run read", not "First bad run".
- [x] MF-029 Add a case in `verify-feature-diagnosis.py` that fails without the MF-028 fix.

## Phase 21: Maintainer Feedback (round 12)

- [x] MF-030 (FR-004) Replace the `entry.get("scripts")` path filter. Take the script list from the feature's workflow files in the checkout: every `.github/scripts/<name>` and `./.github/actions/<name>` they reference. Add no second hand-kept list to the registry.
- [x] MF-031 Add a case in `verify-feature-diagnosis.py` that fails without the MF-030 fix, covering a quiet or not-running feature whose scripts changed.

## Phase 22: Maintainer Feedback (round 13)

- [x] MF-032 Change `quiet_days` from 2 to 3. Add a comment or test that states the roughly 47 hour age on a good day (feature health builds about 06:37 and reads the Board status body from 07:17 the day before, which carries the diagnosis built at 07:53 the day before that).
- [x] MF-033 Add a case in `verify-feature-diagnosis.py` that fails without the MF-032 change.

## Phase 23: Maintainer Feedback (round 14)

- [x] MF-034 (FR-004) Change `diagnosis_snapshot()` to read completed runs of the default branch that carry the artifact, not only `status=success` runs. Then the records of runs that ended red but uploaded are linked, and the `Upload the status` comment is true. Re-check the comment wording.
- [x] MF-035 Add a case in `verify-feature-diagnosis.py` that fails without the MF-034 change.

## Phase 24: Maintainer Feedback (round 15)

- [x] MF-036 (FR-004, FR-012) Replace the `STALE_MAX_PAGES` paging loop in `gather_one()` with one read: for a stale builder with `last_good_at`, fetch `runs?status=completed&created=<last_good_at day>..<two days later>&per_page=100`.
- [x] MF-037 Apply the same `MERGE_EVIDENCE_AUDIT_TITLES` filter to that window read as page 1 gets.
- [x] MF-038 In the window, take the last good run (it must have started exactly at `last_good_at`) and the first later run that did not succeed from it. Never name a run as the last good one when it did not start at `last_good_at`.
- [x] MF-039 If the window holds no bad run, fall back to the oldest failing run on page 1 with the "Oldest failing run read" label.
- [x] MF-040 Add a case to `verify-feature-diagnosis.py` that fails without the fix. It uses the real workflow file name (not a made-up `w.yml`, which skips the filter), has hourly verdict runs between the audits, and puts the good build more than 5 pages back. It expects last good 46585747149 (2026-12-01T05:49:12Z) and first bad 46819926072 (2026-12-02T05:49:25Z).
- [x] MF-041 Remove the now-unused `STALE_MAX_PAGES` and run the `verify-feature-diagnosis` gate.

## Phase 25: Maintainer Feedback (round 16)

- [x] MF-042 (FR-004) In `workflow_scripts()`, follow each `uses: ./.github/workflows/<name>.yml` in the registry's file one level. Add the called file to the paths list and take its script and action references too.
- [x] MF-043 Skip a reference with no name after it (for example the bare `.github/actions/` from `board-loop.yml`), so it does not match every composite commit.
- [x] MF-044 Add a case to `verify-feature-diagnosis.py` that fails without the MF-042/MF-043 change. A wrapper workflow that only calls a stage file must list a commit that broke the stage file or its scripts, and a bare `.github/actions/` reference must not add a path.
- [x] MF-045 Run the `verify-feature-diagnosis` gate.

## Review Gate Round 1 Findings

- [x] Review finding: Missing Maintenance backlog issue raises StopIteration and crashes the whole evidence gather

  own_comments() and cmd_stale_check call next() with no default, and attempt() does not catch StopIteration, so the gather job goes red and post is skipped.

  - .github/scripts/wc_feature_diagnosis.py

  Detail: No open disposition:tracking issue titled Maintenance backlog (or Roadmap) leads to StopIteration. Fix: add a default and raise RuntimeError, or catch StopIteration.

- [x] Review finding: inert() leaves Markdown links, images and bare URLs live in agent cause and gathered evidence

  Link syntax such as [t](https://evil) or ![](url) in a cause, commit subject, PR title or annotation renders as a live link or image in the posted record, which breaks the only-gathered-links rule (SC-010, FR-005).

  - .github/scripts/wc_feature_diagnosis.py

  Detail: validate_agent filters only the links list, not links written in the cause text.

- [x] Review finding: Any commenter can forge diagnosis record or agent-day markers on the Board status issue

  posted_markers, cmd_due, agent_day and cmd_claim accept markers from any comment author, so a public-repo user can suppress records or the daily agent run.

  - .github/scripts/wc_feature_diagnosis.py

  Detail: Count a marker only when the comment comes from the bot or owner login.

- [x] Review finding: self_check returns early on first pass, so the inert mutation check never runs

  In self_check, `if not found: return` sits inside the try, so the second mutation check is dead code and the gate does not prove it fails when its subject breaks.

  - .github/scripts/verify-feature-diagnosis.py

- [x] Review finding: post_records states the daily limit as the no-cause reason even when the agent was skipped for another reason

  With agent_ran=False it always uses the limit reason, and REASON_NO_CAUSE['skipped'] is never used.

  - .github/scripts/wc_feature_diagnosis.py

  Detail: A second dispatch on the same UTC day, or a failed claim or agent job, records 'of the daily limit' although fewer than 5 features were due.

- [x] Review finding: read_reports silently skips a failed artifact download and counts an older run as one of the two newest

  A non-zero return code on download is skipped with continue, and BadZipFile and UnicodeDecodeError are not handled by cmd_due.

  - .github/scripts/wc_feature_diagnosis.py

  Detail: A transient failure on today's report makes the plan use the reports from two and three days ago as the two newest consecutive builds.

- [x] Review finding: gather_one's not-running workflow loop keeps going and a later empty workflow overwrites the match

  Unlike the failing branch, the loop does not break on the first match, so evidence can name the wrong workflow.

  - .github/scripts/wc_feature_diagnosis.py

  Detail: A feature with two workflows that both have no completed runs gets the second one named and its commits gathered.

## Review Gate Round 2 Findings

- [x] Review finding: Board status staleness check trusts Roadmap comments from any author

  stale_check_plan matches wc-board-stale markers in all comments without trusted_bodies(), so a forged marker suppresses the stale notice.

  - .github/scripts/wc_feature_diagnosis.py

  Detail: cmd_due and cmd_claim already filter via trusted_bodies(); the stale check does not.

- [x] Review finding: read_reports skips newest run with missing artifact and uses older report

  A successful run with an expired or missing feature-health-section artifact is skipped, so an older day stands in as a consecutive build.

  - .github/scripts/wc_feature_diagnosis.py

  Detail: Only a download failure raises; the missing-artifact case continues to the next run.

- [x] Review finding: post_records leaves 'Backlog line: pending' if the final patch fails

  diagnosed is already True, so a failed final PATCH leaves the record permanently incomplete.

  - .github/scripts/wc_feature_diagnosis.py

- [x] Review finding: post reports agent step failed when the agent job never ran

  agent_ran comes from plan.agent_may_run, so a failed claim job makes records say the agent failed.

  - .github/scripts/wc_feature_diagnosis.py

- [x] Review finding: Stale-builder window matches last good run by exact timestamp string

  started(r) == good_at silently falls back to the first-page heuristic when the timestamp formats differ.

  - .github/scripts/wc_feature_diagnosis.py

## Maintainer Feedback

- [x] M001 In read_reports(), when parse_report() returns None for the newest run's report, raise RuntimeError (treat as missing artifact); when a newer report was already read, break instead of skipping to an older run. Add a verify-feature-diagnosis.py case that fails without this.

  - .github/scripts/wc_feature_diagnosis.py
  - .github/scripts/verify-feature-diagnosis.py

## Maintainer Feedback (2)

- [x] M002 In validate_agent(), truncate the cause to 400 characters ending in '…' and keep at most 10 links, so an over-long cause costs only its tail. Add a verify-feature-diagnosis.py case that fails without this.

  - .github/scripts/wc_feature_diagnosis.py
  - .github/scripts/verify-feature-diagnosis.py

## Maintainer Feedback (3)

- [x] M003 In post_records(), check agent_ran first: when false, every feature without a cause reads 'skipped'; only when the agent ran do features past the first five read 'limit'. Add a verify-feature-diagnosis.py case that fails without this.

  - .github/scripts/wc_feature_diagnosis.py
  - .github/scripts/verify-feature-diagnosis.py

## Maintainer Feedback (4)

- [x] M004 In render_evidence(), collapse all whitespace runs to single spaces in the one-line items (annotation, commit subject, PR title) before cutting to ITEM_CHARS, and do the same for the cause. Add a verify-feature-diagnosis.py case with embedded newlines that fails without this.

  - .github/scripts/wc_feature_diagnosis.py
  - .github/scripts/verify-feature-diagnosis.py

## Maintainer Feedback (5)

- [x] MF-001 In `post_records()`, catch any `Exception` from `io.add_backlog()` and use its first line as the reason, so the record says the backlog line could not be written (FR-009) and the loop continues with the next feature (round 4, findings 1 and 6).

  - .github/scripts/wc_feature_diagnosis.py

- [x] MF-002 In `post_records()`, widen the other handlers from `RuntimeError` to `(RuntimeError, ValueError, OSError)`.

  - .github/scripts/wc_feature_diagnosis.py

- [x] MF-003 Add a case to `verify-feature-diagnosis.py`: `add_backlog` raises for the first of two due features; both records are posted and the first names the failure. It must fail without MF-001.

  - .github/scripts/verify-feature-diagnosis.py

## Maintainer Feedback (6)

- [x] MF-004 Make `posted_markers()` return a mapping from each marker to its comment's `html_url`, keeping `marker in posted` working (round 4, finding 1).
- [x] MF-005 In the 'already posted' branch, set `ep["record_url"]` from that mapping when the episode has none, so Board status links the record (FR-009).
- [x] MF-006 Add a case to `verify-feature-diagnosis.py`: an episode with no `record_url` whose marker is already posted ends with that comment's URL, and nothing new is posted. It must fail without MF-004 and MF-005.

## Maintainer Feedback (7)

### Wrong workflow's evidence for multi-workflow features (round 5, finding 5)

- [ ] MF-007 In `gather_one()`, when the `status=completed` read returns fewer rows than its `total_count`, also read `&status=<s>` for each `s` in `wc_feature_health.RUN_STATUSES` and merge the rows by run id, as `wc_feature_health.fetch_runs` does.
- [ ] MF-008 For *failing*, choose the first workflow whose newest `wc_feature_health.FAILING_WINDOW` runs all did not succeed. Count only runs that started within `wc_feature_health.WINDOW_DAYS` days and whose conclusion is not in `wc_feature_health.NOT_QUALIFYING`, and require at least one such run. If no workflow fits, take the first one whose newest qualifying run did not succeed.
- [ ] MF-009 For *not running*, consider only workflows whose registry `cadence` is `schedule`. Choose one with no run, otherwise the one whose newest run is oldest.
- [ ] MF-010 Drop `workflow_or_stage` from `cmd_due()`, so `due.json` no longer names the feature's first workflow. The evidence's `workflow` field names the right one.
- [ ] MF-011 Add a case to `verify-feature-diagnosis.py`: a feature with two event workflows, where the first one's newest run is skipped and its newest finished run succeeded, and the second one's last three runs failed after a success. The evidence must name the second workflow, with its last good run and first bad run. The case must fail without the fix.

  - .github/scripts/wc_feature_diagnosis.py
  - .github/scripts/verify-feature-diagnosis.py

## Maintainer Feedback (8)

### Stale builder can stay paused for good (round 5, finding 2)

- [ ] MF-012 In the stale branch of `apply_build()`, set the state to `stale` when it currently reads `paused`.
- [ ] MF-013 In `compute_due()`, pass over a paused episode only when the feature is not stale.
- [ ] MF-014 Add a case to `verify-feature-diagnosis.py`: an undiagnosed episode in state `paused` whose builder is stale is due, with state `stale`. The case must fail without MF-012 and MF-013.

  - .github/scripts/wc_feature_diagnosis.py
  - .github/scripts/verify-feature-diagnosis.py

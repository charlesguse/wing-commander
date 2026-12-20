# Tasks: Resolve runbook-covered code-scanning alerts

**Input**: `specs/150-runbook-alert-resolution/` (spec.md, plan.md, research.md, data-model.md, contracts/, quickstart.md)

**Tests**: Required by the spec (FR-006, FR-016, Principle VIII): one checked-in fixture per failure branch, unit tests beside each script, one `verify-*.py` gate per workflow shape.

**Organization**: By user story. Register-entry PRs and the register file are owner-merged (FR-005); the implement agent prepares the branch content, the owner merges.

Shell paths below are relative to the repository root. Scripts live in `.github/scripts/`; fixtures in `.github/scripts/fixtures/`.

## Phase 1: Setup

- [x] T001 Read `specs/150-runbook-alert-resolution/contracts/register-location.md` and `contracts/agent-layer.md`, and the existing `.github/scripts/wc_decided_alert_register.py`, `dismiss_decided_alerts.py`, `decided_alert_preconditions.py`, `verify-dismiss-decided-alerts.py`, `.github/workflows/dismiss-decided-alerts.yml`; note the gate-registry mechanism in `.github/scripts/run-local-gates.py`.
- [x] T002 [P] Create fixture directories `.github/scripts/fixtures/alert-location/` and `.github/scripts/fixtures/alert-agent/` with a README line each stating one fixture per failure branch.

---

## Phase 2: Foundational

**Purpose**: Location resolver and register validation that US1, US2 and US3 all rely on.

- [x] T003 [P] Implement `.github/scripts/wc_alert_location.py`: resolve an alert's `(path, start_line)` plus the workflow file at the instance commit to `{file, job, step}` by parsing the YAML (no `ruamel`; stdlib only, research R2), null for unresolvable parts; and a `match(entry_location, resolved)` function (data-model.md "Resolved alert location").
- [x] T004 [P] Unit tests `.github/scripts/test_wc_alert_location.py` with fixtures under `.github/scripts/fixtures/alert-location/`: alert inside location, alert outside (other file/job/step), alert moved lines within same job/step, removed file (FR-002, FR-006).
- [x] T005 Extend `.github/scripts/wc_decided_alert_register.py` per data-model.md "Register entry": optional `location` (`file` required, `job?`, `step?` requires `job`, no other keys), `id` key, overlap detection (same rule and no location, equal, or prefix in file→job→step order) invalidating both entries (FR-001, FR-003).
- [x] T006 Unit tests in `.github/scripts/test_wc_decided_alert_register.py` for location validation, overlapping entries (fixture), and a spec 138 entry with no location staying valid (FR-006).

**Checkpoint**: Resolver and register validation done.

---

## Phase 3: User Story 1 - A register entry decides one runbook case at one location (P1) 🎯 MVP

**Goal**: Dismissal matches by location, judged per entry.

**Independent Test**: Entry with location, alert inside and outside it: only the inside alert is dismissed; outside counted unmatched.

- [x] T007 [US1] Change `.github/scripts/decided_alert_preconditions.py` to emit verdicts per entry `id` (`{register_sha256, commit, verdicts:[{entry_id, verdict, detail}]}`, data-model.md "Verdicts file") (FR-003a).
- [x] T008 [US1] Change `.github/scripts/dismiss_decided_alerts.py` to match alerts by rule and location via `wc_alert_location.py`, judge preconditions per entry (failing entry's alerts stay open, other entries of the same rule still dismiss, run still unsuccessful), report the matched entry and a location-unmatched count in the summary, and report an overlap-invalid rule with nothing of it dismissed (FR-001, FR-003, FR-003a, FR-013 last sentence).
- [x] T009 [US1] Update `.github/workflows/dismiss-decided-alerts.yml` for the verdicts-by-id handoff and the location-unmatched summary count; keep credentials unchanged (only the dismissal job holds `security-events: write`).
- [x] T010 [P] [US1] Unit tests `.github/scripts/test_dismiss_decided_alerts.py` and `test_decided_alert_preconditions.py` with fixtures for: failing entry beside passing entry of the same rule (FR-003a), alert outside location, alert moved within location, overlapping entries, no-location entry matching every alert (FR-006).
- [x] T011 [US1] Extend `.github/scripts/verify-dismiss-decided-alerts.py` for the new workflow shape (per-entry verdicts, location summary) and register any new fixtures it needs.
- [x] T012 [US1] Run `python .github/scripts/run-local-gates.py` for the gates touching the changed files by name; fix failures.

**Checkpoint**: US1 deliverable (PR 1 of the delivery order).

---

## Phase 4: User Story 2 - The runbook's provable cases are registered (P1)

**Goal**: Four register entries, each with its own precondition script, failing fixture and owner-approved note. Each is its own owner-merged PR (spec 138 FR-011, FR-005).

**Independent Test**: Each precondition passes on main and fails on its fixture.

- [x] T013 [P] [US2] Cache-poisoning case: precondition script under `.github/scripts/preconditions/` (wraps the existing no-Actions-cache gate), failing fixture under `.github/scripts/fixtures/alert-location/`, unit test, and the entry (reason false positive, note from research R6 draft, contains id) for `.github/decided-alert-classes.json`.
- [x] T014 [P] [US2] Untrusted-checkout-of-automation-written-ref case: precondition script proving who writes the ref under `.github/scripts/preconditions/`, failing fixture, unit test, and the entry (reason won't fix) with location.
- [x] T015 [P] [US2] Untrusted-checkout TOCTOU case (step before any agent step, or after remove-and-re-checkout): precondition script proving step order under `.github/scripts/preconditions/`, failing fixture, unit test, and the entry (reason won't fix) with job/step location.
- [x] T016 [P] [US2] Code-injection-on-GitHub-generated-number-or-SHA case: precondition script proving the expression's source under `.github/scripts/preconditions/`, failing fixture, unit test, and the entry (reason false positive) with location.
- [x] T017 [US2] Confirm that both merge paths still refuse a PR touching `.github/decided-alert-classes.json` (no change to that refusal, FR-005), by a unit test or by extending the existing gate that asserts it.
- [x] T018 [US2] Run the gates for the changed files by name (`python .github/scripts/run-local-gates.py <name>`).

**Checkpoint**: Entries drafted; each must be delivered as a separate PR (see Phase 7).

---

## Phase 5: User Story 4 - Untrusted text cannot steer the agent into acting (P1)

**Goal**: Credential split and trigger limits, built first because the agent layer must not ship without them.

**Independent Test**: Gate inspects the workflow's per-job permissions, triggers and default-branch refusal.

- [x] T019 [US4] Create `.github/workflows/propose-alert-resolutions.yml` skeleton with six jobs `read`, `select`, `agent`, `precondition`, `publish`, `record`; triggers only `schedule` (daily) and `workflow_dispatch`; shared default-branch refusal for non-main dispatch; kill switch `WING_COMMANDER_ALERT_AGENT_PAUSED` and model variable `WING_COMMANDER_ALERT_AGENT_MODEL` (default `claude-sonnet-5-5`); per-job permissions per FR-010 and User Story 4 scenario 1 (read: `security-events: read` only; select: `actions: read`, `pull-requests: read`; agent: model credential only; precondition: no token, secret, id-token or `environment:`; publish: least write for a draft PR, no model credential).
- [x] T020 [P] [US4] Create `.github/scripts/verify-propose-alert-resolutions.py` asserting each job's credential set, the allowed triggers, no PR/fork event, no fork checkout, the turn ceiling wiring (`wing-commander-turn-ceiling`, 40 turns, 2.5× hard stop), and that `security-events: write` appears only in the dismissal workflow's job; register the gate in the gate registry (`.github/scripts/run-local-gates.py`).
- [x] T021 [P] [US4] Fixtures for the gate's failure branches under `.github/scripts/fixtures/alert-agent/` (agent job with a write token, publish job with a model credential, outsider event trigger, precondition job with a token) and tests in `.github/scripts/test_verify_propose_alert_resolutions.py`.

---

## Phase 6: User Story 3 - An agent proposes what to do about each remaining alert (P2)

**Goal**: Classes, selection, one agent call per class, validated publishing, settled-class record.

**Independent Test**: Fixture alerts of three kinds yield one draft remediation PR, one draft register PR, one needs-owner count; nothing dismissed or merged; no alert number in any output; the second run skips the settled class.

- [x] T022 [P] [US3] Implement `.github/scripts/alert_class.py`: class derivation (step, else job, else file), `class_key`, fingerprint (count plus newest creation time), ordering (never-seen first, then oldest oldest-alert; retry-once after never-seen), cap of 10, settled-record read/update and transitions (data-model.md "Settled-class record", research R5); no alert numbers in any value.
- [x] T023 [P] [US3] Implement `.github/scripts/alert_proposal.py`: proposal shape and refusals per data-model.md "Proposal" (unknown keys, kind outside three, unselected class_key, patch paths outside location or register/precondition/fixture dirs, `CLAUDE.md`/`.claude/`/`.specify/memory/`, `.github/workflows/` remediation held as needs-owner, alert numbers in text) and the PR title/body builder with no alert numbers (FR-008, FR-011, FR-013).
- [x] T024 [US3] Implement the job entry points `.github/scripts/alert_proposals_read.py` (list alerts with completeness check, fail visibly on incomplete listing, drop reopened-after-dismissal alerts and alerts matched by an entry, group into classes with no numbers), `alert_proposals_select.py` (open-proposal skip, owner-closed draft recorded as settled, settled skip, order, cap, skipped counts), `alert_proposals_publish.py` (validate as data, read the precondition verdict, open draft PRs only, skip stale classes, per-class failure vs shape-refusal handling per FR-012b), `alert_proposals_record.py` (update the `alert-settled-classes` artifact, compute SC-006 counts and ratio for the run summary).
- [x] T025 [US3] Fill in the `agent` job of `.github/workflows/propose-alert-resolutions.yml`: matrix of at most 10, one agent call per class, 40 turns, `wing-commander-turn-ceiling`, `wing-commander-metrics-summary`, `wing-commander-watch-guard`, scoped model credential only, runbook read from `docs/alerts-runbook.md`, proposal written as one JSON file per class, `claude-execution-output` uploaded; model failure or hard stop marks the run unsuccessful while the matrix continues (FR-012b, FR-015).
- [x] T026 [US3] Fill in `precondition` (runs a proposed entry's precondition, including a newly added script, against the proposal's tree, emitting `{class_key, verdict, detail}`), `publish`, and `record` jobs of the workflow, and the run summary (counts proposed/needs-owner/skipped by cause, ratio; no alert numbers); handle kill-switch-set (one-line summary, nothing proposed).
- [x] T027 [P] [US3] Unit tests `.github/scripts/test_alert_class.py` and `test_alert_proposal.py` covering ordering, cap, settle transitions and fingerprint change, plus one fixture per FR-016 branch under `.github/scripts/fixtures/alert-agent/`: listing failure, malformed output, out-of-shape proposal, rules-file proposal, workflow-file remediation held, failing-precondition register proposal (existing and new script), duplicate proposal, closed draft recorded settled, settled skip, settled re-diagnosed on fingerprint change, model failure (unsuccessful, retried once), shape refusal settled at once, second failure settled, cap reached, kill switch, non-main dispatch.
- [x] T028 [P] [US3] Unit tests `.github/scripts/test_alert_proposals_jobs.py` for the four entry points, including a check that no alert number appears in any handoff, summary, title, body or artifact (SC-005) and that reopened alerts are excluded.
- [x] T029 [US3] Extend `verify-propose-alert-resolutions.py` to cover the jobs' scripts, the artifact name `alert-settled-classes`, and that every FR-016 branch has a fixture; run the gates by name.

**Checkpoint**: Agent layer complete and testable end to end by fixtures.

---

## Phase 7: Docs, polish and delivery

- [x] T030 [P] Write `docs/alerts-runbook.md`: the three diagnosis questions and per-rule sections (claims, diagnosis steps, actions, dismissal notes) for the rules this repository sees; no alert numbers, work table or per-alert detail (Assumptions).
- [x] T031 [P] Update `docs/reference.md` per FR-018: the workflow, its schedule, `WING_COMMANDER_ALERT_AGENT_PAUSED`, model tier and `WING_COMMANDER_ALERT_AGENT_MODEL`, caps (10 classes, 1 scheduled run per day, 40 turns per class, 2.5× hard stop), the `alert-settled-classes` artifact, and the register `location` field.
- [x] T032 Run the gates covering every changed file by name; fix failures. (The full suite runs after the agent step.)

---

## Phase 8: Maintainer follow-up

- [ ] T033 [maintainer] Approve each of the four dismissal notes (research R6 drafts) and merge each register-entry PR separately (T013–T016); both merge paths refuse them by design.
- [ ] T034 [maintainer] Create the repository variables `WING_COMMANDER_ALERT_AGENT_PAUSED` (kill switch, as wanted) and optionally `WING_COMMANDER_ALERT_AGENT_MODEL` (`claude-opus-5-5` opt-in).
- [ ] T035 [maintainer] After merge, dispatch `propose-alert-resolutions.yml` from main once and record the evidence (draft PRs, counts, no alert number in outputs) on the lifecycle issue.

---

## Dependencies & Execution Order

- Phase 1 → Phase 2 → US1 (Phase 3) → US2 (Phase 4). US4 (Phase 5) depends on Phase 2 only and precedes US3 (Phase 6), which fills the skeleton from T019.
- Delivery order from plan.md: US1 first; entries (US2) before the agent layer; then runbook doc (T030, must exist before T025 is exercised); then US4/US3.
- T013–T016 are independent of each other. T022/T023 are independent; T024 depends on both. T025–T026 depend on T019 and T024.

## Parallel Examples

- After T012: T013, T014, T015, T016 together.
- US3: T022 and T023 together; then T027 and T028 together.

## Implementation Strategy

MVP is Phase 1–3 (User Story 1): location match with per-entry dismissal, deployable alone. Then US2 entries (each its own owner-merged PR), then US4 + US3 agent layer, then docs. Run only the gates for changed files by name while implementing; the full suite runs after the agent step. Maintainer-only items sit in Phase 8.

## Maintainer Feedback

- [x] T-MF1 Gate 23 (`verify-gate-23.py`): set `continue-on-error: true` on the `agent` job's agent step in `propose-alert-resolutions.yml` and add a `wing-commander-agent-verdict` step after it in the same job.
- [x] T-MF2 Gate 68: after the agent step "Diagnose the class", add the `wing-commander-context` re-mint, the `wing-commander-refresh-remote` call and the `wing-commander-agent-ran-signal` call, matching the other agent jobs.
- [x] T-MF3 Gate 181: compose the agent step's tool arguments with `wing-commander-tool-args` so `--disallowedTools` carries `Read(//proc/**)` and `Bash(*proc/*)`.
- [x] T-MF4 `verify-transcript-retention-declared.py`: set `retention-days: 90` on the "Upload the execution output" step.
- [x] T-MF5 `verify-zizmor.py` (artipacked, job `publish`, step "Checkout the default branch", ~line 352): set `persist-credentials: false`. Add a waiver only if the publisher needs the persisted credential, and name the control if so.
- [x] T-MF6 `verify-setup-variable-rows.py`: add rows for `WING_COMMANDER_ALERT_AGENT_PAUSED` and `WING_COMMANDER_ALERT_AGENT_MODEL` to `docs/setup.md` section 3 (and update docs/reference.md if required).
- [x] T-MF7 `verify-board-status.py`: bring the raw relay of `WING_COMMANDER_ALERT_AGENT_MODEL` under the one switch rule, or register it in `PENDING_SHELL_READERS`, whichever matches how the other `*_MODEL` variables are read.
- [x] T-MF8 Run the named gates (23, 68, 181, verify-transcript-retention-declared, verify-zizmor, verify-setup-variable-rows, verify-board-status) with `python .github/scripts/run-local-gates.py <name>`. Apply the `review-step-gating` skill, since `if:` and `continue-on-error:` change.

## Maintainer Feedback (PR #1629 review, 2026-12-11)

- [x] T-MF9 Set `persist-credentials: false` on the `publish` job's "Checkout the default branch" step in `propose-alert-resolutions.yml` so the minted App token stays out of the checkout (maintainer request on PR #1629).
- [x] T-MF10 In `.github/scripts/alert_proposals_publish.py`, push without a stored credential: pass the token for the push call alone from `GH_TOKEN` (e.g. `git -c http.https://github.com/.extraheader="AUTHORIZATION: basic <base64 x-access-token:TOKEN>" push --force origin <branch>`). Never write it to `.git/config`, never print or log it. Reuse an existing token-push pattern in the repo if one exists.
- [x] T-MF11 Add a test that the publish path pushes with the per-call credential and writes nothing to the git config.
- [x] T-MF12 Run `verify-zizmor.py`, `verify-propose-alert-resolutions.py` and the publish script's tests by name via `python .github/scripts/run-local-gates.py <name>`. Add NO waiver to `zizmor-findings-waivers.json`.

## Review Gate Round 1 Findings

- [x] Review finding: patch_paths ignores rename/copy headers so a patch can write to a forbidden path

  patch_paths reads only diff --git and ---/+++ lines, so rename to or copy to targets such as CLAUDE.md bypass the allowlist and forbidden-prefix checks.

  - .github/scripts/alert_proposal.py

  Detail: Quoted-path headers also yield a leading quote that defeats the FORBIDDEN prefix check.

- [x] Review finding: open_draft branches each proposal from the previous one's HEAD, not the default branch

  git checkout -B branch has no start point, so later draft PRs carry earlier patches, and a failed apply leaves the tree dirty for the next class.

  - .github/scripts/alert_proposals_publish.py

- [x] Review finding: gh pr create --label alert-proposal needs a label that nothing creates

  The alert-proposal label is never created, so PR creation fails after the branch is pushed and every publish ends as publish-failed.

  - .github/scripts/alert_proposals_publish.py
  - .github/scripts/alert_proposals_select.py

- [x] Review finding: Settled-class record is lost when the latest completed run lacks the artifact

  select downloads alert-settled-classes from the latest completed run, which may be failed or cancelled, and swallows download errors with || true.

  - .github/workflows/propose-alert-resolutions.yml

  Detail: record runs only when publish succeeded.

- [x] Review finding: Precondition verdict is looked up by agent-supplied entry_id, not the entry the patch adds

  run_dap judges whatever entry_id the agent names, so a patch adding a different entry can ride on an existing entry's passing verdict.

  - .github/scripts/alert_proposals_precondition.py

- [x] Review finding: Stale-class check can never fire because live_keys comes from the same run's selection (settled by T-MF17: dead branch removed)

  live_keys is read from the alert-selection artifact that select already used, and nothing re-reads open alerts before publish.

  - .github/scripts/alert_proposals_publish.py

- [x] Review finding: Reported ratio excludes settle:* refusals, overstating SC-006

  The denominator is proposed plus needs_owner only, so classes refused for shape, workflow-held or precondition reasons are left out.

  - .github/scripts/alert_proposals_record.py

- [x] Review finding: One publish-failed class skips the record job and drops every other outcome

  publish exits 1 on any publish-failed class, and record requires publish success, so the run's other outcomes are not applied.

  - .github/scripts/alert_proposals_publish.py
  - .github/workflows/propose-alert-resolutions.yml

## Review Gate Round 2 Findings

- [x] Review finding: Closed-draft loop in alert_class.select deletes newer-fingerprint entries and re-fires every run

  For owner-closed drafts whose (class_key, fingerprint) is absent after prune(), select() removes all entries for the class_key and adds a settled entry under the old fingerprint, so the class looks never-seen and failure counts never reach 2.

  - .github/scripts/alert_class.py

  Detail: Class K closed draft fp1; alerts change to fp2 and K is recorded under fp2; next run removes fp2 entry and appends settled(fp1).

- [x] Review finding: Settled-class record is wiped when read emits no classes (kill switch / pause)

  prune(record, classes) drops every entry when classes is empty, and record uploads the empty record as alert-settled-classes, so all settled classes are re-diagnosed once the switch is lifted.

  - .github/scripts/alert_proposals_select.py

  Detail: WING_COMMANDER_ALERT_AGENT_PAUSED yields classes [], select prunes all, record uploads empty.

- [x] Review finding: Agent Write permission uses single-slash runner.temp path unlike repo's /${{ runner.temp }} convention

  Write(${{ runner.temp }}/proposals/KEY.json) may not match the absolute path, so writes are denied and every class reads as failure.

  - .github/workflows/propose-alert-resolutions.yml

  Detail: shared-pr-reviewer.yml:415 uses Read(/${{ runner.temp }}/...).

- [x] Review finding: ref_written_by_maintainers treats workflow_run/workflow_call as safe events

  workflow_run exposes attacker-controlled head_sha for fork PRs and workflow_call inherits its caller's event, and the script never checks the checkout ref, so a real untrusted-checkout alert could be dismissed.

  - .github/scripts/preconditions/ref_written_by_maintainers.py

  Detail: SAFE_EVENTS set at line 34.

- [x] Review finding: has_alert_number regex false-positives on step/job names in handoff files

  The regex runs over whole handoff files including step names and paths, so a step named 'Upload alerts (7 days)' raises AlertNumberError or HandoffError and fails the daily run or settles as shape.

  - .github/scripts/alert_proposal.py

  Detail: Pattern \balerts?\b[^\n]{0,20}?\b\d{1,9}\b.

- [x] Review finding: record job skipped when precondition/publish fails or outcomes.json is absent, so failures go unrecorded (settled by T-MF16)

  record runs only when publish succeeded or failed; a skipped publish yields no alert-settled-classes artifact and failure counts do not advance.

  - .github/workflows/propose-alert-resolutions.yml

  Detail: Next run's Fetch previous record falls back to an older record.

- [x] Review finding: Publish staleness check can never fire (settled by T-MF17)

  live_keys comes from the same classes.json that select already used and nothing re-reads open alerts before publishing, so the stale outcome is unreachable.

  - .github/scripts/alert_proposals_publish.py

  Detail: Unchecked 'Stale-class check' item in tasks.md.

- [x] Review finding: Precondition verdict covers only the named entry; other register changes ride along (settled by T-MF18)

  A patch adding one passing entry can also modify existing entries, and only the named entry_id is verified.

  - .github/scripts/alert_proposals_precondition.py

  Detail: _adds_entry only checks an added line names the id.

- [x] Review finding: preconditions/_workflow.py duplicates the indentation scanner in wc_alert_location.py (settled by T-MF19)

  Job/step/name/id scanning helpers are re-implemented, violating the one-home rule so fixes can diverge.

  - .github/scripts/preconditions/_workflow.py

## Maintainer Feedback (PR #1629, Opus implement cycle, 2026-12-11)

Owner decision (2026-12-11) on PR #1629: one more implement cycle on Opus. Before changing anything, check each item against head 5136bc4. Skip any item that is already fixed and record that it was skipped. Every fix needs a test that fails without it. Run the gates for changed files by name.

- [x] T-MF13 Gate 27 (lint-shard-2): in `specs/010-reusable-pipeline/contracts/stage-interfaces.md` (line ~368), change the documented `Write(${{ runner.temp }}/proposals/...)` to the shipped string `Write(/${{ runner.temp }}/proposals/${{ matrix.cls.key }}.json)`. Do NOT change `propose-alert-resolutions.yml`. Run gate 27 by name.

## Maintainer Feedback (PR #1629, closed-draft fingerprint, 2026-12-11)

- [x] T-MF14 `.github/scripts/alert_class.py` `select()`: in the closed-draft loop, keep the entry with the newest fingerprint and its failure count. Do not drop it in favour of an entry with an older fingerprint. Add a test that fails on head 5136bc4: two consecutive closed drafts for the same class with the same newest fingerprint must reach count 2 and settle, which is FR-016 'retry once, then settle'.
  - Cycle 11 note: the older-fingerprint drop was already fixed at 5136bc4 (live-fingerprint guard; test_closed_draft_under_old_fingerprint_keeps_newer_entry). One gap remained and is fixed: a draft closed under the live fingerprint was ignored when the class already had a failed entry. It now settles the class and keeps the failure count (test_closed_retry_draft_settles_keeping_failure_count fails on 5136bc4). A closed draft still settles at once rather than counting toward 2, as the spec's clarification (owner-closed → settled) requires. test_old_closed_draft_lets_newest_fingerprint_reach_two_and_settle pins 'retry once, then settle' beside an old closed draft.

## Maintainer Feedback (PR #1629, precondition safe events, 2026-12-11)

- [x] T-MF15 `.github/scripts/preconditions/ref_written_by_maintainers.py`: check whether `workflow_run` and `workflow_call` are in `SAFE_EVENTS`, and remove them if they are. Add a test asserting that both events are excluded and that a ref written by either is judged not maintainer-written. Run the gates for the changed files by name.
  - Cycle 11 note: both were already excluded at 5136bc4, so the code is unchanged. test_workflow_run_and_call_are_not_safe_events pins the exclusion.

## Maintainer Feedback (PR #1629, record job gating, 2026-12-11)

- [x] T-MF16 `.github/workflows/propose-alert-resolutions.yml` `record` job: gate it so it runs whenever `select` succeeded, even when the `precondition` or `publish` jobs failed or were skipped, using `!cancelled()` together with `needs.select.result == 'success'`. Make the recording step (`.github/scripts/alert_proposals_record.py`) handle an absent `outcomes.json`: the settled state from `select` must still be written, and the step must not crash. Add a fixture or test for the absent-`outcomes.json` case that fails without the fix, and extend `verify-propose-alert-resolutions.py` if it checks the job graph. Run the gates for the changed files by name (`python .github/scripts/run-local-gates.py <name>`) and apply the `review-step-gating` skill, since an `if:` changes. This settles the unchecked Round 2 finding "record job skipped when precondition/publish fails or outcomes.json is absent".

## Maintainer Feedback (PR #1629, publish staleness check, 2026-12-11)

- [x] T-MF17 `.github/scripts/alert_proposals_publish.py` staleness check: `live_keys` are derived from the same classes.json that selection used, so the 'class no longer live' branch is unreachable. Do one of two things. Either re-derive live keys from a fresh read of open alerts at publish time, with a test where a class disappears between select and publish and is not published, or remove the dead branch and every comment, doc or summary claim that it exists. Add a test that fails on head 5136bc4 for whichever option is chosen. This settles the unchecked Round 1 finding "Stale-class check can never fire because live_keys comes from the same run's selection" and the Round 2 finding "Publish staleness check can never fire".

## Maintainer Feedback (PR #1629, register patch scope, 2026-12-11)

- [x] T-MF18 `.github/scripts/alert_proposals_precondition.py`: compare the patched `.github/decided-alert-classes.json` with the base. Refuse the patch, which fails the precondition, if it adds, removes or modifies any entry other than the one named for this class. Add tests for each case: a sibling entry modified, a sibling removed, an extra entry added, and only the named entry changed, which still passes. This settles the unchecked Round 2 finding "Precondition verdict covers only the named entry; other register changes ride along". Run the gates for the changed files by name (`python .github/scripts/run-local-gates.py <name>`).

## Maintainer Feedback (PR #1629, indentation scanner single home, 2026-12-11)

- [x] T-MF19 Consolidate the workflow indentation scanner. Keep a single implementation in either `.github/scripts/wc_alert_location.py` or `.github/scripts/preconditions/_workflow.py`, and have the other module import it. Delete the duplicated code. Existing tests for both modules must pass. Following CLAUDE.md, add a 'single home' check to the nearest existing gate, e.g. `verify-propose-alert-resolutions.py`, that fails if the scanner is re-implemented.
- [x] T-MF20 Run the gates for every file changed by T-MF13 to T-MF19 by name (`python .github/scripts/run-local-gates.py <name>`), then let the full suite decide convergence.

## Review Gate Round 3 Findings

- [x] Review finding: Alert-number-shaped step/job/file names crash the daily read job

  write_handoff runs assert_no_alert_numbers over location.step/job/file, so a step named 'Build #2' raises uncaught AlertNumberError and no classes.json is written.

  - .github/scripts/alert_proposals_read.py

  Detail: read_handoff in select/precondition/publish would reject the same strings.

  - Cycle 12: build_classes drops an alert whose rule, file, job or step carries a number shape and counts it in the summary ("left for a human"); test_number_shaped_step_name_is_dropped_not_a_crash.

- [x] Review finding: gh pr list --limit 200 silently truncates alert-proposal PR listing

  Open or owner-closed drafts beyond the newest 200 are not seen, so classes are re-proposed as duplicates or rejected classes are re-proposed.

  - .github/scripts/alert_proposals_select.py

  - Cycle 12: limit raised to 1000 and a listing that fills the limit fails the select job visibly; test_full_pr_listing_fails_as_possibly_truncated.

- [x] Review finding: Infrastructure failures count toward the two-failure settle limit

  Rate limits, turn ceilings and transient unevaluable verdicts are recorded as failure/settle:precondition, settling a class permanently without bad model output.

  - .github/scripts/alert_class.py

  - Cycle 12: a precondition verdict of `unevaluable` or a missing verdict is now a `failure` (retried once, FR-012b) instead of `settle:precondition`; only `fail` settles at once (test_unevaluated_precondition_is_a_retryable_failure). Agent-call failures (rate limit, timeout, hard stop) still count once each, as FR-012b and User Story 3 scenario 5a require ("retry once, then escalate, so one transient failure such as an API 429 does not park a class").

- [x] Review finding: Proposal path checks do not normalise '..' components

  _forbidden and the precondition/fixture prefix allow-list use raw string prefixes, so paths like preconditions/../../../CLAUDE.md pass the check.

  - .github/scripts/alert_proposal.py

  Detail: The rules-file refusal then rests on git rejecting the patch.

  - Cycle 12: check() refuses (shape) any absolute path or one with an empty, `.` or `..` component; test_dot_dot_path_refused.

- [x] Review finding: run_dap requires rc==0 for the whole patched register

  A new entry's pass is gated on every other entry's precondition and on the shared time budget, so valid proposals can settle as precondition/unevaluable.

  - .github/scripts/alert_proposals_precondition.py

  - Cycle 12: run_dap evaluates only the named entry under its own full budget; an invalid named entry is `fail`; test_run_dap_judges_only_the_named_entry.

- [x] Review finding: not_open count for located entries includes other locations

  Only open alerts are filtered by location; not-open alerts of the rule at any location are counted in row['not_open'].

  - .github/scripts/dismiss_decided_alerts.py

  - Cycle 12: every alert of a located entry is judged by location (another file is ruled out without a read); test_not_open_count_is_scoped_to_the_location.

- [x] Review finding: _DIFF_PATH matches hunk body lines starting '-- ' or '++ '

  A removed line like '-- note' is read as a file header, adding a bogus path and refusing a valid patch as outside the class location.

  - .github/scripts/alert_proposal.py

  - Cycle 12: patch_paths counts hunk body lines off each `@@` header as git does; test_hunk_body_lines_are_not_headers.

- [x] Review finding: Step-name matcher keeps trailing YAML comment and ignores quote escapes

  'name: Build # comment' resolves with the comment, so register entries with step: Build do not match and the alert goes to the agent as new.

  - .github/scripts/wc_alert_location.py

  - Cycle 12: _unquote reads the YAML scalar: a plain scalar stops at ` #`, quoted scalars resolve `\"` and `''` escapes; test_step_name_scalar_drops_comment_and_resolves_escapes.

## Maintainer Feedback (PR #1629, review round 4 findings, 2026-12-12)

Owner decision (2026-12-12) on PR #1629: one more implement cycle on Opus for all 9 findings of lifecycle review round 4 (head 757dcab). Before changing anything, check each item against head 757dcab. If an item is already fixed, skip it and record that it was skipped. Every fix needs a test that fails without it. Run the gates for the changed files by name (`python .github/scripts/run-local-gates.py <name>`).

- [X] T-MF21 `.github/scripts/alert_proposals_publish.py` `process()`: require the proposal's `class_key` to equal the selection key the proposal file was written for. Otherwise refuse it as `shape`. Test: a proposal file for class A whose body names class B is refused as `shape` and not published.
- [X] T-MF22 No-Actions-cache precondition (`.github/scripts/preconditions/`): it currently matches only `actions/cache`, `type=gha` and `ACTIONS_*_URL`. Also flag a `cache:` or `cache-dependency-path:` input on any `setup-*` action, or fail closed on any such key. Test: a fixture with `actions/setup-python` carrying `cache: pip` fails the precondition.
- [X] T-MF23 Step-before-agent precondition (`.github/scripts/preconditions/`): (a) strip comment lines before matching; (b) require that the removal targets the workspace checkout, so not just any `rm -rf` counts; (c) require a real `uses:` key, not the text `uses:` inside a string or comment; (d) treat local composite actions (`uses: ./...`) as possible agents. Add one failing fixture and test per sub-item.
- [X] T-MF24 Alert-number check on proposals (`.github/scripts/alert_proposal.py`): it scans patch context lines, so a valid patch is refused as `shape` and settled. Scan only added (`+`) lines, plus `summary` and `entry_id`. Tests: a context line with a number shape still passes, and an added line with one is still refused.
- [X] T-MF25 Subprocess timeouts in publish `Api._run` and `Tree._git` (`.github/scripts/alert_proposals_publish.py`) are not caught and abort the whole run. Catch `subprocess.SubprocessError` and `OSError`, and fail only the affected class. Test: a timeout on one class leaves the other classes published and the failed class recorded as failed.
- [X] T-MF26 `.github/workflows/propose-alert-resolutions.yml` precondition job: its 20-minute `timeout-minutes` is shorter than up to 10 × the 15-minute `PRECONDITION_BUDGET`. Either share one deadline across all proposals in the job, or raise the timeout to cover the worst case. Extend `verify-propose-alert-resolutions.py` to assert that the timeout and the budget are consistent, with a fixture that fails when they are not. Apply the `review-step-gating` skill if any `if:` or failing step changes.
- [X] T-MF27 Quoted patch paths (`.github/scripts/alert_proposal.py`): paths with octal escapes or `\n \t \\ \"` escapes are checked as spelled. Decode them as git does before the FORBIDDEN-prefix and `..` checks. Test: a quoted octal-escaped path that decodes to `CLAUDE.md` or `.claude/...`, and one that decodes to a `..` component, are both refused.
- [X] T-MF28 Decided-alert register overlap check (`.github/scripts/wc_decided_alert_register.py`): replace the guard that does nothing with `if i in bad or not isinstance(entry, dict): continue`. Test: a non-dict entry beside valid entries does not crash the check or wrongly invalidate the valid entries, and an entry already marked bad is skipped.
- [X] T-MF29 Single home for test suites: `test_alert_class` and `test_alert_proposal` run under both `verify-propose-alert-resolutions.py` and `verify-dismiss-decided-alerts.py`. Keep each suite in exactly one gate and remove it from the other. Add a check to the nearest gate that fails if a suite is registered under both.
- [X] T-MF30 Run the gates for every file changed by T-MF21 to T-MF29 by name, then let the full suite decide convergence.

  - Cycle 13: none of the nine was already fixed at head 757dcab; all nine built, none skipped. T-MF25's `Tree._git` lives in `alert_proposals_precondition.py` (a timeout there makes that class `unevaluable`, retried); publish's `Api._run` raises `ApiError`, making only that class `publish-failed`. T-MF26: one shared deadline (`JOB_BUDGET` 12 min + 3 git calls of 60 s + 5 min margin = the existing 20-minute timeout), so the workflow is unchanged and no `if:` moved. T-MF29: the alert-agent suites now run only under verify-propose-alert-resolutions.py, which fails if one is also listed in verify-dismiss-decided-alerts.py's `TEST_MODULES`. Gates run by name: verify-propose-alert-resolutions, verify-dismiss-decided-alerts, verify-gate-wiring, verify-script-unit-tests, verify-action-runtime-pins, verify-single-home-idioms, verify-zizmor, verify-untrusted-checkout-local-uses (13/13 pass).

## Maintainer Feedback (PR #1629, review round 5 finding 1, 2026-12-12)

Owner decision (2026-12-12), lifecycle review round 5 at head 4797bd8, finding 1. Every fix needs a test that fails without it. Run the gates for the changed files by name (`python .github/scripts/run-local-gates.py <name>`).

- [X] T-MF31 `.github/scripts/preconditions/step_before_agent.py`: require `rm` to be the command word of the matched command, not an argument to `echo`/`printf` or text inside a string, so `echo rm -rf "$GITHUB_WORKSPACE"` does not satisfy the precondition.
- [X] T-MF32 `.github/scripts/preconditions/step_before_agent.py`: treat any step carrying an `if:` (including `if: false`) as unproven for the workspace-wipe precondition.
- [X] T-MF33 Add tests that fail without T-MF31 and T-MF32: an echoed `rm -rf "$GITHUB_WORKSPACE"` step is not accepted; an `rm` step under `if: false`, and under any other `if:`, is not accepted; an unguarded real `rm -rf "$GITHUB_WORKSPACE"` step still passes. Run the gates for the changed files by name.

## Maintainer Feedback (PR #1629, review round 5 finding 2, 2026-12-12)

Owner decision (2026-12-12), lifecycle review round 5 at head 4797bd8, finding 2. Every fix needs a test that fails without it. Run the gates for the changed files by name (`python .github/scripts/run-local-gates.py <name>`).

- [X] T-MF34 `.github/scripts/wc_alert_location.py` `find_step`: return None when more than one step in the job matches the name, and have the CLI exit 2 on that ambiguity.
- [X] T-MF35 Add tests that fail without T-MF34: a job with two steps of the same name yields None from `find_step` and exit 2 from the CLI; a unique name still resolves to its step. Run the gates for the changed files by name.

## Maintainer Feedback (PR #1629, review round 5 finding 3, 2026-12-12)

Owner decision (2026-12-12), lifecycle review round 5 at head 4797bd8, finding 3. Every fix needs a test that fails without it. Run the gates for the changed files by name (`python .github/scripts/run-local-gates.py <name>`).

- [X] T-MF36 `.github/scripts/preconditions/no_actions_cache.py`: flag `setup-*` actions whose caching is on by default unless the step explicitly disables the cache.
- [X] T-MF37 `.github/scripts/preconditions/no_actions_cache.py`: match cache inputs by the `*-cache` key pattern (e.g. `package-manager-cache`), not only an exact `cache` key.
- [X] T-MF38 Add tests that fail without T-MF36 and T-MF37: a default-caching `setup-*` step with no cache input is flagged; one with the cache explicitly disabled is not; a `*-cache` key enabling caching is flagged. Run the gates for the changed files by name.

## Maintainer Feedback (PR #1629, review round 5 finding 4, 2026-12-12)

Owner decision (2026-12-12), lifecycle review round 5 at head 4797bd8, finding 4. Every fix needs a test that fails without it. Run the gates for the changed files by name (`python .github/scripts/run-local-gates.py <name>`).

- [X] T-MF39 `.github/scripts/dismiss_decided_alerts.py` `Api.read_file`: percent-encode the file path in the contents API URL.
- [X] T-MF40 `.github/scripts/dismiss_decided_alerts.py` `Api.read_file`: distinguish a 404 (file absent) from any other read failure; only a 404 may take the absent-file path.
- [X] T-MF41 `.github/scripts/dismiss_decided_alerts.py`: on a non-404 read failure, fail visibly (non-zero exit or explicit error) instead of silently falling back to a file-level location.
- [X] T-MF42 Add tests that fail without T-MF39 to T-MF41: a path with characters needing encoding is requested encoded; a 404 is handled as absent; a 5xx or other read error fails visibly and dismisses nothing at file level. Run the gates for the changed files by name.

## Maintainer Feedback (PR #1629, review round 5 finding 5, 2026-12-12)

Owner decision (2026-12-12), lifecycle review round 5 at head 4797bd8, finding 5. Every fix needs a test that fails without it. Run the gates for the changed files by name (`python .github/scripts/run-local-gates.py <name>`).

- [X] T-MF43 `.github/scripts/alert_proposal.py` `check()`: restrict the alert-number scan to the proposal's prose fields, or make the resulting refusal retryable so it does not settle the class for good.
- [X] T-MF44 Add tests that fail without T-MF43: an alert number appearing in a non-prose added line (e.g. a key, path or code value) does not permanently settle the class; a genuine prose violation is still refused. Run the gates for the changed files by name.

## Maintainer Feedback (PR #1629, review round 5 finding 6, 2026-12-12)

Owner decision (2026-12-12), lifecycle review round 5 at head 4797bd8, finding 6. Every fix needs a test that fails without it. Run the gates for the changed files by name (`python .github/scripts/run-local-gates.py <name>`).

- [X] T-MF45 `.github/scripts/alert_proposals_select.py` `proposal_prs`: replace the single `--state all --limit 1000` listing with full pagination, or with an open-PR listing plus a filtered closed listing, so the read stays complete past 1,000 proposal PRs.
- [X] T-MF46 Add tests that fail without T-MF45: with more than 1,000 proposal PRs (stubbed), the selection still reads completely and does not fail. Run the gates for the changed files by name.

  - Cycle 14: all sixteen built. T-MF31/32: `removes` tokenises each line with quote-aware operators and accepts `rm` only as the command word (past `VAR=` assignments and `sudo`); a removal step with any `if:` proves nothing. T-MF34: an ambiguous step name makes both precondition CLIs exit 2. T-MF36: DEFAULT_ON names setup-go, setup-node, setup-uv, setup-bun and setup-gradle with the input/value that turns caching off. T-MF37: any `cache`/`*-cache` key is a hit unless its value turns caching off (`true` on `no-`/`disable-`/`skip-` keys). T-MF41: an alert whose file read fails other than 404 is left open as `location-unreadable` and fails the run. T-MF43: the retryable option — a number shape in the patch is refused with settle None (a failure); summary/entry_id still settle as shape. T-MF45: `gh api --paginate` over the pulls endpoint (the select job holds `pull-requests: read`), label filtered locally. Gates run by name: verify-propose-alert-resolutions, verify-dismiss-decided-alerts, verify-gate-wiring, verify-script-unit-tests, verify-single-home-idioms, verify-action-runtime-pins, verify-zizmor, verify-untrusted-checkout-local-uses (13/13 pass).

## Maintainer Feedback (PR #1629, review round 6 finding 1, 2026-12-13)

Owner decision (2026-12-13), lifecycle review round 6 at head d4968e1, finding 1 (security). Every fix needs a test that fails without it. Run the gates for the changed files by name (`python .github/scripts/run-local-gates.py <name>`).

- [X] T-MF47 `.github/scripts/alert_proposals_precondition.py`: stop a proposed `preconditions/*.py` from forging a pass. Run the child with a scrubbed environment and a private temporary cwd, and write `precondition-verdicts.json` somewhere the child cannot reach. It must not be able to touch `selection.json` or the proposals directory either. As an alternative, have the publisher re-derive the pass itself instead of trusting the written verdict.
- [X] T-MF48 Add tests that fail without T-MF47. A precondition script that tries to write or overwrite the verdicts file, `selection.json` or a proposal file must not change the recorded verdict or those inputs. A script that reads a secret-shaped env var must not see it. An honest pass and an honest fail are still recorded correctly. Run the gates for the changed files by name.

## Maintainer Feedback (PR #1629, review round 6 finding 2, 2026-12-13)

Owner decision (2026-12-13), lifecycle review round 6 at head d4968e1, finding 2. Every fix needs a test that fails without it. Run the gates for the changed files by name (`python .github/scripts/run-local-gates.py <name>`).

- [X] T-MF49 `.github/scripts/alert_proposals_read.py` `main`: catch `dda.ReadError` raised from `resolved_location`, as well as `ListingError`. Fail with a non-zero exit and a step-summary line saying what could not be read, not a bare traceback.
- [X] T-MF50 Add tests that fail without T-MF49. A stubbed `resolved_location` that raises `dda.ReadError` (5xx or timeout) makes `main` exit non-zero, writes the failure summary and raises no traceback. Run the gates for the changed files by name.

## Maintainer Feedback (PR #1629, review round 6 finding 3, 2026-12-13)

Owner decision (2026-12-13), lifecycle review round 6 at head d4968e1, finding 3. Every fix needs a test that fails without it. Run the gates for the changed files by name (`python .github/scripts/run-local-gates.py <name>`).

- [X] T-MF51 `.github/scripts/alert_proposals_read.py`: apply the `possibly_reopened` filter only to alerts that have a dismissal history (a non-null `dismissed_at`). An open alert that was never dismissed is not dropped just because `updated_at > created_at`.
- [X] T-MF52 Add tests that fail without T-MF51. An open alert with no `dismissed_at` and `updated_at > created_at` is kept. An alert that was dismissed and then reopened is still handled the way the existing filter intends. Run the gates for the changed files by name.

## Maintainer Feedback (PR #1629, review round 6 finding 4, 2026-12-13)

Owner decision (2026-12-13), lifecycle review round 6 at head d4968e1, finding 4 (security). Every fix needs a test that fails without it. Run the gates for the changed files by name (`python .github/scripts/run-local-gates.py <name>`).

- [X] T-MF53 `.github/scripts/alert_proposal.py` `_norm`: follow git's `-p1` rule. For every path that isn't `/dev/null`, drop exactly the first path component, whatever it is, instead of stripping only `a/` or `b/` prefixes. The validated path must then match the path `git apply` writes.
- [X] T-MF54 Add tests that fail without T-MF53. An unprefixed header such as `--- .github/x` is checked as the path git writes (`x`, the first component `.github` dropped). A header such as `--- a/b/file` is checked as `b/file`. `/dev/null` is left unchanged. Where practical, compare the result against `git apply --numstat` on the same patch. Run the gates for the changed files by name.

## Maintainer Feedback (PR #1629, review round 6 finding 5, 2026-12-13)

Owner decision (2026-12-13), lifecycle review round 6 at head d4968e1, finding 5. Every fix needs a test that fails without it. Run the gates for the changed files by name (`python .github/scripts/run-local-gates.py <name>`).

- [X] T-MF55 `.github/scripts/alert_proposal.py`: handle a class with a missing (null) file explicitly in the PR title, the PR body and the matrix entry. Use a deliberate rendering or omission, never the literal `None` or `null`.
- [X] T-MF56 Add tests that fail without T-MF55. For a class with a null file, the rendered title, body and matrix contain neither `None` nor `null`. A class with a file still renders that file. Run the gates for the changed files by name.

## Maintainer Feedback (PR #1629, review round 6 finding 6, 2026-12-13)

Owner decision (2026-12-13), lifecycle review round 6 at head d4968e1, finding 6 (security). Every fix needs a test that fails without it. Run the gates for the changed files by name (`python .github/scripts/run-local-gates.py <name>`).

- [X] T-MF57 `.github/scripts/preconditions/ref_written_by_maintainers.py`: remove `issues` from `SAFE_EVENTS` and keep `issue_comment` out. Make the docstring match: safe events are only those an outsider cannot fire.
- [X] T-MF58 Add tests that fail without T-MF57. A workflow triggered by `issues` does not pass the precondition, and neither does one triggered by `issue_comment`. A workflow triggered only by events in the safe list still passes. Run the gates for the changed files by name.

## Maintainer Feedback (PR #1629, review round 6 finding 7, 2026-12-13)

Owner decision (2026-12-13), lifecycle review round 6 at head d4968e1, finding 7. Every fix needs a test that fails without it. Run the gates for the changed files by name (`python .github/scripts/run-local-gates.py <name>`).

- [X] T-MF59 `.github/scripts/preconditions/step_before_agent.py`: state the intended direction in the docstring. The step must come before every agent step in the job, and the proof does not hold when there is no agent step after it. Make `verdict` match: it returns 0 only when the step precedes every agent step.
- [X] T-MF60 Add a test for each order, each failing without T-MF59: the step before all agent steps passes; the step after an agent step fails; the step between two agent steps fails; and the no-agent-step-follows case gives the result the docstring states. Run the gates for the changed files by name.

  - Cycle 15: all fourteen built. T-MF47: the selection, every proposal and the checkout (tracked files, into memory) are read before any precondition runs; each proposal gets a fresh temp copy written from that snapshot, `git apply` runs there with no repository or git config above it, and the child runs from the copy with a scrubbed environment (PATH, HOME/TMPDIR = the copy) and no_new_privs; the job is a child subreaper and kills every descendant after each proposal; a precondition that rewrites the selection or a proposal file has them put back and its proposal fails; the verdicts file is written last, replacing any planted file or symlink. T-MF51: dropped only with a non-null `dismissed_at` and `updated_at` after it (unreadable times: dropped). T-MF55: title omits ` in <file>`, body shows `(none)`, the matrix jq defaults `file` to "". T-MF59: kept the remove-and-redo requirement (the T-MF23/31/32 evasion fixtures) and made "precedes every agent step" necessary: no agent step after it, or any before it, is 1; the `late` job moved from precond-agent-ok.yml to precond-agent-order.yml. Gates run by name: verify-propose-alert-resolutions, verify-dismiss-decided-alerts, verify-gate-wiring, verify-script-unit-tests, verify-single-home-idioms, verify-zizmor, verify-untrusted-checkout-local-uses, verify-comment-canonical-pointers, verify-workflow-size, verify-actionlint (15/15 pass).

## Maintainer Feedback (PR #1629, register path single home in tests, 2026-12-13)

Owner request (2026-12-13) on PR #1629: lint-shard-1 Gate 112 self-test case `register-one-home-shipped-clean` was red on head 947417f. Run the gates for the changed files by name (`python .github/scripts/run-local-gates.py <name>`).

- [X] T-MF61 `.github/scripts/test_alert_proposals_jobs.py`: replace the hard-coded `REG = ".github/decided-alert-classes.json"` (line 639) with the register's single home, `alert_proposal.REGISTER_PATH` (as lines 286 and 297 already use) or `wc_decided_alert_register.REGISTER_PATH`, and update its uses (lines 656, 665) to match.
- [X] T-MF62 Run the gates for the changed files by name, including Gate 112 and its self-test, and confirm the `register-one-home-shipped-clean` case passes.

## Maintainer Feedback (PR #1629, review round 7 findings 1-4, 2026-12-14)

Owner decision (2026-12-14), lifecycle review round 7 at head ad0455f: one more Opus implement cycle that fixes the two security findings (1, 4) and makes the two pattern-based preconditions (findings 2, 3) fail closed. Findings 5 and 6 are out of this cycle and go on the Maintenance backlog. Do not build them here. Every fix needs a test that fails without it. Run the gates for the changed files by name (`python .github/scripts/run-local-gates.py <name>`).

- [X] T-MF63 (finding 1, security) `.github/workflows/propose-alert-resolutions.yml` agent job: scope `Read`, `Grep` and `Glob` the way `shared-review`'s `find` step does. Add `Read(//proc/**)`, `Read(//sys/**)` and `Read(//dev/**)` to the disallowed tools, and pin `--permission-mode default`.
- [X] T-MF64 (finding 1) Update `specs/010-reusable-pipeline/contracts/stage-interfaces.md` to the exact allowed and disallowed tool strings and permission mode the workflow now ships, so Gate 27 stays green. Add a test or gate assertion that fails without T-MF63: the shipped agent step has no unscoped `Read`, `Grep` or `Glob`, denies `/proc`, `/sys` and `/dev`, and pins `--permission-mode default`.
- [X] T-MF65 (finding 4, security) `.github/scripts/alert_proposal.py` `body()`: render the agent-written summary inertly in the draft PR body. Use either a fenced code block whose fence the summary cannot close, or neutralise `@`, `<`, `[` and `]`. The summary must not be able to notify anyone, form a link or inject HTML or markdown.
- [X] T-MF66 Add tests that fail without T-MF65. A summary containing `@someone`, `[x](https://example.invalid)`, `<img src=x>` and a stray code fence renders with no live mention, link, HTML or broken-out fence. An ordinary summary is still readable in the body.
- [X] T-MF67 (finding 2, fail closed) `.github/scripts/preconditions/no_actions_cache.py`: replace the enumeration of caching cases with an explicit allowlist of actions known not to cache (first-party `actions/checkout`, `actions/upload-artifact` and similar). The check passes only when every `uses:` in the job is on the allowlist and none has a `cache` or `*-cache` input. Any other third-party or unknown action, including a local or docker `uses:`, gives the verdict "unproven".
- [X] T-MF68 (finding 3, fail closed) `.github/scripts/preconditions/step_before_agent.py`: a later checkout counts only when it has no `if:`, no `continue-on-error`, and the same repository and ref. Anything the script cannot prove gives "unproven".
- [X] T-MF69 Carry "unproven" through as its own outcome, separate from pass and fail (for example a distinct exit code recorded by `.github/scripts/alert_proposals_precondition.py`). An "unproven" verdict must never let a register entry or dismissal through. It ends as "needs the owner" and holds the class for the owner.
- [X] T-MF70 Add tests that fail without T-MF67, T-MF68 and T-MF69. In `no_actions_cache`: a job with only allowlisted actions and no cache inputs passes; an allowlisted action with a `cache` or `*-cache` input does not pass; an unknown third-party action is "unproven". In `step_before_agent`: a later checkout with an `if:`, with `continue-on-error`, with another repository or with another ref is not counted, and an unprovable shape is "unproven". End to end: an "unproven" verdict produces no register entry or dismissal and is reported as needs the owner. The honest pass and fail fixtures that exist today still give the same results.
- [X] T-MF71 Run the gates for the changed files by name, including Gate 27 (the stage-interfaces contract), verify-propose-alert-resolutions, verify-script-unit-tests, verify-zizmor and verify-actionlint.

  - Cycle 17: all nine built. T-MF63: allowed `Read(./**),Write(<proposal>)`, Grep and Glob unallowed, `Read(//proc/**)`, `Read(//sys/**)`, `Read(//dev/**)` denied, `--permission-mode default` pinned. T-MF64: the contract row matches, and verify-propose-alert-resolutions gains the `agent-tool-scope` check, the fixture `agent-unscoped-read.yml` and unit tests. T-MF65: the summary goes in a ```` ```text ```` block whose fence is one backtick longer than any backtick run in it. T-MF67: an allowlist (checkout, upload-artifact, download-artifact, setup-python). Caching found is still 1. Any other `uses:`, or a cache key that turns caching off, is 3 (unproven). This repository is therefore unproven: it uses local composites and claude-code-action. The T-MF36 "caching explicitly off" cases are now unproven, not pass. T-MF68: a removal followed only by checkouts that are not provable redos is 3; the existing evasion fixtures still give 1. T-MF69: `UNPROVEN_EXIT = 3` lives in wc_decided_alert_register, which also adds `unproven` to VERDICTS. dap maps exit 3 to `unproven`, dismissal leaves its alerts `left-open:precondition-unproven` and fails the run, and publish turns it into `needs-owner`, so no PR opens and the class is held. Gates run by name: verify-propose-alert-resolutions, verify-dismiss-decided-alerts, verify-stage-tool-lists, verify-tooling-statement, verify-maintainer-only-comments, verify-script-unit-tests, verify-zizmor, verify-actionlint, verify-comment-canonical-pointers, verify-gate-wiring, verify-single-home-idioms, verify-workflow-size, verify-untrusted-checkout-local-uses (all pass).
  - Cycle 18: T-MF70 was built in cycle 17 but left unticked. test_preconditions.py covers no_actions_cache (allowlist-only pass, cache and *-cache inputs, unknown actions unproven) and step_before_agent (a redo with `if:`, `continue-on-error`, another repository or another ref is unproven; `main` reports unproven). test_alert_proposals_jobs.py (exit 3 recorded as unproven, publish gives needs-owner and opens no PR, class held) and test_dismiss_decided_alerts.py (unproven left open, never dismissed) cover the end-to-end path. The honest pass and fail fixtures are unchanged. Gates run by name: verify-script-unit-tests, verify-propose-alert-resolutions, verify-dismiss-decided-alerts (3/3 pass).

## Maintainer Feedback (PR #1629, review round 8 finding 1, 2026-12-15)

Owner decision (2026-12-15) on PR #1629, lifecycle review round 8 at head 35ddd58, finding 1. Keep the fail-closed design from round 7: nothing here may let an unproven case pass. Every fix needs a test that fails without it. Run the gates for the changed files by name (`python .github/scripts/run-local-gates.py <name>`).

- [X] T-MF72 `.github/scripts/preconditions/no_actions_cache.py`: resolve a local composite (`uses: ./.github/actions/...`) by reading its `action.yml` and applying the same no-cache rule to its steps, recursively. A composite whose `action.yml` can't be read or parsed stays unproven (exit 3).
- [X] T-MF73 `.github/scripts/preconditions/no_actions_cache.py`: add the actions this repository's agent jobs actually use that do not cache (for example `anthropics/claude-code-action`, `actions/create-github-app-token`) to the allowlist, each with a one-line reason comment.
- [X] T-MF74 `.github/scripts/preconditions/no_actions_cache.py`: any other third-party action stays unproven (exit 3). Do not add a wildcard or owner-level allow.
- [X] T-MF75 Add tests in `.github/scripts/test_preconditions.py` that fail without T-MF72 to T-MF74: (i) a job that uses a readable local composite whose steps are all allowlisted passes; (ii) a composite with a caching or unknown step stays unproven or fails; (iii) a composite that can't be read stays unproven; (iv) nested composites are resolved recursively; (v) a non-allowlisted third-party action stays unproven; (vi) the check passes on at least one real agent job in this repository. Run the gates for the changed files by name.

  - Cycle 19: a local `uses:` under `./.github/actions/` (or the same path under `./.wing-commander-pipeline/`) is resolved through its `action.yml`/`action.yaml` runs block, recursively. A missing, unparsable, non-composite, self-including or out-of-tree composite is 3. The allowlist gains `actions/create-github-app-token`, `anthropics/claude-code-action` (its nested setup-bun step sets `no-cache: true`) and `aws-actions/configure-aws-credentials`, each with a reason comment and no wildcard. A new `--workflow F --job J` mode checks one job's steps. With it, the `agent` job of propose-alert-resolutions.yml passes (0). The repository as a whole stays unproven (docker/*, setup-uv, reusable workflow calls).

## Maintainer Feedback (PR #1629, review round 8 finding 2, 2026-12-15)

Owner decision (2026-12-15) on PR #1629, lifecycle review round 8 at head 35ddd58, finding 2. Correct the comment only; do not change behaviour. The test must fail if the needs-owner mapping or the hold-until-fingerprint-change rule changes. Run the gates for the changed files by name (`python .github/scripts/run-local-gates.py <name>`).

- [X] T-MF76 `.github/scripts/alert_proposals_publish.py` (the comment on the `unproven` register-entry branch, ~line 156, which says it "settles nothing"): rewrite it to say that `needs-owner` maps to `settle:owner` in `.github/scripts/alert_proposals_record.py`, and that the class is held for the owner until its fingerprint changes. Leave the behaviour unchanged.
- [X] T-MF77 Add or extend a test showing that an unproven (`needs-owner`) outcome records `settle:owner`, that the class is skipped while its fingerprint is unchanged, and that it is selected again once the fingerprint changes. Run the gates for the changed files by name.

## Maintainer Feedback (PR #1629, review round 8 finding 3, 2026-12-15)

Owner decision (2026-12-15) on PR #1629, lifecycle review round 8 at head 35ddd58, finding 3. Keep the fail-closed design from round 7: nothing here may let an unproven case pass. Every fix needs a test that fails without it. Run the gates for the changed files by name (`python .github/scripts/run-local-gates.py <name>`).

- [X] T-MF78 `.github/scripts/alert_proposals_precondition.py`: when `git apply` fails in the private copy, return a retryable outcome instead of the `fail` verdict that maps to `settle:precondition`. Route it through the existing "retry once, then settle" rule, so the class settles only after the retry also fails.
- [X] T-MF79 Add tests that fail without T-MF78: (i) on the first attempt, a patch that won't apply is recorded as retryable and does not settle the class; (ii) on the second consecutive failure, it settles under the existing rule; (iii) a real precondition `fail` on a patch that applied still maps to `settle:precondition`. Run the gates for the changed files by name.

## Maintainer Feedback (PR #1629, review round 8 finding 4, 2026-12-15)

Owner decision (2026-12-15) on PR #1629, lifecycle review round 8 at head 35ddd58, finding 4. Every fix needs a test that fails without it. Run the gates for the changed files by name (`python .github/scripts/run-local-gates.py <name>`).

- [X] T-MF80 `.github/scripts/wc_alert_location.py`: change `_step_ident` to work out the step mapping's real key column from the `- ` item line (the column of the first key after the dash and its spaces) and match `name:`/`id:` at that column. Drop the fixed matching at item indent and item indent + 2.
- [X] T-MF81 Add tests in `.github/scripts/test_wc_alert_location.py` that fail without T-MF80: (i) a step written `-   name: x` (and `-    id: y`) resolves to the right step name and id; (ii) keys nested deeper (for example inside `with:`) are still not mistaken for the step's `name:` or `id:`. Run the gates for the changed files by name.

## Maintainer Feedback (PR #1629, review round 8 finding 5, 2026-12-15)

Owner decision (2026-12-15) on PR #1629, lifecycle review round 8 at head 35ddd58, finding 5 (one-home rule). Every fix needs a test that fails without it. Run the gates for the changed files by name (`python .github/scripts/run-local-gates.py <name>`).

- [X] T-MF82 Move `_key_column` into `.github/scripts/preconditions/_workflow.py` so it is defined in one place. Resolve any difference between the two current signatures (`_key_column(line)` in `no_actions_cache.py` and `_key_column(first)` in `step_before_agent.py`). Import it in `.github/scripts/preconditions/no_actions_cache.py` and `.github/scripts/preconditions/step_before_agent.py`, and delete both local copies.
- [X] T-MF83 Add a unit test for the shared `_key_column` in `_workflow.py`. Add a check to the nearest existing gate (for example `verify-propose-alert-resolutions.py`) that fails if `def _key_column` appears in any preconditions module other than `_workflow.py`. Run the gates for the changed files by name.

## Maintainer Feedback (PR #1629, review round 8 finding 6, 2026-12-15)

Owner decision (2026-12-15) on PR #1629, lifecycle review round 8 at head 35ddd58, finding 6. Every fix needs a test that fails without it. Run the gates for the changed files by name (`python .github/scripts/run-local-gates.py <name>`).

- [X] T-MF84 `.github/scripts/alert_class.py` `select()`: match open proposals on `(class_key, fingerprint)`, not on `class_key` alone. Update the callers that build `open_proposals` so each one supplies the fingerprint, and update the docstring.
- [X] T-MF85 `.github/scripts/alert_class.py` `select()`: build the open-proposal set once, before the loop, not `set(open_proposals)` on every iteration.
- [X] T-MF86 Add tests in `.github/scripts/test_alert_class.py` that fail without T-MF84: (i) an open proposal with the same key and fingerprint still skips the class; (ii) an open proposal with the same key and a stale fingerprint does not block selection of the changed class. Run the gates for the changed files by name.

  - Cycle 19 (T-MF76 to T-MF86): T-MF76 changes the comment only. T-MF77's test in test_alert_proposals_jobs.py follows unproven through needs-owner and `settle:owner`: the class is skipped under the same fingerprint and selected after it changes. T-MF78: a failed `git apply` is `unevaluable`, which publish records as a failure, so the class is `failed` first and `settled` (failures) on the second. A real `fail` still gives `settle:precondition`. T-MF80: `_step_ident` reads keys at the column worked out from the item line; a list item written at that column is not a key. The new test_wc_alert_location.py is registered in verify-propose-alert-resolutions' TESTS. T-MF82/83: `_key_column` lives only in `preconditions/_workflow.py`. Both preconditions bind it, and verify-propose-alert-resolutions gains the `_key_column has one home` check with its unit test. T-MF84/85: `split_prs` returns open drafts as (key, fingerprint), and `select` builds that set once. Gates run by name: verify-propose-alert-resolutions, verify-dismiss-decided-alerts, verify-script-unit-tests, verify-single-home-idioms, verify-comment-canonical-pointers, verify-gate-wiring (9/9 pass).

## Maintainer Feedback (PR #1629, review round 9, 2026-12-15)

Owner decision (2026-12-15) on PR #1629, lifecycle review round 9 at head e743344. Keep the fail-closed design: no unproven case may pass. Every fix needs a test that fails without it. Run the gates for the changed files by name (`python .github/scripts/run-local-gates.py <name>`).

- [X] T-MF87 `.github/scripts/alert_proposals_publish.py`: put the proposal fingerprint (or a short, deterministic hash of it) in the branch name, as `alert-proposal/<class_key>-<fp>`, so a re-diagnosed class with a changed fingerprint gets a new branch.
- [X] T-MF88 `.github/scripts/alert_proposals_publish.py`: never force-push a branch that has an open PR. Check for an open PR on the head branch before pushing, and refuse or skip when one exists.
- [X] T-MF89 Add tests that fail without T-MF87 and T-MF88 (both must fail on e743344): (i) a changed fingerprint for the same `class_key` gives a different branch name; (ii) when an open PR exists, the publish path makes no force-push and `gh pr create` does not fail every day. Run the gates for the changed files by name.

## Maintainer Feedback (PR #1629, step_before_agent removal shapes, 2026-12-15)

Owner decision (2026-12-15) on PR #1629, at head e743344. Keep the fail-closed design: no unproven case may pass. Every fix needs a test that fails without it. Run the gates for the changed files by name (`python .github/scripts/run-local-gates.py <name>`).

- [X] T-MF90 `.github/scripts/preconditions/step_before_agent.py` `removes()`: stop splitting on `&`, `|` and `;` alone. An `rm` counts as an unconditional removal only when it is its own command: not joined by `&&` or `||`, not inside an `if`, and in a step with no `continue-on-error` and no step-level `if:`. Every other shape returns "unproven", never a pass.
- [X] T-MF91 Add tests that fail without T-MF90: `cond && rm -rf $GITHUB_WORKSPACE`, `cond || rm -rf ...`, an `rm` inside `if ...; then ... fi`, an `rm` step with `continue-on-error: true`, and an `rm` step with a step `if:` each return unproven. A bare unconditional `rm -rf $GITHUB_WORKSPACE` step still counts. The conditional cases must fail on e743344. Run the gates for the changed files by name.

## Maintainer Feedback (PR #1629, dead failed branch in dismiss_decided_alerts, 2026-12-15)

Owner decision (2026-12-15) on PR #1629. Keep the fail-closed design: no unproven case may pass. Every fix needs a test that fails without it. Run the gates for the changed files by name (`python .github/scripts/run-local-gates.py <name>`).

- [X] T-MF92 `.github/scripts/dismiss_decided_alerts.py`: remove the dead `result["failed"] = True` under `if outcome != "pass" and not opened:` (after the row is built). That line is reached only when `unreadable` is non-empty, and the `if unreadable:` check above has already set `failed`. Or restructure so every branch that sets `failed` can be reached. Either way, `failed` must still be set for every non-pass outcome (fail-closed).
- [X] T-MF93 Add tests in the existing dismiss-decided-alerts unit tests that cover each remaining branch that sets `failed`, and assert that `failed` is true in each: (i) a non-pass outcome with no opened alert and no unreadable alert; (ii) a non-pass outcome with no opened alert and an unreadable alert; (iii) an unreadable alert alongside a pass outcome. Add a branch-coverage assertion or test so a branch that sets `failed` and can never be reached is caught. Run the gates for the changed files by name.

## Maintainer Feedback (PR #1629, proposal path single source, 2026-12-15)

Owner request (2026-12-15) on PR #1629. Every fix needs a test that fails without it. Run the gates for the changed files by name (`python .github/scripts/run-local-gates.py <name>`).

- [X] T-MF94 `.github/workflows/propose-alert-resolutions.yml` agent job: compute the proposal path (`${{ runner.temp }}/proposals/<KEY>.json`) once, as a step output or env value, and use that single value both in the agent's `Write(...)` allowance and in the prompt text.
- [X] T-MF95 Add an assertion to the nearest existing gate (for example `verify-propose-alert-resolutions.py`) that the `Write(...)` allowance path and the prompt path come from the same value and agree. Update the Gate 27 contract row in `specs/010-reusable-pipeline/contracts/stage-interfaces.md` so it stays in step with the new allowance shape.
- [X] T-MF96 Add tests that fail without T-MF94 and T-MF95: a gate fixture whose allowance and prompt paths differ fails the gate, and the real workflow passes. Run the touched gates by name, including Gate 27, and apply the `review-step-gating` skill if any `if:` changes.

## Maintainer Feedback (PR #1629, run_dap private-root fallback, 2026-12-15)

Owner request (2026-12-15) on PR #1629, at head e743344. Keep the fail-closed design: no unproven case may pass. Every fix needs a test that fails without it. Run the gates for the changed files by name (`python .github/scripts/run-local-gates.py <name>`).

- [X] T-MF97 `.github/scripts/alert_proposals_precondition.py` `run_dap`: stop reading the root with `getattr(tree, "root", None)` and then falling back to the live checkout. When the private copy's root is None, empty or missing, return "unproven" (or fail) without running the precondition. Never fall back to the live checkout.
- [X] T-MF98 Add tests in `.github/scripts/test_alert_proposals_precondition.py` (or the existing precondition unit tests) that fail without T-MF97: a tree whose root is None, and a tree with no `root` attribute, each return unproven or fail, and the precondition is never run against the working directory. The tests must fail on e743344. Run the gates for the changed files by name.

  - Cycle 20 (T-MF87 to T-MF98): T-MF87: `branch_name(key, fp)` gives `alert-proposal/<class_key>-<fingerprint>`. T-MF88: `Api._open` lists open PRs on the head branch first; one open PR means no checkout, push or `gh pr create` and an ok result (the class is not failed daily); a listing that errors or does not parse is a failure, never a push. T-MF90: `removes()` returns `REMOVES`, `UNPROVEN` or None. It reads only the step's own `run:` value, joins continuation lines (`\`, trailing `&&`/`||`/`|`), and counts an `rm` as REMOVES only alone on its line, outside any `if`/loop/`case`/`{ }` group, after no heredoc or `set +e`, in a step with no `if:`, no `continue-on-error:` and a bash/sh shell. `verdict()` treats UNPROVEN as doubt, so these shapes give exit 3, never 0. `cd /tmp && rm ...` is now unproven; the old test that counted it moved to two lines. T-MF92: one `if unreadable or outcome != "pass"` sets `failed`; the redundant sets in the per-alert branches are gone. T-MF93's trace test checks that every `result["failed"] = True` in `process` runs in some scenario. T-MF94: the agent job's first step, `proposal`, outputs the path; the Write allowance, the prompt and the upload read `steps.proposal.outputs.path`. T-MF95: `proposal_path_ok` (check `agent-proposal-path`) and the fixture `agent-proposal-path-split.yml`; the Gate 27 row is updated. T-MF97: `private_root(tree)` and `run_dap` return unproven with no private copy, and nothing runs; only a caller that injects both a register path and `evaluate` runs without one. Gates run by name: verify-propose-alert-resolutions, verify-dismiss-decided-alerts, verify-stage-tool-lists (Gate 27) and 26 more workflow and single-home gates (29/29 pass). No `if:` changed.

## Maintainer Feedback (PR #1629, review round 10, 2026-12-16)

Owner decision (2026-12-16) on PR #1629, lifecycle review round 10 at head e2dfc4e: one more implement cycle for all 5 findings. Keep the fail-closed design: nothing here may let an unproven case pass. Every fix needs a test that fails without it on e2dfc4e. Run the gates for the changed files by name (`python .github/scripts/run-local-gates.py <name>`).

- [X] T-MF99 `.github/scripts/alert_proposals_select.py` / `split_prs` (and its callers): stop dropping merged PRs from both the open and the closed sets. A merged draft with the same class key and fingerprint is settled, the same way a closed draft is, so the class is not selected again under that fingerprint.
- [X] T-MF100 `.github/scripts/alert_proposals_publish.py`: never push (force or otherwise) to a branch whose PR has merged. Check for a merged PR on the head branch before any checkout or push. When one exists, skip with no push and no `gh pr create`. A listing that errors or does not parse is a failure, never a push.
- [X] T-MF101 Add tests that fail without T-MF99 and T-MF100: (i) a merged draft with the same key and fingerprint keeps the class from being selected; (ii) a merged draft with a stale fingerprint does not block the changed class; (iii) publish makes no push and opens no new draft when the branch's PR has merged.
- [X] T-MF102 `.github/scripts/alert_proposals_publish.py`: when `_open` finds an open PR already holding the branch, report it under its own outcome (for example `already-open`) instead of `(True, 'open PR exists')` leading to a `proposed-*` label. `process` leaves that case out of the proposed count and the proposed ratio in the summary.
- [X] T-MF103 Add tests that fail without T-MF102: an open PR on the head branch gives the `already-open` outcome, is not labelled `proposed-*`, and is not counted in the proposed count or ratio.
- [X] T-MF104 `.github/scripts/alert_proposals_precondition.py` `main`: also catch `OSError` from `snapshot` (an unreadable or vanished tracked file), next to `ConfineError` and `TreeError`, and write the usual FAILED summary.
- [X] T-MF105 Add a test that fails without T-MF104: a `snapshot` that raises `OSError` gives the FAILED summary and a failing exit, not a traceback.
- [X] T-MF106 `.github/scripts/dismiss_decided_alerts.py`: an unproven outcome (`UNPROVEN_EXIT`, 3) is reported in the summary as held for the owner and no longer sets `failed`, so the scheduled run is not red every day. A real precondition failure and an unreadable alert must still set `failed`. Nothing unproven is dismissed. Keep T-MF93's reachability/trace test in step with the new branches.
- [X] T-MF107 Add tests that fail without T-MF106: (i) an unproven outcome appears as held for the owner in the summary, `failed` stays false, and nothing is dismissed; (ii) a precondition `fail` outcome still sets `failed`; (iii) an unreadable alert still sets `failed`.
- [X] T-MF108 `.github/scripts/preconditions/step_before_agent.py`: count a local `uses: ./` composite as an agent step only when its `action.yml` runs an agent (claude-code-action or similar). Resolve the composite the same way `no_actions_cache` does (a shared helper, one home, no pasted copy). A composite whose `action.yml` cannot be read or parsed stays an agent (fail closed).
- [X] T-MF109 Add tests that fail without T-MF108: (i) a correct remove-and-redo after a helper composite that runs no agent (for example watch-guard or metrics-summary) is proven; (ii) a local composite that wraps claude-code-action still counts as an agent; (iii) a local composite whose `action.yml` is missing or unreadable still counts as an agent, so the result is unproven or fail, never a pass. Run the gates for the changed files by name, including verify-propose-alert-resolutions, verify-dismiss-decided-alerts, verify-script-unit-tests and verify-single-home-idioms.

  - Cycle 21 (T-MF99 to T-MF109): T-MF99: `split_prs` puts a merged draft (REST `closed` + `merged_at`, or `MERGED`) in the settled list, so `select` settles its class under that fingerprint only; a stale fingerprint is ignored. T-MF100: `Api._open` lists the head branch's PRs in every state (`--state all --json state`); a MERGED one means no checkout, push or `gh pr create` and the outcome `already-merged`; an errored, unparseable or stateless listing is a failure, never a push. T-MF102: an OPEN one gives `already-open`; both are `publish.SKIPPED`, change no record, and `alert_proposals_record.counts` puts them in `already_held` ("already held by a PR (not proposed)"), outside the proposed count and the ratio. T-MF104: `main` catches `OSError` from the snapshot and writes the FAILED summary (exit 1, no verdicts file). T-MF106: `process` adds an unproven entry to `result["held"]`, labels its precondition "; held for the owner", and `render` lists it; only an unreadable alert or a fail/unevaluable outcome sets `failed`. The spec 138 contract (register-and-script.md) is updated to match; T-MF93's scenarios now count unproven only beside an unreadable alert. T-MF108: `_value`, `_uses_value`, `_local_dir`, `_composite_runs` and the new `composite(root, value)` live in `preconditions/_workflow.py`; `no_actions_cache` uses them, and `step_before_agent.is_agent(step, root)` counts a local composite as an agent unless its action.yml (and every nested local composite) resolves and uses no agent action; with no root, or an unresolvable composite, it stays an agent. `verify-propose-alert-resolutions` gains "the composite resolver has one home" plus its negative self-check. Gates run by name: verify-propose-alert-resolutions, verify-dismiss-decided-alerts, verify-script-unit-tests, verify-single-home-idioms (5/5 pass).

## Maintainer Feedback (PR #1629, review round 11, 2026-12-16)

Owner decision (2026-12-16) on PR #1629, covering lifecycle review round 11 (head 3776a10). Each fix needs a regression test that fails without it. Keep the fail-closed design: no change here may let an unproven case pass. Run the gates for the changed files by name (`python .github/scripts/run-local-gates.py <name>`).

- [X] T-MF110 `.github/scripts/alert_proposal.py`: parse the file names in `diff --git` and `---`/`+++` headers the way git writes them, not with `\S+`. Decode quoted names, including their escapes. For an unquoted `---`/`+++` name, take the rest of the line up to a trailing tab or the end of the line. Test: a patch to a path that contains a space (e.g. `my file.yml`) inside the class location is accepted. A quoted, escaped path is parsed correctly. A path outside the location is still refused.
- [X] T-MF111 `.github/scripts/preconditions/expression_is_generated.py`: scan only the step's `run:` script for `${{ }}`, as the docstring says, not the whole step text (`name`, `if`, `with`, `env`). Any `${{ }}` in `env` that feeds the script must still be resolved or treated as unproven. Test: a safe step with an expression only in `name`/`if`/`with` passes the proof. An `env` expression used by the script that cannot be proven generated still fails the proof.
- [X] T-MF112 `.github/scripts/alert_proposals_record.py`: when select chose classes and `outcomes.json` is missing, count one failure for each selected class, so that the two-strike settle (FR-012b) can fire. Do not treat a missing file as "publish did not run". Test: two consecutive runs with selected classes and no `outcomes.json` settle the class. A run in which select chose no classes records no failure.
- [X] T-MF113 `.github/workflows/propose-alert-resolutions.yml`: the precondition step sets `VERDICTS_DIR` and `CHECKOUT_COMMIT`, and no script reads them. Either remove both variables, or bind the verdicts file to the checkout commit (a digest or commit recorded in the file) and make publish's `load_verdicts` refuse a mismatch. Test: whichever option is built is covered (for binding, a verdicts file from another commit is refused). Tick the matching Maintenance backlog line when this merges.
- [X] T-MF114 `.github/scripts/alert_proposals_publish.py` `load_verdicts`: validate each record separately. Drop only the malformed records, report them in the summary, and keep the valid verdicts, rather than returning `{}` for the whole file. Test: a file with one malformed record and one valid record keeps the valid verdict and reports the dropped one. A class whose record was dropped still fails closed.
- [X] T-MF115 Run the gates for each file changed by T-MF110 to T-MF114 by name (`python .github/scripts/run-local-gates.py <name>`), then let the full suite decide convergence. Apply the `review-step-gating` skill if any `if:` or failing step in the workflow changes.

  - Cycle 22 (T-MF110 to T-MF115): T-MF110: `_DIFF_PATH` takes a C-quoted name, else the rest of the line up to a tab; `_git_names` splits a `diff --git` line as git does (a quoted name ends at its quote; two unquoted names split where both halves name the same path), and an ambiguous header yields every reading, so it fails closed. T-MF111: `expression_is_generated` scans only the step's `run:` value plus its own `env:` map (both must be generated); the `run:` reader moved to `preconditions/_workflow.py` `key_lines`, which `step_before_agent._run_script` now calls. T-MF112: `alert_proposals_record.missing_outcomes` counts one failure per selected class when `outcomes.json` is absent; nothing selected counts nothing. T-MF113: option "remove" built: `VERDICTS_DIR` and `CHECKOUT_COMMIT` are gone from the precondition step; a test asserts the step sets only `HANDOFF_DIR` and `PROPOSALS_DIR`, both read by the script. The Maintenance backlog line is ticked when this merges (not by this run). T-MF114: `load_verdicts(path, dropped)` validates each record (object, string `class_key`, known `verdict`), drops a malformed one and every record of a repeated class, keeps the rest, and `main` names the dropped records in the summary. No `if:` changed, so review-step-gating had nothing to review. Gates run by name: verify-propose-alert-resolutions, verify-dismiss-decided-alerts, verify-script-unit-tests, verify-single-home-idioms, verify-actionlint, verify-comment-canonical-pointers, verify-workflow-size, verify-stage-tool-lists, verify-zizmor, verify-gate-wiring, verify-job-outputs-prose-free, verify-stage-shell-lint (21/21 pass).

## Maintainer Feedback (PR #1629, review round 12, 2026-12-17)

Owner decision (2026-12-17) on PR #1629, covering lifecycle review round 12 (head 2de5f05): one more Opus implement cycle. Keep the fail-closed design: no fix may let an unproven case pass. Each item lands with a test that fails without its fix. Run the gates for the changed files by name (`python .github/scripts/run-local-gates.py <name>`).

- [X] T-MF116 Boundary (no alert numbers in public output): `.github/scripts/alert_proposal.py` `_walk` and `.github/scripts/alert_proposals_precondition.py` `_adds_entry` must split patches on `\n` only, not with `str.splitlines()`. git does not split on `\x0b`, `\x0c`, `\x1c`-`\x1e`, `\x85`, ` ` or ` `, so a line like `+alerts<sep>/123` must stay one line and hunk line counts must not drift. Test: a patch line holding each of those separators is caught by the alert-number check and counted as one line, in both modules.
- [X] T-MF117 Boundary: run the alert-number scan over the text with those separators replaced by spaces, so a number split across a separator is still caught. Test: an alert number split by ` ` (and by `\x85`) is caught.
- [X] T-MF118 `.github/scripts/alert_proposals_record.py`: a missing `outcomes.json` must not count a failure for every selected class (revises T-MF112). Count a failure for a class only when the publish job ran (its result is `success` or `failure`) and wrote no outcome for that class. A `skipped` or `cancelled` publish counts nothing. Tests: skipped publish → 0 failures; cancelled publish → 0 failures; publish failed with a missing outcomes file → 1 failure per selected class; publish succeeded with an outcome missing for one class → a failure for that class only.
- [X] T-MF119 `.github/scripts/alert_proposals_publish.py` `load_verdicts`: when the verdicts file exists but cannot be read or is not valid JSON, add a `dropped` note naming the parse failure and fail the class as retryable, not as `{}` with no note. Tests: invalid JSON and an unreadable file each give a dropped note and a retryable failure; a missing file (precondition job skipped) keeps today's behaviour.
- [X] T-MF120 `.github/scripts/alert_class.py` `read_record`: `failures` must satisfy `type(x) is int and x >= 0`, and `settled_at` and `reason` must be `str`. Drop any entry that fails and report it. Tests: a bool, a negative, a float and a string `failures` are each dropped and reported; a non-str `settled_at` or `reason` is dropped and reported; a valid entry is kept.
- [X] T-MF121 `.github/scripts/alert_class.py` `apply_outcome`: when the class is already settled (for any reason: owner, closed, workflow-held, failures), a `failure` outcome returns the record unchanged, keeping the original reason and `settled_at`. Test: each settled reason keeps its reason and `settled_at` after a failure outcome.
- [X] T-MF122 Run the gates for each file changed by T-MF116 to T-MF121 by name (`python .github/scripts/run-local-gates.py <name>`), including verify-propose-alert-resolutions and verify-script-unit-tests, then let the full suite decide convergence. Apply the `review-step-gating` skill if any `if:` or failing step in the workflow changes.

  - Cycle 23 (T-MF116 to T-MF122): T-MF116: `alert_proposal.patch_lines` splits a patch on `\n` only (dropping a CRLF's `\r` and the empty tail); `_walk` and the precondition's `_adds_entry` both use it, so a line holding any of `LINE_SEPARATORS` stays one line. T-MF117: `has_alert_number` also scans the text with those separators (and `\r`) read as spaces. T-MF118: the record step gets `PUBLISH_RESULT: ${{ needs.publish.result }}`; `missing_outcomes(selected, outcomes, publish_result)` counts a failure only for a selected class with no outcome, and only when publish was `success` or `failure`; skipped, cancelled or unknown counts nothing. T-MF119: `load_verdicts` notes an unreadable file ("cannot be read (<error type>)") or invalid JSON ("not valid JSON") in `dropped`; register-entry classes then fail as a retryable `failure`; a missing file adds no note. T-MF120: `read_record(data, dropped)` drops an entry whose `failures` is not `type(x) is int and x >= 0` or whose `settled_at`/`reason` is not `str`, and select and record name the dropped entries in their summaries. T-MF121: `apply_outcome` returns a settled class's record unchanged on `failure`. Only an `env:` line and a comment changed in the workflow (no `if:`), so review-step-gating had nothing to review. Gates run by name: verify-script-unit-tests, verify-propose-alert-resolutions, verify-dismiss-decided-alerts, verify-single-home-idioms, verify-actionlint, verify-comment-canonical-pointers, verify-workflow-size, verify-stage-tool-lists, verify-zizmor, verify-gate-wiring, verify-job-outputs-prose-free, verify-stage-shell-lint (21/21 pass).

## Maintainer Feedback (PR #1629, review round 13, 2026-12-18)

Owner decision (2026-12-18) on PR #1629, covering lifecycle review round 13 (head 8b08237): run proposed precondition scripts in a separate sandbox job ("Let's do the sandbox approach"). Do **not** add a reviewer-agent layer; the owner will revisit that later. One more Opus implement cycle covers the sandbox and the other 5 findings. Keep the fail-closed design: no fix may let an unproven class pass. Each item lands with a test that fails without its fix on 8b08237. Run the gates for the changed files by name (`python .github/scripts/run-local-gates.py <name>`).

- [X] T-MF123 Security, the sandbox. `.github/workflows/propose-alert-resolutions.yml`: move execution of a proposed `preconditions/*.py` out of the job that writes verdicts. Add a separate job with one matrix leg per register proposal, on a fresh runner. It has `permissions: {}`, no secrets, no `GITHUB_TOKEN` use and no cache. It checks out the base commit, applies only the proposed precondition script and its fixtures, and runs the script in exactly one step (with an `id:`).
- [X] T-MF124 The script must not be able to write its own verdict. Take the verdict only from a job `outputs:` expression on `steps.<id>.outcome` (or `conclusion`) of the untrusted step. Never take it from a file, a `$GITHUB_OUTPUT` line or an artifact written in that job after the untrusted step starts. No step after the untrusted one may upload anything or write outputs.
- [X] T-MF125 Fail closed: only `success` is a pass. Failure, cancelled, skipped, a timeout or a missing output all count as not proven.
- [X] T-MF126 The publish job reads each verdict only from `needs.<sandbox-job>.outputs`, bound to the matrix key and the entry id. It ignores any verdicts file. Remove `precondition-verdicts.json` as a source of truth, along with the code that writes and reads it (`alert_proposals_precondition.py` verdict writing, `load_verdicts` as a source), and drop any leftover `VERDICTS_DIR`/`CHECKOUT_COMMIT` env. Tick the matching Maintenance backlog line on #889 when this merges.
- [X] T-MF127 Update the Gate 27 contract row and `docs/alerts-runbook.md` to describe the new sandbox job and where its verdict comes from.
- [X] T-MF128 Tests for T-MF123 to T-MF127 (gate/unit tests over the workflow and publish): (i) the sandbox job has `permissions: {}`, no secrets, no token use and no cache, and runs the untrusted script in exactly one step; (ii) its job output derives only from `steps.<id>.outcome`/`conclusion`, and no step after the untrusted one uploads or writes outputs; (iii) publish takes the verdict only from `needs.<job>.outputs`, keyed by matrix key and entry id; a forged verdicts file is ignored; (iv) failure, cancelled, skipped, timeout or a missing output each leave the class not proven. Apply the `review-step-gating` skill to the new `if:`/outputs gating.
- [X] T-MF129 `.github/scripts/alert_proposals_select.py`: `load_record` and `read_record` must stop returning an empty record (with no `dropped` note) on `OSError`, `ValueError` or a wrong top-level shape. Fail closed the same way `load_verdicts` does (T-MF119): report the failure in the summary and select nothing that run. Test: an unreadable file, invalid JSON and a non-object top level each give a reported note and an empty selection, so a settled class is not selected again.
- [X] T-MF130 `.github/workflows/propose-alert-resolutions.yml`: publish must stop requiring `needs.precondition.result == 'success'` for every class. Gate it so that classes which depend on no precondition still publish when the precondition/sandbox job faults, and dependent classes count a retryable failure. An unproven class must never pass. Tests: a sandbox-job fault still publishes a class with no precondition dependency; a dependent class counts a retryable failure and is not published. Apply the `review-step-gating` skill.
- [X] T-MF131 `.github/scripts/alert_class.py` `apply_outcome`: return the record unchanged for any outcome (including `settle:<reason>`) on a class that is already settled, keeping the original reason and `settled_at` (extends T-MF121). Test: a `settle:<reason>` outcome on each settled reason leaves both the reason and `settled_at` unchanged.
- [X] T-MF132 Security: `.github/scripts/alert_proposal.py` forbidden-path check. Normalise the path first, compare case-insensitively, and match the bare directory as well as anything under it. Tests: `claude.md`, `CLAUDE.MD`, `.Claude/x`, a bare `.claude`, a bare `.specify/memory`, and a non-normalised variant (e.g. `./.claude/x`, `a/../.claude/x`) are all refused; an allowed path is still accepted.
- [X] T-MF133 `.github/scripts/wc_decided_alert_register.py` `read_verdicts`: fix the docstring to say it is keyed by entry id, not `{rule_id: ...}`. If T-MF126 leaves the function unused, remove it along with its tests instead.
- [X] T-MF134 Each fix above carries a regression test that fails without it on head 8b08237.
- [X] T-MF135 Run the gates for each file changed by T-MF123 to T-MF134 by name (`python .github/scripts/run-local-gates.py <name>`), including verify-propose-alert-resolutions, verify-script-unit-tests, verify-actionlint, verify-zizmor and verify-job-outputs-prose-free. Then let the full suite decide convergence. Apply the `review-step-gating` skill to the workflow's changed `if:`/outputs, and the `container-shell-safety` skill if the new job uses a `container:` block.

  - Cycle 24 (T-MF123 to T-MF135): T-MF123: `precondition` now only plans (`alert_proposals_precondition.py plan`: shape check, adds-entry, register scope and entry validity in a private copy; nothing a proposal wrote runs) and outputs `matrix` (`[{slot, key, entry}]`) and `base` (the checkout commit). The new `sandbox` job is a matrix leg per planned proposal: `permissions: {}`, no secret, token, cache or `actions/checkout` (a plain `git fetch` of the public base, so no post step runs after the untrusted one); `prepare` copies only `preconditions/` and `fixtures/alert-location/` from the patched copy into the checkout and writes the argv; `run` (id `run`, the last step) runs it with a scrubbed env and no_new_privs and exits 0 only on a pass. T-MF124/125: outputs `v0`..`v9` are `<key>:<entry>:<steps.run.outcome>`, each guarded by its own slot; `alert_proposals_publish.sandbox_passes` passes a class only on exactly `<key>:<entry>:success` in its own slot, bound to the plan; failure, cancelled, skipped, empty or missing is a retryable `failure` (so an unproven exit 3 is no longer `needs-owner`, and a precondition fail no longer settles at once). T-MF126: `load_verdicts`, the verdicts file, its upload/download and the Reaper/run_dap/deadline machinery are gone; publish reads `SANDBOX_PLAN`/`SANDBOX_OUTPUTS` only. The Maintenance backlog line on #889 is ticked when this merges (not by this run). T-MF127: Gate 27 row (specs/010 stage-interfaces.md), contracts/agent-layer.md, docs/alerts-runbook.md ("How a proposed register entry is judged") and docs/reference.md updated. T-MF128: gate checks `sandbox-no-credential`, `sandbox-verdict-from-outcome`, `sandbox-timeout`, `publish-verdict-source`, `publish-gating`, `precondition-writes-no-verdict`, with fixtures sandbox-token.yml, sandbox-verdict-file.yml, publish-verdicts-file.yml and unit tests (SandboxGate, Sandbox, SandboxVerdicts). T-MF129: `select.load_record` returns `(record, ok)`; an unreadable, non-JSON or wrong-top-level record (`alert_class.RECORD_UNREADABLE`) writes an empty selection, reports it and exits 1, so no empty record replaces it. T-MF130: publish `if:` is `!cancelled() && needs.select.result == 'success'`. T-MF131: `apply_outcome` returns a settled class unchanged for any outcome. T-MF132: `_forbidden` normalises, lowercases, matches bare directories and any `CLAUDE.md`. T-MF133: `read_verdicts` is still used by dismiss_decided_alerts.py, so only its docstring was fixed. review-step-gating: Gate 24 clean; no `continue-on-error` in the new jobs, a failed prepare skips `run` (not proven), `run` is last so nothing is stranded. No `container:` block, so container-shell-safety does not apply. Gates run by name: verify-propose-alert-resolutions, verify-script-unit-tests, verify-actionlint, verify-zizmor, verify-job-outputs-prose-free, verify-stage-tool-lists, verify-dismiss-decided-alerts, verify-single-home-idioms, verify-comment-canonical-pointers, verify-workflow-size, verify-gate-wiring, verify-stage-shell-lint (21/21 pass), verify-gate-24 (0 failures).

## Maintainer Feedback (PR #1629, Gate 15 sandbox job gating, 2026-12-18)

Source: PR #1629 issue comment (2026-12-18). The sandbox build left `lint-shard-1` red on head 3bfe1b8 (Gate 15).

- [X] T-MF136 `.github/workflows/propose-alert-resolutions.yml`, job `sandbox`: prefix its `if:` with `!cancelled() &&` so it becomes `${{ !cancelled() && needs.precondition.outputs.matrix != '[]' && needs.precondition.outputs.matrix != '' }}`. Keep both existing matrix-output guards unchanged, because they do the real gating. Its `needs: precondition` runs under a status-check function, so without this GitHub skips `sandbox` before its `if:` is evaluated and it silently never runs.
- [X] T-MF137 Check every job downstream of `sandbox` for the same defect. Today that is only `publish` (`needs: [select, agent, precondition, sandbox]`). Confirm its `if:` still begins with `!cancelled() &&` and keeps the `needs.select.result == 'success'` guard. Apply the same prefix to any other dependent job found.
- [X] T-MF138 Run Gate 15 by name (`python .github/scripts/run-local-gates.py verify-gate-15`) and confirm it passes. Then do a `review-step-gating` skill pass on the changed `if:` lines: check `!cancelled()` rather than `always()`, and that no teardown or degradation path is stranded.

  - Cycle 25 (T-MF136 to T-MF138): T-MF136: `sandbox`'s `if:` is now `${{ !cancelled() && needs.precondition.outputs.matrix != '[]' && needs.precondition.outputs.matrix != '' }}`; both matrix guards are unchanged. T-MF137: the only jobs downstream of `sandbox` are `publish` (its `if:` still begins `!cancelled() && needs.select.result == 'success'`) and, through it, `record` (`!cancelled() && needs.select.result == 'success'`), so nothing else needed the prefix. T-MF138: review-step-gating: `!cancelled()`, not `always()`, so a cancelled run still skips the sandbox; a faulted precondition leaves `matrix` empty, so the sandbox is skipped and publish counts each dependent class as not proven; the sandbox has no teardown step to strand. Gates run by name: verify-gate-15, inline-gate-15 (red at cycle start, now passing), verify-propose-alert-resolutions, verify-actionlint, verify-gate-24, verify-zizmor, verify-job-outputs-prose-free (11/11 pass).

## Maintainer Feedback (PR #1629, lifecycle review round 14 on head 3eb9d91, 2026-12-18)

Source: PR #1629 issue comment (2026-12-18), a session pick under standing preapproval 2. Fix each finding with a test that fails without the fix. Lifecycle review round 15 follows.

- [X] T-MF139 `.github/scripts/alert_proposals_record.py` `missing_outcomes`: count a failure for the selected classes only when `outcomes.json` is absent AND publish reached its "Open draft pull requests" step. Mark that with a step output or marker set at that step in `.github/workflows/propose-alert-resolutions.yml` and pass it to the record job. A publish failure before that step (token mint, checkout, runner loss, agent 429) counts nothing against any class. Tests: (a) no outcomes.json, marker absent → no failure counted; (b) no outcomes.json, marker present → one failure per selected class.

## Maintainer Feedback (PR #1629, malformed-entry scope in dismiss_decided_alerts, 2026-12-18)

Source: PR #1629 maintainer request (2026-12-18). Keep the fail-closed design: nothing here may let an unproven case pass. Fix with a test that fails without the fix. Run the gates for the changed files by name (`python .github/scripts/run-local-gates.py <name>`).

- [X] T-MF140 `.github/scripts/dismiss_decided_alerts.py`: for a rule that has a malformed entry, report `left-open:malformed-entry` only for the open alerts that no valid located entry claims. Still dismiss the alerts a valid entry claims, unless spec 138's register-invalid rule forbids it; in that case follow the spec and say so in the summary. Count the unclaimed alerts of a malformed rule in `location_unmatched` instead of skipping the whole rule. Tests: a rule with one valid located entry and one malformed entry → the claimed alert is not reported as `malformed-entry`; the unclaimed alerts appear in `location_unmatched`.

## Maintainer Feedback (PR #1629, job-level keys after steps in wc_alert_location, 2026-12-18)

Source: PR #1629 maintainer request (2026-12-18). Fix with a test that fails without the fix. Run the gates for the changed files by name (`python .github/scripts/run-local-gates.py <name>`).

- [X] T-MF141 `.github/scripts/wc_alert_location.py` `resolve`: keep the `steps_end` that `_step_starts` returns, and return `{job, step: None}` when the alert line is at or past `steps_end`. Tests: an alert on a job-level `outputs:` or `env:` key written after `steps:` resolves to `{job, step: None}` and does not match a step-scoped register entry; an alert inside the last step still resolves to that step.

## Maintainer Feedback (PR #1629, publish checks out the sandbox-verified base SHA, 2026-12-18)

Source: PR #1629 maintainer request (2026-12-18). Keep the sandbox boundary fail-closed: nothing here may add a permission, secret or token. Fix with a test that fails without the fix. Run the gates for the changed files by name (`python .github/scripts/run-local-gates.py <name>`).

- [X] T-MF142 Sandbox boundary, `.github/workflows/propose-alert-resolutions.yml`: pass the base SHA the sandbox checked (the precondition job's `base` output, per contracts/agent-layer.md) through job outputs to publish. Publish checks out exactly that SHA and fails closed as a retryable failure (FR-012b), never a draft, when the SHA differs from the one the verdict was bound to or `git apply --check` fails. Add no permission, secret or token to any job. Update the Gate 27 contract row and `docs/alerts-runbook.md` if they describe the publish checkout. Tests: a base mismatch → no draft, counted as retryable; a failing `git apply --check` → no draft, counted as retryable.

## Maintainer Feedback (PR #1629, propose-alert-resolutions job count comment in lint-workflows, 2026-12-18)

Source: PR #1629 maintainer request (2026-12-18). Workflow comments are load-bearing: treat this comment edit as a code edit. Run the gates for the changed files by name (`python .github/scripts/run-local-gates.py <name>`).

- [X] T-MF143 `.github/workflows/lint-workflows.yml`: correct the comment that says six jobs to seven, naming read, select, agent, precondition, sandbox, publish and record. Find any gate that byte-compares or mutates that comment (and any canonical-pointer copy, Gate 47) and update it in the same commit. Run that gate by name.

## Maintainer Feedback (PR #1629, propose-alert-resolutions header permissions comment, 2026-12-18)

Source: PR #1629 maintainer request (2026-12-18). Workflow comments are load-bearing: treat this comment edit as a code edit. Add no permission, secret or token to any job; only the comment changes. Run the gates for the changed files by name (`python .github/scripts/run-local-gates.py <name>`).

- [X] T-MF144 `.github/workflows/propose-alert-resolutions.yml` header comment: make the permissions text match the jobs, including `contents: read` on the `read` and `select` jobs. Check whether any gate byte-compares that header and keep it in step. If an existing gate already compares header text with job permissions, add a test case that fails on the old text.

  - Cycle 26 (T-MF139 to T-MF144): T-MF139: publish's "Open draft pull requests" step has `id: open` and the job output `reached` is `steps.open.outcome == 'success' || == 'failure'`; record gets `PUBLISH_REACHED`, and `alert_proposals_record.absent_outcomes` counts a failure per selected class for a missing outcomes.json only when it is `true`. T-MF140: `dismiss_decided_alerts.process` builds a malformed rule's row after the entries loop with only the open alerts no valid entry claimed; a claimed alert of such a rule is reported `left-open:rule-has-malformed-entry` on the valid entry's row, never dismissed, and the summary says "not dismissed: this rule has a malformed entry (spec 138 FR-013)" (FR-013 forbids any dismissal for the rule); unclaimed alerts of a rule with a valid entry now count in `location_unmatched`. T-MF141: `wc_alert_location.resolve` keeps `steps_end` and returns `{job, step: None}` at or past it. T-MF142: publish checks out `needs.precondition.outputs.base || default_branch` and passes `SANDBOX_BASE`; `alert_proposals_publish.base_matches` requires a 40-hex base equal to `git rev-parse HEAD`, else a register entry is a retryable `failure`; a register entry whose patch fails `git apply --check` is now `failure` too (a remediation stays `settle:shape`). No permission, secret or token added. Contract agent-layer.md (also its stale read/select/agent permissions), the Gate 27 row, docs/alerts-runbook.md and docs/reference.md updated. T-MF143: lint-workflows.yml comment says "seven jobs (read, select, agent, precondition, sandbox, publish, record)"; no gate compared it, so verify-propose-alert-resolutions now checks it (`lint_comment_ok`). T-MF144: header names `contents: read` on read and select; no gate compared the header, so the gate now checks each job's header line against its permissions (`header_permission_gaps`), with a test that fails on the old text. New gate checks `publish-base`, `publish-reached`, `record-reached`. review-step-gating: no `if:` changed; `reached` is false when publish fails before the draft step, and a missing base fails register entries closed. No `container:` block. Gates run by name: verify-propose-alert-resolutions, verify-dismiss-decided-alerts, verify-script-unit-tests, verify-actionlint, verify-zizmor, verify-job-outputs-prose-free, verify-gate-15, verify-gate-24, verify-comment-canonical-pointers, verify-stage-tool-lists, verify-workflow-size, verify-gate-wiring, verify-single-home-idioms, verify-stage-shell-lint, verify-tooling-statement, verify-maintainer-only-comments (27/27 pass).

## Maintainer Feedback (PR #1629, publish keeps a trusted default-branch checkout for local actions, 2026-12-18)

Source: maintainer comment on PR #1629 (2026-12-18, round-14 cycle, preapproval 2). Lint was red on head 020d457 because of `lint-shard-8`, Gate 178. Keep the sandbox boundary fail-closed: nothing here may add a permission, secret or token. Run the gates for the changed files by name (`python .github/scripts/run-local-gates.py <name>`).

- [X] T-MF145 In `.github/workflows/propose-alert-resolutions.yml`, job `publish`: keep a trusted checkout of the default branch at `.` (`persist-credentials: false`) so every local `uses: ./...` step resolves from it, including "Refuse a run off the default branch" (`./.github/actions/wing-commander-watch-guard`). Change "Checkout the sandbox base commit" so it checks out `needs.precondition.outputs.base || github.event.repository.default_branch` into its own path (e.g. `path: base`) instead of `.`. The fallback-to-default-branch / fail-closed behaviour from T-MF142 stays as it is.
- [X] T-MF145a Point the "Open draft pull requests" step at the base tree for the work done on the sandbox base: apply each patch, run the HEAD == SANDBOX_BASE check, commit and push all in `base`, through `working-directory: base` or an env var such as `BASE_DIR` that `.github/scripts/alert_proposals_publish.py` reads. The script itself keeps running from the trusted `.` tree. Update the script and its tests to match.
- [X] T-MF145b Alternative if T-MF145/T-MF145a prove unworkable: reorder `publish` so every local action (the watch guard) runs before the base checkout and nothing local runs after it. Record which option was chosen in the commit message.
- [X] T-MF145c Run `python .github/scripts/run-local-gates.py` for Gate 178 (`verify-gate-178.py`) and any gate the changed files touch, by name, and do a `review-step-gating` pass over the changed `publish` steps (their `if:` conditions and the `reached` output that reads `steps.open.outcome`).

  - Cycle 27 (T-MF145 to T-MF145c): option T-MF145/T-MF145a chosen, so T-MF145b (the reorder alternative) is not needed. publish now has "Checkout the default branch" at `.` (`persist-credentials: false`) before the watch guard, and "Checkout the sandbox base commit" goes to `path: base` with the same ref and fallback as T-MF142. "Open draft pull requests" gets `BASE_DIR: ${{ github.workspace }}/base`; `alert_proposals_publish.Api(cwd)` runs every git and gh call there, and `main` builds it from `BASE_DIR`. The script runs from `.`. Gate `publish-base` now requires exactly one trusted default-branch checkout at `.` before every local `uses: ./` step, one base checkout into its own relative path, and BASE_DIR naming that path, with tests that fail on the old shape. Contract agent-layer.md publish row and docs/alerts-runbook.md updated. review-step-gating: no `if:` changed; a failure of the new checkout ends publish before the draft step, so `reached` stays false and record counts nothing, as T-MF139 intends. No permission, secret or token added. Gates run by name: verify-untrusted-checkout-local-uses (Gate 178), verify-propose-alert-resolutions, verify-script-unit-tests, verify-actionlint, verify-zizmor, verify-workflow-size, verify-comment-canonical-pointers, verify-gate-wiring, verify-single-home-idioms, verify-job-outputs-prose-free (all pass).

## Maintainer Feedback (PR #1629, lifecycle review round 15 on head 82ea8c8, 2026-12-19)

Source: owner decision (2026-12-19) on PR #1629, fixing the lifecycle review round 15 findings at head 82ea8c8. Each fix carries a test that fails without it. Keep the fail-closed design: only a proven `success` is a pass. Run the gates for the changed files by name (`python .github/scripts/run-local-gates.py <name>`).

- [X] T-MF146 (finding 3, security) In the `sandbox` job of `.github/workflows/propose-alert-resolutions.yml`, run the precondition script with `docker run --rm --network none --user 65534:65534 --read-only --cap-drop ALL --security-opt no-new-privileges --pids-limit 256 --tmpfs /tmp` on a pinned-digest Python image. Mount only the base tree with the proposed script, read-only. Pass no environment variables from the runner. The container must not be able to see the runner's processes, files or tokens.
- [X] T-MF147 (finding 3) Keep the step's exit code as the verdict, read only from the runner-recorded step outcome. Add a test that a container run which fails, or never ran, does not read as `success`.
- [X] T-MF148 (finding 3, security) Each producing job records the sha256 of every artifact a trusted job consumes (`alert-selection`, `proposal-*` and the like) in its `outputs:` at upload time.
- [X] T-MF149 (finding 3, security) Publish and record compare each downloaded artifact with `needs.<job>.outputs`. They refuse a mismatched or missing digest and fail closed (retryable). Test a tampered artifact and a missing digest.
- [X] T-MF150 (finding 3, security) No job that runs untrusted code uploads an artifact. Add a test or gate assertion that enforces this.
- [X] T-MF151 (finding 1) Remove `|| true` from the previous-record fetch step. Tell "no previous run" apart from "fetch failed" (a failed list or download, or an expired artifact). On a failed fetch, select nothing that run and say so in the summary. Test that a failed fetch selects no settled classes.
- [X] T-MF152 (finding 2) Count failures only for classes `alert_proposals_publish.main` actually attempted, not from the open step's outcome. An early exit before any class is attempted (e.g. bad input, no outcomes.json) counts nothing and fails the run visibly. Test that two early-exit runs settle no class.
- [X] T-MF153 (finding 4) Write outcomes.json incrementally, or in a `finally`, so an exception on a later class keeps the outcomes of the earlier ones. Test an exception on class N that keeps classes 1..N-1.
- [X] T-MF154 (finding 5, security) In every job that mints an App token, put the default-branch watch-guard and the kill-switch check ahead of the token mint. Test or gate the step order.
- [X] T-MF155 Update the Gate 27 contract row (contracts/agent-layer.md `sandbox` row) and `docs/alerts-runbook.md` for the container run.
- [X] T-MF156 Run the `container-shell-safety` and `review-step-gating` checks by name on the changed workflow, plus the gates for the changed files.

  - Cycle 28 (T-MF148 to T-MF154 built; T-MF146, T-MF147, T-MF155 and T-MF156 left open): T-MF146 needs a pinned-digest Python image, and no such digest exists in the repository and none can be looked up from this run, so the container run is not built (blocker filed); T-MF147 and T-MF155 depend on it. T-MF148: one home, `alert_artifact_digest.py`; select outputs `selection_sha256`, each agent leg `d<slot>` = `<key>:<sha256|absent>` (the agent matrix now carries `slot`), publish `outcomes_sha256`, each computed in a step just before the upload. T-MF149: precondition plans a leg only for a proposal matching its digest and binds it as the leg's `sha`; the sandbox's `prepare` refuses a proposal not matching `PROPOSAL_SHA256`; publish refuses a selection that does not match (nothing attempted, no outcomes.json, exit 1) and a non-matching proposal (retryable `failure`, job exits 1); record refuses a non-matching selection (no record written) or outcomes (select's record kept, nothing counted, exit 1). T-MF150: gate check `untrusted-no-upload` (any job running the proposed precondition or a container run uploads nothing). T-MF151: `alert_proposals_select.py fetch` reports found, none or failed (failed list, artifact read or download, expired artifact, or 20 runs with none); select fails closed on anything but found/none; the `|| true` is gone (gate check `select-fetch`). T-MF152/T-MF153: publish writes outcomes.json as it goes (`attempted` before each class, `outcomes` after, renamed into place); record counts a failure only for an attempted class with no outcome; no outcomes.json counts nothing and fails record visibly when classes were selected; publish's `reached` output and record's `PUBLISH_RESULT`/`PUBLISH_REACHED` are removed. T-MF154: publish now checks out the default branch, runs the watch guard, then mints the token only when `vars.WING_COMMANDER_ALERT_AGENT_PAUSED != 'true'` (later steps gated the same way); gate check `mint-order`. review-step-gating (on this change): the new `if:`s skip the mint, base checkout, downloads and draft step on a paused run; the `!cancelled()` digest step then records `absent`, and record (nothing selected when paused) counts nothing. No `container:` block yet. Contract agent-layer.md and docs/reference.md updated. Gates run by name: verify-propose-alert-resolutions, verify-script-unit-tests, verify-actionlint, verify-zizmor, verify-gate-15, verify-gate-23, verify-gate-24, verify-job-outputs-prose-free, verify-board-status, verify-untrusted-checkout-local-uses, verify-comment-canonical-pointers, verify-workflow-size, verify-gate-wiring, verify-single-home-idioms, verify-stage-tool-lists, verify-stage-shell-lint, verify-dismiss-decided-alerts, verify-tooling-statement, verify-setup-variable-rows, verify-transcript-retention-declared, verify-post-agent-credential-refresh, verify-agent-credential-scrub, verify-credential-relay-shell, verify-project-single-home (all pass).
  - Cycle 29: no change to T-MF146, T-MF147, T-MF155 or T-MF156. No pinned Python image digest has been supplied since cycle 28's blocker. The repository still contains none (no `python@sha256:` anywhere outside test fixtures), and this run cannot reach a registry or docker to read one. A made-up digest, or a new repository variable to carry one (an owner decision), would not meet the task, so the blocker is filed again. Unblocking needs the owner to supply the digest of the Python image to pin.

## Maintainer Feedback (PR #1629, unblocking T-MF146, 2026-12-19)

Source: maintainer comment on PR #1629 (2026-12-19), under the owner's 2026-12-19 container-run decision. It supplies the pinned image that cycles 28 and 29 were blocked on. T-MF146, T-MF147, T-MF155 and T-MF156 above stay as written. The items below only fix which image is used and how it is written.

- [X] T-MF157 (unblocks T-MF146) In the `sandbox` job of `.github/workflows/propose-alert-resolutions.yml`, the `docker run` from T-MF146 uses exactly `python:3.12-slim@sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14` (the multi-arch index digest Docker Hub served for `library/python:3.12-slim` on 2026-12-19). Write it in the workflow as one literal with both tag and digest. Do not use a repository variable, an input or an env indirection, so the pin can be reviewed in the diff and a Dependabot `docker` ecosystem update can bump it later. Test or gate: the sandbox container run names an image of the form `<name>:<tag>@sha256:<64 hex>` as a literal, and an image with no digest, or one read from `vars.`/`env.`, fails.
- [X] T-MF158 With T-MF157 in place, finish T-MF146, T-MF147, T-MF155 and T-MF156 as written. Tick each one when it is built, and name the pinned image in the contracts/agent-layer.md `sandbox` row and in `docs/alerts-runbook.md` (T-MF155).

  - Cycle 30 (T-MF146, T-MF147, T-MF155 to T-MF158): the sandbox's "Run the proposed precondition" step is now one `docker run --rm --network none --user 65534:65534 --read-only --cap-drop ALL --security-opt no-new-privileges --pids-limit 256 --tmpfs /tmp --mount type=bind,src=$PWD,dst=/work,readonly --workdir /work` on `python:3.12-slim@sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14` (one literal), running `python3 -I -B .github/scripts/alert_proposals_precondition.py run .wc-sandbox-argv.json`. The step has no `env:`; prepare writes the argv file into the checkout (`ARGV_FILE: ${{ github.workspace }}/.wc-sandbox-argv.json`), and `run` takes it as its argument (`main_run(argv_file=)`); the child's HOME/TMPDIR is a fresh directory under the container's `/tmp` tmpfs, since the mount is read-only. Gate check `sandbox-container` (`container_image`, `sandbox_container_ok`): exactly the allowlisted options and values, the checkout as the one read-only mount, a literal `<name>:<tag>@sha256:<64 hex>` image, no `${{`, `$VAR` image, `||`, `;`, `exit`, `set +e`, `env:` or `continue-on-error`, and prepare's ARGV_FILE naming the file the container reads; tests mutate each. T-MF147: the verdict is still `steps.run.outcome`; tests show a failed, cancelled, skipped or absent run passes nothing, and `run` with a missing argv file exits 1. Contract agent-layer.md `sandbox` row, docs/alerts-runbook.md and docs/reference.md name the container run and the pinned image. container-shell-safety: no `container:` block (the `docker run` is a host step with `shell: bash`); Gate 43 passes. review-step-gating: no `if:` or `continue-on-error` changed; a pull or container failure fails the last step, so its outcome is `failure`, not proven; Gate 24 passes. Gates run by name: verify-propose-alert-resolutions, verify-actionlint, verify-zizmor, verify-workflow-size, verify-script-unit-tests, verify-comment-canonical-pointers, verify-untrusted-checkout-local-uses, verify-job-outputs-prose-free, verify-gate-wiring, verify-single-home-idioms, verify-stage-shell-lint, verify-dismiss-decided-alerts, verify-gate-24, verify-metrics-summary-record-emission (all pass).

## Maintainer Feedback (PR #1629, lifecycle review round 16 on head d255e38, finding 1, 2026-12-20)

Source: maintainer comment on PR #1629 (2026-12-20), a session pick under standing preapproval 2, fixing finding 1 of the lifecycle review round 16 at head d255e38. Keep the fail-closed design. Do not change the container run or the digest check from the owner's 2026-12-19 decision. Every fix needs a test that fails without it on d255e38. Run the gates for the changed files by name (`python .github/scripts/run-local-gates.py <name>`).

- [X] T-MF159 (finding 1) `.github/scripts/alert_proposals_select.py` `fetch_previous`: when none of the newest 20 runs carries an `alert-settled-classes` record, page further back. Report `none` (never recorded) only when no successful select run anywhere has uploaded the artifact. In that case start from an empty record and say so in the run summary. Report `failed` (fail closed) only when a fetch or read actually failed. Tests: (i) the first rollout, with no successful select run ever, gives `none`, an empty record and a summary line; (ii) more than 20 newest runs failing, with an older successful run that has the artifact, gives `found` with that record; (iii) a failed fetch still gives `failed` and select fails.

## Maintainer Feedback (PR #1629, lifecycle review round 16 on head d255e38, finding 2, 2026-12-20)

Source: maintainer comment on PR #1629 (2026-12-20), fixing finding 2 of the lifecycle review round 16 at head d255e38. Keep the fail-closed design. Do not change the container run or the digest check from the owner's 2026-12-19 decision. Every fix needs a test that fails without it on d255e38. Run the gates for the changed files by name (`python .github/scripts/run-local-gates.py <name>`).

- [X] T-MF160 (finding 2) `.github/workflows/propose-alert-resolutions.yml`: give `permissions: contents: read` to exactly the jobs that check out the repository or run `git fetch` (publish, precondition, record and sandbox), and no other scope. Jobs that do neither keep `permissions: {}`. The sandbox's container step still gets no token: no `GITHUB_TOKEN` in its env or args, and no credential persisted into the container. Update the workflow header comment's permissions text and the Gate 27 row for this workflow to match. Add a gate or test case that fails when a job checks out or fetches without `contents: read`, or when any job holds more than that.
- [X] T-MF160a Run the `review-step-gating` and `container-shell-safety` checks on the changed jobs.

## Maintainer Feedback (PR #1629, lifecycle review round 16 on head d255e38, finding 3, 2026-12-20)

Source: maintainer comment on PR #1629 (2026-12-20), fixing finding 3 of the lifecycle review round 16 at head d255e38. Keep the fail-closed design. Do not change the container run or the digest check from the owner's 2026-12-19 decision. Every fix needs a test that fails without it on d255e38. Run the gates for the changed files by name (`python .github/scripts/run-local-gates.py <name>`).

- [X] T-MF161 (finding 3) `.github/scripts/alert_proposals_publish.py`: stop force-pushing the proposal branch blindly when `gh pr list` shows no PR. Record the remote branch's ref at fetch time and push with `--force-with-lease=<branch>:<observed sha>`, or with an expect-absent lease when the branch did not exist. If the remote branch has any commit not authored by this workflow (a maintainer commit, for example), refuse with a retryable outcome and do not push. A branch left behind by an earlier run of this workflow whose PR creation failed may be reused under the lease. Tests: (i) a remote branch carrying a foreign commit is refused as retryable and not pushed; (ii) the remote ref moving between fetch and push makes the lease fail, and that is reported as retryable; (iii) a leftover branch with only workflow-authored commits is updated under the lease.

## Maintainer Feedback (PR #1629, lifecycle review round 16 on head d255e38, finding 4, 2026-12-20)

Source: maintainer comment on PR #1629 (2026-12-20), fixing finding 4 of the lifecycle review round 16 at head d255e38. Keep the fail-closed design. Do not change the container run or the digest check from the owner's 2026-12-19 decision. Every fix needs a test that fails without it on d255e38. Run the gates for the changed files by name (`python .github/scripts/run-local-gates.py <name>`).

- [X] T-MF162 (finding 4) `.github/scripts/alert_proposals_read.py`: drop an alert matched by a register entry only when the dismissal layer will dismiss it, judged by the same precondition verdict (only a `pass` drops it). Hold the alerts whose entry's precondition failed, was unproven or could not be evaluated: keep them in classes, and list them as held in the run summary by class key and entry id, never by alert number. Import the dismissal layer's verdict logic from its one home; do not paste a copy. Tests: (i) a matched alert whose precondition passed is dropped; (ii) matched alerts with fail, unproven and unevaluable verdicts each stay in classes and appear as held in the summary; (iii) the summary contains no alert numbers.

## Maintainer Feedback (PR #1629, lifecycle review round 16 on head d255e38, finding 5, 2026-12-20)

Source: maintainer comment on PR #1629 (2026-12-20), fixing finding 5 of the lifecycle review round 16 at head d255e38. Keep the fail-closed design. Do not change the container run or the digest check from the owner's 2026-12-19 decision. Every fix needs a test that fails without it on d255e38. Run the gates for the changed files by name (`python .github/scripts/run-local-gates.py <name>`).

- [X] T-MF163 (finding 5) `.github/scripts/preconditions/expression_is_generated.py`: when the target step has no readable `run:` script (a `uses:` step, or a `run:` that is missing or empty), exit 2 (unevaluable) instead of 1. Keep exit 1 for a `run:` script that contains an expression that is not generated. Tests: (i) a fixture `uses:` step exits 2; (ii) a fixture `run:` step with an ungenerated expression exits 1; (iii) the existing passing fixture still exits 0.

  - Cycle 31 (T-MF159 to T-MF163): T-MF159: `alert_proposals_select.fetch_previous` walks the completed runs page by page (`gh api .../workflows/propose-alert-resolutions.yml/runs?status=completed&per_page=20&page=N`), passing over runs with no record; `none` only when the last (short) page is reached with no record anywhere, `failed` on any failed or unreadable page, artifact read or download, an expired artifact, or a walk cut short at FETCH_PAGES (250) pages; select's summary says "previous settled-class record: none ...; starting from an empty record" on `none`. T-MF160: precondition, sandbox, publish and record hold `permissions: contents: read`; gate check `contents-read` (`contents_read_gaps`): a job that checks out or runs `git fetch` holds exactly `contents: read` plus only read's/select's API scopes (API_SCOPES), a job that does neither holds no contents scope; `sandbox_credential_ok` now wants `{contents: read}` and still refuses any step naming a token. Header comment, contract rows, docs/alerts-runbook.md and docs/reference.md updated. T-MF160a: review-step-gating: no `if:`, `continue-on-error` or failing step changed by T-MF160 (permissions only); container-shell-safety: no `container:` block, the sandbox's `docker run` is unchanged and gets no env. T-MF161: `Api._open` reads the branch with `git ls-remote` (one-call credential), compares any existing branch with the base through `gh api repos/{owner}/{repo}/compare/<base>...<sha>`, refuses (retryable `failure`, nothing pushed) a branch with any commit whose author or committer is not the step's git identity, or a comparison cut short; pushes with `--force-with-lease=refs/heads/<branch>:<observed sha or empty>`; a lease rejected as stale is a retryable `failure`. T-MF162: the read job runs `decided_alert_preconditions.py` in a new token-free step (under `WING_COMMANDER_DECIDED_ALERTS_PAUSED`, read timeout 30 minutes for its 15-minute budget) before grouping; `alert_proposals_read` loads them with `dda.load_verdicts` (register digest, checkout commit) and drops a matched alert only when `dda.entry_verdict` is `pass` for a matching entry and the rule has no malformed entry; any other verdict, or a missing or rejected file, keeps it in its class and the summary lists "class `<key>`, entry `<id>`". Gate check `read-verdicts`. T-MF163: `expression_is_generated.verdict` exits 2 when the step's `run:` is missing or empty. Gates run by name: verify-propose-alert-resolutions, verify-dismiss-decided-alerts, verify-script-unit-tests, verify-actionlint, verify-zizmor, verify-comment-canonical-pointers, verify-workflow-size, verify-untrusted-checkout-local-uses, verify-gate-24, verify-gate-suite-credential-free, verify-job-outputs-prose-free, verify-stage-tool-lists, verify-gate-wiring, verify-single-home-idioms, verify-stage-shell-lint, verify-setup-variable-rows, verify-tooling-statement, verify-project-single-home (all pass).

# Tasks: Contain Implement's Retry Chain

**Input**: `specs/145-contain-implement-retry-chain/` (spec.md, plan.md, research.md, data-model.md, contracts/job-layout.md, quickstart.md)

**Tests**: Every requirement is held by a gate with a built-in self-test that fails when the requirement is reverted (FR-014). Self-test additions are therefore part of each gate task, not separate test tasks.

**Guidance (prose, not tasks)**: Workflow comments are load-bearing (gates byte-compare them), so treat comment edits as code edits. Shared shell goes in a composite under `.github/actions/`, never pasted into a second workflow. Edits to `if:`/`continue-on-error:` warrant a `review-step-gating` pass, and new `container:` jobs a `container-shell-safety` pass. The implement agent runs only the gates for files it changed, by name (`python .github/scripts/run-local-gates.py <name>`).

**Before building (prose, not tasks; formerly T001 and T002)**: read `.github/workflows/implement.yml`, `.github/workflows/pr-conversation.yml`, `.github/scripts/wc_gate_suite_sites.py` and the spec 095 main-leg jobs (`gate-suite-implement-cycle`, `implement-publish`), noting the existing guards (concurrency, lifecycle `if:`, kill-switch step) each parent job carries, to copy exactly. Also locate the Gate 193 script, the git-hardening check, and the guard check (grep `.github/scripts/` for `verify-*` covering post-agent verdict, `git -c core.hooksPath`, and concurrency) to know which existing gate each later task extends. Nothing from this reading is committed; start building at T003, then T005.

## Format: `[ID] [P?] [Story] Description`

## Phase 1: Setup

No setup tasks: the reading this phase used to list is guidance above (see "Before building"), so the first buildable task is T003.

---

## Phase 2: Foundational (blocking)

**Purpose**: shared shell and registry pieces every story relies on.

- [x] T003 Add or extend a composite under `.github/actions/` (shared scripts in `.github/actions/_shared/`) holding the guard/preflight shell that the new gate-suite and publish jobs repeat (lifecycle check, kill-switch re-check, verdict read with missing-verdict ⇒ fail), per contracts/job-layout.md; call sites keep at most a one-line fallback.

**Checkpoint**: composite ready.

---

## Phase 3: User Story 1 - Retry-leg gate suite runs without a write credential (P1) 🎯 MVP

**Goal**: retry chain split into credential-free suite job, retry agent job, retry publish job; exemption emptied.

**Independent Test**: credential-containment gate passes with `EXEMPT_GATE_SUITE_SITES` empty; mutating a gate-suite step back into a credentialed job fails naming the step.

- [x] T005 [US1] Split the retry chain out of the `implement` job in one change (this task now also holds the former T004, T006, T007 and T010). The parts depend on each other: registering the site before its job exists turns Gate 152 red, and moving the retry steps without rewiring the outputs that read them breaks the workflow. Build all of the parts below, then commit and push them together; do not push a half-split workflow. Update in the same commit any existing gate or comment pointer the move turns red.
  - **Site registry (was T004)**: in `.github/scripts/wc_gate_suite_sites.py` register the `implement-retry` site (`implement.yml`, `gate-suite-implement-retry`, reader `implement-retry`) per data-model.md "Gate-suite site".
  - **Suite job (was T005)**: in `.github/workflows/implement.yml` add job `gate-suite-implement-retry`: no App token/private key/scratch token/id-token, runs after the cycle-agent job, runs the head's own suite in a separate worktree with the verdict writer and suite-existence check from the trusted checkout (as the main leg does), records `pass`/`fail` on the unchanged head when the agent made no commits, and treats a cancelled/lost job's missing verdict as failure for readers (FR-001, FR-002, spec edge cases).
  - **Retry agent job (was T006)**: in `.github/workflows/implement.yml` move the retry agent into new job `implement-retry` that reads the retry verdict for its prompt instead of re-running the suite, holding the credential set in data-model.md "Agent job credential set".
  - **Retry publish job (was T007)**: in `.github/workflows/implement.yml` add job `implement-retry-publish` (App token, no agent code) that pushes the retry agent's commits and exports the published head.
  - **Output wiring**: point every reader of the moved steps' outputs (the `implement` job's own outputs, `stalled`, `fold-turn-release`, `implement-dispatch`) at the new jobs.
  - **Exemption (was T010)**: empty `EXEMPT_GATE_SUITE_SITES` in `.github/scripts/wc_gate_suite_sites.py` (FR-003) and remove any waiver-register citation of #1464 in `.github/scripts/*-waivers.json` / `EXEMPT_*` tables, repointing per Gate 124 (FR-004).
- [x] T008 [P] [US1] Extend `.github/scripts/verify-gate-suite-credential-free.py` to cover the `implement-retry` site, with a self-test mutation moving the retry suite step into a credentialed job.
- [x] T009 [P] [US1] Extend `.github/scripts/verify-snapshot-integrity-statement.py` and `.github/scripts/verify-implement-gate-suite-preflight.py` for the retry site and its separate-worktree behaviour, each with a self-test.

**Checkpoint**: retry leg contained; MVP.

---

## Phase 4: User Story 2 - Agents do not push for themselves (P1)

**Goal**: cycle agent, retry agent and `act` agent jobs hold no write credential; post-agent jobs publish; git calls hardened in credentialed jobs.

**Independent Test**: Gate 181 passes on shipped workflows and fails on a mutation adding an App token or `contents: write` to an agent job, or `git push`/`gh pr create` to act's allowlist.

- [ ] T011 [US2] In `.github/workflows/implement.yml` strip the App token, App private key and `contents: write` from the `implement` cycle-agent job (keep model credential, read-only `github.token`, registry password only as `container.credentials`), and add job `implement-publish` (App token) that pushes the cycle agent's commits with kill-switch and guards (FR-005, FR-006); reconcile with the existing main-leg publish job rather than duplicating it.
- [ ] T012 [US2] In `.github/workflows/pr-conversation.yml` split into `act-pre` (App token, posts relay-risk marker, no agent code), `act` (narrowed token `issues: write` + `pull-requests: write`, no `contents: write`/App token), `act-publish` (pushes act's local commits, opens PRs, creates the new-spec issue and applies `spec-request`, applies `permission-request` to the needs-permission PR per FR-016/FR-017), leaving the stop leg in its own job with `actions: write`.
- [ ] T013 [US2] In `.github/workflows/pr-conversation.yml` rewrite the `act` agent allowlist to grant only `gh issue comment`, `gh pr comment` and read-only `gh` calls plus file-edit and local `git add`/`git commit`; remove `git push`, `Bash(gh api:*)`, `gh pr create`, `gh issue create`, `gh issue edit`, `gh pr edit`, `gh label`; have the agent write its PR/issue title and body drafts to output for `act-publish`. Manual-step routing stays as spec 033/146 define; `act-publish` performs no manual steps (depends on T012).
- [ ] T014 [US2] Extend `.github/scripts/verify-agent-credential-scrub.py` (Gate 181) to check the agent-job credential set per data-model.md "Agent job credential set" (including registry password only in `container.credentials`), the `act` named exception, and exactly the allowlist denials in T013, with a self-test mutation for each (depends on T011–T013).
- [ ] T015 [US2] Harden every git call after an agent step in a credential-bearing job (publish jobs, `act-publish`) against hooks/config (`core.hooksPath`, `includeIf`, credential helper) in `.github/workflows/implement.yml` and `.github/workflows/pr-conversation.yml`; extend the existing git-hardening gate found in T002 to fail on an unhardened call, scoped to credentialed jobs only (FR-007), with a self-test.

**Checkpoint**: no agent job holds a write credential beyond act's named exception.

---

## Phase 5: User Story 3 - Retry-leg suite has its own budget and a named timeout (P2)

**Goal**: fixed retry budget; timeout is `fail` with named reason.

**Independent Test**: harness forces a timeout; verdict is `fail` naming timeout and budget, watchdog record distinct from `skipped`.

- [x] T016 [US3] In `.github/workflows/implement.yml` give `gate-suite-implement-retry` a fixed budget of its own, below the job `timeout-minutes`, passed to the contained-gate-suite composite `.github/actions/wing-commander-contained-gate-suite`; on expiry write verdict `fail` with reason `retry-leg suite exceeded its <N>-minute budget (timeout)` (data-model.md "Gate verdict"), never `skipped`, and ensure a timeout never reads as converged (FR-008, FR-009).
- [x] T017 [US3] Make the watchdog/metrics record keep the timeout distinct from `skipped` (edit the relevant composite/script under `.github/actions/` or `.github/scripts/`) and extend the matching gate with a self-test that a timeout recorded as `skipped` fails.
- [x] T018 [P] [US3] List the retry-leg budget and the new timeout reason in `docs/reference.md` (FR-013).

---

## Phase 6: User Story 4 - Gate-suite jobs honour the pipeline's guards (P2)

**Goal**: every gate-suite/publish job carries its parent's concurrency, lifecycle and kill-switch guards.

**Independent Test**: guards gate fails on a job missing any guard; kill switch set before review-fixup publish stops it.

- [x] T019 [US4] Add the missing concurrency group, lifecycle `if:` and kill-switch re-check to spec 095's gate-suite and publish jobs in `.github/workflows/implement.yml` and `.github/workflows/board-loop.yml` (review-fixup publish job re-checks the kill switch before publishing), using the T003 composite (FR-010).
- [x] T020 [US4] Extend the guard gate found in T002 (or `verify-gate-suite-credential-free.py` if none fits) to fail naming the job and missing guard for every job in `wc_gate_suite_sites.SITES` and every publish job, with a self-test per guard (FR-011).

---

## Phase 7: User Story 5 - A missing gate prerequisite is reported once (P3)

**Goal**: configured suite with missing prerequisite ⇒ `fail`, one escalation, no further automatic cycles until manual dispatch.

**Independent Test**: missing pyyaml with a suite configured escalates once and stops; no suite configured still converges on tasks alone.

- [ ] T021 [US5] In `.github/workflows/implement.yml` (and the preflight composite/script it uses) record verdict `fail` with reason `gate-suite prerequisite missing: <name>`, post one lifecycle-issue escalation comment carrying the fixed marker line from data-model.md "Stop marker", and make automatic implement dispatch a no-op while the marker stands; a manual dispatch clears it (FR-012). A repository with no gate-suite script is not treated as missing a prerequisite.
- [ ] T022 [US5] Extend `.github/scripts/verify-implement-gate-suite-preflight.py` with self-tests for: configured+missing ⇒ fail+escalate+stop, second cycle no-op, manual dispatch clears, no-suite repo unchanged.
- [ ] T023 [US5] Amend spec 133's live contract under `specs/133-post-agent-gate-verdict/contracts/` and the Gate 193 script (missing prerequisite below cap now stops after escalation; post-agent suite gates the published head: retry publish head if a retry ran, else implement head — FR-012, FR-015), with a Gate 193 self-test.
- [x] T024 [US5] Point the spec 133 post-agent suite jobs in `.github/workflows/implement.yml` (`gate-suite-implement-post` / `implement-dispatch`) at the published head per data-model.md "Post-agent verdict head" (depends on T005, T023).

---

## Phase 8: Polish & Cross-Cutting

- [ ] T025 [P] Update `docs/reference.md` for the new jobs, stop behaviour, credential sets and `act` exception, per its own rule on which changes must update it (FR-013).
- [ ] T026 Run `python .github/scripts/run-local-gates.py <name>` for each gate whose file changed (181, 193, credential-free, snapshot-integrity, preflight, guards, git-hardening, waiver-citation, reference-doc gates) and fix failures; do not run the full suite.
- [ ] T027 Walk `quickstart.md` against the final workflows and confirm each listed check is covered by a gate self-test.

---

## Maintainer follow-up

- [ ] T028 [maintainer] Remove the retry-site waiver checklist line from the Maintenance backlog issue via `python .github/scripts/board_backlog_edit.py`, after confirming no register cites #1464 (FR-004), then close #1464, #1465, #1368, #1467 and #1371 citing the merged PR (SC-007).
- [ ] T029 [maintainer] After merge, re-drive one implement cycle that reaches the retry leg (`gh workflow run`) and record on lifecycle issue #1504 that the retry verdict came from a credential-free job and commits were published (SC-003, `prove-after-merge`).
- [ ] T030 [maintainer] After merge, re-drive one `act` command and one kill-switch-between-agent-and-publish run, and record evidence that `act-publish` opened the PR/issue and the publish stopped (SC-005).

---

## Dependencies & Execution Order

- Phase 1 → Phase 2 → stories. US1 and US2 (both P1) touch `implement.yml`, so do US1 first (T005, then T008 and T009), then US2. T012–T013 (`pr-conversation.yml`) are independent of the implement tasks and can run in parallel with them.
- US3 depends on T005; US4 on T003 and the new jobs; US5 T024 depends on T005 and T023.
- Maintainer phase runs after merge.

## Parallel Opportunities

- T008 and T009 (different gate scripts); T012–T013 against T005; T018 and T025 (docs).

## Implementation Strategy

MVP = Phase 1–3 (User Story 1): contained retry leg with the exemption emptied. Then US2 (completes "no agent job holds a write credential"), then US3/US4, then US5, then polish. Each story ships with its gate self-test.

## Phase 9: Convergence

- [ ] T031 In `.github/scripts/verify-gate-suite-credential-free.py`, derive the publish jobs the split-job guard check holds from the workflows themselves (any job in `wc_gate_suite_sites.COVERED_WORKFLOWS` that uses `wing-commander-publish-stranded-commits` or `wing-commander-hardened-push`, or otherwise pushes after a gate verdict) instead of the hand-kept `PUBLISH_JOBS` set, so `implement-publish` (T011) and `act-publish` (T012) fail as unlisted in `SPLIT_FROM` until their guards are held; add a self-test mutation adding an unguarded publish job per FR-011 (partial)
- [ ] T032 Give `gate-suite-implement-cycle` in `.github/workflows/implement.yml` a lifecycle guard, through a job-level `if:` on a lifecycle-gated upstream output (Gate 152 forbids the lifecycle read's token in the job itself). If no such output can exist before the cycle agent's job, record in Gate 152's docstring and `SPLIT_FROM` comment that a credential-free gate job's lifecycle check is carried by its reader, and hold that reading with a self-test, per FR-010 (partial)

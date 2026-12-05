# Tasks: The Merge-Evidence Verdict Decides Merges, and a Check Carries It

**Input**: Design documents from `/specs/147-merge-verdict-check/` (plan.md, spec.md, research.md, data-model.md, contracts/, quickstart.md)

**Tests**: The spec and plan require fixture-driven gates and unit tests (Principle VIII: every new gate carries a fixture per failure branch). Test tasks are included and written before the code they cover.

**Organization**: Grouped by user story. Paths are repository-relative. Scripts live in `.github/scripts/`; fixtures in `.github/scripts/fixtures/merge-evidence/`; unit tests in `.github/scripts/tests/`.

**Gate guidance (prose, not tasks)**: run only the gates for the files you changed, by name, with `python .github/scripts/run-local-gates.py <name>`; the full suite runs after the agent step. Workflow comments are load-bearing, so treat comment edits as code edits. A change to any `if:`, `continue-on-error:` or failing step deserves a `review-step-gating` pass.

## Phase 1: Setup

- [X] T001 Write the FR-004 parity table in `specs/147-merge-verdict-check/research.md` appendix D3a: every condition in `board_merge.evaluate_fix` / `evaluate_bump` (`.github/scripts/board_merge.py`) and `lifecycle_merge_preconditions.CONDITIONS` (`.github/scripts/lifecycle_merge_preconditions.py`) mapped to the spec 125 condition in `.github/scripts/wc_merge_evidence.py` that covers it, or marked "move into `evaluate()` for kind K"; switches marked "stays in merger"
- [X] T002 [P] Add the shared constants in `.github/scripts/wc_merge_evidence.py`: status context `wing-commander/merge-evidence` (data-model.md `Merge-evidence status.context`), the shared exclusion tuple for the "checks green" condition (research D7), environment name `merge-evidence-status`, kill switch name `WING_COMMANDER_MERGE_VERDICT_STATUS_PAUSED`

---

## Phase 2: Foundational (blocks all stories)

- [X] T003 [P] Add fixtures for each moved merger-only condition (one per condition, failing only that condition) under `.github/scripts/fixtures/merge-evidence/moved-conditions/` per the T001 table
- [X] T004 [P] Unit tests for `fresh_verdict()` outcomes (`pass`, `unmet`, `no-verdict` for unreadable, incomplete, head moved, `--head` mismatch; data-model.md `FreshVerdict result.outcome`) in `.github/scripts/tests/test_merge_evidence_fresh_verdict.py`
- [X] T005 Move the T001-listed merger-only conditions into `evaluate()` per kind in `.github/scripts/wc_merge_evidence.py` (result `met` for kinds that never bot-merge, research D3 risk note); extend `validate_record` to accept the extended condition list (data-model.md `Verdict.conditions`)
- [X] T006 Implement `fresh_verdict(repo, pr, ...)` in `.github/scripts/wc_merge_evidence.py`: fetch fresh snapshot of one PR, run `evaluate()`, re-read head, return outcome per data-model.md `FreshVerdict result`; make the "checks green" condition exclude the status context (D7, FR-012)
- [X] T007 Add the `verdict --pr N [--head SHA]` CLI subcommand in `.github/scripts/wc_merge_evidence.py` with exit codes 0/1/2 per `contracts/verdict-entry-point.md`

**Checkpoint**: one fresh verdict function and CLI exist; conditions have one home.

---

## Phase 3: User Story 1 - Every merger decides by the same verdict (P1) 🎯 MVP

**Goal**: board loop, lifecycle gate and sessions merge solely on the fresh verdict for the exact head.

**Independent Test**: passing verdict merges; head change blocks until a new verdict passes; the single-home gate fails on a planted condition copy.

- [X] T008 [P] [US1] Unit tests for `board_merge.decide()` reading `fresh_verdict()` (pass, unmet with first unmet reported, stale head, read failure = no verdict, switches still gate) in `.github/scripts/tests/test_board_merge_verdict.py`
- [X] T009 [P] [US1] Unit tests for `lifecycle_merge_preconditions.evaluate()` reading `fresh_verdict()` (same cases; kill switch `WING_COMMANDER_LIFECYCLE_REVIEW_GATE_PAUSED` and `WING_COMMANDER_LIFECYCLE_AUTO_MERGE` stay in the merger) in `.github/scripts/tests/test_lifecycle_merge_verdict.py`
- [X] T010 [P] [US1] Write gate `.github/scripts/verify-merge-verdict-single-home.py` with a planted-copy failing fixture under `.github/scripts/fixtures/merge-evidence/single-home/` (FR-005, SC-002)
- [X] T011 [US1] Rewrite `board_merge.decide()` in `.github/scripts/board_merge.py` to call `fresh_verdict()` and delete its own condition code; keep `WING_COMMANDER_BOARD_AUTO_MERGE` and kill switches; record verdict and head on merge and refusal (FR-001, FR-006)
- [X] T012 [US1] Rewrite `lifecycle_merge_preconditions.evaluate()` in `.github/scripts/lifecycle_merge_preconditions.py` the same way; switches stay (FR-002, FR-006)
- [X] T013 [US1] Update the merge steps in `.github/workflows/board-loop.yml` and `.github/workflows/lifecycle-review-gate.yml` to pass the verdict/head into the merge record and report first unmet; keep refused-merge handoff to a maintainer (spec Edge Cases)
- [X] T014 [US1] Register `verify-merge-verdict-single-home.py` in `.github/scripts/run-local-gates.py` and `.github/workflows/lint-workflows.yml`
- [X] T015 [US1] Amend live contracts `specs/115-board-loop-self-merge/contracts/board-merge.md` and `specs/062-lifecycle-review-gate/contracts/readiness-and-merge.md` to say the merge decides solely from the verdict for the exact head, switches excepted (FR-022)
- [X] T016 [US1] Rewrite CLAUDE.md's fix-PR merge rule as a separate commit: compute `python3 -I .github/scripts/wc_merge_evidence.py verdict --pr N --head SHA` fresh, never read the ledger, the verdict wins (FR-007); flag the wording in the PR for owner approval (rules agents run under)

**Checkpoint**: US1 independently functional.

---

## Phase 4: User Story 2 - The verdict appears on the head as an unforgeable status (P1)

**Goal**: a passing verdict yields one `wing-commander/merge-evidence` commit status from the posting App; fail-closed; overwrite to failure only where it posted success.

**Independent Test**: fixtures for pass, fail, incomplete, stale-head, unreadable plan give a passing status only on pass.

- [X] T017 [P] [US2] Fixtures for the post/overwrite table (data-model.md `Merge-evidence status.state`, all seven rows incl. foreign creator) and post-plan validation cases under `.github/scripts/fixtures/merge-evidence/post-plan/`
- [X] T018 [P] [US2] Unit tests for the poster in `.github/scripts/tests/test_merge_evidence_post.py` (SC-003: passing only on the pass case; `description` per data-model.md `Merge-evidence status.description`; never `pending`/`error`; head-moved entries dropped)
- [X] T019 [US2] Add `post-plan` subcommand in `.github/scripts/wc_merge_evidence.py` producing `post-plan.json` per data-model.md `Post plan` for every open PR
- [X] T020 [US2] Create `.github/scripts/wc_merge_evidence_post.py`: validate the plan schema, re-read each head, find prior status from the posting identity (creator = App slug), apply the D6 rule, post only commit statuses, no other write (FR-008, FR-010, FR-011, FR-014)
- [X] T021 [US2] Create `.github/workflows/wing-commander-merge-evidence-status.yml`: jobs `verdicts` (read-only token, default-branch checkout, uploads artifact `merge-evidence-post-plan`, 1-day retention) and `post` (`needs: verdicts`, `environment: merge-evidence-status`, `permissions: {}`, `actions/create-github-app-token`, no PR checkout); triggers per research D5; `wing-commander-watch-guard` in both jobs; kill switch per FR-013; concurrency without cancel
- [X] T022 [P] [US2] Write gate `.github/scripts/verify-merge-evidence-status.py` with a failing fixture per violation (PR checkout, `pull_request.head` reference, App secret outside `post`, merge/approve/label/comment/push call, missing default-branch pin) under `.github/scripts/fixtures/merge-evidence/status-workflow/`
- [X] T023 [US2] Register the new gate in `.github/scripts/run-local-gates.py` and `.github/workflows/lint-workflows.yml`; add the new workflow to any workflow inventory gate that enumerates wrappers
- [X] T024 [US2] Amend `specs/125-merge-evidence-audit/contracts/merge-evidence-report.md` sections 2 and 4 (status now exists, mergers read the verdict, permissions) and write `specs/147-merge-verdict-check/contracts/` references as needed (FR-022)

**Checkpoint**: US2 independently functional.

---

## Phase 5: User Story 3 - Shipped ruleset and written steps (P2)

**Goal**: owner can enable enforcement by applying a shipped definition; nothing is applied.

**Independent Test**: gate confirms ruleset shape; no code path applies it.

- [X] T025 [P] [US3] Create `.github/rulesets/main-merge-evidence.json` per data-model.md ruleset section (`main` only, `pull_request`, required status context from constant, posting App `integration_id` placeholder, `bypass_actors: []`, `enforcement: active`)
- [X] T026 [P] [US3] Write gate `.github/scripts/verify-merge-evidence-ruleset.py` with failing fixtures (extra branch, missing context, non-empty bypass, a `rulesets` create call anywhere in `.github/`; SC-007) under `.github/scripts/fixtures/merge-evidence/ruleset/`
- [X] T027 [US3] Add `docs/setup.md` steps: create the posting App (Commit statuses: write only), the `merge-evidence-status` environment confined to the default branch, apply the ruleset, break-glass (off, merge, on), remove the ruleset, and create the audit App (Administration: read, key held by the audit job only) (FR-015, FR-017, FR-023)
- [X] T028 [US3] Register `verify-merge-evidence-ruleset.py` in `.github/scripts/run-local-gates.py` and `.github/workflows/lint-workflows.yml`

**Checkpoint**: US3 independently verifiable.

---

## Phase 6: User Story 4 - Daily audit shows enforcement (P2)

**Goal**: each audit entry reports status presence and ruleset state; ruleset events are listed.

**Independent Test**: fixtures for status present/absent/foreign and all five ruleset states.

- [X] T029 [P] [US4] Add enforcement fixtures (status present, absent, foreign creator, overwritten-to-failure; five ruleset states; `not read` on missing token) and extend `.github/scripts/verify-merge-evidence.py` to run them
- [X] T030 [US4] Extend `build_audit_entry` / `run_audit` in `.github/scripts/wc_merge_evidence.py` with `status`, `ruleset`, `enforced` (data-model.md `Audit entry additions`) and `ruleset_events[]` for switch-off and bypass-widened (FR-018 to FR-020); only `active` counts as enforced, any read failure yields `not read`
- [X] T031 [US4] Update `.github/workflows/wing-commander-merge-evidence.yml` so the `audit` job alone mints the Administration-read App token and passes it to the audit; other jobs unchanged (FR-023)
- [X] T032 [US4] Amend `specs/125-merge-evidence-audit/contracts/` and add `specs/147-merge-verdict-check/contracts/audit-enforcement.md` reconciliation if the implemented field names differ

**Checkpoint**: all stories functional.

---

## Phase 7: Polish & Cross-Cutting

- [X] T033 [P] Update `docs/reference.md`: "Merge classes" table, merge-evidence audit paragraph, posting job with kill switch `WING_COMMANDER_MERGE_VERDICT_STATUS_PAUSED` and schedule, "Known limits" (FR-021)
- [X] T034 [P] Confirm the single-home rule for any comment prose added to workflows (pointers, not copies; gate 47) and that the status-name constant is the only literal outside fixtures
- [X] T035 Walk `specs/147-merge-verdict-check/quickstart.md` against the implementation and fix mismatches in code or live docs

---

## Phase 8: Maintainer follow-up

- [ ] T036 [maintainer] Create the posting App (Commit statuses: write), the `merge-evidence-status` environment with its secrets, and the audit App (Administration: read), following `docs/setup.md`
- [ ] T037 [maintainer] Approve or amend the CLAUDE.md fix-PR merge rule wording from T016 in the feature's PR
- [ ] T038 [maintainer] Dispatch `wing-commander-merge-evidence-status.yml` once and the audit once; confirm a status from the posting App on a passing head and enforcement fields in the audit (post-merge proof)
- [ ] T039 [maintainer] Decide when to apply `.github/rulesets/main-merge-evidence.json` (repository setting, owner's choice)

---

## Dependencies & Execution Order

- Phase 1 → Phase 2 (T005 depends on T001, T003; T006 on T005; T007 on T006) → stories.
- US1 and US2 both depend on Phase 2; US2 also uses T002 constants. US3 depends on T002 only. US4 depends on T002 and T006.
- T011/T012 depend on T006; T013 on T011, T012; T014 on T010; T020 on T019; T021 on T020; T023 on T021, T022; T030 on T029.
- Polish after all stories; Maintainer follow-up last.

## Parallel Examples

- Phase 2: T003 and T004 together; Phase 3: T008, T009, T010 together; Phase 4: T017, T018 then T022 beside T020; Phase 5: T025 and T026; Phase 7: T033 and T034.

## Implementation Strategy

MVP = Phases 1–3 (US1): one verdict, read by every merger, with its single-home gate. Then US2 (the status), which together with US1 is the P1 scope; then US3 and US4 (P2). Nothing applies a ruleset; the maintainer phase holds the settings.

## Review Gate Round 1 Findings

- [X] Review finding: Board-fix merge verdict can never pass: backstop_holds/backstop_head never set outside test fixtures

  _backstop_condition reads snapshot keys that no collector sets, so board-fix verdicts are always no-verdict and every board fix PR is refused.

  - .github/scripts/wc_merge_evidence.py
  - .github/scripts/board_merge.py

  Detail: Fixtures hand-add backstop_holds, hiding the gap.

- [X] Review finding: Audit replay of merged final PRs gets not-read mergeable/constitution_text conditions

  _mergeable_condition and _principle_x_condition apply to as_of snapshots that never set those fields, so merged final PRs replay as incomplete/unmet.

  - .github/scripts/wc_merge_evidence.py

  Detail: Exempt as_of snapshots as done for the backstop, or read the base constitution in _merged_snapshot.

- [X] Review finding: Mergers call fresh_verdict with default prefixes/branch, ignoring configured values

  board_merge.decide and lifecycle_merge_preconditions.evaluate omit final_prefix, spec_prefix and default_branch that the CLI and poster honour.

  - .github/scripts/board_merge.py
  - .github/scripts/wc_merge_evidence.py

- [X] Review finding: Poster overwrites a prior success status with failure on transient no-verdict

  action_for treats no-verdict (read failure, rate limit) like unmet and posts failure over an existing success.

  - .github/scripts/wc_merge_evidence_post.py

- [X] Review finding: mergeable UNKNOWN is treated as unmet instead of not-read/pending

  Right after a push GitHub reports UNKNOWN; the verdict becomes a hard unmet refusal rather than waiting.

  - .github/scripts/wc_merge_evidence.py

- [X] Review finding: ruleset_field ignores ref_name.exclude and non-branch ruleset targets

  A ruleset excluding main or targeting tags is counted as guarding main, so the audit reports enforced yes.

  - .github/scripts/wc_merge_evidence.py

- [X] Review finding: _collect_pr keeps a vestigial `if True:` and fresh_verdict has a test-only identity branch

  Leftover wrapper and `collect_pr is _collect_pr` branch are misleading; inject the PR read as a parameter instead.

  - .github/scripts/wc_merge_evidence.py

- [ ] Review finding: Status workflow token lacks pull-requests read, so private repos never get a status posted

  The post job mints a token with only statuses:write, then reads PR heads via pulls API, which only works on public repos.

  - .github/workflows/wing-commander-merge-evidence-status.yml
  - .github/scripts/wc_merge_evidence_post.py

## Review Gate Round 2 Findings

- [ ] Review finding: Board-fix PRs never get a passing verdict from the status poster or ledger (backstop not read)

  _backstop_condition reads not-read unless fresh_verdict sets backstop_holds; build_post_plan/collect/run_verdicts never do, so board-fix PRs yield no-verdict and never get the status.

  - .github/scripts/wc_merge_evidence.py

  Detail: Ruleset then blocks gh pr merge for board-fix PRs; ledger records them INCOMPLETE.

- [ ] Review finding: Ruleset ships integration_id 0, accepting the merge-evidence status from any source

  ruleset_problems accepts 0 and ruleset_field does not check integration_id, so an unedited ruleset lets any token with statuses:write forge the check while the audit reports active.

  - .github/rulesets/main-merge-evidence.json
  - .github/scripts/wc_merge_evidence.py

- [ ] Review finding: Stale success status persists when later plans are no-verdict

  action_for posts nothing on no-verdict, so after a conflict or persistent read failure an earlier success remains on the head and the ruleset keeps allowing merge.

  - .github/scripts/wc_merge_evidence_post.py

  Detail: Plan and post are separate jobs with no re-evaluation before the write.

- [ ] Review finding: lifecycle_merge_preconditions.evaluate omits actions_token in fresh_verdict

  Unlike board_merge._decide and the verdict CLI, it does not pass WC_ACTIONS_TOKEN, so Actions-API reads use only the ambient credential.

  - .github/scripts/lifecycle_merge_preconditions.py

- [ ] Review finding: ruleset_field recognises only refs/heads/main and ~DEFAULT_BRANCH includes

  A ruleset including ~ALL or a glob matching main is treated as no ruleset, and glob excludes of main are missed.

  - .github/scripts/wc_merge_evidence.py

- [ ] Review finding: Status workflow recomputes verdicts for every open PR on every event

  Each pull_request_target, lint workflow_run and 10-minute cron run sweeps all open PRs with many REST calls on the shared github.token, risking rate-limit exhaustion.

  - .github/workflows/wing-commander-merge-evidence-status.yml

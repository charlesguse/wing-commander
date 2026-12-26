# Tasks: Lifecycle review gate on the shared reviewer's memory

**Input**: Design documents from `specs/151-gate-shared-reviewer-memory/` (plan.md, spec.md, data-model.md, contracts/final-round.md, research.md, quickstart.md)

**Tests**: Requested by the spec (FR-005, FR-011, FR-015, SC-001..SC-005 each name a seeded or failing-without-fix test). Test tasks come before the code they cover; each must fail before the code lands.

**Organization**: By user story. Paths: scripts in `.github/scripts/`, tests in `.github/scripts/tests/`, workflows in `.github/workflows/`.

Guidance (prose, not tasks): the implement stage runs only the gates for the files it changed, by name (`python .github/scripts/run-local-gates.py <name>`); workflow comments are byte-compared by gates, so treat comment edits as code edits. A change to a workflow `if:` also warrants the `review-step-gating` skill.

## Phase 1: Setup

- [x] T001 Read `.github/scripts/wc_shared_review.py`, `.github/scripts/wc_convergence.py`, `.github/scripts/wc_approval_point.py`, `.github/workflows/lifecycle-review-gate.yml` and `.github/workflows/shared-pr-reviewer.yml`, and list in `specs/151-gate-shared-reviewer-memory/research.md` (append a "Touch points" section) every function and step that computes finding identity, round records or budget for the gate

## Phase 2: Foundational (blocks all stories)

- [x] T002 Add `FINAL_BUDGET = 5` as the single constant for the `final` kind and `final` to `RUNNABLE_KINDS` in `.github/scripts/wc_shared_review.py`, keeping `WING_COMMANDER_SHARED_REVIEW_ROUND_BUDGET` fix-only (FR-001, FR-011; data-model.md `Round budget`)
- [x] T003 Extend the round-record writer/reader in `.github/scripts/wc_shared_review.py` with the final-kind fields from data-model.md: `Round record (final).purpose`, `purpose_version`, `gate_suite`, `fresh_memory`, `premove_rounds`, `premove_stop_fp`, with `verdict` values and finding `status` values as defined in data-model.md; fix-PR records unchanged

**Checkpoint**: final kind is runnable and its record can be carried.

## Phase 3: User Story 1 - Reworded or refuted finding is not raised as new (P1) 🎯 MVP

**Goal**: Final PRs carry findings round to round with identity across rewording and recorded dismissals.

**Independent Test**: Seeded replay of #1557's three findings gives one identity; uncited overlapping-range variant gets a new id with "possible repeat of <id>".

- [x] T004 [P] [US1] Write failing test for the #1557 replay (cited → one identity in 3 records; uncited overlapping range → new id plus possible-repeat flag) in `.github/scripts/tests/test_shared_review_final_memory.py` (SC-001)
- [x] T005 [P] [US1] Write failing tests for dismissed-stays-dismissed on re-raise, resolved-not-dropped, and dismissal-shaped PR comments leaving the open set unchanged, in `.github/scripts/tests/test_shared_review_final_memory.py` (SC-004, FR-002)
- [x] T006 [US1] Make the shared reviewer's carry-forward, identity, TRANSITIONS and dismissal handling apply to kind `final` in `.github/scripts/wc_shared_review.py` (FR-002)
- [x] T007 [US1] Add the checking-job-only dismissal rule and the refusal of a non-empty `dismissals` input for `final` in `prepare` of `.github/workflows/shared-pr-reviewer.yml`, with a run-summary line, no agent run, no record (FR-006)
- [x] T008 [US1] Dismiss findings citing only the lifecycle's own spec.md/plan.md/tasks.md/research.md (contracts excluded) in `.github/scripts/wc_shared_review.py`, exempting the approval-point finding (spec Edge Cases, FR-014)

**Checkpoint**: US1 tests pass.

## Phase 4: User Story 2 - A final PR can reach a clean round (P1)

**Goal**: Purpose question over every FR, deterministic verdict, approval-point finding.

**Independent Test**: Seeded PR with met requirements and no defect yields `clean` in one round.

- [x] T009 [P] [US2] Write failing verdict-order tests for both `fix` and `final` kinds (unmet requirement → `findings` before missing code run → `incomplete`; failed agent job → `incomplete` first) in `.github/scripts/tests/test_shared_review_verdict.py` (FR-015)
- [x] T010 [P] [US2] Write failing tests for the `final` clean rule (upheld purpose and zero open in-scope → `clean`; one open `upheld` or `reopened` finding → `findings`; unreadable spec → `undetermined`; no purpose source never `clean`), deferral rules (`[maintainer]` unchecked task plus checker agreement → deferred; tag alone or unnamed requirement → unmet) and gate-suite result recorded, in `.github/scripts/tests/test_shared_review_verdict.py` (SC-002, FR-004, FR-005)
- [x] T011 [P] [US2] Write failing tests for the approval-point finding: stable id, open while check fails (including unrecoverable text), not dismissible or resolvable by agent output, folded once per unchecked task and again on recurrence, in `.github/scripts/tests/test_final_approval_point_finding.py` (FR-014, FR-007)
- [x] T012 [US2] Correct `compute_verdict` order for every kind and add the `final` clean rule per contracts/final-round.md in `.github/scripts/wc_shared_review.py` (FR-005, FR-015)
- [x] T013 [US2] Implement purpose-source recovery in `.github/scripts/wc_shared_review.py`: series layout via `wc_approval_point.py` verification of the merged draft spec PR, main layout via the merge base; record `Round record (final).purpose_version`; PR description presented only as the author's claim (FR-003)
- [x] T014 [US2] Build the purpose question over every functional requirement of the approved spec, including the deferral rule and the record's `deferred[]`/`unmet[]`, in `.github/scripts/wc_shared_review.py` and the reviewer prompt used by `.github/workflows/shared-pr-reviewer.yml` (FR-004)
- [x] T015 [US2] Add the deterministic approval-point finding (fixed id, blocking, in scope, agent-immutable) to the round in `.github/scripts/wc_shared_review.py` using `.github/scripts/wc_approval_point.py` (FR-014)
- [x] T016 [US2] Record the gate suite's result on the reviewed head and make a missing code run `incomplete` (only after the `findings` check) in `.github/workflows/shared-pr-reviewer.yml` and `.github/scripts/wc_shared_review.py` (FR-005)
- [x] T017 [US2] Fold unmet requirements (keyed by requirement id) into `tasks.md` like in-scope findings, with pending folds not re-folded, in the gate's `disposition` step of `.github/workflows/lifecycle-review-gate.yml` and the fold helper it calls (FR-007, FR-012)
- [x] T018 [US2] Amend the review-finding line of `specs/137-spec-off-main/contracts/approval-point.md` to drop the round number from the title (FR-014)

**Checkpoint**: US1 and US2 deliver a clean-capable final round (MVP).

## Phase 5: User Story 3 - Old identity and convergence code is gone (P2)

**Goal**: One memory; a gate fails if the old path returns.

**Independent Test**: The new gate passes on the moved gate and fails on a seeded reintroduction.

- [x] T019 [P] [US3] Write `.github/scripts/verify-lifecycle-gate-single-memory.py` failing when `lifecycle-review-gate.yml` or its helpers compute title-and-file identity (`wc_review_finding_fingerprint.py` use), write gate-own round records, or feed convergence other than from shared records (FR-009, SC-005); register it in `.github/scripts/run-local-gates.py` and `.github/workflows/lint-workflows.yml` as that file's gate list requires
- [x] T020 [P] [US3] Write a test with a seeded reintroduction fixture proving T019's gate fails, in `.github/scripts/tests/test_verify_lifecycle_gate_single_memory.py` (SC-005)
- [x] T021 [US3] Rewrite the gate's reviewer step in `.github/workflows/lifecycle-review-gate.yml` to dispatch `wing-commander-shared-pr-reviewer.yml` with `kind=final` and read confirmed shared records, and delete the gate's own fingerprint identity, round records and `folded_fingerprints` ledger; dedupe by shared finding id and requirement id (FR-009, FR-012)
- [x] T022 [US3] Remove now-unused gate-only code paths from `.github/scripts/wc_convergence.py` and `.github/scripts/wc_review_finding_fingerprint.py` consumers in the gate path, keeping `wc_convergence` as the home of the not-converging rules; `read_round_records` must still never return a shared record (FR-008, FR-009)
- [x] T023 [P] [US3] Write failing test that old-gate round records are not read as memory, the first moved round records `fresh_memory`, and only their count (`premove_rounds`) is read, in `.github/scripts/tests/test_final_premove_records.py` (FR-010)
- [x] T024 [US3] Implement the pre-move count read (and `premove_stop_fp` for a PR the old gate stopped as not converging, re-arm only) staying readable after the first moved round, in `.github/scripts/wc_shared_review.py` (FR-010)
- [x] T025 [P] [US3] Amend `specs/116-review-convergence-analyze/contracts/convergence-signals.md`, `specs/127-shared-pr-reviewer/contracts/round-record.md` and `specs/062-lifecycle-review-gate/contracts/lifecycle-review-gate-workflow.md` to match (FR-009)

## Phase 6: User Story 4 - Not-converging stop and budget still protect spend (P2)

**Goal**: Brake keeps working on shared records; fixed budget of 5; pause refusal; shared model/turn variables.

**Independent Test**: Reworded repeats don't trip the stop; new upheld findings each round do at the same threshold; budget spent gives hand-off.

- [x] T026 [P] [US4] Write failing tests in `.github/scripts/tests/test_convergence_shared_final.py`: repeats not counted, dismissed-reopened counts new, resolved-reopened and folded-then-still-open are recurrences, attribution rule reads same newly upheld/reopened set, round numbers count shared rounds only, re-arm/growth read `diff_lines`/`diff_fp` with fallback to "head moved" (FR-008)
- [x] T027 [P] [US4] Write failing tests in `.github/scripts/tests/test_final_budget_and_pause.py`: budget `pre-move + confirmed >= 5` gives hand-off and no agent; setting `WING_COMMANDER_SHARED_REVIEW_ROUND_BUDGET` to another value leaves a `final` round stopping at 5; pause by either switch refuses in `prepare` with no record and no budget change; gate switch does not stop a fix round; the scenario of 2 pre-move rounds shows budget 3 and 4 while round numbers are 1 and 2 (FR-011, FR-016)
- [x] T028 [US4] Make `wc_convergence` read shared round records for `final` PRs with the FR-008 counting rules and carry `diff_lines`/`diff_fp` into the final round record, measured by `wc_convergence`'s own functions, in `.github/scripts/wc_convergence.py` and `.github/scripts/wc_shared_review.py`
- [x] T029 [US4] Implement the single-sourced budget check (hand-off record, no agent run) used by `prepare`, the hand-off and the gate's re-selection, in `.github/scripts/wc_shared_review.py`, `.github/workflows/shared-pr-reviewer.yml` and `.github/workflows/lifecycle-review-gate.yml` (FR-011)
- [x] T030 [US4] Refuse `final` rounds in `prepare` while `WING_COMMANDER_LIFECYCLE_REVIEW_GATE_PAUSED` or `WING_COMMANDER_SHARED_REVIEWER_PAUSED` is set, naming the switch; the gate treats the PR as paused, in `.github/workflows/shared-pr-reviewer.yml`, `.github/workflows/wing-commander-shared-pr-reviewer.yml` and `.github/workflows/lifecycle-review-gate.yml` (FR-016)
- [x] T031 [US4] Point `final` rounds at the shared find/check model and turn variables (Sonnet, 40 turns) and remove every read of `WING_COMMANDER_LIFECYCLE_REVIEW_GATE_MODEL` from `.github/workflows/lifecycle-review-gate.yml`; amend the model and turn lines of `specs/062-lifecycle-review-gate/contracts/review-and-findings.md` (FR-017)

## Phase 7: Polish and cross-cutting

- [x] T032 [P] Update `docs/reference.md` and `docs/setup.md` for the fixed 5 budget versus `WING_COMMANDER_SHARED_REVIEW_ROUND_BUDGET`, runnable kinds, not-converging count, what each pause switch stops, the final round's model/turn limits and the retirement of `WING_COMMANDER_LIFECYCLE_REVIEW_GATE_MODEL` (FR-013, FR-017)
- [x] T033 Run the gates for the changed files by name via `python .github/scripts/run-local-gates.py <name>` (including `verify-lifecycle-gate-single-memory` and any docs/reference and comment-pointer gates) and fix failures
- [x] T034 Walk `specs/151-gate-shared-reviewer-memory/quickstart.md` against the seeded fixtures and correct any step that no longer matches

## Phase 8: Maintainer follow-up

- [ ] T035 [maintainer] After merge, re-drive one lifecycle final-PR review via `gh workflow run` on the wrapper that can dispatch it and record on the PR that the `final` round took the shared path (post-merge proof)
- [ ] T036 [maintainer] Count clean rounds among the first 10 final PRs reviewed after the move and record the result against SC-003

## Dependencies and execution order

- Phase 1 → Phase 2 → stories. US1 and US2 can proceed together after Phase 2 but both edit `wc_shared_review.py` (serialize T006/T008/T012-T016).
- US3 (T021, T022) depends on US1 and US2 working; US4 depends on T002, T003 and T028 on T022.
- T032-T034 last; T035-T036 after merge.

## Parallel opportunities

- T004, T005 together; T009, T010, T011 together; T019, T020, T023, T025 together; T026, T027 together.

## Implementation strategy

MVP = Phases 1-4 (US1 + US2): a final round with memory that can reach `clean`. Then US3 (remove old code, add gate), US4 (brake, budget, pause, variables), then docs and maintainer proof.

## Phase 9: Convergence

- [x] T037 Treat a final round that the shared reviewer refused in `prepare` because a pause switch was set after the gate's own pause check (no confirmed record at the head) as paused, not failed, in `.github/workflows/lifecycle-review-gate.yml` and `.github/scripts/wc_lifecycle_final_round.py`: post no error status and no marker, count nothing toward the budget, and add a test that fails without the change per FR-016 (partial)
- [x] T038 Drop the always-empty `folded_fingerprints`/`filed_fingerprints` ledger fields from the `review_gate` marker writer and its `write` CLI in `.github/scripts/wc_lifecycle_review_marker.py`, keep reading markers that still carry them, and update the marker fixtures and tests that pin the old shape per FR-009 (partial)

## Phase 10: Maintainer feedback (PR #1671)

- [x] T039 In the `review` job of `.github/workflows/lifecycle-review-gate.yml` and its `read_round` helper, reuse a confirmed round at the head only when it reached a verdict (`clean`, `findings`, `undetermined`); when the newest round at the head is `incomplete`, dispatch a new round. Add a test that fails on the current behaviour: `read_outputs(read_round([<incomplete round>], head))` must not return `found=true` with `parse-failed=true` (FR-005, FR-011)
- [x] T040 When the newest round at the head is `incomplete` and the 5-round budget is spent, make `read_round` return `budget-exhausted` so the PR is handed to a person, and add a test (FR-011)
- [x] T041 [P] State in `docs/reference.md` and in `specs/062-lifecycle-review-gate/contracts/lifecycle-review-gate-workflow.md` (job 6, which says a retryable round never counts) that an `incomplete` round uses one of the 5 rounds (FR-011)

## Phase 11: Maintainer feedback (PR #1671, MF-004)

- [x] T042 In `.github/scripts/wc_convergence.py`, leave `incomplete` rounds (agent job failed) out of the rows `shared_final_rounds` returns, and count only the remaining rounds toward the three the not-converging rules wait for. Add a test that fails on the current behaviour: a findings history of 4 → incomplete → 2 must not stop as `count-not-falling`, and must give the same result as the same history without the incomplete round (MF-004, FR-011)

## Phase 12: Maintainer feedback (PR #1671, MF-005)

- [x] T043 In `finalize_round` of `.github/scripts/wc_shared_review.py`, for kind `final`, read a `negative` purpose answer as `upheld` when every requirement the checking job named (in `unmet` / `cannot_meet_before_merge`) was moved to `deferred`, and add a note to the round record saying so. A `negative` answer that names no requirement stays `findings`. Add tests for both cases, the first failing on the current code (MF-005, FR-004, FR-005)

## Phase 13: Maintainer feedback (PR #1671, MF-006 to MF-008)

- [x] T044 In `.github/workflows/shared-pr-reviewer.yml`, run `wing-commander-metrics-summary` after the find agent and after the check agent, for every kind and also when the agent failed (`!cancelled()`), and upload each record under its own `metrics-record-...` artifact name, with `continue-on-error: true` so metrics never change a round's result (MF-006)
- [x] T045 Add `.github/workflows/shared-pr-reviewer.yml` to `sweep-workflow-paths` in `.github/workflows/wing-commander-metrics-persist.yml`; keep Gate 79 green and make sure the `SWEEP_ONLY` comment in `.github/scripts/verify-metrics-wrapper-trigger-drops-watchdog.py` matches (MF-007)
- [x] T046 Correct the `report` cost line ("Cost: in the shared reviewer's run") so it points at the cost that run now records, and run the `review-step-gating` skill on the steps T044 adds (MF-008)

## Phase 14: Maintainer feedback (PR #1671, MF-009)

- [x] T047 In `.github/workflows/wing-commander-metrics-persist.yml`, remove `.github/workflows/lifecycle-review-gate.yml` from `sweep-workflow-paths`, and correct the two comments (the `workflow_run` comment and the `sweep-workflow-paths` comment) that say it uploads a metrics record; keep Gate 79 green and re-run the gates that read those comments (MF-009, fixes #1670)

## Phase 15: Maintainer feedback (PR #1671, MF-010)

- [x] T048 In `test_fix_variable_does_not_move_the_final_budget` of `.github/scripts/tests/test_final_budget_and_pause.py`, pass each value (`"2"`, `"9"`, `"junk"`) to the place the budget is read (`sr.round_state([...], kind="final", budget=value)`) instead of looping over a call that never uses it, and assert the final budget stays 5, so a regression that makes `final` rounds honour `WING_COMMANDER_SHARED_REVIEW_ROUND_BUDGET` fails the test (MF-010, FR-011, fixes #1668)

## Review Gate Round 1 Findings

- [x] Review finding: dispose() skips filing out-of-scope findings on clean/undetermined/not-converging/budget-exhausted rounds

  dispose() returns early for those verdicts, and findings are only eligible in the round matching their F{round}- id prefix, so out-of-scope findings from such rounds are never filed.

  - .github/scripts/wc_lifecycle_final_round.py

  Detail: The old gate filed out-of-scope findings on clean rounds. No test covers a clean round carrying an open out-of-scope finding.

- [x] Review finding: MAX_FILED=3 cap drops overflow findings permanently under the per-round prefix rule

  The old fingerprint ledger re-filed the remainder next round; now findings past the third are never filed because only the round whose number prefixes their id may file them.

  - .github/scripts/wc_lifecycle_final_round.py

- [x] Review finding: shared_final_rounds applies the final tasks.md fold_checked set to every earlier round

  A finding can be counted as a recurrence one round early, which can trip the not-converging stop early.

  - .github/scripts/wc_lifecycle_final_round.py

- [x] Review finding: Gate review job dispatches a full shared-reviewer run even when the read step reports the budget spent

  The review job waits up to 150 minutes for a run that the read step already shows cannot proceed.

  - .github/workflows/lifecycle-review-gate.yml

- [x] Review finding: approval_view wraps only layout detection in try/except

  An unexpected exception in compute() or review_finding() fails the whole prepare step instead of producing the failing approval-point finding the docstring promises.

  - .github/scripts/wc_approval_point.py

## Phase 16: Convergence

- [x] T049 In job 5 (`disposition`) of `specs/062-lifecycle-review-gate/contracts/lifecycle-review-gate-workflow.md`, replace "files out-of-scope findings first raised this round" with the current rule: every outcome (clean, findings, undetermined, not-converging, budget-exhausted) files at most 3 open out-of-scope findings no earlier round filed, which ids earlier rounds filed is replayed from the confirmed records (`wc_lifecycle_final_round.to_file`), and the rest are filed by the next round; also say that recurrences read each round's fold state at that round's head per FR-012 (contradicts)
- [x] T050 In job 4 (`review`) of the same contract, state that when the read of an earlier round already reports `budget-exhausted` the shared reviewer is not dispatched and the PR goes to a person per FR-011 (partial)

## Review Gate Round 2 Findings

- [x] Review finding: fold_checked_at returns an empty set when an earlier round's head SHA is unreachable, so recurrences go uncounted

  After rebase.yml force-pushes the branch, earlier round heads are unreachable; _tasks_at returns None and fold_checked_at yields set(), so the recurrence not-converging stop never trips and nothing reports the missing signal.

  - .github/scripts/wc_lifecycle_final_round.py

  Detail: fold_checked_at/_tasks_at read tasks.md at each round's head_sha via git show; failures become an empty set with no warning.

- [x] Review finding: to_file replays earlier rounds as having filed their first MAX_FILED findings, so findings from a failed filing step ar…

  If an earlier round's disposition or filing step failed or never ran, its findings are still counted as filed on replay and the next round skips them.

  - .github/scripts/wc_lifecycle_final_round.py

  Detail: Filed state is inferred from round records instead of from existing wing-commander-lifecycle-review-finding markers.

- [x] Review finding: shared_final_rounds keeps a stale 'before' status for a finding absent from an intermediate round

  A finding open in round r, absent in r+1 and open again in r+2 is read as still open, so it counts as a repeat rather than a recurrence or new finding.

  - .github/scripts/wc_convergence.py

  Detail: before is only updated for ids present in findings or open_set.

- [x] Review finding: compute_verdict returns undetermined before the open in-scope check, hiding open unreachable in-scope findings

  When the purpose is unknown and an upheld in-scope finding is unreachable, the verdict is undetermined, the gate folds nothing, and the report does not name the open finding.

  - .github/scripts/wc_shared_review.py

  Detail: The undetermined return precedes the open in-scope check in the final branch.

- [x] Review finding: FOLD_LINE_RE reads only the new keyed fold form, so old-gate unkeyed fold tasks are ignored and duplicated

  Old-form '- [ ] Review finding: title' lines are not parsed, so the first shared round folds the same issues again under new ids.

  - .github/scripts/wc_lifecycle_final_round.py

  Detail: FOLD_LINE_RE matches only '- [ ] Review finding [KEY]'.

  Resolution: kept by design and documented at FOLD_LINE_RE. Mapping an unkeyed old-gate line to a shared id needs its title, which is the title-and-file identity FR-009 removes and the old findings FR-010 says are never read; a one-time re-fold under the shared id is the spec-consistent result.

- [x] Review finding: _tasks_at rejects a relative path whose first component starts with two dots

  rel.startswith('..') also matches names like '..hidden/tasks.md', which leaves fold state empty. The fix is rel == '..' or rel.startswith('..' + os.sep).

  - .github/scripts/wc_lifecycle_final_round.py

  Detail: Spec directory names that start with '..' are not expected, so this is practically unreachable.

## Review Gate Round 3 Findings

- [x] Review finding: evaluate_shared reads open_findings from an incomplete latest round

  `latest` is the highest-numbered record including incomplete rounds, while shared_final_rounds drops them, so a stop hand-off may list no or stale open findings.

  - .github/scripts/wc_convergence.py

  Detail: Rounds 1-2 reviewed, round 3 incomplete: open_findings comes from round 3's empty open_set.

- [x] Review finding: Not-converging stop ignored when all open findings are already pending fold

  `if to_fold and decision.get("stop")` skips the stop when to_fold is empty, so outcome is findings and another round is spent instead of a hand-off.

  - .github/scripts/wc_lifecycle_final_round.py

  Detail: Round 3 trips the not-converging rules but every open key has an unchecked fold task.

- [ ] [maintainer] Review finding: review-until-clean skill cites deleted LIFECYCLE_REVIEW_ROUND_BUDGET env

  The doc points at the workflow variable this PR removes; the budget is now wc_shared_review.FINAL_BUDGET. The file is under .claude/, so it needs owner approval to edit.

  Tracked by #1676; not edited in this PR.

  - .claude/skills/review-until-clean/SKILL.md

- [x] Review finding: Stale comment in lifecycle-review-gate.yml about metrics-record artifacts

  A comment above the unchanged job still says the gate has metrics-record artifacts, but this PR removes the gate's metrics upload. Comments here are load-bearing for gates.

  - .github/workflows/lifecycle-review-gate.yml

- [x] Review finding: shared-pr-reviewer release summary always says paused by the env variable

  The release step's summary now always reads `paused by WING_COMMANDER_SHARED_REVIEWER_PAUSED`, while the Python guard reports plain `paused` for fix PRs, so one pause is worded two ways.

  - .github/workflows/shared-pr-reviewer.yml

## Phase 17: Maintainer feedback (PR #1671, round 4 finding 1)

- [x] T051 Add one helper that returns the newest final round that reached a verdict, skipping `incomplete` rounds. Use it in `_disposition()` in `.github/scripts/wc_lifecycle_final_round.py` and in `evaluate_shared()` in `.github/scripts/wc_convergence.py`, so the budget hand-off reads `findings-open` from that round and not from the newest confirmed round (PR #1671, round 4 finding 1; FR-011)
- [x] T052 Add a test where the newest confirmed round is `incomplete` and an earlier round has open findings. Assert that the budget hand-off reports the earlier round's open count, not 0. The test must fail on c55aead1 (PR #1671, round 4 finding 1)

## Phase 18: Maintainer feedback (PR #1671, round 4 finding 4)

- [x] T053 In `shared_final_rounds()` in `.github/scripts/wc_convergence.py`, keep only the newest record of each round number, following the rule `latest_round()` in `.github/scripts/wc_shared_review.py` documents, so two records of round 1 come back as one round 1 and not as rounds 1 and 2 (PR #1671, round 4 finding 4; FR-008)
- [x] T054 Apply the same newest-per-round-number rule in `final_budget_used()` in `.github/scripts/wc_shared_review.py`, so one re-run does not use two of the 5 rounds (`FINAL_BUDGET`) (PR #1671, round 4 finding 4; FR-011)
- [x] T055 Add tests with two confirmed records of the same round number. Assert that `shared_final_rounds()` returns one row for that round, taken from the newer record, and that `final_budget_used()` counts it once. Both tests must fail on c55aead1 (PR #1671, round 4 finding 4)

## Phase 19: Maintainer feedback (PR #1671, MF-3)

- [x] T056 In this `tasks.md`, add `[maintainer]` to the existing unchecked task "Review finding: review-until-clean skill cites deleted LIFECYCLE_REVIEW_ROUND_BUDGET env" (Review Gate Round 3 Findings), and add a line to it saying that #1676 tracks it. Do not edit `.claude/skills/review-until-clean/SKILL.md` in this PR (PR #1671, MF-3)

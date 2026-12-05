# Tasks: Readiness and the Merge Audit Read Only Evidence for the Exact Head

**Input**: `specs/144-exact-head-evidence/` (plan.md, spec.md, research.md, data-model.md, contracts/exact-head-evidence.md, quickstart.md)

**Tests**: Required by FR-012: each of #1473, #1459, #1471, #1495 gets at least one automated check that fails before the change and passes after. Tests are `verify-*.py` gate scripts with JSON fixtures under `.github/scripts/fixtures/`. Run only the gates for changed files, by name: `python .github/scripts/run-local-gates.py <name>`.

**Constraints**: do not change `.github/workflows/lint-workflows.yml` (FR-005); shared logic keeps one home (no board-only copy of the gate-suite reader); workflow comments are load-bearing, so treat comment edits as code edits; public repo, no private names.

## Format: `[ID] [P?] [Story] Description`

## Phase 1: Setup

- [X] T001 Read `specs/144-exact-head-evidence/research.md` (D1–D8) and `contracts/exact-head-evidence.md`, then locate the touched symbols in `.github/scripts/board_readiness.py` (`evaluate_from_snapshot`, `CONDITIONS`, `_gate_suite_green`, `gate_suite_green`), `.github/scripts/board_item_marker.py` (`last_converged_review_head`, marker builder), `.github/scripts/board_eligibility.py` (clause 0.5a) and `.github/scripts/wc_merge_evidence.py` (review condition); note the line anchors in the PR description only.

---

## Phase 2: Foundational (blocks all stories)

- [X] T002 Add shared fixture helpers/skeletons for a PR snapshot with a given `headRefOid`, a check rollup with `lint` entries in chosen states (SUCCESS, FAILURE, CANCELLED, SKIPPED, pending), and a comment list carrying converged-review markers for a chosen head, in `.github/scripts/fixtures/` (new files named `exact-head-*.json`), for reuse by every story's gate cases.

**Checkpoint**: fixtures ready; stories can proceed.

---

## Phase 3: User Story 1 - A push after the last converged review is never reported ready (P1) 🎯 MVP

**Goal**: readiness and the audit count only a review that covered the exact judged head (FR-001, FR-002, FR-003, FR-010, FR-011).

**Independent Test**: PR reviewed at head A, current head B: readiness is not-ready naming both heads and routes to review at round + 1; the audit of a merge whose `last_head` is B reports the review condition unmet.

- [X] T003 [US1] Extend `evaluate_from_snapshot` in `.github/scripts/board_readiness.py` with the `reviewed_head=None` parameter. Per contract C1 and data-model.md `Readiness decision` (`reviewed_head`, `reviewed_head_matches`, `unmet_class`, `unmet_reason`): add `reviewed_head_matches` to `CONDITIONS`, set `ready` false unless `reviewed_head` is a non-empty 40-hex string equal to `snapshot["headRefOid"]` (malformed or empty reads as none), use the reason text `the last converged review covered {reviewed|none found}, not head_sha {head}`, and return `unmet_class` `head-moved` when this is the only non-self-clearing unmet condition.
- [X] T004 [US1] Make the readiness callers pass the reviewed head: in `.github/scripts/board_readiness.py` (and its CLI/`main` entry) obtain `board_item_marker.last_converged_review_head(pr, comments, bot)` once and pass it into `evaluate_from_snapshot`, reading the head only once (FR-010, edge case "head moves while evaluating"). Depends on T003.
- [X] T005 [US1] In `.github/workflows/board-loop.yml` route a `head-moved` readiness result back to review at round + 1 (as resume clause 0.5b does), not to a hold; the reason is carried onto the PR comment. Depends on T004.
- [X] T006 [P] [US1] In `.github/scripts/wc_merge_evidence.py` make the `board-fix` review condition met only when `last_converged_review_head(...) == pr_info["last_head"]` (never the squash commit); no recorded review rounds is unmet with a stated reason; a malformed value is unreadable, never met (contract C3, FR-003, FR-011).
- [X] T007 [US1] Add cases to `.github/scripts/verify-board-readiness.py` and `.github/scripts/verify-merge-evidence.py` using the T002 fixtures: match reports ready; mismatch, absent and malformed reviewed head report not-ready with both heads named and `unmet_class` `head-moved`; audit mismatch and no-rounds report the review condition unmet. Confirm each fails on the pre-change code. Run `python .github/scripts/run-local-gates.py board-readiness merge-evidence`. Depends on T003, T006.

**Checkpoint**: US1 is the MVP; #1473 closed.

---

## Phase 4: User Story 2 - A skipped gate-suite aggregate is not read as green (P1)

**Goal**: one shared reader stops reading a SKIPPED `lint` aggregate as green for every caller (FR-004, FR-005).

**Independent Test**: a rollup whose only `lint` entry is SKIPPED is not green through board readiness, the audit, `lifecycle_readiness` and `lifecycle_merge_preconditions`; a SKIPPED entry beside a real success is passed over.

- [X] T008 [US2] Change `_gate_suite_green` / `gate_suite_green` in `.github/scripts/board_readiness.py` per contract C2 and data-model.md `Gate-suite aggregate result`: drop SKIPPED `lint` entries, read the remainder under `latest_per_check` (a later run never masks an earlier run's failure; entries `latest_per_check` sets aside do not count), green only when at least one entry remains and all are SUCCESS or NEUTRAL. A head with no `lint` entry at all but other units keeps `gate_suite_pending`. Do not edit `.github/workflows/lint-workflows.yml`.
- [X] T009 [P] [US2] Confirm by reading `.github/scripts/wc_merge_evidence.py`, `.github/scripts/lifecycle_readiness.py`, `.github/scripts/lifecycle_merge_preconditions.py` and the board merge path that each calls the shared reader and holds no copy that reads SKIPPED as green; if a copy exists, replace it with a call to the shared reader (one home). Add a "single home" assertion to `.github/scripts/verify-board-readiness.py` that fails if a second SKIPPED-as-green reading appears in these modules.
- [X] T010 [US2] Add cases (US2 scenarios 1–6 and 8) with T002 fixtures to `.github/scripts/verify-board-readiness.py`, `.github/scripts/verify-lifecycle-merge-preconditions.py` and `.github/scripts/verify-merge-evidence.py`: only-SKIPPED unmet; SKIPPED then success met; success then later SKIPPED met; failure/cancelled/pending kept entry unmet; failure in one run then success in a later run unmet; lifecycle merge gate and `lifecycle_readiness` unmet on only-SKIPPED and `gate_suite_pending` unchanged. Run `python .github/scripts/run-local-gates.py board-readiness lifecycle-merge-preconditions merge-evidence`. Depends on T008, T009.

**Checkpoint**: #1459 closed.

---

## Phase 5: User Story 3 - Review rounds stay bounded (P2)

**Goal**: a hard round cap before every loop-started review, converged or not (FR-006, FR-007, FR-014).

**Independent Test**: a PR whose rounds are all converged and whose round exceeds the budget gets no further loop-started review; it stalls with `board:stalled` and a recorded `budget-spent` hand-off; a directed review is not counted.

- [X] T011 [US3] In `.github/workflows/board-loop.yml`'s review job add the pre-review round-budget check (contract C4, data-model.md `Round budget state`): before every loop-started review, if `round > BOARD_LOOP_ROUND_BUDGET`, run no review, post the `budget-spent` stall comment and marker, and add `board:stalled`, regardless of prior convergence. Directed runs skip the check and write no marker that changes `round`. Put any new decision logic in an existing Python module (for example `.github/scripts/board_eligibility.py`) so the YAML carries only a call.
- [X] T012 [US3] Amend clause 0.5a in `specs/100-stalled-item-re-admission/contracts/resume-recovery.md` from "round + 1" to a fresh round budget, matching clause 2b, and update the matching code path in `.github/scripts/board_eligibility.py` so a person's removal of `board:stalled` from a not-ready handover whose head moved starts a fresh budget (FR-007).
- [X] T013 [US3] Add cases to `.github/scripts/verify-board-loop-resume-gating.py` using T002 fixtures: converged round past budget stalls (fails before T011); under budget proceeds; directed review neither checked nor counted; clause 0.5a resume yields a fresh budget; clause 2b unchanged. Run `python .github/scripts/run-local-gates.py board-loop-resume-gating`. Depends on T011, T012.

**Checkpoint**: #1471 closed.

---

## Phase 6: User Story 4 - A durable not-ready hold is cleared only by an allowed actor for the exact head (P2)

**Goal**: no readiness-step marker drops an unresolved durable not-ready record; resolutions are recorded with actor and head (FR-008, FR-009).

**Independent Test**: under a durable hold, a converged directed review writes a marker carrying `nr_head_sha`, `nr_class`, `nr_count` unchanged; moving the head or a person's `board:stalled` removal resolves it and records `nr_cleared_head_sha` and `nr_cleared_by`.

- [X] T014 [US4] Change the marker builder in `.github/scripts/board_item_marker.py` per contract C5 and data-model.md `Durable not-ready record`: carry `nr_head_sha`, `nr_class`, `nr_count` unchanged whenever an unresolved durable record exists, for every readiness-step marker write including the directed converged path; clear only `self-clearing` records on a directed review; add `nr_cleared_head_sha` and `nr_cleared_by` (actor login) recorded when a hold resolves, and keep a clearing for head A from covering a record later made for head B.
- [X] T015 [US4] Wire the actor into hold resolution: in `.github/scripts/board_eligibility.py` and the `.github/workflows/board-loop.yml` resume step take the person identity from the `board:stalled` label-event actor (never comment text; bot actors do not count), lift the hold when the live head differs from `nr_head_sha` (`not_ready_head_moved`, including a non-descendant force-push), and pass actor and head to the marker builder. Depends on T014.
- [X] T016 [US4] Add cases to `.github/scripts/verify-board-readiness.py` and `.github/scripts/verify-board-loop-resume-gating.py` (and a marker round-trip case if `verify-board-item-marker.py` exists): directed converged review under a durable hold carries the three `nr_*` fields; self-clearing record cleared; head moved and person clear each record `nr_cleared_head_sha` and `nr_cleared_by`; bot actor does not clear; clearing for A does not cover B. Confirm the first case fails before T014. Run the named gates. Depends on T014, T015.

**Checkpoint**: #1495 closed.

---

## Phase 7: Polish and cross-cutting

- [X] T017 [P] Update `docs/reference.md` entries for readiness (reviewed-head condition, `head-moved` routing), the gate-suite reader (SKIPPED passed over), the review round budget (hard cap, directed exempt, fresh budget on every resume) and the merge-evidence audit review condition (`last_head`), as `docs/reference.md` says which changes must update it.
- [X] T018 Run the gates for every file changed, by name (`python .github/scripts/run-local-gates.py <name>`), including the gates that byte-compare `.github/workflows/board-loop.yml` comments and the comment-pointer gate; fix any failure. Verify `git diff` shows no change to `.github/workflows/lint-workflows.yml`. Do not run the full suite; it runs after the agent step.
- [X] T019 Walk through `specs/144-exact-head-evidence/quickstart.md` against the new fixtures and confirm SC-001 (0 of 4 defect replays read ready/met) and SC-005 (re-audit of the existing corpus only moves met to unmet/unreadable) in `.github/scripts/verify-merge-evidence.py`.

---

## Phase 8: Maintainer follow-up

- [ ] T020 [maintainer] After merge, prove the board-loop change by re-driving one `board-loop.yml` run (`gh workflow run`) on a PR past its round budget and on a PR with a moved head, and record the evidence on the final PR (`prove-after-merge` skill).

---

## Dependencies and execution order

- Phase 1 → Phase 2 → stories → Phase 7 → Phase 8.
- US1 and US2 (both P1) are independent of each other after T002; both edit `.github/scripts/board_readiness.py` and `.github/scripts/verify-board-readiness.py`, so do T003/T004 before T008, or serialise edits to those files.
- US3 depends only on T002; US4 depends on T002 and shares `.github/scripts/board_eligibility.py` and `.github/workflows/board-loop.yml` with US3 (serialise T011/T012 before T015).
- T006 and T009 are [P] with the other tasks in their phase (different files).

## Parallel example

```text
After T002: T006 (wc_merge_evidence.py) and T009 (read-only audit of callers) run alongside T003.
```

## Implementation strategy

MVP is Phase 1–3 (US1, #1473): stops the loop reporting ready for an unreviewed head. Then US2 (also P1, the silent false-green), US3, US4. Each story ships its own failing-before test, so stories can land incrementally.

## Review Gate Round 1 Findings

- [X] Review finding: Readiness reads PR comments, but converged-review verdict is on the lifecycle issue

  board-loop.yml fetches issues/$PR_NUMBER/comments for last_converged_review_head, so the reviewed head is never found and every PR reads as head-moved.

  - .github/workflows/board-loop.yml

  Detail: Verdict comment is posted via gh issue comment $ISSUE_NUMBER; reviewed_head always None.

- [X] Review finding: head-moved not-ready class goes through ordinary not-ready path, never routed back to review

  The marker records the live head as nr_head_sha and nr_count reaches 3, applying board:stalled with no review re-run, contrary to the comment.

  - .github/workflows/board-loop.yml

  Detail: not_report_head_moved is false on the next run because nr_head_sha equals the live head.

- [X] Review finding: hold_cleared_by attributes any stale unlabel event to a head-move clearing

  It returns the latest person unlabel of board:stalled regardless of timing, and the readiness-marker branch also calls it, so unrelated people are recorded as nr_cleared_by.

  - .github/scripts/board_eligibility.py
  - .github/workflows/board-loop.yml

  Detail: Only consult events after the hold's own marker and only in the stalled/0.5a branch.

- [X] Review finding: Budget-stall resume step reads BOARD_LOOP_ROUND_BUDGET from env; unset reads as over budget

  If the variable is missing from the step env, review_over_budget returns True and every loop-started review stalls.

  - .github/workflows/board-loop.yml

- [X] Review finding: Budget-stall marker is posted without --pr, so resume cannot find the PR

  The stalled marker carries no PR, so after board:stalled is removed the fresh round budget is lost and the item may be re-triaged.

  - .github/workflows/board-loop.yml

- [X] Review finding: Merge-precondition test uses unparenthesized 'A and B or C and D' for the skipped-lint check

  The assertion can pass on an unrelated refusal reason, so it does not prove the skipped lint aggregate is the cause.

  - .github/scripts/verify-lifecycle-merge-preconditions.py

## Review Gate Round 2 Findings

- [X] Review finding: head-moved readiness marker not in NOT_READY_CLASSES; item skipped by select and never routed to review

  Readiness writes nr_class=head-moved but board_eligibility NOT_READY_CLASSES is only {self-clearing, durable}, so the marker does not parse and select passes the item over every run.

  - .github/scripts/board_eligibility.py

  Detail: A PR pushed after the last converged review gets a head-moved marker. select reports the record does not parse and skips it, so the resume clause for HEAD_MOVED_CLASS is never reached.

- [X] Review finding: Budget-spent stall marker rendered without --pr/--branch, so resume cannot find the PR

  board_item_marker.py --step stalled is called with no --pr, though a round 1 finding about this is ticked done in tasks.md; after board:stalled is removed, resume cannot locate the PR.

  - .github/workflows/board-loop.yml

  Detail: Clause 0.5a/2b finds no recorded PR, so the item falls to triage and may open a duplicate fix, or the fresh budget is lost.

- [X] Review finding: hold_cleared_by credits a stale board:stalled unlabel event not tied to this hold

  The latest person unlabel event on the whole issue is used, with no check that it came after the hold's own marker, so nr_cleared_by can name someone who never judged this head.

  - .github/workflows/board-loop.yml

  Detail: Filter events to those newer than the stalled marker's created_at and pass that cutoff in.

- [X] Review finding: head-moved path still advances nr_count, so the handover threshold can be reached early

  The head-moved path increments nr_count and records the live head as nr_head_sha, and the handover_due=false test is a bare && chain whose result is unchecked.

  - .github/workflows/board-loop.yml

  Detail: Do not advance nr_count for head-moved, or reset it when the item is routed to review.

- [X] Review finding: _gate_suite_green applies latest_per_check before dropping SKIPPED, so a later SKIPPED re-run hides a SUCCESS

  The research (D3) and the contract say to filter SKIPPED lint entries first; the code runs latest_per_check first, so a newer SKIPPED entry for the same check key supersedes an earlier SUCCESS.

  - .github/scripts/board_readiness.py

  Detail: The success-then-skipped fixture passes only because its entries sit in different runs.

- [X] Review finding: Directed-review hold carry falls through to NR_CLEARED_* branch when comments file is empty or missing

  The carry branch is chosen only by `-s board-directed-issue-comments.json`; with an empty file or a failed fetch, elif drops to the NR_CLEARED_* branch, which has no select outputs on a directed run.

  - .github/workflows/board-loop.yml

  Detail: The readiness marker is then written with no nr_* fields, which is the #1495 failure.

- [X] Review finding: _HEX40_RE accepts 7-39 char abbreviated SHAs although the contract says 40 hex

  The pattern is {7,40}, so a truncated reviewed head counts as a candidate; the fixtures use short heads, which hide this.

  - .github/scripts/board_readiness.py

  Detail: Require 40 hex and use full-length SHAs in the fixtures.

## Review Gate Round 3 Findings

- [X] Review finding: Directed converged review can silently drop a durable not-ready hold (carried_not_ready reads only newest marker)

  Missing comments file becomes '[]' and only the newest loop marker is read, so a durable nr_* record in an older readiness marker is not carried and the item reads as unheld.

  - .github/workflows/board-loop.yml

  Detail: carried_not_ready should scan back to the newest marker holding nr_* and fail rather than substitute '[]'.

- [X] Review finding: Hold clearing (cleared head/actor) recorded only when resumed review converges

  If the resumed review stalls, finds issues or is inconclusive, nr_cleared_* is never written, so a later directed review re-carries an already-lifted hold.

  - .github/workflows/board-loop.yml

  Detail: Record clearing on whichever review outcome marker comes first, or at resume time.

- [X] Review finding: hold_cleared_by uses strict created_at ordering; same-second label/unlabel misattributed as head-moved

  A person's unlabel in the same second as the labeled event yields no match, so nr_cleared_by is head-moved.

  - .github/scripts/board_eligibility.py

  Detail: Order by event position/id or use >=.

- [X] Review finding: Head-moved routing is a bare && chain; non-numeric NR_COUNT errors before override

  Use an explicit if for head-moved and skip the python call for that class.

  - .github/workflows/board-loop.yml

- [X] Review finding: _gate_suite_green drops all SKIPPED entries, so an old lint FAILURE can persist as latest

  SKIPPED filter applies to the whole rollup before latest_per_check, not only lint entries.

  - .github/scripts/board_readiness.py

  Detail: Apply the SKIPPED filter only to entries that pass the lint/gate-suite filter.

- [X] Review finding: Budget-stall marker carries no --round or nr_* fields, so resume has no round to continue from

  Pass --round to the stalled marker so resume clauses can handle it after label removal.

  - .github/workflows/board-loop.yml

## Review Gate Round 5 Findings

- [X] Review finding: Skipped-only lint aggregate makes a PR permanently not-ready

  _gate_suite_green drops SKIPPED lint entries and then requires at least one remaining, so a PR whose only lint entry is SKIPPED with all shards green becomes durable not-ready.

  - .github/scripts/board_readiness.py

  Detail: A rollup with lint=SKIPPED and all shards green used to give gate_suite_green true. It now gives false while checks_green is true, so the merge gate and audit refuse the PR until the head moves.

- [X] Review finding: Stall-past-round-budget step has no loop pause or stand-down gate

  The step is gated only on budget-spent == 'true', so it adds board:stalled and comments even when the board loop is paused.

  - .github/workflows/board-loop.yml

  Detail: With WING_COMMANDER_BOARD_LOOP_PAUSED=true, if the resume step still resolves step=review with budget-spent=true, the step mutates labels and comments while the loop is meant to be inert.

- [X] Review finding: Failed events API call is indistinguishable from an empty event list

  The `|| echo '[]'` fallback fires only under pipefail; otherwise a gh failure leaves an empty file that parses as [] and records head-moved for a hold a person lifted.

  - .github/workflows/board-loop.yml

  Detail: On a 5xx from the events API, hold_cleared_by returns head-moved, so the marker records nr_cleared_by=head-moved for a hold a person lifted. This is a silent mis-attribution. Check that pipefail is on in this step, or use an explicit if ! gh api form.

- [X] Review finding: Head-moved unmet reason is garbled when no converged review exists

  The reason reads 'covered none found, not head_sha X' for the none case, and it feeds the not-ready dedup comparison and the posted report.

  - .github/scripts/board_readiness.py

  Detail: Render 'no converged review found for head_sha X' for the none case and update the fixtures that assert the old text. Changing the wording later also changes the dedup key.

- [X] Review finding: carried_not_ready scan may re-carry a stalled handover marker as a durable hold

  The scan takes the newest marker of any step carrying nr_head_sha, then reads only nr_class == 'durable'. A stalled marker could be re-carried when a person lifted the label at an unmoved head.

  - .github/scripts/board_item_marker.py

  Detail: Confirm that a stalled handover marker carries nr_class and the same hold semantics. Add a test for a stalled handover marker followed by label removal at an unmoved head.

- [X] Review finding: Head-moved not-ready branch skips the count and handover, leaving only the round budget as a bound

  A head that never matches a converged review re-reviews each tick, at one full round of agent spend each, until the round budget stalls it. The stall then looks like a budget stall, not a readiness mismatch.

  - .github/workflows/board-loop.yml

  Detail: If last_converged_review_head keeps returning None, for example from a verdict regex mismatch or wrong pagination, up to 5 rounds are spent. Record the head-moved cause in the budget-stall comment, or count consecutive head-moved outcomes toward a handover.

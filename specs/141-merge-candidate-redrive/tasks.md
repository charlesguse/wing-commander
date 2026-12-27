# Tasks: After Each Merge, Re-drive One Run and Record It as a Candidate Proof

**Input**: Design documents from `specs/141-merge-candidate-redrive/` (plan.md, spec.md, research.md, data-model.md, contracts/, quickstart.md)

**Tests**: The spec requires checked-in fixtures and a gate (SC-006, SC-007), so fixture and gate tasks are included. Each fix carries a case that fails without it.

**Organization**: Tasks are grouped by user story. All paths are relative to the repository root. Gate runs: run only the gates for the files you changed, by name (`python .github/scripts/run-local-gates.py <name>`); the full suite runs after the agent step.

## Format: `[ID] [P?] [Story] Description`

## Phase 1: Setup

- [X] T001 Read `.github/scripts/board_prove.py` (`actions_only`, `reaching_workflows`, `redrive_target`, `is_safe_redrive_target`, `OUTCOME_REASONS`) and `.github/actions/wing-commander-dispatch-and-wait` to confirm the reuse points named in plan.md; note them in a comment header of the new `.github/scripts/merge_redrive.py`
- [X] T002 [P] Create the fixture directory `.github/scripts/tests/merge-redrive/` with a README-free first fixture `needs-run-dispatchable.json` (SC-007)

---

## Phase 2: Foundational (Blocking Prerequisites)

**Purpose**: The shared rules every story reads. No story starts before these.

- [X] T003 Add the single "who drives this merge" rule (`merge_driver`: `board-loop` | `merge-redrive`) to `.github/scripts/board_prove.py`, consulted by both mechanisms (FR-003, research D-rule); add the new outcome reasons `paused`, `agent-bearing`, `not-dispatchable-unattended` next to `OUTCOME_REASONS`
- [X] T004 Create `.github/scripts/merge_redrive.py` with the marker builder/parser per `contracts/record-markers.md` (`<!-- wing-commander:merge-redrive: {"kind": …, "reason": …, "run": …} -->`) and `attempt_status(outcome)` per `data-model.md` (Attempt status): `success`/`failure` → candidate, every other reason → set-apart
- [X] T005 Add to `.github/scripts/merge_redrive.py` the dispatchable-set narrowing (Dispatchable set in `data-model.md`): start from `is_safe_redrive_target`, drop `board-loop.yml`, paused wrappers (kill-switch variable per wrapper) and agent-bearing wrappers (any job passing a model credential to the agent action, applied by deterministic code, FR-006), keeping the drop reason per workflow (FR-002, FR-005, FR-006)

**Checkpoint**: Shared decision logic exists; stories can begin.

---

## Phase 3: User Story 1 - A merge that needs a run gets one dispatched and a candidate recorded (P1) 🎯 MVP

**Goal**: One run dispatched per qualifying merge; a candidate record posted when it finishes success or failure.

**Independent Test**: Fixture merge reaching a dispatchable wrapper yields one dispatch decision and, for a finished run, one candidate body that says "candidate" and never "proven"; a docs-only merge yields nothing.

- [X] T006 [P] [US1] Add fixtures `candidate-success.json`, `candidate-failure.json`, `candidate-run-sha-differs.json`, `needs-no-run.json` in `.github/scripts/tests/merge-redrive/` (US1 scenarios 1–4)
- [X] T007 [US1] Implement in `.github/scripts/merge_redrive.py` the decision function (order of decisions in `contracts/merge-redrive-step.md`: merged PR, driver, `actions_only`, existing marker, narrow, `redrive_target`) returning a plain decision object (FR-001, FR-002)
- [X] T008 [US1] Implement in `.github/scripts/merge_redrive.py` the candidate record body (run link, workflow, conclusion, run commit, flag when it differs from the merge commit, wording "candidate, not a proof", no verdict; FR-007, FR-009) and the outcome classer (success/failure → candidate, else set-apart with the board loop's reason; FR-008)
- [X] T009 [US1] Create `.github/workflows/wing-commander-merge-redrive.yml`: `push` to the default branch, workflow default permissions `contents: read`, `actions: read`, `pull-requests: read`; a read-only `decide` job that calls `merge_redrive.py` and exposes outputs; a single `redrive` job that dispatches through the `wing-commander-dispatch-and-wait` composite with a bounded wait (research D5) and posts one comment (create, edit in place) with `GITHUB_TOKEN` (FR-002, FR-007, FR-016)
- [X] T010 [US1] Add a CLI entry to `.github/scripts/merge_redrive.py` used by the workflow's run steps so the workflow carries no decision logic or comment prose of its own (single home)

**Checkpoint**: US1 works alone; this is the MVP.

---

## Phase 4: User Story 2 - Where nothing can be dispatched, the PR says so (P1)

**Goal**: One set-apart notice with the reason when nothing can be dispatched.

**Independent Test**: Fixtures for event-only, no-reaching, all-paused, agent-bearing-only and board-loop-only merges each produce no dispatch and one notice with the named reason; an unpaused eligible wrapper is still dispatched when another is paused.

- [X] T011 [P] [US2] Add fixtures `nothing-reaches.json`, `event-only.json`, `all-paused.json`, `paused-and-eligible.json`, `agent-bearing-only.json`, `board-loop-only.json` in `.github/scripts/tests/merge-redrive/` (US2 scenarios 1–5, SC-007)
- [X] T012 [US2] Implement the set-apart notice body in `.github/scripts/merge_redrive.py`: reason, reaching workflows, "the proof stays manual", no verdict; reason selection per FR-005 (`paused` only when every otherwise dispatchable wrapper is paused; `agent-bearing` likewise; `not-dispatchable-unattended` when only `board-loop.yml` reaches)
- [X] T013 [US2] Wire the notice path (no dispatch, one comment) and the notices for never-started, displaced, uncorrelated, unfinished and other-conclusion runs into the `redrive` job of `.github/workflows/wing-commander-merge-redrive.yml` (FR-008)

---

## Phase 5: User Story 3 - The proof list shows candidates and set-apart attempts (P2)

**Goal**: Proof list and Board status show attempt status and unconfirmed candidates.

**Independent Test**: A proof-list build over one candidate, one set-apart and one untried entry shows each with its own status and counts; names-only form keeps the one-word status.

- [X] T014 [P] [US3] Edit `.github/scripts/wc_proof_list.py`: ignore comments carrying the `merge-redrive` marker in the record rule (FR-009); read both this step's markers and the board loop's `prove`-step notices; add per-entry attempt status for states 4 and 5 and the three attempt-status counts, in full and names-only forms, named apart from the existing set-apart run count (FR-011); leave the five-state classification and read-only behaviour unchanged (FR-017)
- [X] T015 [P] [US3] Edit `.github/scripts/wc_board_status.py`: add the list "Candidate runs nobody has confirmed", oldest first, with PR, run and age, for candidates older than one day with no record comment under spec 124's rule (FR-012)
- [X] T016 [US3] Extend `.github/scripts/verify-proof-list.py` with attempt-status cases: candidate, set apart, none, board-loop-driven finished run as candidate, names-only form, and a candidate marker never counting as a proof (US3 scenarios 1–5, SC-003, SC-005)
- [X] T017 [US3] Update the live contract `specs/124-merge-proof-list/contracts/proof-list-report.md` to describe the per-entry attempt status and the three counts in both the full and names-only forms (FR-011)

---

## Phase 6: User Story 4 - One merge is driven once, whoever merged it (P2)

**Goal**: No merge is dispatched twice across mechanisms or re-runs.

**Independent Test**: A board-loop merge fixture yields no action from this step; a repeat of a handled merge yields no action.

- [X] T018 [P] [US4] Add fixtures `board-loop-driven.json` and `already-acted.json` in `.github/scripts/tests/merge-redrive/` (US4 scenarios 1–3)
- [X] T019 [US4] Make the board loop's `prove` step in `.github/scripts/board_prove.py` (and its caller in `.github/workflows/board-loop.yml` only if it holds its own copy of the rule) consult `merge_driver` and skip merges this step drives (FR-003, SC-002)
- [X] T020 [US4] Implement the idempotency check in `.github/scripts/merge_redrive.py` (an existing comment with this merge's marker, or a dispatch already claimed, stops the step; FR-004) and use a concurrency group per merge commit in `.github/workflows/wing-commander-merge-redrive.yml`

---

## Phase 7: User Story 5 - It is safe to leave running (P2)

**Goal**: Kill switch, default-branch-only, no pipeline run started by comments, least privilege.

**Independent Test**: Kill-switch, non-default ref fixtures yield no dispatch and no comment; permissions are write only on the one job.

- [X] T021 [P] [US5] Add fixtures `kill-switch-set.json` and `non-default-ref.json` in `.github/scripts/tests/merge-redrive/` (US5 scenarios 1–2, SC-007)
- [X] T022 [US5] In `.github/workflows/wing-commander-merge-redrive.yml` add the `WING_COMMANDER_MERGE_REDRIVE_PAUSED` guard (via the `wing-commander-watch-guard` composite as other watchers do) and the default-branch ref refusal before any dispatch or post (FR-013, FR-014); confirm `actions: write` and `pull-requests: write` appear only on the `redrive` job (FR-016) and no agent step exists (FR-015)
- [X] T023 [US5] Review `.github/workflows/wing-commander-merge-redrive.yml` against the `review-step-gating` skill (every `if:` and failing step) and, if the job gets a `container:` block, the `container-shell-safety` skill

---

## Phase 8: Polish & Cross-Cutting Concerns

- [X] T024 Create `.github/scripts/verify-merge-redrive.py`: run every fixture in `.github/scripts/tests/merge-redrive/` through `merge_redrive.py`, assert no dispatch/post where SC-007 says none, assert no body contains "proven"/"not proven" (SC-003), and fail when a copy of the shared rules (needs-a-run, reaching, pick, driver) reappears in a workflow or other script (SC-006); register it so `run-local-gates.py` picks it up and update any gate list/count the repository keeps
- [X] T025 [P] Edit `docs/reference.md`: list the new step with trigger, kill switch `WING_COMMANDER_MERGE_REDRIVE_PAUSED`, credential and what it posts, and correct the board loop prove-step and proof-list descriptions where this feature changes them (FR-018)
- [X] T026 Run the gates for the changed files by name (`python .github/scripts/run-local-gates.py verify-merge-redrive`, the proof-list gate, and the workflow-lint gates for the new workflow) and fix any failure; workflow comments are byte-compared by gates, so re-run after any comment edit
- [X] T027 Walk through `specs/141-merge-candidate-redrive/quickstart.md` against the fixtures and fix any mismatch between the quickstart and the built behaviour

---

## Phase 9: Maintainer follow-up

- [ ] T028 [maintainer] Create the repository variable `WING_COMMANDER_MERGE_REDRIVE_PAUSED` as needed (leave unset to run; set to pause) and confirm the repository allows `GITHUB_TOKEN` the two write scopes on the one job (FR-014, FR-016)
- [ ] T029 [maintainer] After merge, prove the step by re-driving one run: merge or replay a qualifying merge, confirm exactly one dispatch and one candidate record or notice on the PR, and confirm the record starts no pipeline run (use the `prove-after-merge` skill; SC-001, SC-004)

---

## Dependencies & Execution Order

- Phase 1 → Phase 2 (T003 → T004 → T005) block all stories.
- US1 (T006–T010) is the MVP. US2 builds on T007/T009 (T012, T013 extend them). US3 needs T004 (marker) only and can run in parallel with US1/US2. US4 needs T003 and T007. US5 needs T009.
- Polish (T024–T027) after the stories; the maintainer phase after merge.
- Same-file edits are not parallel: T007, T008, T010, T012, T020 all edit `merge_redrive.py`; T009, T013, T020, T022 all edit the workflow.

## Parallel Opportunities

- T006, T011, T018, T021 (fixtures, separate files) can be written together.
- T014 and T015 (different scripts) in parallel; T025 in parallel with gate work.

## Implementation Strategy

MVP is Phase 1–3 (US1): decide, dispatch one run, post a candidate record. Then US2 (notices) to close the P1 gap, then US3–US5 and the gate/docs polish. Gate-run guidance (keep gates green, run the changed files' gates) is process, not tasks.

## Phase 10: Convergence

- [X] T030 Drive `merge_redrive.gather_facts` against the repository's own `.github/workflows` tree in `.github/scripts/verify-merge-redrive.py` and assert it finds at least one dispatchable wrapper, excludes `board-loop.yml` from the kept set, and marks every wrapper that passes a model credential as agent-bearing (a scan that filters out everything must fail the gate) per FR-002, FR-006, SC-006 (partial)
- [X] T031 Make `merge_redrive.pick_merged_pr` and the `decide` job's pull-request lookup cover squash, merge-commit and rebase merges (a rebase merge's `merge_commit_sha` is not the pushed commit, so the step silently does nothing), with a case in `.github/scripts/verify-merge-redrive.py` that fails without it per FR-001 (partial)
- [X] T032 Make the paused-wrapper test in `merge_redrive.gather_facts` read the kill-switch variable of every workflow in the wrapper's reach, not only the wrapper's own text, with a case that fails without it per FR-005 (partial)

## Review Gate Round 1 Findings

- [X] Review finding: Proof list classes a prove-step notice as 'candidate' whenever it cites any actions run URL, ignoring its set-apart rea…

  A notice such as 'run did not finish ... <run url>' is read as a candidate, so Board status lists an unfinished or displaced run as an unconfirmed candidate.

  - .github/scripts/wc_proof_list.py

  Detail: The reason lookup only runs when no URL is present, and it matches by substring and defaults to 'unfinished'. Look for the outcome reason first, or read the structured marker field.

- [X] Review finding: is_agent_bearing fails open on YAML parse errors and misses `secrets: inherit`

  A reached workflow that PyYAML can't parse, or one that passes the credential under another name, is classed as not agent-bearing, so the wrapper can be dispatched and start an agent.

  - .github/scripts/merge_redrive.py

  Detail: Return True (fail closed) on a parse or read error, and test the `secrets: inherit` case. This touches FR-006 and FR-015.

- [X] Review finding: Claim comment stays 'unfinished' if dispatch fails, and the marker blocks any retry

  The claim is posted as set-apart/unfinished before dispatch. If dispatch fails, the Record step never runs, so the PR keeps a wrong claim.

  - .github/workflows/wing-commander-merge-redrive.yml

  Detail: Add an `if: failure()` step that edits the claim to 'not-started', or reword the claim body.

- [X] Review finding: classify_outcome words every non-success conclusion except the synthetic timeout as 'cancelled or skipped'

  Conclusions such as timed_out, startup_failure and an empty conclusion are reported as displaced, so the notice gives the wrong reason.

  - .github/scripts/merge_redrive.py

  Detail: Map timed_out to unfinished, and give an empty conclusion its own reason.

- [X] Review finding: Redrive job grants issues: write, but the contract and the docs/reference.md row name only actions and pull-requests

  The live contract and the reference row understate the job's privileges.

  - .github/workflows/wing-commander-merge-redrive.yml
  - docs/reference.md

  Detail: Update the contract and the reference row, or drop the permission.

- [X] Review finding: decide and redrive check out the default branch tip, not github.sha

  The reach graph is computed from whatever main is at run time, so with concurrent merges it can describe a different tree than the merge being decided.

  - .github/workflows/wing-commander-merge-redrive.yml

  Detail: Check out github.sha in decide, and still dispatch against the default branch.

- [X] Review finding: pick_merged_pr falls back to the only listed merged PR, which can attribute a direct push to an old PR

  commits/SHA/pulls also lists PRs that merely contain the commit, so a direct push can be matched to an unrelated merged PR.

  - .github/scripts/merge_redrive.py

  Detail: For the fallback, require base.ref to be the default branch and merged_at to be near the push.

- [X] Review finding: proof_list_block appends an uncapped candidate list after the section was sized to fit

  The extra text can push both the full and names-only forms past the limit, so Board status shows 'too large' instead of the list.

  - .github/scripts/wc_board_status.py

  Detail: Cap the candidate rows, or append the list only to the form that still fits.

## Review Gate Round 2 Findings

- [X] Review finding: Claim marked not-started when dispatch step fails after the run already started

  The 'Mark the claim not started' step fires on any dispatch failure, even when the composite failed during correlation or wait after gh workflow run had started a run.

  - .github/workflows/wing-commander-merge-redrive.yml

  Detail: Condition on dispatch-rejected == 'true' or no correlated run instead of steps.dispatch.outcome == 'failure'.

- [X] Review finding: Idempotency marker check runs outside the redrive concurrency group

  The already-acted check is in the decide job, so two overlapping runs for one merge can both pass it and then post two claims and dispatch twice.

  - .github/workflows/wing-commander-merge-redrive.yml

  Detail: Re-check the marker at the start of redrive, or put decide in the same concurrency group.

- [X] Review finding: proof_list_block can push the Board status body over the issue size limit

  The candidate list is appended after assemble_report has sized the report, so even the names-only fallback form can exceed the limit.

  - .github/scripts/wc_board_status.py

  Detail: Measure the combined text against the limit and drop the list or rows when it does not fit.

- [X] Review finding: pause_vars regex matches comments and unrelated files, which can falsely mark wrappers paused

  The kill-switch regex scans the raw text of every file in a wrapper's reach, comments included.

  - .github/scripts/merge_redrive.py

  Detail: Parse the YAML and match only in if: and expression values, or skip comment lines.

- [X] Review finding: Prove notice reason classified by substring search over the whole body

  Any prose containing 'unfinished', 'displaced' or 'not-started' flips a notice for a finished run from candidate to set-apart.

  - .github/scripts/wc_proof_list.py

  Detail: Read the structured reason, or match only the known outcome phrases.

- [X] Review finding: has_marker accepts a marker from any commenter, so anyone can suppress the re-drive

  A marker pasted by any user counts as already-acted, and a claim left by a killed job blocks retries.

  - .github/scripts/merge_redrive.py

  Detail: Require the comment author to be github-actions[bot] by passing user.login through the facts.

- [X] Review finding: classify_outcome gives 'cancelled or skipped' wording to startup_failure and other conclusions

  Conclusions other than success, failure, timeout or empty all map to displaced, whose text is wrong for startup_failure, action_required, neutral and stale.

  - .github/scripts/merge_redrive.py

  Detail: Map those conclusions to their own reasons, or give displaced neutral text.

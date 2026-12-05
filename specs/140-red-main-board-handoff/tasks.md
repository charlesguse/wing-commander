# Tasks: Hand a red default branch to the board loop at once

**Input**: `specs/140-red-main-board-handoff/` (plan.md, spec.md, data-model.md, contracts/red-main-handoff.md, research.md, quickstart.md)

**Tests**: Fixture tests are required by FR-015 (every decision has a failure-branch fixture). Fixtures live under `.github/scripts/tests/red-main-handoff/<case>/` (and `board-eligibility/in-flight/<case>/` for select).

**Format**: `- [ ] [ID] [P?] [Story] Description with file path`

Run only the gates for files you changed, by name (`python .github/scripts/run-local-gates.py <name>`); the full suite runs after the agent step. A change touching `if:`, `continue-on-error:` or a failing step in a workflow also needs the `review-step-gating` skill; a `container:` block needs `container-shell-safety`. Shared logic has one home: the decision logic lives only in `red_main_handoff.py`.

## Phase 1: Setup

- [x] T001 Create the `red-main` label definition and fixture directory skeleton `.github/scripts/tests/red-main-handoff/` with a README-free case layout matching existing `board-eligibility` fixture conventions (inspect `.github/scripts/tests/board-eligibility/in-flight/` for the layout)
- [x] T002 Identify the gate-suite workflow's exact display name and the filename of the label-registration list (if any) in `.github/workflows/`, and record both as constants for use in T005 and T008

## Phase 2: Foundational

- [x] T003 Implement `decide(run) -> action` in `.github/scripts/red_main_handoff.py` per the table in `specs/140-red-main-board-handoff/data-model.md` ("Suite run"); actions: ignore, rerun, passed-on-rerun, confirmed-red (FR-001..FR-004)
- [x] T004 [P] Implement `gates_from_jobs(jobs)` (never empty; non-gate failed steps named `step:<job> / <step>`), `suspects(head, last_green_head, commits)`, `render(body_state)` and `merge(open_body, new_state)` (set-union of gates, runs, suspects) in `.github/scripts/red_main_handoff.py` per `specs/140-red-main-board-handoff/data-model.md` ("Red-default-branch item") (FR-005, FR-006, FR-012)

**Checkpoint**: decision script importable; user stories can proceed.

## Phase 3: User Story 1 - Confirmed red becomes one item, worked first (P1) 🎯 MVP

**Goal**: A confirmed-red main run files/updates the single `red-main` issue, dispatches the board loop, and `select()` ranks it first.

**Independent Test**: replay a recorded red run: one item filed with gate, run link and suspect; dispatch made; `select()` picks it over an eligible backlog line.

- [x] T005 [US1] Create composite `.github/actions/red-main-handoff/action.yml` holding all `gh` calls (rerun failed jobs, list jobs, find open `red-main` issue, create/edit issue, dispatch board loop) calling `red_main_handoff.py`; no agent step, minimum credentials (FR-007, FR-008)
- [x] T006 [US1] Create `.github/workflows/red-main-handoff.yml`: `workflow_run` on the suite (completed, main only), permissions `actions: write`, `issues: write`, `contents: read`, step summary stating exactly one of rerun / passed-on-rerun / filed / updated / updated-held / not-confirmed / ignored (FR-014); apply the `review-step-gating` skill to its `if:` guards
- [x] T007 [P] [US1] Add fixtures `file-new`, `non-gate-step-named`, `update-open` under `.github/scripts/tests/red-main-handoff/` and a test runner/verify script `.github/scripts/verify-red-main-handoff.py` that runs all fixtures (FR-005, FR-012, FR-015)
- [x] T008 [US1] Edit `.github/scripts/board_eligibility.py`: add `red_main_candidate()` and rank an open, eligible, unheld `red-main` issue directly after the in-flight candidate and before the oldest-first scan in `select()` (FR-009, FR-010)
- [x] T009 [P] [US1] Add `select-first` and `select-behind-in-flight` fixtures under `.github/scripts/tests/board-eligibility/in-flight/` (FR-010, FR-015)
- [x] T010 [US1] Edit `specs/061-marker-owned-in-flight/contracts/in-flight-detection.md` to name the red-main ranking as the one addition before the oldest-first fallback (FR-010)
- [x] T011 [US1] Ensure the board loop accepts the `red-main` label as a pipeline-applied authorization (not a backlog line) by checking the entry/authorization path in `.github/scripts/board_eligibility.py` and its callers; adjust only if needed (FR-009)

## Phase 4: User Story 2 - Transport failure starts no fix attempt (P1)

**Goal**: First-attempt failure that passes on re-run files nothing; re-run happens at most once.

**Independent Test**: fixtures `rerun-first-failure`, `pass-on-rerun`, `rerun-cannot-start`, `cancelled`, `non-main` produce the expected actions.

- [x] T012 [P] [US2] Add fixtures `rerun-first-failure`, `pass-on-rerun`, `rerun-cannot-start`, `cancelled`, `non-main` under `.github/scripts/tests/red-main-handoff/` (FR-001..FR-004, FR-015)
- [x] T013 [US2] Make the workflow/composite handle a failed re-run request as `not-confirmed` (no file, no dispatch) and ensure attempt >= 2 never triggers another re-run, in `.github/actions/red-main-handoff/action.yml` and `.github/scripts/red_main_handoff.py` (FR-002, FR-014)

## Phase 5: User Story 3 - Repeated red runs do not flood the board (P2)

**Goal**: One open item; later red runs update it; held item is updated but not dispatched; close-on-green.

**Independent Test**: two confirmed-red runs yield one open item naming both gates and runs; held item gets no dispatch.

- [x] T014 [US3] Implement open-item lookup and update path in `.github/actions/red-main-handoff/action.yml`: update the managed block via `merge()`, dispatch only when the item is not `board:stalled`, leave a held item held and say so in the update and summary (FR-007, FR-012, FR-014)
- [x] T015 [P] [US3] Add fixture `update-held-no-dispatch` under `.github/scripts/tests/red-main-handoff/` (FR-012, FR-015)
- [x] T016 [US3] Edit `.github/scripts/board_triage.py`: add the deterministic `red_main_green` close ground (latest main suite run green for every `gates:` entry; cites the run) (FR-011)
- [x] T017 [P] [US3] Add fixtures `close-on-green` and `no-close-when-one-red` under `.github/scripts/tests/` for triage and register them in the relevant verify script (FR-011, FR-015)
- [x] T018 [US3] Edit `specs/057-autonomous-board-loop/contracts/triage.md` to name the third close ground (FR-011)

## Phase 6: User Story 4 - Gate-weakening fix is held for a person (P2)

**Goal**: A fix that edits/removes/softens the failing gate is reviewed but not auto-merged.

**Independent Test**: weakening fixtures return `weakens: true`; merge step holds with `board:stalled`.

- [x] T019 [US4] Implement `.github/scripts/board_gate_weakening.py` returning `{weakens, reasons}` for changes to the failing gate's script, fixtures, waiver entry, or its suite-workflow step (delete, `if:`, `continue-on-error:`, changed args) (FR-013)
- [x] T020 [P] [US4] Add fixtures `weakening-script`, `weakening-fixture`, `weakening-waiver`, `weakening-step-delete`, `weakening-if`, `weakening-continue-on-error`, `weakening-args` under `.github/scripts/tests/red-main-handoff/` (FR-013, FR-015)
- [x] T021 [US4] Edit `.github/scripts/board_merge.py`: for a `red-main` item's fix PR, when `weakens` is true, finish review and apply the existing `board:stalled` hold instead of merging (FR-013)

## Phase 7: Polish

- [x] T022 [P] Update `docs/reference.md` with the new workflow, trigger, one-re-run limit, `red-main` label, close ground and merge hold; note no new switch (FR-016)
- [x] T023 Register `.github/scripts/verify-red-main-handoff.py` in the gate list the local runner and `lint-workflows.yml` derive from, and run the named gates for every changed file (`python .github/scripts/run-local-gates.py <name>`)
- [x] T024 Walk through `specs/140-red-main-board-handoff/quickstart.md` against the fixtures and fix any mismatch in code or live docs

## Phase 8: Maintainer follow-up

- [ ] T025 [maintainer] After merge, re-drive one default-branch suite run with a deliberately failing gate (via `gh workflow run` on a wrapper that can dispatch it) and record on the issue the evidence that the re-run, single `red-main` item, and board-loop dispatch happened (prove-after-merge)
- [ ] T026 [maintainer] Merge the final PR with a token holding the `workflow` scope, since it touches `.github/workflows/`

## Dependencies & Execution Order

- Phase 1 → Phase 2 → stories. US1 first (MVP); US2 depends on T003/T005/T006; US3 depends on T005 and T008; US4 is independent after Phase 2 but T021 touches the merge path of US1's item.
- T008 before T009; T016 before T017; T019 before T020/T021.
- Maintainer phase after everything merges.

## Parallel Opportunities

- T004 with T003 follow-up work; T007, T009, T012, T015, T017, T020, T022 are fixture/doc tasks in distinct files.

## Implementation Strategy

MVP = Phases 1-3 (US1) plus US2 (needed so flaky failures don't spend agent runs). Then US3, US4, polish. Each fixture covers a failure branch (FR-015).

## Phase 9: Convergence

- [x] T027 Feed `board_triage.check_red_main_green()` from `.github/workflows/board-loop.yml`'s triage "Decide the triage verdict" step: for an issue labelled `red-main`, read its `gates:` entries from the managed block (`red_main_handoff.parse`) and the latest completed default-branch suite run (url, conclusion, failed gates via `red_main_handoff.gates_from_jobs`) into `issue["red_main"]`, so the `red_main_green` ground can fire at runtime; apply `review-step-gating` to any `if:` touched (FR-011, partial)
- [x] T028 Wire the gate-weakening hold into `.github/workflows/board-loop.yml`'s merge job: compute `board_gate_weakening.weakens()` for a `red-main` item's fix PR, pass it to `board_merge.decide` as `weakens_gate`, and on `stall_hold` apply `board:stalled` and announce the hold instead of merging; apply `review-step-gating` to any `if:` touched (FR-013, partial)

## Review Gate Round 1 Findings

- [x] Review finding: decide() ignores timed_out/startup_failure suite runs on main

  decide() treats only conclusion==failure as red, though _FAILED also counts timed_out and startup_failure, so those runs are ignored.

  - .github/scripts/red_main_handoff.py

  Detail: A suite timeout on push to main yields ignore; no red-main item is filed.

- [x] Review finding: Weakened-gate check fails open when the label read errors

  The gh issue view label read warns and exits 0 with weakens:false on error, so a gate-weakening fix PR can merge without the hold.

  - .github/workflows/board-loop.yml

  Detail: Should write weakens:true (fail_closed) when labels are unreadable.

- [x] Review finding: Missing PR-file patch is treated as no change, so weakening goes undetected

  (.patch // "") turns an omitted patch (large file like lint-workflows.yml) into empty, so weakens:false.

  - .github/workflows/board-loop.yml

  Detail: Count a suite-workflow file with an absent patch as weakening.

- [x] Review finding: if:/continue-on-error: prefix test misses list-item form and is over-broad

  Lines like '- if: false' do not match the stripped prefix test, and any if: change in the file counts regardless of the failing step.

  - .github/scripts/board_gate_weakening.py

  Detail: Strip a leading '- ' and scope checks to the gate's step block.

- [x] Review finding: Removal of a step: gate or an edit that keeps the script filename is not flagged

  Step deletion and arg changes are detected only when the script filename appears in a removed line, so step: gates and neutered scripts pass.

  - .github/scripts/board_gate_weakening.py

  Detail: Treat removal of a '- name:' line in the suite workflow, or an added '|| true', as weakening.

- [x] Review finding: Red-main close evidence has no event filter and can close on a non-main run

  The latest completed suite run on --branch main is used without an event filter, so a green fork-PR run from a branch named main can close the item.

  - .github/workflows/board-loop.yml

  Detail: Filter with --event push/schedule, matching DEFAULT_BRANCH_EVENTS.

- [x] Review finding: Handoff concurrency group can drop a pending confirmed-red event

  GitHub keeps only one pending run per group even with cancel-in-progress false, so an attempt-2 event can be replaced and never processed.

  - .github/workflows/red-main-handoff.yml

  Detail: Key the group per workflow_run.id or head sha.

- [x] Review finding: Composite folds only the oldest open red-main item and leaves duplicates open

  It lists up to 5 open items and updates only the oldest, so extra items stay open and eligible.

  - .github/actions/red-main-handoff/action.yml

  Detail: Close or name the duplicates.

- [x] Review finding: Whitespace-only re-indent breaks table alignment in gate 12 script

  The ("workflow","run") frozenset line is re-indented, breaking alignment and adding diff noise.

  - .github/scripts/verify-gate-12-token-permissions.py

## Review Gate Round 2 Findings

- [x] Review finding: Weakening check fails closed on transient gh issue view error, stalling unrelated fix PRs

  board-loop.yml's red-main weakening step sets weakens:true via fail_closed before confirming the item is red-main, so any transient issue-read failure holds an ordinary fix PR as board:stalled with a false comment.

  - .github/workflows/board-loop.yml

  Detail: Retry then skip without holding unless red-main is confirmed.

- [x] Review finding: gate_script() scans only 11 lines after the Gate step and takes the first verify-*.py, missing weakening edits

  If the verifier is beyond 11 lines or an earlier line names another verifier, gate_script returns None or the wrong script, so edits to the gate's script, fixtures or waivers are not flagged as weakening and the PR can auto-merge.

  - .github/scripts/board_gate_weakening.py

  Detail: Parse the whole step block; on unrecognised, treat verify-*/tests changes as weakening or fail closed.

- [x] Review finding: red-main-handoff composite only warns when gh run rerun fails, so a red main is never filed

  A failed rerun request (e.g. race at the completed event) yields not-confirmed with a green step; no attempt-2 event follows, so the issue is never filed and the board loop never dispatched.

  - .github/actions/red-main-handoff/action.yml

  Detail: Retry briefly, then fall through to the confirmed-red path or fail the job.

- [x] Review finding: Weakening check reads PR files not pinned to the head SHA that is later merged

  Files and suite_text are read in one step while the merge is pinned to a SHA from a later snapshot, so a push between them adds an uninspected weakening commit that merges.

  - .github/workflows/board-loop.yml

  Detail: Read head SHA in the check step and refuse to merge if the decided head differs.

- [x] Review finding: red_main_green evidence uses the newest completed suite run without checking it post-dates the red run

  During an attempt-2 re-run window the latest completed run can be an older green run, so the board loop can close a red-main item on stale green evidence while main is red.

  - .github/workflows/board-loop.yml

  Detail: Require the run's head SHA at or after the recorded suspect, or newer than the item's recorded run.

- [x] Review finding: title_for joins all failed gate names with no length cap; GitHub rejects titles over 256 chars

  A broad failure makes gh issue create/edit fail with 422, so the red main is not filed; the title also grows with each merge.

  - .github/scripts/red_main_handoff.py

  Detail: Truncate to first 3 gates plus +N more; keep full list in body.

- [x] Review finding: Job-listing jq program pasted in board-loop.yml and the composite, already drifted (.steps[] vs (.steps // []))

  Violates the single-home rule; the board-loop copy errors on null steps and silently disables the red_main_green close ground.

  - .github/workflows/board-loop.yml
  - .github/actions/red-main-handoff/action.yml

  Detail: Move the shaping into red_main_handoff.py or a shared composite with the null-safe form.

- [x] Review finding: verify-red-main-handoff self-test mutates only decide and weakens

  _gate_weakening_hold, check_red_main_green, gates_from_jobs, merge, gate_script and close_evidence have no mutation check, so protections can be removed with no red gate; merge-hold is also missing from the docstring.

  - .github/scripts/verify-red-main-handoff.py

  Detail: Add mutations for the hold, check_red_main_green and gate_script and require fixtures to catch them.

## Review Gate Round 4 Findings

- [x] Review finding: red_main_green closes a red-main item when the failing run's jobs are unreadable (placeholder gate counts as green)

  gates_from_jobs returns the non-empty placeholder 'step:(unknown) / (no failed job found)' for an empty jobs list, so the failure-and-no-failed-gates guard never fires and the item is closed while main is red.

  - .github/scripts/board_triage.py

  Detail: Latest suite run is failure but the jobs API returns no jobs or a job fails at Set up job; failed_gates is the placeholder, not in the item's gates, so check_red_main_green returns evidence. Fix: treat a failure run whose only failed gate is the placeholder as unreadable and return None.

- [x] Review finding: Weakened-gate check ignores previous_filename, so renaming a gate script or fixtures away is not detected

  The step reads the PR files API and uses only .filename; a renamed file appears under its new path only, so the script, fixture and waiver path matches miss it.

  - .github/workflows/board-loop.yml

  Detail: Renaming .github/scripts/tests/x/case-1/expected.json or verify-x.py makes weakens() return false and the PR auto-merges. Fix: also emit previous_filename and match it in weakens().

- [x] Review finding: Gate-weakening check fails open when issue labels cannot be read after three tries

  The step warns and exits 0, leaving weakens:false, so a red-main fix PR that weakens its gate is merged with no hold.

  - .github/workflows/board-loop.yml

  Detail: gh issue view returns 5xx or a rate limit three times in a row; board-merge-weakens.json stays weakens:false. Fix: hold the merge for this pass (without board:stalled) and re-check next pass, or fail closed.

- [x] Review finding: Event list, suite file name and gates parsing duplicated in board-loop.yml instead of red_main_handoff.py

  push|schedule|workflow_dispatch, lint-workflows.yml and a jq startswith('- gate:') parse are re-derived in the workflow, though red_main_handoff.py owns them (DEFAULT_BRANCH_EVENTS, parse).

  - .github/workflows/board-loop.yml
  - .github/scripts/red_main_handoff.py

  Detail: Violates CLAUDE.md 'Shared logic has exactly one home'. Fix: have the evidence subcommand filter events and expose the gates parse as a subcommand.

- [x] Review finding: _changed_lines drops removed lines starting with '--' or '---' as if they were diff headers

  GitHub's per-file patch has no ---/+++ headers, so a removed line whose content begins with '--' (a '--strict' flag line) is skipped and cannot trigger args, step-delete or neutered.

  - .github/scripts/board_gate_weakening.py

  Detail: Removing '-  --strict' from a suite workflow yields patch line '---  --strict', which is ignored, so no args: reason is raised. Fix: remove the header skip.

- [x] Review finding: Stale gate-renumbering history note in verify-red-main-handoff.py docstring

  Docstring says the gate was first registered as Gate 195 and renumbered to 197; the note is not load-bearing and will mislead readers.

  - .github/scripts/verify-red-main-handoff.py

  Detail: Delete the note and keep only the gate number the workflow uses.

# Tasks: Close the untrusted-checkout gate's fail-open gaps

**Input**: `specs/142-untrusted-checkout-gate-gaps/` (spec.md, plan.md, research.md, data-model.md, contracts/gate-changes.md, quickstart.md)

**Tests**: The spec requires them (FR-004, FR-015, SC-001, SC-004). The gate's `--self-test` is the test suite; each self-test case is written before the rule it pins and must fail when the rule is removed.

**Organization**: By user story. All code edits land in one file, `.github/scripts/verify-untrusted-checkout-local-uses.py` (the "gate"), so tasks that touch it are sequential, not `[P]`. Run the gate with `python .github/scripts/run-local-gates.py <gate name for verify-untrusted-checkout-local-uses>` (implement stage runs only the gates for files it changed; the full suite runs after the agent step).

Decision references (D1–D10) are in research.md. Field names are in data-model.md.

## Phase 1: Setup

- [x] T001 Read `.github/scripts/verify-untrusted-checkout-local-uses.py`, the live contract `specs/132-workflow-trigger-security/contracts/untrusted-checkout-gate.md` and the Gate 178 entry in `docs/reference.md`; run the gate's `--self-test` once to record the baseline pass state.
- [x] T002 Run the unmodified gate with `--audit` on main and note the composites that contain placement steps (baseline for SC-003 and the FR-013 report).

---

## Phase 2: Foundational (blocks all stories)

**Purpose**: The shared model every story builds on (D1, D2, D5, D6, D10).

- [x] T003 In `.github/scripts/verify-untrusted-checkout-local-uses.py`, replace `_place`/`analyse_job` with a `Walker` class holding the job's trees, env scopes, `github_env_written`, call stack, exposures and errors, per the Tree, Taint and Walker state in `data-model.md` (Tree, Taint, Placement, Walker state). Behaviour must stay equal to today's for existing self-test cases except the FR-016a case reversed in T009.
- [x] T004 In the same file, add case-insensitive matching of recognised action names (`actions/checkout`, `actions/download-artifact`, `actions/cache`, `actions/cache/restore`), lower-casing the `uses:` string up to `@` and keeping the original for messages (FR-007, D6).
- [x] T005 In the same file, add `resolve_path(token, scopes)` implementing D5: workspace spellings (`${{ github.workspace }}`, `$GITHUB_WORKSPACE`, `${GITHUB_WORKSPACE}`) with optional sub-path (FR-008); `env:` literal resolution through step, job and composite scopes nearest first, disabled by a `run:` reassignment or an earlier `$GITHUB_ENV` write named in a step's own `run:` text (FR-016); `${{ runner.temp }}`/`$RUNNER_TEMP`/`${RUNNER_TEMP}` prefix without `..` is outside the workspace; any other absolute path, escaping `..` or unresolved expression falls back to `.`.
- [x] T006 In the same file, add a `RULES` registry and a module-level per-rule disable switch, plus a self-test helper that runs the case table with each rule disabled and requires at least one case to flip (SC-004, D10). Add a `_composite()` fixture helper that writes `.github/actions/<n>/action.yml` in temp dirs.

**Checkpoint**: Gate still passes its existing self-test (apart from the case reversed in T009).

---

## Phase 3: User Story 1 - Untrusted placement over a trusted copy is caught (P1) 🎯 MVP

**Goal**: A placement taints every tree at or below its path; trust returns only through the two FR-003 means.

**Independent Test**: Fixture job checks out the trusted copy at `.wing-commander-pipeline/`, downloads an artifact to `.`, then uses `./.wing-commander-pipeline/...`: gate fails; with the artifact at a sibling directory it passes.

- [x] T007 [US1] In the gate's self-test table, add failing cases first: one per placement kind in FR-002 (artifact download, archive extraction, `cp`/`mv`/`rsync`, cache restore, checkout `clean: false`, a `run:` git checkout of another ref) over a nested trusted copy; the sibling-path passing case; the nested-placement-inside-root-copy passing case (spec Acceptance 1.2, 1.3); and the FR-001 case where an untrusted tree lies below the referenced action's directory.
- [x] T008 [US1] Implement taint in the `Walker` (D2): an untrusted placement at P sets `trusted=False` on every tree at or below P, records a Taint (`kind`, `at_root`, `if_expr`, `step`), a placement at or below a copy's `.git/` taints the whole copy, and the `./` check fails when the enclosing tree is untrusted or any untrusted tree lies at or below the referenced directory.
- [x] T009 [US1] Replace the self-test case that expects a nested trusted tree to stay trusted after a non-cleaning enclosing placement with its opposite (FR-004, Acceptance 1.4).
- [x] T010 [US1] Implement FR-003 means (i) in the `Walker` (D3): cleaning checkout restores after git checkout-style taints only; after any non-git taint it restores only when a recognised removal (`rm` with `-r`, any flag order, of the copy's path or an enclosing one; for the root, the clearing spellings listed in D3 and `find . -mindepth 1 -delete`) came after the last taint and before the checkout. The same rule applies to a trusted cleaning checkout at `.`.
- [x] T011 [US1] Implement FR-003 means (ii): the sidecar integrity guard (locate its exact reference by grep of `.github/actions` and workflows for the #611 pipeline-checkout guard) restores only `.wing-commander-pipeline`, only when every taint is a root-made git checkout-style placement, and only when no git command ran between the last taint and the guard (including later in the same `run:` step).
- [x] T012 [US1] Implement the restoring-step conditions: `if:` absent or equal to every tainting placement's `if:`, and not `continue-on-error: true`; and the later `./` step test (no status function other than bare `success()`, or gated on `steps.<id>.outcome == 'success'` for every restoring step, restoring steps without an id never satisfying it). Record `restored_by` and clear it on re-taint.
- [x] T013 [US1] Add the FR-004 restoring cases: passing for each means (i) after git-style, (i) removal-then-checkout after non-git, (ii) guard after git-style; failing for neither-restores, checkout with no removal, removal before the placement, guard after a non-git kind, guard over a non-sidecar copy, differing `if:`, `continue-on-error: true`, root cleaning checkout after a non-git root placement with and without removal, git command between placement and guard, `./` step `if:` with each of `always()`, `!cancelled()`, `cancelled()`, `failure()` and negated/compared `success()` ungated, and the gated-on-only-removal / only-re-checkout failing cases with the both-gated and bare-`success()` passing cases.
- [x] T014 [US1] Run the gate's self-test and the real-tree mutations; confirm every new case fails with its rule disabled (T006 switch).

**Checkpoint**: US1 complete; MVP.

---

## Phase 4: User Story 2 - Every placement form is recognised (P1)

**Goal**: Every form the gate claims to cover is read at the path it writes to.

**Independent Test**: For each form, a fixture places untrusted content and follows with a `./` reference into the placed path: gate fails; the same fixture aimed elsewhere passes.

- [x] T015 [US2] Add failing self-test cases (and aimed-elsewhere passing twins): `git fetch … && git reset --hard FETCH_HEAD`; `git -C . checkout`; `git -C <sub>` and `cd <sub>` then a git placement (applied at the checkout root, FR-005); one `run:` step with `tar -x` plus `cp` (both applied); `Actions/Checkout@v5` mixed case and the other recognised action names; `path: ${{ github.workspace }}`, `${{ github.workspace }}/sub`, `$GITHUB_WORKSPACE`, `${GITHUB_WORKSPACE}`; `cd`/`pushd`/`popd` ordering and an unfollowable `cd` putting later placements at `.`; `working-directory`; `gh pr checkout`, `gh run download`, `gh release download`, `git apply`/`am`/`stash pop`/`restore --source`; the existing "`unzip` inside an echo" case must stay passing.
- [x] T016 [US2] Add self-test cases for `env:` resolution (FR-016, FR-015): a target resolved through each of step, job and composite `env:`; one with no literal value (falls back to `.`); one the `run:` script reassigns; one after an earlier step writes `$GITHUB_ENV`; a `$RUNNER_TEMP`/`${{ runner.temp }}` target (no placement); a temp-prefixed target with `..` and a non-temp absolute path (placed at `.`).
- [x] T017 [US2] Add `parse_run()` to the gate (D4): a shell scanner that splits a script into commands (newline, `;`, `&&`, `||`, `|`, `&`, line continuation, comments, quoted text not in command position), tracks `cwd` through `cd`/`pushd`/`popd` and `working-directory`, handles `git [-C D] <verb>` (applied at the root of the tracked checkout containing the directory), `tar -x`/`unzip` (`-C`/`-d`/`--directory`), `cp`/`mv`/`rsync` (last positional or `-t`), and the `gh` verbs, yielding every placement in order (FR-005, FR-006). Use `shlex` tokenising with a parse-error fallback of unresolved → `.`; add no dependency.
- [x] T018 [US2] Replace the `elif` chain in the `Walker`'s `run:` handling with the `parse_run()` output, applying every placement in order and resolving targets through `resolve_path` (T005).
- [x] T019 [US2] Run the gate's self-test; confirm each T015/T016 case flips with its rule disabled.

**Checkpoint**: US1 and US2 independently verifiable.

---

## Phase 5: User Story 3 - A composite that places a tree changes its caller's workspace (P2)

**Goal**: Called local composites' placements apply to the calling job at the point of the call.

**Independent Test**: A fixture composite checks out a PR head at `.`; a job checks out the trusted copy, calls it, then runs a `./` step: gate fails naming job, composite call and step.

- [x] T020 [US3] Add self-test cases using `_composite()`: composite placing untrusted content at `.` then caller `./` step (fail); nested composite placement (fail); a self-calling or mutually-calling composite pair (error, no loop); a composite's own `./` reference judged against the caller's trees; an unreadable, unparsable or non-composite `action.yml` (error naming the composite); a composite referenced from two jobs judged separately; a composite call that resolves under a trusted sub-path copy read from the checked-in tree (D7 mapping); an already-exposed reference not walked.
- [x] T021 [US3] Implement composite walking in the `Walker` (D7): resolve `./…` to `action.yml`/`action.yaml` in the checked-in tree (`--root`), mapping `./T/rest` under a trusted tree `T` to `<root>/rest`; push the composite's `env:` as the nearest scope; walk `runs.steps` with the call stack; emit `<error>` entries naming the composite for missing/unreadable/unparsable/cycle; mark `github_env_written` from composite `run:` text; append ` via composite `<name>` step `<cstep>`` to exposure messages (FR-009 to FR-011).
- [x] T022 [US3] Extend `--audit` (D9) to list each local composite with a placement step, whether it was walked or is not called, and totals (SC-003); add a self-test case asserting the audit lists a fixture composite.
- [x] T023 [US3] Run the gate's self-test; confirm the T020 cases flip with composite walking disabled.

**Checkpoint**: US1–US3 verifiable.

---

## Phase 6: User Story 4 - Register cannot list a non-repo-only workflow (P3)

**Goal**: Register entries must exist and declare `workflow_call`.

**Independent Test**: A register entry naming a missing file, then one naming a workflow without `workflow_call`: gate fails on each and names the entry; main's register passes.

- [x] T024 [US4] Add self-test cases: entry naming a missing file; entry naming a workflow without `workflow_call`; entry naming an unparsable workflow (distinct reason); the real register passing.
- [x] T025 [US4] In `scan()` of the gate, validate each register entry per D8, emitting `<error>` entries with reasons `missing file`, `no workflow_call trigger` or an unparsable reason (FR-012).
- [x] T026 [US4] Run the gate's self-test; confirm the T024 cases flip with the check disabled.

---

## Phase 7: Rollout and docs (FR-013, FR-014)

- [x] T027 Run the tightened gate on main with `--audit`; record the count of flagged jobs and each job name in a comment on lifecycle issue #1316 (use `gh issue comment`), before any workflow edit (FR-013, plan "FR-013 report").
**Owner decision 2026-12-04 on #1316 (spec FR-017 to FR-019): build these before T028.**

- [x] T032 Add FR-017 (N1) to `.github/scripts/verify-untrusted-checkout-local-uses.py`: a `run:` `chmod -R a-w <copy>` after the copy's last trusted checkout, in a job with no `container:`, write-protects the copy so a later placement at an enclosing path does not taint it, under every condition FR-017 lists. Add the self-test cases FR-017 names, each failing when the rule is removed (FR-015, SC-004).
- [x] T033 Add FR-018 (N2) to the same gate: a later `./` step gated on `steps.X.outcome`/`conclusion` of a step X that runs only on success (no status check other than `success()`), after the last restoring step and with no tainting placement in between, counts as gated on every restoring step, through chains. Recognise a restoring step with no `id:` (the sidecar guard steps on main) as a restoring step. Add the self-test cases FR-018 names.
- [x] T034 Add FR-019 (N3) to the same gate: a non-recursive `cp`/`mv` whose sources are each one literal-named, non-`action.yml`/`action.yaml` file under a recognised temp root, and whose target text names neither, taints nothing even when its target is unresolved. Add the self-test cases FR-019 names.
- [x] T035 Re-run the gate with `--audit` on the branch and record the remaining flagged jobs in a comment on #1316 (`gh issue comment`). Group A sites remain expected: git placements at `.` with no restoring step after them in rebase.yml (`attempt`, `escalate`), implement.yml (`record-truncation-commit`, `identity-checkout`) and auto-update-spec-kit.yml (`rollback`).
- [x] T036 For each remaining group A site, add a restoring step after the placement (the recognised sidecar integrity guard after a git checkout-style placement at the root, with the same `if:` as the placement and no `continue-on-error`; otherwise a recognised removal and a cleaning re-checkout), so the gate passes on main with no waiver (FR-013, SC-002). Apply the `review-step-gating` skill to each edited workflow. This is how T028 is met; tick T028 when the gate passes on main.
- [x] T037 Update the live contract (`specs/132-workflow-trigger-security/contracts/untrusted-checkout-gate.md`), the gate's docstring and the Gate 178 entry in `docs/reference.md` with FR-017 to FR-019 (FR-014).

**Owner decision 2026-12-04 on #1316 (spec FR-020): gate post-agent steps on the re-checkout's success. Build these before T036 and T028.**

- [x] T038 Add FR-020 to `.github/scripts/verify-untrusted-checkout-local-uses.py`: a trusted cleaning checkout of an already-trusted copy becomes its restoring step (with a recognised removal before it, when one ran since the previous restore), `restored_pos` moves to it, a removal is covered when the `./` step or the re-checkout's own `if:` requires its success, and a `continue-on-error: true` re-checkout or removal leaves the copy untrusted. Fix FR-018's step-id pattern to accept `-` (today `steps\.(\w+)\.` misses `steps.agent-auto.outcome`). Add the self-test cases FR-020 names first; each must fail on the current gate or with its rule disabled (FR-015, SC-004).
- [x] T039 Re-run `--audit` after T038 and list, per workflow, the post-agent `./` steps with a status check that are not gated on their re-checkout; that list is the scope of T040–T050.
- [x] T040 auto-update-spec-kit.yml: give each post-agent removal and re-checkout an `id:` and add the FR-020 gate to each flagged post-agent step.
- [x] T041 cleanup.yml: same as T040.
- [x] T042 clarify.yml: same as T040.
- [x] T043 finalize.yml: same as T040.
- [x] T044 implement.yml (cycle, retry, progress re-checkouts): same as T040.
- [x] T045 intake.yml: same as T040.
- [x] T046 plan.yml (auto and pr re-checkouts, which have no `id:` today): same as T040.
- [x] T047 pr-conversation.yml (both jobs with a post-agent re-checkout): same as T040.
- [x] T048 rebase.yml: same as T040.
- [x] T049 tasks.yml (auto and pr): same as T040.
- [x] T050 watchdog.yml (main and diagnose-shadow re-checkouts): same as T040. The shadow re-checkout is `continue-on-error: true`; under FR-020 its later steps fail the gate unless that is removed or they stop running pipeline code after it. Owner decision (2026-12-06, recorded on #1316): keep `continue-on-error: true` on the shadow re-checkout; do not remove it. Gate every later diagnose-shadow step that runs pipeline code on that re-checkout's success (`steps.<id>.outcome == 'success'`), the same shape T040-T049 used. Not blocked.
- [x] T051 Steps that run before or without an agent and are restored by a sidecar guard with no `id:` (implement.yml `stalled`, pr-conversation.yml `fold-turn-dispatch` and the `act` ticket release, the spec-artifacts refusal reports in finalize.yml and implement.yml, intake.yml's reservation release): give the guard an `id:` and gate each on it, or route through a success-only step X (FR-003, FR-018).
- [x] T052 Git placements at `.` with no restoring step (rebase.yml `attempt` and `escalate`, auto-update-spec-kit.yml `rollback`, implement.yml `record-truncation-commit`): T036 (FR-003).
- [x] T053 Unresolved non-git targets built from a script-assigned `$RUNNER_TEMP` path (FR-016 treats them as unresolved and applies them at `.`): the stage-findings composite's `mv "$tmp" "$STATE_FILE"` (clarify `post-in-flight`, `record-N`), finalize.yml `body`'s `cp`, watchdog.yml `stage-job-logs`'s `cp`/`mv`, and `gh run download -D "$mr_dir"` in the inspected-run-identity composite (fold-cycle-guard.yml `stage`) and watchdog.yml `collect-branch-drift`: write each target as a literal `$RUNNER_TEMP/...` path in the command so FR-016's temp-root rule reads it (FR-016, FR-019, FR-013).
- [x] T054 Re-run the gate with `--audit` on the branch until it reports zero flags, or only sites T036 or T051–T053 still cover; record the result on #1316 (`gh issue comment`). Run `python .github/scripts/run-local-gates.py <name>` for each gate the edited workflows touch, and apply the `review-step-gating` skill to every edited workflow.

- [x] T028 For each flagged job, fix it in its workflow (for example by resolving a target through an `env:` literal or adding a recognised removal and cleaning re-checkout) without adding a waiver, allowlist entry or exemption (SC-002). If a fix would add a published stage input, secret or output, do not make it: list the job in the lifecycle issue comment for the owner. Treat comment edits in workflows as code edits.
- [x] T029 [P] Update the live contract `specs/132-workflow-trigger-security/contracts/untrusted-checkout-gate.md` with the six rule groups from `contracts/gate-changes.md`, including the two named known limits (FR-005 command list; FR-016 `$GITHUB_ENV` writes by called scripts or remote actions) (FR-014).
- [x] T030 [P] Update the Gate 178 entry in `docs/reference.md` and the gate script's docstring (remove the stated composite gap) to match (FR-014).
- [x] T031 Run the gate by name for each changed file (`python .github/scripts/run-local-gates.py <name>`), plus any gate that byte-compares the edited workflow comments or `docs/reference.md`; for any workflow edited that touches an `if:` or `continue-on-error:`, apply the `review-step-gating` skill.

---

## Dependencies & Execution Order

- Phase 1 → Phase 2 → stories → Phase 7. Phase 2 blocks all stories.
- All story tasks edit the same gate file, so they run in order: US1 (T007–T014) → US2 (T015–T019) → US3 (T020–T023) → US4 (T024–T026). US2's `parse_run` (T017) is needed by US3's composite `run:` steps; US4 is independent of the others and may be done earlier if staffed separately, but shares the file.
- T029 and T030 touch different files and can run in parallel after T026.
- T027 needs all gate changes; T028 needs T027.

## Parallel Example

After T026: T029 (contract) and T030 (docs/reference.md and docstring) in parallel.

## Implementation Strategy

- **MVP**: Phases 1–2 plus US1 (T001–T014): the enclosing-taint rule and restoring means, which reverses the recorded FR-016a expectation. Do not merge MVP alone if T027 finds flagged jobs on main; the gate must pass on main at merge (FR-013).
- Then US2 (P1), US3 (P2), US4 (P3), then rollout and docs.
- The full spec lands in one final PR: the gate must pass on main when it merges.

## Notes

- Constrained-field citations: Tree, Taint and Walker fields in `data-model.md` are cited by T003, T008, T010–T012.
- Standing guidance (not tasks): keep the self-test and real-tree mutations passing after each change; the full gate suite runs after the agent step.

## Phase 8: Convergence

- [x] T055 (cycle 28: the fetch composite's targets and the acting diagnose steps are fixed; only the five `diagnose-shadow-*` steps remain, unblocked: T050 now says to gate them on the shadow re-checkout's success, keeping its `continue-on-error: true`) Clear the remaining gate failures in watchdog.yml's `diagnose` job (`tool-args-diagnose`, `diagnose-ceiling`, `diagnose-verdict`, `metrics-summary` and the five `diagnose-shadow-*` steps), reported as "placed by step `fetch`": the `mv`/`rm`/redirect targets built from `$OUT_DIR` in `.github/actions/wing-commander-fetch-job-logs/action.yml` are unresolved, so the gate applies them at `.`. Make the composite's targets readable to FR-016/FR-019 (or restructure so it places nothing the gate cannot resolve) without a waiver, then re-run the gate and tick T050, T036, T039, T054 and T028 as they are met per FR-013, SC-002 (partial)

## Review Gate Round 1 Findings

- [x] Review finding: Post-agent credential-status/failed-step steps gated on truncation-guard success are skipped when job already failed

  implement.yml consumers require steps.truncation-guard.outcome == 'success'; the guard has implicit success(), so an earlier failure skips it and the diagnostics.

  - .github/workflows/implement.yml

  Detail: Give guard !cancelled() or gate consumers on outcome != 'failure'.

- [x] Review finding: Verdict/metrics/cost/failed-step reporters skipped when post-agent re-checkout fails

  Reporters gated on pipeline-rm and pipeline-recheckout success all skip if the re-checkout fails, leaving a red run with no verdict, cost, metrics or failed-step attribution.

  - .github/workflows/clarify.yml
  - .github/workflows/intake.yml
  - .github/workflows/plan.yml

  Detail: Pattern repeated across stage workflows.

- [x] Review finding: Stale comment on plan.yml credential-status (auto) step after it was moved

  Comment still says both credential-status steps are deferred to the job's last steps, but the auto copy now sits right after the verdict.

  - .github/workflows/plan.yml

- [x] Review finding: Gate 23 restore_ids matches any rm word or any checkout step

  The regex \brm\b matches docker run --rm, git rm and similar, and any actions/checkout step regardless of path, so the verdict guard can be satisfied by an unrelated step id.

  - .github/scripts/verify-gate-23.py

- [x] Review finding: fetch-job-logs refusal path for out-dir outside RUNNER_TEMP has no fixture and sets no reason

  The new refusal writes result=failed and exits 0 without reason.txt or other outputs, and the harness rewrites runner_temp so existing fixtures never reach it.

  - .github/actions/wing-commander-fetch-job-logs/action.yml

- [x] Review finding: Stale comment on intake.yml feature-number reservation release step

  Comment omits that the if: now also requires the removal step to succeed.

  - .github/workflows/intake.yml

## Review Gate Round 2 Findings

- [x] Review finding: finalize announcements require restore steps that are skipped when summarize is skipped

  Announce/report steps gate on pipeline-rm and pipeline-recheckout outcome == 'success', but both are skipped when steps.summarize is skipped, so announcements never post.

  - .github/workflows/finalize.yml

  Detail: diff.skip != 'true' with empty allowed-tools skips summarize; verify-pr still runs and may open a PR or fail, but no notice reaches the lifecycle issue. Gate on (summarize skipped || restore success), as intake.yml does.

- [x] Review finding: fetch-job-logs out-dir guard accepts '..' traversal and refusal path still deletes/writes in the refused dir

  The prefix check on $RUNNER_TEMP/ lets $RUNNER_TEMP/../x through, and the refusal branch runs rm -f *.log and writes reason.txt/jobs.json into the caller's directory (e.g. the workspace).

  - .github/actions/wing-commander-fetch-job-logs/action.yml

  Detail: Reject any '..' segment; on refusal only set the output without mkdir/rm/write.

- [ ] Review finding: pr-conversation fold-queue ticket release now depends on a fallible re-checkout

  The release/abandon steps need pipeline-rm and re-checkout to succeed. A checkout failure or an empty pipeline-ref (which falls back to the default branch) leaves the ticket stuck.

  - .github/workflows/pr-conversation.yml

  Detail: Keep the release reachable when the restore fails, and guard against an empty steps.pipeline-ref.outputs.ref.

- [ ] Review finding: Gate 12 _drop_or_groups misreads negated groups and || inside literals/nested groups

  Parenthesised groups without || are unwrapped as plain conjuncts, so !(steps.x.outcome == 'success' && ...) reads as a required success. _SUCCESS_REQ also ignores != forms.

  - .github/scripts/verify-post-agent-credential-refresh.py

  Detail: Treat a group preceded by ! as opaque, or parse the expression properly.

- [ ] Review finding: plan.yml auto credential-status step moved earlier than pr copy and the post-agent steps it reads

  The auto step now runs right after the re-checkout while the pr copy stays at the end of the job, so it can miss later reestablish/refresh outcomes in the same branch.

  - .github/workflows/plan.yml

  Detail: Confirm credential-refresh-ok still reflects later failures, and add a test covering the reorder.

- [ ] Review finding: watchdog.yml path variables replaced by duplicated hard-coded literals

  Variables such as $dl_dir and $fetch_dir are replaced by literal paths in some commands while sibling reads still use the variables, so each path has two homes. The same pattern appears for the stage-findings STATE_FILE.

  - .github/workflows/watchdog.yml

  Detail: This conflicts with the 'Shared logic has exactly one home' rule in CLAUDE.md.

- [ ] Review finding: containment action replaces cp with cat redirects, losing file modes and atomicity

  Copied helper scripts take the umask default mode, and the paths-file rewrite (cat > PATHS_FILE; rm) can leave a truncated file that is read as complete.

  - .github/actions/wing-commander-containment/action.yml

  Detail: Use install -m, or write to a temp file and rename it.

- [x] Review finding: implement.yml diagnostics skipped when record-truncation-commit fails and the fallback names only truncation-guard

  The diagnostics require truncation-guard success or record-truncation-commit skipped. A failed record step makes both false, and failed-post-agent-step does not name it.

  - .github/workflows/implement.yml

  Detail: Make the condition fire on 'failure' of the record step, or add that step to the failed-post-agent-step fallback.

## Review Gate Round 3 Findings

- [ ] Review finding: Fold-queue ticket release/abandon now depends on a re-checkout step that can fail, skipping the release

  pr-conversation.yml release/abandon steps require the pipeline re-checkout to succeed; if it fails or times out, the ticket is never released and later legs wait on it.

  - .github/workflows/pr-conversation.yml

  Detail: steps.pipeline-recheckout-abandon.outcome != 'success' skips the wing-commander-fold-queue-release step, which must be if: always() and last

- [ ] Review finding: Credential-status steps skipped on truncation-guard failure leave empty ok output read as no refresh failure

  credential-any-refresh-failure tests outputs.ok == 'false', so an unrun status step (empty output) reads as healthy even though credential status was never determined.

  - .github/workflows/implement.yml

  Detail: truncation-guard exit 1 removes the pipeline checkout; credential-status-cycle is skipped with empty ok

- [ ] Review finding: failed-post-agent-step fallback names a step that does not exist

  Fallback 'Record the truncation commit' does not match the real step 'Record truncated-cycle count' (id record-truncation-commit).

  - .github/workflows/implement.yml

- [ ] Review finding: Refused out-dir in fetch-job-logs yields result=failed with no reason, misattributed by callers

  A refused out-dir exits 0 with only result=failed; callers report a jobs-list failure instead of the bad argument.

  - .github/actions/wing-commander-fetch-job-logs/action.yml

- [ ] Review finding: mut_drop_pr_disjunct regex stops at first ')' and may leave a malformed mutated if:

  The mutation may not remove the whole disjunct, so the gate self-test can pass for the wrong reason.

  - .github/scripts/verify-plan-tasks-cost-line.py

- [ ] Review finding: Rebase escalation announcement skipped when guard fails

  Announcement requires guard success, so a guard failure leaves the lifecycle issue unaware of the blocked rebase.

  - .github/workflows/rebase.yml

- [ ] Review finding: cat > replaces cp in containment helper copies, dropping source file modes

  Hook-dir helper copies get umask-default modes; direct execution would fail with Permission denied.

  - .github/actions/wing-commander-containment/action.yml

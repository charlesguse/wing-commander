# Feature Specification: Close the untrusted-checkout gate's fail-open gaps

**Feature Branch**: `142-untrusted-checkout-gate-gaps`

**Created**: 2026-12-03

**Status**: Draft

**Input**: User description: "Spec 132's untrusted-checkout gate (`verify-untrusted-checkout-local-uses.py`, PR #1271) has four latent fail-open gaps. None is live today. (a) Placements that do not clean (download-artifact or extraction at `.`, `cp`, cache restore, a `clean: false` checkout) leave nested trusted trees (`.wing-commander-pipeline/`, `.wc-pristine-repo/`) trusted, and its self-test expects this (FR-016a). (b) `git fetch && git reset --hard FETCH_HEAD`, `git -C . checkout`, a `cp` after a `tar` in the same step (the elif chain stops at the first match), a mixed-case `Actions/Checkout`, and `path: ${{ github.workspace }}` are not seen as placements. (c) Local composites' own steps are never walked, so a composite that checks out at `.` does not change the caller's trees (FR-016a bullet 3). (d) Entries in the repo-only register are not checked to exist and declare `workflow_call`. Taint every tree at or below an untrusted placement, and add a self-test case for each (found by the lead session's review of #1271, 2026-11-26)." Routed from Maintenance backlog #889 (line `bl-7489e875`) to lifecycle issue #1316 because it reverses a self-test expectation recorded under spec 132's FR-016a and touches a security boundary.

## Context

Gate 178 (`verify-untrusted-checkout-local-uses.py`, spec 132 FR-016a/FR-016b) fails a job when a `./` action reference resolves inside a tree that untrusted code supplied, and passes it when the reference resolves inside a **trusted copy** (the running repository at the run's own commit, or the pipeline repository at the resolved pipeline ref). It follows each job's steps in order and keeps a list of the trees placed in the workspace and whether each is trusted.

The gate is the only control that keeps this rule true as workflows change, so any step it fails to read as a placement, or any placement whose effect it underestimates, lets an exposed job reach main with a green gate. The four gaps below are all of that silent kind. The issue reports that no workflow on main exercises any of them today. This feature closes them before one does.

The live contract this feature changes is `specs/132-workflow-trigger-security/contracts/untrusted-checkout-gate.md`. Spec 132's own spec.md, plan.md and tasks.md are historical records and are not edited.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - An untrusted placement over a trusted copy is caught (Priority: P1)

A maintainer or pipeline agent adds a step that writes untrusted content into the workspace at a path that encloses a trusted copy, for example an artifact downloaded to the workspace root after the pipeline sidecar was checked out, followed by a `./.wing-commander-pipeline/.github/actions/...` step. That content can overwrite files inside the trusted copy, so the `./` step may run code the untrusted author wrote. Today the gate still treats the nested copy as trusted, and its self-test asserts that it should. With this feature the gate fails and names the job and the step.

**Why this priority**: This is the gap whose fix reverses an expectation the gate's self-test records today. It is the widest of the four: every non-cleaning placement kind (artifact download, archive extraction, copy or move, cache restore, a checkout with `clean: false`, a `run:` step that checks out another ref) reaches it.

**Independent Test**: Build a fixture workflow that checks out the trusted copy into a subdirectory, places untrusted content at the root with a non-cleaning placement, and then uses a `./` reference into the subdirectory. The gate fails on it. Remove the placement and the gate passes.

**Acceptance Scenarios**:

1. **Given** a job that checks out a trusted copy at `.wing-commander-pipeline/` and then downloads an artifact to `.`, **When** a later `./.wing-commander-pipeline/...` step runs and the gate runs, **Then** the gate fails and names the job, the step and the enclosing untrusted placement.
2. **Given** the same job with the artifact downloaded to a sibling directory that does not enclose the trusted copy, **When** the gate runs, **Then** it passes.
3. **Given** a job that checks out a trusted copy at `.` and later places an untrusted tree at a nested path (for example `art/`), **When** a `./` step resolves outside `art/`, **Then** the gate passes, because the placement cannot reach outside its own path.
4. **Given** the gate's self-test, **When** it runs, **Then** the case that today expects a nested trusted tree to stay trusted after a non-cleaning placement at an enclosing path expects the opposite, and one case exists per non-cleaning placement kind.
5. **Given** a git checkout-style placement at an enclosing path followed by a cleaning checkout of the trusted copy at the nested path before the `./` step, **When** the gate runs, **Then** it passes; **and given** a non-git placement (artifact download, archive extraction, copy or move, cache restore) at an enclosing path followed by a recognised removal of the nested copy's directory and then a cleaning checkout of the trusted copy there, **Then** it passes; **and given** the same non-git placement followed by the cleaning checkout with no removal before it, **Then** it fails, because a planted `.git/` config or hooks survive `clean: true`; **and given** a git checkout-style placement (an `actions/checkout` with `clean: false`, or a `run:` `git checkout`/`switch`/`reset`/`pull`/`merge`/`rebase`) over the `.wing-commander-pipeline/` sidecar followed by a run of the recognised sidecar integrity guard (#611) over it, **Then** it passes; **and given** the same job with neither restoring step, or with only the guard after any other placement kind, or with a restoring step whose `if:` differs from the placement's or that is `continue-on-error: true`, **Then** it fails; **and given** a restored copy whose later `./` step's `if:` carries any status check other than `success()` (`always()`, `!cancelled()`, `cancelled()`, `failure()`, or a negated or compared `success()`) without being gated on the success of every restoring step (after a non-git placement, both the removal and the cleaning re-checkout; under (ii), the guard), **Then** it fails, including when it is gated on only one of the removal and the re-checkout; **and given** a non-git untrusted placement at `.` followed by a trusted cleaning checkout at `.` with no recognised removal before it, **Then** a later `./` step fails (FR-003).

---

### User Story 2 - Every placement form the gate claims to cover is recognised (Priority: P1)

A step places untrusted content in the workspace using a form the gate does not read today: `git fetch` followed by `git reset --hard FETCH_HEAD`, `git -C . checkout`, an archive extraction and a copy in the same `run:` block, an `actions/checkout` reference written in another letter case, or a checkout whose `path:` is written as the workspace expression rather than `.`. With this feature each of these is read as a placement at the path it actually writes to.

**Why this priority**: Each form is a way for an exposed job to pass the gate with no change in its effect, and the fix is mechanical once the forms are listed.

**Independent Test**: For each form, a self-test fixture places untrusted content with that form and follows it with a `./` reference into the placed path. The gate reports each as exposed. The same fixtures with the placement aimed elsewhere pass.

**Acceptance Scenarios**:

1. **Given** a `run:` step `git fetch origin <pr-ref> && git reset --hard FETCH_HEAD` at the workspace root, **When** a later `./` step runs and the gate runs, **Then** the gate fails.
2. **Given** a `run:` step `git -C . checkout <ref>` (or `git -C <dir>` naming another path), **When** the gate runs, **Then** the placement is read at that directory.
3. **Given** a single `run:` step that both extracts an archive and copies files, **When** the gate runs, **Then** every placement in the step is applied, not only the first one recognised.
4. **Given** a checkout written as `Actions/Checkout@v5` or any other letter case, **When** the gate runs, **Then** it is treated exactly as `actions/checkout@v5`; the same holds for every other action the gate recognises by name.
5. **Given** a placement whose path is `${{ github.workspace }}`, `${{ github.workspace }}/sub`, `$GITHUB_WORKSPACE` or an equivalent spelling, **When** the gate runs, **Then** it is read as the matching workspace-relative path (`.` or `sub`).

---

### User Story 3 - A composite that places a tree changes its caller's workspace (Priority: P2)

A local composite action contains its own checkout, artifact download or extraction step (for example `wing-commander-chain-stop-notice`, which checks out a spec branch with `clean: false`). When a job calls it, that composite's placements happen in the job's workspace. Today the gate does not walk a composite's steps, so a composite that checks out untrusted code at `.` leaves the caller's trees unchanged in the gate's model. With this feature the gate applies each called composite's placements to the calling job's trees, at the point of the call.

**Why this priority**: Spec 132 FR-016a already requires composites to be judged in the context of each calling job. Only one composite on main places a tree today, so the exposure is narrow, but the gate's own docstring states the gap.

**Independent Test**: A fixture composite checks out a pull request's head at `.`. A fixture job checks out the trusted copy, calls the composite, and then runs a `./` step. The gate fails and names the job, the composite call and the `./` step.

**Acceptance Scenarios**:

1. **Given** a job that calls a local composite whose steps check out untrusted code at `.`, **When** a later `./` step in the job runs and the gate runs, **Then** the gate fails.
2. **Given** a local composite that calls another local composite that places a tree, **When** the gate runs, **Then** the nested composite's placements are applied too, and a composite that (directly or indirectly) calls itself is reported as an error rather than looping.
3. **Given** a composite's own `./` references, **When** the gate walks it on behalf of a calling job, **Then** those references are judged against that job's trees at that point.
4. **Given** a `./` reference to a composite the gate cannot read or parse, **When** the gate runs, **Then** it fails closed and names the composite, rather than treating the call as placing nothing.

---

### User Story 4 - The repo-only register cannot list a workflow that is not repo-only (Priority: P3)

The register `.github/scripts/repo-only-reusable-workflows.json` tells the gate which `workflow_call` workflows run with this repository's own commit as their trusted copy. An entry that names a missing file, or a workflow that does not declare `workflow_call`, is a stale or mistaken entry. It changes no judgement today, but a later file with that name would inherit repo-only trust silently. With this feature the gate fails on such an entry.

**Why this priority**: Narrowest gap: a register with one entry, which no current mistake affects.

**Independent Test**: Add a register entry naming a workflow that does not exist, then one naming a workflow without a `workflow_call` trigger. The gate fails on each and names the entry.

**Acceptance Scenarios**:

1. **Given** a register entry naming a file absent from `.github/workflows/`, **When** the gate runs, **Then** it fails and names the entry.
2. **Given** a register entry naming a workflow that does not declare `workflow_call`, **When** the gate runs, **Then** it fails and names the entry.
3. **Given** the register on main, **When** the gate runs, **Then** it passes.

---

### Edge Cases

- A placement at a path that is itself inside a trusted copy (for example an extraction into `.wing-commander-pipeline/tmp`) taints that sub-path and everything below it, not the rest of the trusted copy. A placement at or below a trusted copy's own `.git/` taints the whole copy, since a planted git config or hook runs on the copy's next git operation (FR-003).
- A cleaning checkout at `.` (the default `clean: true`) still replaces every tree below it, as today, and its trust decides the result, with one exception: a trusted cleaning checkout at `.` after a non-git untrusted placement at `.` restores trust only when a recognised removal comes first, as for any nested copy (FR-003; round-3 clarification answer Q2, option 1, 2026-12-04).
- A placement whose target the gate cannot determine (a computed path, a variable the gate cannot resolve) is treated as a placement at the workspace root `.`, the widest path, so it taints every tree and the gate fails closed (FR-016). (Owner decision, clarification Q3, option 1, 2026-12-04.) A variable whose value is a literal in the step's, the job's or the enclosing composite's `env:` is resolved to that value first; only a variable with no such literal value falls back to `.` (FR-016; clarification answer, Q1 option 2, 2026-12-04). A variable the `run:` script reassigns, or any variable after an earlier step in the job writes `$GITHUB_ENV`, is not resolved to its literal and falls back to `.` (FR-016; round-3 clarification answer Q3, option 1, 2026-12-04).
- A `run:` step that copies or extracts to an absolute path outside the workspace places nothing a `./` reference can resolve into, as spec 132 FR-016a already says. A target prefixed with `${{ runner.temp }}`, `$RUNNER_TEMP` or `${RUNNER_TEMP}` is recognised as such a path, not as an unresolved one, unless it has a `..` component; any other absolute path is treated as unresolved and applied at `.` (FR-016).
- A conditional or `continue-on-error` placement step is treated as having run: the gate does not try to evaluate `if:` expressions. A restoring step is held to the opposite rule (FR-003): it counts only when it is sure to run whenever the placement did, and only for later `./` steps that cannot run after it was skipped or failed (no status check other than `success()` — no `always()`, `!cancelled()`, `cancelled()`, `failure()`, or negated or compared `success()` — unless gated on the success of every restoring step, both the removal and the cleaning re-checkout after a non-git placement; round-4 clarification answer Q1, option 1, and round-5 answer, option 1, 2026-12-04).
- An earlier step counts as writing `$GITHUB_ENV` (FR-016) only when its `run:` text, or the `run:` text of a walked local composite step, names `GITHUB_ENV`. A write made by a script the step calls, or by a remote action, is not seen; the contract names this limit (FR-014; round-4 clarification answer Q2, option 1, 2026-12-04).
- A local composite referenced from several jobs is judged separately in each job's context.
- Absolute or `..` paths that leave the workspace after normalisation are not placements in the workspace.

## Requirements *(mandatory)*

### Functional Requirements

**Placements reach every tree they enclose (gap a)**

- **FR-001**: A placement of untrusted content at a path MUST make every tree at or below that path untrusted, whether or not the placement cleans the directory first. Trees placed earlier at a path that does not lie at or below the placement keep their trust.
- **FR-002**: FR-001 MUST apply to every placement kind the gate recognises: artifact download, archive extraction, copy or move (`cp` with any flags, `mv`, `rsync`, as FR-005 lists), cache restore, `actions/checkout` with `clean: false`, and a `run:` step that checks out or switches to another ref or run's files.
- **FR-003**: A trusted copy tainted by FR-001, whether nested or at the workspace root `.`, MUST stay untrusted after the untrusted placement at its path or an enclosing one until a later step, before the `./` step that uses it, restores its trust by one of exactly two means: (i) a fresh checkout of the trusted copy at that path with cleaning on (`clean: true`, the default) — after a git checkout-style placement (listed below) the checkout alone restores trust; after any other placement kind (artifact download, archive extraction, copy or move, cache restore, or any placement that is not git checkout-style) it restores trust only when a recognised removal of the copy's directory (a `run:` step that deletes that directory or one enclosing it, or for the root clears the workspace; the plan fixes the recognised forms) comes after the last such placement and before the checkout, because a planted `.git/` config or hooks survive `clean: true`. This holds for every copy, the root included: a trusted cleaning checkout at `.` after a non-git untrusted placement at `.` restores nothing without that removal first (owner decision, clarification answer Q2, option 3, 2026-12-04; extended to the root by the round-3 clarification answer Q2, option 1, 2026-12-04); or (ii) a run of the recognised sidecar integrity guard (the pipeline-checkout guard, #611) over the `.wing-commander-pipeline/` sidecar, only when every placement that tainted it since it was last trusted is a git checkout-style placement made at the workspace root `.` that the guard can detect (a placement at or inside the sidecar path itself needs means (i)): `actions/checkout` with `clean: false`, or a `run:` `git checkout`, `git switch`, `git reset`, `git pull`, `git merge` or `git rebase`. The guard restores no other nested copy, and restores nothing after any other placement kind (artifact download, archive extraction, copy or move, cache restore, `git apply`/`git am`/`git stash`, `gh` downloads); those need a recognised removal followed by a cleaning re-checkout, as (i) says. (Owner decisions, clarification Q1 option B and the follow-up Q1 option 1, 2026-12-04.) A restoring step (the removal and the checkout under (i), or the guard under (ii)) counts only when its `if:` is absent or equal to the `if:` of every placement that tainted the copy since it was last trusted (as Gate 116 pins for the guard) and it is not `continue-on-error: true`; otherwise the copy stays untrusted, so the gate fails closed. (Owner decision, clarification Q2, option 1, 2026-12-04.) A restore also counts for a later `./` step into the copy only when that `./` step cannot run after the restoring step was skipped or failed: its `if:` carries no status check other than `success()` (no `always()`, `!cancelled()`, `cancelled()` or `failure()`, and no negated or compared `success()`), or it is gated on the success of every restoring step that restored the copy: both the recognised removal and the cleaning re-checkout after a non-git placement under (i), the cleaning re-checkout after a git checkout-style placement under (i), or the guard alone under (ii). Gating on only one of two restoring steps does not count. A `./` step that fails this test is judged against the copy as untrusted, and the gate fails. (Round-3 clarification answer Q1, option 1, narrowed by the round-4 clarification answer Q1, option 1, and the round-5 answer, option 1, 2026-12-04.) Any other later step leaves the copy untrusted, and a `./` reference into it MUST fail the gate. A later untrusted placement at an enclosing path taints it again.
- **FR-004**: The gate's self-test MUST replace each case that today expects a nested trusted tree to stay trusted after a non-cleaning enclosing placement with a case expecting the tree to be untrusted, MUST carry one failing case per placement kind in FR-002, and MUST carry: one passing case per FR-003 restoring means (cleaning re-checkout after a git checkout-style placement; recognised removal then cleaning re-checkout after a non-git placement; integrity guard after a git checkout-style placement over the sidecar); a failing case where the only later step is neither; a failing case where a cleaning re-checkout follows a non-git placement with no recognised removal before it; a failing case where the removal comes before the non-git placement rather than after it; a failing case where the guard follows a non-git placement kind; a failing case where the guard runs over a nested copy other than the sidecar; a failing case each for a restoring step with a differing `if:` and one with `continue-on-error: true`; a failing case where a trusted cleaning checkout at `.` follows a non-git untrusted placement at `.` with no recognised removal before it, and a passing case with the removal; and a failing case each for a later `./` step into a restored copy whose `if:` carries `always()`, `!cancelled()`, `cancelled()`, `failure()`, or a negated or compared `success()` without being gated on the success of every restoring step, with a passing case where it is so gated and a passing case where its only status check is `success()`; and, after a non-git placement restored by removal then cleaning re-checkout, a failing case each for a later `./` step with `always()` gated only on the removal's success and one gated only on the re-checkout's success, and a passing case gated on both.

**Placement forms recognised (gap b)**

- **FR-005**: A `run:` step MUST be read as a placement when it changes the working tree to another ref's or run's content by any of: `git checkout`, `git switch`, `git reset --hard`, `git restore --source`, `git pull`, `git merge`, `git rebase`, `git am`, `git apply`, `git stash pop`/`apply`, `gh pr checkout`, `gh run download`, `gh release download`, archive extraction, `cp` with any flags (single-file or recursive), `mv`, or `rsync`. The placement path MUST honour `git -C <dir>`, every `cd`, `pushd` and `popd` that comes before the placement in the step, in order (not only a leading one), the step's `working-directory`, and an explicit extraction, copy or move target. A directory change the gate cannot follow puts every later placement in that step at the workspace root `.`. (Owner decision, clarification Q4, option 1, 2026-12-04.)
- **FR-006**: Every placement a single `run:` step makes MUST be applied, in the order they appear in the step; recognising one placement MUST NOT stop the gate from reading the rest of the step.
- **FR-007**: Action names the gate recognises (`actions/checkout`, `actions/download-artifact`, `actions/cache`, `actions/cache/restore`) MUST be matched without regard to letter case, as GitHub resolves them.
- **FR-008**: A placement path written with the workspace expression or variable (`${{ github.workspace }}`, `$GITHUB_WORKSPACE`, `${GITHUB_WORKSPACE}`), alone or followed by a sub-path, MUST be read as the corresponding workspace-relative path.
- **FR-016**: Before deciding a target is unresolved, the gate MUST resolve each environment-variable reference in it (`$NAME`, `${NAME}`, `${{ env.NAME }}`) whose value is a literal in the `env:` of the step, the job or the enclosing local composite, nearest scope first, to that literal. A variable MUST NOT be resolved to its `env:` literal, and is treated as unresolved, when the `run:` script that uses it assigns it, or when any earlier step in the job (including a step of a called local composite) writes to `$GITHUB_ENV`, because either can override the literal at run time. (Round-3 clarification answer Q3, option 1, 2026-12-04.) An earlier step counts as writing `$GITHUB_ENV` only when its own `run:` text, or the `run:` text of a walked local composite step, names `GITHUB_ENV`; a write from a script the step calls or from a remote `uses:` action is not seen, and the contract names that limit (FR-014). (Round-4 clarification answer Q2, option 1, 2026-12-04.) A placement whose target the gate still cannot resolve to a workspace-relative path or to a recognised outside-workspace path MUST be applied at the workspace root `.`, so the gate stays fail-closed for every other variable. (Clarification answer, Q1 option 2, 2026-12-04.) A target prefixed with `${{ runner.temp }}`, `$RUNNER_TEMP` or `${RUNNER_TEMP}` MUST be recognised as outside the workspace and place nothing. (Owner decision, clarification Q3, option 1, 2026-12-04.) A temp-prefixed target with any `..` component, and any absolute path not under a recognised temp root, MUST instead be treated as unresolved and applied at `.`, since the gate cannot know the workspace's absolute path.

**Composites walked in the calling job (gap c)**

- **FR-009**: When a job step uses a local composite action (`./...` resolving to a directory with an `action.yml` or `action.yaml`), the gate MUST walk that composite's steps in order, applying their placements to the calling job's trees and judging their `./` references against those trees, at the point of the call. Nested local composites MUST be walked the same way.
- **FR-010**: A local composite the gate cannot read or parse, or a cycle of local composites, MUST fail the gate and name the composite. Composite resolution MUST read the composite from this repository's checked-in tree, the tree the gate is run on: a `./` reference that resolves inside a trusted copy placed at a sub-path (for example `.wing-commander-pipeline/` or `.wc-pristine-repo/`) is read against the checked-in tree at its path relative to that copy's root, so such calls on main are readable and FR-010 stays consistent with FR-013 and SC-002 (the plan fixes the exact mapping rule; round-3 clarification answer, 2026-12-04), and a reference already reported as exposed need not be walked.
- **FR-011**: An exposure found inside a composite MUST name the calling workflow, job and step, and the composite step that placed or used the tree.

**Repo-only register validated (gap d)**

- **FR-012**: Each entry in the repo-only register MUST name a workflow file that exists under `.github/workflows/` and declares a `workflow_call` trigger. The gate MUST fail on any entry that does not, naming the entry and the reason.

**Rollout**

- **FR-013**: When this feature merges, the gate MUST pass on main. Any job on main that the tightened gate flags MUST be fixed under this feature, or, if fixing it would add an input, secret or output to a published stage, raised to the owner (spec 132 FR-015 applies unchanged). A flagged job MUST NOT be waived to make the gate pass. The plan stage MUST report how many jobs on main the tightened gate still flags after FR-016's `env:` resolution, naming each, before implement starts. (Clarification answer, Q1 option 2, 2026-12-04.)
- **FR-014**: The gate's live contract (`specs/132-workflow-trigger-security/contracts/untrusted-checkout-gate.md`), its docstring, and the Gate 178 entry in `docs/reference.md` MUST describe the new rules: enclosing placements taint nested trees, the two restoring means and their limits (FR-003, including the removal a non-git placement needs before a cleaning re-checkout, at the root as at a nested path, and the condition on later `./` steps' `if:`), the recognised placement forms, `env:` literal resolution, the run-time overrides that disable it, and unresolved targets (FR-016), composite walking, and the register checks. The contract MUST name explicitly the remaining limit of FR-005: a `run:` command outside its fixed list that writes into the workspace is not read as a placement; and the matching limit of FR-016: a `$GITHUB_ENV` write made by a script a step calls or by a remote action is not seen, so only a step whose own `run:` text (or a walked composite step's) names `GITHUB_ENV` disables `env:` literal resolution.
- **FR-015**: Every new failure branch (FR-001 per placement kind, FR-003 per restoring condition, FR-005 to FR-008 and FR-016 per form, including a target resolved through each `env:` scope, one with no literal value, one the `run:` script reassigns and one after an earlier `$GITHUB_ENV` write, FR-009 to FR-011, FR-012 per reason) MUST be exercised by a self-test case that fails when its rule is removed. The real-tree mutations the self-test already runs MUST keep passing.

### Key Entities

- **Tree**: a workspace path with the trust of whatever last placed content there; a placement at a path affects every tree at or below it.
- **Placement**: a step, or one command inside a `run:` step, or a step of a called local composite, that writes content into the workspace at a path.
- **Trusted copy**: as spec 132 FR-016a defines it, unchanged by this feature.
- **Repo-only register entry**: a workflow file name that must exist and declare `workflow_call`.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: All 4 gap classes named in the request (a to d) and each of the 5 forms listed under (b) have at least one self-test case that the gate before this feature would have passed and the gate after it fails.
- **SC-002**: The gate passes on main at merge, with no new waiver, allowlist entry or exemption added to make it pass.
- **SC-003**: 100% of the local composites on main that contain a placement step are walked by the gate, as shown by an audit listing that the gate can print.
- **SC-004**: Removing any single new rule from the gate makes at least one self-test case fail.

## Assumptions

- The issue's claim that no workflow on main is exposed through these gaps today is taken as the starting point; FR-013 handles any job the tightened gate flags anyway.
- `git checkout` of another ref at an enclosing path can overwrite ignored files, so it is not assumed unable to reach a nested trusted copy (FR-003). Live stage workflows that run `git checkout`/`git switch` at the workspace root while the `.wing-commander-pipeline/` sidecar is present keep passing only where a cleaning re-checkout of the sidecar or the #611 integrity guard (with no differing `if:` and no `continue-on-error`, FR-003) runs before the sidecar's `./` steps; any that do not are handled under FR-013. The guard is trusted only after the git checkout-style placements it can detect, because it cannot see an overwrite by any other placement kind.
- The fixed list of commands in FR-005 is read as the working-tree-changing set. A command outside that list is not treated as a placement; widening to "any unrecognised `run:` step" would flag nearly every job and is out of scope. The contract records this as a known limit (FR-014).
- Composite walking covers local composites only (`./` references). Remote actions and reusable workflows are not walked; a reusable workflow runs in its own job with its own workspace.
- Gates 104 and 125 keep only their own trusted-copy step checks, as spec 132 left them; this feature does not move rules between gates.
- This feature does not change the published contract: no stage workflow input, secret or output changes. A required restructuring that would is raised to the owner (FR-013).
- Live `cp`/`mv` steps write to environment-variable targets (for example in `wing-commander-chain-stop-notice`, `implement.yml`, the stage-findings and containment composites). FR-016 resolves those whose value is a literal in a step, job or composite `env:`, so they are read at their real path; any that remain unresolved fall back to `.` and are handled under FR-013, with the plan stage reporting the remaining count first. (Clarification answer, Q1 option 2, 2026-12-04.)
- A non-git placement over a nested trusted copy can write that copy's `.git/` config or hooks, which a `clean: true` checkout does not remove, so a cleaning re-checkout restores trust after one only when a recognised removal of the copy's directory comes first (FR-003; owner decision, Q2 option 3, 2026-12-04).
- An `env:` literal can be overridden at run time by a reassignment in the `run:` script or a `$GITHUB_ENV` write in an earlier step; FR-016 then treats the variable as unresolved rather than trusting the literal (round-3 clarification answer Q3, option 1, 2026-12-04). Only `$GITHUB_ENV` writes named in a step's own `run:` text (or a walked composite step's) are seen; writes from called scripts and remote actions are a known limit the contract records, as FR-005's fixed command list is (round-4 clarification answer Q2, option 1, 2026-12-04).

# Feature Specification: Run a candidate Spec Kit release only in jobs that hold no credential for this repository

**Feature Branch**: `spec-draft/136-candidate-credential-isolation`

**Created**: 2026-11-29

**Status**: Draft

**Input**: User description: "Spec Kit updater: run a candidate Spec Kit release only in jobs that hold no token for this repository" (lifecycle issue #1350). A Spec Kit release this repository has not yet adopted (a *candidate*) runs only in jobs that hold no credential for this repository — the candidate's CLI, its scripts, and the agent that drives a scaffold built from it. Work that needs this repository's App token (opening the version-bump PR, labelling and commenting on the issue, pushing branches) runs in separate jobs that run no candidate code and no agent, and that read the candidate jobs' results as artifacts. Today, in the updater workflow, `prepare` (runs the candidate's `specify init`), `verify` (runs the candidate's scripts in an isolated worktree) and `e2e-stage` (scaffolds the candidate into the scratch repository; its agent runs the scaffold's scripts) each begin with the Wing Commander context step, which puts the App token in the job's environment. In the 30 days to 2026-11-27, candidate code ran in 7 of 32 scheduled or dispatched updater runs, and `e2e-stage` ran in 2.

## Definitions

- **Candidate**: a Spec Kit release the updater has detected but this repository has not adopted (its version bump has not merged).
- **Candidate code**: anything that comes from the candidate release and is executed: its CLI, its scripts, its templates when rendered by its own tooling, and any agent session that drives a scaffold built from it.
- **Candidate job**: a job in which candidate code executes.
- **Repository credential**: anything that grants write access to this repository or can be turned into such access: the App installation token, the App ID and private key that mint it, and any other token with write scope on this repository. The job's default `GITHUB_TOKEN` at write scope counts; at read-only scope it does not.
- **Credentialed job**: a job that holds a repository credential and acts on this repository (opens or updates the version-bump PR, labels or comments on an issue, pushes a branch).
- **Candidate result**: what a candidate job hands on — the version-bump diff, the verification outcome, the end-to-end outcome and their diagnostics — passed as an artifact.

## Clarifications

### Session 2026-11-29

- Q: Does the push to the scratch repository stay in the candidate job, holding only the scratch-scoped token, or move to a separate credentialed job that pushes the agent's result from an artifact? → A: A separate credentialed job pushes the agent's result from an artifact, after checking it as data; the candidate job holds no write token at all (same shape as spec 095's gate-suite job). See FR-007.
- Q: Does the rule cover only the Spec Kit updater workflow, or every workflow in this repository that can execute an unadopted Spec Kit release? → A: Every such workflow. Only the updater does today, so the wider scope changes no behaviour now and covers any later path. See FR-010.
- Q: What Actions-minutes cost is acceptable for splitting jobs? → A: Any number of extra jobs; isolation comes first. Runs with no candidate code add nothing (FR-009). See FR-011.

### Session 2026-12-01

- Q: Does FR-002 forbid every agent session in a credentialed job (which also splits evaluate-path and comment-reply), or only agent sessions that drive candidate code or read candidate results? → A: Only agent sessions that drive candidate code or read candidate results. FR-002 and FR-008 are narrowed accordingly; `evaluate-path` and `comment-reply` are unchanged. See FR-002, FR-008.
- Q: When a credentialed job is re-run after "Re-run failed jobs" and the candidate job is carried over, should the candidate artifact's attempt stamp match the current attempt or the attempt the producing job reports? → A: The attempt the producing job reports, as spec 034's diagnostics-attempt does. A re-run of a failed credentialed job proceeds on the carried-over result; a leftover artifact from an earlier attempt than the producing job reports is still refused. See FR-004.
- Q: May a credentialed job read a candidate job's outputs in `if:` conditions and `env:` (never in `run:` text), or must every candidate result travel only as an artifact? → A: It may read them in `if:` and `env:`, never interpolated into `run:` text, and validates each value as data against a fixed set. A candidate job's output is the candidate job's claim, never proof. See FR-003.
- Note for the plan stage (owner, 2026-12-01): `id-token: write` is not allowed in a candidate job (FR-001). Since the first review round, #1432 made the updater's `verify` job credential-free under Gate 152, and #1433 (open) proposes the same for `prepare` and `e2e-stage`; the plan takes these as its starting point.

### Session 2026-12-03

- Q: What must a credentialed job do differently to treat a candidate job's output as "the candidate job's claim, never proof" (FR-003)? → A: An output alone never triggers an action. A credentialed job acts on a pass only when the FR-004-validated artifact records the same outcome, and refuses visibly when the output and the artifact disagree. An output of `passed=true` with a missing or failing artifact is refused and reported. See FR-003, SC-004.
- Q: When a candidate job's output claims a failure and its result artifact is missing or fails validation, does the credentialed job run today's failure arm or refuse the result like a pass claim? → A: Today's failure arm. FR-003's rule that an output alone never triggers an action governs acting on a pass; a failure claim takes today's failure arm (the `auto-update:failed` label and the `failed=<version>` hold) with or without a valid artifact, so a failure keeps failing closed. See FR-003, Edge Cases.
- Q: Does FR-009/SC-005's "no added jobs" count a new job that is defined but skipped on a run with no candidate? → A: No; count only jobs that run. Settled by an earlier decision: the owner merged #1433, which added `prepare-candidate`, `e2e-scaffold` and `e2e-agent`, all three shown as skipped on a run with no candidate. A run with no candidate runs no job and spends no Actions minutes beyond today. See FR-009, SC-005.
- Note for the plan stage (owner, 2026-12-03): #1432, #1442 and #1433 are all merged. On main the updater's `verify`, `prepare-candidate`, `e2e-scaffold` and `e2e-agent` jobs are credential-free and listed under Gate 152, and `e2e-stage` is the credentialed job that pushes to the scratch repository. So FR-001, FR-002, FR-007's job split and most of FR-008 describe main as it is. What remains to build is the result validation (FR-004), the version-bump path allowlist (FR-005), the output-and-artifact agreement (FR-003), the contract amendments (FR-012), and whatever of FR-008's gate Gate 152 does not already hold.

### Session 2026-12-04

- Q: When a credentialed job refuses a candidate's pass (FR-003/FR-004) or rejects its diff (FR-005), does that refusal take today's failure arm, with the `auto-update:failed` label and the `failed=<version>` hold? → A: Yes. Every refusal (FR-003/FR-004) or rejection (FR-005) takes today's failure arm, whichever job detects it: the `auto-update:failed` label and the `failed=<version>` hold, until a maintainer removes the label. This fails closed, follows the 2026-12-03 answer that failures keep failing closed, and stops a held version re-running `evaluate-path`'s agent every day. See FR-003, FR-004, FR-005, FR-013.
- Q: When `e2e-stage` refuses `e2e-agent`'s pass claim (artifact missing, invalid or disagreeing), does the end-to-end tier fail, or does it stay non-gating like today's best-effort push? → A: It gates. The refusal fails `e2e-stage` (or makes its relayed `passed` false), so `verify`'s end-to-end tier fails and the candidate takes the failure arm. FR-012's amendment of spec 034's contract includes this change. See FR-007, FR-012, FR-013.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - A candidate never runs beside this repository's write credential (Priority: P1)

As the repository owner, when the updater picks up a new Spec Kit release, I want the release's code — and any agent driving it — to run where it cannot write to this repository, so that a compromised or broken release cannot push to, comment on, or relabel anything here before I have reviewed its version bump.

**Why this priority**: This is the rule the feature exists for. Everything else is how the results still reach the PR.

**Independent Test**: Trigger an updater run against a candidate release and inspect every job that executed candidate code: none of them had a repository credential in its environment, secrets, inputs or files, and the job's default token was read-only.

**Acceptance Scenarios**:

1. **Given** a new candidate release, **When** the updater builds the version-bump diff, **Then** the candidate's CLI runs in a job with no repository credential, and the diff leaves that job only as an artifact.
2. **Given** the diff from scenario 1, **When** the candidate's scripts are verified, **Then** the verification runs in a job with no repository credential.
3. **Given** a candidate that triggers the end-to-end stage, **When** the candidate is scaffolded and its agent runs, **Then** that job holds no repository credential and no scratch-scoped token (the model-provider token the agent needs is not a repository credential), and the agent's result reaches the scratch repository only through a separate credentialed job that pushes it from an artifact.
4. **Given** any candidate job, **When** it tries to write to this repository through any means it has, **Then** the write is refused for lack of credentials.

---

### User Story 2 - The updater still opens and reports on the version-bump PR (Priority: P1)

As the repository owner, I want the updater to keep doing everything it does today — opening the version-bump PR, posting verification and end-to-end results, labelling and commenting on the issue — with the work that needs write access done by jobs that run no candidate code and no agent.

**Why this priority**: Isolation that loses the updater's output is a regression; both stories are needed for the feature to ship.

**Independent Test**: Run the updater against a candidate that passes verification and one that fails it; compare the PR, labels, comments and branches produced with those the current updater produces for the same inputs.

**Acceptance Scenarios**:

1. **Given** candidate results uploaded by the candidate jobs, **When** a credentialed job runs, **Then** it opens or updates the version-bump PR and posts outcomes equivalent to today's.
2. **Given** a credentialed job, **When** it acts, **Then** it executes no candidate code and starts no agent session that drives candidate code or reads candidate results; it treats the candidate results, and any candidate job output it reads in `if:` or `env:`, as data only.
3. **Given** a candidate result that is missing, malformed, from another run, stamped with a run attempt other than the one its producing job reports (FR-004), or larger than the expected bound, **When** a credentialed job reads it, **Then** it refuses to act on it, reports the refusal visibly (as a failed check or an issue comment) rather than silently proceeding or silently skipping, and the candidate takes today's failure arm (FR-013).
4. **Given** a diff artifact, **When** the credentialed job applies it, **Then** it confines the change to the paths a version bump is allowed to touch, and rejects a diff that touches anything else (for example, workflows, anything under `.github/actions/` other than the preflight action's `SPECKIT_SUPPORTED_VERSION` constant, anything under `.claude/` other than `.claude/skills/speckit-*`, or `.specify/memory/`), and the candidate takes today's failure arm (FR-013).
5. **Given** a candidate job whose output claims a pass (for example `passed=true`), **When** the candidate result artifact is missing, fails validation, or records a different outcome, **Then** the credentialed job does not act on the pass, refuses and reports the disagreement visibly, and the candidate takes today's failure arm (FR-013).
6. **Given** `e2e-stage` refuses `e2e-agent`'s pass claim (artifact missing, invalid or disagreeing), **When** `verify` reads the end-to-end outcome, **Then** the end-to-end tier fails and the candidate takes today's failure arm (FR-007, FR-013).

---

### User Story 3 - A later edit cannot reintroduce the credential (Priority: P2)

As a maintainer, I want a gate that fails when a job that runs candidate code is given a repository credential, so the rule survives future edits to the updater.

**Why this priority**: Without a gate the rule lasts until the next edit (CLAUDE.md, "Shared logic has exactly one home").

**Independent Test**: In a scratch copy of the workflow, add the Wing Commander context step, an App secret, or a write-scoped permission to a candidate job; the gate fails and names the job. Remove it; the gate passes.

**Acceptance Scenarios**:

1. **Given** any workflow in this repository that can execute an unadopted Spec Kit release (today only the updater), **When** a candidate job gains a repository credential by any route (context step, secret reference, App-token action, write permission including `id-token: write`, credential-bearing input), **Then** the gate fails naming the job and the route.
2. **Given** a credentialed job, **When** it gains a step that executes candidate code, starts an agent session that drives candidate code or reads candidate results, or interpolates a candidate job's output into `run:` text, **Then** the gate fails.
3. **Given** a new job that runs candidate code but is not yet declared as a candidate job, **When** the gate runs, **Then** it fails rather than passing it unchecked.

---

### Edge Cases

- A candidate job fails partway: the credentialed job must still report the failure on the issue/PR from what the candidate job uploaded (or from the absence of an upload), as today.
- A credentialed job refuses a pass claim or rejects a diff: the candidate takes today's failure arm (the `auto-update:failed` label and the `failed=<version>` hold) exactly as a failed verification does, until a maintainer removes the label (FR-013); a refused end-to-end pass claim fails the end-to-end tier (FR-007).
- "Re-run failed jobs" carries a passed job's outputs and artifacts into the next attempt; a re-run credentialed job proceeds on the carried-over candidate result whose stamp matches the attempt the producing job reports, and refuses an artifact left over from any earlier attempt (FR-004).
- A patch release that skips the end-to-end stage: fewer candidate jobs run, and the credentialed jobs still act correctly.
- No candidate is found: no candidate jobs run, and the run runs no job and spends no Actions minutes beyond today (jobs defined but shown as skipped do not count).
- The candidate agent writes something into its artifact that looks like instructions: the credentialed job treats it only as data and never executes or interprets it.
- An adopted release (after the version-bump PR merges) runs in stages with credentials as it does today; this feature applies only before adoption.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: Every job that executes candidate code MUST hold no repository credential: no App token, no App ID or private key, no write-scoped default token, no `id-token: write` permission, no scratch-scoped token (FR-007), and no input or file that carries one.
- **FR-002**: Every job that holds a repository credential MUST execute no candidate code and start no agent session that drives candidate code or reads candidate results. Agent sessions that do neither (for example `evaluate-path` and `comment-reply`) are unchanged by this feature.
- **FR-003**: Candidate jobs MUST pass their results (diff, verification outcome, end-to-end outcome, diagnostics) to credentialed jobs as artifacts. A credentialed job MAY read a candidate job's outputs in `if:` conditions and `env:`, but MUST NOT interpolate them into `run:` text; it MUST validate each such value as data against a fixed set of allowed values, and MUST treat it as the candidate job's claim, never as proof of an outcome: an output alone MUST NOT trigger acting on a pass. A credentialed job MUST act on a pass only when the candidate result artifact, validated per FR-004, records the same outcome; when the output and the artifact disagree, or the output claims a pass and the artifact is missing or fails validation, it MUST refuse to act, report the refusal visibly, and take today's failure arm (FR-013). A failure claim takes today's failure arm (the `auto-update:failed` label and the `failed=<version>` hold) whether or not its artifact is present and valid.
- **FR-004**: A credentialed job MUST validate a candidate result before acting on it: present, well-formed against a declared shape, produced by the same run, stamped with the run attempt the producing job reports (as spec 034's diagnostics-attempt does), and within a size bound. A re-run of a failed credentialed job whose candidate job was carried over MUST proceed on the carried-over result; an artifact left over from an earlier attempt than the producing job reports MUST be refused. A result that fails validation MUST stop the action, be reported visibly, and take today's failure arm (FR-013).
- **FR-005**: A credentialed job applying a candidate's version-bump diff MUST reject any diff that touches a path outside the set a version bump may change, or that changes the preflight action file anywhere other than its `SPECKIT_SUPPORTED_VERSION` constant (User Story 2, scenario 4), MUST report the rejection, and MUST take today's failure arm (FR-013). The set a version bump may change is exactly: every path under `.specify/` except `.specify/memory/`; every path under `.claude/skills/speckit-*/`; and the preflight action file (`.github/actions/wing-commander-preflight/action.yml`), within its `SPECKIT_SUPPORTED_VERSION` constant only. (The four most recent merged version bumps, #1149, #1157, #1232 and #1324, touched only paths in this set.)
- **FR-006**: For candidate results that pass the checks of FR-003 to FR-005, the updater MUST continue to produce the same externally visible results as today for the same inputs: the version-bump PR, its verification and end-to-end outcomes, issue labels and comments, and pushed branches.
- **FR-007**: The end-to-end stage's push to the scratch repository MUST run in a separate credentialed job that pushes the agent's result from an artifact, after validating it as data (FR-004). The candidate job MUST hold no write token at all — neither a repository credential nor the scratch-scoped token. This is the same shape as spec 095's gate-suite job. When the credentialed job refuses the candidate job's pass claim (FR-003/FR-004), the refusal MUST gate: it fails that job (or makes its relayed `passed` false), so `verify`'s end-to-end tier fails and the candidate takes today's failure arm (FR-013). It no longer stays non-gating like today's best-effort push.
- **FR-008**: A gate MUST fail when a candidate job holds a repository credential or the scratch-scoped token by any route, when a credentialed job executes candidate code or starts an agent session that drives candidate code or reads candidate results, when a credentialed job interpolates a candidate job's output into `run:` text, or when a job that executes candidate code is not classified as either; the gate MUST be one of the PR-time gates the local gate runner runs.
- **FR-009**: A run with no candidate MUST run no job beyond those that run today, and spend no Actions minutes beyond today. A job that is defined but skipped on such a run does not count.
- **FR-010**: The rule (FR-001 to FR-005) and its gate (FR-008) MUST cover every workflow in this repository that can execute an unadopted Spec Kit release. Today only the Spec Kit updater workflow does (candidate jobs `prepare-candidate`, `verify`, `e2e-scaffold` and `e2e-agent`), so the wider scope changes no behaviour now; a workflow that later gains such a path is covered without a further change to the rule.
- **FR-011**: Candidate runs MAY add any number of extra jobs and Actions minutes needed to isolate candidate code; isolation takes precedence over cost. Runs with no candidate still run no job beyond those that run today and spend no minutes beyond today (FR-009).
- **FR-012**: The reference documentation that lists the updater's jobs and switches MUST be updated in the same change to describe the candidate/credentialed split. The live contracts that describe the candidate and credentialed jobs (`specs/034-e2e-verification-tier/contracts/e2e-verification-tier.md` and `specs/027-auto-update-spec-kit/contracts/auto-update-spec-kit-workflow.md`, which since #1433 already describe the `prepare-candidate`/`prepare` and `e2e-scaffold`/`e2e-agent`/`e2e-stage` split, with the scratch branch's reset and scaffold push in the credentialed `e2e-stage`) MUST be amended in the same change to describe the candidate result validation (FR-004), the version-bump path allowlist (FR-005), the output-and-artifact agreement (FR-003), the failure arm every refusal or rejection takes (FR-013), and, in spec 034's contract, that `e2e-stage`'s refusal of `e2e-agent`'s pass claim fails the end-to-end tier (FR-007).
- **FR-013**: Every refusal of a candidate's pass (FR-003/FR-004) and every rejection of its diff (FR-005), whichever job detects it, MUST take today's failure arm: the `auto-update:failed` label and the `failed=<version>` hold, which stays until a maintainer removes the label. As with today's hold, a held version is not re-run through `evaluate-path`'s agent each day while the hold stands.

### Key Entities

- **Candidate job**: a job that executes candidate code; holds at most read-only access to this repository and, where needed, a model-provider token; holds no write token of any kind (FR-007).
- **Credentialed job**: a job that holds this repository's App token, or the scratch-scoped token for the end-to-end push; runs only this repository's adopted code.
- **Candidate result artifact**: diff, verification outcome, end-to-end outcome and diagnostics; stamped with run ID and run attempt; validated before use.
- **Version-bump path allowlist**: the set of paths a version-bump diff may touch, as FR-005 names it.
- **Job classification**: the declaration the gate reads that marks each job as candidate or credentialed.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: In every updater run that executes candidate code after the change, 0 candidate jobs hold a repository credential, verified from the run's job definitions and logs.
- **SC-002**: For candidate runs replayed on the same inputs before and after the change, whose candidate results pass the checks of FR-003 to FR-005, 100% of the PRs, labels, comments and branches produced match in content.
- **SC-003**: Introducing a repository credential into any candidate job, by each of the routes named in User Story 3, acceptance scenario 1, makes the gate fail in 100% of attempts.
- **SC-004**: A tampered, stale or oversized candidate result is refused and reported in 100% of test cases, and never silently applied; so is a candidate job output of `passed=true` whose candidate result artifact is missing, fails validation, or records a different outcome. In 100% of those cases, and of rejected diffs (FR-005), the candidate takes today's failure arm (FR-013), and a refused end-to-end pass claim fails the end-to-end tier (FR-007).
- **SC-005**: Runs with no candidate (25 of 32 in the 30-day sample) run no job beyond those that run today and spend no Actions minutes beyond today; jobs defined but shown as skipped do not count.

## Assumptions

- The model-provider OAuth token the agent needs is not a repository credential: it grants no access to this repository.
- The scratch-scoped App token, minted for the scratch repository only, is not a repository credential for this repository, but it is still a write token; per FR-007 no candidate job holds it, and only the credentialed scratch-push job does.
- A read-only default `GITHUB_TOKEN` (to check out this repository and the pipeline) is acceptable in a candidate job.
- Artifacts are the only transfer channel; their contents are untrusted data to the credentialed job.
- Once a release is adopted, its code runs in every stage with credentials as it does today; this feature does not change that.
- Behaviour of the updater for consumers that call it as a reusable workflow stays compatible; the published contract does not change.
- Starting point (as of 2026-12-03): #1432, #1442 and #1433 are merged. On main the updater's `verify`, `prepare-candidate`, `e2e-scaffold` and `e2e-agent` jobs are credential-free and listed under Gate 152, and `e2e-stage` is the credentialed job that pushes to the scratch repository. FR-001, FR-002, FR-007's job split and most of FR-008 therefore describe main as it is; what remains to build is FR-004's result validation, FR-005's path allowlist, FR-003's output-and-artifact agreement, FR-013's failure arm for refusals and rejections (with FR-007's gating end-to-end refusal), FR-012's contract amendments, and whatever of FR-008's gate Gate 152 does not already hold. The plan builds on these rather than redoing them.

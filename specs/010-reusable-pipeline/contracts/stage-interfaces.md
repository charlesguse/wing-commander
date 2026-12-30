# Contract: Published Stage Interfaces

The `workflow_call` signature of every published stage. Input/secret names
below are normative; implementation may add inputs but may not remove or
repurpose these without a major version bump (see [versioning.md](versioning.md)).

## Conventions shared by all stages

**Secrets** (declared by every stage that runs an agent or writes to the repo):

| Secret | Required |
|---|---|
| `claude-code-oauth-token` | one of the two Claude credentials (agent stages) |
| `anthropic-api-key` | one of the two Claude credentials (agent stages) |
| `speckit-app-id` | yes — GitHub App identity for pushes/PRs/comments |
| `speckit-app-private-key` | yes |
| `container-registry-username` | no — meaningful only when `container-image` is set. Reaches every job of the stage, not only the `verify-image-prerequisites` check ([`specs/044-private-registry-credentials/`](../../044-private-registry-credentials/contracts/private-registry-credentials.md)). Supplying neither this nor `container-registry-password`, or only one, is inert everywhere — no login is attempted. |
| `container-registry-password` | no — same as above. Can be a static value or a short-lived token minted by the caller's own wrapper step, before its `uses:` call to the stage. |

Credential behavior: see [credentials.md](credentials.md).

**Common inputs**:

| Input | Type | Default | Purpose |
|---|---|---|---|
| `pipeline-repo` | string | the publishing repository | Where the stage checks out its own shared composite actions, at `github.job_workflow_sha` (research D3). Only forks that republish need to set it. |
| `default-branch` | string | `""` = derive | The consuming repository's default branch. When empty, the stage derives it itself (`gh repo view --json defaultBranchRef`) — stages never assume `main` (spec edge case 3). |
| `use-bedrock` | boolean | `false` | Route the stage's agent step(s) through AWS Bedrock instead of the Anthropic API. Off by default — a zero-change no-op for Anthropic adopters ([`specs/016-bedrock-support/`](../../016-bedrock-support/contracts/bedrock-provider.md)). |
| `aws-role-arn` | string | `""` | IAM role ARN the stage assumes via OIDC for Bedrock. Required when `use-bedrock` is true. |
| `aws-region` | string | `""` | AWS region for both credential configuration and the Bedrock endpoint. Required when `use-bedrock` is true. |
| `spec-draft-prefix`, `spec-prefix`, `plan-prefix`, `tasks-prefix`, `impl-prefix` | string | per-branch-type: `spec-draft/`, `spec/`, `plan/`, `tasks/`, `impl/` | Optional per-branch-type overrides for the pipeline's branch-name prefixes, newly common across the CREATE-capable stages. Each defaults to its literal shown, so a consumer can override branch naming without touching the rest of the artifact contract. |
| `environment` | string | `""` | Name of a GitHub deployment environment (in the consuming repository) to bind every job in the stage to, applying its protection rules before any step runs. Empty is a verified true no-op — no environment applied, no gate, no deployment record ([`specs/031-stage-environment-binding/`](../../031-stage-environment-binding/contracts/environment-binding.md)). |
| `environment-deployment` | boolean | `true` | Whether binding to `environment` creates a GitHub deployment record. `true` mirrors GitHub's own default (every protection-rule type, including custom App rules, works out of the box); `false` keeps the gate but suppresses the deployment record. |
| `runner` | string | `ubuntu-latest` | Runner label(s) every job in the stage runs on. A single label, or a JSON array applied as a conjunction (e.g. `["self-hosted","linux","x64"]`) — a value starting with `[` is parsed as JSON, anything else is used verbatim ([`specs/038-runner-container-passthrough/`](../../038-runner-container-passthrough/contracts/runner-container-passthrough.md)). |
| `container-image` | string | `""` | Container image every job in the stage runs inside. Empty means no container — every job runs directly on the runner, unchanged from today. A dedicated `verify-image-prerequisites` job checks the named image for every required tool before any agent-bearing job's own container is created. |
| `extra-allowed-tools` | string | `""` | FR-001. Comma-separated tool list, same syntax as the pipeline's own `--allowedTools` values (e.g. `Bash(gh pr view:*),Read`). Added to the stage's default allowed tools — union, not replacement. Unset/empty = no addition (SC-005). ([specs/026-configurable-tool-lists](../../026-configurable-tool-lists/contracts/tool-list-inputs.md); default lists per stage below.) |
| `extra-disallowed-tools` | string | `""` | FR-002. Comma-separated tool list. Added to the stage's default disallowed tools — union, not replacement. Unset/empty = no addition (SC-005). |
| `allowed-tools-override` | string | `__unset__` (sentinel — see below) | FR-003. When set to any value other than the sentinel default (including `""`), replaces the stage's default allowed tools entirely. `""` means "replace with nothing" (an explicit, intentional empty list), distinct from leaving the input unset. |
| `disallowed-tools-override` | string | `__unset__` (sentinel — see below) | FR-004. Same semantics as `allowed-tools-override`, for the disallowed list. |

**Why a sentinel default instead of `""`** (for `allowed-tools-override`/
`disallowed-tools-override`): GitHub Actions resolves an unset optional string
`workflow_call` input to the same value as an explicitly-passed `""` — there is
no native "not provided" for strings. FR-009 requires the pipeline to tell "not
provided" (keep defaults) apart from "explicitly empty" (an intentional
replace-with-nothing). `__unset__` is reserved for this purpose; it is not a
legal tool name and a consumer should never pass it deliberately.

**Append vs. replace** (evaluated independently per direction — a stage may
append on `allowed` while replacing `disallowed`): `extra-*` layers onto the
stage's built-in defaults (union); `*-override` discards those defaults and
uses exactly the supplied list. Supplying both `extra-allowed-tools` and a
non-sentinel `allowed-tools-override` (or the disallowed equivalent) is a
conflict (FR-010) — the stage fails before any agent step runs, naming the
stage, the direction, and both values. On multi-step stages (currently only
`implement`), the four inputs are stage-scoped: they apply identically to
*every* internal agent step, each composed against that step's own defaults
(D5). See the per-stage default lists below and
[specs/026-configurable-tool-lists](../../026-configurable-tool-lists/contracts/tool-list-inputs.md).

**What the agent is *told*, not only what it is permitted**: on `implement`,
the prompt's tooling paragraph embeds a complete sentence naming the shell
commands permitted for that run, rendered from the same composed allowed and
disallowed lists the step enforces (the composite's `shell-commands` output)
rather than from a hand-maintained copy. Configuring any of the four inputs
therefore changes the prompt as well as the enforcement. The statement
excludes every command the composed disallowed list fully covers, states an
unrestricted (`Bash`) grant as permitting any command — naming any surviving
command-specific denials as exceptions rather than staying silent about the
narrowing — and distinguishes an exact-command-only grant from an
any-arguments grant for the same command; non-`Bash` entries are omitted,
since the statement is about shell commands and the other tools are conveyed
by the tool interface itself. Render contract and guarantees enumerated in
[tool-composition-action.md](../../026-configurable-tool-lists/contracts/tool-composition-action.md#outputs).

**Universal behavior**:
- `on:` is `workflow_call` **only**; stages never read `github.event` — all
  event facts arrive as inputs (research D2).
- Deterministic preflight runs before any agent step: credential invariant +
  spec-kit presence + the stage's preconditions (research D4/D7). Failure stops
  the run with a message naming the missing item and the step that provides it
  (FR-004, FR-009).
- Every agent step declares `--model` and `--max-turns` from inputs/defaults
  (constitution II) and is followed by the metrics-summary step.
- All side effects land in the consuming repository only (FR-005).
- No branch-convention hardcoding: every reference to the consuming
  repository's default branch (checkout refs, PR bases, rebase targets) uses
  the `default-branch` input or its derived value — never a literal `main`
  (spec edge case 3). The `spec-draft/`, `spec/`, `plan/`, `tasks/`, `impl/`
  branch *prefixes* are configurable-with-defaults: each is a `workflow_call`
  input on the CREATE-capable stages (and, in this repo's wrappers, a
  repository variable `WING_COMMANDER_*_PREFIX`), defaulting to the literal
  shown, and remains part of the shared artifact contract (spec assumption 5).
- Chaining is opt-in: `next-workflow`-style inputs default to `""` = no
  dispatch, so any stage runs standalone (FR-002/US2). When set, the stage
  dispatches that workflow *file in the consuming repository* via
  `gh workflow run`, using the chaining payload contract below.
- Per-spec serialization: every stage that checks out and publishes to a
  specification's `spec/NNN-slug` working branch — `rebase`, `plan`, `tasks`
  (both `mode: generate` and `mode: approved`), `implement`, and `finalize` —
  declares the same job-level `concurrency: wing-commander-<spec-dir>` group
  (`cancel-in-progress: false`), so at most one of them ever runs against a
  given specification at a time (specs/013-serialize-rebase-stages/contracts/concurrency-groups.md).

**Wrapper gate obligations** (documented, adopter-owned — constitution V
guidance shipped in docs/adoption.md): maintainer-label entry gate before
intake; commenter is a maintainer (`OWNER`/`MEMBER`/`COLLABORATOR`) and
not a bot before clarify (the clarify stage checks the triggering comment
again itself, specs/134-maintainer-only-comments);
never pass fork-PR head refs as checkout targets; commenter/reviewer is
`OWNER`/`MEMBER`/`COLLABORATOR` and not a bot before pr-conversation
(`specs/033-pr-conversation-commands/contracts/wrapper-gate.md`). No
comment-triggered stage gives the issue's own author any exception
(constitution 3.0.0, Principle V).

**Chaining payload contract**: when a stage dispatches a `next-workflow` /
`self-workflow`, the dispatch target is a *wrapper file in the consuming
repository*, and that wrapper's `workflow_dispatch` signature is therefore
part of this contract. A dispatch-target wrapper MUST declare these
`workflow_dispatch` inputs (snake_case — these are the historical dispatch
names; the wrapper translates them to the stage's kebab-case inputs):

| Dispatch target | Required `workflow_dispatch` inputs |
|---|---|
| implement wrapper (`next-workflow` of tasks; `self-workflow` of implement) | `spec_dir` (string), `issue` (string), `iteration` (string) |
| finalize wrapper (`next-workflow` of implement) | `spec_dir` (string), `issue` (string), `converged` (string) |

docs/adoption.md's wrapper examples MUST show these signatures verbatim.

## reusable-intake.yml

| | |
|---|---|
| Inputs | `issue-number` (number, required); `model` (string, default `claude-opus-5`); `max-turns` (number, default `50`) |
| Preconditions | spec-kit present in consumer checkout |
| Behavior | Allocate next feature number (scans `specs/` + open pipeline branches); fetch the issue's comments and stage only those from OWNER/MEMBER/COLLABORATOR accounts (never bots) to a data file, posting a visible notice if substantive comments existed but none qualified (specs/029-intake-issue-comments); run `/speckit-specify` against the issue title, body, and staged qualifying comments; create `spec-draft/NNN-slug` + draft spec PR to the default branch, write `spec-meta.json`, label issue (`spec:NNN-slug`, `stage:spec`), post clarification questions or ready-for-review comment |
| Outputs | `spec-dir`, `feature-num` |

## reusable-clarify.yml

| | |
|---|---|
| Inputs | `issue-number` (number, required); `comment-id` (number, required); `model` (string, default `claude-opus-5`); `max-turns` (number, default `40`) |
| Preconditions | spec-kit present; open `spec-draft/NNN-slug` PR for the issue's `spec:` label |
| Behavior | Fold the answers from the referenced comment into the draft spec PR, confirm on the issue |
| Outputs | none |

## reusable-plan.yml

| | |
|---|---|
| Inputs | `head-ref` (string) **or** `slug` (string) — one required; `merged` (boolean, default `true`); `model` (string, default `claude-sonnet-5`); `max-turns` (number, default `110`); `plan-review` (string `pr`\|`auto`, default `pr`); `next-workflow` (string, default `""`) — wrapper filename to dispatch for tasks |
| Preconditions | `specs/NNN-slug/spec.md` + `spec-meta.json` exist on the default branch; no existing `plan/NNN-slug` branch (duplicate guard) |
| Behavior | Derive+validate slug internally from `head-ref` (`spec-draft/` prefix) or take `slug` directly; create/reuse `spec/NNN-slug`; create lifecycle issue for hand-submitted specs; run `/speckit-plan`; `pr` opens a plan PR → `spec/NNN-slug` and stops — no dispatch; `auto` commits the plan directly to `spec/NNN-slug` and (if `next-workflow` set) dispatches tasks directly; either mode advances `spec-meta.json` to `plan` and flips the label; an unrecognized `plan-review` value fails open to `pr` and is surfaced (`::warning::`, step summary, lifecycle-issue comment) |
| Outputs | `spec-branch`, `spec-dir` |

## reusable-tasks.yml

| | |
|---|---|
| Inputs | `mode` (string `generate`\|`approved`, default `generate`); `head-ref` or `slug` (one required); `tasks-review` (string `auto`\|`pr`, default `auto`); `model` (string, default `claude-sonnet-5`); `max-turns` (number, default `60`); `next-workflow` (string, default `""`) — wrapper filename to dispatch for implement |
| Preconditions | `generate`: `plan.md` exists; `spec-meta.json.stage == "plan"` (or `stalled` on manual restart). `approved`: `spec-meta.json.stage == "tasks"` and `head-ref` is a `tasks/NNN-slug` branch |
| Behavior | `generate`: run `/speckit-tasks`; `auto` commits tasks.md to the spec branch and (if `next-workflow` set) dispatches implement directly; `pr` opens a `tasks/NNN-slug` PR and stops — no dispatch. `approved` (no agent work): the entry point for a merged tasks PR in `pr` review mode — validates the slug and dispatches `next-workflow` with `spec_dir`, `issue`, `iteration=1`. A `workflow_call` workflow has no triggers of its own, so the **wrapper** owns the `pull_request: closed` (base `spec/**`, head `tasks/*`, merged) trigger and calls this stage with `mode: approved` |
| Outputs | `spec-dir` |

## reusable-implement.yml

| | |
|---|---|
| Inputs | `spec-dir` (string, required); `issue-number` (number, required); `iteration` (number, required); `model` (string, default `claude-sonnet-5`); `max-turns` (number, default `180`); `max-iterations` (number, default `5`); `self-workflow` (string, default `""`) — wrapper filename for iteration N+1 re-dispatch; `next-workflow` (string, default `""`) — wrapper filename for finalize |
| Preconditions | `tasks.md` exists; `spec/NNN-slug` branch exists; `iteration <= max-iterations` |
| Behavior | One implement ⟲ converge iteration on the spec branch (deterministic convergence check, single tier-up retry on outright failure, stall marking — all internal, as today); converged or capped ⇒ dispatch `next-workflow` (if set) with `converged`; not converged ⇒ dispatch `self-workflow` (if set) with `iteration+1`; empty chaining inputs ⇒ report to issue and stop |
| Outputs | `converged` (boolean) |

## reusable-finalize.yml

| | |
|---|---|
| Inputs | `spec-dir` (string, required); `issue-number` (number, required); `converged` (boolean, required); `summary-model` (string, default `claude-haiku-4-5`); `max-turns` (number, default `20`) |
| Preconditions | `spec/NNN-slug` branch exists with commits ahead of the default branch |
| Behavior | Summarize diff + unchecked/manual tasks; open final PR `spec/NNN-slug` → default branch; comment manual-task list on issue; label `stage:review` |
| Outputs | `pr-number` |

## reusable-cleanup.yml

| | |
|---|---|
| Inputs | `head-ref` (string, required); `base-ref` (string, required); `merged` (boolean, required); `summary-model` (string, default `claude-haiku-4-5`); `max-turns` (number, default `20`) |
| Preconditions | identity-refusal check: derived slug's artifacts exist and self-identify consistently |
| Behavior | Self-select exactly one outcome from the three PR-closure shapes (teardown-done / teardown-rejected / mark-stalled) internally — wrappers pass raw PR facts on any `pull_request: closed` event; every non-matching shape is a no-op |
| Outputs | `outcome` (string) |

## reusable-rebase.yml

The stage the spec calls "auto-rebase" — `rebase` is its canonical published id.

| | |
|---|---|
| Inputs | `model` (string, default `claude-sonnet-5`); `max-turns` (number, default `50`) |
| Preconditions | none (discovers in-flight `spec/*` branches itself; empty discovery is a clean no-op) |
| Behavior | Discover → fan-out per-branch rebase onto the default branch; clean push with lease, agent conflict resolution with deterministic scope check, escalate-once marker on stuck branches — all internal, as today |
| Outputs | none |

## reusable-watchdog.yml

The run-validation-and-triage stage (`specs/015-pipeline-watchdog/`). Its
wrapper (`wing-commander-8-watchdog.yml`) owns the `workflow_run: [completed]`
trigger across all nine stage display names (including `"8 - Watchdog"` for
self-inspection) plus a `workflow_dispatch` `run-id` for manual re-inspection,
and resolves `run-id`/`run-name` before calling this stage.

| | |
|---|---|
| Inputs | `run-id` (string, required); `run-name` (string, required) — inspected run's display name; `diagnose-model` (string, default `claude-opus-5`); `diagnose-max-turns` (number, default `30`); `propose-fix-model` (string, default `claude-sonnet-5`) and `propose-fix-max-turns` (number, default `30`) — **deprecated**, accepted for v2 compatibility only: propose-fix was removed by spec 024 (FR-014) and no step reads either input; removal scheduled for the next major version, see issue #140 |
| Preconditions | none as a refusal gate — spec-slug/lifecycle-issue resolution is best-effort (a run not tied to a spec is still inspected and reported against its own run URL). The credential invariant still applies to the stage's one agent step (`watchdog.diagnose`) |
| Behavior | `collect → diagnose → triage → act`: five deterministic FR-006 collectors into one `signals.json`; one read-only `claude-opus-5` diagnose step emits zero+ Findings, each citing collector signal ids and a `class` drawn from a label-derived enum. Per Finding, `triage` runs a coexistence-suppression check, an evidence-validity gate, a signal-derived fingerprint, and a bounded, strongly-consistent `gh issue list` dedup read scoped to `pipeline-defect` + that finding's own `🐕 · <class>` label (not a search index — FR-018–FR-020 of spec 024). The dedup step records exactly one of five outcomes: `none` (file a new issue), `match-open` (comment on it), `match-closed` (reopen + comment), `data-integrity` (more than one issue carries the fingerprint — reported, never auto-acted on), and `unknown` (**the lookup itself failed** — filing is suppressed pending a maintainer's manual check, sharing no code path with `none`, so a broken lookup can never masquerade as "nothing found"). `act` performs that one remediation and always reports every Finding to the lifecycle issue. There is **no fix-proposal agent step, no rung ladder, and no guardrail config file** — the stage is a pure reporter (FR-014 of spec 024). `vars.WING_COMMANDER_WATCHDOG_PAUSED` is enforced wrapper-side, where no job starts at all; the stage-side write-suppression read of it survives only as a deprecated compatibility shim for a wrapper with no such gate (#152) — it stops writes but not work. `vars.WING_COMMANDER_WATCHDOG_SELF_DISPATCH_CAP` (default `3`) is genuinely stage-side: the run is still inspected and reported, only `act`'s write is suppressed. Identical rules apply to self-inspection (FR-018/FR-021) |
| Outputs | none (side effects only): a lifecycle-issue comment for every Finding on every run (FR-022) — the one write every path performs unconditionally — and, unless suppressed, one fingerprint-marked `pipeline-defect` issue per Finding, created/reused/reopened and labelled `pipeline-defect` + `🐕 · <class>`. **No pull request**: this stage opens none |

## reusable-auto-update-spec-kit.yml

The Spec Kit version auto-updater (`specs/027-auto-update-spec-kit/`). Like
`rebase` and `watchdog` it is an unnumbered maintenance stage with no
per-spec identity. Its wrapper (`wing-commander-auto-update-spec-kit.yml`)
owns the `schedule`/`workflow_dispatch`/`pull_request: [closed]`/`issue_comment:
[created]` triggers and the `WING_COMMANDER_AUTO_UPDATE_SPEC_KIT_PAUSED` gate,
resolving a single `trigger` input before calling this stage.

| | |
|---|---|
| Inputs | `trigger` (string, required — `scheduled`\|`dispatch`\|`pr-merged`\|`comment-reply`); `pr-number` (string); `pr-merged` (boolean, default `false`); `issue-number` (string); `comment-id` (string); `commenter-association` (string); `commenter-id` (string; accepted and ignored since spec 134); `issue-author-id` (string; accepted and ignored since spec 134); `stabilization-checks` (string, default `1`); `model` (string, default `claude-sonnet-5`) |
| Preconditions | none as a refusal gate — self-recognition is best-effort and marker-based (a `pull_request`/`issue_comment` event lacking this feature's PR/issue marker is a silent no-op; the `comment-reply` path additionally gates the commenter to a maintainer (`OWNER`/`MEMBER`/`COLLABORATOR`) replying on the App's own `auto-update:tracking` issue, and refuses with a comment a candidate not newer than the pinned version). One `concurrency: wing-commander-auto-update-spec-kit` group serializes all cycles |
| Behavior | `health-check → detect → settle → evaluate-path → prepare → verify → act` plus `pr-merged`/`comment-reply` entry jobs: re-verify the pinned version (rollback on failure); detect the latest eligible upstream release and classify the delta; run a consecutive-daily-check settle window in the lifecycle issue's body marker; one read-only agent decides clean-bump / needs-migration / ambiguous-options; prepare the version-bump diff; verify it (lightweight always, +end-to-end for minor/major) in an isolated worktree; open the version-bump PR (pass), flag the issue (fail), or open a revert PR (health-check failure) |
| Outputs | none (side effects only): lifecycle-issue comments/label (`auto-update:failed` on any failure/rollback) and a version-bump/revert PR to the default branch — **never merged by this stage** (constitution V, FR-017); the success path closes its issue only via the PR's own `Closes #N` keyword on merge |

## reusable-pr-conversation.yml

Classifies and routes a maintainer's PR conversation on an implementation PR
(`specs/033-pr-conversation-commands/`). Its wrapper
(`wing-commander-9-pr-conversation.yml`) owns the `pull_request_review:
[submitted]` / `pull_request_review_comment: [created]` / `issue_comment:
[created]` triggers, the actor gate (see "Wrapper gate obligations" above),
and event→input extraction — this stage never reads `github.event`. Unlike
every other stage, it has **no `workflow_dispatch`** entry point: purely
event-triggered.

| | |
|---|---|
| Inputs | `pr-number` (number, required); `event-kind` (string `review`\|`review-comment`\|`issue-comment`, required); `body` (string, required, untrusted); `actor-login`/`actor-association` (string, required); `comment-id`/`review-id` (number, default `0`); `thread-path`/`thread-diff-hunk` (string, default `""`); `confirm-categories` (string, default `""` — comma-separated category list, or `all`); `confirm-environment` (string, default `pr-conversation-confirm`); `confirm-timeout-minutes` (number, default `1440` — bounds how long a confirm-gated leg may wait on its `environment:` approval before GitHub cancels the job outright, specs/042-post-review-fold-loop); `model` (string, default `claude-sonnet-5`); `max-turns` (number, default `40`); `implement-workflow` (string, default `""` — the consumer's implement wrapper filename, dispatched after a fold-in and cancelled alongside the announced run by `stop`; empty = no dispatch, per the opt-in chaining convention above) |
| Preconditions | PR base is the default branch and head starts with `spec-prefix` (not `spec-draft-prefix`/`plan-prefix`/`tasks-prefix`) — otherwise the whole run short-circuits with no reply; lifecycle issue is open |
| Behavior | `classify-and-announce → act-pre → act-stop, or act → act-publish → dispatch-once + report-fold-outcomes`: PR-identity + authorized-actor gates; stage the untrusted request; a read-only agent step classifies each distinguishable request into one of nine categories (`in-scope-change`, `question`, `needs-info`, `push-back`, `new-functionality`, `small-unrelated-change`, `manual-step-permission`, `stop`, `no-action`) and drafts its route's content; a deterministic (never agent-decided) gate computes per-classification confirmation requirements against `confirm-categories`; one `IntentAnnouncement` posted per classification before any later job can start. Each classification is one matrix leg (`max-parallel: 1`) of `act-pre` (relay-risk gate and routing, no agent), then of `act-stop` for a `stop`, or of `act` (the agent, with no App token) and `act-publish` (every write, behind the leg's `confirm-environment`): `in-scope-change`/`new-functionality current-spec` fold into `tasks.md` + `spec-meta.json` and reply confirming the fold-in — dispatch itself is no longer a per-leg effect (specs/042-post-review-fold-loop D1: a per-leg dispatch could contend for the same serialization slot as the implementation cycle it started, cancelling one against the other); `new-functionality new-spec` opens a `spec-proposal`-labeled issue (never `spec-request`, which only the owner applies) and lists it on the Roadmap issue's "Proposed" list, best effort; `small-unrelated-change` opens a PR within a deterministic size backstop (≤3 files, ≤40 lines) or re-routes to a new-spec issue otherwise; `manual-step-permission` performs/explains/opens a `permission-request`-labeled PR (deduped via a conservative-bias search); `needs-info`/`push-back`/`question` reply with no mutation; `stop` cancels the run named in the most recent bot-posted `IntentAnnouncement`, plus any in-progress `implement-workflow` run on the same branch. Once every leg of `act-publish` has finished (`if: always()`), `dispatch-once` checks the branch tip against the pre-fold `base-sha`: unchanged means nothing folded and it no-ops; changed means it issues **at most one** `gh workflow run` for the consumer's `implement-workflow` (empty = no dispatch), joining the same concurrency group the `act` jobs used only after they have released it — never contending with it. Alongside it, `report-fold-outcomes` (also `if: always()`) cross-references this run's own job conclusions against git-history fold evidence to post one PR comment naming any fold-route item that died without folding cleanly ("not folded" vs. "partly folded"), posting nothing when every item folded cleanly. Every out-of-PR artifact is cross-linked from the lifecycle issue as one `OutstandingTaskItem` line |
| Outputs | none (side effects only) — `qualifies`/`spec-dir`/`slug`/`base-sha`/`concurrency-group` exist as *job*-level outputs of `classify-and-announce` for the `act` jobs/`dispatch-once`/`report-fold-outcomes`'s own use, and are deliberately not re-exported as `workflow_call` outputs a caller could read |

## Read-only inspection policy

Nine `denied-tool` occurrences on #266 shared one cause: no owner-level
statement of what a read-only inspection is allowed to look like, so every
new prompt instruction shipped a denial first and an allowlist patch second.
This section is that statement. Everything else — a stage prompt, a gate's
error message, a future spec — points here rather than restating it.

**The inspection primitive set.** Every read-capable stage's default
allowed list carries `Bash(grep:*)`, `Bash(head:*)`, `Bash(tail:*)`,
`Bash(wc:*)`, `Bash(cut:*)`. A read-capable row that omits one records why
in its own table row rather than silently drifting from its peers. No row
grants `sort` or `uniq`: both take arguments an allow rule cannot limit, and
Claude Code runs their ordinary read-only forms without a rule. Gate 200
(`verify-agent-grant-write-boundary.py`) refuses the grants.

**Compound, piped, and redirected commands.** Claude Code matches each
command in a `|`, `;`, or `&&` chain separately, so a pipe into an unlisted
primitive is denied even when every other command in the chain is allowed.
An output redirect (`>`, `>>`) or a `cd … &&` prefix is denied regardless of
list contents — these are their own shape, not the primitive that follows
them. No allowlist addition closes this family; the fix is telling the agent
to use the built-in Read/Grep/Glob tools, or a single command, for anything
multi-step. This guidance reaches every stage prompt as one appended
sentence in `wing-commander-tool-args`'s `shell-commands` output
(specs/037-rendered-tooling-list) — the same single home the permitted-
command list itself renders from, so it cannot drift per workflow.

**Read-capable stage, defined.** A stage's internal agent step is
read-capable if its job is open-ended repository exploration in service of
authoring or modifying an artifact: `intake`, `clarify`,
`plan.direct-commit`, `plan.pr`, `tasks.direct-commit`, `tasks.pr`,
`implement.cycle`, `implement.retry`. A step whose allowed list is a fixed,
narrow replay of a small command set regardless of run content is not
read-capable and is not widened by this policy:
`implement.post-progress-comment`, `finalize`, `cleanup`, `rebase`,
`watchdog.diagnose`, `pr-conversation.classify`.

**`gh api`.** No stage is granted `gh api` — it cannot be scoped to GET, and
clarify's and intake's token can write issues. Every read that once reached
for it has a sanctioned route named in that stage's own prompt: clarify's
issue-comment body is staged into the checkout by a deterministic workflow
step before the agent runs (matching specs/029-intake-issue-comments' existing
pattern for intake); plan's pull-request reads use its own `gh pr view --json`
grant. `watchdog.diagnose` once reached `gh api` through a wider `Bash(gh:*)`
grant; spec 101 removed it, and the failed jobs' logs are now staged as files
by a deterministic step. A read-only agent holds no `gh` grant; the rationale
is in `docs/agent-friendly-workflows.md` ("Read-only agents and gh").

**The gate suite.** `python .github/scripts/run-local-gates.py` is permitted
only for `implement.cycle`/`implement.retry`, run by a deterministic step
ahead of the agent step under an explicit timeout, preceded by a preflight
for its prerequisites (pyyaml, jq, actionlint) that degrades to a step-
summary note rather than a denial or a stage failure when one is missing.
A repository with no `.github/scripts/run-local-gates.py` (an adopter's)
degrades the same way, checked ahead of the tools: the preflight's
`script-exists` output is `false`, the suite is skipped, the agent prompt
says the repository has no local gate suite in place of the "already ran
once" paragraph, and the cycle-outcome artifact records `gate-suite-outcome:
"skipped"`, never `"fail"` (#935).
`CLAUDE.md`'s "Before pushing" instruction to run it is scoped to that
audience plus human/local sessions.

Occurrence-by-occurrence disposition:
[specs/051-read-only-inspection-policy/contracts/inspection-policy.md](../../051-read-only-inspection-policy/contracts/inspection-policy.md).

## Per-stage default tool lists

The `--allowedTools`/`--disallowedTools` values each agent-running stage ships
today, and against which the `extra-*`/`*-override` common inputs above compose
(specs/026-configurable-tool-lists, FR-013/SC-006). A consumer who sets none of
those four inputs gets exactly these lists (SC-005). Multi-step stages
(`plan`, `tasks`, `implement`) list one row per internal agent step; the
`step-label` is what a conflict/validation error names. `watchdog` runs a
single acting agent step (`watchdog.diagnose`) since spec 024 made it a pure
reporter; spec 110's optional diagnose shadow (`watchdog.diagnose-shadow`)
is a second, non-acting step whose lists take no `extra-*`/`*-override`
input at all (Gate 146).

Every list additionally carries `ScheduleWakeup`, `Monitor`, `SendMessage` in
its disallowed set — interactive-resume tools a one-shot Action can never
service, stripped regardless of consumer configuration (they stay functionally
inert even if an `extra-allowed-tools`/override re-adds them) — **except**
`watchdog.diagnose`, whose shipped disallowed literal omits those three (it is
already read-only via its allowed list; see footnote).

The tool-args composite also appends `Read(//proc/**)` and `Bash(*proc/*)` to
every step's disallowed list after any override (#1310; tool-composition-action.md,
Behavior step 5). The table below shows each step's literal, without them.

| Stage | Internal step (`step-label`) | Default allowed | Default disallowed |
|---|---|---|---|
| intake | `intake` | `Skill,Read,Edit(./**),Edit(/${{ steps.ctx.outputs.runner-temp }}/intake-commit-message.txt),Edit(/${{ steps.ctx.outputs.runner-temp }}/intake-pr-body.md),Glob,Grep,Bash(git status:*),Bash(git add:*),Bash(git commit:*),Bash(git checkout:*),Bash(git switch:*),Bash(.wing-commander-pipeline/.github/scripts/git_push.py:*),Bash(git branch:*),Bash(python3 -I .wing-commander-pipeline/.github/scripts/git_read.py:*),Bash(git ls-tree:*),Bash(echo:*),Bash(ls:*),Bash(mkdir:*),Bash(cat:*),Bash(grep:*),Bash(head:*),Bash(tail:*),Bash(wc:*),Bash(cut:*),Bash(printenv SPECIFY_FEATURE_DIRECTORY),Bash(gh issue view:*),Bash(gh issue comment:*),Bash(gh pr create:*)` | `WebFetch,ScheduleWakeup,Monitor,SendMessage` |
| clarify | `clarify` | `Read,Edit(./**),Edit(/${{ steps.ctx.outputs.runner-temp }}/clarify-commit-message.txt),Edit(/${{ steps.ctx.outputs.runner-temp }}/clarify-pr-body.md),Glob,Grep,Bash(git status:*),Bash(git add:*),Bash(git commit:*),Bash(.wing-commander-pipeline/.github/scripts/git_push.py:*),Bash(python3 -I .wing-commander-pipeline/.github/scripts/git_read.py:*),Bash(cat:*),Bash(grep:*),Bash(head:*),Bash(tail:*),Bash(wc:*),Bash(cut:*),Bash(gh issue comment:*),Bash(gh pr list:*),Bash(gh pr view:*),Bash(gh pr edit:*)` | `WebSearch,WebFetch,ScheduleWakeup,Monitor,SendMessage` |
| plan | `plan.direct-commit` | `Skill,Read,Edit(./**),Edit(/${{ steps.ctx.outputs.runner-temp }}/plan-commit-message-direct.txt),Glob,Grep,Bash(git status:*),Bash(git add:*),Bash(git commit:*),Bash(.wing-commander-pipeline/.github/scripts/git_push.py:*),Bash(python3 -I .wing-commander-pipeline/.github/scripts/git_read.py:*),Bash(git ls-tree:*),Bash(git branch:*),Bash(echo:*),Bash(ls:*),Bash(mkdir:*),Bash(cat:*),Bash(grep:*),Bash(head:*),Bash(tail:*),Bash(wc:*),Bash(cut:*),Bash(printenv SPECIFY_FEATURE_DIRECTORY),Bash(.specify/scripts/bash/setup-plan.sh:*),Bash(bash .specify/scripts/bash/setup-plan.sh:*),Bash(.specify/scripts/bash/check-prerequisites.sh:*),Bash(bash .specify/scripts/bash/check-prerequisites.sh:*),Bash(gh issue view:*),Bash(gh issue comment:*),Bash(gh pr view:*),Bash(gh pr list:*),Bash(gh issue list:*)` | `WebFetch,ScheduleWakeup,Monitor,SendMessage` |
| plan | `plan.pr` | `Skill,Read,Edit(./**),Edit(/${{ steps.ctx.outputs.runner-temp }}/plan-commit-message-pr.txt),Edit(/${{ steps.ctx.outputs.runner-temp }}/plan-pr-body.md),Glob,Grep,Bash(git status:*),Bash(git add:*),Bash(git commit:*),Bash(git checkout:*),Bash(git switch:*),Bash(.wing-commander-pipeline/.github/scripts/git_push.py:*),Bash(git branch:*),Bash(python3 -I .wing-commander-pipeline/.github/scripts/git_read.py:*),Bash(git ls-tree:*),Bash(echo:*),Bash(ls:*),Bash(mkdir:*),Bash(cat:*),Bash(grep:*),Bash(head:*),Bash(tail:*),Bash(wc:*),Bash(cut:*),Bash(printenv SPECIFY_FEATURE_DIRECTORY),Bash(.specify/scripts/bash/setup-plan.sh:*),Bash(bash .specify/scripts/bash/setup-plan.sh:*),Bash(.specify/scripts/bash/check-prerequisites.sh:*),Bash(bash .specify/scripts/bash/check-prerequisites.sh:*),Bash(gh issue view:*),Bash(gh issue comment:*),Bash(gh pr view:*),Bash(gh pr list:*),Bash(gh issue list:*),Bash(gh pr create:*)` | `WebFetch,ScheduleWakeup,Monitor,SendMessage` |
| tasks | `tasks.direct-commit` | `Skill,Read,Edit(./**),Edit(/${{ steps.ctx.outputs.runner-temp }}/tasks-commit-message-direct.txt),Glob,Grep,Bash(git status:*),Bash(git add:*),Bash(git commit:*),Bash(.wing-commander-pipeline/.github/scripts/git_push.py:*),Bash(python3 -I .wing-commander-pipeline/.github/scripts/git_read.py:*),Bash(git ls-tree:*),Bash(git branch:*),Bash(echo:*),Bash(ls:*),Bash(cat:*),Bash(grep:*),Bash(head:*),Bash(tail:*),Bash(wc:*),Bash(cut:*),Bash(printenv SPECIFY_FEATURE_DIRECTORY),Bash(.specify/scripts/bash/setup-tasks.sh:*),Bash(bash .specify/scripts/bash/setup-tasks.sh:*),Bash(.specify/scripts/bash/check-prerequisites.sh:*),Bash(bash .specify/scripts/bash/check-prerequisites.sh:*),Bash(gh issue view:*),Bash(gh issue comment:*),Bash(gh pr view:*),Bash(gh pr list:*),Bash(gh issue list:*)` | `WebSearch,WebFetch,ScheduleWakeup,Monitor,SendMessage` |
| tasks | `tasks.pr` | `Skill,Read,Edit(./**),Edit(/${{ steps.ctx.outputs.runner-temp }}/tasks-commit-message-pr.txt),Edit(/${{ steps.ctx.outputs.runner-temp }}/tasks-pr-body.md),Glob,Grep,Bash(git status:*),Bash(git add:*),Bash(git commit:*),Bash(git checkout:*),Bash(git switch:*),Bash(.wing-commander-pipeline/.github/scripts/git_push.py:*),Bash(git branch:*),Bash(python3 -I .wing-commander-pipeline/.github/scripts/git_read.py:*),Bash(git ls-tree:*),Bash(echo:*),Bash(ls:*),Bash(cat:*),Bash(grep:*),Bash(head:*),Bash(tail:*),Bash(wc:*),Bash(cut:*),Bash(printenv SPECIFY_FEATURE_DIRECTORY),Bash(.specify/scripts/bash/setup-tasks.sh:*),Bash(bash .specify/scripts/bash/setup-tasks.sh:*),Bash(.specify/scripts/bash/check-prerequisites.sh:*),Bash(bash .specify/scripts/bash/check-prerequisites.sh:*),Bash(gh issue view:*),Bash(gh issue comment:*),Bash(gh pr view:*),Bash(gh pr list:*),Bash(gh issue list:*),Bash(gh pr create:*)` | `WebSearch,WebFetch,ScheduleWakeup,Monitor,SendMessage` |
| implement (⟲ converge) | `implement.cycle` | `Skill,Read,Edit(./**),Edit(/${{ steps.paths.outputs.runner-temp }}/implement-commit-message-cycle.txt),Edit(/${{ steps.paths.outputs.runner-temp }}/implement-blocker.json),Glob,Grep,Bash(git status:*),Bash(git add:*),Bash(git commit:*),Bash(python3 -I .wing-commander-pipeline/.github/scripts/git_read.py:*),Bash(git ls-tree:*),Bash(git branch:*),Bash(echo:*),Bash(ls:*),Bash(cat:*),Bash(grep:*),Bash(head:*),Bash(tail:*),Bash(wc:*),Bash(cut:*),Bash(yamllint:*),Bash(actionlint:*),Bash(shellcheck:*),Bash(jq:*),Bash(mkdir:*),Bash(.specify/scripts/bash/check-prerequisites.sh:*),Bash(bash .specify/scripts/bash/check-prerequisites.sh:*),Bash(gh issue view:*),Bash(git rm:*),Bash(git mv:*),Bash(python .github/scripts/run-local-gates.py:*),Bash(python3 .github/scripts/run-local-gates.py:*),Bash(python .github/scripts/verify-*),Bash(python3 .github/scripts/verify-*)` | `WebSearch,WebFetch,ScheduleWakeup,Monitor,SendMessage` |
| implement (⟲ converge) | `implement.retry` | `Skill,Read,Edit(./**),Edit(/${{ steps.paths.outputs.runner-temp }}/implement-commit-message-retry.txt),Edit(/${{ steps.paths.outputs.runner-temp }}/implement-blocker.json),Glob,Grep,Bash(git status:*),Bash(git add:*),Bash(git commit:*),Bash(python3 -I .wing-commander-pipeline/.github/scripts/git_read.py:*),Bash(git ls-tree:*),Bash(git branch:*),Bash(echo:*),Bash(ls:*),Bash(cat:*),Bash(grep:*),Bash(head:*),Bash(tail:*),Bash(wc:*),Bash(cut:*),Bash(yamllint:*),Bash(actionlint:*),Bash(shellcheck:*),Bash(jq:*),Bash(mkdir:*),Bash(.specify/scripts/bash/check-prerequisites.sh:*),Bash(bash .specify/scripts/bash/check-prerequisites.sh:*),Bash(gh issue view:*),Bash(git rm:*),Bash(git mv:*),Bash(python .github/scripts/run-local-gates.py:*),Bash(python3 .github/scripts/run-local-gates.py:*),Bash(python .github/scripts/verify-*),Bash(python3 .github/scripts/verify-*)` | `WebSearch,WebFetch,ScheduleWakeup,Monitor,SendMessage` |
| implement (⟲ converge) | `implement.post-progress-comment` | `Bash(python3 -I .wing-commander-pipeline/.github/scripts/git_read.py:*)` (deliberately read-only — the agent composes the summary; a deterministic step posts it). No raw `git` grant (#518): git log/diff/show take `--output=<path>`, so git goes through the pipeline checkout's `git_read.py` wrapper, which runs only log/diff/show and refuses `--output` | `WebSearch,WebFetch,ScheduleWakeup,Monitor,SendMessage,Write,Edit,Bash(git:*),Bash(cd:*),Bash(pushd:*),Bash(popd:*)` |
| finalize | `finalize` | `Read,Glob,Grep,Bash(python3 -I .wing-commander-pipeline/.github/scripts/git_read.py:*),Edit(/${{ steps.ctx.outputs.runner-temp }}/finalize-summary.md)` | `WebSearch,WebFetch,ScheduleWakeup,Monitor,SendMessage` |
| cleanup | `cleanup` | `Read,Glob,Grep,Bash(python3 -I .wing-commander-pipeline/.github/scripts/git_read.py:*),Edit(/${{ steps.ctx.outputs.runner-temp }}/cleanup-summary.md)` | `WebSearch,WebFetch,ScheduleWakeup,Monitor,SendMessage` |
| rebase | `rebase` | `Read,Edit(./**),Edit(/${{ steps.ctx.outputs.runner-temp }}/conflict-manifest.txt),Grep,Glob,Bash(git status:*),Bash(python3 -I .wing-commander-pipeline/.github/scripts/git_read.py:*),Bash(git add:*),Bash(git rebase --continue:*),Bash(git rebase --abort:*)` | `WebSearch,WebFetch,ScheduleWakeup,Monitor,SendMessage` |
| rebase | `merge` | `Read,Edit(./**),Edit(/${{ steps.ctx.outputs.runner-temp }}/conflict-manifest.txt),Grep,Glob,Bash(git status:*),Bash(python3 -I .wing-commander-pipeline/.github/scripts/git_read.py:*),Bash(git add:*),Bash(git merge --continue:*),Bash(git merge --abort:*)` | `WebSearch,WebFetch,ScheduleWakeup,Monitor,SendMessage` |
| watchdog | `watchdog.diagnose` | `Read,Grep,Bash(python3 -I .wing-commander-pipeline/.github/scripts/git_read.py:*)` (deliberately read-only). No raw `git` grant — same reason as `implement.post-progress-comment` (#518) | `WebSearch,WebFetch,Write,Edit,Bash(git:*),Bash(cd:*),Bash(pushd:*),Bash(popd:*),Bash(gh:*),Bash(git commit:*),Bash(git push:*)` † |
| watchdog | `watchdog.diagnose-shadow` | `Read,Grep,Bash(python3 -I .wing-commander-pipeline/.github/scripts/git_read.py:*)` (fixed read-only, spec 110; no `gh` grant, spec 101: it reads the job logs staged for `watchdog.diagnose`; never composed with the consumer's tool-list inputs) | `WebSearch,WebFetch,Write,Edit,NotebookEdit,Bash(git:*),Bash(cd:*),Bash(pushd:*),Bash(popd:*),Bash(gh:*),ScheduleWakeup,Monitor,SendMessage` |
| pr-conversation | `pr-conversation.classify` | `Read,Grep,Glob,Bash(python3 -I .wing-commander-pipeline/.github/scripts/git_read.py:*),Bash(cat:*),Bash(gh pr view:*),Bash(gh issue view:*),Bash(gh search issues:*)` (deliberately read-only). No raw `git` grant — same reason as `implement.post-progress-comment` (#518) | `Write,Edit,WebSearch,WebFetch,Bash(git:*),Bash(cd:*),Bash(pushd:*),Bash(popd:*),Bash(git push:*),Bash(git commit:*),ScheduleWakeup,Monitor,SendMessage` |
| pr-conversation | `pr-conversation.act` | `Read,Edit(./**),Edit(/${{ steps.paths.outputs.runner-temp }}/pr-conversation-commit-message-fold.txt),Glob,Grep,Bash(git status:*),Bash(git add:*),Bash(git commit:*),Bash(python3 -I .wing-commander-pipeline/.github/scripts/git_read.py:*),Bash(cat:*),Bash(gh issue view:*),Bash(gh issue comment:*),Bash(gh pr view:*),Bash(gh pr comment:*),Bash(gh search issues:*),Bash(gh search prs:*)` — every category except the fold route below (in-scope-change, new-functionality+current-spec). The agent works on a branch the stage cut for it and its one write to GitHub is a comment: `act-publish` pushes, opens the PR, files the issue and labels (specs/145 FR-006/FR-016) | `WebSearch,WebFetch,ScheduleWakeup,Monitor,SendMessage` — plus, after any override, `Bash(git log:*),Bash(git diff:*),Bash(git show:*),Bash(git push:*),Bash(gh api:*),Bash(gh pr create:*),Bash(gh pr edit:*),Bash(gh issue create:*),Bash(gh issue edit:*),Bash(gh label:*)` from `always-deny-tools` (and the two comment tools on a leg held for confirmation) and `Edit(.git/**),Write(.git/**)` from `no-write-paths: ".git/"` (specs/095 FR-018) |
| pr-conversation | `pr-conversation.act.fold` | `Read,Edit(//tmp/wing-commander/act-fold-section.md),Glob,Grep,Bash(cat:*)` — specs/062-lifecycle-review-gate T033: the fold route no longer touches `git` or `gh` itself (a later, deterministic step calls `wing-commander-fold-commit` to append/flip/commit/push); this agent only drafts the tasks.md section to a file | `WebSearch,WebFetch,ScheduleWakeup,Monitor,SendMessage` — plus `Edit(.git/**),Write(.git/**)` from `no-write-paths: ".git/"`, applied after any override (specs/095 FR-018) |
| board-loop | `board-loop.triage-propose` | `Read,Grep,Glob,Bash(python3 -I .github/scripts/git_read.py:*),Bash(cat:*)` (deliberately read-only — board_triage.py, not this step, decides). No `gh issue` grant (#499 code review round 3): the issue is Read from a file `wing-commander-issue-context` (`.github/actions/`) stages, already filtered in code — see that action's own header for the filter rule (specs/029-intake-issue-comments, mirrored from intake.yml). No raw `git` grant (#513): `git log`/`diff`/`show` take `--output=<path>`, which writes a file, so git is reached only through `board_git_read.py` (log/diff/show, `--output` refused) and `Bash(git:*),Bash(cd:*),Bash(pushd:*),Bash(popd:*)` is denied; Gate 93 enforces it. | `WebSearch,WebFetch,Write,Edit,Bash(git:*),Bash(cd:*),Bash(pushd:*),Bash(popd:*),Bash(git push:*),Bash(gh issue close:*),Bash(gh issue edit:*)` |
| board-loop | `board-loop.route-propose` | `Read,Grep,Glob,Bash(python3 -I .github/scripts/git_read.py:*),Bash(cat:*)` (deliberately read-only — board_route_backstop.py, not this step, decides). No `gh issue` grant — same `wing-commander-issue-context` staged file as `triage-propose`. No raw `git` grant — same reason as `triage-propose` (#513). | `WebSearch,WebFetch,Write,Edit,Bash(git:*),Bash(cd:*),Bash(pushd:*),Bash(popd:*),Bash(git push:*),Bash(git commit:*)` |
| board-loop | `board-loop.fixer` | `Read,Edit(./**),Edit(/${{ runner.temp }}/board-loop-commit-message-fixer.txt),Glob,Grep,Bash(git status:*),Bash(git add:*),Bash(git commit:*),Bash(python3 -I ${{ runner.temp }}/wc-pristine/scripts/git_read.py:*)` | `WebSearch,WebFetch,Bash(git push:*),Edit(.git/**),Write(.git/**)` — push is deliberately withheld; `.git/**` is denied so the fixer cannot plant a hook or config value the later push would run or obey (specs/095 FR-018); a deterministic step pushes only after the local gate suite is green (FR-024). No `gh issue` grant (#499 code review round 3): the fixer is now covered by FR-056 the same way intake.yml's own fixer-equivalent step is — via `wing-commander-issue-context`'s code-level author-association filter, staged to a file under `/tmp/wing-commander/` (never inside the checkout, so the fixer's own `git add`/`git commit` cannot pick it up), rather than any `gh issue` tool grant that couldn't be scoped to body-only. |
| board-loop | `board-loop.reviewer` | `Read,Grep,Glob,Bash(python3 -I ${{ runner.temp }}/wc-pristine/scripts/git_read.py:*),Bash(cat:*)` (deliberately read-only — a context-isolated job, FR-028). No `gh issue` grant — same `wing-commander-issue-context` staged file as `triage-propose`. No `gh pr` grant (#503): `gh pr view N --comments` returns every PR comment unfiltered (FR-056), so the job's gather step stages the diff, the commit list and the PR's title and body under `/tmp/wing-commander/` and the prompt names those files; the PR conversation is not staged. Gate 93 holds the prompt's paths to the ones the gather step writes. No raw `git` grant — same reason as `triage-propose` (#513); the wrapper is the job's read-only `wc-pristine` snapshot of `$GITHUB_SHA`, not the fixer-written checkout's copy (#518). | `WebSearch,WebFetch,Write,Edit,Bash(git:*),Bash(cd:*),Bash(pushd:*),Bash(popd:*),Bash(git push:*),Bash(git commit:*)` |
| board-loop | `board-loop.review-fixup` | `Read,Edit(./**),Edit(/${{ runner.temp }}/board-loop-commit-message-review-fixup.txt),Glob,Grep,Bash(git status:*),Bash(git add:*),Bash(git commit:*),Bash(python3 -I ${{ runner.temp }}/wc-pristine/scripts/git_read.py:*)` | same as `board-loop.fixer` — push withheld for the same reason (FR-024 applies to every push this loop makes) |
| spec-pr-review | `spec-pr-review.reviewer` | `Read,Grep,Glob,Bash(python3 -I ${{ runner.temp }}/wc-pristine/scripts/git_read.py:*),Bash(cat:*)` (deliberately read-only, specs/122-settled-spec-pr-review). No `gh` grant at all: the job's gather step stages the diff and the PR's title and body under `/tmp/wing-commander/`. No raw `git` grant; the wrapper is the job's read-only `wc-pristine` snapshot of `$GITHUB_SHA`, not the checked-out spec PR's own copy (#518). | `WebSearch,WebFetch,Write,Edit,Bash(git:*),Bash(cd:*),Bash(pushd:*),Bash(popd:*),Bash(git push:*),Bash(git commit:*)` |
| propose-alert-resolutions | `propose-alert-resolutions.agent` | `Read(./**),Edit(/${{ steps.proposal.outputs.path }})` (specs/150-runbook-alert-resolution; shell-free, credential-free: one proposal file per class, nothing else writable; internal workflow, not an adopter-facing stage). The path, `${{ runner.temp }}/proposals/${{ matrix.cls.key }}.json`, is computed once by the job's `proposal` step, and the prompt and the proposal upload read the same output. Read is scoped to the workspace and Grep and Glob get no allow rule, as for `shared-review.find`, so the agent cannot Read, Grep or Glob `/proc/self/environ`; the agent step pins `--permission-mode default`. No agent judges a proposed register entry: its precondition script runs in the workflow's `sandbox` job (one matrix leg per register-entry proposal, a fresh runner, `permissions: contents: read` for the base-commit fetch alone, no secret, token, cache or post step) as the job's one last step, `run`. The verdict is that step's `outcome`, carried only by the job's `outputs:` (`v<slot>`, bound to the class key and entry id) to `publish`, which reads `needs.sandbox.outputs` and no verdicts file; only `success` is a pass. `publish` checks out the commit the sandbox ran on (the `precondition` job's `base` output) and opens a register-entry draft only from exactly that commit. | `WebSearch,WebFetch,ScheduleWakeup,Monitor,SendMessage,Bash,Edit,Read(//proc/**),Read(//sys/**),Read(//dev/**)` |
| feature-diagnosis | `feature-diagnosis.agent` | `Read(./diagnosis/**),Edit(/${{ steps.out.outputs.path }})` (specs/152-feature-health-diagnosis; shell-free, write-token-free: the agent reads only the downloaded evidence directory and writes one JSON file; internal workflow, not an adopter-facing stage). The evidence is untrusted data; the `post` job validates the JSON and makes the text inert before anything is posted. | `WebSearch,WebFetch,ScheduleWakeup,Monitor,SendMessage,Bash,Edit,Read(//proc/**),Read(//sys/**),Read(//dev/**)` |
| shared-review | `shared-review.find` | `Read(./**),Read(/${{ runner.temp }}/shared-review-trees/**)` (deliberately read-only and shell-free, specs/127-shared-pr-reviewer; internal callable, not an adopter-facing stage). Read is scoped to the workspace and the trees, and Grep and Glob get no allow rule (they need none inside the working directories), so no agent can Read, Grep or Glob `/proc/self/environ`; the agent step pins `--permission-mode default`, since in the action's default auto mode reads outside the working directories run. | `WebSearch,WebFetch,Bash,Write,Edit,ScheduleWakeup,Monitor,SendMessage,Read(//proc/**),Read(//sys/**),Read(//dev/**)` |
| shared-review | `shared-review.check` | same as `shared-review.find` | same as `shared-review.find` |

† `watchdog.diagnose`'s shipped disallowed literal omits `ScheduleWakeup,
Monitor,SendMessage` (unlike every other stage). This is the actual inline
value in `watchdog.yml` today; it is carried verbatim so a consumer who sets
none of the four tool-list inputs gets a byte-for-byte identical list (SC-005).

Sources: `.github/workflows/{intake,clarify,plan,tasks,implement,finalize,cleanup,rebase,watchdog,pr-conversation,board-loop}.yml`
(`claude_args:` blocks, now composed via the `wing-commander-tool-args`
composite action). A future change that edits a stage's default list must
update this table in the same change — the composite action reads these as
literal call-site inputs, so drift here is a documentation bug, not a behavior
bug.

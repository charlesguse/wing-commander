# Pipeline Architecture

How a feature request becomes merged code, stage by stage. All stages are
implemented, and each is published as a reusable `workflow_call` workflow
(`<stage>.yml`) that adopting repositories pin by tag
([docs/adoption.md](adoption.md)); this repository's own `wing-commander-*.yml`
files are thin wrappers calling those same stages by local path.

```
issue ──spec-request label──▶ [1 intake] ──▶ spec PR → main
  │                                              │  human merge
  │◀─ questions/answers ─ [1b clarify]           ▼
  │                            [2 plan] ──▶ spec/NNN branch + plan PR → spec/NNN
  │◀─ status comments                            │  human merge
  │                                              ▼
  │                           [3 tasks] ──▶ tasks.md auto-committed
  │                                              │  dispatch
  │                                              ▼
  │                     [4 implement ⟲ converge] (≤ WING_COMMANDER_MAX_ITERATIONS)
  │                                              │  dispatch
  │                                              ▼
  │◀─ manual tasks report  [5 finalize] ──▶ final PR spec/NNN → main
  │                                              │  human merge
  ▼                                              ▼
issue closed ◀──────────── [6 cleanup] ◀── branches deleted, labels flipped
```

## Foundations

### Published stages & thin wrappers (`specs/010-reusable-pipeline/`)

This section describes the **published contract** layer (constitution VII).

Every stage body lives in a published stage workflow (`<stage>.yml`) whose only trigger is
`workflow_call` — eleven of them today. Stage workflows are *required* not to
read `github.event.*` or `vars.*`, and never to take `secrets: inherit`;
every event fact (issue number, head/base
refs, merged flag, comment id) and
every knob (model, max-turns, review mode, iteration cap, chaining targets)
is a declared, typed input with a default matching the constitution's
tiering. The **wrapper** owns the trigger, the security gates, and the
event→input extraction; this repository's eleven `wing-commander-*.yml` wrappers are
the worked example, and adopters write the same shape against a version tag.

**One stage does not meet the rule.** `watchdog.yml` reads `vars.*` in 15
places — branch prefixes, two model overrides, the self-dispatch cap, and a
deprecated pause shim ([#152](https://github.com/charlesguse/wing-commander/issues/152),
whose real kill switch now lives in the wrapper). It went unnoticed because
`release.yml`'s Gate 1b greps a hardcoded eight-file list rather than every
published stage, so the ninth was never examined; the count grew 2 → 9 → 15
across four tagged releases with the gate passing each time. Meanwhile every
stage that list *did* cover read `vars.*` exactly zero times — the rule is
practical, and stages stay at zero precisely where something checks.

Constitution VII requires a deviation like this to carry a registered,
machine-checked exception, and it now does. The register is
[`.github/scripts/stage-invariant-waivers.json`](../.github/scripts/stage-invariant-waivers.json):
one entry, naming the file, the exact pattern, the reason, the tracking
issue, and **the number of reads it covers — 15**. The gate is
`.github/scripts/verify-stage-invariants.py` (lint-workflows Gate 31), which
derives the stage set from the workflows themselves rather than restating it,
runs on every pull request touching `.github/workflows/**` or the waiver
file, and is invoked by `release.yml`'s Gate 1b as well so the release-time
and PR-time answers come from one implementation. The waiver is stale-checked
in both directions: a pattern that stops matching fails the gate, so it
cannot outlive its reason, and a count that stops matching fails it too, so a
sixteenth read is red on the pull request that adds it. All fifteen go
together in the watchdog rework
(`specs/024-watchdog-precision-hardening`), in one deliberate major —
[issue #149](https://github.com/charlesguse/wing-commander/issues/149).

**A second, deliberate deviation**: `specs/031-stage-environment-binding`
binds every job in every published stage to a deployment environment
(`environment`/`environment-deployment` `workflow_call` inputs, job-level
`environment:` mapping) — a security gate that, per the rule above, should
live in the wrapper, not the stage. It can't: GitHub rejects
`jobs.<job_id>.environment` outright on a job whose body is `uses: <reusable
workflow>`, and `on.workflow_call.inputs` has no mechanism to accept or
forward it either. There is no wrapper-side syntax to reject in favor of, so
the gate is published-contract surface instead — registered here, not
silently absorbed, per constitution VII's registration requirement.

**A third, structurally identical deviation**: `specs/038-runner-container-
passthrough` binds every job in every published stage to an adopter-chosen
runner and container image (`runner`/`container-image` `workflow_call`
inputs, job-level `runs-on:`/`container:`) — the same deviation as
specs/031's, for the same reason. `jobs.<job_id>.runs-on` and
`jobs.<job_id>.container` are equally illegal on a job whose body is `uses:
<reusable workflow>`, so a wrapper cannot bind its own call to the stage
onto a different runner or image; the controls have to live in the stage
itself. Registered here, not silently absorbed.

Mechanics worth knowing:

- **Composite-action self-checkout** (research.md D3): inside a called
  workflow, relative `uses: ./...` resolves against the *caller's* workspace,
  so each stage checks out the pipeline repository itself into
  `.wing-commander-pipeline/` at `github.job_workflow_sha` — the exact commit of the
  running workflow file — and reaches `wing-commander-context`, `wing-commander-preflight`,
  and `wing-commander-metrics-summary` through that path. A version pin therefore
  covers workflow body *and* composites; there is no skew and no release-time
  ref rewriting. Consumer re-checkouts pass `clean: false` so the untracked
  `.wing-commander-pipeline/` survives.
- **Lifecycle gate** (`wing-commander-lifecycle-gate` composite,
  `specs/022-gate-closed-lifecycle/`): a closed lifecycle issue is inert. The
  composite re-fetches the issue's live `state` from the API (`gh issue view
  --json state`, never the stale triggering-event payload) and exposes
  `is-open`. It is the **first billable step** — after the pipeline
  self-checkout, before Preflight — of `clarify.yml`, `intake.yml`,
  `finalize.yml`, and `implement.yml`, and is inserted before the sole write
  step of `tasks.yml`'s `tasks-approved` job. Every subsequent step in those
  jobs carries `if: steps.lifecycle-gate.outputs.is-open == 'true'`, so a
  comment, label, PR-merge, or dispatch against a closed issue — including the
  very comment that closed it — does no checkout-as-bot, commit, push, or PR
  edit, and posts exactly one `kind: info` decline note ("This lifecycle issue
  is closed — no action was taken."). The composite only reads state; it does
  no write and posts the decline note via a sibling `wing-commander-callout`
  step. `plan.yml`/`cleanup.yml` are deliberately out of scope
  (PR-merge trigger and teardown mechanism respectively).
- **Preflight** (`wing-commander-preflight` composite): a deterministic, pre-agent
  fail-fast — at least one Claude credential (`claude-code-oauth-token` or
  `anthropic-api-key`; both passed through, Claude Code's documented
  precedence applies when both are set), spec-kit artifacts present in the
  consumer checkout, stage preconditions met, and a warn-only spec-kit
  version check against the composite's `SPECKIT_SUPPORTED_VERSION` constant.
- **Next-step callouts** (`wing-commander-callout` composite): every
  human-action moment the pipeline reaches posts through one shared action so
  the action-required/informational split is enforced in one place.
  Action-required moments (`kind: action`) render inside a GitHub
  `[!IMPORTANT]` alert box naming what the reader must do (and linking the PR
  or stating timing when relevant); informational moments (`kind: info`)
  render as a plain message with no alert wrapper.
  `contracts/callout-format.md` (specs/019) is the source of truth for the
  template.
- **No branch-name assumptions**: stages take a `default-branch` input or
  derive it (`gh repo view --json defaultBranchRef`); only the five branch
  *prefixes* are contract, and each is configurable-with-default via its
  `WING_COMMANDER_*_PREFIX` repository variable
  (`WING_COMMANDER_SPEC_DRAFT_PREFIX` → `spec-draft/`, `_SPEC_PREFIX` → `spec/`,
  `_PLAN_PREFIX` → `plan/`, `_TASKS_PREFIX` → `tasks/`, `_IMPL_PREFIX` →
  `impl/`), so consumers can rename them while the contract holds.
- **Chaining is opt-in**: `next-workflow`/`self-workflow` inputs name wrapper
  files in the consuming repository to `gh workflow run`; empty (the
  default) means the stage reports to the lifecycle issue and stops, so any
  stage runs standalone.
- **Releases** (`release.yml`): actionlint + interface-invariant greps gate a
  manually dispatched tag `vX.Y.Z`; the floating major tag (`v1`) advances
  only on non-breaking releases, breaking changes start a new major, and
  release notes always carry a Breaking-changes section. This repo's
  local-path wrappers dogfood unreleased head, so interface breakage
  surfaces here before any tag moves.

### Identity & chaining: the wing-commander-bot App
Everything the pipeline does to the repo (push, PR, label, comment) uses a
GitHub App installation token minted per-job by `.github/actions/wing-commander-context`.
Reasons:
- `GITHUB_TOKEN` events **don't trigger workflows** (documented exceptions:
  `workflow_dispatch` / `repository_dispatch`) — the pipeline would halt after
  one stage.
- Filtering `github.actor` on `<app-slug>[bot]` gives loop protection.
- No PAT anywhere (a PAT in an AI-driven workflow is an exfiltration target).

Where a stage has no natural GitHub event (tasks → implement, iteration N → N+1,
implement → finalize), chaining is explicit via `gh workflow run`
(`workflow_dispatch`), which works regardless of token type.

The minted token is a one-hour-lifetime App installation token, so any
bot-acting step that runs after an agent step whose own duration can approach
or exceed that hour needs a credential newer than the one minted before the
agent started. Every agent-bearing job in this feature's 8-stage sweep (spec
052 FR-007: intake, clarify, plan, tasks, implement, finalize, pr-conversation,
and, until the owner's decision of 2026-12-01 moved its agent into the
credential-free `e2e-agent` job, `auto-update-spec-kit.yml`'s `e2e-stage`
arm — NOT that workflow's `evaluate-path` or `comment-reply` jobs, whose
own agent steps carry a 10-minute `timeout-minutes`, an order of magnitude
under this hour, so the defect below cannot reach them; research.md D5a)
relays the mint into a job-scoped `WC_BOT_TOKEN` environment variable — set by an internal step inside
`wing-commander-context` immediately after minting, so every caller, not just
the one composite output, sees it — and re-invokes `wing-commander-context`
immediately after each agent step to overwrite
that variable with a fresh mint before any step below reads it. The checkout's
authenticated remote is refreshed in place — clearing the stale
`http.https://github.com/.extraheader` config entry `actions/checkout`
wrote, and from v6 the `includeIf` that pulls it in from `$RUNNER_TEMP` (that header, not the remote URL, is what git's http transport
actually authenticates with) and re-embedding the fresh token in the remote
URL — rather than a second `actions/checkout`, so a refresh can never
disturb an agent's possibly-uncommitted working tree. `implement.yml`'s cycle
and retry agents need none of this: their jobs hold the model credential and a
read-only token, they commit locally, and a publish job of their own
(`implement-publish`, `implement-retry-publish`) mints a token, checks the
commits and pushes them (spec 145). Only its progress step refreshes.

The re-mint, the remote refresh, and the durable "did the agent step run"
signal each live in their own shared composite under `.github/actions/`
(`wing-commander-context`'s internal relay, `wing-commander-refresh-remote`,
`wing-commander-agent-ran-signal`) — every call site invokes them rather
than repeating the shell, so a fix to one lands everywhere at once. When the
re-mint or the remote refresh does not succeed, `wing-commander-post-agent-
credential-status` never fails the job itself — a re-mint failure at this,
the job's own last step, with every earlier step healthy, means the stage
already did its work, and hard-failing here would report a false "stalled"
outcome. It instead warns and publishes an `ok` output naming the credential
as cause; `wing-commander-stall-reason`'s ok-first check reads it to
attribute a later, real failure to the credential rather than to whichever
unrelated step happens to run next — but a named post-agent step failure
always outranks the credential-only diagnosis, mentioning the credential
only as context when both are known (third maintainer review of PR #407).
Ahead of both, the agent-ran signal's `started` output (`false` when the
agent step failed and left no execution transcript) lets the stall reason
and notice say the agent action failed in its own setup before the agent
started -- no agent work, no pushed commits, fix the runner environment
before re-dispatching -- instead of "the agent step ran" (#889/#972).

The credential an agent step itself pushes with while it is still running —
the gap the remedy above does not cover, tracked as
[issue #402](https://github.com/charlesguse/wing-commander/issues/402) (now
closed) — is addressed by specs/071-agent-push-credential, not by keeping
the agent's own pushes succeeding past the credential's one-hour lifetime.
An earlier design tried exactly that (a `git credential.helper` minting a
fresh App installation token on demand), but it required staging the App's
own private key where a running agent step's shell — or a script/prompt
injection it processes — could read it and mint installation tokens for
every installation the App is on; the owner rejected it as a security
defect strictly worse than the one-hour, one-repository token the agent
already has, and it was deleted before merge. The shipped remedy instead
accepts that an agent's own mid-cycle `git push` MAY still fail past the
credential lifetime — an agent that meets the credential-expiry signature
retries at most twice, then commits locally and continues rather than
spending further turns on a push that cannot succeed (the canonical
retry-bound paragraph, home in `clarify.yml`'s agent step) — and
guarantees only that every commit the agent creates, pushed or not,
reaches the spec branch: a deterministic `wing-commander-publish-
stranded-commits` call alongside each agent step's own post-agent re-mint,
authenticated with a credential the agent never saw, whose published
count — when nonzero — is named on the stall notice a maintainer reads
(FR-016/FR-017). Gate 122 guards against the deleted mechanism's exact
shape (an agent-reachable App private key) reappearing.

### State model
- **`specs/NNN-slug/spec-meta.json`** — durable source of truth:
  `{issue, spec_dir, feature_num, stage, iteration, spec_branch}`.
- **Branches** (routing keys for PR-event triggers; each prefix is
  configurable-with-default via its `WING_COMMANDER_*_PREFIX` repository
  variable, defaults shown):
  - `<spec-draft-prefix>NNN-slug` (default `spec-draft/`) — draft spec PR head
    (intake → main)
  - `<spec-prefix>NNN-slug` (default `spec/`) — long-lived per-spec integration
    branch (concurrent specs)
  - `<plan-prefix>NNN-slug` (default `plan/`), `<impl-prefix>NNN-slug-iterN`
    (default `impl/`) — stage work branches → spec branch
- **Labels** on the lifecycle issue: `spec:NNN-slug` + one `stage:*` label.
- **spec-kit targeting**: every agent step sets
  `SPECIFY_FEATURE_DIRECTORY=specs/NNN-slug` (spec-kit ≥0.12 resolves the active
  feature from this env var or `.specify/feature.json`, never from branch names),
  so concurrent specs can't cross-contaminate.

### Concurrency
Each stage job uses `concurrency: wing-commander-<spec key>` — one spec's stages
serialize, different specs run in parallel. Intake serializes per issue
(`wing-commander-intake-run/<issue>`), so intakes for different issues run in
parallel; feature numbers can't collide because each intake reserves its
number with a `spec-number:[P/]NNN` label, which GitHub creates atomically,
and releases it when the job ends (`wing-commander-project`'s `allocate-number`).

GitHub's own concurrency group holds only one pending job at a time, so two
overlapping stage-9 (`pr-conversation.yml`) runs joining it directly could
evict each other's queued `act`/`dispatch-once`/`implement` before either
ran a step. `specs/074-serialized-fold-dispatch` adds a ticket-admission
layer ahead of that group: `fold-turn-act`/`fold-turn-dispatch`/
`fold-turn-implement` each enqueue one ticket in a shared branch-backed
ledger (`.github/actions/_shared/fold-queue-ledger.sh`) and block until it
is granted before the gated job is even scheduled, so at most one job
across every in-flight run for a spec ever attempts to enter the group.
`fold-cycle-guard.yml` watches for an implement run cancelled while still
pending (the one residual case: an un-ticketed manual dispatch colliding
with a ticketed one) and re-dispatches it automatically, at most once.

### Model tiering (constitution II)
| Work | Model |
|---|---|
| Triage, diff summaries, labels | `claude-haiku-5-5` |
| Watchdog diagnosis | `claude-opus-5-5` (evidence adjudication under a strict schema — not the triage tier; see issue #124) |
| Watchdog diagnose shadow (trial, acts on nothing) | `claude-haiku-5-5` (`diagnose-shadow-model`; off unless the wrapper enables it — spec 110) |
| specify / clarify | `claude-opus-5-5` (constitution v1.1.0: spec quality is bought up front) |
| plan / tasks | `claude-sonnet-5-5` |
| implement / converge | stage `model` input (default `claude-sonnet-5-5`); this repo's wrapper wires `vars.WING_COMMANDER_IMPLEMENT_MODEL` and the `model:opus` label opt-in into it, and the `model:haiku` trial opt-in (`claude-haiku-5-5`, escalating to `claude-sonnet-5-5`; `model:opus` wins) |

Every agent step declares `--model` and `--max-turns`. Each is followed by a
deterministic `.github/actions/wing-commander-metrics-summary` step that reads the
run's own execution transcript and appends a metrics block (model, turns used
against budget, duration, tokens, cost, with an ≥80% turn-budget warning) to
that run's `$GITHUB_STEP_SUMMARY` — pure read, no agent, never fails the stage
(`specs/009-agent-metrics/`).

**What a "turn" is here**, because the transcript offers two numbers and only
one of them is the budget's:

- `--max-turns` caps **main-loop model turns** — distinct assistant API
  responses with no `parent_tool_use_id`. Two consequences follow. A single
  response streamed across several transcript records is *one* turn (counting
  records inflates by ~1.6x), and **subagent turns are free**: Task-tool
  subagents are inlined into the same transcript but spend no parent budget,
  so a stage that delegates can do far more work per budget than one that does
  not.
- `.num_turns` on the result record is a larger, differently-defined total.
  Measured against this repository's own history it runs 1.0x-2.3x above the
  capped counter, always upward.

The metrics action counts the former and reports subagent turns separately;
until 2026-08-09 it rendered the latter, which is why job summaries carried
lines like "198 / 100 turns (198%)" for runs that used 87 of 100 and were
never at risk. `.github/scripts/verify-metrics-turn-accounting.py`
(lint-workflows gate 11) holds that distinction to fixtures.

`--max-turns` itself now enforces a value distinct from each stage's intended
budget (`specs/037-agent-turn-budget-guard/`): the action's own post-hoc check
compares `.num_turns` — not the counted total — against `--max-turns`, so a
healthy run whose *counted* turns stayed well under budget could still be
rejected once its inflated `.num_turns` crossed the same number. Every call
site now feeds `--max-turns` a runaway ceiling (`wing-commander-turn-ceiling`,
intended budget × 2.5, rounded up) instead of the intended budget directly,
and a `wing-commander-agent-verdict` step classifies each run
(healthy/exhausted/rate-limited/failed/unclassifiable) from the transcript
alone, so a stage can tell a post-hoc-rejected-but-healthy run from a genuine
failure and continue rather than fail loud on the former. Gate 185
(`verify-agent-verdict.py`) proves that classification under mutation; Gate 23
(`verify-gate-23.py`) proves every agent call site in the repository carries
the full ceiling/verdict/fail-loud wiring and catches both a newly-added
unprotected site and a ceiling regressed back to its intended budget. Gate 185
also carries the `rate-limited` cases (a terminal API 429, a mid-run 429 the
runtime recovered from, a non-429 API error that must not be widened
into `rate-limited`, and an unrelated failure that logged only an
informational `allowed`/`allowed_warning` rate-limit event, which must
stay `failed` — only a `rejected` or statusless event counts), and Gate 51 (`verify-rate-limited-exemption.py`,
`specs/047-rate-limited-verdict/`) enumerates every verdict-gated issue/
comment-writing step across the fleet and fails unless it excludes
`rate-limited` or is one of the two sanctioned watchdog handlers, so a
usage-window outage can never silently reintroduce a `pipeline-defect`-style
filing.

**Responding to a `turn-budget-trend` signal** (specs/046, `class-hint:
turn-budget-trend`): the watchdog's turn-budget collector reports a stage's
consumption trend against its declared budget — a real divergence between a
declared expectation and observed reality, not a run failure. When it fires,
follow this procedure rather than re-arguing the options from scratch
(`specs/079-clarify-turn-budget`):

1. **Read the evidence.** The signal's `facts.history` carries the window's
   `{run, counted-turns, intended-budget}` triples the collector already
   emits — this is the only evidence a re-basing decision reads; there is no
   need to re-derive consumption from transcripts.
2. **Compute the new budget.** New declared budget = the smallest multiple of
   5 strictly greater than the window's maximum counted-turns. State it
   beside the accepted range (the window's min-max) it is derived to cover,
   so the number is traceable to evidence rather than to a session's
   judgement.
3. **State the cost consequence.** The runaway ceiling is
   `ceil(new_budget * 2.5)` (`wing-commander-turn-ceiling`'s fixed
   multiplier, unchanged) — compute and state it explicitly in the same
   change; never leave it an unremarked side effect of raising the budget.
4. **Or accept the trend instead of moving the number**, when either holds:
   the window's maximum is a single diagnosed-contaminated run (turns
   inflated by a cause unrelated to real work — e.g. spec 037's
   denied-tool-call turn inflation), or the band is `critical` with a rising
   `consecutive-at-or-over-budget` count that a bigger budget would only
   relabel rather than explain. Either case closes the `pipeline-defect` as
   accepted, and the collector's suppression-by-closed-fingerprint mechanism
   (spec 046) keeps that band quiet for the stage until a later escalation
   files a new, separate finding.

**Worked example** (the trend this procedure was written for): clarify's
recorded history was `{39, 45, 61}` counted turns against a declared budget
of `40`. Applying step 2: the smallest multiple of 5 strictly greater than
`61` is `65`, covering the accepted range `39-61`. Applying step 3: the
resulting ceiling is `ceil(65 * 2.5) = 163` (up from `100`). Those are the
values `clarify.yml`'s `max-turns` default and its inline comment carry —
applying the stated arithmetic to the cited history reproduces them.

**Bedrock pass-through** (`specs/016-bedrock-support/`): the per-stage
`use-bedrock` input changes only which backend serves these already-tiered
`model` inputs — the consumer supplies Bedrock-compatible identifiers directly
through the same `model` inputs, with no new model-mapping mechanism and no
change to the tiering above.

### Security (constitution V)
- Pipeline entry = maintainer-applied `spec-request` label for the feature
  lifecycle. The board loop (constitution X) acts on an issue a maintainer
  authored or labeled, or one the pipeline filed under a label only it
  applies; anything else gets a read-only triage proposal. Spec-shaped
  work the loop finds, or a PR conversation spins off, is filed as a
  `spec-proposal`, which never starts intake: only the owner's own
  `spec-request` does. A fix-shaped change
  the loop cannot push (a workflow file, while
  `WING_COMMANDER_BOARD_CAN_PUSH_WORKFLOWS` is off) is held under `board:stalled` for a maintainer, never filed
  as a spec.
- Comment triggers: commenter must be OWNER/MEMBER/COLLABORATOR; `Bot`-type
  users never trigger, and the issue's own author gets no exception
  (constitution 3.0.0, Principle V; specs/134-maintainer-only-comments).
  Clarify checks the triggering comment again inside the stage and ends a
  refused run with no reaction or notice; its clarification questions tell
  a requester who is not a maintainer to answer through one. Stage 10
  (`pr-conversation`) checks the association in the stage rather than the
  wrapper `if:`, so that an unauthorized human gets a reply instead of
  silence (see Stage 10 below).
- Issue/comment bodies are never interpolated into prompts or shell — they are
  fetched by the agent (`gh issue view`) or staged into files via env-var
  indirection, and framed as untrusted data.
- Web tools disabled in all issue/comment-driven stages; per-stage least-privilege
  `--allowedTools`. Each stage ships those default allow/deny lists inline, but a
  consumer can extend or replace them per stage without touching the pipeline:
  `extra-allowed-tools`/`extra-disallowed-tools` *append* to the defaults
  (union), while `allowed-tools-override`/`disallowed-tools-override` *replace* a
  default list wholesale — the two are per-direction, mutually exclusive choices,
  composed by the `wing-commander-tool-args` composite action before the agent
  step runs (`specs/026-configurable-tool-lists/`). That composite also emits
  `shell-commands` — a complete sentence stating exactly which shell commands
  the run permits, derived from the composed allowed list *after subtracting*
  whatever the composed disallowed list fully covers, so a stage's prompt can
  state its own tooling from what is actually enforced rather than from the
  allowed list alone (`specs/037-rendered-tooling-list/`). `implement.yml`
  does; a prompt that hard-codes the list instead drifts the first time either
  side is edited alone, which is how `specs/036-paginate-jq-correctness`
  reached a finalize PR with four validation tasks unrun. The per-stage
  default lists are catalogued in
  [stage-interfaces.md](../specs/010-reusable-pipeline/contracts/stage-interfaces.md#per-stage-default-tool-lists).
- Only trusted refs are checked out (main, repo-local `spec*/` branches) — never
  fork PR heads.
- Humans merge every spec and plan PR, whatever its base branch, every
  constitution amendment, and — while `WING_COMMANDER_LIFECYCLE_AUTO_MERGE` is off, its
  default — every final PR; the bot cannot approve those, and never merges a
  spec PR, a plan PR or an amendment. Constitution X names three classes
  the bot may merge; it performs two. The board loop merges its own fix PR
  (spec 115) only while `WING_COMMANDER_BOARD_AUTO_MERGE` is on and
  `WING_COMMANDER_BOARD_LOOP_PAUSED` is clear, re-derives every condition
  from a fresh snapshot of the exact head SHA, and hands any merge GitHub
  refuses to a maintainer
  ([board-merge contract](../specs/115-board-loop-self-merge/contracts/board-merge.md)).
  It never merges the Spec Kit upgrade PR the auto-update stage opens,
  whatever the switch says: only the owner does (owner decision,
  2026-12-03), and the "Board status" issue lists an open one as waiting on
  the owner. No bot merge lands a pull request that
  touches the decided-alert register (`.github/decided-alert-classes.json`,
  spec 138): such a pull request is left to the owner.
  The two it performs: the bounded fix PR, behind a deterministic gate —
  checks green on the exact head SHA (no checks is not green, and the gate
  suite must have run on that SHA), zero open findings from an independent
  review, the size-and-path backstop on the final diff, and a clear
  `WING_COMMANDER_*_PAUSED` switch — and the lifecycle pull
  request merge (spec 062), only while `WING_COMMANDER_LIFECYCLE_AUTO_MERGE`
  is on — the final PR, squash-merged once nine deterministic conditions
  hold on the exact head SHA (checks and gate suite green, mergeable, the
  review round recorded at that head and clean with zero open findings, no
  standing human changes-requested review, a clear
  `WING_COMMANDER_LIFECYCLE_REVIEW_GATE_PAUSED` switch, and no change to the
  decided-alert register), and only while Principle X on the default branch
  names that register condition. See "Lifecycle
  review gate" below for the job graph, where its round state lives, and
  its trust-boundary gate.

---

## Stage 1 / 1b — Intake & clarify (`intake.yml`, `clarify.yml`)

Specified in [`specs/001-spec-intake/`](../specs/001-spec-intake/spec.md),
[`specs/004-clarify-on-pr/`](../specs/004-clarify-on-pr/spec.md) and
[`specs/032-structured-clarification-gate/`](../specs/032-structured-clarification-gate/spec.md).

**Trigger**: maintainer applies the `spec-request` label to an issue (intake);
a reply on that issue from a maintainer, while it carries a `spec:` label
plus `stage:spec` or `stage:clarify` (clarify).

Intake runs the specify skill, opens the spec PR, and then makes one
either/or decision: post **"Answer the open clarification questions"** (the
requester replies, and 1b picks the reply up) or **"Review the spec PR"**.
Getting that split wrong has been this pipeline's most repeated bug class —
a marker grep that could never match (#159), and a guard re-added to only one
arm of the split, which let intake ask for a reply on an issue whose labels
made 1b's trigger unable to fire. Both were invisible to the workflow linter,
because both are valid YAML and valid bash.

The decision, every gate on it, and what each gate buys are drawn out in
**[contracts/decision-points.md § Flow: how intake decides what to post](../specs/032-structured-clarification-gate/contracts/decision-points.md#flow-how-intake-decides-what-to-post)**.
The two rules worth carrying in your head:

- Both callouts key off a single output derived from one read of the agent's
  schema-validated result — never two independently computed conditions. That
  is the structural fix for #159. The `stage:clarify` label flip
  (`specs/063-stage-clarify-label/`) is a second consumer of that same
  output, alongside the callout it accompanies — never a separately derived
  condition of its own.
- **A callout that asks for a reply must only fire where a reply can be
  acted on.** `wing-commander-2-clarify.yml` needs a `spec:` label plus
  `stage:spec|clarify`; the agent's `specified` discriminator is what keeps
  the questionnaire off the "no discernible feature request" path, where none
  of those labels exist.

`.github/scripts/verify-clarification-gating.py` (lint-workflows Gate 8)
executes the shipped decision shell against synthetic agent transcripts and
asserts which callouts fire on every path — and, separately, that the run
goes red when the cross-check vetoes. Blocking both callouts without failing
the run is the worse half of that defect: the requester sees only the
run-started comment while a marker-carrying spec PR sits in the review queue.

`.github/scripts/verify-sentinel-collector.py` (lint-workflows Gate 9) does
the same for the other end of the loop — watchdog.yml's `Collect: step
summaries`, which is what turns the sentinels these stages emit into signals
the watchdog can reason about.

Both import `.github/scripts/wc_shell_harness.py`, which holds the mechanics
of running an extracted `run:` block the way the runner would (see its
docstring for the three ways that goes wrong off ubuntu).

---

## Stage 2 — Plan (`plan.yml`, wrapper `wing-commander-3-plan.yml`)

Specified in [`specs/002-plan-stage/`](../specs/002-plan-stage/spec.md).

**Trigger**: `pull_request: closed` touching `specs/**`, gated on
`merged == true && base == main && startsWith(head.ref, 'spec-draft/')` (the
head-prefix guard prevents unrelated PRs touching `specs/**` from
false-triggering); plus `workflow_dispatch` (input: `slug`) for manual restarts.

**Flow**:
1. Resolve + validate the slug from the merged head branch (or dispatch input);
   refuse to guess if `spec.md` / `spec-meta.json` are missing (FR-010).
2. Create `spec/NNN-slug` from `main` (plain git push with the App token),
   reusing it if it exists; if `plan/NNN-slug` already exists, stop — that's a
   duplicate planning attempt (FR-009).
3. Hand-submitted specs (`"issue": null`) get a lifecycle issue created and
   labeled before anything is reported (FR-007).
4. Resolve the review mode from `vars.WING_COMMANDER_PLAN_REVIEW` (Gate 3):
   unset or `pr` → `pr`; `auto` → `auto`; any other non-empty value fails open
   to `pr` (never to `auto`) and is surfaced — `::warning::` annotation, a
   step-summary line, and a note on the "planning started" lifecycle-issue
   comment naming the invalid value (spec `014-configurable-gates`, FR-008).
   This differs from Stage 3's `WING_COMMANDER_TASKS_REVIEW` resolution
   (below), which silently falls open to `auto` with no invalid-value
   surfacing — the two gates are configured and resolved independently
   (FR-003).
5. claude-code-action on the spec branch, `SPECIFY_FEATURE_DIRECTORY` set: run
   `/speckit-plan` (proceeding despite unresolved markers, FR-011), update
   spec-meta.json (`stage: plan`), comment the summary on the issue. Then,
   gated on the resolved mode:
   - `pr` (default): commit plan artifacts to `plan/NNN-slug`, open a PR
     **targeting `spec/NNN-slug`**; a deterministic post-step verifies the
     plan PR exists, then flips the issue label to `stage:plan`.
   - `auto`: commit plan artifacts directly to `spec/NNN-slug` — no
     `plan/NNN-slug` branch, no PR; a deterministic step verifies `plan.md`
     is on the spec branch and `spec-meta.json.stage == "plan"`, flips the
     issue label to `stage:plan`, then (if `next-workflow` is configured)
     runs `gh workflow run <next-workflow> -f slug=…` to dispatch the tasks
     stage automatically — zero human action on the plan artifact.
6. `pr` mode only: a plan PR closed **unmerged** marks the spec stalled
   (`stage:stalled` label, spec-meta.json `stage: "stalled"`, issue comment);
   restart is manual — delete `plan/NNN-slug` and dispatch the workflow
   (FR-012). `auto` mode never opens a PR that could be closed unmerged, so
   this stalled path does not apply to it.

## Stage 3 — Tasks (`tasks.yml`, wrapper `wing-commander-4-tasks.yml`)

Specified in [`specs/003-tasks-stage/`](../specs/003-tasks-stage/spec.md).

**Trigger**: `pull_request: closed` with base `spec/**`, head `plan/*`, merged;
plus `workflow_dispatch` (input: `slug`) for manual restarts (same restart
idiom as the plan stage).

**Flow**: resolve + validate the slug from the head branch (refuse to guess,
FR-012); idempotency-guard on `spec-meta.json` `stage == "plan"` (duplicate
notifications no-op, FR-011; a manual dispatch may also proceed from
`"stalled"` — that is the restart path). Then run `/speckit-tasks`
(`claude-sonnet-5-5`, `SPECIFY_FEATURE_DIRECTORY` set), gated by
`vars.WING_COMMANDER_TASKS_REVIEW`:
- `auto` (default, any other value falls open to it): commit `tasks.md` +
  `spec-meta.json` (`stage: "tasks"`) directly to `spec/NNN-slug`; post a task
  summary to the lifecycle issue; flip its label to `stage:tasks`; then a
  deterministic step runs `gh workflow run wing-commander-5-implement.yml
  -f spec_dir=… -f issue=… -f iteration=1`.
- `pr`: open a `tasks/NNN-slug` PR carrying the same changes; a
  `tasks-approved` job in this same workflow does the dispatch when that PR
  merges. A tasks PR closed **unmerged** marks the spec stalled
  (`stage:stalled` label, `spec-meta.json` `stage: "stalled"`, issue comment);
  restart is manual — delete `tasks/NNN-slug` and dispatch the workflow.

## Stage 4 — Implement ⟲ converge (`implement.yml`, wrapper `wing-commander-5-implement.yml`)

Implemented via `specs/005-implement-converge/` (issue #15); the design below
is what the implementation follows.

**Trigger**: `workflow_dispatch` (`spec_dir`, `issue`, `iteration`). Looping is
**re-dispatch, not an in-job loop**: each iteration is a separate auditable run,
stays under the 6-hour job cap, and the cap check is trivial (`iteration <=
vars.WING_COMMANDER_MAX_ITERATIONS`).

**Design**:
1. **Implement**: checkout `spec/NNN-slug`; `/speckit-implement` with
   `--model vars.WING_COMMANDER_IMPLEMENT_MODEL` (or Opus if the lifecycle issue has
   `model:opus`); commits pushed to the spec branch as task phases complete;
   generous `--max-turns`.
2. **Converge**: `/speckit-converge`. Its contract is append-only: gaps ⇒ a new
   `## Phase N: Convergence` section appended to tasks.md (committed with a
   `converge:` prefix); converged ⇒ tasks.md byte-identical + "✅ Converged"
   report. So the loop condition is machine-checkable — the implementation
   reads it as a deterministic checkbox scan of tasks.md's own state at the
   cycle's pushed tip (`specs/059-converged-means-tasks-done`): zero
   unchecked task-list boxes ⇒ converged, regardless of whether a
   `converge:`-prefixed commit landed this cycle; any remain ⇒ not
   converged. Only *implementation* tasks count
   (`specs/117-implement-stall-handoff`): a standing instruction ("keep the
   gates green") never counts, and a task carrying the literal `[maintainer]`
   token (owner-only work, placed by the tasks stage in a final "Maintainer
   follow-up" phase) is skipped by the loop; both are classified in the one
   shared `count-tasks-checkboxes.sh`. The stop rule is one shared script
   (`decide-implement-outcome.sh`): progress made, or a `converge:` commit
   ⇒ another cycle is dispatched; a cycle that checked nothing new but
   committed code does not end the loop by itself, and one that built
   nothing at all is a failed pass (item 5). The loop hands off to finalize early
   (item 3) only when the agent wrote a **validated blocker**
   (`implement-blocker.json` in the runner temp directory with exactly
   `task`, `kind` — `missing-tool`, `missing-permission`,
   `contradictory-spec` or `external-dependency` — and a one-line `detail` of
   up to 300 characters, naming a still-unchecked implementation task;
   anything malformed is ignored) or when the iteration cap is reached. A
   stop with implementation outstanding is always reported on the lifecycle
   issue with the outstanding count and the reason. Before this feature the
   signal was instead the commit-range walk alone (a `converge:`-prefixed
   commit touching tasks.md landed this cycle ⇒ not converged; none ⇒
   converged) — dropped because a cycle that stopped healthy with real
   tasks left unchecked, but whose own convergence pass never ran or found
   nothing to append, read as converged anyway
   (`specs/005-implement-converge/research.md`'s original rationale for
   avoiding a raw working-tree diff — implement's own checkbox edits make
   that ambiguous across the job boundary — still holds; only the signal
   built on top of it changed).
3. On hitting the iteration cap, or on the blocker hand-off above: post
   the remaining tasks + final convergence-pass report to the lifecycle
   issue and dispatch finalize with `converged=false`.
4. Post a brief progress comment (`claude-haiku-5-5` summary) each iteration.
5. **Failure ≠ non-convergence** (FR-013): an outright pass failure (step
   fails, or `spec-meta.json` didn't advance as instructed — read through the
   `wing-commander-spec-meta` composite, #340), or a pass that built nothing
   (buildable tasks remain, yet no task was checked, no `converge:` commit
   landed, the agent committed nothing outside the spec folder and no valid
   blocker was named — `built-nothing` from `decide-implement-outcome.sh`),
   auto-retries the
   same iteration once, one model tier up (`claude-sonnet-5-5` →
   `claude-opus-5-5`). The retry agent is given a data file with why the pass
   was judged failed and that agent's final message, so it does not start
   cold. A pass that built nothing on the top tier is retried there, on the
   same model. A failed retry — or any other failure already on the top
   tier, or a pass whose agent never started (the action failed in its own
   setup, so the retry would fail the same way) — marks the spec `stalled`
   (label, `spec-meta.json`, issue comment, which lists the unchecked tasks
   when either attempt built nothing);
   restart is manual: re-dispatch the workflow with the iteration the issue
   comment names (the one recorded in `spec-meta.json` plus one).

## Stage 5 — Finalize (`finalize.yml`, wrapper `wing-commander-6-finalize.yml` — see `specs/006-finalize-stage/`)

**Trigger**: `workflow_dispatch` (`spec_dir`, `issue`, `converged`).

**Design**:
1. Haiku step summarizes `git diff main...spec/NNN-slug` and extracts unchecked /
   manual items from tasks.md (structured output via `--json-schema`).
2. Plain `gh pr create`: `spec/NNN-slug → main`, body = what changed, how to see
   it (diff link, key files), remaining manual tasks, lifecycle issue link.
3. Comment the same remaining-work report on the lifecycle issue; label `stage:review`.
   The report is rendered by code (`render-remaining-work.sh`), not copied by
   the summarising agent: `## Maintainer steps` lists unchecked `[maintainer]`
   tasks, `## Unfinished implementation` lists unchecked implementation tasks
   with a stall statement ("the lifecycle stalled with implementation
   outstanding"), and standing instructions are omitted. A lifecycle already
   in `review` ignores a re-dispatched implement run with an explanatory
   comment; the only way back is a maintainer comment on the implementation
   PR, which the PR-conversation stage folds into a Maintainer Feedback cycle.

## Stage 6 — Cleanup (`cleanup.yml`, wrapper `wing-commander-7-cleanup.yml` — see `specs/007-cleanup-stage/`)

**Trigger**: `pull_request: closed`, repo-wide — self-selects one of three
outcomes from the event payload alone (head ref prefix + base ref + `merged`),
never guessed. Every other closed-PR shape is a deliberate no-op.

**Design** — three independently-gated jobs, exactly one of which runs per
closed PR:
- `teardown-done` — final PR (`spec/NNN-slug → main`) **merged**: delete the
  spec-draft, spec, plan, tasks, and any impl `*-iterN` branches for that spec
  (each identified by its configurable-with-default prefix — defaults
  `spec-draft/`, `spec/`, `plan/`, `tasks/`, `impl/`); add `stage:done` to
  the lifecycle issue, then close it (atomically, with a Haiku-written
  completion summary) and remove its other `stage:*` labels.
- `teardown-rejected` — draft PR (`spec-draft/NNN-slug → main`) **closed
  unmerged**: delete `spec-draft/NNN-slug`; remove the `stage:*`/`spec:*`
  labels; comment that the spec was rejected; leave the issue **open** so
  the requester can revise and re-enter the pipeline.
- `mark-stalled` — final PR closed unmerged (built work rejected), **or** a
  non-final plan/tasks/impl pull request (heads matching the
  configurable-with-default `plan/`, `tasks/`, `impl/` prefixes) into
  `spec/NNN-slug`
  closed unmerged: commit `spec-meta.json`'s `stage: "stalled"` directly onto
  the still-intact `spec/NNN-slug`; flip the label to `stage:stalled`;
  comment a rejection notice with a manual full-teardown runbook. No branch
  is deleted on this path — everything is preserved for revival. This job is
  the sole owner of "non-final pipeline PR closed unmerged"; the plan and
  tasks stages no longer run their own `stalled` jobs.

Every job runs an identity-refusal step first (derive the slug from the
event payload, validate spec artifacts exist and self-identify consistently)
and reports failures via a pull-request comment, never a lifecycle-issue
comment, since the issue can't yet be trusted to be the right one. Every
outcome's own target state doubles as its idempotency check — no separate
"already processed" marker exists.

## Rebase (`rebase.yml`, wrapper `wing-commander-rebase.yml`)

**Trigger**: `push` to main (skipping `*[bot]` actors) redispatches through
`workflow_dispatch` — a `claude-code-action` step cannot run under `push`
itself, so the wrapper's `redispatch` job fires a lightweight
`gh workflow run` instead of calling the stage directly; the nightly
schedule and manual `workflow_dispatch` reach the stage immediately, with no
redispatch hop.

`lint-workflows.yml` gate 6 keeps that property from regressing: it walks
every wrapper's declared events through the local `uses:` call graph and
fails the PR if an event the agent does not support can reach a
`claude-code-action` step. The unsupported-event failure surfaces *at the
agent step of a real conflict*, long after merge, so nothing else in CI
sees it. Because a detector on a healthy fleet prints the same "0
failure(s)" whether or not it works,
`.github/scripts/verify-gate-6.py` runs the shipped gate — extracted from
`lint-workflows.yml`, not copied — against synthetic trees carrying known
defects and asserts both the verdict and the error text.

**Design**: a `discover` job selects every in-flight `spec/NNN-slug` branch
(reading each branch's *own* `spec-meta.json` tip, skipping `stalled` and
unidentifiable ones, a branch whose PR has merged, and one whose lifecycle
issue is closed with no open PR from the branch), then fans out one isolated `rebase` matrix job per
branch. Each runs `git rebase origin/main`; clean ⇒ `push --force-with-lease`
(a rejected lease means the branch moved meanwhile — skip silently, retry next
run); conflicts ⇒ claude-code-action (`--model claude-sonnet-5-5`, prompt scoped
to resolving the in-progress rebase without unrelated edits, verified by a
deterministic per-commit file-scope check before publish); still stuck ⇒ abort
the rebase (branch left byte-for-byte untouched) and comment on the lifecycle
issue for human help. The escalation comment carries a
`<!-- wing-commander-rebase: blocked branch-sha=… main-sha=… -->` marker plus a
`rebase:blocked` label; `discover` reads that marker, from the App's own
comments only, to skip a branch whose
`(branch, main)` pair hasn't changed since it was reported blocked, so a stall
is only escalated once until either side moves (a subsequent success removes
the label).

### Merge sync (`sync-method: merge`)

This subsection is published-contract design (`rebase.yml`); the switch itself
is a consuming-instrument variable, `WING_COMMANDER_SPEC_BRANCH_SYNC`.

The same stage can keep a branch current by merging the default branch in
instead of rebasing onto it. The trade-off: a rebase gives a linear branch but
rewrites every commit, so any earlier SHA (a review round's recorded head, a
fold range start) can disappear; a merge sync leaves the branch's history
append-only, at the price of one two-parent sync commit per catch-up. A
squash merge to the default branch absorbs those commits, so they never reach
it.

Per branch: an up-to-date branch is left alone; otherwise `git merge --no-ff
--no-commit` followed by an explicit commit makes exactly one sync commit (even
when the merged tree equals the branch tree), published with a plain
`git push` — the server refuses anything that is not a fast-forward, so a
branch that moved meanwhile is skipped and retried next run. A conflicting
merge goes to the same agent under the same model and turn budget, with merge
instead of rebase tools; `wc_sync_from_main.py verify-scope` then compares the
result with the recorded `git merge-tree` tree (only conflicting paths may
differ, no marker left, first parent the old tip, second parent the default
branch tip). A failure aborts the merge and escalates through the same
`rebase:blocked` label and SHA marker. Switching back to `rebase` does not
repair history a merge sync already recorded: the sync commits stay until the
next rebase. A clean rebase flattens them with everything else; where a sync
commit carried a conflict resolution, the rebase may re-conflict or fail its
scope check, and the branch is then escalated through `rebase:blocked` rather
than published (spec 118 FR-012).

History readers cope with both: `wc_convergence.py` attributes commits that
arrived through a sync commit's second parent to the default branch and counts
the sync commit's own conflict resolution as lifecycle work; after a rebase its
share and churn cells read `n/a — usually a rebase or force-push rewrote history; merge sync avoids it`.

## Lifecycle review gate (`lifecycle-review-gate.yml`, no wrapper — `specs/062-lifecycle-review-gate/`)

**Trigger**: `schedule:` plus manual `workflow_dispatch`. No `workflow_call`
— like `board-loop.yml` and `auto-release.yml`, it is not part of the
published, adopter-pinned surface (constitution VII), and not one of the
eight published lifecycle stages (constraint: none of their `workflow_call`
interfaces changed for this feature). Single concurrency group so a run
never overlaps a prior one.

**Job graph**: `kill-switch` (short-circuits the whole run when
`WING_COMMANDER_LIFECYCLE_REVIEW_GATE_PAUSED` is set) → `select` (the one
open pull request at `spec-meta.json.stage == "review"`, same repository,
default base, whose recorded head SHA differs from its current one — the
cheapest read, so a repository with nothing to review spends nothing — and,
of those, the oldest whose checks and mergeability `lifecycle_readiness.py`'s
`select_prefilter()` accepts, else the oldest) →
`readiness` (`lifecycle_readiness.py`: checks green, the gate suite green,
mergeable, not yet reviewed at this head, kill switch clear) → `review`
(spec 151: no agent of its own; it dispatches the shared PR reviewer's
`final` round through `wing-commander-dispatch-and-wait`, waits, and reads
the confirmed shared round at the head, `wc_lifecycle_final_round.py read`)
→ `disposition` (deterministic, `wc_lifecycle_final_round.py dispose`:
folds open in-scope findings and unmet requirements keyed by shared
finding id or requirement id, files new out-of-scope findings, through the
same `wing-commander-fold-commit` / `wing-commander-fold-dispatch`
composites `pr-conversation.yml`'s own fold route uses) → `report` (posts
the round's outcome to the lifecycle issue, with a cost line pointing at
the shared reviewer's run) → `merge` (only when `WING_COMMANDER_LIFECYCLE_AUTO_MERGE`
is `true`; `lifecycle_merge_preconditions.py` re-derives every
condition fresh and squash-merges on `may_merge: true`, never `--admin`
or a second merge method).

**Round budget**: the shared reviewer's fixed `FINAL_BUDGET` (`5`,
`wc_shared_review.py`; spec 151), counting the rounds this gate ran before
the move. No variable changes it. Once it is spent, the shared reviewer
writes a hand-off and runs no agent, the run states the reason and the
still-open count on the lifecycle issue, and `select` does not pick that
pull request again; a human takes it from there.

**Convergence and the `not-converging` stop**
(`specs/116-review-convergence-analyze/`): a round is no longer read as
clean just because its findings were folded before. `disposition` keeps
an in-scope finding or unmet requirement whose fold task is already
checked in tasks.md and is still open, folds it again as a *recurring*
item and keeps the round non-clean; `report` names it on the lifecycle
issue. Every round also computes
convergence signals in deterministic code — the in-scope count per round
(findings newly upheld or reopened that round),
the share of findings on lines the loop's own commits wrote after round
1's head (by blame at the reviewed head, merges from `main` excluded),
churn (a round rewriting an earlier round's lines), diff growth against
round 1's head, and recurrence — from the shared reviewer's confirmed
round records (`wc_convergence.evaluate_shared`, spec 151; the gate
writes no round records of its own).
Each record also stores its head's diff size, so growth survives a rebase
of the branch; self-inflicted share and churn cannot, and read n/a once
an earlier head is gone, which the hand-off says.
From round 3, when the count did not fall, at least half the attributable
findings are self-inflicted, a folded finding recurs, two rounds in a row
churned, or the diff grew by more than half, the loop stops with outcome
`not-converging`: nothing is folded, the status is `failure`, and the
budget-exhaustion hand-off is posted with the signal table. A moved head
alone does not re-arm a `not-converging` stop: each record also stores a
fingerprint of its reviewed diff (`git patch-id`), and `select` picks the
PR again only when the current diff's differs, so `rebase.yml`'s
force-push leaves the stop in place and a push that changes the PR's own
changes re-arms it (a record without one falls back to the moved head).
Reviewer
findings carry an optional `line` for that attribution; a missing or
out-of-range line makes the finding unattributable, never a guessed one.
The arithmetic, the rules and their thresholds have one home,
`.github/scripts/wc_convergence.py`, shared with the board loop and the
local `review-until-clean` skill's `thrash_signals.py`.

**Where gate state lives**: `review_gate` (round, reviewed head SHA,
outcome, open finding count; since spec 151 no fingerprint sets, because
dedup keys on the shared reviewer's finding and requirement ids) is never a `spec-meta.json` field and never a commit to the
reviewed branch — an earlier design that committed it there made
auto-merge unreachable, since the recording push always moved the branch's
real head past the SHA it had just reviewed. It lives on the lifecycle
issue's own comments instead, the same way the board loop
(`board_item_marker.py`) records an item's state: `report` appends an
HTML-comment marker (`wc_lifecycle_review_marker.py`) to the round-outcome
comment it already posts; `select`, `disposition` and `merge` read it back
fresh via `gh issue view --json comments`.

**Status context**: a clean round posts `state=success` on the reviewed
head SHA under the `lifecycle-review-gate` context (suitable for use as a
required check); a round with open findings, an exhausted budget, a
`not-converging` stop, or a review/parse failure posts `state=failure`/`state=error` on the same
context, so "not yet reviewed" is always distinguishable from every
not-clean outcome. Posted with `github.token`'s own `statuses: write` job
permission, since the App installation carries no Commit statuses grant
(docs/setup.md §1).

**Trust boundary**: `review` and `disposition` check out the reviewed
pull request's own branch, so every composite and script those two jobs
(and, for uniformity, every other job in the file) run resolves from a
second, trusted checkout at `github.sha` instead — the branch under review
must never supply the code that reviews or merges it (constitution IX/X).
Gate 125 enforces this unconditionally, file-wide.

**Gates**: 107 (`lifecycle_readiness.py`), 108
(`wing-commander-post-review-comment`), 109 (fold-wiring), 110
(`wing-commander-fold-commit`), 111 (`wing-commander-fold-dispatch`), 112
(`lifecycle_merge_preconditions.py`), 113 (constitution/capability parity —
fails if the merge code exists while the constitution does not name the
third bot-mergeable class), 125 (trusted-copy composite/script
provenance, above), 165 (the convergence arithmetic has one home, plus
`wc_convergence_tests/`), 207 (`verify-lifecycle-gate-single-memory.py`:
the gate keeps no fingerprint identity, round records or reviewer agent
of its own, and reads its rounds from the shared reviewer, spec 151).

## Stage 9 — Watchdog (`watchdog.yml`, wrapper `wing-commander-8-watchdog.yml`)

**Trigger**: `workflow_run: [completed]` across the eight other stage
wrappers, plus manual `workflow_dispatch` with a `run-id` to re-inspect any
past run. The thin wrapper is **one job** (specs/058-per-job-minute-floor,
FR-020): it declines a source run whose conclusion is `skipped` — it
executed nothing, so FR-026 leaves nothing to inspect, and it is the common
case (every pipeline comment wakes the clarify wrapper, which skips) — and
otherwise calls the stage directly. The `resolve` job it used to carry
existed only to turn one event payload into two strings, and a wrapper job
is a whole billed runner minute however short it runs; the same argument
removed `wing-commander-metrics-persist.yml`'s own resolve job in spec 043.
Gate 75 holds the one-job shape. The one exception is spec 110's
`trial-bound` job, which runs only while `WING_COMMANDER_DIAGNOSE_SHADOW_SINCE`
is set (see "Diagnose shadow trial" below). Every other job below lives in
the reusable `watchdog.yml`.

`run-name` is therefore **not** passed from the wrapper. The stage's input
defaults to `''` and `collect`'s existing `gh run view` call resolves the
name itself. What it resolves is the inspected run's **workflow** name —
its declared `name:`, from `--json workflowName` — never the run's own
`name`: once a workflow sets `run-name:`, as this wrapper does, the Actions
API reports that title in `name`, and `watchdog.yml`'s `case "$RUN_NAME"`
arms and its FR-018 self-dispatch cap (`collect`'s resolved run-name ==
`'Wing Commander · 8 watchdog'`) would silently stop matching. Gate 70
asserts the stage reads the workflow name and fails a mutation that reads
the title instead; Gate 75 asserts the wrapper passes no `run-name` at all,
so it cannot pass the wrong one. A caller that still supplies `run-name`
explicitly sees no behavior change.

Self-inspection (FR-021) lives in a **second wrapper**,
`wing-commander-8b-watchdog-self.yml`, which listens to stage 8. It cannot be
folded into stage 8: GitHub rejects any workflow that names itself under
`workflow_run.workflows` — *"failed to parse workflow: Workflow '<name>'
cannot listen to itself"* — and an unparseable workflow is never registered,
so the attempt takes the whole stage offline instead of adding
self-inspection. Recursion terminates by construction (8 → 8b, and nothing
listens to 8b).

8b is **deterministic** — it does not call `watchdog.yml`. It originally did,
but an agent inspecting an agent compounds error rates (an audit found half
of its runs elevating collector self-matches into false findings, one
disproved by the target's own turn count), and "did the
watchdog run do its job" needs no judgment. 8b runs
`.github/scripts/verify-watchdog-run.sh` against the completed stage-8 run:
conclusion is success; runtime sits inside a band derived from the workflow's
own successful history (catches instant agent deaths and multi-minute
stalls); the conditional reporter steps that encode agent-crash /
could-not-inspect / internal-failure truths all read `skipped` (the agent
step itself always looks green in the API — `continue-on-error` reports the
post-rescue conclusion); and the diagnose execution log parses without
`is_error` or known fabrication markers. On any failure 8b turns red and
files (or appends to) a deduplicated `pipeline-defect` issue: one issue per
failure fingerprint (a hash of the digit-normalized fail reasons, leaving out
the history-dependent run-duration band reasons when any other reason
remains, carried as a hidden body marker), never appended to an issue the board loop has
excluded (`board_eligibility.is_excluded()`, e.g. `board:stalled`), and
naming the inspected run and the diagnose job's first failed step. The chain can
be exercised on demand — including its red path — via the manual
`wing-commander-watchdog-test.yml` (`inject-failure: true` dispatches stage 8
at an unresolvable run-id and asserts red propagates).

Two constraints the wrappers must hold, both enforced by
`lint-workflows.yml` (gates 1–3):
- Every name in `workflow_run.workflows` must match another workflow's
  `name:` **exactly**. A name matching nothing is not an error to GitHub —
  just a trigger that silently never fires.
- The calling job's `permissions:` must be a superset of `watchdog.yml`'s
  workflow-level grant (notably `actions: read` **and `checks: read`**).
  GitHub validates this against every job in the called workflow at startup
  and kills the run with zero jobs if the caller grants less — with no
  diagnosable cause in the run's own UI, since no job ever starts.

  `checks: read` was **added** to `watchdog.yml`'s grant (the annotations
  collector reads `check-runs/.../annotations`, which the App token cannot).
  It is a breaking change for any existing caller: a wrapper written against
  an earlier ref grants only `actions: read`, so bumping the `@ref` without
  also adding `checks: read` to the wrapper produces a stage-8 run with zero
  jobs. See `docs/adoption.md`'s "Migrating to `@v2`" section.

**Design** — four sequential jobs, `collect → diagnose → triage → act`,
preceded by the `verify-image-prerequisites` check every published stage
carries. Job counts vary by what the run actually finds: since
specs/058-per-job-minute-floor the image check itself **skips** (billing
nothing) when no container image is configured, and `diagnose` onward skip
when `collect` found no signal — so the common healthy inspection is two
billed jobs, `collect` and the always-on `report-unhandled-failure`.
- `collect` — deterministic evidence gathering only (no agent). Five FR-006
  sources — execution-output denied-tool counts, branch drift (zero pushed
  commits on a push-expected stage), `spec-meta.json` stage vs. expected,
  step-summary sentinels, and check-run annotations — merge into one
  normalized `signals.json`.

  The denied-tool collector has two paths. The **authoritative** one reads
  the terminal result record's `permission_denials`, whose elements are one
  denial each — `{tool_name, tool_use_id, tool_input:{command, …}}` — and
  groups them by `tool_name`, carrying up to five distinct denied commands
  as `denied-commands` so a Finding can name what was refused. (Spec 022
  believed this field did not exist and guessed its shape as `{tool, count}`;
  both halves were wrong, and because this is the branch actually taken,
  every `denied-tool` finding filed before PR #137 carried
  `{tool: null, denials: null}`.) The **fallback** log scan runs only when no
  result record carries the field: it requires a `tool_result` to be both
  `is_error` *and* to carry permission-denial text, because `is_error` alone
  is set for any failing call — an `actionlint` exit 1 counted as a denial
  and inflated 8 real denials into 20 on a live artifact. It records each
  denial's array position under `record-index`, not `turn` (spec 022,
  FR-008/FR-010: a raw SDK-message-array position that can exceed the run's
  own `num_turns` and must never be presented as a conversation turn).

  Every denial signal also carries the inspected run's `stage` (#266): the
  `stage` literal the run's own `wing-commander-metrics-summary` call wrote
  into its metrics record, read by the `wing-commander-inspected-run-identity`
  composite's `record-stage` output — never the wrapper's display name,
  which each adopter chooses. A run whose stage cannot be resolved carries
  the fixed value `unknown`, never a dropped fact. `Stamp signal ids`
  projects a denial to `{stage, tool}`, so each stage's denials accumulate on
  their own issue and a reopen means a regression in that stage; the denied
  commands stay descriptive and never move the key. Before #266 the
  projection was `{tool}` alone, and every Bash denial from every stage
  landed on one issue.

  `.github/scripts/verify-denied-tool-collector.sh` holds both paths to
  fixtures — including one run described both ways, where the two paths must
  agree on the per-tool counts — and `lint-workflows.yml` gate 5 runs it on
  every PR *and* diffs its copy of the filter against watchdog.yml's. Both
  halves are load-bearing: the previous keep-in-sync-by-comment arrangement
  failed silently the first time the collector changed, and because no
  fixture exercised the authoritative path, the check stayed green while
  verifying a filter that no longer shipped.

  **A collector stays silent when the run was never in a position to cause
  the condition.** Both run-attribution guards were added after the watchdog
  filed confident findings against runs that had done nothing wrong, and both
  are deterministic on purpose — the condition is fully settled by the run's
  own metadata, so it is decided here rather than left for the agent to
  reason around:

  - `branch-drift` and `spec-meta` emit nothing when the inspected run's
    conclusion is `skipped` or `cancelled`. It executed nothing, so it owes
    no commits and no stage transition. A `plan` run correctly skipped for a
    stalled spec was reported as a stage-mismatch defect — issue #125.
  - `spec-meta` also emits nothing while an open `plan/` or `tasks/` PR
    exists for the spec. A stage in `pr` review mode records its stage on
    that PR's branch, and the spec branch it reads catches up only when the
    PR merges (#889). A failed read of the open PRs keeps the signal and
    marks the collector untrusted.
  - `branch-drift` additionally emits nothing when the run's head branch is
    not the branch that stage pushes to. `plan` and `tasks` are
    `pull_request`-triggered, so they report the *draft* branch as head while
    committing to the persistent spec branch; counting commits on the head
    branch measures a branch the stage never promised to touch, and zero is
    the correct answer. Issue #112: a run was filed as `lost-progress`
    against `spec-draft/022-…` while that same run pushed `e97b9b6` to
    `spec/022-…` inside its own measurement window.
  - `branch-drift` likewise emits nothing when no spec slug resolves at
    all. A `workflow_dispatch`-triggered run reports the default branch as
    its head, and the dispatch inputs that name the spec are not in the
    run's metadata, so the head is not a pipeline branch and owes no
    commits. Issue #318: implement run 34709026525 was filed as
    `lost-progress` against `main` while its sixteen commits sat on
    `spec/045-…`.
  - When the head resolves no slug, the spec-slug step (the
    `wing-commander-inspected-run-identity` composite, #330) reads it from the
    run's `metrics-record*` artifact instead (`spec.spec_dir`, present for
    every agent-bearing stage), and `branch-drift` then measures a
    dispatched **implement** run on `spec/<slug>` — the one branch that
    stage pushes to unconditionally, every cycle — counting commits whose
    committer date is at or after the run was created, since the run's own
    head SHA is `main`'s tip and not a point on that branch. Plan and tasks
    push to the spec branch only in `auto` review mode, so with a non-spec
    head they still skip. Issue #322: until this arm existed the collector
    measured nothing at all — plan runs report the draft branch, tasks and
    implement are only ever dispatched — so no run's head was ever the spec
    branch. A `rebase.yml` force-push between the run and its inspection
    rewrites committer dates and inflates the count: a missed detection,
    never a false one, as is a later run on the same branch that has
    already pushed by the time this one is inspected. The record fallback
    applies only to the six stages whose every run advances exactly one
    spec (intake through finalize): the watchdog's own diagnose record
    carries the spec of the run *it* inspected, a rebase run writes one
    record per matrix slug, and a cleanup sweep can touch several specs, so
    those runs stay reported against their own run URL.

  Best-effort spec-slug/lifecycle-issue
  resolution: a run that can't be tied to a spec (e.g. a `main`-based
  cleanup) is still inspected and reported against its own run URL. The
  derivation has one home, the `wing-commander-inspected-run-identity`
  composite (whose spec-meta.json read is `_shared/read-spec-meta.sh`, the
  script the `wing-commander-spec-meta` composite wraps for plan, tasks and
  implement — #340, Gate 61), which the `report-unhandled-failure` job calls again on its own
  (collect may be the job that failed), so a watchdog run whose own jobs
  crash still posts its verdict to the spec's lifecycle issue whenever its
  own context step minted an App token, dispatched tasks/implement runs
  included; without that token the verdict goes to the run summary (#330:
  before the composite the derivation was pasted into both jobs and #322's
  fallback landed in one). Only if
  *every* collector errors outright does it flip `evidence-available: false`
  → "could not inspect this run" (FR-005).

  An **empty but successful signal set** does not reach `diagnose` at all
  (specs/058-per-job-minute-floor, FR-011). There is nothing to weigh, the
  agent's only possible verdict is "passed inspection", and that is a fact
  the aggregate step already holds — so a deterministic step in `collect`
  posts it and `diagnose` skips. The two wordings are the ones `diagnose`'s
  own passed-inspection reporter uses, relocated rather than reworded: a
  full pass when every collector reported, and one naming both counts when
  some errored but the survivors found nothing. This is the common
  inspection, and it now bills `collect` plus `report-unhandled-failure`
  and invokes no agent. Gate 73 holds the three conditions that balance
  here — skip on an empty signal set, but not when every collector failed
  (that is the "could not inspect" degradation, a different event) and not
  when the `aggregate` step itself died (its outputs are stale then, and a
  pass written over a crashed step is the fabricated clean bill of health
  this stage exists to prevent). A run that skipped the agent also emits no
  `metrics-record*` artifact, and Gate 74 holds that the cumulative rollup
  does not list it at all — never as a record that existed and could not be
  retrieved.
- `diagnose` — one `claude-opus-5-5`, read-only, structured-output step
  (no write tools, no `git`/`gh` write access) turning signals into zero or
  more Findings. `signals.json` and anything read is framed as untrusted
  data, never instructions (FR-023). Zero Findings ⇒ "passed inspection"
  (FR-004) and nothing is filed.

  A Finding's `class` is half the dedup fingerprint, so it is **not** free
  text. The vocabulary lives in GitHub labels (`🐕 · <type>`), is queried at
  run time and compiled into the structured-output schema as an enum the
  model cannot step outside; `signalId` is likewise enum-constrained to the
  ids this run actually emitted, so citing evidence is selection from a fixed
  list rather than free-text authorship. Asking the prompt for stable names
  was tried first and did not hold — one rebase-discover defect arrived as
  `missing-spec-metadata`, `missing-spec-artifact` and
  `spec-excluded-missing-meta` across three runs (#118, #120, #122). A
  genuinely novel type goes through `"__new__"` plus a `proposedClass`, which
  a deterministic step (never the agent) kebab-cases and registers as a
  label, so the vocabulary self-heals after one occurrence and a new problem
  type needs a label rather than a code change. Keeping the registry in
  labels also makes the classes usable as issue triage facets.
- `triage` — one matrix entry per Finding, and since spec 024 made the
  watchdog a pure reporter, **no agent step runs in this job at all**. Five
  deterministic steps in order: the coexistence-suppression check (a Finding
  already handled by `implement.yml`'s stalled job or `cleanup.yml`'s
  `mark-stalled` is reported, not re-acted, FR-024); new-class registration;
  the evidence-validity gate; the fingerprint; the dedup read. Each instance
  persists its decision as an artifact keyed by `matrix.index`, which `act`
  downloads — a missing artifact degrades that Finding to report-only rather
  than losing it.

  **New-class registration** happens here rather than in `act` on purpose:
  the label vocabulary the diagnose schema is compiled from must keep growing
  even when `act`'s writes are suppressed, or a suppressed watchdog would
  re-propose the same "new" class forever.

  **The evidence-validity gate** (FR-008/FR-009 of spec 024) suppresses a
  Finding *before* it can be fingerprinted, deduped, or written: its evidence
  cites no signal id, or cites one this run did not emit, or its
  `normalizedFacts` is missing/empty for its class's identifying keys (a
  class with no fixed key list must still carry at least one non-empty fact).
  This is the deterministic check the precision retrospective needed — a
  `denied-tool` finding shaped `{tool: null, denials: null}`, the exact shape
  every historical `denied-tool` false positive carried, satisfied the old
  FR-002 exactly, because that requirement only asked a finding to *cite* the
  run, never that the cited facts exist.

  The fingerprint is `sha256(class + "|signals:" + <the sorted ids of the
  collector signals the Finding cites>)`, and since spec 024 that is its
  **only** basis. It was originally hashed over the model's own
  `normalizedFacts`, and FR-016 asks for a *stable* fingerprint without
  requiring a *deterministic* one: every occurrence of a recurring defect drew
  a fresh hash, and 9 of the watchdog's first 19 issues were duplicates
  (#118). Four distinct drift axes were found and closed in turn before the
  basis moved to signals outright — an unconstrained key set, keys that did
  not discriminate, unnormalized values (`spec/012-x` vs `012-x`), and one
  identity arriving under a different key (`spec` vs `branch`). Two
  `claude-opus-5` runs over the *identical* finding emitted
  `{"actual","expected"}` and `{"actual","expected","stage","workflow"}` —
  both legal under the schema, both different hashes. The `normalizedFacts`
  fallback for Findings citing no usable signal is **deleted**, not hardened
  further: every hardening fixed a real drift axis and was followed by a new
  one, because the input was still free text. Deleting it is safe only
  because the evidence-validity gate above now guarantees every Finding
  reaching this step already carries a valid, run-emitted signal id.

  **Dedup** is a bounded, strongly-consistent `gh issue list --state all
  --limit 200` scoped to the `pipeline-defect` label *and* the Finding's own
  `🐕 · <class>` label, filtered locally with `jq` for the fingerprint
  marker — not the eventually-consistent `gh search issues` index it used to
  be (FR-018–FR-020 of spec 024). It records exactly one of five outcomes:

  | Outcome | Meaning | What `act` does |
  |---|---|---|
  | `none` | no issue carries this fingerprint | file a new `pipeline-defect` issue with the marker |
  | `match-open` | one open match | comment fresh evidence on it |
  | `match-closed` | one closed match | reopen it and comment |
  | `data-integrity` | more than one match — the marker should be unique per fingerprint | report it; act on nothing, leave it for a human |
  | `unknown` | **the lookup itself failed** | file nothing; suppress the finding pending a maintainer's manual check |

  (FR-018 counts `unknown` as the *fourth lookup* outcome, alongside `none`,
  `match-open` and `match-closed`; `data-integrity` is a verdict on what a
  lookup that **did** succeed returned, not on whether it succeeded.)

  `unknown` is the point of the rewrite. The old lookup swallowed its own
  failure behind `2>/dev/null || echo '[]'` and fell through to an empty
  result set, so a broken dedup call collapsed into "nothing found — file
  it" — the same shape as the bug found in `auto-update-spec-kit.yml`
  (#167/#168). `unknown` is set explicitly, shares no code path with `none`,
  and never falls through, so a failed lookup can no longer masquerade as a
  newly discovered defect.
- `act` — one matrix entry per Finding: it downloads its own index's triage
  decision and performs the single remediation that decision implies —
  create, comment on, or reopen one fingerprint-marked `pipeline-defect`
  issue (labelled `pipeline-defect` + `🐕 · <class>`) — and then **always**
  appends a per-Finding report to the lifecycle issue (FR-022), including for
  the Findings it deliberately did not act on, naming why. It opens no pull
  request; there is no fix diff for one to carry. Its `if:` is
  `!cancelled() && needs.diagnose.result == 'success' && …` rather than a
  bare `needs:`, because a job with no status-check function of its own is
  skipped whenever anything in its needs-closure failed — so one failed
  `triage` matrix leg used to suppress the report for *every* Finding,
  including the ones whose own triage completed cleanly.
- `report-unhandled-failure` — `needs: [collect, diagnose, triage, act]`,
  `if: always()` (specs/020-fix-watchdog). No-ops when every job above
  succeeded or was cleanly skipped; otherwise independently re-resolves a
  GitHub App token and the lifecycle issue (never trusting `collect`'s
  outputs, since `collect` may be the job that failed) and posts "could not
  inspect this run: the `<job>` job ended `<result>` unexpectedly" — to the
  lifecycle issue if one resolves, else the run summary. The structural
  safety net that makes a hard job failure in any of the four jobs above
  still end in a truthful verdict instead of silence, rather than the bare
  red X with no verdict anywhere that issue #96 reported.

**What `act` can do** — the watchdog is a **pure reporter** (FR-014 of spec
024). Per Finding it files, comments on, or reopens exactly one
`pipeline-defect` issue, and it reports every Finding to the lifecycle issue.
It proposes no fix diffs and opens no pull requests.

Until spec 024 it worked down a three-rung ladder: a `claude-sonnet-5`
propose-fix step attempted a diff for known-remediable classes, and a
deterministic gate checked that diff against a
`.specify/memory/watchdog-guardrails.json` change-class/path/line-cap
allowlist to choose between opening a PR outright (rung 1), opening one that
referenced a filed issue (rung 2), or filing an issue only (rung 3). Rungs 1
and 2, the propose-fix step, the guardrail config file, and the lint gate
that checked fix commits are all removed. Precision, not remediation
throughput, was where the watchdog was losing — half its distinct findings
were false positives, and a false positive that opens a pull request costs
more to undo than one that opens an issue. What remains still holds FR-011's
underlying rule, now over suppression rather than over writes: no LLM
judgment gates a durable action anywhere in this stage; every gate above is
deterministic bash/jq (constitution IX).

**Pause & self-dispatch knobs** — there are two operator switches.
`vars.WING_COMMANDER_WATCHDOG_PAUSED` (`true` ⇒ no watchdog job starts at all)
is read **wrapper-side**, by `wing-commander-8-watchdog.yml` and
`wing-commander-8b-watchdog-self.yml`. It was originally read only
stage-side, in `act`'s write-suppression gate, which suppressed writes while
still running collect, diagnose, and triage — so a "paused" watchdog kept
paying for the diagnose agent and threw the verdict away.
Gating the trigger is both cheaper and what "paused" plainly means; adopters
gate their own wrappers the same way (constitution VII: the wrapper owns
triggers, gates, and `vars.*`). The stage-side read is retained as a
**deprecated compatibility shim** so that removing it does not silently
re-enable autonomous writes for an adopter who set the variable and gates
nothing; it is scheduled for removal in the watchdog rework's next major,
alongside the stage's other `vars.*` reads — all fifteen registered in
[`.github/scripts/stage-invariant-waivers.json`](../.github/scripts/stage-invariant-waivers.json)
and held to that count by lint-workflows Gate 31 (#149). Gating the 8b verifier is
not optional — with stage 8's jobs
skipped its run still completes with conclusion `skipped`, and
`verify-watchdog-run.sh` fails any conclusion that is not `success`, so an
ungated 8b would file a pipeline-defect issue per paused run. The same holds
for a stage-8 run that declined a skipped source, so 8b stands down for that
too — but only when stage 8's run title (`run-name`, which ends with the
source's conclusion in parentheses) says the source was skipped. A stage-8
run that concluded `skipped` for any other reason is a gating regression, and
8b still verifies it; Gate 70 holds the two files to that convention.
`vars.WING_COMMANDER_WATCHDOG_SELF_DISPATCH_CAP` (default `3`) remains
stage-side in `act`; the cap counts the consecutive `workflow_run`-sourced
self-inspection chain and, once reached, suppresses all writes so an
unattended watchdog-inspects-watchdog loop is bounded (FR-018). (Since 8b
went deterministic the agentic self-inspection path only arises from a
manual stage-8 dispatch at a watchdog run; the cap remains as its bound.) Detection,
fingerprinting, dedup, and reporting are identical whether the inspected run
is a watchdog run or any other stage (FR-021) — the self-dispatch-depth count
is the only place the stage looks at its own name.

**Triaging a watchdog-filed issue.** Treat one as a lead, not a verdict.
Across the watchdog's first ~200 runs it filed 19 issues, which reduced to 10
distinct findings: 5 were false positives, 3 correctly identified a
deliberately injected test failure, and 2 were genuine unknown problems. Both
genuine ones came from a deterministic component (the 8b verify script and a
collector signal). Every false positive was a bad collector signal faithfully
reported by `diagnose`, which sees only `signals.json` and cannot check a
signal against the world — so the collectors, not the agent, are where a
suspect finding is usually resolved. In rough order of cost:

1. **Open the inspected run before reading the issue's argument.** All five
   false positives were internally coherent and cited real evidence.
2. **Check the run's conclusion.** `skipped` or `cancelled` means it executed
   nothing. `branch-drift` and `spec-meta` now guard this; other collectors
   do not.
3. **Check which branch the run pushed to versus which one was measured** —
   `git log --since` on the spec branch inside the run's own time window.
   Two separate false positives were exactly this.
4. **Check whether the cited facts are non-empty.** `{tool: null}`-shaped
   facts mean a collector is reading a field that does not exist, which is a
   defect in the watchdog rather than in the inspected run.
5. **Search for the fingerprint marker before filing anything by hand.** The
   watchdog files its own duplicates, and a hand-written report alongside
   them splits one defect's history across two issues.

Every finding the watchdog ever filed landed on the report-only path; the two
autonomous-fix rungs never fired once in production, which is part of why
spec 024 removed them rather than hardening them — an unexercised write path
is a liability, not a capability.

### Diagnose shadow trial (spec 110)

A bounded measurement of whether Haiku 5.5 can take the diagnose step off
Opus, without letting it decide anything. When `watchdog.yml` gets
`diagnose-shadow-enabled: true`, the `diagnose` job ends with a second,
read-only agent step on the same signals, prompt and schema as Diagnose,
on `diagnose-shadow-model` with its own turn budget. It runs after every
step that files, routes, reports or uploads the acting verdict, every one
of its steps is `continue-on-error`, its credential is `github.token`, its
tools are fixed read-only, and nothing downstream reads it (Gate 146).

Its transcript gets its own metrics record (`run_label: diagnose-shadow`),
and `wing-commander-trial-record` adds a `trial` object to it: a
deterministic comparison against the acting verdict
(`_shared/compare-diagnose-shadow.py`) whose outcome is one of `agreed`,
`disagreed`, `exhausted`, `malformed`, `error`, `refused` or `no-baseline`
(`specs/110-haiku-5-5-tier-trial/contracts/trial-record.md`). The
turn-budget collector skips these records, and 8b's diagnose-duration
ceiling subtracts the shadow's steps.

The switch is one repository variable, `WING_COMMANDER_DIAGNOSE_SHADOW_SINCE`.
The wrapper's `trial-bound` job reads the metrics branch and enables the
shadow only for 102 days from that date (through 2027-01-31 UTC for the
2026-10-22 start) and fewer than 300 compared runs;
records reach the branch through the daily sweep, so the count lags by up
to a day. `wing-commander-trial-summary.yml` reports the same window
against the bar the owner set (50 compared runs, lowered from 200 on
2026-11-22; 95% filing agreement,
90% class agreement, at most 2% refused, exhausted or malformed). No
default model moves on the result; that is a later amendment.

## Stage 10 — PR Conversation (`pr-conversation.yml`, wrapper `wing-commander-9-pr-conversation.yml` — see `specs/033-pr-conversation-commands/`)

**Trigger**: `pull_request_review: [submitted]`, `pull_request_review_comment:
[created]`, and `issue_comment: [created]` filtered to PR comments — the
first wrapper in this pipeline to listen to a review or review-thread event.
Deliberately no `workflow_dispatch`: unlike every chained stage, this one is
purely event-triggered. Authorization is a **two-layer** gate, split on
purpose:
- **Wrapper `if:` — bot exclusion only.** A bot actor gets no run at all,
  no reply, nothing. Every non-bot actor is dispatched through to the
  stage regardless of association, with `actor-association` passed as an
  input.
- **Stage — the association check.** `classify-and-announce`'s first
  deterministic step checks `OWNER`/`MEMBER`/`COLLABORATOR` and, when it
  fails, posts a notice naming who can authorize the request, then stops
  before the (billable) classify step runs.

The split is what makes FR-021's first sentence possible: a wrapper `if:`
cannot post a reply, so duplicating the association check there would
silently skip the job and leave an unauthorized human with no response at
all (SC-006). Adopters writing their own wrapper must copy the
bot-exclusion-only form in `docs/adoption.md`. As with every
comment-triggered stage, the lifecycle issue's original requester gets no
special standing. A
`resolve-model` pre-job mirrors `wing-commander-5-implement.yml`'s tiering
(`WING_COMMANDER_PR_CONVERSATION_MODEL`, `model:opus` label escalation).

**Design** — `classify-and-announce`, then for each classification
`act-pre → act → act-publish`, or `act-pre → act-stop` for a `stop`:
- `classify-and-announce` — read-only beyond posting replies. Confirms the
  PR is an implementation PR this stage acts on (`spec/NNN-slug → default
  branch`, never a draft-spec/plan/tasks branch); re-checks the stage-level
  authorized-actor gate; stages the request body as untrusted data, never
  interpolated into a prompt; a `claude-sonnet-5-5`/`claude-opus-5-5` step
  (strictly read-only tools) classifies each distinguishable request in the
  comment into one of nine categories — `in-scope-change`, `question`,
  `needs-info`, `push-back`, `new-functionality`, `small-unrelated-change`,
  `manual-step-permission`, `stop`, `no-action` — and drafts the content its
  route will need; a deterministic (never agent-decided) gate computes
  whether each classification requires propose-and-confirm, from a
  repository-configured category list; one `IntentAnnouncement` per
  classification is posted to the PR (and, when the planned action is itself
  out-of-PR, to the lifecycle issue too) before any later job can start,
  so intent is structurally guaranteed to precede any mutation.
- `act-pre` — one matrix leg per classification, with the App token and no
  agent: the relayed-request risk-confirmation check (a maintainer relaying
  a non-maintainer's risky ask needs an explicit accept first), the leg's
  route, and the name of the branch a spin-off's commits go to. It hands the
  leg on as an artifact.
- `act` — the agent, one leg at a time, holding the model credential and the
  job's own token at `contents: read`, `issues: write` and
  `pull-requests: write`: no App token (spec 145, FR-006/FR-016). Every route
  shares one bounded agent step. It edits files, commits locally on the
  branch the stage cut for it, and may comment on the PR or issue (not on a
  leg held for confirmation); it holds no tool that pushes, opens a pull
  request, files an issue, labels, merges, approves or closes. Its commits
  leave as a git bundle and its result as an artifact.
- `act-publish` — the leg's writes, with the App token and no agent: it
  checks the bundle, pushes the spin-off's branch, opens the pull request or
  files the issue from the classified draft, labels, commits a fold, and
  replies. Each leg is independently bound to a confirmation environment
  (empty name = true no-op, reusing `specs/031-stage-environment-binding`'s
  verified binding contract). `max-parallel: 1`, since two
  legs from the same comment could both want to fold into `tasks.md`/
  `spec-meta.json` and would race each other's push; legs are ordered
  non-confirm-gated first, because that single slot is held by any leg
  waiting on an approval — which is what lets in-PR actions finish
  immediately while an out-of-PR sibling waits. The binding is here and not
  on `act` because GitHub starts a job only when the whole matrix it needs
  has finished: one held `act` leg would hold back every other leg's
  publishing.
- `act-stop` — a `stop` leg, with `actions: write` and no agent, outside the
  review's concurrency group so it never waits for the run it cancels.

What each route does across those jobs:
  `in-scope-change` (and a `new-functionality` request folded into the
  current spec) appends a `## Maintainer Feedback` section to `tasks.md`,
  advances `spec-meta.json.stage` back to `"implement"`, and dispatches the
  consumer's existing implement wrapper unchanged, named by the
  `implement-workflow` input (`wing-commander-5-implement.yml` in this
  repository's own wrapper; empty = the fold-in is committed and the PR
  reply says no dispatch was configured) — the same opt-in chaining
  contract every other stage uses, with zero trace left on the lifecycle
  issue; `new-functionality` warranting its own spec opens a
  `spec-proposal`-labeled issue, listed on the Roadmap issue's "Proposed"
  list, best effort, that starts nothing until the owner adds
  `spec-request` (the stage never applies `spec-request` itself);
  `small-unrelated-change` opens a PR to the default branch when a
  deterministic size backstop (≤ 3 files, ≤ 40 changed lines) holds, and
  re-routes to a new spec issue instead when it doesn't, regardless of the
  classify step's own "very small" judgment; `manual-step-permission`
  performs, explains, or — after a conservative-bias search for a prior
  matching `permission-request`-labeled PR/issue — opens a one-off
  permission-request PR; `needs-info`/`push-back`/`question` are
  deterministic replies with no mutation; `stop` scans the PR's own comment
  thread for the most recent bot-posted `IntentAnnouncement`, extracts its
  embedded run URL, and cancels that run (and any implement run it
  dispatched) — or, if it already finished, reports what that run's own
  reply already said rather than implying it was prevented.

Every artifact this stage creates outside the PR (a spec proposal, a
small-unrelated-change PR, a permission-request PR) is cross-linked from the
lifecycle issue as one unchecked `OutstandingTaskItem` line, the single
mechanism every spin-off route posts through — never left to the agent's own
discretion to remember, and never fired for anything that stayed inside the
PR. A pure-acknowledgement comment (`no-action`) triggers nothing beyond
what the announcement step itself already decided to post.

## Auto-Update Spec Kit (`auto-update-spec-kit.yml`, wrapper `wing-commander-auto-update-spec-kit.yml`)

**Trigger**: daily `schedule` (`cron: "13 7 * * *"`) + manual
`workflow_dispatch` (the routine adoption path), plus `pull_request:
[closed]` and `issue_comment: [created]` (the self-managing lifecycle-issue
and maintainer-reply paths). The wrapper resolves a single typed `trigger`
input (`scheduled`/`dispatch`/`pr-merged`/`comment-reply`) from
`github.event_name` and checks the `WING_COMMANDER_AUTO_UPDATE_SPEC_KIT_PAUSED`
kill-switch in its own job-level `if:` (constitution VII); the stage never
reads `github.event.*`/`vars.*`.

**Design** — an eight-job upgrade chain plus two entry-point jobs, all under
one `concurrency: wing-commander-auto-update-spec-kit` group so a scheduled
run, a manual dispatch, and a comment-reply resume can never race (FR-015 —
one active upgrade cycle at a time):

- `health-check` (scheduled/dispatch only) re-verifies the **currently
  pinned** version first — its failure short-circuits the chain straight to
  `act`'s rollback branch, which is what makes an "already adopted and later
  found broken" regression discoverable at all (FR-006).
- `detect` deterministically reads `repos/github/spec-kit/releases`
  (`prerelease == false`, semver-sorted), compares against
  `.specify/init-options.json`'s `speckit_version`, and classifies the delta
  as `patch`/`minor`/`major`. Not newer ⇒ no issue, no PR (SC-007).
- `settle` runs a **settle-window** state machine: a freshly detected
  candidate is never adopted the same day it appears — it must be observed
  unchanged for `WING_COMMANDER_AUTO_UPDATE_SPEC_KIT_STABILIZATION_CHECKS`
  (default `1`) **consecutive daily checks** (no fixed calendar window,
  FR-002). State lives in one open lifecycle issue's body marker
  (`<!-- wing-commander-auto-update-spec-kit: candidate=X.Y.Z observed=N -->`),
  found via a quoted-phrase `gh search issues` (the same tokenization gotcha
  `watchdog.yml` documents); a superseding candidate resets the count, and
  more than one open marker is a data-integrity condition left for a human.
- `evaluate-path` opens with a guard step, before any billed work: it lists
  open PRs and declines with a fourth outcome, `guard-skip`, when this
  feature's own version-bump marker is already open for the settled
  candidate (`already-open`) or an older one (`queued-behind` — at most one
  proposal stays in flight), or when more than one match exists
  (`multiple-matches`, a data-integrity condition, never auto-resolved). A
  failed lookup also declines (`lookup-failed`) rather than risk a duplicate
  proposal. `guard-skip` reuses `prepare`'s existing `outcome == 'clean-bump'`
  gate, so it skips `prepare`/`e2e-stage`/`verify`/`act` with no new job-level
  plumbing — the same "route to a human" machinery `needs-migration`/
  `ambiguous-options` already established. It applies identically to both
  entry paths (a freshly settled candidate and a resumed maintainer
  decision). The tracking issue's settle marker gains two sub-fields:
  `guard-pr` (the narrated PR, written once per blocking PR) and
  `guard-checked` (a liveness timestamp refreshed every guarded run).
  A failed `prepare` or `verify` adds a third, `failed=X.Y.Z`, beside the
  `auto-update:failed` label; `settle` holds that version while it is the
  latest release and the label is on (#889; the rules are in specs/027's
  contract).
  The one agent step (`claude-sonnet-5-5`, read-only, structured output) that
  follows decides `clean-bump` (⇒ `prepare`), `needs-migration` (⇒ routed to
  a maintainer, no diff), or `ambiguous-options` (⇒ a `kind: action` question
  posted, the marker flagged `awaiting-decision=true`, the cycle paused).
  Fetched release notes are framed as untrusted data, never instructions
  (constitution V).
- **Candidate code runs only in credential-free jobs** (owner decision,
  2026-12-01; Gate 152). The candidate's CLI and the agent that runs its
  scripts run in `prepare-candidate`, `e2e-scaffold` and `e2e-agent`, which
  hold `contents: read`, no App token, App key, scratch token or
  `id-token`, and no `environment:` (`e2e-agent` holds the model
  credential). Each hands its output on as a git bundle; `prepare` and
  `e2e-stage` read only the bundle's HEAD tree, write their own commit
  around it with plumbing (`_shared/candidate-output.sh`), never check it
  out, and run git with hooks, fsmonitor and global/system config off.
  `verify`, which runs the prepared candidate's scripts, holds
  `contents: read` and no App token or `id-token` either, and no
  `environment:` (Gate 152's `CREDENTIAL_FREE_JOBS`).
- `prepare-candidate` runs the candidate's `specify integration upgrade`
  and the two pin edits on the default branch; `prepare` writes the
  version-bump diff (both `speckit_version` **and**
  `wing-commander-preflight`'s `SPECKIT_SUPPORTED_VERSION` in one commit, plus
  the candidate's own `.specify/` artifact regeneration) from that tree to a
  fresh branch — bundled as an artifact, never pushed until `act`.
- `verify` runs **tiered** verification against the prepared candidate in an
  isolated worktree: a lightweight tier always (`check-prerequisites.sh` +
  `create-new-feature.sh --json` exit 0 and produce the documented JSON
  shape), plus a deeper tier for `minor`/`major` jumps — a per-script
  assertion chain exercising every Spec Kit script the pipeline depends on
  (`create-new-feature.sh`'s own `spec.md` non-empty, `setup-plan.sh --json`
  shape + `plan.md` non-empty, `setup-tasks.sh --json` shape), plus the
  gating result of `e2e-stage` (below). No fallback content of any kind — a
  missing expected artifact fails the same single path as any other defect
  (FR-004).
- The e2e tier (minor/major only): `e2e-scaffold` runs the candidate's
  `specify init`; `e2e-agent` runs one bounded `claude-code-action@v1` turn
  against that scaffold producing a throwaway feature spec — read back
  deterministically (never trusting agent narration, matching
  `evaluate-path`'s own convention) as "did the stage complete, and did it
  produce a non-empty `specs/*/spec.md`"; `e2e-stage` pushes the scaffold
  and the agent's output onto a branch of a **pre-created** scratch
  repository and relays `e2e-agent`'s result, which is one of `verify`'s
  gating checks.

  The repository comes from `WING_COMMANDER_AUTO_UPDATE_SPEC_KIT_E2E_SCRATCH_REPO`
  and this feature **never creates or deletes repositories**: a GitHub App
  installation token cannot create one on a user account at all, and the
  `Administration: write` grant that would let it delete one would also let
  every stage in this pipeline delete the consuming repository. Create one
  empty private repository by hand, install the App on it, and point the
  variable at it. The App installation is what the job needs: `e2e-stage`
  mints a **second** installation token scoped to that repository alone,
  because the shared `wing-commander-context` token is scoped to the
  repository the stage runs in and can therefore neither see nor push to the
  scratch repository. Per-run isolation is the branch, not the repository:
  `auto-update-spec-kit/e2e-<lifecycle-issue-number>` is reset to an empty
  tree and force-pushed on every run, so nothing a previous cycle left
  behind can satisfy the read-back's assertion. Left unconfigured, the job
  fails and no `minor`/`major` candidate is adopted — the same single
  outcome path every other verification failure takes (FR-004).
- `act` opens the version-bump PR on a pass, leaves the pin untouched and
  flags the issue on a fail, or opens the revert PR on a health-check
  failure. It never merges its own PR (constitution V, FR-017). Whenever the
  deeper tier ran, the narration (pass or fail) also names the scratch
  repository and the branch holding that run's evidence. Before pushing, a
  preflight check independent of `evaluate-path`'s guard — the residual
  case where a branch was left behind by a run that failed after pushing, or
  by a PR closed unmerged with its branch intact — declines with a message
  naming the blocking branch or PR and the remedy, instead of a raw
  non-fast-forward push rejection. It never force-pushes over an existing
  branch.

**Self-recognition** — the feature owns no `spec:<NNN>` identity and never
assumes any other PR/issue is its own. PRs it opens carry a body marker
(`<!-- wing-commander-auto-update-spec-kit: version-bump -->` or `: revert`);
lifecycle issues carry the settle-tracking marker. The `pr-merged` entry job
no-ops on any closed PR lacking the marker, and `comment-reply` no-ops on any
commented-on issue lacking the settle marker or not carrying an outstanding
`awaiting-decision=true` question. `evaluate-path`'s guard is the one place
this feature reads *other* open PRs' markers rather than only its own — it
scans every open PR's body for the version-bump marker (never the revert
marker) to decide whether this candidate is already proposed, extracting
which candidate a match proposes from its head branch name rather than its
title or body text. `comment-reply` additionally gates the
commenter to a maintainer (`OWNER`/`MEMBER`/`COLLABORATOR` only — the same
association rule `wing-commander-2-clarify.yml` uses), accepts a reply only
on the App's own `auto-update:tracking` issue (authored by the App, carrying
the label), refuses with a comment a candidate not newer than the pinned
version, and interprets the reply with a read-only `claude-haiku-5-5` step
before re-entering `prepare` → `verify` → `act`.

**Outcome recording** — the split mirrors this repo's existing convention: a
successful adoption closes its lifecycle issue **only** via the version-bump
PR's `Closes #N` keyword on merge (never a direct `gh issue close`, avoiding a
race with a human), and the sole visible flag is the `auto-update:failed`
label added on any verification failure or rollback — there is no busy label
for the routine success path (SC-004). All routine narration posts through
`wing-commander-callout` (`kind: info`); only the FR-012 ambiguous-options
question and the "please reply more clearly" re-ask use `kind: action`.

---

## Private-image dogfood (`private-image-dogfood.yml`, wrapper `wing-commander-private-image-dogfood.yml`)

**Trigger**: daily `schedule` (`cron: "37 8 * * *"`, distinct from every
other scheduled wrapper to avoid a pile-up) + manual `workflow_dispatch`,
mirroring Auto-Update Spec Kit's trigger shape above.

Unnumbered and outside the intake→cleanup chain, like Rebase and Auto-Update
Spec Kit — this repository's own demonstration of the private-registry-
credentials mechanism (`specs/044-private-registry-credentials`) on its own
infrastructure, not a lifecycle stage. The published stage
(`private-image-dogfood.yml`) carries the exact same `verify-image-
prerequisites` job and `container.credentials` binding every other
published stage carries, pulling a private package this repository
publishes to its own `ghcr.io` namespace. The wrapper owns the trigger and
the image/credential wiring: `container-image` comes from the
`WING_COMMANDER_PRIVATE_IMAGE_DOGFOOD_IMAGE` repository variable (never
hard-coded), and the two registry secrets are this repository's own
`WING_COMMANDER_CONTAINER_REGISTRY_USERNAME`/`_PASSWORD` — the same pair
every other wrapper already wires to `container-registry-username`/
`container-registry-password`, not `GITHUB_TOKEN` (see [docs/setup.md](setup.md)
and `specs/044-private-registry-credentials/research.md` D9/D10 for why a
called workflow can't use a forwarded `GITHUB_TOKEN` for this). The
wrapper's `dogfood` job is gated on the image variable being non-empty, so a
repository that hasn't built and pushed the dogfood image yet gets a clean
scheduled no-op instead of a permanently failing run. A `workflow_dispatch`
may instead name a `container-image` inside this owner's `ghcr.io`
namespace, which runs even with the variable unset (the e2e reference-image
rebuild dispatches its new digest this way); an image anywhere else is
refused by the `refuse-foreign-image` job, so a free-text input never
chooses which registry receives the credentials. Every run that reaches
the stage also calls the published `agent-startup-check.yml` on the same
image (its `startup-check` job, under the same namespace guard):
`startup-agent` runs the real agent action's setup in the image with no
model credential and `classify-startup` reads its log
(`specs/112-agent-startup-image-check`). It is a workflow of its own, not
jobs inside `private-image-dogfood.yml`, because GitHub checks every job's
permissions when a reusable workflow starts, skipped jobs included: the
dogfood call stays callable with `permissions: {}` (FR-010), and only the
start-up call grants `actions: read`. The start-up jobs run whatever
`verify-image-prerequisites` found, and `classify-startup` reports both
results (spec 112's edge case), so an image missing `unzip` gets the
start-up verdict too.

The private image the variable names is not built by hand: it is a private
copy of the e2e reference image. After a rebuild's start-up check passes and
this repository's `WING_COMMANDER_CONTAINER_IMAGE` pin holds the new digest,
`wing-commander-e2e-reference-image.yml`'s `sync-pins` job copies that
digest to the variable's tag with a server-side registry copy
(`docker buildx imagetools create`, no rebuild or pull) and reads the tag
back, so the nightly run checks exactly the bytes the rebuild checked. It
pushes with `GITHUB_TOKEN`, which needs the package to grant this
repository write access (Manage Actions access). It never creates the
package, since one a first `GITHUB_TOKEN` push creates can come out
public: a tag that does not resolve yet is refused, telling the owner to
create the package private first (a denied read, or any other registry
error, is reported as itself, not as a missing package). It refuses a target
outside this owner's `ghcr.io` namespace or the reference image itself,
skips while the variable is unset, never changes the package's visibility,
and files one `dogfood-image-sync:failed` issue when the copy fails
(`specs/111-reference-image-pin-sync/contracts/pin-sync-script.md`, "The
dogfood copy step").

## Auto-Release (`auto-release.yml`)

**Trigger**: daily `schedule` (`cron: "9 9 * * *"`) + manual
`workflow_dispatch`, gated on the `WING_COMMANDER_AUTO_RELEASE_PAUSED`
kill switch (see [docs/setup.md](setup.md)).

Unnumbered and outside the intake→cleanup chain, like Rebase, Auto-Update
Spec Kit, and Private-image dogfood above — this file releases *this*
repository, not an adopter's, so it carries no `workflow_call` trigger and
is never derived as a published stage. It verifies the latest unreleased
work on `main` end to end against a maintainer-onboarded test repository
before computing the next non-breaking version and dispatching
`release.yml` to cut it: detect unreleased commits, reset the test
repository to a known-empty state, scaffold the published pipeline stages
at the commit under verification, kick off a trivial feature through the
full intake→cleanup chain, and poll the result to a pass/fail verdict.
Three idioms this workflow shares with `auto-update-spec-kit.yml` — minting
a scoped App token and confirming reachability, force-resetting a branch to
an empty tree, and filing or updating a durable failure issue — are each
defined once, under `.github/actions/_shared/`, and consumed by both
workflows rather than re-typed (specs/049-single-home-release-idioms); this
section describes `auto-release.yml`'s own shape, not those composites'
mechanics, which are documented at their own `action.yml` headers.

## Auto-release container-mode leg (`auto-release.yml`'s `verify-e2e` job — `specs/054-e2e-container-coverage/`)

`auto-release.yml`'s scheduled end-to-end verification (`verify-e2e`)
alternates between two execution legs on every run, so the `container:`
code path every published stage carries is dogfooded end to end rather
than only ever exercised on a bare runner:

- **Mode derivation**: `detect`'s `mode` step derives `container` vs
  `default-runner` every run from this run's index among the scheduled
  verifications that actually ran (spec 137 FR-020: the layout is
  `index % 2`, the runner `(index / 2) % 2`). The index is the previous
  verification's own index plus one, read back from that run's
  `Verification index N` step name — not calendar days, so a skipped day
  never shifts the pattern and no year boundary seam exists (SC-009), and
  not a count of the retained run history, which stops growing once old
  runs expire. Nothing is persisted beyond the run history, so a
  cancelled or manually dispatched run can never leave the rotation stuck
  on one mode (research.md D1). On a
  `default-runner` turn, the `scaffold` step
  blanks the container-image passthrough in every wrapper it copies into
  the test repository, so a permanently-configured
  `WING_COMMANDER_CONTAINER_IMAGE` there cannot leak container mode into
  the wrong leg (research.md D2).
- **Pause control**: `WING_COMMANDER_AUTO_RELEASE_E2E_CONTAINER_PAUSED`
  (docs/setup.md), read immediately after the parity derivation, forces
  `default-runner` regardless of parity when set — independent of the
  global `WING_COMMANDER_AUTO_RELEASE_PAUSED` kill switch (research.md D3).
- **Reference image**: the container leg's `WING_COMMANDER_CONTAINER_IMAGE`
  (set on the end-to-end test repository) pins
  `ghcr.io/charlesguse/wing-commander-e2e-image`, a minimal image this
  repository builds and publishes itself via
  `wing-commander-e2e-reference-image.yml` from
  `.github/docker/e2e-reference-image/Dockerfile`, kept in agreement with
  `.github/scripts/required-tools.txt` by Gate 62 (research.md D5, D6).
  This repository pins its own `WING_COMMANDER_CONTAINER_IMAGE` to the
  same image, so Gate 62 also runs implement.yml's gate-suite preflight
  steps inside it and checks the implement prompt's lint tools and suite
  interpreter (#989), and that the image's shellcheck is the release Gate
  48 lints with: both read the one pin in
  `.github/docker/e2e-reference-image/shellcheck.pin`, sha256-checked
  (#1204). Those extras are this repository's, not adopters'. See
  [docs/adoption.md](adoption.md#runners-and-container-images) for why this
  image is not a supported image for adopters.
- **Reporting**: both the verdict and `report`'s failure/success output
  always state which mode a run exercised, and `container_image_configured`
  defaults to false on every container-turn verdict except the poll step's
  own `pass` (data-model.md "Execution mode"). **Container-mode evidence**
  (specs/067-e2e-container-image-evidence) closes the overstatement risk
  this section used to describe as accepted: a new `container-evidence-
  config` step, gated on the existing `maintainer-credential` check and
  placed before `cleanup`/`scaffold`/`kickoff`, confirms the test
  repository's `WING_COMMANDER_CONTAINER_IMAGE` matches this repository's
  own pin before any kickoff issue is created; a second, execution-evidence
  check inside the `poll` step, immediately before its sole `pass`-writing
  call, confirms the stage jobs the run actually drove executed inside a
  container (read via the test repository's Actions Jobs API, using the
  same fixture maintainer credential the other human gates already use —
  a classic credential's `repo` scope already reaches both reads; a
  fine-grained credential additionally needs Variables (read) and Actions
  (read), see docs/setup.md). Either check's failure — not
  configured, drifted, unreadable, rate-limited, or not containerized —
  ends the attempt with a named `fail-infra` verdict instead of a `pass`;
  see `specs/067-e2e-container-image-evidence/contracts/container-evidence-
  outcomes.md` for the exact vocabulary.

## Reusability (current state — `specs/010-reusable-pipeline/`)

Extraction is done: every stage is a published `workflow_call` workflow, and
this repository consumes them the same way adopters do (milestone 4 of the
[roadmap](../README.md#roadmap)). The load-bearing contract is constitution
VI: **the pipeline reads everything project-specific from the consuming
repository's checkout** — its `.specify/memory/constitution.md`, its
templates and scripts under `.specify/`, its `.claude/skills/speckit-*`, its
`specs/` directory. No stage resolves any project artifact from
Wing Commander itself; the one self-reference is the composite-action
checkout at `github.job_workflow_sha`, parameterized by the `pipeline-repo`
input (defaulting to the publisher).

The shape that shipped (details in the Foundations section above and in
[docs/adoption.md](adoption.md)):

1. Stage bodies live in `<stage>.yml` with explicit typed inputs and
   declared secrets (no `secrets: inherit` — the credential surface is part
   of the interface).
2. Consuming repos keep thin event-trigger wrappers
   (`uses: charlesguse/wing-commander/.github/workflows/plan.yml@v2`)
   plus their own `specify init` output — constitution, templates, scripts,
   and skills are theirs, never inherited from this repo.
3. Shared mechanics live in the `wing-commander-context`, `wing-commander-preflight`, and
   `wing-commander-metrics-summary` composites, reached via the self-checkout so a
   single version pin covers everything.
4. `release.yml` publishes exact `vX.Y.Z` tags and advances the floating
   major tag on non-breaking releases; this repo's wrappers call by local
   path, so dogfooded runs validate unreleased head before any tag moves.

## Known risks

| Risk | Mitigation |
|---|---|
| Slash/skill invocation in `prompt` regresses (action issue #523, fixed v1.0.10) | Pin `@v1`; prompts name the skill file path explicitly as fallback context |
| spec-kit moves fast (v0.12 changed feature resolution & dropped git from scripts) | Version pinned in `.specify/init-options.json`; re-verify scripts on upgrade |
| `pull_request: closed` + `paths:` false-triggers | Head-branch prefix guards in every stage's `if:` |
| A commit-range proxy for "converged" (no `converge:` commit landed) can't tell "no cycle will ever finish this" apart from "another cycle will" (spec 057's cycle 1: 11 of 65 tasks ticked, no converge commit, wrongly reported converged) | Fixed at the root, not mitigated after the fact: the signal reads tasks.md's own checkbox state at the pushed tip, gated by a checked-task progress test (`specs/059-converged-means-tasks-done`) |
| Prompt injection via issue/comment bodies | Never interpolated; framed as data; least-privilege tools; no web tools; maintainer label gate |
| Rate-limit exhaustion (subscription auth) | `--max-turns` everywhere; Sonnet default; Opus is explicit opt-in |

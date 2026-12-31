# Setup

One-time configuration to bring the Wing Commander pipeline to life in this repository
(or in any repository that adopts it). An adopting repository must first have
its own `specify init` output — `.specify/` (including
`memory/constitution.md`) and `.claude/skills/speckit-*` — because the pipeline
reads all project-specific artifacts from the repository it runs in, never from
Wing Commander (see the [README](../README.md#using-this-on-your-own-project)).

## 1. Create the wing-commander-bot GitHub App

The pipeline performs pushes, PRs, labels, and comments as a dedicated GitHub App
instead of the default `GITHUB_TOKEN`. This is load-bearing, not cosmetic: events
created with `GITHUB_TOKEN` **do not trigger other workflows**, so a pipeline that
used it would silently stop after its first stage. App-authored events chain
normally, and the actor name (`<slug>[bot]`) gives workflows a reliable filter to
avoid reacting to their own actions.

1. GitHub → Settings → Developer settings → **GitHub Apps** → *New GitHub App*
   - Name: `wing-commander-bot` (any unique name works; the slug becomes the actor name)
   - Homepage URL: this repository's URL
   - Webhook: **uncheck** *Active* (no webhook needed)
2. **Repository permissions**:
   - Contents: **Read and write**
   - Issues: **Read and write**
   - Pull requests: **Read and write**
   - Everything else: No access

   Grant **exactly** these three and nothing more. The list is a contract,
   not a starting point: the pipeline's token-permission gate (Gate 12 in
   `lint-workflows.yml`) checks every `gh`/API call site against *this
   documented surface*, so a call that needs more than the App is documented
   to have is flagged in CI before it ships. An over-granted installation
   (say, Actions: read) makes such a call *succeed at runtime* while every
   correctly-configured adopter 403s — the defect is masked exactly where it
   is tested most. A call made with a token whose mint narrows it with
   `permission-*` inputs is checked against those inputs instead. The pipeline never needs the App to read Actions run
   state; jobs that need it use their own `github.token` with an
   `actions: read` job permission. The same is true of the `lifecycle-
   review-gate` commit status `lifecycle-review-gate.yml` posts on a
   lifecycle pull request's head SHA (specs/062-lifecycle-review-gate):
   the App is not granted Commit statuses either, so that write uses
   `github.token` with the job's own `statuses: write` permission, never
   the App token. If your installation already carries extra grants, trim
   it to the three above (App settings → Install App → this repository →
   Configure).
3. Create the App, then on its settings page:
   - Note the **App ID**
   - Generate a **private key** (downloads a `.pem`)
4. **Install** the App on this repository (App settings → Install App).

## 2. Repository secrets

Settings → Secrets and variables → Actions → **Secrets**:

| Secret | Required | Value |
|---|---|---|
| `CLAUDE_CODE_OAUTH_TOKEN` | one of the two Claude credentials | Claude subscription token — run `claude setup-token` locally and paste the result |
| `ANTHROPIC_API_KEY` | one of the two Claude credentials | API key from the [Claude Console](https://console.anthropic.com/) (pay-per-token billing) |
| `WING_COMMANDER_APP_ID` | yes | The App ID from step 1 |
| `WING_COMMANDER_APP_PRIVATE_KEY` | yes | Full contents of the downloaded `.pem` |
| `PIPELINE_REPO_TOKEN` | only if the pipeline repository you pin is **private** (e.g. a private fork) | Read-only contents token for that private pipeline repository (e.g. a single-repo fine-grained PAT) — see [docs/adoption.md](adoption.md#private-pipeline-repository). Not needed when pinning the public `charlesguse/wing-commander`, and never needed in the pipeline repository itself. |
| `WING_COMMANDER_CONTAINER_REGISTRY_USERNAME` | only if `WING_COMMANDER_CONTAINER_IMAGE` (below) is set **and** its registry is private | Username for that registry — see [docs/adoption.md](adoption.md#runners-and-container-images). **Avoid a value that collides with other masked or ordinary run output, e.g. a GitHub login**: both registry secrets are masked in every job of every stage, and a job output containing masked text is dropped wholesale rather than truncated. A registry that authenticates on the token alone (GHCR, for instance) accepts any placeholder username — prefer one, e.g. `x-access-token`, over your own login. Set on wing-commander's own end-to-end test repository (`WING_COMMANDER_AUTO_RELEASE_E2E_REPO`, below), this also authenticates `auto-release.yml`'s container-mode leg — see specs/054-e2e-container-coverage |
| `WING_COMMANDER_CONTAINER_REGISTRY_PASSWORD` | only if `WING_COMMANDER_CONTAINER_IMAGE` is set **and** its registry is private | Password or token for that registry; may be a short-lived token minted by the wrapper before its `uses:` call — see [docs/adoption.md](adoption.md#runners-and-container-images). Set on the end-to-end test repository, this also authenticates `auto-release.yml`'s container-mode leg — see specs/054-e2e-container-coverage |
| `WC_AUTO_RELEASE_SWITCH_TOKEN` | only to pause or resume this repository's own `auto-release.yml` from `auto-release-switch.yml` (not needed by adopters) | Fine-grained token for **this repository only**, with **Variables: Read and write** and nothing else. Only `auto-release-switch.yml` reads it, to set or delete `WING_COMMANDER_AUTO_RELEASE_PAUSED` (§3). `GITHUB_TOKEN` cannot write variables, and the App must not be granted it: its token reaches agent steps, which must never be able to clear a kill switch |
| `WING_COMMANDER_REFERENCE_IMAGE_SYNC_TOKEN` | only to keep this repository's own `WING_COMMANDER_CONTAINER_IMAGE` pins current from `wing-commander-e2e-reference-image.yml` (not needed by adopters) | Fine-grained token with **Variables: Read and write** on exactly this repository and the test repository (`WING_COMMANDER_AUTO_RELEASE_E2E_REPO`) and nothing else. Only the `sync-pins` job's sync step reads it. That step lists every repository the token can see, counts one outside those two as reached when the token is classic or the repository is private, and a public one only when the token can read its Actions variables (a fine-grained token can read every public repository, which is not reach), and refuses to write unless the reached set is exactly those two, so a token that reaches more, or less, fails the sync with nothing written, naming this secret (never its value) |
| `WING_COMMANDER_AUTO_RELEASE_E2E_MAINTAINER_TOKEN` | only if you run this repository's own `auto-release.yml` (not needed by adopters) | A personal access token for a **dedicated GitHub user account** (never a bot). `verify-e2e`'s precheck accepts **either of two shapes**, detected from the token's own literal prefix — dual acceptance during a transition (specs/066-fine-grained-maintainer-token FR-003), not a permanent choice: <br>— **Classic** (`ghp_...`, `repo` scope): the account is an invited **Write** collaborator on the test repository — never Admin, and never granted on this repository or any other. "Scoped to the test repository alone" is enforced entirely by the account's own memberships plus the runtime containment check below, since a classic token itself carries whatever access its account has. <br>— **Fine-grained** (`github_pat_...`, repository-scoped): the account instead **owns** the test repository — a fine-grained token can only be scoped to a repository its own account owns, never one it merely collaborates on, which is why this shape requires transferring ownership rather than an invitation. Scope the token to the test repository alone, with Contents (read and write), Issues (read and write), Pull requests (read and write), Variables (read), and Actions (read) permissions, and **no Administration permission** — `verify-e2e` asserts that absence itself, distinguishably from every other failure (FR-016); the last two (specs/067-e2e-container-image-evidence) are what let the container-mode evidence checks read the test repository's `WING_COMMANDER_CONTAINER_IMAGE` variable and its own Actions run/job data — a classic token's broader `repo` scope already covers both, so only the fine-grained shape needs them named; the account's own Admin permission, conferred by owning the repository, is accepted, but the credential's is not: the account's Admin permission is for maintainer acts performed by hand outside the pipeline — creating, resetting, and deleting the fixture — and must not be used for anything the harness's own credential performs (FR-016). The token MUST carry an expiry no longer than your release cadence; `verify-e2e` reads it from GitHub's own response header and reports an approaching-expiry note within the configured warning window (`WING_COMMANDER_AUTO_RELEASE_E2E_MAINTAINER_TOKEN_EXPIRY_WARNING_DAYS`, §3 below), or ends the attempt `fail-infra` once it has actually expired. Rotation for either shape is a secret-only act: replace the value, no workflow or script change is needed. <br>Two ownership options were considered and not taken for the fine-grained shape: leaving the fixture where it is (keeps the classic shape as the only issuable one, since the account would still be a mere collaborator) and moving it under an organization that pre-approves fine-grained access (works, but adds an organization to administer). Transferring the fixture to the machine account itself was chosen instead. <br>Whichever shape is configured, "scoped to the `WING_COMMANDER_AUTO_RELEASE_E2E_REPO` test repository alone" is enforced by a runtime containment check `verify-e2e` performs (listing every repository the token can reach and requiring the set be exactly the test repository), never by the token's own claimed scope alone. Read only by `verify-e2e`, which uses it to drive the end-to-end run's clarification reply and its three PR merges unattended (specs/055-unattended-e2e-gates), and for every read its `poll` step makes of the test repository: the scoped App installation token expires 60 minutes after it is minted, and the poll can run longer (#979). The reads that moved onto it for that (the issue, comments, timeline and contents reads; its pull-request and Actions reads already ran under it) need only the Issues and Contents permissions listed above. Before the final PR merge the poll also lists the test repository's finalize runs (`gh run list`, an Actions read) and reads the final PR's head commit (a Contents read) under it (specs/143-finalize-merge-ordering): a fine-grained token needs the Actions (read) permission listed above for that, and a classic token's `repo` scope covers it. Unset, unable to authenticate, missing a needed permission, carrying Administration permission (fine-grained shape only), expired, or reaching any repository set other than exactly the test repository, the attempt ends a `fail-infra` verdict naming this secret (never the token itself) before any gate-driving spend |
| `WING_COMMANDER_AUTO_RELEASE_E2E_MAINTAINER_USERNAME` | only if you run this repository's own `auto-release.yml` (not needed by adopters) | The login of the dedicated account above. Read directly by `verify-e2e`'s `poll` step's own env, not through an earlier step's output (GitHub drops a step output whose value is masked), and cross-checked against `gh api user --jq .login` under the token above, so a token that authenticates as the wrong account is caught rather than silently attributing gate-driving acts to the wrong login. |

Both Claude credentials are first-class: every stage accepts either, exactly
one is sufficient, and if you configure both the API key is used (Claude
Code's own
[authentication precedence](https://code.claude.com/docs/en/authentication#authentication-precedence)).
With neither configured, stages fail fast in a preflight step naming both
secret names, before any agent cost. Details:
[docs/adoption.md#credentials](adoption.md#credentials).

> **Using AWS Bedrock instead?** Bedrock is enabled per stage via the
> `use-bedrock` / `aws-role-arn` / `aws-region` `workflow_call` inputs (set in
> your wrapper's `with:` block), not as repository secrets or variables —
> credentials are assumed via OIDC inside each stage job, so there are no
> long-lived AWS secrets to add here. See
> [docs/adoption.md#credentials](adoption.md#credentials) for the full setup.

> **Gating a stage behind a deployment environment?** Every stage accepts an
> `environment` `workflow_call` input (set in your wrapper's `with:` block),
> not a repository secret or variable. If this repository is **private** or
> internal, mind the plan tiers: environments, environment secrets, and
> deployment branch policies need GitHub **Pro, Team, or Enterprise**, while
> **required reviewers and wait timers need Enterprise**. Public repositories
> get all of it on every plan. Below the required tier nothing errors — the
> environment is created and the rule is silently not enforced, which looks
> identical to a working gate in the settings UI. See
> [docs/adoption.md#deployment-environments](adoption.md#deployment-environments)
> for the full setup and caveats.

## 3. Repository variables

Settings → Secrets and variables → Actions → **Variables** (used by later stages;
create them now so the stubs' documentation stays true):

| Variable | Default | Meaning |
|---|---|---|
| `WING_COMMANDER_PLAN_REVIEW` | `pr` | `pr` = open a plan PR and wait for a human merge; `auto` = commit the plan directly and dispatch the tasks stage |
| `WING_COMMANDER_TASKS_REVIEW` | `auto` | `auto` = commit tasks.md straight to the spec branch; `pr` = open a tasks PR |
| `WING_COMMANDER_IMPLEMENT_MODEL` | `claude-sonnet-5-5` | Model for implement/converge; set `claude-opus-5-5` for hard specs |
| `WING_COMMANDER_SPEC_MODEL` | `claude-opus-5-5` | Model for the spec/clarify tier (intake and clarify stages) |
| `WING_COMMANDER_PLAN_MODEL` | `claude-sonnet-5-5` | Model for the plan/tasks tier (plan, tasks, and rebase stages) |
| `WING_COMMANDER_SUMMARY_MODEL` | `claude-haiku-5-5` | Model for the triage/summary tier (finalize, cleanup, and implement's progress comments) |
| `WING_COMMANDER_DIAGNOSE_MODEL` | `claude-opus-5-5` | Model for the watchdog's diagnose step. Its own knob, not the summary tier's — diagnose adjudicates multi-signal evidence against a strict schema and needs the headroom |
| `WING_COMMANDER_IMPLEMENT_ESCALATION_MODEL` | `claude-opus-5-5` | Model for implement's one-tier-up retry after a failed attempt. A cycle already on this model is retried on it once if it built nothing. A lifecycle labelled `model:haiku` ignores it and escalates to `claude-sonnet-5-5` |
| `WING_COMMANDER_IMPLEMENT_HAIKU_MAX_TURNS` | `180` | Turn budget for implement on a `model:haiku` lifecycle (label opt-in; `model:opus` wins if both are present) |
| `WING_COMMANDER_DIAGNOSE_SHADOW_SINCE` | unset | ISO start date (`YYYY-MM-DD`) of the watchdog diagnose Haiku 5.5 shadow trial (spec 110). Unset means off, and no trial job runs. Set, `wing-commander-8-watchdog.yml` turns the shadow on until 102 days after this date or 300 compared runs on the metrics branch, whichever comes first; set a new date to restart. `wing-commander-trial-summary.yml` (dispatch) summarises the same window |
| `WING_COMMANDER_SPEC_DRAFT_PREFIX` | `spec-draft/` | Branch prefix for the draft spec branch (default `spec-draft/`) |
| `WING_COMMANDER_SPEC_LAYOUT` | `main` | Where a feature's spec lives until the feature merges (specs/137-spec-off-main): `main` (default) = the draft spec PR merges into the default branch; `series` = intake creates `spec/NNN-slug` and the draft PR merges into it, so `main` does not move until the final PR. Read only by the intake wrapper and recorded as `layout` in `spec-meta.json`; a lifecycle with no `layout` finishes as `main`. Leave it unset until the constitution amendment that describes both layouts has merged |
| `WING_COMMANDER_SPEC_PREFIX` | `spec/` | Branch prefix for the persistent spec branch (default `spec/`) |
| `WING_COMMANDER_SPEC_BRANCH_SYNC` | `rebase` | How `wing-commander-rebase.yml` keeps spec branches current with the default branch: `rebase` (default) or `merge` (a sync commit, no force-push). Consuming-instrument layer: your wrapper passes it to the stage's `sync-method` input; any other value fails the run before a branch is touched — see [docs/adoption.md](adoption.md#rebase) |
| `WING_COMMANDER_PLAN_PREFIX` | `plan/` | Branch prefix for the plan branch (default `plan/`) |
| `WING_COMMANDER_TASKS_PREFIX` | `tasks/` | Branch prefix for the tasks branch (default `tasks/`) |
| `WING_COMMANDER_IMPL_PREFIX` | `impl/` | Branch prefix for the implement branch (default `impl/`) |
| `WING_COMMANDER_MAX_ITERATIONS` | `5` | Cap on implement ⟲ converge loops per spec |
| `WING_COMMANDER_<STAGE>_FINDINGS_FILING_ENABLED` | `true` for implement and finalize; `false` for intake, clarify, plan and tasks | Whether that stage files the defects its agent meets outside its own task. One variable per stage: `WING_COMMANDER_INTAKE_FINDINGS_FILING_ENABLED`, `WING_COMMANDER_CLARIFY_FINDINGS_FILING_ENABLED`, `WING_COMMANDER_PLAN_FINDINGS_FILING_ENABLED`, `WING_COMMANDER_TASKS_FINDINGS_FILING_ENABLED`, `WING_COMMANDER_IMPLEMENT_FINDINGS_FILING_ENABLED`, `WING_COMMANDER_FINALIZE_FINDINGS_FILING_ENABLED`. Each is read by the one switch rule: on when the value is `true` in any case (`True` and `TRUE` are on), with nothing trimmed (`true ` with a space, `yes` and `1` are off); unset takes the stage's default, off for intake, clarify, plan and tasks and on for implement and finalize — see [docs/adoption.md](adoption.md#stage-found-defect-filing) |
| `WING_COMMANDER_FINDINGS_LABEL_PREFIX` | `found-by` | Label prefix on an issue a stage files, as `<prefix>:<stage>` (for example `found-by:implement`) |
| `WING_COMMANDER_FINDINGS_CAP` | `3` | Most findings one stage run may file. A value above 3 is clamped to 3 |
| `WING_COMMANDER_IMPLEMENT_NO_WRITE_PATHS` | `.claude/,.git/` | Comma-separated path prefixes the implement agent may not target with Edit/Write (specs/090-stage-write-boundary). An override should keep `.git/` |
| `WING_COMMANDER_WRITE_BOUNDARY_LABEL_PREFIX` | `route-out-of-boundary` | Label prefix on a task routed to a maintainer because it lies outside the stage's write boundary, as `<prefix>:<stage>`. Deliberately distinct from the findings prefix: the board loop does not treat this label as authorization to fix |
| `WING_COMMANDER_METRICS_BRANCH` | `metrics` | Branch the metrics record jobs append to |
| `WING_COMMANDER_METRICS_PATH` | `records.jsonl` | File on that branch holding one record per agent run |
| `WING_COMMANDER_METRICS_PAUSED` | unset (not paused) | `true` stops the metrics record jobs (`wing-commander-metrics-persist.yml` and the persist jobs of the implement and finalize wrappers). Stage runs themselves are unaffected |
| `WING_COMMANDER_WATCHDOG_PAUSED` | unset (not paused) | `true`, in any letter case and with nothing around it, = kill switch. Read in two places: the *wrapper* workflows (`wing-commander-8-watchdog.yml`, `wing-commander-8b-watchdog-self.yml`) gate on it so **no job starts at all** — nothing inspected, no agent invoked, nothing written; the published `watchdog.yml` stage also still suppresses every write, as a deprecated compatibility shim for adopters whose wrapper has no such gate. Gate your wrapper: the stage-side shim stops writes but not work, so the agents still run and bill. The shim is scheduled for removal in the watchdog rework's next major |
| `WING_COMMANDER_WATCHDOG_SELF_DISPATCH_CAP` | `3` | Max consecutive watchdog-inspects-watchdog runs before the chain stops writing (bounds a self-inspection loop); the run is still inspected and reported |
| `WING_COMMANDER_TURN_BUDGET_HISTORY_WINDOW` | `10` | Number of most-recent per-stage runs `collect-turn-budget` considers when computing the cross-run turn-budget-trend severity band |
| `WING_COMMANDER_TURN_BUDGET_CONSECUTIVE_TRIGGER` | `3` | Consecutive at-or-over-budget runs within that window required to trigger the `watch`/`critical` band |
| `WING_COMMANDER_TURN_BUDGET_CLIMB_FRACTION` | `0.6` | Max-consumed-ceiling-fraction within that window required to trigger the `elevated`/`critical` band |
| `WING_COMMANDER_AUTO_UPDATE_SPEC_KIT_PAUSED` | unset (not paused) | `true` = kill switch for the Spec Kit auto-updater. Read wrapper-side (`wing-commander-auto-update-spec-kit.yml`'s job-level `if:`) so no job starts at all — nothing detected, no agent invoked, nothing written |
| `WING_COMMANDER_AUTO_UPDATE_SPEC_KIT_STABILIZATION_CHECKS` | `1` | Consecutive daily checks a newly detected upstream version must be observed unchanged before an upgrade is prepared (a settle window, not a fixed calendar delay). Raise it to let a fast-moving patch stream settle longer |
| `WING_COMMANDER_AUTO_UPDATE_SPEC_KIT_MODEL` | `claude-sonnet-5-5` | Model for the auto-updater's `evaluate-path` judgment step (clean-bump / needs-migration / ambiguous-options) |
| `WING_COMMANDER_AUTO_UPDATE_SPEC_KIT_E2E_STAGE_MODEL` | `claude-sonnet-5-5` | Model for the e2e disposable smoke-test agent step (the `e2e-agent` job; minor/major candidates only) — a cheaper tier than a foundational spec, since its output is asserted only for existence/shape and never read by a human |
| `WING_COMMANDER_AUTO_UPDATE_SPEC_KIT_E2E_STAGE_MAX_TURNS` | `20` | Max turns for the e2e agent step (the `e2e-agent` job) |
| `WING_COMMANDER_AUTO_UPDATE_SPEC_KIT_E2E_SCRATCH_REPO` | unset | `OWNER/NAME` of a **pre-created**, disposable repository the `e2e-stage` scaffolds each candidate into, on a branch it force-resets per run. Stand one up with `.github/scripts/provision-e2e-target.sh --repo OWNER/NAME --profile spec-kit-scratch` (run locally, under your own `gh` authentication — never in Actions), then install the wing-commander App on it (Contents: read and write is all it needs) — the App installation is what the job needs, because `e2e-stage` mints a second installation token scoped to that repository alone; if it lives under a different owner than this repository, the App needs its own installation there. The pipeline never creates or deletes repositories — no App installation token gains any new permission by this script's existence, an App installation token cannot create one on a user account, and the `Administration: write` needed to delete one would also let every stage delete *this* repository; retiring a provisioned target is a manual maintainer action in the GitHub UI, and no entry point in this repository offers to delete or archive one. Unset, minor/major candidates fail verification and are not adopted; patch candidates are unaffected |
| `WING_COMMANDER_PR_CONVERSATION_MODEL` | `claude-sonnet-5-5` | Model for the PR conversation stage's classify and act steps; a PR's `model:opus` label escalates to `claude-opus-5-5` regardless |
| `WING_COMMANDER_PR_CONVERSATION_CONFIRM_CATEGORIES` | unset (act-then-report for every category) | Comma-separated `RequestClassification.category` values requiring propose-and-confirm before anything is published for them, or the literal `all`. Spaces around the commas and a trailing comma are tolerated; an unrecognised category name is silently ignored, so check spelling against `contracts/classification-schema.md` |
| `WING_COMMANDER_PR_CONVERSATION_CONFIRM_ENVIRONMENT` | `pr-conversation-confirm` | Deployment environment name the `act-publish` job (`act-stop` for a `stop`) binds to for a classification requiring confirmation |
| `WING_COMMANDER_RUNNER` | `ubuntu-latest` | Runner label every stage job runs on — a single label, or a JSON array (e.g. `["self-hosted","linux","x64"]`) applied as a conjunction — see [docs/adoption.md](adoption.md#runners-and-container-images) |
| `WING_COMMANDER_CONTAINER_IMAGE` | unset (no container) | Container image every stage job runs inside; empty means every job runs directly on the runner, unchanged from today — see [docs/adoption.md](adoption.md#runners-and-container-images). Set on wing-commander's own end-to-end test repository (`WING_COMMANDER_AUTO_RELEASE_E2E_REPO`, below), this variable is also what `auto-release.yml`'s container-mode leg reads — no separate configuration exists for that leg — see specs/054-e2e-container-coverage. When pointing this at wing-commander's own reference image (`ghcr.io/charlesguse/wing-commander-e2e-image`), the pin is the **digest**, never the moving `:latest` tag, and `wing-commander-e2e-reference-image.yml` keeps it current: after each image rebuild, once the dispatched agent start-up check has passed on the new digest, its `sync-pins` job writes `<image>@<digest>` to this variable on this repository and on the test repository (using `WING_COMMANDER_REFERENCE_IMAGE_SYNC_TOKEN`, §2), skipping any that already hold it (a repository that has never held it gets it created), and lists each repository's outcome in the job summary. No manual copying. A rebuild dispatched on any branch other than the default branch is checked but never pinned. When the sync fails the run fails and one `reference-image-sync:failed` issue records which repository holds what; fix the cause named there (usually the token's expiry or reach) and re-run the failed jobs of the run it names (a newer run's `sync-pins`, when the reason says so) |
| `WING_COMMANDER_PRIVATE_IMAGE_DOGFOOD_IMAGE` | unset (dogfood check is a no-op) | Private GHCR image reference for this repository's own private-registry-credentials dogfood check (`wing-commander-private-image-dogfood.yml`), e.g. `ghcr.io/<owner>/wing-commander-dogfood:latest`. On this repository that image is a private copy of the reference image, kept in sync by `wing-commander-e2e-reference-image.yml`: once a rebuild's start-up check has passed and this repository's `WING_COMMANDER_CONTAINER_IMAGE` pin holds the new digest, its `sync-pins` job copies that digest, server side (no rebuild, no pull), to the tag this variable names, so the nightly check runs on exactly the bytes that passed. The copy never creates the package: a package a first `GITHUB_TOKEN` push creates can come out public, so while the tag does not resolve yet the copy is refused and says so. **Create the package private first**, once, from your own account (push any image to the tag this variable names and leave the package private). The copy pushes with `GITHUB_TOKEN`, which can read and write the package only after **the package grants this repository write access** — a one-time setting on the package (package settings → **Manage Actions access** → add this repository with the **Write** role). Until both are done the copy fails, naming the missing step (a tag that does not resolve yet, or a denied read or push), and files one `dogfood-image-sync:failed` issue that a later successful copy closes. The copy refuses a value outside `ghcr.io/<owner>/`, a digest reference, a repository path that is not lower case, or the reference image itself; it never changes the package's visibility (a pushed tag keeps the existing private package private), and unset it is skipped with a notice. Unset, the scheduled run and a plain on-demand run skip the wrapper job entirely rather than failing; a dispatch naming a `container-image` (the reference-image rebuild passes its digest) still runs when the image is in this owner's GHCR namespace, and is refused otherwise — see [docs/adoption.md](adoption.md#runners-and-container-images). The wrapper also calls the published `agent-startup-check.yml` on the same image (granting only that call `actions: read`; the dogfood call grants nothing); a red `classify-startup` job says `setup-failed` when the agent action could not finish its setup in that image (it names the step and quotes the error), or `unclassified` / "could not reach subject" when the check never got that far (the image did not pull or start, or the runner lacked a tool); its summary also carries the image prerequisite result — see [docs/adoption.md](adoption.md#agent-startup-check) |
| `WING_COMMANDER_AUTO_RELEASE_PAUSED` | unset (not paused) | `true` = kill switch for the scheduled auto-release check. Read job-level in `auto-release.yml` itself (it has no wrapper) so no job starts at all — nothing detected, no end-to-end run against the test repository, nothing released, nothing reported. **Resume condition** (specs/055-unattended-e2e-gates FR-028/FR-029): this switch is cleared only in the same pull request that records an unattended run's `stage:done` evidence on tracker issue #385 — never as a runtime action the pipeline takes on itself, and never before that evidence exists. A validation dispatch clears it **temporarily** (specs/055 quickstart, step 4): set it again as soon as that run ends unless the run reached `stage:done`, or the daily schedule runs unattended in the meantime. A run that passes cuts a real release. **To set or clear it** without a variables-capable token, dispatch `auto-release-switch.yml` with `paused: true` or `paused: false` (it needs `WC_AUTO_RELEASE_SWITCH_TOKEN`, §2): it reads the variable back and reports what it now is. Anyone who can dispatch it may pause; only the repository owner may resume. **Met on 2026-10-02**: auto-release run 37020884707 reached `stage:done` unattended and cut v2.7.4 (evidence on #385), so the switch is cleared as of that date (FR-028). If a run fails, pause it again with the switch; that pause is lifted under the same rule, once a later unattended run reaches `stage:done` and its evidence is on that failure's own tracker issue. The "Board status" issue reports this switch on its daily last-release line |
| `WING_COMMANDER_BOARD_STATUS_PAUSED` | unset (not paused) | `true` stops `board-status.yml`, the daily job that rewrites the one open `disposition:tracking` issue titled "Board status": what waits on the owner, what the pipeline is working on, the maintenance backlog's size, other open issues, main's CI and the last release, and two switch lines: the last-release line says whether `WING_COMMANDER_AUTO_RELEASE_PAUSED` is set, and the board-loop switches line reports `WING_COMMANDER_BOARD_LOOP_PAUSED`, `WING_COMMANDER_BOARD_AUTO_MERGE`, `WING_COMMANDER_BOARD_CAN_PUSH_WORKFLOWS`, `WING_COMMANDER_LIFECYCLE_AUTO_MERGE` and `WING_COMMANDER_BOARD_BACKLOG_LINES` as the owner set them. It uses no agent and no App token: `GITHUB_TOKEN` edits the issue, so the edit starts no workflow. Read job-level, so nothing runs while paused. The issue is created on the first run, and its body is rewritten each run, so hand edits are lost. It also stops the proof list section's rewrite |
| `WING_COMMANDER_MERGE_EVIDENCE_PAUSED` | unset (not paused) | `true` makes `wing-commander-merge-evidence.yml`, the read-only hourly verdict and daily audit of merge evidence, stand down at its second step: no read, no ledger, no section. The "Board status" issue then shows the section as paused. Create it only to exercise the switch, and clear it afterwards |
| `WING_COMMANDER_MERGE_VERDICT_STATUS_PAUSED` | unset (not paused) | `true` stops `wing-commander-merge-evidence-status.yml` from posting or changing the `wing-commander/merge-evidence` status: both its jobs stand down at the watch-guard step. The mergers still decide from the verdict, and the daily feature-health build reports the pause. Takes effect on the next run, not one already in flight |
| `WING_COMMANDER_MERGE_EVIDENCE_STATUS_APP_CLIENT_ID` | unset | Client id of the App that posts the `wing-commander/merge-evidence` status (Commit statuses: Read and write, nothing else). Read only by the `post` job of `wing-commander-merge-evidence-status.yml`; store it in the `merge-evidence-status` environment, not at repository level. Unset, that job fails visibly and posts nothing; no other token stands in — see [section 6](#6-optional-enforce-the-merge-evidence-verdict-spec-147), step 1 |
| `WING_COMMANDER_MERGE_EVIDENCE_AUDIT_APP_CLIENT_ID` | unset | Client id of the optional audit App (Administration: Read-only). Read by the `audit` job of `wing-commander-merge-evidence.yml`; unset, the token step is skipped and the audit reads every ruleset as `not read`, never `active` — see [section 6](#6-optional-enforce-the-merge-evidence-verdict-spec-147), step 6 |
| `WING_COMMANDER_MERGE_EVIDENCE_STATUS_APP_SLUG` | unset | Slug of the posting App, so the daily merge-evidence audit counts only that App's `wing-commander/merge-evidence` status. Unset, every status of that name reads as a foreign one and the entry says `absent` — see [section 6](#6-optional-enforce-the-merge-evidence-verdict-spec-147), step 7 |
| `WING_COMMANDER_BOT_LOGIN` | unset (`wing-commander-bot[bot]`) | The pipeline App's login as it appears on its comments, `<slug>[bot]`. `wing-commander-merge-evidence.yml` uses it to tell the App's records from a maintainer's, and `board-status.yml` to tell the board loop's backlog lines from ones claimed outside it; unset, it falls back to `wing-commander-bot[bot]`, this repository's App. Set it only for an App with another slug |
| `WING_COMMANDER_FEATURE_DIAGNOSIS_PAUSED` | unset (not paused) | `true` makes `wing-commander-feature-diagnosis.yml`'s daily diagnosis stand down: no record, no Maintenance backlog line and no episode record write, and Board status's diagnosis block says it is paused. It does not stop the Board status staleness check in the same workflow (only `WING_COMMANDER_BOARD_STATUS_PAUSED` does). Create it only if you want the switch, and clear it afterwards |
| `WING_COMMANDER_FEATURE_HEALTH_PAUSED` | unset (not paused) | `true` makes `wing-commander-feature-health.yml`, the daily read-only build of each feature's health state, stand down at its second step: no build, no artifact. The "Board status" issue then shows the section as paused. Create it only if you want the switch, and clear it afterwards |
| `WING_COMMANDER_PROOF_LIST_PAUSED` | unset (not paused) | `true` makes `wing-commander-proof-list.yml`, the daily read-only build of the proof list (merges to the default branch with a run that could show them working and nothing on record), stand down at its second step: no build, no artifact. The "Board status" issue then shows the section as paused. Create it only to exercise the switch, and clear it afterwards |
| `WING_COMMANDER_MERGE_REDRIVE_PAUSED` | unset (not paused) | `true` stops `wing-commander-merge-redrive.yml`, the step that, on a push to the default branch merging a change only Actions runs, dispatches one run and posts one candidate record or set-apart notice on the PR: its `decide` job stands down at the pause check, so nothing is dispatched or posted. Takes effect on the next push, not one already in flight |
| `WING_COMMANDER_DECIDED_ALERTS_PAUSED` | unset (not paused) | `true` makes `dismiss-decided-alerts.yml`, the daily dismissal of code-scanning alerts of the rule classes listed in `.github/decided-alert-classes.json`, dismiss nothing: both jobs still run, run no precondition and dismiss no alert, and each job's summary says it is paused. Create it only to stop the dismissals, and clear it afterwards |
| `WING_COMMANDER_AUTO_RELEASE_E2E_REPO` | unset | `OWNER/NAME` of a **pre-created**, maintainer-onboarded test repository (same `docs/adoption.md` onboarding as any real adopter: its own wing-commander App installation, its own Claude credential, its own `spec-request` label) that `auto-release.yml` resets and scaffolds with the published stages at the unreleased commit under verification, on every attempt. The scaffolded wrappers call the stages through `e2e-verify-<run id>-<attempt>`, an annotated tag the run creates on that commit: the shape of an adopter's `@v2` pin, which a bare commit pin never exercised (#928). The tag stays until the next run replaces it, so the test repository's wrappers keep resolving between runs and at most one such tag exists at a time; never pin it. Stand one up with `.github/scripts/provision-e2e-target.sh --repo OWNER/NAME --profile auto-release` (run locally, under your own `gh` authentication — never in Actions): it creates the repository, writes the Claude credential secret, the `spec-request` label, the wrapper workflow set, and the pinned container image variable, then reports the App installation as the one remaining manual step until it is installed; convergence on that step is observed by dispatching the readiness check (`auto-update-spec-kit-scratch-preflight.yml`) against the target, not by re-invoking this local command a second time. Same never-created/never-deleted convention as `WING_COMMANDER_AUTO_UPDATE_SPEC_KIT_E2E_SCRATCH_REPO`, but this one must be a real onboarded repository, not an empty scratch one — its own installed wrapper workflows are what the run actually exercises; retiring a provisioned target is a manual maintainer action in the GitHub UI, and no entry point in this repository offers to delete or archive one. Unset, every scheduled attempt with new work to verify reports a `fail-infra` outcome and releases nothing. **Unattended human gates** (specs/055-unattended-e2e-gates): the end-to-end run also needs the `WING_COMMANDER_AUTO_RELEASE_E2E_MAINTAINER_TOKEN` secret (§2) and its one-time Write-collaborator invite below to drive the clarification reply and the three PR merges without a human in the loop. **Container-mode evidence** (specs/067-e2e-container-image-evidence): a container-mode turn's `pass` now requires two observations, both read with the fixture maintainer identity's own credential (`WING_COMMANDER_AUTO_RELEASE_E2E_MAINTAINER_TOKEN`/`_USERNAME`, §2 below — no additional App installation permission is needed; a fine-grained credential additionally needs Variables (read) and Actions (read), see that row): that the test repository's own `WING_COMMANDER_CONTAINER_IMAGE` variable is set and matches this repository's pin, and that the stage jobs the run drove actually executed inside a container. An unset or empty variable on this repository (named as such, not blamed on the test repository), an unset or empty variable on the test repository, or a value that differs from this repository's pin each end the attempt with a named `fail-infra` verdict before any kickoff issue is created; a stage job that ran on the default runner instead can only be seen once the chain has run, and ends the attempt with its own named `fail-infra` verdict there, before any `pass` is written — see `specs/067-e2e-container-image-evidence/contracts/container-evidence-outcomes.md` for the exact vocabulary and `data-model.md` for the evidence read this closes over the prior accepted gap (specs/054-e2e-container-coverage) |
| `WING_COMMANDER_AUTO_RELEASE_E2E_MAINTAINER_TOKEN_EXPIRY_WARNING_DAYS` | `14` | Only consulted for the **fine-grained** shape of `WING_COMMANDER_AUTO_RELEASE_E2E_MAINTAINER_TOKEN` (§2) — a classic token's expiry is not observable. Number of days before the token's own expiry (read from GitHub's `github-authentication-token-expiration` response header) within which `verify-e2e`'s precheck still proceeds but notes the approaching expiry in its report, rather than waiting for the token to actually expire and end the attempt `fail-infra` (specs/066-fine-grained-maintainer-token). A whole number of days of at most 9 digits; surrounding whitespace is ignored, and any other value ends the attempt `fail-infra` |
| `WING_COMMANDER_AUTO_RELEASE_E2E_CONTAINER_PAUSED` | unset (not paused) | `true` = kill switch scoped to `auto-release.yml`'s container-mode leg only, independent of `WING_COMMANDER_AUTO_RELEASE_PAUSED` above — pausing this does not pause auto-release as a whole. Read by the `mode` step in `verify-e2e`: when `true`, a run whose date-parity turn would otherwise be `container` runs the default-runner leg instead, and its report states container mode was not exercised because it was paused, not because the rotation happened to land on default-runner that day — see specs/054-e2e-container-coverage |
| `WING_COMMANDER_LIFECYCLE_REVIEW_GATE_PAUSED` | unset (not paused) | `true` = kill switch for `lifecycle-review-gate.yml` (specs/062-lifecycle-review-gate). Stops both the review round and the merge step: set before a run starts, no PR is selected, no round is spent, and nothing merges. Set while a run is already in flight, it is not guaranteed to be seen by that run — the per-step re-checks read `vars` as the runner received it when their job started, so they are defence in depth, not a mid-run kill — and the pause takes effect on the next run; the bound that always holds is the `kill-switch` job plus the job-level `if:` on every job below it (see the canonical comment on `readiness`'s `KILL_SWITCH_PAUSED` in the workflow). A stand-down a run does see is recorded on the lifecycle issue. The shared PR reviewer also refuses a final round while it is set (spec 151), never a fix PR's round |
| `WING_COMMANDER_LIFECYCLE_AUTO_MERGE` | unset (off) | Only `true`, in any letter case and with nothing around it, lets `lifecycle-review-gate.yml`'s `merge` job run at all, and only when the round's own preconditions (readiness plus round-clean, zero open findings, no unresolved human changes-requested review, no change to the decided-alert register, and Principle X naming that register condition) all hold — see `lifecycle_merge_preconditions.py`. Off (the shipped default), the gate still reviews and reports on every eligible pull request; a human merges (constitution X, 2.1.0). A pull request touching `.github/workflows/` is refused for lack of the Workflows permission and handed to a maintainer rather than retried or routed around. The "Board status" issue reports this switch on its daily board-loop switches line |
| `WING_COMMANDER_BOARD_CAN_PUSH_WORKFLOWS` | unset (off) | Only `true`, in any letter case and with nothing around it, lets the board loop (`board-loop.yml`) fix an issue whose change edits a file under `.github/workflows/`. Set it **only after** granting the App **Workflows: Read and write** — an extra permission beyond §1's three, which GitHub requires for any push that changes a workflow file. Off, such a fix is held: the issue gets `board:stalled` and a comment naming the workflow files, for a maintainer whose own token has the `workflow` scope. It is never routed into a spec. Granting the permission also lets an agent-written workflow change reach a pull request, though never `main` without the usual merge. The "Board status" issue reports this switch on its daily board-loop switches line |
| `WING_COMMANDER_BOARD_AUTO_MERGE` | unset (off) | `true` in any letter case, with nothing around it (the one switch rule), lets `board-loop.yml`'s `merge` job run, and it never runs while `WING_COMMANDER_BOARD_LOOP_PAUSED` is `true`. It squash-merges the loop's own fix PR only when every condition holds on a fresh snapshot of the exact head SHA (`board_merge.py`); the merge is pinned with `--match-head-commit`. Off (the shipped default), the loop still reports readiness and a human merges (constitution X, 2.6.0). It never merges a Spec Kit upgrade PR, on or off: only the owner does (owner decision, 2026-12-03). A merge GitHub refuses, such as a workflow-file change without the Workflows permission, is handed to a maintainer — see [the board-merge contract](../specs/115-board-loop-self-merge/contracts/board-merge.md). The "Board status" issue reports this switch on its daily board-loop switches line |
| `WING_COMMANDER_BOARD_LOOP_PAUSED` | unset (not paused) | `true` = kill switch for the board loop (`board-loop.yml`). Its `select` job records the pause and no later job runs: nothing is triaged, routed, fixed, reviewed, merged or proved. Takes effect on the next run, not one already in flight. The "Board status" issue reports this switch on its daily board-loop switches line |
| `WING_COMMANDER_BOARD_LOOP_MODEL` | `claude-sonnet-5-5` | Model for every agent step of the board loop (triage, route, fix, review, review fix-up). A `model:opus` label on the selected issue switches that item to `claude-opus-5-5` |
| `WING_COMMANDER_BOARD_BACKLOG_LINES` | unset (off) | Only `true`, in any letter case and with nothing around it, lets the board loop take a Maintenance backlog line: one unchecked top-level checklist line in the body of the open `disposition:tracking` issue titled "Maintenance backlog", taken only when no issue is eligible (specs/121-board-backlog-line-items, constitution X). Off (the shipped default), the loop never takes a line. The "Board status" issue reports this switch on its daily board-loop switches line |
| `WING_COMMANDER_SPEC_REVIEW_PAUSED` | unset (off) | Only `true`, in any letter case and with nothing around it, stops `spec-pr-review.yml` from running a round; it records the stand-down in the run summary and reviews nothing. Takes effect on the next run, not one already in flight |
| `WING_COMMANDER_SPEC_REVIEW_MODEL` | `claude-opus-5-5` | Model for `spec-pr-review.yml`'s reviewer of settled spec pull requests |
| `WING_COMMANDER_SPEC_REVIEW_EFFORT` | `high` | Effort level for the same reviewer |
| `WING_COMMANDER_SHARED_REVIEWER_PAUSED` | unset (not paused) | `true` stops `wing-commander-shared-pr-reviewer.yml` from running a round: a dispatch writes a run-summary line and no round record. This includes a lifecycle final PR's round, so `lifecycle-review-gate.yml` stands down without dispatching (no status, no marker) while it is set. The daily feature-health build reports it. Takes effect on the next dispatch, not one already running |
| `WING_COMMANDER_SHARED_REVIEW_FIND_MODEL` | `claude-sonnet-5-5` | Model for the shared PR reviewer's find step |
| `WING_COMMANDER_SHARED_REVIEW_CHECK_MODEL` | `claude-sonnet-5-5` | Model for the shared PR reviewer's check step, which confirms or refutes each finding |
| `WING_COMMANDER_SHARED_REVIEW_FIND_MAX_TURNS` | `40` | Max turns for the shared PR reviewer's find step |
| `WING_COMMANDER_SHARED_REVIEW_CHECK_MAX_TURNS` | `40` | Max turns for the shared PR reviewer's check step |
| `WING_COMMANDER_SHARED_REVIEW_ROUND_BUDGET` | `5` | Confirmed review rounds per fix pull request before the shared PR reviewer posts a hand-off record listing the open findings and no verdict. A lifecycle final PR's budget is a fixed 5 that this variable does not change |
| `WING_COMMANDER_ALERT_AGENT_PAUSED` | unset (not paused) | `true` stops `propose-alert-resolutions.yml`, the daily agent that proposes what to do about each remaining open code-scanning alert, at its watch-guard step: nothing is grouped, diagnosed or proposed, and the run summary says "paused". Takes effect on the next run, not one already in flight |
| `WING_COMMANDER_ALERT_AGENT_MODEL` | `claude-sonnet-5-5` | Model for `propose-alert-resolutions.yml`'s agent. `claude-opus-5-5` opts in to Opus; any other value means the default |

`spec-pr-review.yml` posts a commit status under the context `spec-pr-review` on the spec pull request's head (`success` only for "ready for the owner"). It is distinct from `lifecycle-review-gate`'s status and is **not** a required check; do not add it to branch protection.

The watchdog reads no consuming-repo config file. It is a pure reporter: it
files, comments on, or reopens one `pipeline-defect` issue per finding and
reports every finding to the lifecycle issue — it proposes no fix diffs and
opens no pull requests, so there is nothing left to allowlist. See
[docs/architecture.md](architecture.md#stage-9--watchdog-watchdogyml-wrapper-wing-commander-8-watchdogyml)
for what it does with each dedup outcome.

**`WC_APP_INSTALLATION_KNOWN_READY`** is not a repository variable — it is a
shell environment variable `provision-e2e-target.sh`/`checks.sh` read
directly. Its only legitimate setter is the generalized readiness-check
workflow (`auto-update-spec-kit-scratch-preflight.yml`), which sets it after
its own `create-github-app-token` step has already minted a token scoped to
the target — proof the App is installed there, since `GET
/repos/{owner}/{repo}/installation` cannot be called under any other
credential this tooling holds. A stray `WC_APP_INSTALLATION_KNOWN_READY=true`
left set in a maintainer's own shell produces a false-`ready`
`app_installation` row on that maintainer's next local
`provision-e2e-target.sh` run — never any other element, since no other
`check_<key>` function reads it. `provision-e2e-target.sh` prints a
disclosure note on stderr whenever this hint is what made `app_installation`
report ready, so a false-ready report traceable to this variable is visible
in the script's own output.

## 4. Labels

Create these labels (Issues → Labels):

| Label | Purpose |
|---|---|
| `spec-request` | **The approval gate.** A maintainer applying this to an issue admits it into the pipeline. |
| `spec-proposal` | Applied by the board loop (`board-loop.yml`) to spec-shaped work it files, and by the PR conversation stage (`pr-conversation.yml`) to a request on a PR that needs its own spec. It never starts intake; the owner promotes a proposal by adding `spec-request`, or closes it. Created by either workflow on first use. The board loop never selects an issue carrying `spec-proposal` or `spec-request` — adding `spec-request` to an issue hands it to the feature lifecycle, and any fix PR the loop had open for it is left for a human |
| `stage:spec` | Spec is being drafted / awaiting review |
| `stage:clarify` | Spec has open clarification questions |
| `stage:plan` | Plan PR in flight |
| `stage:tasks` | Tasks being generated |
| `stage:implement` | Implement ⟲ converge loop running |
| `stage:review` | Final PR awaiting human review |
| `stage:done` | Lifecycle complete |
| `model:opus` | Opt this spec's implementation into `claude-opus-5-5` |
| `model:haiku` | Opt this spec's implementation into `claude-haiku-5-5`, escalating to `claude-sonnet-5-5`; turn budget `WING_COMMANDER_IMPLEMENT_HAIKU_MAX_TURNS` (default 180). `model:opus` wins when both are present |
| `disposition:confirmed` | **Watchdog precision.** A maintainer applying this to a `pipeline-defect` issue records that the finding was genuine |
| `disposition:false-positive` | The counterpart: the watchdog's finding was not a real defect |
| `disposition:duplicate` | Applied by the board loop (`board-loop.yml`) when it files a spec proposal, to the originating issue it closes as a duplicate of that proposal — re-admitted only by a maintainer reopening it once the linked proposal has closed (FR-006), never by label removal alone |
| `board:stalled` | Applied by the board loop (`board-loop.yml`) on round-budget exhaustion, a review loop that stops converging (stall reason `not-converging`, spec 116), a post-push backstop breach, a fix it cannot push (a workflow file, while `WING_COMMANDER_BOARD_CAN_PUSH_WORKFLOWS` is off), or an already-fixed hand-over — excludes the issue from selection until a human removes the label, the sole condition that re-admits it, except a disposed (`disposition:duplicate`) issue, which is re-admitted only by a maintainer reopening it once its linked proposal has closed (FR-006) |
| `board:owned` | Applied by the board loop (`board-loop.yml`) to every pull request it opens, at creation time, marking it as the loop's own (FR-013) — read only by resume's ownership-label fallback (FR-007), never an eligibility input |

`spec:<NNN-slug>` and `stage:stalled` labels are created on the fly by the
pipeline — no need to pre-create those, and the same goes for the watchdog's
own `pipeline-defect` and `🐕 · <finding-class>` labels.

The two `disposition:*` labels are the exception among watchdog labels: the
watchdog **never** writes them, so nothing creates them lazily. They are
maintainer-applied dispositions on the issues it files, and they are what its
precision criterion counts — the fraction of the most recent 20 distinct
`pipeline-defect` issues carrying `disposition:confirmed` rather than
`disposition:false-positive` (SC-008 of `specs/015-pipeline-watchdog/`).
Skip them if you do not intend to measure that; nothing else reads them.

Quick script (requires `gh` authenticated with repo scope):

```bash
gh label create spec-request    --color 0E8A16 --description "Maintainer approval: run spec intake on this issue"
gh label create stage:spec      --color 1D76DB --description "Spec drafted / awaiting review"
gh label create stage:clarify   --color 1D76DB --description "Open clarification questions"
gh label create stage:plan      --color 1D76DB --description "Plan in flight"
gh label create stage:tasks     --color 1D76DB --description "Tasks being generated"
gh label create stage:implement --color 1D76DB --description "Implement/converge loop running"
gh label create stage:review    --color FBCA04 --description "Final PR awaiting review"
gh label create stage:done      --color 5319E7 --description "Lifecycle complete"
gh label create model:opus      --color D93F0B --description "Use claude-opus-5-5 for implementation"
gh label create disposition:confirmed      --color 0E8A16 --description "Watchdog finding confirmed genuine by a maintainer"
gh label create disposition:false-positive --color B60205 --description "Watchdog finding judged a false positive by a maintainer"
gh label create disposition:duplicate      --color B60205 --description "Board loop: this issue was closed as a duplicate of the spec-request routed for it"
gh label create board:stalled               --color B60205 --description "Board loop hand-over: a human decision is needed before this item resumes"
gh label create board:owned                 --color 0E8A16 --description "Board loop: this PR was opened by board-loop.yml"
```

## 5. Smoke test

1. Open an issue describing a small feature in plain language.
2. Apply the `spec-request` label.
3. Watch Actions → *Wing Commander · 1 intake*. Within a few minutes you should have:
   - a PR titled `Spec: … (#N)` targeting `main`,
   - `spec:NNN-slug` + `stage:spec` labels on the issue,
   - either a PR link comment or a `## 🔍 Clarification needed` comment.
4. If there were clarification questions, reply to the comment as a
   maintainer (`OWNER`, `MEMBER` or `COLLABORATOR`) — *Wing Commander · 2 clarify*
   folds your answers into the draft PR and confirms on the issue. A reply
   from anyone else is not acted on.
5. Review the spec PR; merge to accept (later stages take over from there) or
   close to reject.

## 6. Optional: enforce the merge-evidence verdict (spec 147)

Nothing here is required, and nothing in this repository applies it for you:
each step is a repository setting that is yours alone. Without it the
`wing-commander/merge-evidence` status is still posted and the mergers still
decide from the same verdict; the steps only make GitHub refuse a merge whose
head has no passing status.

1. **Create the posting App** (separate from the wing-commander-bot App).
   Permission: **Commit statuses: Read and write**, and nothing else. Install it
   on this repository only. Store its client id as the repository variable
   `WING_COMMANDER_MERGE_EVIDENCE_STATUS_APP_CLIENT_ID` and its private key as
   the secret `WING_COMMANDER_MERGE_EVIDENCE_STATUS_APP_PRIVATE_KEY`, both in
   the environment below, not at repository level.
2. **Create the environment `merge-evidence-status`** (Settings → Environments)
   and restrict its deployment branches to the default branch. Put the App's
   key in that environment's secrets. Only the `post` job of
   `wing-commander-merge-evidence-status.yml` names it.
3. **Apply the ruleset** when you choose to: Settings → Rules → Rulesets → New
   → *Import a ruleset*, with `.github/rulesets/main-merge-evidence.json`. Before
   saving, replace the placeholder `integration_id` (`0`) with the posting
   App's id, so only that App's status satisfies the rule. The ruleset targets
   `main` only, requires a pull request and the status, and has no bypass.
4. **Break-glass**: to merge a pull request the verdict will not pass, set the
   ruleset's enforcement to *Disabled*, merge, and set it back to *Active*. The
   daily merge-evidence audit lists the switch-off, any widened bypass list, and
   any edit that stops the ruleset requiring the status on `main`.
5. **Remove the ruleset** (Settings → Rules → Rulesets → Delete) to stop
   enforcing. The status keeps being posted; the mergers keep deciding from the
   verdict.
6. **Create the audit App** if you want the daily audit to report whether a
   ruleset was enforcing: **Administration: Read-only** and nothing else,
   installed on this repository only. Its key is held by the `audit` job alone;
   without it the audit's `ruleset` field reads `not read`, never `active`.
   Store its client id as the repository variable
   `WING_COMMANDER_MERGE_EVIDENCE_AUDIT_APP_CLIENT_ID` and its key as the
   repository secret `WING_COMMANDER_MERGE_EVIDENCE_AUDIT_APP_PRIVATE_KEY`.
7. **Name the posting identity for the audit**: set the repository variable
   `WING_COMMANDER_MERGE_EVIDENCE_STATUS_APP_SLUG` to the posting App's slug,
   so the audit counts only that App's status; unset, every status of the name
   reads as a foreign one and the entry says `absent`.

The kill switch for the posting workflow is the repository variable
`WING_COMMANDER_MERGE_VERDICT_STATUS_PAUSED`.

## Notes

- The pipeline pins **spec-kit** at the `speckit_version` in `.specify/init-options.json`
  (mirrored as `SPECKIT_SUPPORTED_VERSION` in the preflight action). The
  auto-update-spec-kit stage proposes upgrades as PRs; to do one by hand, re-run
  `specify init --here --force --integration claude --script sh` with the newer
  version, move both pins, and re-verify `.specify/scripts` behavior before merging.
- Model usage draws on your Claude subscription limits. Model tiers are set
  by the `WING_COMMANDER_*_MODEL` variables above (spec/clarify default to
  `claude-opus-5-5`, plan/tasks and implement to `claude-sonnet-5-5`, summaries
  to `claude-haiku-5-5`), all with bounded `--max-turns`; the implement
  tier's `model:opus` opt-in is where the cost swing is largest.
- `auto-release.yml`'s own end-to-end run (this repository's, not an
  adopter's) now drives all four human gates unattended
  (specs/055-unattended-e2e-gates), so a complete attempt runs the full
  intake→cleanup lifecycle without stopping to wait on a person. Expect its
  per-attempt cost to run materially higher than the roughly one dollar the
  earlier intake-only attempts recorded — on the order of the sum of every
  stage's own per-invocation model cost (spec, plan, tasks, implement,
  finalize) — with the exact figure to be recorded here from the first
  unattended run that reaches a verdict, rather than estimated in advance.

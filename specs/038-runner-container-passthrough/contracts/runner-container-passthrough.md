# Contract: Runner and Container Passthrough

Governs every one of Wing Commander's eleven published `workflow_call`-only
stage workflows (FR-001 through FR-018). Companion to
`specs/010-reusable-pipeline/contracts/stage-interfaces.md`'s "Common
inputs" table, which implementation amends with the rows below (that edit is
scoped to the implementation stage, not this plan's own artifacts — see
`plan.md` Project Structure), and to
`specs/031-stage-environment-binding/contracts/environment-binding.md`,
whose `environment:` mapping-form precedent this contract's `container:`
mechanism follows structurally.

## New stage inputs and secrets (all eleven published stages: intake,
clarify, plan, tasks, implement, finalize, cleanup, watchdog,
pr-conversation, rebase, auto-update-spec-kit — research D1)

| Name | Kind | Type | Default | Required |
|---|---|---|---|---|
| `runner` | input | string | `ubuntu-latest` | never (optional, off by default — FR-001) |
| `container-image` | input | string | `""` | never (optional; off by default — FR-004) |
| `container-registry-username` | secret | — | — | never (`required: false`; meaningful only when `container-image` is non-empty — FR-009) |
| `container-registry-password` | secret | — | — | never (`required: false`; same conditionality) |

No changes to any existing input, secret, `permissions:` block, or output of
any stage — this is a strictly additive interface change (FR-013).

## Binding mechanism (research D2, D3)

Every job in every one of the eleven stage files that has no local `uses:`
(all 33 jobs today) gains:

```yaml
jobs:
  <job-id>:
    runs-on: ${{ startsWith(inputs.runner, '[') && fromJSON(inputs.runner) || inputs.runner }}
    container:
      image: ${{ inputs.container-image }}
      credentials:
        username: ${{ secrets.container-registry-username }}
        password: ${{ secrets.container-registry-password }}
```

added unconditionally — no `if:` on either key, no per-job selection, no
distinction between agent-bearing and agent-free jobs (FR-007, User Story 4
acceptance scenario 1 analog: "which jobs move is not a hidden internal
rule"). Byte-for-byte identical across all 33 jobs — Gate 22 (below) checks
this directly.

**A job whose body is a local `uses: ./.github/workflows/<other>.yml` call
is exempt** — `runs-on:`/`container:` are illegal on such a job (they belong
to the *called* workflow's own jobs), the identical carve-out Gate 7 already
applies for `environment:`. No job in any of the eleven stages is shaped
this way today (research D1's inventory), so this exemption is currently
theoretical but must be preserved for any future stage that adds one.

### Runner selection: single label vs. multi-label conjunction (FR-002, FR-003)

- A `runner` value that does **not** start with `[` is read as one label:
  `runs-on: my-runner-label`.
- A `runner` value that starts with `[` is parsed as JSON
  (`fromJSON(inputs.runner)`) and applied as a **list of labels** — GitHub's
  own conjunction semantics for a `runs-on:` list (a runner must carry
  *every* named label): `runs-on: [self-hosted, linux, x64]`.
- This is the entire convention. There is no third form, no partial-array
  syntax, and no pipeline-side validation that the JSON actually parses —
  a malformed JSON-looking string (starts with `[` but is not valid JSON)
  fails at GitHub's own expression-evaluation time with GitHub's own error,
  not a pipeline-authored one (FR-008: pass-through, unvalidated).

**Not yet empirically verified** (research D2): the `startsWith(...) &&
fromJSON(...) || ...` idiom's behavior on `runs-on:` specifically has not
been run against a live GitHub Actions job in this planning pass. FR-018
requires this contract to be traceable back to recorded evidence once that
verification happens — implementation must record the result (success or a
needed mechanism change) here or in a linked follow-up, the same way
specs/031's contract records its own probe evidence inline.

**Still unverified after implementation (2026-08-18)**: the implement stage
that wired this feature has no `gh workflow run`/`gh run view`/`gh api`
access under its fixed tool allowlist, so it could not dispatch T001's
throwaway probe workflow or observe the result. See research.md D2's T001
outcome note. A human (or a future run with broader tool access) must still
perform this probe against a scratch adopter repository before this claim
is treated as proven.

### Container image: empty means no container (FR-004, FR-005)

**Not yet empirically verified** (research D3, restated here as the
contract's own central open question): whether an empty `image:` value in
the mapping form above is a true no-op — no pull, no container, no
container-related step or failure — is the entire premise User Story 2's
"zero-change guarantee" rests on, and it is asserted here only as the
requester's own stated expectation (spec's "Anything else?" answer), not as
verified fact. **This is the single highest-risk unverified claim in this
contract.** Implementation must probe it (mirroring
[charlesguse/wc-env-probe](https://github.com/charlesguse/wc-env-probe),
specs/031's own evidence source) before this feature is considered done, and
record the outcome — including the contingency spec.md's Edge Cases section
already names if the probe disproves the hoped-for behavior: "the pipeline
needs another way to express 'no container' — and whatever that is must
still leave unset adopters byte-for-byte unchanged."

**Still unverified after implementation (2026-08-18)**: the same tooling
gap noted above (no `gh workflow run`/`gh run view`/`gh api` access) applies
here too — see research.md D3's T001 outcome note. The design proceeds on
the requester's stated expectation only; this remains an unproven claim
pending a human (or a future run with broader tool access) running the
probe.

## Timing invariant — why credentials and the prerequisite check cannot live inside the real job (research D4, D5)

A job's `container:` (image *and* credentials) resolves before any step in
that job runs — the same structural timing class as specs/031's
`environment:` protection rules. Two consequences follow directly, both
load-bearing for this contract's shape:

1. **A credential minted by a step inside the stage is always too late.**
   Token-based and cloud-registry (ECR/GCR/ACR) credentials MUST be minted
   by the **calling wrapper**, in a step before its `uses:` call, and passed
   in as `secrets.container-registry-password` (FR-009a). The stage never
   mints, refreshes, or manages a credential's lifecycle.
2. **No step inside the real job can improve a failed pull's error message
   or check the image's tool contents before the job's own steps begin** —
   by the time any step of that job runs, the pull has already succeeded (in
   which case the image's contents ARE inspectable) or already failed (in
   which case nothing runs at all). This is why the prerequisite check and
   the credential-failure message (below) live in a *separate* job.

## Private-registry credentials — FR-009, as corrected (#227)

The `credentials:` mapping specs/038 put on every job's `container:` block
is not in the shipped stages, and cannot be. Measured against real runners
(PR #226, 2026-08-21):

| Shape | Result |
|---|---|
| `image: ''`, no `credentials:` | runs, no container — FR-005 holds |
| `image: ''`, `credentials:` with empty values | template error, job never starts |
| `image: ''`, `credentials:` with placeholder values | runs, no container |
| `image: <public>`, `credentials:` with bogus values | `Docker login ... failed` |
| `credentials: ${{ fromJSON('null') }}` | template error — null is rejected like `''` |
| `credentials: ${{ fromJSON('{...}') }}` | runs — the mapping may come from an expression, if it is an object |

Once written, the key can never be absent; empty stops the job before its
first step; non-empty is always acted on. No single block serves both a
public image and a private one, and the default (no image named) needs the
key gone. So the stages carry `image:` alone.

The two secrets remain declared and are still used by
`verify-image-prerequisites`'s own `docker login` — which works, and which
now warns that its reach ends there. A private image must come from a runner
already authenticated to the registry. #227 tracks a real mechanism.

## The `verify-image-prerequisites` job (research D5) — FR-010, FR-011

Every stage file gains one new job:

```yaml
verify-image-prerequisites:
  # No job-level `if:` — see "Why this job must never skip" below.
  runs-on: ${{ startsWith(inputs.runner, '[') && fromJSON(inputs.runner) || inputs.runner }}
  # Deliberately no container: — this job must run directly on the runner
  # so it can invoke Docker itself, before the real per-job container is
  # created by any other job in this file.
  steps:
  - if: inputs.container-image != ''
    # 1. Attempt registry login (only if both credential secrets are
    #    non-empty) and pull inputs.container-image.
    # 2. On failure: fail the job with a message distinguishing "no
    #    credentials were supplied" (both secrets empty) from "the
    #    registry rejected the supplied credentials or image reference"
    #    (forward the raw error either way) — FR-010.
    # 3. On pull success: check the pulled image for every tool in the
    #    canonical required-tool list (data-model.md), failing with every
    #    missing tool named at once — FR-011.
```

### Why this job must never skip (#224)

The condition sits on the **step**, not the job. It shipped on the job, and
that took the entire pipeline down for a day: GitHub applies its implicit
`success()` over a job's whole needs-**closure**, so a *skipped*
`verify-image-prerequisites` suppressed every job of every stage that
carries no status-check function of its own — silently, and reported as
`skipped` rather than as a failure. `container-image` is unset by default,
so that was every ordinary run of all eleven stages.

What FR-006 protects is the *behavior* of the default path: same runner, no
container, no new failure mode. The job now runs, finds no image named,
skips its one step and succeeds in a few idle seconds. That is the honest
price of the guarantee. Zero added Docker invocation and zero added failure
mode still hold; "no added job" does not, and could not — a check that can
skip cannot be depended on by anything.

Every other job in the stage file with no other in-stage predecessor (an
"entry" job) gains the dependency and **nothing else**:

```yaml
needs: [..., verify-image-prerequisites]
# no `if:` clause about the check — see below
```

Ordinary `needs:` skip-propagation is the whole gate: a failed image check
skips the entry job and, transitively, everything behind it. An entry job
must NOT restate that as `result == 'success' || result == 'skipped'`.
Without a status-check function of its own such a clause is never read —
GitHub has already applied the implicit `success()` — so it gates nothing
while reading exactly like a working guard. That was #224.

A job that survives a skipped ancestor via `if: always()` or equivalent
(the same class Gate 15 catalogues — `auto-update-spec-kit.yml`'s
`evaluate-path` is this repository's own existing example) is the one
exception, because its status function defeats that propagation. It carries
the dependency *and* an explicit result guard:

```yaml
needs: [..., verify-image-prerequisites]
if: |
  always() &&
  needs.verify-image-prerequisites.result == 'success' &&
  <the job's own existing condition>
```

There is no `'skipped'` arm anywhere: the check no longer skips, and an arm
for a result that cannot occur is indistinguishable, on the page, from one
that is never evaluated.

**Cost note**: when an image IS named, this job pulls it once; the real
containerized job(s) that follow pull the same image again (GitHub does not
share a pull across jobs, even on the same runner, in the general case).
This is an accepted, documented cost of being able to satisfy FR-010/FR-011
at all — not something this contract attempts to optimize away.

## Image prerequisite contract — canonical tool list (FR-011, FR-011a)

The list `verify-image-prerequisites` checks against a named image:

| Tool | Basis |
|---|---|
| `git` | Direct invocation in all eleven stage files beyond `actions/checkout`. |
| `gh` | Direct invocation (issue/pr/api/run/repo/workflow/release subcommands) in all eleven stage files and the `wing-commander-callout`/`wing-commander-lifecycle-gate` composites. |
| `jq` | Used in `wing-commander-context`, `wing-commander-lifecycle-gate`, `wing-commander-metrics-summary`, `wing-commander-preflight`, ten of eleven stage files, and `lint-workflows.yml` itself. |
| `curl` | Direct invocation in the majority of stage files. |
| `python3` | A real, direct dependency of a published stage today — `watchdog.yml`'s `act` job invokes it directly, not just tooling/CI scripts. |
| `bash` | Every `run:` step across every stage and composite assumes it. |
| `node` (Node.js runtime) | *Inferred*, not directly observed in this repository's own source — `anthropics/claude-code-action@v1` (used by every agent-bearing job across all eleven stages) is a JavaScript action, which implies a Node.js runtime requirement this repository's own grep cannot confirm or deny (research D6). Implementation must decide how to treat this entry and record the decision. |
| `timeout` | Direct invocation, required since **v2.5.1** (`1d1452c`): `wing-commander-lifecycle-gate` wraps its `gh issue view` read in `timeout "$read_timeout" ...` so a hung read becomes a retryable 124 rather than a stalled stage (specs/039-lifecycle-gate-retry). That composite runs inside the adopter's container at the entry of six stages. Previously assumed present under Gate 186's `ALWAYS_AVAILABLE` coreutils set, which is how a hard dependency reached eleven stages undeclared. |
| `unzip` | *Indirect*, through `anthropics/claude-code-action@v1`: its first step, "Install Bun" (`oven-sh/setup-bun`), downloads `bun-linux-x64.zip` and extracts it with `unzip`, so an image without it fails every agent-bearing job before Claude Code starts. Observed on wing-commander's own e2e reference image (intake run 37866026318: "Unable to locate executable file: unzip.") after this check had passed it. Previously assumed present under Gate 186's `ALWAYS_AVAILABLE` set, as `timeout` was. |

**Agent action policy and git floor (specs/112-agent-startup-image-check).**
The agent action stays on the floating `@v1` tag; its dependency changes are
caught by the agent start-up check on the next daily dogfood run, not by
pinning. The probe additionally requires **git >= 2.38**
(`.github/scripts/image-git-floor.sh`, verbatim in every stage's probe,
enforced by Gate 148), failing with `git <found> is older than the 2.38
minimum`. Ahead of the floor it requires the **glibc dynamic loader** the
agent action's Bun needs (`.github/scripts/image-glibc-loader.sh`, verbatim
in every stage's probe, enforced by Gate 148): `oven-sh/setup-bun`
downloads `bun-linux-<x64|aarch64>.zip`, a glibc build, whatever the
image's libc. On x86_64 `/lib64/ld-linux-x86-64.so.2` (which Alpine's
`gcompat` also installs), on aarch64 `/lib/ld-linux-aarch64.so.1`: Bun's
own ELF interpreter paths, so a loader at any other path does not count; `uname -m` reporting anything else, or no
`uname`, passes. A miss fails with `<image> has no glibc dynamic loader
(<path> for <arch>) -- the agent action's Bun cannot run in it` and still
lists any missing tools. The start-up check is its own opt-in published workflow,
`agent-startup-check.yml` (spec 112's contract); no existing stage, and not
`private-image-dogfood.yml`, gains an input, secret or permission.

Kept in agreement with reality by Gate 186 (below), not by convention alone
(FR-011a): Gate 186 parses this table and fails on any set difference against
`.github/scripts/required-tools.txt`, in both directions. Before that, "kept
in agreement" was a claim this document made about itself — the table sat at
seven tools while the canonical list grew an eighth, and nothing compared
them.

## Pass-through, no validation on adopter-chosen values (FR-008)

The pipeline performs no existence check, allowlist, or format validation on
`runner` or `container-image`, and requires no new GitHub App permission to
support either. The **only** validation this feature performs anywhere is
the prerequisite check's inspection of the pulled image's *contents* — never
the adopter's reference string, label name, or credential values themselves.

## Per-stage-call granularity (FR-007)

Binding applies uniformly to every job in a stage file — there is no
per-job internal selector, mirroring specs/031's identical granularity
decision (its research D7) for the same structural reason: `tasks.yml`,
called twice by `wing-commander-4-tasks.yml` (`mode: generate` and `mode:
approved`), already gives an adopter who wants to run only the agent-running
call on self-hosted infrastructure the two call sites needed — they set
`runner`/`container-image` on the `generate` call and leave the `approved`
call at its defaults. No stage-side "which job(s) move" selector is needed
or wanted (FR-007: "no hidden per-job rule about which jobs move").

## PR-time enforcement — Gate 22 and Gate 186 (research D7) — FR-014, FR-015

**Gate 22** (`lint-workflows.yml`, next free gate number after today's
highest, 21): for every workflow declaring `on.workflow_call` — derived,
never listed, so a twelfth stage file cannot be born exempt — asserts both
`runner` and `container-image` are declared with the contract types and
defaults, and that every job with no local `uses:` carries the exact
`runs-on:` expression and `container:` mapping from this contract,
forwarding every named input/secret verbatim. Mirrors Gate 7's shape
(specs/031) extended from one binding to three.

`verify-image-prerequisites` is carved out of the `container:` half of that
check — it must invoke Docker on the runner, not inside a container — but
not out of the `runs-on:` half, and it must declare `permissions: {}` on the
job itself. Nine stage files carry `permissions: {}` at file level and would
grant it zero by construction; `watchdog.yml` and `auto-update-spec-kit.yml`
carry the wide grants their other jobs need, and this job inherited all of
them until review of PR #222. Declaring the grant on the job makes it a
property of the job rather than of whichever file it sits in, so a later
change to a file's top-level `permissions:` cannot widen it by accident.

Amended 2026-10-05: every `container:` mapping also carries
`env: {GIT_CONFIG_COUNT: "1", GIT_CONFIG_KEY_0: safe.directory,
GIT_CONFIG_VALUE_0: "*"}`, and Gate 22 requires it. The workspace is
bind-mounted from the host and owned by the runner's uid, while steps in
the image run as the image's user, so without it git refuses every
repository in the job as "dubious ownership" (`git config` reports "not in
a git directory", exit 128). The pipeline supplies this rather than the
adopter's image. git honors command-scope `safe.directory` only from 2.38
(earlier releases, including distro builds that backported the 2.35.2
ownership check, read it from system or global config alone), so an image
with an older git still fails, and the image prerequisite check, which
tests presence only, does not catch it. `git_read.py` drops every
`GIT_CONFIG*` variable and passes `safe.directory` back as `-c`. The values are non-empty literals, the same class as the
"placeholder values" row of the table above, so `image: ''` is expected to
still run with no container; the e2e default-runner leg is what proves it.

**Gate 186**: every stage file declares `verify-image-prerequisites` with
no job-level `if:` and its condition on the step, every entry job depends on
it (and does not restate its result), every status-guarded job depends on it
AND guards on `result == 'success'`, and the canonical
required-tool list (Image prerequisite contract, above) is not missing any
tool a `run:` block anywhere in the repository actually invokes (FR-011a's
drift check).

FR-011a runs in both directions. Besides the invoked-but-not-canonical scan,
Gate 186 extracts each stage's embedded `REQUIRED_TOOLS` assignment and
asserts it IS the canonical list, which is what `required-tools.txt`'s own
header has always promised. The drift scan cannot see that disagreement: the
embedded list is a shell assignment, skipped as a `VAR=value` prefix and
never tokenized as an invocation, and the check loop iterates the variable
rather than the tool names — so until review of PR #222 the twelve copies
agreed by hand-coordination alone, with no CI signal if one edit missed a
file.

**Registered exceptions** (FR-015): one each for Gate 22 and Gate 186, both
in spec 112's `agent-startup-check.yml`. Gate 22: `classify-startup` runs
on the runner with no `container:`, because it only reads another job's log
and must still report when the image under test cannot start a shell or be
pulled. Gate 186: `startup-agent` and `classify-startup` run past a failed
`verify-image-prerequisites` (still needing it, under `!cancelled()`),
because spec 112's edge case requires the start-up verdict to be reported
beside the tool-list result, not hidden by it. A job that must deviate — mirroring Gate 7's existing `pr-conversation.act`
exception (`docs/adoption.md`, "Deployment environments") — carries a
registered reason in the gate's own exception table, checked by the same
mechanism, never an undeclared deviation and never a code comment alone
(constitution VII).

This feature does add **one exception to Gate 7** (specs/031), registered in
that gate rather than in these: `verify-image-prerequisites` carries no
`environment:` block in any of the eleven stage files. Binding it would gate
nothing worth gating — its whole body is the `docker login`/`docker pull` of
the adopter-named image, performed before any other job of the stage starts,
so an approver's decision would land *after* the credential had been used —
while charging every bound adopter one more approval prompt per stage call,
on a job that needs no token scopes and writes nothing. Gate 7 asserts the
deviation in the deviating direction (the job must have **no**
`environment:` block, so re-adding the binding fails the gate rather than
passing quietly), `verify-gate-7.py` covers both directions plus the
job-name scoping with fixtures, and `docs/adoption.md`'s "Deployment
environments" section lists it as the second documented exception beside
`pr-conversation.act`.

Found by review of PR #222, not at plan time: Gate 7 requires an
`environment:` block on every non-`uses` job of every published stage, and
T018-T028 added an eleventh job to every stage file without either binding
it or registering it — so `lint-workflows.yml` failed with eleven errors on
this feature's own PR. `verify-gate-7.py` stayed green throughout, because
it only ever ran synthetic fixtures; it now carries the same
`check_real_fleet()` helper `verify-gate-22.py` and `verify-gate-23.py` were
written with, which runs the extracted gate against this repository's real
eleven stages.

**Confirmed at implementation (2026-08-18, T017)**: the pinned actionlint
run over all eleven wired stage files produced zero new diagnostics
attributable to `container:`/`image:`/`credentials:` or the `runs-on:`
ternary — every finding actionlint reports on these files (the pre-existing
`environment.deployment`/`github.job_workflow_sha`/shellcheck-style hints)
was already present before this feature's edits, just at shifted line
numbers. `container:`/`image:`/`credentials:` are standard published
Actions syntax, as plan.md's Testing section predicted.

Both gates need a synthetic-fixture self-test
(`.github/scripts/verify-gate-22.py`, `verify-gate-23.py`), run against
synthetic stage fixtures each carrying one known defect, mirroring Gate
7/12/15/16/18's self-test discipline — writing those scripts is
implementation-stage work; this contract fixes their scope so `tasks.md` can
enumerate concretely.

## Paths inside a container job

When `container-image` is set, the expressions `${{ runner.temp }}`,
`${{ runner.workspace }}`, `${{ runner.tool_cache }}`, `${{ github.workspace }}`
and `${{ github.action_path }}` evaluate to the host path
(`/home/runner/work/...`), which the container mounts elsewhere (`/__w/...`).
The runner rewrites such a path only where it leads a whole, one-line
environment value: a step's `env:` value, or a `with:` input that a
JavaScript action receives as `INPUT_*`. It never rewrites a `run:` body or a
path in the middle of a value, such as an agent prompt. So every stage job
follows one rule, identical in container and host jobs:

- a `run:` body reads `$RUNNER_TEMP` / `$GITHUB_WORKSPACE`;
- free text reads `wing-commander-context`'s `runner-temp` / `workspace`
  outputs, which that composite computes inside the job;
- an `env:` or `with:` value may carry the expression only as its whole
  value's leading part, on one line.

Gate 43's `case_container_jobs_use_in_job_paths`
(`verify-metrics-summary-record-emission.py`) enforces this on every
caller-supplied-container job and every composite action. The canonical
explanation is the "Container-side paths" comment in
`.github/actions/wing-commander-context/action.yml`. Nothing changes for an
adopter: this is how the stages are written, not an input.

## Non-goals (unchanged from the spec's Assumptions/Edge Cases, restated for
this contract's boundary)

- **Runner groups.** Out of scope — a different targeting shape than a
  label list; documented, not silently unsupported.
- **Non-Linux runners.** Accepted by the input, will fail in the steps
  (every stage's steps are Linux shell scripts) — a documented non-goal,
  not a validated one.
- **Per-job targeting within one stage call.** Deferred; the design leaves
  it addable later as an additive, non-breaking change (FR-007) — the
  `tasks.yml` two-call precedent already covers the motivating case.
- **The remaining container settings** — volumes, ports, environment
  variables, extra options, service containers — and validating that a
  named runner label or image actually exists. Out of scope; pass-through
  matches Actions' behavior everywhere else in this pipeline.
- **Reporting a prerequisite-check or credential failure to the lifecycle
  issue thread beyond the job's own log/summary.** No new lifecycle-issue
  reporting path is added by this feature.

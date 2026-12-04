# Contract: `auto-update-spec-kit.yml` + `wing-commander-auto-update-spec-kit.yml`

This project has no library/API surface; its "interfaces" are the GitHub
Actions trigger contract and the deterministic checks/writes that must
run in order. This document is the contract the implementation (tasks
phase, next stage) must satisfy.

## Trigger contract (wrapper only — the reusable stage never reads `github.event.*`/`vars.*`)

```yaml
on:
  schedule:
    - cron: "13 7 * * *"
  workflow_dispatch: {}
  pull_request:
    types: [closed]
  issue_comment:
    types: [created]

jobs:
  auto-update-spec-kit:
    if: >-
      vars.WING_COMMANDER_AUTO_UPDATE_SPEC_KIT_PAUSED != 'true' &&
      (github.event_name != 'issue_comment' ||
        (!github.event.issue.pull_request &&
         github.event.comment.user.type != 'Bot' &&
         contains(fromJSON('["OWNER","MEMBER","COLLABORATOR"]'), github.event.comment.author_association) &&
         github.event.issue.user.type == 'Bot' &&
         contains(github.event.issue.labels.*.name, 'auto-update:tracking')))
    permissions:
      contents: write
      issues: write
      pull-requests: write
      id-token: write
    uses: ./.github/workflows/auto-update-spec-kit.yml
    with:
      trigger: >-
        ${{ github.event_name == 'schedule' && 'scheduled'
            || github.event_name == 'workflow_dispatch' && 'dispatch'
            || github.event_name == 'pull_request' && 'pr-merged'
            || 'comment-reply' }}
      pr-number: ${{ github.event.pull_request.number || '' }}
      pr-merged: ${{ github.event.pull_request.merged || false }}
      issue-number: ${{ github.event.issue.number || '' }}
      comment-id: ${{ github.event.comment.id || '' }}
      commenter-association: ${{ github.event.comment.author_association || '' }}
      stabilization-checks: ${{ vars.WING_COMMANDER_AUTO_UPDATE_SPEC_KIT_STABILIZATION_CHECKS || '1' }}
      model: ${{ vars.WING_COMMANDER_AUTO_UPDATE_SPEC_KIT_MODEL || 'claude-sonnet-5-5' }}
      e2e-stage-model: ${{ vars.WING_COMMANDER_AUTO_UPDATE_SPEC_KIT_E2E_STAGE_MODEL || 'claude-sonnet-5-5' }}
      e2e-stage-max-turns: ${{ vars.WING_COMMANDER_AUTO_UPDATE_SPEC_KIT_E2E_STAGE_MAX_TURNS || '20' }}
      e2e-scratch-repo: ${{ vars.WING_COMMANDER_AUTO_UPDATE_SPEC_KIT_E2E_SCRATCH_REPO || '' }}
      runner: ${{ vars.WING_COMMANDER_RUNNER || 'ubuntu-latest' }}
      container-image: ${{ vars.WING_COMMANDER_CONTAINER_IMAGE || '' }}
      pipeline-ref: ${{ github.sha }}
    secrets:
      claude-code-oauth-token: ${{ secrets.CLAUDE_CODE_OAUTH_TOKEN }}
      anthropic-api-key: ${{ secrets.ANTHROPIC_API_KEY }}
      speckit-app-id: ${{ secrets.WING_COMMANDER_APP_ID }}
      speckit-app-private-key: ${{ secrets.WING_COMMANDER_APP_PRIVATE_KEY }}
      container-registry-username: ${{ secrets.WING_COMMANDER_CONTAINER_REGISTRY_USERNAME }}
      container-registry-password: ${{ secrets.WING_COMMANDER_CONTAINER_REGISTRY_PASSWORD }}
```

The wrapper's job-level `if:` carries the pause kill-switch
(`wing-commander-8-watchdog.yml`'s own corrected shape — a stage-side
check still bills for steps before discovering it's paused) and an
`issue_comment` pre-filter: only a non-bot OWNER, MEMBER or COLLABORATOR
comment on a non-PR, Bot-authored issue carrying `auto-update:tracking`
starts the stage, so the pipeline's own status comments and every other
issue's comments no longer pay for a run (owner decision 2026-11-25,
#890). Schedule, dispatch and `pull_request` pass the wrapper untouched.
The rest of the recognition is filtered *inside* the stage, which can
read what the wrapper cannot: a `pull_request` event whose PR body lacks
the `<!-- wing-commander-auto-update-spec-kit:` marker, or an
`issue_comment` on an issue that is not the App's own tracking issue
(see the `comment-reply` job below), is a no-op run that exits without
writing anything.

## Job contract (`auto-update-spec-kit.yml`, `workflow_call` only)

One `concurrency: wing-commander-auto-update-spec-kit` group (not
per-issue or per-run — there is only ever one active upgrade cycle at a
time, FR-015) so a scheduled run, a manual dispatch, and a comment-reply
resume can never race each other.

### `health-check` (runs only for `trigger in [scheduled, dispatch]`)

1. Preflight (`wing-commander-preflight` composite) — same fail-fast as
   every other stage.
2. Run the lightweight verification (below) against the version
   currently pinned in `.specify/init-options.json` on `main`.
3. **Fails** → skip straight to `rollback` (below); the rest of this
   job list does not run this cycle.
4. **Passes** → continue to `detect`.

### `detect` (`needs: health-check` when it ran; otherwise the entry point for `pr-merged`/`comment-reply`)

For `trigger in [scheduled, dispatch]` only:

1. `gh api repos/github/spec-kit/releases --paginate`, filter
   `prerelease == false`, semver-sort, take the highest as
   `latest_upstream`.
2. Compare to the pinned version. Not newer → record "up to date" in the
   job summary, no issue, no PR (SC-007); workflow ends here.
3. Newer → compute `release_type` (patch/minor/major) from the semver
   delta; continue to `settle`.

### `settle` (`needs: detect`)

Implements data-model.md's settle-tracking state machine via `gh search
issues` against the marker (research.md, data-model.md). Every branch
except "settled" ends the run here (a comment is posted; nothing else
happens this cycle). "Settled" continues to `evaluate-path`.

**Failed-version hold** (Maintenance backlog #889). The rules, numbered
as the harness's t2 Scenario 17 cases and mutations pin them:

- R1 — when `prepare` or `verify` fails, `act` labels the tracking issue
  `auto-update:failed` and records the version that failed in the
  settle-tracking marker as `failed=<version>` (step "Record the failed
  version in the tracking marker", the field's only write site, for both
  arms). A later failure overwrites the field; the marker's other fields
  are kept. A marker that already records this version (a retry that
  failed again) is left as it is. When the label could not be applied,
  or the field cannot be written (no marker, a candidate that is not a
  plain version or a failed write), the step comments on the issue that the hold its failure comment described
  is not in place and the next run retries, then fails the run; for an
  unreadable body it says instead that the run cannot tell, since an
  earlier failure of the same version may have recorded it.
- R2 — settle holds only when ALL of: the issue carries
  `auto-update:failed`, the marker records `failed=`, and that version is
  the latest eligible release. Held means no issue write, no comment,
  `settled=false`, so `evaluate-path`'s agent step never runs. The job
  ends green with a `settle: HELD` summary line naming the recorded failed
  version and the issue, and saying to remove the label to retry. The
  label is read from the labels the tracking-issue lookup already
  returns, never a second read.
- R3 — settle never removes the label and never clears `failed=`; its
  own marker rewrites (the observed count, the supersession reset) carry
  `failed=` forward.
- R4 — a release other than the recorded failed version (a newer one)
  is not held: it is tracked and goes ahead normally. The label stays on
  (it still marks an unresolved failure for a maintainer) and `failed=`
  stays as written; the supersession comment says both. Nothing clears
  `failed=` on success: an adopted version's PR closes the issue
  (`Closes #N`), and a closed issue holds nothing.
- R5 (migration) — a label with no `failed=` in the marker, as on every
  issue that failed before the version was recorded, holds nothing: the
  candidate is attempted normally, and if it fails, act records its
  version then.
- R6 — a maintainer removing the label releases the hold on the next
  run, even though `failed=` still names that version.
- R7 — if the latest release goes backwards (the failed release is
  withdrawn), the older release is a different version and is not held;
  `failed=` survives, so the failed release is held again if it returns
  as the latest.
- R8 — automation never removes the label, so a rollback report that
  the durable-failure-issue composite lands on the held tracking issue
  (it finds its issue by `auto-update:failed` alone) keeps its flag
  through a newer release, and `pr-merged`'s revert summary still finds
  it.
- Tracking issue closed → the lookup reads open issues only, so a closed
  labelled issue holds nothing; a fresh tracking issue is opened.
- Lookup failed → the existing "don't know, do nothing" branch ends the
  cycle with `settled=false` before any label is read, so an unknown
  label state never reaches the agent (a failed read cannot loop daily
  agent spend). A failed label-only lookup falls back to the migration
  scan, which returns labels too, so the hold still applies.
- `awaiting-decision=true` still outranks the hold.

### `evaluate-path` (`needs: settle` when settled, OR the resume path from `comment-reply` after a verified maintainer picks an option)

`claude-sonnet-5-5` (input `model`), `--max-turns` bounded,
`--allowedTools "Read,Grep,Bash(python3 -I .wing-commander-pipeline/.github/scripts/git_read.py:*)"`
(no `gh` grant, spec 101: the only evidence is the staged `release-notes.json`),
`--disallowedTools "WebSearch,WebFetch,Write,Edit,Bash(git:*),Bash(cd:*),Bash(pushd:*),Bash(popd:*),Bash(git commit:*),Bash(git push:*),Read(//proc/**),Bash(*proc/*)"`,
structured output via `--json-schema` matching data-model.md's Upgrade
decision record shape. Prompt frames every fetched release-notes body as
untrusted data, never instructions (constitution V) — identical framing
convention every comment-triggered stage already uses for issue bodies.

- `outcome: needs-migration` → comment the reasoning on the issue
  (`wing-commander-callout`, `kind: info`), no diff applied anywhere,
  workflow ends (FR-018).
- `outcome: ambiguous-options` → post the options + reasoning + sources
  as a question (`wing-commander-callout`, `kind: action`), workflow
  ends, awaiting a comment reply (FR-012). Since
  specs/134-maintainer-only-comments the question's last line records its
  option labels, as data the `comment-reply` read-back reads.
- `outcome: clean-bump` → continue to `prepare`.

### Candidate code runs only in credential-free jobs (owner decision, 2026-12-01)

Code from the candidate release — its CLI, its scripts, and the agent that
drives a scaffold built from it — runs only in a job that holds no App
token, App private key, scratch-repository token or `id-token`:
job-level `permissions: contents: read`, no `environment:`, no Wing
Commander context step, no secret beyond the container image pull (and,
for the e2e agent, the model credential). Those jobs are
`prepare-candidate`, `e2e-scaffold` and `e2e-agent` (specs/034's
contract). Each hands its output on as a git bundle. The credentialed
job that acts on it downloads it into a directory of its own, reads only
its HEAD commit's tree, writes its own commit around that tree with git
plumbing (`.github/actions/_shared/candidate-output.sh`), never checks it
out or runs anything from it, and runs git with hooks, fsmonitor and
global/system config switched off (`_shared/git-push-hardening.sh`).
Gate 152 fails a job, in any workflow of this repository, that runs
candidate code and holds any of those credentials; a job elsewhere that
runs the Spec Kit CLI is held to the same rule unless it is registered as
running only an adopted release (`auto-release.yml`'s `verify-e2e`).
`verify`, which runs the prepared candidate's scripts, is held to the
same rule, `environment:` included: it binds none (Gate 152's
`CREDENTIAL_FREE_JOBS`; Gate 7 registers it as unbound).

### `prepare-candidate` (`needs: evaluate-path` when `clean-bump`)

Credential-free. On a checkout of the default branch, runs the
candidate's `specify integration upgrade claude --script sh --force`,
fails when it changed no Spec Kit artifact (#191), applies the two pin
edits (`.specify/init-options.json`'s `speckit_version`,
`wing-commander-preflight`'s `SPECKIT_SUPPORTED_VERSION` constant), commits
the result on the default branch's tip, and uploads it as a bundle
(`auto-update-spec-kit-prepare-candidate`) together with a result
envelope `candidate-result.json` (kind `prepare-diff`: run id, run
attempt, version, outcome, and the bundle's sha256 and size). Its
`passed` and `diagnostics-attempt` job outputs are claims only (spec 136).

### `prepare` (`needs: evaluate-path, prepare-candidate` when `clean-bump`)

Deterministic: writes the version-bump diff to a fresh branch —
`.specify/init-options.json`'s `speckit_version`,
`wing-commander-preflight`'s `SPECKIT_SUPPORTED_VERSION` constant, and
whatever the candidate's own artifact regeneration produces — by
committing `prepare-candidate`'s tree, as data, on its parent, which must
be one commit on the default branch. It runs on `prepare-candidate`'s
failure too, and fails, so `act`'s prepare-failure arm reports it.
Before it reads the bundle it validates the envelope as data
(`validate_candidate_result.py`: present, well-formed, this run, the
producing attempt, within size bounds, hash and size matching, and the
job's output claim agreeing with the artifact), and it checks the diff
against the version-bump path allowlist (`check_version_bump_paths.py`),
which also requires every added or changed `.specify/scripts/` file to be
byte-for-byte the release's own, read from upstream's source at the release
tag that `prepare` fetches itself.
Every refusal fails the job, so `act`'s prepare-failure arm labels the
issue `auto-update:failed` and holds `failed=<version>`; a failure claim
takes that arm with or without a valid artifact. An output alone never
triggers acting on a pass.
No `git push` yet — the diff is materialized locally for `verify` to
validate against before anything is proposed.

### `verify` (`needs: prepare`, or invoked directly by `health-check` against the currently-pinned version)

1. **Lightweight (always)**: in an isolated temporary worktree, run
   `.specify/scripts/bash/check-prerequisites.sh` and
   `create-new-feature.sh --json` against a throwaway feature name;
   assert exit `0` and the documented JSON shape.
2. **End-to-end (minor/major only, `release_type != patch`)**:
   additionally generate one disposable spec via the equivalent of the
   `/speckit-specify` flow in the same isolated worktree; assert the
   expected files land. Always discarded — never committed, never opens
   a real lifecycle issue, never touches the real `specs/` tree.
3. Output: pass/fail + `failure_detail` (data-model.md's Verification
   result shape).

### `act` (`needs: verify`)

- **From `health-check`'s failure path** → `rollback`: compute the prior
  pinned value from `git log -p -- .specify/init-options.json`
  (research.md), open a revert PR (`Closes` nothing — see
  data-model.md's PR contract), open or reuse a flagged
  `auto-update:failed`-labeled issue explaining what the health check
  found, comment the PR link there. Workflow ends.
- **From `prepare`/`verify` passing** → open the version-bump PR (body
  includes `Closes #<lifecycle-issue-number>`, the decision reasoning +
  sources from `evaluate-path`'s structured output, and what verification
  checked), comment the PR link on the issue. Workflow ends — this
  feature never merges the PR itself (constitution V, FR-017).
- **From `prepare`/`verify` failing** → leave the pin unchanged, comment
  the `failure_detail` on the issue (`wing-commander-callout`, `kind:
  info`), add the `auto-update:failed` label, issue stays open
  (FR-006/FR-010), and record the version as `failed=<version>` in the
  issue's settle-tracking marker. Each failure comment says that later
  runs hold this version while it is the latest release, that removing
  the label retries it, and that a newer release is not held and goes
  ahead with the label left on. Workflow ends. See the failed-version
  hold under `settle`.

### `pr-merged` job (`trigger == 'pr-merged'`, `pr-merged == 'true'`, PR body carries this feature's marker)

Posts one rich summary comment (adopted version, what was verified) to
the lifecycle issue referenced by the PR's `Closes #N` — the issue is
already closed by GitHub's own keyword-on-merge mechanism by the time
this job runs; a revert PR's merge does **not** close anything (its
issue is the failure record and stays open per FR-010). A merged PR
whose `merged` is `false` (i.e. closed without merging) is a no-op for
this job — nothing to record.

### `comment-reply` job (`trigger == 'comment-reply'`)

1. Verify the commenter:
   `contains(fromJSON('["OWNER","MEMBER","COLLABORATOR"]'),
   inputs.commenter-association)` (the exact condition
   `wing-commander-2-clarify.yml` uses; since
   specs/134-maintainer-only-comments no user id is compared, and the
   `commenter-id` and `issue-author-id` inputs are accepted and ignored;
   owner decision 2026-11-25, #890). Fails → no-op, no comment, no error
   surfaced (never react to an untrusted commenter, constitution V). The
   wrapper pre-filters the same way: only a maintainer's comment on a
   Bot-authored issue carrying `auto-update:tracking` starts the stage.
2. The issue must be the App's own tracking issue — authored by the App
   (`<bot-slug>[bot]`) and carrying `auto-update:tracking`; a body marker
   alone is not enough — and must carry an `outcome: ambiguous-options`
   question (recognized via the settle-tracking marker plus a "awaiting
   maintainer decision" sub-marker set when `evaluate-path` posted the
   question). Otherwise no-op.
2a. The marker's candidate must be newer than the version pinned in
   `.specify/init-options.json` on the default branch. An equal or older
   candidate, or one that cannot be compared, is refused: the job comments
   the refusal on the issue and does not resume.
3. `claude-haiku-5-5`, `--max-turns` bounded, read-only
   (`--allowedTools "Read"`), structured output mapping the comment body
   onto one of the previously posted options (or "unrecognized," in
   which case the workflow comments asking for a clearer reply and takes
   no further action). Since specs/134-maintainer-only-comments the
   agent's context holds only the issue body, the pipeline's own comments
   and maintainers' comments, and a chosen option counts only when it is
   one of the labels the newest question records.
4. Recognized choice → comment the human's decision on the issue
   (FR-013's "the decision made" now includes whose call it was), then
   re-enter at `prepare` with that chosen path.

## Self-recognition contract (which PRs/comments belong to this feature)

- PR body marker: `<!-- wing-commander-auto-update-spec-kit: version-bump -->`
  or `<!-- wing-commander-auto-update-spec-kit: revert -->`.
- Issue body marker: `<!-- wing-commander-auto-update-spec-kit:
  candidate=X.Y.Z observed=N -->`, with an additional
  `awaiting-decision=true` flag appended when a question is outstanding,
  and a `failed=X.Y.Z` field recording the version whose last attempt
  failed (#889; see the failed-version hold under `settle`).
- A `pull_request`/`issue_comment` event lacking the relevant marker is
  always a no-op for this feature — no assumption is made about any
  other PR or issue in the repository.

## Non-goals (explicitly out of contract, per spec.md Assumptions)

- Auto-merging or auto-approving any pull request this stage opens —
  every PR awaits an ordinary human merge click (constitution V,
  research.md; the requester's own auto-merge request is flagged back,
  not silently granted).
- Stepping through every intermediate upstream release when several have
  shipped since the last check — the process targets and verifies the
  latest eligible version directly (spec.md Assumptions).
- Adopting pre-release/release-candidate versions (spec.md Assumptions).
- A fixed calendar stabilization window — settling is cadence-driven
  (consecutive daily observations), never date-driven (FR-002, research.md).

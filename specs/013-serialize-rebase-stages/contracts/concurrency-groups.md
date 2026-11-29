# Contract: Per-Specification Concurrency Group

This project has no library/API surface for this feature; its "interface"
is the GitHub Actions `concurrency:` group string every slug-bearing
operation for a specification must share. This document is the contract
the implementation (tasks phase, next stage) must satisfy, and the
correction that `specs/010-reusable-pipeline/contracts/stage-interfaces.md`
should fold in once implemented (see research.md D1) — that file is outside
this plan's edit scope and is not modified here.

## Canonical group string

```
wing-commander-<spec-dir>
```

Where `<spec-dir>` is `specs/NNN-slug` — the exact value already produced
by `implement.yml`/`finalize.yml`'s existing `inputs.spec-dir` and by
`rebase.yml`'s `discover` job's existing `matrix.spec_dir`. No new
derivation exists for these two; `plan.yml` and `tasks.yml` gain a new
`resolve-spec` prerequisite job that computes it from their raw
`head-ref`/`slug`/`mode` inputs (research.md D3, data-model.md).

`cancel-in-progress: false` on every member (unchanged from today on all
six job instances below) — a request for a held group queues rather than
cancelling the holder or being dropped (research.md D4).

## Members (MUST share the canonical group, one per specification)

| Workflow | Job | Group expression after this change |
|---|---|---|
| `rebase.yml` | `rebase` (matrix, one instance per selected branch) | `wing-commander-${{ matrix.spec_dir }}` |
| `plan.yml` | `plan` | `wing-commander-${{ needs.resolve-spec.outputs.spec-dir }}` |
| `tasks.yml` | `tasks` (mode: generate) | `wing-commander-${{ needs.resolve-spec.outputs.spec-dir }}` |
| `tasks.yml` | `tasks-approved` (mode: approved) | `wing-commander-${{ needs.resolve-spec.outputs.spec-dir }}` |
| `implement.yml` | `implement` | `wing-commander-${{ inputs.spec-dir }}` (**unchanged**) |
| `implement.yml` | dispatch-next-iteration job | `wing-commander-${{ inputs.spec-dir }}` (**unchanged**) |
| `finalize.yml` | `finalize` | `wing-commander-${{ inputs.spec-dir }}` (**unchanged**) |
| `tasks.yml` | `stalled`, `stalled-approved` (survivor jobs; mark spec-meta stalled through the chain-stop notice) | `wing-commander-${{ needs.resolve-spec.outputs.spec-dir }}` (joined 2026-09-21, #397) |
| `pr-conversation.yml` | `stalled-mark` | `wing-commander-${{ needs.resolve-identity.outputs.spec-dir }}${{ needs.resolve-identity.outputs.spec-dir == '' && format('pr-conversation-pr-{0}', inputs.pr-number) || '' }}` (joined 2026-09-26, #581 — falls back to the per-PR group `wing-commander-pr-conversation-pr-<n>` when `spec-dir` is empty; see `resolve-identity-job.md`. Originally the `stalled` job itself; specs/077-stalled-per-spec-group's Maintainer Feedback split `stalled` into a notice-only job and this `stalled-mark` job, which carries the group above; a later Maintainer Feedback task (T032) removed the notice job's `concurrency:` block, so `stalled` declares no concurrency group and no newer pending run in any group can replace it — only `stalled-mark` (the spec-branch write) joins the per-spec group) |
| `cleanup.yml` | `teardown-done`, `teardown-rejected`, `mark-stalled` | `wing-commander-${{ needs.select.outputs.spec-dir }}` (joined 2026-09-21, #397; `select` derives it from `head-ref`) |

Any future published stage that checks out and publishes to a
specification's `spec/NNN-slug` working branch MUST declare its job-level
`concurrency.group` as `wing-commander-<spec-dir>` in this same form to
remain covered by this contract. Since #397 this is enforced: Gate 80
(`verify-spec-branch-push-concurrency.py`) lists every job that can push
(a `git push` in its own steps, an agent granted `Bash(git push:*)`, or a
local composite that pushes) and requires the group above or a waiver in
`.github/scripts/spec-branch-push-waivers.json` stating what the job
pushes and why that is not a spec-branch write. The full, current list of
waived jobs lives only in that file — Gate 80 reads it directly, and every
waiver is itself stale-checked (a waiver naming a job that no longer
exists, or no longer pushes, fails the gate). It is not duplicated here:
a hand-maintained second copy is exactly how this table's own "Non-members"
list (below) silently fell out of sync with the waivers file as later
entries were filed only in the JSON (found by the code review of #438).

## Non-members (the two original exceptions predating the waiver
mechanism; MUST NOT be folded into the canonical group — see
`.github/scripts/spec-branch-push-waivers.json` for these two plus every
later waiver)

| Workflow | Job | Group | Why excluded |
|---|---|---|---|
| `intake.yml` | `intake` | `wing-commander-intake-run/${{ inputs.issue-number }}` | No specification slug exists yet (FR-005); one intake per issue at a time, and the feature number is reserved by a `spec-number:` label rather than by the group (#889) |
| `clarify.yml` | `clarify` | `wing-commander-${{ inputs.issue-number }}` | Keyed to the lifecycle issue, not a `spec/NNN-slug` branch (FR-005) |

## `resolve-spec` job contract (new, `plan.yml` and `tasks.yml` only)

```yaml
resolve-spec:
  runs-on: ubuntu-latest
  permissions: {}
  outputs:
    slug: ${{ steps.spec.outputs.slug }}
    spec-dir: ${{ steps.spec.outputs.spec-dir }}
  steps:
    - id: spec
      run: |
        # plan.yml: strip `spec-draft/`; tasks.yml: strip `plan/` (mode=generate)
        # or `tasks/` (mode=approved), selected by inputs.mode.
        # Validate ^[0-9]{3}-[a-z0-9][a-z0-9-]*$; ::error:: + exit 1 otherwise.
        # Emit slug=<slug> and spec-dir=specs/<slug>.
```

No checkout, no secrets, no GitHub API call — pure string derivation over
`inputs`, matching this job's only purpose (make the slug available before
the downstream job's `concurrency:` block is evaluated, research.md D3).
The downstream job (`plan`, `tasks`, `tasks-approved`) adds
`needs: resolve-spec` and deletes its own now-redundant
`Resolve spec identity` step, consuming `needs.resolve-spec.outputs.*`
wherever that step's outputs were previously used.

## `resolve-identity` job contract (new, `pr-conversation.yml` only)

Same purpose as `resolve-spec` above — make the specification's identity
available as a job output before a downstream job's `concurrency:` block is
evaluated — and the same no-checkout/no-secrets shape, but it differs in
the one respect `pr-conversation.yml`'s inputs force: this stage receives
only `pr-number`, not a declared `head-ref`/`slug` input, so the job must
read the GitHub API (`gh repo view`, `gh pr view`) to learn the head ref
before it can derive anything, where `resolve-spec` derives everything by
pure string manipulation. Full contract, not duplicated here:
[specs/077-stalled-per-spec-group/contracts/resolve-identity-job.md](../../077-stalled-per-spec-group/contracts/resolve-identity-job.md).

## Behavioral guarantees this contract must preserve

1. **FR-001/FR-003/FR-008**: for a single `spec-dir`, at most one of
   {rebase, plan, tasks, tasks-approved, implement, finalize} is ever
   running at a time, regardless of request order.
2. **FR-005**: a rebase or stage for a *different* `spec-dir` is on a
   different concurrency group and is never blocked by this contract.
3. **FR-006**: an uncontended request (no other holder of the same group)
   runs immediately — this contract adds no artificial delay, only a
   correctly-scoped lock that is a no-op when uncontended.
4. **FR-004**: a request that queues behind a holder is not lost — it runs
   once the holder releases the group, from a fresh checkout against
   then-current state (research.md D4 also covers the residual
   superseded-while-queued case and why it still satisfies FR-004).

## Non-goals (explicitly out of contract, per spec.md Assumptions and research.md D5)

- Joining `cleanup.yml`'s branch-deletion jobs to this group.
- Any new persisted "deferred rebase" marker, label, or `spec-meta.json`
  field — currency is achieved by GitHub Actions' native queuing plus the
  existing nightly/push rebase triggers, not by new bookkeeping.
- Changing what any stage or auto-rebase *does* once it runs — this
  contract governs only when a job is allowed to start.

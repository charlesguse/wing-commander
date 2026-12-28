# Contract: The Write Boundary Mechanism

This is the stage-internal contract this feature ships. It widens
`implement.yml`'s and `finalize.yml`'s published `workflow_call` contracts
only by new optional inputs (FR-021) — see "What stays the same" below. It
documents the contract between:

1. `implement.yml`'s `no-write-paths`/`write-boundary-label-prefix` inputs
   and `wing-commander-tool-args`.
2. `wing-commander-tool-args` and both agent prompts (the statement).
3. The checkbox-count composite's `unchecked-items` output and the new
   `wing-commander-write-boundary` composite.
4. The read-back steps' new `routed` output and the new "Route
   out-of-boundary tasks" step.
5. `wing-commander-stage-findings`'s new `finding-kind` input.
6. `finalize.yml`'s new deterministic lookup step and its prompt.

## Status: routed filing is retired for implement (since spec 123)

Spec 123 (`specs/123-implement-task-completion`, final PR #1119) classifies
an unchecked task outside the write boundary as work no implement cycle can
do: `count-tasks-checkboxes.sh` lists it in `maintainer-items`, and implement
lists it for the maintainer as a maintainer step on the lifecycle issue. The
owner chose to keep that behaviour and retire this contract's routed-issue
filing for implement (#1122, option a, 2026-11-22).

What that means for the sections below:

- implement's "Classify write-boundary tasks" steps read the checkbox
  count's `impl-unchecked-items`, not `unchecked-items` (§3), so an
  out-of-boundary task never reaches the classifier's `findings-json`.
  `all-unchecked-out-of-boundary` and `routed` (§4) therefore stay `false`
  on implement, and the "Route out-of-boundary tasks" step (§5's
  `routed-task` call site) does not fire. Its wiring is still in
  `implement.yml`, but implement files no routed issue.
- `finalize.yml`'s routed-item lookup (§6) and `wing-commander-stage-
  findings`' `routed-task` kind (§5) stay in place. On implement's tasks
  they find nothing to look up or file.
- The `no-write-paths` input, the tool-args denies and the prompt
  statement (§1, §2) are unchanged: the boundary is still enforced. Only
  routing out-of-boundary work changed, from a filed issue to a maintainer
  step.

The sections below describe the mechanism as spec 090 shipped it.

## 1. `implement.yml` — new `workflow_call` inputs

| Name | Required | Default | Description |
|---|---|---|---|
| `no-write-paths` | no | `.claude/` | Comma-separated path prefixes this run's agent may not target with `Edit`/`Write` (FR-002, FR-019). |
| `write-boundary-label-prefix` | no | `route-out-of-boundary` | Label prefix for a routed out-of-boundary task, producing `<prefix>:implement` (FR-007). Distinct from `findings-label-prefix` by design — see §5 and research.md D4. |

`finalize.yml` gains `write-boundary-label-prefix` only (same default), for
its lookup step (§6). It has no `no-write-paths` input — it never
classifies a task, only looks up an already-filed one by fingerprint.

## 2. Composite action: `wing-commander-tool-args` (extended)

**Path**: `.github/actions/wing-commander-tool-args/action.yml` (published
surface).

**New input**: `no-write-paths` (optional, default `""`) — passed straight
through from `implement.yml`'s own input of the same name, unsplit.

**New output**: `write-paths-statement` — composed by the existing
`compose` step, immediately after the `shell_commands` render (action.yml
lines ~186-360), using the same classify/render shape:

- Amended by specs/146-agent-grant-write-boundary (FR-007): the compose
  step always adds `.claude/`, `.git/` and `.wing-commander-pipeline/` to
  the list, deduped on the normalized form, so a statement never says "may
  write any path in the checkout" and an empty or overridden
  `no-write-paths` still names all three.
- `no-write-paths` any value → `"This run's agent may not write: <comma-
  joined, deduped, trimmed list>."` (the caller's entries first, then the
  protected paths it did not already name).

No existing input, output, or the `shell-commands` render's own text
changes.

**Call sites**: the same two call sites `implement.yml` already has
(`tool-args-cycle` line 849, `tool-args-retry` line 1562) each gain
`no-write-paths: ${{ inputs.no-write-paths }}` in their `with:` block. The
third, read-only call site (line 2336, which denies `Write,Edit` outright)
is unaffected — it needs no write-paths statement because its step cannot
write at all.

## 3. Composite action: `wing-commander-write-boundary` (new)

**Path**: `.github/actions/wing-commander-write-boundary/action.yml`
(published surface — a minor-version addition, same class as
`wing-commander-tasks-checkbox-count`).

**Inputs**:

| Name | Required | Description |
|---|---|---|
| `unchecked-items` | yes | The literal multi-line text `wing-commander-tasks-checkbox-count`'s own `unchecked-items` output already produced for the ref being classified (never re-read from `tasks.md` — data-model.md). |
| `no-write-paths` | yes | Same value as `implement.yml`'s input, unsplit. |
| `spec-dir` | yes | e.g. `specs/090-stage-write-boundary` — for the fingerprint basis and `findings-json` evidence. |
| `tasks-path` | yes | e.g. `specs/090-stage-write-boundary/tasks.md` — the exact repo-relative path fingerprinted (data-model.md). |

**Outputs**:

| Name | Shape | Description |
|---|---|---|
| `findings-json` | JSON array | One entry per out-of-boundary unchecked task, shaped to `.github/schemas/stage-finding.schema.json` (data-model.md). `[]` when none. |
| `all-unchecked-out-of-boundary` | `true`/`false` | `true` iff at least one unchecked line exists and every one classified out-of-boundary. |
| `out-of-boundary-count` | digits | `len(findings-json)`. |

**Delegates to**: `.github/actions/_shared/classify-out-of-boundary-tasks.sh`
(the one home of the per-task classification rule — data-model.md's table),
mirroring how `wing-commander-tasks-checkbox-count` delegates to
`count-tasks-checkboxes.sh`.

**Call sites**: cycle arm (`write-boundary-cycle`, fed by
`checkbox-tip-cycle`'s output) and retry arm (`write-boundary-retry`, fed by
`checkbox-tip-retry`'s output), one call each, immediately after their
respective checkbox-count call.

**Failure behavior**: unlike `wing-commander-tasks-checkbox-count`, this
composite never fails the job — a task text it cannot confidently classify
falls through to "ordinary" (FR-015's own conservative default), which is a
valid, expected output, not an error condition.

## 4. Read-back steps: new `routed` output and reason-narrative branch

Step: `Read back cycle outcome` (id `outcome`) / `Read back retry outcome`
(id `retry-outcome`) — unchanged decision table for
`ok`/`truncated`/`converged`/`progressed`/`handoff` (research.md D5; spec
059's own contract, `contracts/convergence-signal.md` §2, is not
reopened).

**New step-local output**: `routed` (`true`/`false`) = `ok && !truncated &&
all-unchecked-out-of-boundary`, read from the corresponding
`write-boundary-*` call's `all-unchecked-out-of-boundary` output —
**deliberately NOT gated on `handoff`** (PR #836 review, item 2; review-
gate-round-1 item 4 fixed this section to match). `handoff` additionally
requires `progressed=false` and no `converge:` commit; a cycle that ticks
the last in-reach task on its way to an all-out-of-boundary remainder, or
whose `converge:` commit re-appends only out-of-boundary lines, still
leaves 100% of the remaining unchecked work unreachable and must still be
routed the moment this cycle sees it, not only on spec 059's narrower
hand-off path. Filing is idempotent across cycles (Gate 133 (f)/(g)), so
filing while the loop keeps iterating toward its own eventual hand-off is
safe, never a duplicate. Carried through `Consolidate final outcome`'s
existing `RETRY_RAN` selection alongside `progressed`/`handoff`, together
with `findings-json` (carried as a step output, not re-derived). The
"Dispatch next step" terminal `if:`-chain also reads `routed` alongside
`handoff` (review-gate-round-1 item 1): a cycle with `handoff=false,
routed=true` must still terminate the loop rather than fall into the
`ITERATION < MAX` redispatch branch.

**Reason narrative**: when `routed=true`, `reason` names each out-of-
boundary task (from `findings-json`'s `title` fields) and states the loop
is ending here because the only remaining work is outside the stage's write
boundary (FR-011) — replacing, only in this branch, spec 059's generic
hand-off phrasing. When `routed=false`, every existing narrative case is
unchanged.

## 5. Composite action: `wing-commander-stage-findings` (extended)

**New input**: `finding-kind` (optional, allowed `defect`|`routed-task`,
default `defect`).

**Behavior change, `routed-task` only**:

| Rendered text | `defect` (unchanged) | `routed-task` (new) |
|---|---|---|
| Recap phrase (created) | `"a defect was filed by the $STAGE stage"` | `"work the $STAGE stage could not complete under its write boundary was filed"` |
| Recap phrase (commented) | `"a defect met by the $STAGE stage was recorded on an existing issue"` | `"work the $STAGE stage still could not complete under its write boundary was recorded on an existing issue"` |
| `label-description` | `"...the $STAGE stage met a defect outside its own task"` | `"...the $STAGE stage was given work outside its write boundary"` |

A `routed-task` finding cites only the spec's `tasks.md` (§3's classifier
names no other file), so it is never dropped as spec errata nor posted to
the lifecycle issue as an in-flight defect -- both filters, added for
`defect` findings at the 2026-10-01 board reset, would otherwise take every
routed task and FR-007/SC-005 would file none. No other input, output, the
fingerprint formula (§ below), the cap, or the dedup call changes for
either kind. (review-gate-round-4 item 2: the
`routed-task` phrase above is shorter than an earlier draft's "was assigned
work..." — GitHub caps a label description at 100 characters, and that
wording ran over for the longest stage name, "implement"; the shipped
phrase is the one that fits, and this contract now states it, not the
draft it replaced.)

**Internal refactor**: the anchor/fallback fingerprint computation (today
inline, action.yml lines ~307-335) is extracted to
`.github/actions/_shared/compute-finding-fingerprint.sh`; this composite
calls it instead of computing the hash inline. Purely internal — no input
or output name changes.

**Call site** (new, `implement.yml`): "Route out-of-boundary tasks," beside
the existing "File findings from this run" (line ~2260), guarded
`if: !cancelled() && steps.final.outputs.ok == 'true' && steps.final.
outputs.truncated != 'true' && steps.final.outputs.write-boundary-
findings-json != '[]' && (steps.final.outputs.routed == 'true' ||
steps.final.outputs.handoff == 'true' || fromJSON(inputs.iteration) >=
fromJSON(steps.cap.outputs.max))` (FR-013's truncated exclusion, plus a
gate that fires on ANY of a clean routed hand-off, spec 059's own stall
hand-off, or the iteration cap, rather than `routed` alone — PR #836
review, item 12: `routed` requires every remaining unchecked task to be
out-of-boundary, so a MIXED remainder (one out-of-boundary task beside an
ordinary one) never reaches `routed=true` and was silently dropped by the
narrower guard the moment the loop stalled or hit its cap instead of
ending on a clean hand-off). Since the 2026-12-27 owner decision a stall
after an attempt that built nothing (`steps.final.outputs.built-nothing ==
'true'`: the last attempt, or the cycle when its retry then failed another
way; specs/117 contracts/shared-scripts.md) also fires it, although its `ok`
is `false`: that agent finished healthy and the lifecycle stalls there.

```yaml
with:
  token: ${{ env.WC_BOT_TOKEN }}
  stage: implement
  enabled: "true"
  channel-mode: structured-array
  findings-json: ${{ steps.final.outputs.write-boundary-findings-json }}
  finding-kind: routed-task
  spec-dir: ${{ steps.spec.outputs.spec-dir }}
  run-url: ${{ github.server_url }}/${{ github.repository }}/actions/runs/${{ github.run_id }}
  lifecycle-issue-number: ${{ inputs.issue-number }}
  label-prefix: ${{ inputs.write-boundary-label-prefix }}
  cap: ${{ inputs.findings-cap }}
```

Reuses `findings-cap` (the per-run filing cap) but **deliberately NOT**
`findings-filing-enabled` (PR #836 review, item 6; review-gate-round-1 item
4 fixed this section to match) — `enabled` is hardcoded `"true"`. Routing an
out-of-boundary task is a structural part of the loop's own termination
condition (the loop has already decided `routed=true`), not the optional
defect-reporting channel `findings-filing-enabled` governs; disabling
defect filing must not silently disable routing too. A cycle whose
out-of-boundary count this run classified exceeds the composite's own
per-run cap surfaces a `::warning::` ("Warn on dropped out-of-boundary
tasks") naming the drop, since the loop has already terminated on this
cycle's routed hand-off and no later cycle re-classifies it.

## 6. `finalize.yml`: routed-item lookup (new)

**New step**: "Look up routed write-boundary items," deterministic, before
the existing "Summarize change and extract remaining manual work" step
(`finalize.yml:686`), implemented by the published
`wing-commander-write-boundary-lookup` composite. Every unchecked line in
the tip's `tasks.md` comes from that same file, so their fingerprints are
computed in ONE call to `compute-finding-fingerprint.sh` (same formula,
§5's shared helper: `stage=implement`, `file_path=<spec-dir>/tasks.md`,
`gate_or_artifact=<each line's literal text>`, one per trailing argument —
review-gate-round-3's batch mode, which reads and normalizes `tasks.md`
once regardless of how many lines follow, never once per line), then each
line's fingerprint is matched against ONE `gh issue list` call fetched for
the whole lookup (also never once per line) —
**not** a per-line `gh issue list --search` (PR #836 review, item 5;
review-gate-round-1 items 3/4/6 fixed this section to match): list every
issue under `'${{ inputs.write-boundary-label-prefix }}:implement'`
(`--state all`, bounded by an explicit `--limit`, since that label
accumulates across the repo's whole lifetime, not per-spec) and match each
line's fingerprint marker client-side via `jq`'s `contains()` — the SAME
list-by-label-then-client-side-match strategy
`wing-commander-durable-failure-issue`'s own dedup lookup uses, never an
unproven full-text `gh issue list --search` over an HTML-comment marker
(GitHub's search index is not guaranteed to match that verbatim or
promptly). The marker-match `jq` filter is
`.github/actions/_shared/match-issue-by-marker.sh` — the one home, shared
with `wing-commander-durable-failure-issue`'s identical lookup, never a
second copy (CLAUDE.md "Shared logic has exactly one home"). The `gh issue
list --limit 1000` call itself stays INLINE in each composite's own step,
never factored into a `_shared/` script: Gate 12 (lint-workflows.yml) can
only resolve a `gh` call's token from the composite step's own `env:`
block, and explicitly fails any `gh` call found inside
`.github/actions/_shared/*.sh` for exactly that reason — so this one small
piece (the bounded listing call, not the matching logic) is the deliberate
exception to the single-home rule, each composite keeping its own copy. A
failed `gh issue list` call is surfaced with a `::warning::` and degrades
to an empty mapping, never silently swallowed and never a hard step
failure. Emits a mapping (line text → issue URL) for every match.

**Prompt change** (`finalize.yml:722-738`): the existing instruction to
write "every `tasks.md` item that is still unchecked" gains: "For any item
in the lookup mapping below, write `<item> — routed, see <issue url>`
instead of composing your own description of it; write every other item as
today." The mapping itself is rendered into the prompt from the new step's
output, never re-derived by the agent (Principle IX).

## What stays the same (explicitly out of this contract's scope)

- `implement.yml`'s and `finalize.yml`'s `workflow_call` inputs/outputs
  other than the additive inputs named in §1 (FR-021).
- Spec 059's convergence/progress/hand-off decision table
  (`specs/059-converged-means-tasks-done/contracts/convergence-signal.md`)
  — not reopened (research.md D5, Out of Scope).
- `wing-commander-tasks-checkbox-count`'s own contract (Dependencies
  section — left unchanged).
- `wing-commander-stage-findings`'s `defect`-kind (default) rendered text,
  byte-for-byte.
- Any vendored `.claude/skills/speckit-*` artifact (FR-016).

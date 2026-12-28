# Contract: shared scripts and composite surface

Layer: internal scripts under `.github/actions/_shared/` (not published,
Principle VII) plus one additive widening of the published
`wing-commander-tasks-checkbox-count` composite.

## count-tasks-checkboxes.sh `<ref> <path>`

Existing outputs unchanged. New `$GITHUB_OUTPUT`-shaped lines:
`impl-checked-count=<n>`, `impl-unchecked-count=<n>`, `standing-count=<n>`,
`impl-ids=<ids>` (space-separated T###/M### ids of every implementation
line, checked or not), `impl-unchecked-ids=<ids>` (the unchecked ones; lines
without an id appear in neither), and heredocs `impl-unchecked-items` (delimiter
`WING_COMMANDER_IMPL_ITEMS_EOF`) and `maintainer-items` (delimiter
`WING_COMMANDER_MAINTAINER_ITEMS_EOF`). Still exits non-zero with no stdout
when `ref:path` is unreadable. A file with no markers classifies every
non-standing line as implementation, except the lines specs/123 (FR-004)
classifies as deterministically unbuildable (post-merge proof, drill,
write to a no-write path, a gate-suite run while `GATE_SUITE_READY=false`):
those move to `maintainer-items` and out of `impl-*`. Folded review
findings stay in `impl-*`. specs/123 adds `buildable-*` and `fold-*`
outputs (see `specs/123-implement-task-completion/contracts/buildable-classification.md`).

**Changed output meaning (constitution VII announcement):** in the published
`wing-commander-tasks-checkbox-count` composite, `maintainer-items` now also
lists deterministically-unbuildable lines, and `impl-*` no longer counts them.
The composite gains a `gate-suite-ready` input (default `true`) and the
`buildable-*` / `fold-*` outputs; this is a minor-version change at the next
release.

## validate-implement-blocker.sh `<blocker-json-path> <tasks-ref> <tasks-path>`

Prints `blocker-valid=true|false`, `blocker-text=<kind: detail (task)>` (empty
when invalid) and `blocker-invalid-reason=<text>`. Always exits 0 for an
invalid or missing blocker (that is an expected input); exits non-zero only
when tasks.md is unreadable.

## decide-implement-outcome.sh (env or flags per data-model.md)

Inputs include `IMPL_UNCHECKED_IDS_BASE` (the base ref's
`impl-unchecked-ids`) and `IMPL_IDS_TIP` (the tip's `impl-ids`). Every base id
missing from the tip's set (retagged `[maintainer]`, reworded as a standing
instruction, or deleted) is added to the outstanding count, so `converged`
stays false (owner decision A on #992). Ids converge adds are unaffected.

`CARRIED_DROPPED_IDS` (owner decision C on #992) holds the ids earlier cycles
dropped and is unioned into `IMPL_UNCHECKED_IDS_BASE`. implement.yml persists
each cycle's `dropped-ids` as `spec-meta.json`'s `dropped_task_ids` (absent
when empty) in the "Record truncated-cycle count" commit, and the next cycle's
`wing-commander-implement-outcome` reads it at the cycle base. The persisted
set is always the last decision's `dropped-ids`, so an id leaves it only when
it is implementation work at a tip again, or when a maintainer removes it from
`dropped_task_ids` on the branch between cycles (how a human retag, including
one made through a review fold, is accepted). The retry arm also carries the
primary attempt's `dropped-ids`.

Prints `converged`, `progressed`, `handoff`, `stall-reason`,
`stall-comment` (empty unless handoff, cap, or a routed remainder
(`WRITE_BOUNDARY_ALL_OOB=true` on a healthy, untruncated cycle with no
dropped ids) with implementation outstanding; includes the outstanding count
and reason, FR-006, and names any dropped ids) and `dropped-ids` (space-separated, else empty).

Also prints `built-nothing` (`true`/`false`; owner decision 2026-12-27, which
narrows FR-005's "otherwise dispatch another cycle"). It is `true` for a
healthy, untruncated cycle that leaves buildable work (or dropped ids)
unchecked, checked no implementation task, landed no `converge:` commit, named
no valid blocker, is not a routed remainder, and whose agent committed nothing
outside the spec folder (new input `BUILT_OUTSIDE_SPEC`, `true`/`false`; unset
reads as `false`). A task ticked while another is unticked counts as checked,
by id (`IMPL_UNCHECKED_IDS_TIP`). When it is `true`, `converged` and
`progressed` are empty, `handoff` is `false`, and `stall-reason` says what was missing. The read-back arms set
`ok=false` with that reason, so the cycle takes the failed-pass path: one
retry on the escalation model (also when the cycle already ran on it, owner
decision 2026-12-28), then stalled. It is decided before the
iteration cap.

## render-remaining-work.sh `<maintainer-items-file> <impl-items-file>`

Writes markdown to stdout: `## Maintainer steps`, `## Unfinished
implementation` and a stall statement when the second list is non-empty;
empty output when both are empty. Used for both `finalize-remaining.md` and
the lifecycle announcement body.

## Composite surface

`wing-commander-implement-outcome` gains input `meta-ref` (optional, default
empty) and output `carried-dropped-ids`: the id-shaped strings in
`dropped_task_ids` of the `spec-meta.json` beside `path`, read at `meta-ref`.

`wing-commander-tasks-checkbox-count` gains outputs `impl-checked-count`,
`impl-unchecked-count`, `impl-unchecked-items`, `maintainer-items`,
`standing-count`, `impl-ids`, `impl-unchecked-ids`. Additive; no existing output renamed or removed.

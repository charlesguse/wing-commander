# Research: Spec Off Main (137)

`spec.md` has no open `[NEEDS CLARIFICATION]` markers. The decisions below resolve the spec's plan-stage choices. The setup script was not runnable in this run, so file locations were read by hand. Tasks must re-confirm those locations before editing.

## D1. Where the switch lives

- **Decision**: Repository variable `WING_COMMANDER_SPEC_LAYOUT` (`main` default, or `series`), read only by `wing-commander-1-intake.yml` and passed to `intake.yml` as a new optional input `spec-layout` (default `main`).
- **Rationale**: Constitution VII keeps `vars.*` out of stage workflows, and an optional input with today's default is non-breaking (FR-011).
- **Alternatives**: Reading the variable in every stage (breaks VII, and violates FR-012 on mid-flight changes); a label per issue (needs a maintainer step).

## D2. Recording the layout per lifecycle

- **Decision**: Intake writes `"layout": "series"` into `spec-meta.json`. An absent field means `main`. Later stages read this field and ignore the variable.
- **Rationale**: Meets FR-012 and FR-013 with no migration. In-flight lifecycles have no field, so they stay on today's path. `spec-meta.json` is already the source of truth for lifecycle state.
- **Alternatives**: A lifecycle-issue label (readable without a checkout, but a stage must then fetch labels, and labels can be edited by hand); inferring from the PR base (fails for hand-dispatched stages).

## D3. Feature branch creation and PR base

- **Decision**: In the series layout, intake creates `spec/NNN-slug` from the default branch before pushing the draft branch, then runs `gh pr create --base <spec-prefix>NNN-slug`. If the branch exists, intake reuses it only when the issue's `spec:NNN-slug` label or `spec-meta.json` issue number matches. Otherwise it stops and posts why (edge case 1).
- **Rationale**: Directly implements FR-001 and the spec's reuse rule.
- **Alternatives**: Creating the branch in plan (the PR base would not exist when the PR is opened).

## D4. Plan trigger and the stale wrapper copy

- **Decision**: The plan wrapper's `if:` accepts `base.ref == 'main'` or `startsWith(base.ref, spec-prefix)`, with the existing head-prefix guard unchanged. The feature branch is cut from the default branch at intake, so it carries the current wrapper. A new gate (`verify-series-layout-wiring.py`) fails if the wrapper cannot trigger on a spec-prefixed base. Because a later change to `main`'s wrapper does not reach an existing feature branch, plan on a series lifecycle begins with a "sync check". If the branch's wrapper copy differs from the default branch's, plan posts that on the lifecycle issue (FR-021) and tasks fall back to `workflow_dispatch` of plan, which always runs `main`'s copy.
- **Rationale**: A `pull_request` `closed` event runs the workflow file from the base branch, so the copy on the feature branch decides.
- **Alternatives**: A `pull_request_target` wrapper on `main` (a larger security change; rejected under V); a push trigger on `spec/**` (fires on every push, not only on approval).

## D5. Approval point form

- **Decision**: A deterministic step records `approval` in `spec-meta.json`:
  `{spec_sha256, pr, merge_commit, merged_by, merged_at}`. The hash is SHA-256 of the approved `spec.md` bytes as carried by the merged draft PR. Details are in [contracts/approval-point.md](contracts/approval-point.md).
- **Rationale**: A hash survives a rebase (FR-006). Putting it in `spec-meta.json` makes it readable without issue comments. The merged PR's refs (`refs/pull/N/head` and the merge commit) remain recoverable even after rebases of the feature branch.
- **Alternatives**: A feature-branch commit SHA (breaks on rebase); a lifecycle-issue comment (not deterministic to read, spec says no).

## D6. Verifying against GitHub's record

- **Decision**: The final review runs `wc_approval_point.py verify`, which reads the merged draft PR with `gh pr view <pr> --json mergeCommit,mergedBy,mergedAt,headRefOid,baseRefName`. It re-derives `spec.md`'s hash from that PR's head via the Git data API and compares merge commit, merger, time and hash. Any disagreement is "missing".
- **Rationale**: No stage agent can alter GitHub's record (FR-009). The tool never trusts the stored hash alone.
- **Alternatives**: Protecting `spec-meta.json` from agent writes with a hook (the stage agents do edit `spec-meta.json` today, so protection is intrusive); checking only the stored hash (an agent could change both).

## D7. Justifications

- **Decision**: `approval-justifications.json` next to `spec-meta.json`: a list of `{covers_spec_sha256, text, author_stage, at}`. The final review treats the change as cleared only if an entry's `covers_spec_sha256` equals the current `spec.md` hash. Any later edit changes the hash and re-opens the finding automatically (FR-008).
- **Rationale**: Binding to a hash needs no extra bookkeeping, and the clearing rule is one equality check.
- **Alternatives**: A comment on the PR (not readable by deterministic code in the same form); a flag in `spec-meta.json` (agents could set it without a reason).

## D8. Where a justification gets accepted from

- **Decision**: Only the fold/implement agent writes the file, as the spec says. The verifier checks structure (non-empty text, hash matches), not whether the reason is good. The review round and the human merge gate still judge the text.
- **Rationale**: Constitution IX allows a model to propose and requires code to check well-formedness. Whether the text is adequate is a review judgment the spec leaves to the round.

## D9. Numbering (FR-015)

- **Decision**: Extend the number scan in `intake.yml` (next to the `spec-draft/` scan around line 711) to include branches under the spec prefix, in addition to `specs/` on the default branch and open draft branches. In the series layout the feature branch exists from intake, so the number is held from that moment.
- **Alternatives**: A reservation file on `main` (puts a commit on `main`, defeating the goal).

## D10. One place listing approved-but-unbuilt specs (FR-016, SC-008)

- **Decision**: A section in the Board status report (`board-status.yml`, rewritten daily): every `spec/*` branch whose `spec-meta.json` carries `approval` and whose final PR has not merged, with the branch name and, for abandoned ones, a mark.
- **Rationale**: Reuses an existing tracking surface, which the spec allows. Daily refresh meets SC-008.
- **Alternatives**: The Roadmap issue (owner-edited by hand); a new file on `main` (a commit on `main`).

## D11. Cleanup (FR-017, FR-018)

- **Decision**: In `cleanup.yml`, a draft PR closed unmerged in series layout deletes the draft branch and the feature branch and says so. A lifecycle issue closed with no merged final PR is "abandoned": the feature branch is kept, listed as abandoned in the D10 section, and the issue is told.
- **Rationale**: "Mark stalled, never destroy." The branch is the only record of the approved spec.
- **Alternatives**: Tagging the branch tip (extra ref to clean up).

## D12. Daily end-to-end schedule (FR-020)

- **Decision**: A pure function of the count of scheduled verifications that actually ran: `layout = index % 2`, `runner = (index // 2) % 2`. That gives four combinations in four runs, and each layout appears in any two consecutive runs. While the container leg is paused, the runner is fixed to default, the layout still alternates, and each run reports the dropped obligation. The index comes from the run history of that workflow filtered to completed scheduled runs. Calendar days do not count.
- **Rationale**: Replaces spec 054's day-by-day runner alternation as FR-020 states. It needs no extra runs.
- **Alternatives**: Calendar parity (a skipped day shifts the pattern); running all four daily (adds cost, forbidden).
- **Note**: The workflow file holding the daily run was not located in this run (not matched by name). The tasks stage must find it by searching for spec 054's alternation logic.

## D13. Final review: unchanged spec in legacy lifecycles

- **Decision**: For a lifecycle with no `layout`, the final review's spec comparison is the existing diff against `main`; the approval-point check is skipped. For `series`, the approval-point check runs.
- **Rationale**: SC-006 and US4.

## D14. Constitution amendment (FR-019)

- **Decision**: A separate human-merged PR amends the branch-conventions line to describe both layouts and moves its Sync Impact Report to `constitution-history.md`. The switch stays off in this repository until it merges.

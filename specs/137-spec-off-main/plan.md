# Implementation Plan: Keep a Feature's Spec Off Main Until the Feature Merges

**Branch**: `spec/137-spec-off-main` | **Date**: 2026-12-04 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `/specs/137-spec-off-main/spec.md`

## Summary

Add a second, opt-in **series layout**. Under it intake creates `spec/NNN-slug` from the default branch first and opens the draft spec PR (`spec-draft/NNN-slug`) with that branch as its base. Merging it approves the spec and starts plan, and `main` does not move. The final PR is the only PR into `main`.

Four mechanisms carry the change:

1. **A per-repository switch** (`WING_COMMANDER_SPEC_LAYOUT`, default `main`) read by the wrapper, passed to intake as a new optional input, and **recorded per lifecycle** in `spec-meta.json` as `layout`. Every later stage reads the recorded value, never the variable.
2. **A deterministic approval point** (`wc_approval_point.py`, run by a composite action in the plan wrapper path). It writes `approval` into `spec-meta.json`, names the spec by the SHA-256 of the approved `spec.md`, and the final review verifies it against GitHub's own record of the merged draft PR.
3. **Justifications** in `approval-justifications.json` next to `spec-meta.json`, each bound to the `spec.md` hash it covers.
4. **Visibility and hygiene**: numbering counts `spec/` branches, the Board status report lists approved-but-unbuilt specs with their branches, cleanup handles the closed-unmerged and abandoned cases, and the daily end-to-end run follows a four-day layout x runner-mode schedule.

Today's behaviour stays the default and is not removed. A lifecycle with no `layout` field is a legacy (`main`) lifecycle, which is how lifecycles already in flight finish unchanged (FR-013).

## Technical Context

**Language/Version**: GitHub Actions YAML, bash, Python 3 (stdlib only, as the existing `.github/scripts/*.py` gates)

**Primary Dependencies**: `gh` CLI, `git`, existing composite actions under `.github/actions/` (new one: `wing-commander-approval-point`)

**Storage**: Files in the repository (`spec-meta.json`, `approval-justifications.json`); the Board status issue body for the listing

**Testing**: Checked-in fixtures per failure branch plus `verify-*.py` gates registered in the gate registry (constitution VIII); run through `python .github/scripts/run-local-gates.py <name>`

**Target Platform**: GitHub Actions runners (default runner and container image)

**Project Type**: CI pipeline (workflows, composite actions, gate scripts)

**Performance Goals**: No added runs per day (FR-020); at most one extra `gh` read per final review

**Constraints**: Published contract compatibility (VII): inputs are only added, optional, with today's default. Stage workflows read no `vars.*` (the wrapper passes the switch in). Only a maintainer merges a spec PR (V). Workflow comments are byte-compared by gates.

**Scale/Scope**: About 15 workflow files and 11 gates name the draft prefix (spec's pointer). Most need only to accept a `spec/`-prefixed base, not change behaviour.

## Constitution Check

*GATE: passed before Phase 0; re-checked after Phase 1.*

| Principle | Assessment |
|---|---|
| I Guide | Built through the pipeline; this repo opts in on ship (FR-014). Pass. |
| II Model tiering | No new agent step, no model change. Pass. |
| III GitHub-native | Every new status (branch created, approval recorded, spec changed, approval unreadable, cleanup) posts to the lifecycle issue (FR-021). Pass. |
| IV Automation-first | Branch creation, approval recording and cleanup are automated; a manual merge on an unreadable approval point is reported. Pass. |
| V Security | Bot never merges a spec PR. The approval point is written by deterministic code, not an agent, and checked against GitHub's record (FR-009). Only trusted refs are checked out. The final-PR check uses data from the merged PR, not agent output. Pass. |
| VI Portability | Paths resolve relative to the project folder `P`; no repo names hardcoded. Pass. |
| VII Two interfaces | New inputs are optional with today's default (non-breaking). The switch lives in the wrapper. No new `vars.*` read in a stage workflow. Pass. |
| VIII Green check | Each new gate has a fixture per failure branch; the approval verifier fails loudly on unreadable input. Pass. |
| IX Deterministic judgment | The approval hash, GitHub comparison and cleared/open decision are code, not prompt. Pass. |
| X Bounded autonomy | The lifecycle merge gate's ten conditions are unchanged; an open approval finding is an open in-scope finding that already blocks "zero open findings". Pass. |
| Operational constraints | The branch-conventions line names "draft spec PRs to main" and must be amended (FR-019), a human-merged PR. The plan stage does not write it (see Complexity Tracking). |

**Post-design re-check**: unchanged. Nothing in Phase 1 widens the published surface beyond optional inputs and a new optional `spec-meta.json` field.

## Project Structure

### Documentation (this feature)

```text
specs/137-spec-off-main/
├── plan.md
├── research.md
├── data-model.md
├── quickstart.md
├── contracts/
│   └── approval-point.md
└── tasks.md             # tasks stage
```

### Source Code (repository root)

```text
.github/
├── workflows/
│   ├── intake.yml                      # input spec-layout; create spec/ branch first; PR base; number scan
│   ├── wing-commander-1-intake.yml     # pass WING_COMMANDER_SPEC_LAYOUT
│   ├── plan.yml                        # read spec from spec/ branch when layout=series; record approval point
│   ├── wing-commander-3-plan.yml       # accept base == spec/ prefix as well as main
│   ├── clarify.yml, tasks.yml,         # accept the series base where they test base/head prefixes
│   │   spec-pr-review.yml, watchdog.yml, pr-conversation.yml
│   ├── cleanup.yml / wing-commander-7-cleanup.yml   # closed-unmerged removes both branches; abandoned marks
│   ├── finalize.yml                    # final review: approval comparison step
│   └── board-status.yml                # "Approved, unbuilt specs" section
├── actions/
│   └── wing-commander-approval-point/  # record / verify / diff (shared logic has one home)
└── scripts/
    ├── wc_approval_point.py            # deterministic core
    ├── verify-approval-point.py        # gate + fixtures/approval-point/
    ├── verify-series-layout-wiring.py  # wrapper `if:` accepts both bases; intake PR base; layout recorded
    └── (existing verify-* gates naming the draft prefix: updated, not duplicated)
.specify/memory/constitution.md         # amendment PR (FR-019), human-merged
docs/reference.md, docs/setup.md        # new variable and layout
```

**Structure Decision**: Reuse the existing stage workflows. Put the new logic in one composite action backed by one script, so the plan wrapper path and finalize share it. No new stage.

## Complexity Tracking

| Violation | Why Needed | Simpler Alternative Rejected Because |
|---|---|---|
| The constitution amendment is outside `specs/137-*` | FR-019 requires it before the behaviour ships | The plan stage may only edit this spec directory, so tasks schedules it as a separate human-merged PR and the switch stays off until it merges |

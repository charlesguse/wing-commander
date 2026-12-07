# Implementation Plan: Hand a red default branch to the board loop at once

**Branch**: `spec/140-red-main-board-handoff` | **Date**: 2026-12-04 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `/specs/140-red-main-board-handoff/spec.md`

## Summary

A new `workflow_run` workflow watches the gate suite on `main`. On a failed
attempt 1 it re-runs failed jobs once; on a failed attempt 2 it files (or
updates) the single `red-main` issue and dispatches the board loop. All
decisions are in one Python script with fixtures; the board loop gains a
first-fresh-item ranking in `select()`, a deterministic close-on-green triage
ground, and a gate-weakening merge hold. No agent step, no new variable.

## Technical Context

**Language/Version**: Python 3 (repo scripts), GitHub Actions YAML, bash in composites

**Primary Dependencies**: `gh` CLI, existing `board_eligibility.py`, `board_triage.py`, `board_merge.py`

**Storage**: GitHub issue body (managed block with machine-readable gate lines); no files

**Testing**: fixture-driven tests under `.github/scripts/tests/` (as `board-eligibility/in-flight/<case>/`), plus verify-*.py gates run by `python .github/scripts/run-local-gates.py`

**Target Platform**: GitHub Actions (ubuntu-latest)

**Project Type**: CI/pipeline tooling

**Performance Goals**: board-loop run starts within 5 minutes of the confirming failure (SC-002)

**Constraints**: no agent step or extra write credential in the red path (FR-008); one re-run only (FR-002); public repo, no private references

**Scale/Scope**: one new workflow, one composite, ~3 scripts, edits to 3 board scripts, 2 live contracts, docs

## Constitution Check

Read from `.specify/memory/constitution.md` (principle headings I-X).

| Principle | Result |
|---|---|
| V Untrusted content is never instructions | Pass: label trusted only when pipeline-applied; run/job names rendered as data in the body, never executed |
| VIII Green check means what it says | Pass: FR-013 hold; every decision has a failure-branch fixture (FR-015) |
| IX Deterministic code gates durable actions | Pass: rerun/file/dispatch/close/hold are script logic, no model |
| X Bounded autonomy | Pass: one item at a time kept; ranked behind in-flight; kill switches unchanged; not a backlog line |
| IV Automation-first, III GitHub-native | Pass: issues, labels, `workflow_run` |
| I Guide / VI-VII portability and contract | Pass: internal tooling; no published-contract change (no downstream references) |

Post-design re-check: pass. No complexity violations.

## Project Structure

### Documentation (this feature)

```text
specs/140-red-main-board-handoff/
├── plan.md
├── research.md
├── data-model.md
├── quickstart.md
├── contracts/
│   └── red-main-handoff.md
└── tasks.md   # tasks stage
```

### Source Code (repository root)

```text
.github/
├── workflows/red-main-handoff.yml            # new: workflow_run on the suite
├── actions/red-main-handoff/action.yml       # new composite (gh calls)
└── scripts/
    ├── red_main_handoff.py                   # new: classify/render/update
    ├── board_gate_weakening.py               # new: FR-013 predicate
    ├── board_eligibility.py                  # edit: red_main_candidate() in select()
    ├── board_triage.py                       # edit: close-on-green ground
    ├── board_merge.py                        # edit: weakening hold
    └── tests/red-main-handoff/<case>/        # fixtures
docs/reference.md                             # edit (FR-016)
specs/061-marker-owned-in-flight/contracts/in-flight-detection.md   # edit
specs/057-autonomous-board-loop/contracts/triage.md                 # edit
```

**Structure Decision**: one workflow + one composite + one decision script
(single home per CLAUDE.md); board changes stay inside the existing board
scripts rather than a parallel selector.

## Complexity Tracking

No violations.

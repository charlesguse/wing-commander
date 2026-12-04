# Implementation Plan: Order the final-PR merge after finalize's last write

**Branch**: `spec/143-finalize-merge-ordering` | **Date**: 2026-12-04 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `/specs/143-finalize-merge-ordering/spec.md`

## Summary

auto-release.yml's poll merges the final PR once the issue carries `stage:review`, which finalize
writes before its metadata push. Close the race by making the harness also wait for the lifecycle
issue's current finalize run to complete successfully (FR-007), leaving finalize's step order alone.
The wrapper gains a `run-name` ending `(#<issue>)` so the harness can list the issue's runs; a pure
decision script maps run status, conclusion and labels to merge / wait / fail tokens; a new
execution-based gate proves the ordering; the 006 contract is amended to the shipped order.

## Technical Context

**Language/Version**: bash (GitHub Actions `run:` steps, `.github/actions/_shared/*.sh`), Python 3 for `verify-*.py` gates, jq

**Primary Dependencies**: `gh` CLI, existing `wc_shell_harness.py`

**Storage**: N/A

**Testing**: new `verify-auto-release-merge-waits-for-finalize-run.py` (executes the shipped poll step against a `gh` stub, with mutations); existing `verify-auto-release-gate-waits-for-stage.py` and `verify-auto-release-e2e-gate-decisions.py` stay green

**Target Platform**: GitHub Actions runners

**Project Type**: CI workflow / tooling

**Performance Goals**: merge within one poll interval (30 s) after the later of run completion and PR mergeable (SC-004)

**Constraints**: no new limit (reuse `GATE_BLOCKED_ALLOWANCE_SECONDS`); finalize.yml and the published contract unchanged; FR-008 existing verdicts unchanged

**Scale/Scope**: one workflow step, one wrapper line, one shared script, one gate, one contract edit, docs/reference.md check

## Constitution Check

| Principle | Result |
|-----------|--------|
| I Dogfood | Pass: built through the lifecycle |
| II Model tiering | N/A: no agent step added |
| III GitHub-native | Pass: verdicts name the run on the issue |
| IV Automation-first | Pass: removes a latent silent loss |
| V Security | Pass: no new token or permission; reads run metadata with the harness's existing credential |
| VI Portability | Pass: no hardcoded repo names |
| VII Two interfaces | Pass: `run-name` on the wrapper (instrument); `finalize.yml` untouched; script under `_shared/` |
| VIII Green check | Pass: gate executes the shipped step, every failure branch has a fixture + mutation |
| IX Deterministic judgment | Pass: decision is a pure script |
| X Bounded autonomy | Pass: touches the lifecycle merge only by making it stricter; no switch changed |

No violations; Complexity Tracking not needed. Re-checked after design: unchanged.

## Project Structure

### Documentation (this feature)

```text
specs/143-finalize-merge-ordering/
├── plan.md
├── research.md
├── data-model.md
├── quickstart.md
├── contracts/finalize-run-decision.md
└── tasks.md            # tasks stage
```

### Source Code (repository root)

```text
.github/
├── workflows/
│   ├── auto-release.yml                         # poll step: run lookup + decision at the spec/ merge branch
│   └── wing-commander-6-finalize.yml            # run-name ending (#<issue>)
├── actions/_shared/
│   └── auto-release-e2e-finalize-run-decision.sh   # new, pure
└── scripts/
    └── verify-auto-release-merge-waits-for-finalize-run.py   # new gate (+ registry entry)
docs/reference.md                                 # only if a listed signal/limit changes
specs/006-finalize-stage/contracts/finalize-workflow.md   # post-PR order amended (FR-007c)
```

**Structure Decision**: single repository, edits confined to the harness step, one wrapper, one shared script, one gate. The implement stage (not plan) edits files outside this spec directory.

## Complexity Tracking

None.

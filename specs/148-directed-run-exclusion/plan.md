# Implementation Plan: Directed Board-Loop Runs Honour Board Exclusion

**Branch**: `spec/148-directed-run-exclusion` | **Date**: 2026-12-04 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `/specs/148-directed-run-exclusion/spec.md`

## Summary

A directed board-loop run skips `select`, the only place `is_excluded()` is
consulted. Add one `directed-admission` job that applies the existing rule
(via a thin `board_eligibility.directed_admission()`) to directed triage,
review and readiness runs and stands them down without touching the issue;
keep prove exempt. Teach the prove step a new `excluded` outcome (via a
`directed-stand-down` artifact and the failed-admission job for
`unreadable`) so a stand-down never reads as proof. Add a per-stage table
and a gate that fails when an aimable stage takes no side.

## Technical Context

**Language/Version**: Python 3 (`.github/scripts`), GitHub Actions YAML, bash

**Primary Dependencies**: `board_eligibility.py`, `board_prove.py`, `board-loop.yml`, `gh` CLI

**Storage**: N/A (workflow artifact `directed-stand-down`; board item marker)

**Testing**: `verify-*.py` gates with checked-in fixtures, run by `run-local-gates.py`

**Target Platform**: GitHub Actions (ubuntu-latest)

**Project Type**: CI pipeline / tooling

**Performance Goals**: N/A

**Constraints**: ordinary runs unchanged (FR-007); one home for the rule (FR-001); workflow comments are load-bearing

**Scale/Scope**: one new job, one new function, one outcome row, one gate, contract and `docs/reference.md` edits

## Constitution Check

- I Guide: built through the pipeline. Pass.
- II Model tiering: no agent step added. Pass.
- III GitHub-native: stand-down visible in run summary and prove comment. Pass.
- IV Automation-first: the one manual step (remove `board:stalled`, re-dispatch) is stated in the proof comment. Pass.
- V Security: no new untrusted-content path; the issue is read as data by code. Pass.
- VII Two interfaces: only the consuming instrument (`board-loop.yml`) changes; no published input is renamed. Pass.
- VIII Green check: new gate has a fixture per failure branch; fails loudly on unreachable subject. Pass.
- IX Deterministic judgment: the exclusion decision and outcome are code, not shell or prompt. Pass.
- X Bounded autonomy: strengthens the rule that the loop never acts on excluded issues. Pass.

Post-design re-check: pass. No violations; Complexity Tracking not needed.

## Project Structure

### Documentation (this feature)

```text
specs/148-directed-run-exclusion/
├── plan.md
├── research.md
├── data-model.md
├── quickstart.md
├── contracts/directed-exclusion.md
└── tasks.md   # tasks stage
```

### Source Code (repository root)

```text
.github/scripts/board_eligibility.py        # directed_admission(), DIRECTED_EXCLUSION
.github/scripts/board_prove.py              # excluded outcome, directed_run_effect()
.github/scripts/verify-directed-run-exclusion.py   # new gate + fixtures
.github/scripts/verify-board-prove.py       # excluded cases
.github/workflows/board-loop.yml            # directed-admission job, stage gating, prove step
specs/060-self-redrive-concurrency/contracts/   # amended contracts
docs/reference.md                           # if it lists directed-run behaviour or outcomes
```

**Structure Decision**: extend the two existing helper modules and one
workflow; add one gate registered in the gate registry. No new directories.

## Complexity Tracking

None.

# Implementation Plan: Lifecycle review gate on the shared reviewer's memory

**Branch**: `spec/151-gate-shared-reviewer-memory` | **Date**: 2026-12-25 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `/specs/151-gate-shared-reviewer-memory/spec.md`

## Summary

Move the lifecycle review gate (`lifecycle-review-gate.yml`) from its own
title-and-file finding fingerprint and its own round records onto the shared
reviewer (spec 127: `wc_shared_review.py`, `shared-pr-reviewer.yml`). The
shared reviewer's `final` kind becomes runnable (FR-001) with a purpose
question over every functional requirement of the approved spec (FR-003,
FR-004), a `clean` rule of "purpose upheld and no open in-scope finding"
(FR-005), a deterministic approval-point finding (FR-014), checking-job-only
dismissal (FR-006), a fixed 5-round budget that counts pre-move gate rounds
(FR-010, FR-011), pause refusal in `prepare` (FR-016), and the shared model
and turn variables (FR-017). `wc_convergence` stays the single home of the
not-converging rules and reads the shared records (FR-008). The gate's old
identity/convergence code is deleted and a gate fails if it reappears
(FR-009). The verdict order is corrected for every kind (FR-015).

## Technical Context

**Language/Version**: Python 3 (stdlib only, run with `-I`), Bash, GitHub Actions YAML, jq

**Primary Dependencies**: `gh` CLI, existing helpers `wc_shared_review.py`, `wc_convergence.py`, `wc_approval_point.py`, `wc_review_finding_fingerprint.py` (to be removed from the gate's path), composite actions under `.github/actions/`

**Storage**: PR comments carrying the `wing-commander-shared-review-round` marker plus per-head run artifacts (`shared-review-<sha>`); no new store

**Testing**: pytest-style unit tests under `.github/scripts/tests/`, `verify-*.py` gates run by `python .github/scripts/run-local-gates.py <name>`, seeded replay fixtures

**Target Platform**: GitHub Actions (ubuntu runners), public repository

**Project Type**: CI pipeline / workflow tooling

**Performance Goals**: N/A. Cost: two agent jobs per round, at most 5 rounds per final PR

**Constraints**: Untrusted PR content is data (constitution V); durable-action judgments are deterministic code (IX); workflow comments are byte-compared by gates; shared logic has one home; no private downstream names

**Scale/Scope**: ~25 final PRs/month; touches 1 workflow, 2 core scripts, 2-3 gates, docs, 5 prior contracts

## Constitution Check

*GATE: passes before Phase 0; re-checked after Phase 1.*

- I Guide / single home: old identity code removed, not duplicated; a gate enforces it (FR-009, SC-005). PASS.
- II Cost tiering: Sonnet, 40 turns per agent, shared variables; budget fixed at 5. PASS.
- III GitHub-native: records stay PR comments and artifacts. PASS.
- IV Automation-first: no new manual step; auto-merge stays off (FR-012). PASS.
- V Untrusted content: PR description is only the author's claim; purpose source is the approved spec recovered from GitHub's merge record; requester dismissals refused. PASS.
- VIII Green check means what it says: `clean` needs a recovered purpose source and the gate suite result is recorded; missing code run is `incomplete`. PASS.
- IX Deterministic judgment: approval-point finding, budget, pause refusal, verdict computation and deferral rule live in code; agents only propose. PASS.
- X Bounded autonomy: the `final` round is the gate's own round; no amendment (spec Assumptions). PASS.
- Operational constraints: docs/reference.md updated (FR-013). PASS.

No violations; Complexity Tracking is empty. Post-design re-check: unchanged, PASS.

## Project Structure

### Documentation (this feature)

```text
specs/151-gate-shared-reviewer-memory/
├── plan.md
├── research.md
├── data-model.md
├── quickstart.md
├── contracts/
│   └── final-round.md
└── tasks.md             # tasks stage
```

### Source Code (repository root)

```text
.github/
├── workflows/
│   ├── lifecycle-review-gate.yml          # select/review/disposition/report: dispatch shared reviewer, read its records
│   ├── shared-pr-reviewer.yml             # final kind runnable; prepare refusals
│   └── wing-commander-shared-pr-reviewer.yml
├── scripts/
│   ├── wc_shared_review.py                # RUNNABLE_KINDS, FINAL_BUDGET, purpose question, verdict order, deferrals
│   ├── wc_convergence.py                  # reads shared records; diff size/fp on final records
│   ├── wc_approval_point.py               # source of the deterministic finding
│   ├── verify-lifecycle-gate-single-memory.py   # new: no old identity/convergence path
│   └── tests/                             # replay, verdict order, budget, pause, dismissals
docs/reference.md, docs/setup.md
specs/062-…, 116-…, 127-…, 137-… contracts   # amended per FR-009, FR-014, FR-017
```

**Structure Decision**: Extend existing scripts and workflows; add one new `verify-*.py` gate for the single-home rule.

## Complexity Tracking

None.

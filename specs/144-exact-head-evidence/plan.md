# Implementation Plan: Readiness and the Merge Audit Read Only Evidence for the Exact Head

**Branch**: `spec/144-exact-head-evidence` | **Date**: 2026-12-04 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `/specs/144-exact-head-evidence/spec.md`

## Summary

One rule across four defects (#1473, #1459, #1471, #1495): a readiness
verdict or audit condition counts only evidence recorded for the exact head
judged. Approach: (1) add a reviewed-head comparison to
`board_readiness.evaluate_from_snapshot` using the existing
`last_converged_review_head`, routing a mismatch back to review at round + 1;
(2) make the shared `_gate_suite_green` pass over SKIPPED `lint` aggregates
and read the rest per-run, so every caller benefits; (3) add a pre-review
round-budget check in board-loop.yml's review job as a hard cap, exempting
directed reviews; (4) make the marker builder carry an unresolved durable
`nr_*` record forward and record any resolution with actor and head. See
[research.md](research.md) for decisions D1–D8.

## Technical Context

**Language/Version**: Python 3 (stdlib only) for `.github/scripts`; GitHub Actions YAML with bash steps

**Primary Dependencies**: `gh` CLI in workflows; existing modules `board_readiness`, `board_item_marker`, `board_eligibility`, `wc_merge_evidence`, `lifecycle_readiness`, `lifecycle_merge_preconditions`

**Storage**: Hidden markers in issue/PR comments (`board_item_marker`); no new store

**Testing**: `verify-*.py` gate scripts with JSON fixtures under `.github/scripts/fixtures/`; run via `python .github/scripts/run-local-gates.py <name>`

**Target Platform**: GitHub Actions (ubuntu runners)

**Project Type**: Workflow and gate tooling in a repository

**Performance Goals**: N/A (no added API calls beyond one reviewed-head read already made by the audit)

**Constraints**: Do not change lint-workflows.yml (FR-005); one home for shared logic; workflow comments are load-bearing (re-run the suite); public repo (no private names)

**Scale/Scope**: ~6 scripts, 1 workflow job, 1 live contract, docs/reference.md, fixtures

## Constitution Check

*Gate: pass before Phase 0; re-checked after Phase 1.*

- I Guide / III GitHub-native: no new interaction surface; hold clearing reuses `board:stalled` removal (D5). Pass.
- II Cost: no model-tier change; the budget check *reduces* spend. Pass.
- IV Automation-first, X Bounded autonomy: the hard cap bounds the loop. Pass.
- V Security: person identity from the label-event actor, never comment text. Pass.
- VIII A green check means what it says: SKIPPED no longer reads green. This feature is the principle's application. Pass.
- IX Deterministic code gates durable actions: comparisons live in pure Python, not shell prose. Pass.
- Governance: no amendment. Amends live contract resume-recovery.md clause 0.5a (a contract, not the constitution). Pass.

No violations; Complexity Tracking not needed. Post-design re-check: unchanged, pass.

## Project Structure

### Documentation (this feature)

```text
specs/144-exact-head-evidence/
├── plan.md
├── research.md
├── data-model.md
├── quickstart.md
├── contracts/
│   └── exact-head-evidence.md
└── tasks.md             # tasks stage
```

### Source Code (repository root)

```text
.github/scripts/
├── board_readiness.py                 # reviewed_head condition; _gate_suite_green
├── board_item_marker.py               # carry/resolution of nr_* in marker builder
├── board_eligibility.py               # clause 0.5a fresh budget
├── wc_merge_evidence.py               # audit review condition on last_head
├── lifecycle_readiness.py / lifecycle_merge_preconditions.py  # consume the shared reader (tests only)
├── verify-board-readiness.py, verify-lifecycle-merge-preconditions.py,
│   verify-merge-evidence.py, verify-board-loop-resume-gating.py   # new cases
└── fixtures/                          # new fixtures per defect
.github/workflows/board-loop.yml       # pre-review budget check; readiness routing
specs/100-stalled-item-re-admission/contracts/resume-recovery.md   # clause 0.5a
docs/reference.md                      # readiness, round budget, audit entries
```

**Structure Decision**: Edit existing single-home modules; no new module.
(Note: the stage constraint limits this run to `specs/144-*`; the source
edits above are for the implement stage.)

## Complexity Tracking

None.

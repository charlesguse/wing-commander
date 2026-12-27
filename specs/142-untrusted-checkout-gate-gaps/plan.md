# Implementation Plan: Close the untrusted-checkout gate's fail-open gaps

**Branch**: `spec/142-untrusted-checkout-gate-gaps` | **Date**: 2026-12-04 | **Spec**: [spec.md](spec.md)
**Issue**: #1316

## Summary

Rewrite the tree-tracking core of Gate 178
(`.github/scripts/verify-untrusted-checkout-local-uses.py`) so that:

1. a placement taints every tree at or below its path, and trust returns only
   through the two restoring means of FR-003 (research D2, D3);
2. a `run:` step is parsed by a small shell-command scanner that yields every
   placement in order, tracking `cd`/`pushd`/`popd`, `git -C`,
   `working-directory`, `env:` literals and workspace spellings (D4, D5, D6);
3. local composites are walked at the call point against the calling job's
   trees, reading from the checked-in tree (D7);
4. the repo-only register is validated (D8);
5. the self-test gains one case per new failure branch, the contract, the
   docstring and `docs/reference.md` are updated, and `--audit` lists the
   composites walked (D9).

No stage workflow input, secret or output changes. Only the gate script, its
contract, `docs/reference.md`, and any workflow job the tightened gate flags
(FR-013) are touched.

## Technical Context

**Language/Version**: Python 3 (stdlib + PyYAML, as the gate already uses)
**Storage**: n/a (reads workflow and composite YAML, the register JSON)
**Testing**: the gate's `--self-test` (fixture workflows in temp dirs plus the
real-tree mutations), run via `python .github/scripts/run-local-gates.py <name>`
**Target Platform**: CI (lint-workflows.yml) and local sessions
**Project Type**: single repository tooling (gate script)
**Performance Goals**: whole-repo scan stays in seconds
**Constraints**: fail closed; no waiver or exemption added (SC-002);
no new dependency; no change to the published contract
**Scale/Scope**: ~one script (~545 lines today), one contract file, one docs
entry, workflows as flagged

No NEEDS CLARIFICATION remain; the spec records clarification answers inline.

## Constitution Check

| Principle | Outcome |
|---|---|
| I Guide | PASS — tightens the repo's own gate on its own workflows. |
| II Cost tiering | PASS — no model or spend change. |
| III GitHub-native | PASS — no new surface. |
| IV Automation-first | PASS — deterministic gate. |
| V Security (non-negotiable) | PASS — strengthens the untrusted-content boundary; fails closed on every unreadable form. |
| VI Portability | PASS — no consumer artifact touched. |
| VII Two interfaces | PASS — published contract unchanged (FR-013, Assumptions). |
| VIII Green check means what it says | PASS — closes four silent fail-open gaps; SC-004 requires each rule to be pinned by a failing self-test case. |
| IX Judgment in deterministic code | PASS — all decisions are code, none an agent's. |
| X Bounded autonomy | PASS — flagged jobs that would need a published-contract change go to the owner (FR-013). |

Post-design re-check: unchanged. No violations; Complexity Tracking empty.

## Project Structure

```text
specs/142-untrusted-checkout-gate-gaps/
  spec.md plan.md research.md data-model.md quickstart.md
  contracts/gate-changes.md      # delta to the spec 132 live contract
.github/scripts/verify-untrusted-checkout-local-uses.py   # rewrite of core
specs/132-workflow-trigger-security/contracts/untrusted-checkout-gate.md  # live contract, updated at implement
docs/reference.md                                          # Gate 178 entry
```

Implement-stage edits outside this spec directory are the gate script, the
spec 132 contract and `docs/reference.md` (FR-014), plus workflows flagged
under FR-013.

## Phases

- **Phase 0** — research.md: decisions D1–D10.
- **Phase 1** — data-model.md, contracts/gate-changes.md, quickstart.md.
- **FR-013 report (required of the plan stage)** — see research.md "Rollout
  survey". This run could not execute the gate (no interpreter permission), so
  the exact flagged count could not be measured. A static survey is recorded
  there and the first implement task must run the tightened gate with
  `--audit` and record the number and each job on the lifecycle issue before
  any workflow edit.

## Complexity Tracking

None.

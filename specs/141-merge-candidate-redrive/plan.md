# Implementation Plan: After Each Merge, Re-drive One Run and Record It as a Candidate Proof

**Branch**: `spec/141-merge-candidate-redrive` | **Date**: 2026-12-04 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `specs/141-merge-candidate-redrive/spec.md`

## Summary

Add a per-merge workflow, `wing-commander-merge-redrive.yml`, that fires on a push to the default branch. For a merged pull request that needs a run (`board_prove.actions_only`), it narrows the reaching wrappers to a dispatchable set, picks one with `board_prove.redrive_target`, dispatches it through the existing `wing-commander-dispatch-and-wait` composite, and posts one candidate record or one set-apart notice on the merged PR. It never claims a proof. A new module, `merge_redrive.py`, is the one home for the decision logic: which mechanism drives a merge, the narrowing, the idempotency check, the comment bodies and the outcome classing. The proof list (`wc_proof_list.py`) and Board status (`wc_board_status.py`) read the markers it leaves and show a per-entry attempt status (candidate / set apart / none) and unconfirmed candidates. The daily proof-list build stays read-only (spec 124 FR-014/015).

## Technical Context

**Language/Version**: Python 3 (stdlib plus PyYAML, as `board_prove.py`), GitHub Actions YAML, bash

**Primary Dependencies**: `board_prove.py` (reused, not copied), `wing-commander-dispatch-and-wait` and `wing-commander-watch-guard` composites, `gh` CLI

**Storage**: none; state lives in PR comments (hidden markers) and workflow runs

**Testing**: checked-in fixtures plus a `verify-merge-redrive.py` gate, run through `run-local-gates.py`; extensions to `verify-proof-list.py`

**Target Platform**: GitHub Actions (ubuntu-latest)

**Project Type**: repository tooling (workflow, composite-free scripts, gates)

**Performance Goals**: the wait for the dispatched run is bounded (see research D5)

**Constraints**: no agent (FR-015); write permission only on the one dispatch-and-record job (FR-016); acts only on the default branch (FR-013); kill switch `WING_COMMANDER_MERGE_REDRIVE_PAUSED` (FR-014); comments post with `GITHUB_TOKEN` so they start no pipeline run (FR-010)

**Scale/Scope**: about 100 merges a month; at most one dispatch per merge

## Constitution Check

*Gate: passes before research and after design.*

| Principle | Outcome |
|-----------|---------|
| I Guide | Pass: the step is documented in `docs/reference.md` (FR-018). |
| II Cost tiering | Pass: no agent, and agent-bearing wrappers are never dispatched (FR-006). |
| III GitHub-native | Pass: PR comments and Actions only. |
| IV Automation-first | Pass: the step removes a manual re-drive. |
| V Untrusted content | Pass: comments are bot-authored with `GITHUB_TOKEN`; PR text is never executed or read as instructions; the comment body is built from run metadata only. |
| VI Portability | Pass: repo-only instrument, no new input to published workflows. |
| VII Two interfaces | Pass: consuming instrument; the published `workflow_call` contract does not change. |
| VIII Green means what it says | Pass: a set-apart outcome is posted, never a silent skip; a gate fails when a copy of the shared rules reappears. |
| IX Deterministic judgment | Pass: every decision is code in `merge_redrive.py`. |
| X Bounded autonomy | Pass: candidate only, one dispatch per merge, kill switch, no durable action beyond a comment and a run. |

No violations; Complexity Tracking is empty.

## Project Structure

### Documentation (this feature)

```text
specs/141-merge-candidate-redrive/
├── plan.md
├── research.md
├── data-model.md
├── quickstart.md
├── contracts/
│   ├── merge-redrive-step.md
│   └── record-markers.md
└── tasks.md             # tasks stage
```

### Source Code (repository root)

```text
.github/
├── workflows/wing-commander-merge-redrive.yml        # new: push to default branch
├── scripts/
│   ├── merge_redrive.py                              # new: the one home for the rules
│   ├── verify-merge-redrive.py                       # new gate (single-home + fixtures)
│   ├── tests/merge-redrive/*.json                    # new fixtures (SC-007)
│   ├── board_prove.py                                # edit: who-drives rule, new reasons
│   ├── wc_proof_list.py                              # edit: attempt status, counts, names-only form
│   ├── wc_board_status.py                            # edit: unconfirmed-candidate list
│   └── verify-proof-list.py                          # edit: attempt-status cases
specs/124-merge-proof-list/contracts/proof-list-report.md  # edit: live contract (FR-011)
docs/reference.md                                     # edit (FR-018)
```

**Structure Decision**: one new workflow with one write job, one new script module holding all decisions, existing modules extended only to read the new markers. The wrapper in `board_prove.py` keeps the shared board-loop rules; `merge_redrive.py` imports them.

## Complexity Tracking

None.

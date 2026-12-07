# Implementation Plan: Backlog Line Recovery

**Branch**: `spec/139-backlog-line-recovery` | **Date**: 2026-12-04 | **Spec**: [spec.md](spec.md)

## Summary

The board loop gets one rule for a backlog line it did not just work. The loop acts on a line only when its newest loop-authored marker names the line, and, for any state change, only after a live read of the PR that marker records. The rule is `decide_line_item()` in `board_backlog_lines.py`, extended with PR states and active runs as inputs. It handles four cases. A line claimed outside the loop is reported and never touched. A closed-unmerged PR releases the line for fresh triage. A merged PR ticks a held, awaiting, handed-over, merged/prove or active-step line after the fact, with one directed recovery proof run. A held line with no recorded PR is reported. Holds now record their PR on the held-step marker. `board_backlog_edit.py --op release` is extended to free outside-claimed and stalled in-progress lines. See [research.md](research.md).

## Technical Context

**Language/Version**: Python 3 (stdlib), Bash and jq in GitHub Actions workflows
**Primary Dependencies**: `gh` CLI, existing `board_item_marker`, `board_backlog_edit`, `board_eligibility`
**Storage**: The backlog issue body, plus loop marker comments
**Testing**: `verify-board-backlog-lines.py` (extended with the decision-table fixtures); the full local gate suite
**Target Platform**: GitHub Actions
**Project Type**: CI pipeline scripts
**Performance Goals**: N/A
**Constraints**: The rule has a single home. Every backlog edit goes through the helper. No closing keywords.
**Scale/Scope**: About 4 files touched: `board_backlog_lines.py`, `board_backlog_edit.py`, `board_item_marker.py` and `board-loop.yml`. Also the spec 121 contract, the Board status renderer, and `docs/reference.md` if it lists these behaviours.

## Constitution Check

Checked against `.specify/memory/constitution.md`:
- **IV Automation-first, VIII a green check means what it says**: PASS. The decision-table fixture gate fails on a missing cell.
- **IX Judgment that gates a durable action is deterministic**: PASS. The rule is pure code; no model judgment gates any release or tick.
- **X Bounded autonomy**: PASS. The change narrows when the loop acts. No amendment is needed (spec Assumptions).
- **V Security**: PASS. Only loop-authored markers count; a session's free text is never evidence.
- **III GitHub-native**: PASS. Evidence is comments, markers and PR state.
- **I, II, VI, VII**: not affected. The change adds no model tier, no consumer artifact and no published contract break.

Post-design re-check: PASS, with no violations, so Complexity Tracking is empty.

## Project Structure

```text
specs/139-backlog-line-recovery/
├── plan.md  research.md  data-model.md  quickstart.md
└── contracts/line-recovery.md

.github/scripts/board_backlog_lines.py     # decide_line_item(), hold_for_keywords() records PR
.github/scripts/board_backlog_edit.py      # release op amended
.github/scripts/board_item_marker.py       # `recovered` let-go step
.github/scripts/verify-board-backlog-lines.py  # decision-table fixtures, single-home check
.github/workflows/board-loop.yml           # reads pr_states/active_runs; executes recover[]
specs/121-board-backlog-line-items/contracts/backlog-lines.md  # release amendment
```

**Structure Decision**: No new module. The rule stays in the existing home, and the workflow only gathers inputs and executes actions.

## Complexity Tracking

None.

# Implementation Plan: Board loop asks one owner decision on the backlog

**Branch**: `spec/149-one-decision-backlog-route` | **Date**: 2026-12-04 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `specs/149-one-decision-backlog-route/spec.md`

## Summary

Add a "fix, but needs one decision" route for Maintenance backlog lines. The route
agent drafts every option; the deterministic backstop vets each draft; the loop
posts one question on #889 (rendered by the existing spec 130 renderer), marks the
line `asked`, and later binds a maintainer's first qualifying answer to the line
(`answered`, `bl-` id kept) and fixes it. Selection, hold/release, withdrawal,
final-diff check and Board status are extended as in [research.md](research.md).

## Technical Context

**Language/Version**: Python 3 (stdlib only) for `.github/scripts`; GitHub Actions YAML

**Primary Dependencies**: existing `board_backlog_lines.py`, `board_backlog_edit.py`, `board_route_backstop.py`, `wc_message_parts.py`, `board-loop.yml`, `board-status.yml`

**Storage**: #889 body annotations plus App-authored comments (question, line marker, withdrawn, not-taken)

**Testing**: `verify-*.py` gates with fixture corpora; `python .github/scripts/run-local-gates.py <name>`

**Target Platform**: GitHub Actions runners

**Project Type**: CI/pipeline tooling

**Performance Goals**: N/A

**Constraints**: stdlib only; shared logic in one home (composite or script); untrusted text fenced; #889 edits only via `board_backlog_edit.py`

**Scale/Scope**: one question per line; a handful of lines per week

## Constitution Check

| Principle | Result |
|---|---|
| I Guide | Pass: the repo uses its own board loop. |
| II Model tiering | Pass: no new model call tier; the route agent drafts options within its existing run. |
| III GitHub-native | Pass: question and answer are #889 comments. |
| IV Automation-first | Pass. |
| V Untrusted content | Pass: answers parsed as data; Custom line fenced; maintainer-only author check. |
| VI Portability | Pass: no consumer artifacts touched. |
| VII Contracts | Pass, with note: amends live spec 121 `backlog-lines.md` (internal contract, same change). No published contract widened. |
| VIII Green means green | Pass: new gates fail on drift (see quickstart). |
| IX Deterministic gating | Pass: per-option and final-diff vetting in `board_route_backstop.py`. |
| X Bounded autonomy | Pass by the spec's Background argument; issues-first, switches and line holds unchanged. |

Post-design re-check: unchanged, no violations. Complexity Tracking: none.

## Project Structure

```text
specs/149-one-decision-backlog-route/
├── plan.md  research.md  data-model.md  quickstart.md
└── contracts/one-decision-route.md

.github/scripts/
├── board_backlog_lines.py        # states asked/answered, select_line, hold/release
├── board_route_backstop.py       # fix-one-decision category, per-option vetting
├── board_decision_answer.py      # NEW: pure answer parser
├── wc_message_parts.py           # reuse; add line identifier part only
├── verify-board-backlog-lines.py # fixtures: kept/removed ids, hold/release
├── verify-board-route-backstop.py
├── verify-board-decision-answer.py  # NEW gate
└── fixtures/one-decision/sc001/corpus.json  # NEW replay corpus
.github/workflows/board-loop.yml, board-status.yml  # wiring
specs/121-board-backlog-line-items/contracts/backlog-lines.md  # amended
docs/reference.md  # new switch-free behaviour noted if required
```

**Structure Decision**: extend the existing board scripts; one new pure module and
one new gate. No new composite is needed because the logic lives in scripts the
workflow already calls.

## Phases

- **Phase 0**: [research.md](research.md).
- **Phase 1**: [data-model.md](data-model.md), [contracts/one-decision-route.md](contracts/one-decision-route.md), [quickstart.md](quickstart.md).

# Implementation Plan: Feature Health Diagnosis

**Branch**: `spec/152-feature-health-diagnosis` | **Date**: 2026-12-25 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `/specs/152-feature-health-diagnosis/spec.md`

## Summary

Once feature health (spec 126) has called a feature out in two consecutive daily builds, or one of its three builders has gone stale, one bounded read-only diagnosis gathers the evidence with deterministic code and posts one record per episode as a Board status comment. The record has one Maintenance backlog line, except for the board loop. One Sonnet agent step per UTC day (at most 5 features, 8 turns) proposes a likely cause. Its output is validated and made inert. Episodes are kept in a durable JSON file, and the proof that a record was posted is kept apart from it. A separate job comments on the Roadmap issue when Board status stops being rewritten. See [research.md](research.md) for the decisions.

## Technical Context

**Language/Version**: Python 3 (stdlib only, like `wc_feature_health.py`); GitHub Actions YAML

**Primary Dependencies**: `gh` CLI, `claude-code-action` (agent step only), the existing `wing-commander-watch-guard` composite, `board_backlog_edit.py`, `wc_feature_health.py`

**Storage**: `episodes.json` on the metrics branch; hidden markers in Board status comments (record proof, agent-day proof); workflow artifact `diagnosis-status.json`

**Testing**: fixture-driven `verify-feature-diagnosis.py` (SC-001 to SC-010), unit checks in the gate suite via `run-local-gates.py`

**Target Platform**: GitHub Actions on ubuntu-latest

**Project Type**: consuming instrument: workflow plus scripts (no change to the published `workflow_call` contract)

**Performance Goals**: one run a day; the `gather` job fits a 15-minute limit by listing only the due features' workflows

**Constraints**: no durable write beyond FR-010's list; agent job holds no write token and no web tools; Sonnet tier; at most one agent invocation per UTC day

**Scale/Scope**: about 20 registry features, at most a handful due a day

## Constitution Check

| Principle | Result |
|---|---|
| I Guide | Pass: repo uses its own instruments on itself |
| II Cost-conscious tiering | Pass: Sonnet, 8-turn budget, once per UTC day, cap of 5 features, declared in `docs/reference.md` |
| III GitHub-native | Pass: comments, markers, issue lines |
| IV Automation-first | Pass: scheduled |
| V Untrusted content | Pass: agent inputs framed untrusted, no write token or web tools, strict JSON validation, inert text (FR-005) |
| VI Portability | Pass: consumes only this repository's own artifacts |
| VII Two interfaces | Pass: consuming instrument; published contract unchanged |
| VIII Green means it says | Pass: unreadable items are named, never a partial read presented as complete; a skip is shown in the Board status block |
| IX Deterministic gating | Pass: due, episode, cap, writes and validation are code |
| X Bounded autonomy | Pass: observes only, never acts on the proposed cause |

No violations; Complexity Tracking is empty. Re-check after design: still pass. The one flagged change is that spec 126's 2026-11-22 "file nothing" decision is revisited, which is the owner's approval of this spec (already merged, PR #1656).

## Project Structure

### Documentation

```text
specs/152-feature-health-diagnosis/
├── plan.md
├── research.md
├── data-model.md
├── quickstart.md
├── contracts/diagnosis-record.md
└── tasks.md   # tasks stage
```

### Source Code

```text
.github/workflows/wing-commander-feature-diagnosis.yml   # new: gather, agent, post, staleness jobs
.github/scripts/wc_feature_diagnosis.py                  # new
.github/scripts/verify-feature-diagnosis.py              # new gate
.github/scripts/fixtures/feature-diagnosis/              # new fixtures
.github/scripts/wc_board_status.py                       # diagnosis block; stale-report row if not on main
.github/scripts/feature-health-registry.json             # per-entry "records" read location
.github/scripts/run-local-gates.py, lint-workflows.yml   # wire the gate
docs/reference.md                                        # FR-014
```

**Structure Decision**: one script, one workflow, one gate, following the feature-health layout.

## Parameters set by this plan

- Agent model `claude-sonnet-5-5`, `--max-turns 8`, cap of 5 features a day.
- Kill switch `WING_COMMANDER_FEATURE_DIAGNOSIS_PAUSED` (owner creates it).
- Diagnosis schedule `53 7 * * *` (after feature health's `29 6`). Staleness schedule `47 17 * * *`.

## Complexity Tracking

None.

# Implementation Plan: Resolve runbook-covered code-scanning alerts

**Branch**: `spec/150-runbook-alert-resolution` | **Date**: 2026-12-11 | **Spec**: [spec.md](spec.md)

**Layer**: Consuming instrument (Principle VII). Nothing here touches the `workflow_call` stage surface or `.github/actions/**` inputs/outputs that adopters pin.

## Summary

Two deliveries, in the order the spec's Assumptions require:

1. **Deterministic layer** (extends spec 138). The register gains an optional `location` (`file`, optional `job`, optional `step`). `wc_decided_alert_register.py` validates it and detects overlap; a new resolver maps an alert's `(path, start_line)` to its enclosing job and step by parsing the workflow YAML (never by line number alone), so a match survives a line move. Preconditions and dismissal become per-entry (FR-003a), the verdicts file is keyed by entry `id` instead of `rule_id`. Four register entries are proposed, one per runbook case, each in its own owner-merged PR with its own precondition script, failing fixture and owner-approved note.
2. **Agent layer** (new workflow `propose-alert-resolutions.yml`). Six jobs with split credentials: `read` (alerts → classes) → `select` (settled/open-proposal skip, order, cap) → `agent` (one call per class, matrix of at most 10, no GitHub write token) → `precondition` (credential-free, runs a proposed entry's precondition on the proposal's tree) → `publish` (no agent, no model credential, opens draft PRs, validates output as data) → `record` (updates the settled-class artifact). A new `alert_class.py` is the one home of class derivation, fingerprints, ordering and the settled record; `alert_proposal.py` is the one home of the proposal shape and its refusals.

## Technical Context

**Language/Version**: Python 3 stdlib only (the repository's `.github/scripts/` style), GitHub Actions YAML, `ruamel`-free YAML reading (see research R2).

**Primary Dependencies**: `gh` CLI, `actions/checkout`, `actions/upload-artifact`/`download-artifact`, `anthropics/claude-code-action` via the repo's existing agent composites (`wing-commander-turn-ceiling`, `_shared/scoped-app-token`, `wing-commander-metrics-summary`, `wing-commander-watch-guard`).

**Storage**: Files only: `.github/decided-alert-classes.json` (register), `alert-settled-classes` run-to-run artifact (settled-class record), published runbook `docs/alerts-runbook.md`.

**Testing**: `test_*.py` unit tests beside each script, fixtures under `.github/scripts/fixtures/`, one `verify-*.py` gate per workflow shape (as `verify-dismiss-decided-alerts.py`), registered in the gate registry (Principle VIII; `run-local-gates.py`).

**Target Platform**: GitHub-hosted `ubuntu-latest` runners.

**Project Type**: CI automation (workflows + scripts + docs).

**Performance Goals**: Daily run, `timeout-minutes` 20 for deterministic jobs, 45 for the agent matrix leg.

**Constraints**: 40 turns per class (hard stop 2.5×40 through `wing-commander-turn-ceiling`), at most 10 classes per run; model `claude-sonnet-5-5` default, `claude-opus-5-5` via `WING_COMMANDER_ALERT_AGENT_MODEL=claude-opus-5-5` opt-in; no alert number in any agent-layer output or artifact.

**Scale/Scope**: Bursts of 44–54 alerts, mostly one rule; a handful of classes.

## Constitution Check

| Principle | Result |
|---|---|
| I Guide | Pass. Built through the pipeline. |
| II Model tiering | Pass. Implementation tier (Sonnet default, Opus opt-in by variable), explicit model and `--max-turns` on the agent step. No amendment. |
| III GitHub-native | Pass. Proposals are draft PRs only; no external channel. |
| IV Automation-first | Pass. Owner steps: approve each entry/note, merge register PRs, set variables (reported). |
| V Security | Pass with care. Untrusted alert text reaches only the agent job, which holds no write token and no secret but the model credential; publisher reads output as data; no fork/PR event; agent never writes `.claude/`; rules files and `.github/workflows/` edits refused (FR-011). |
| VI Portability | Pass. Nothing hard-coded to a repo name; uses `github.repository`. |
| VII Two interfaces | Pass. Consuming instrument only; no published-surface change. Stage-style `vars.*` reads occur in the wrapper-level workflow, which is allowed. |
| VIII Green check | Pass by plan: one gate per new workflow plus a fixture per failure branch (FR-006, FR-016); gates registered. |
| IX Deterministic judgment | Pass. Classing, fingerprints, settle/skip/cap order, shape validation, precondition verdict and publish decision are code; the agent only proposes. |
| X Bounded autonomy | Pass. Register PRs stay refused by both merge paths (no change to that refusal); this feature adds no merge path. |

Post-design re-check: unchanged. One tension recorded in research R3 (the reader needs `contents: read` to check out main; it holds no write scope and no secret).

## Project Structure

### Documentation

```text
specs/150-runbook-alert-resolution/
├── plan.md
├── research.md
├── data-model.md
├── quickstart.md
└── contracts/
    ├── register-location.md     # register `location` field + verdicts-by-id
    └── agent-layer.md           # jobs, handoffs, proposal shape, settled record
```

### Source Code

```text
.github/
├── decided-alert-classes.json                 # +4 entries (separate owner-merged PRs)
├── workflows/
│   ├── dismiss-decided-alerts.yml             # per-entry verdicts; location-unmatched count
│   └── propose-alert-resolutions.yml          # NEW: read/select/agent/precondition/publish/record
├── scripts/
│   ├── wc_decided_alert_register.py           # +location validation, overlap, verdicts by entry id
│   ├── wc_alert_location.py                   # NEW: alert -> (file, job, step) resolver, match
│   ├── dismiss_decided_alerts.py              # match by location; per-entry failure (FR-003a)
│   ├── decided_alert_preconditions.py         # verdict per entry id
│   ├── alert_class.py                         # NEW: classes, fingerprint, order, cap, settled record
│   ├── alert_proposal.py                      # NEW: proposal shape, refusals, PR body (no numbers)
│   ├── alert_proposals_read.py / _select.py / _publish.py / _record.py   # NEW job entry points
│   ├── preconditions/                         # NEW: one script per registered case (4)
│   ├── verify-propose-alert-resolutions.py    # NEW gate; extends verify-dismiss-decided-alerts.py for location
│   └── fixtures/alert-agent/                  # NEW: one fixture per FR-016 branch
├── actions/                                   # no change to published surface
docs/
├── alerts-runbook.md                          # NEW: generic runbook (questions + per-rule sections)
└── reference.md                               # FR-018 entries
```

**Structure Decision**: Single repository, scripts plus workflows as spec 138 did; each job has one script entry point so each job's credential set is visible in the gate.

## Delivery order (each its own PR where owner-merge is required)

1. Location support in the register + matcher + per-entry dismissal + gate/fixtures (no entries yet).
2. Four register-entry PRs (each: precondition script, failing fixture, note). **Owner approves each note here**; draft notes are in research R6.
3. Published runbook doc.
4. Agent layer workflow, scripts, gate, fixtures, docs/reference.md.

## Complexity Tracking

| Item | Why | Simpler alternative rejected |
|---|---|---|
| Six jobs | FR-010 demands distinct credential sets for read, select, agent, precondition, publish | Fewer jobs would put a write token beside untrusted text |
| Job/step resolver parsing YAML | FR-002 stability under line moves | Line ranges break on any edit |

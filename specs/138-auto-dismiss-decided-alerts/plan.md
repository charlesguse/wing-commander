# Implementation Plan: Dismiss owner-decided code-scanning alert classes automatically

**Branch**: `spec/138-auto-dismiss-decided-alerts` | **Spec**: [spec.md](spec.md) | **Issue**: #1424

## Summary

One workflow, `dismiss-decided-alerts.yml`, with one job on main only, runs a
stdlib Python script after each code-scanning analysis and daily. The script
validates a checked-in JSON register of decided classes, lists open alerts,
runs each registered rule's precondition (an existing gate, as argv), and
dismisses only on a pass, with the registered reason and note. Every failure
branch leaves alerts open and turns the job red. The merge-path refusals and
the Principle X amendment are out of scope (FR-011e).

## Technical Context

- Language: Python 3 (stdlib), GitHub Actions YAML; `gh api` for alert I/O.
- Storage: `.github/decided-alert-classes.json` (ships `[]`).
- Testing: fixture-driven unit tests, one per failure branch, plus a verify gate.
- Platform: GitHub Actions, `GITHUB_TOKEN` with `security-events: write` on one job.
- Constraints: no PR code checkout; no model invocation; summary in `GITHUB_STEP_SUMMARY`.
- Unknowns: none open. See research.md R1, R5, R6 for the verified-after-merge items.

## Constitution Check

Checked against `.specify/memory/constitution.md` (principles as the spec
names them):

- VII Consuming instrument: pass; nothing added to the `workflow_call` surface.
- VIII Failure branches fixtured: pass; FR-015 fixtures are in the plan.
- IX Deterministic decisions: pass; a script decides, no agent.
- X Lifecycle merge conditions: pass; the register-path refusal is
  prerequisite work already on main (FR-011e), and the final PR is owner-merged.
- Single-home rule (CLAUDE.md): pass; logic lives in one script.

Post-design re-check: no violations; Complexity Tracking is empty.

## Project Structure

```text
specs/138-auto-dismiss-decided-alerts/   plan.md research.md data-model.md quickstart.md contracts/
.github/workflows/dismiss-decided-alerts.yml
.github/scripts/dismiss_decided_alerts.py
.github/scripts/verify-dismiss-decided-alerts.py   (new gate, registered)
.github/decided-alert-classes.json
docs/reference.md                                   (FR-018 row and kill switch)
```

## Phases

- Phase 0: research.md (done). Phase 1: data-model.md, contracts/, quickstart.md (done).
- Build order for tasks: register validator, then listing and disposition
  logic, then precondition runner, then dismissal and summary, then
  workflow, then gate, then docs/reference.md.

## Complexity Tracking

None.

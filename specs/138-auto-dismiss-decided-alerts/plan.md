# Implementation Plan: Dismiss owner-decided code-scanning alert classes automatically

**Branch**: `spec/138-auto-dismiss-decided-alerts` | **Spec**: [spec.md](spec.md) | **Issue**: #1424

## Summary

One workflow, `dismiss-decided-alerts.yml`, runs daily and on dispatch, and on
no other trigger, in two jobs on main only (owner decision, 2026-12-03). A
credential-free `preconditions` job validates a checked-in JSON register of
decided classes and runs each valid entry's precondition (an existing gate,
as argv), uploading the verdicts, tied to the register's hash, as an
artifact. The `dismiss` job, the only one holding `security-events: write`,
runs no register command: it reads the verdicts as data, lists open alerts,
and dismisses only on a `pass` for an entry valid in its own read of the
same register, with the registered reason and note. Every failure
branch leaves alerts open and turns the job red. The script re-runs nothing;
it reports each affected pull request's code-scanning check state in the
summary (research R5). The merge-path refusals and
the Principle X amendment are out of scope (FR-011e).

## Technical Context

- Language: Python 3 (stdlib), GitHub Actions YAML; `gh api` for alert I/O.
- Storage: `.github/decided-alert-classes.json` (ships `[]`).
- Testing: fixture-driven unit tests, one per failure branch, plus a verify gate.
- Platform: GitHub Actions, `GITHUB_TOKEN` with exactly `contents: read` and `security-events: write` on the `dismiss` job, and `contents: read` alone, with no credential, on the `preconditions` job (research R2). The verdicts pass between them as a same-run artifact, which needs no `actions: read`.
- Triggers: `schedule` (daily) and `workflow_dispatch` only; the default code-scanning setup has no workflow file to follow (research R1). A dispatch from a branch other than the default branch is refused in each job by the `wing-commander-watch-guard` composite, the step after the checkout and before the script call; no job carries an `if:`, since a skipped job writes no message, and `dismiss` needs `preconditions`, so it runs only after that job succeeded. No other permission is needed (the composite reads nothing from GitHub).
- Constraints: no PR code checkout; no model invocation; summary in `GITHUB_STEP_SUMMARY`.
- Unknowns: none open. R1 and R5 were settled by the owner on 2026-12-02; R6 is verified after merge.

## Constitution Check

Checked against `.specify/memory/constitution.md` (principles as the spec
names them):

- VII Consuming instrument: pass; nothing added to the `workflow_call` surface.
- VIII Failure branches fixtured: pass; FR-015 fixtures are in the plan.
- IX Deterministic decisions: pass; a script decides, no agent.
- X Lifecycle merge conditions: pass; the register-path refusal is
  prerequisite work already on main (FR-011e), and the final PR is owner-merged.
- Single-home rule (CLAUDE.md): pass; each job's logic lives in its own
  script, and the register path, the register's format and the verdicts
  file live in `wc_decided_alert_register` (Gate 112 refuses a second
  quoted copy of the path; verify-dismiss-decided-alerts.py refuses a
  second register reader or validator).

Post-design re-check: no violations; Complexity Tracking is empty.

## Project Structure

```text
specs/138-auto-dismiss-decided-alerts/   plan.md research.md data-model.md quickstart.md contracts/
.github/workflows/dismiss-decided-alerts.yml
.github/scripts/decided_alert_preconditions.py      (the preconditions job)
.github/scripts/dismiss_decided_alerts.py           (the dismiss job)
.github/scripts/wc_decided_alert_register.py        (register format, verdicts file)
.github/scripts/verify-dismiss-decided-alerts.py   (new gate, registered)
.github/decided-alert-classes.json
docs/reference.md                                   (FR-018 row and kill switch)
```

## Phases

- Phase 0: research.md (done). Phase 1: data-model.md, contracts/, quickstart.md (done).
- Build order for tasks: register validator, then listing and disposition
  logic, then precondition runner, then dismissal and summary, then
  workflow, then gate, then docs/reference.md; then (2026-12-03) the split
  into the two jobs and the verdicts file between them.

## Complexity Tracking

None.

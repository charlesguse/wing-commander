# Contract: red-main handoff

## Workflow `red-main-handoff.yml`
- Trigger: `workflow_run` of the gate-suite workflow (by display name), `completed`, branch `main` only. The triggering run's `event` is passed in, and only a `push`, `schedule` or `workflow_dispatch` run is acted on: a pull-request run whose head branch is named `main` passes the branch filter too (FR-004).
- Permissions: `actions: write`, `issues: write`, `contents: read`. No agent step.
- Outputs per run: a step summary stating exactly one of: `rerun`, `passed-on-rerun`, `filed`, `updated`, `updated-held`, `not-confirmed` (re-run could not start), `ignored` (cancelled/other branch) (FR-014).

## `red_main_handoff.py`
- `decide(run) -> action` (table in data-model.md); `run` carries `event`, and any event outside FR-001's list is `ignore`.
- `gates_from_jobs(jobs) -> list[str]` never empty.
- `suspects(head, last_green_head, commits) -> dict`: since-last-green runs from the head back to (not including) the last green head; commits newer than the head are never listed, and a last green that is not older than the head is "no earlier green run found".
- `latest_run(runs)` (`latest-run` subcommand) is the one home of the default-branch event allow-list: the composite's last-green lookup and the board loop's close evidence both read runs through it.
- `close_evidence(payload)` (`evidence` subcommand): a listed gate counts as green only when the run shows it ran and passed; a skipped, cancelled or never-run gate is reported failed, and a failure on attempt 1 is not evidence.
- `render(body_state) / merge(open_body, new_state)` set-union of gates, runs, suspects.
- Exit 0 always for ignored/passed; non-zero only for tool faults (loud).

## Board loop
- `select()` ranks an open, eligible, unheld `red-main` issue directly after the in-flight candidate and before the oldest-first scan.
- Triage close ground: `red_main_green` (deterministic).
- Merge: `weakens_gate` true -> review done, `board:stalled` hold, no merge.

## Fixtures (FR-015), one failure branch each
rerun-first-failure, pass-on-rerun, rerun-cannot-start, cancelled, non-main, pull-request-named-main, file-new, update-open, update-held-no-dispatch, non-gate-step-named, select-first, select-behind-in-flight, close-on-green, no-close-when-one-red, weakening-script/fixture/waiver/step-delete/if/continue-on-error/args; verify-red-main-handoff.py's REQUIRED set is the full list.

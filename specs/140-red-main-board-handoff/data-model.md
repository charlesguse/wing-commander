# Data Model

## Suite run (input, from `workflow_run` payload)
- `id`, `run_attempt`, `conclusion` (success|failure|cancelled|...), `head_branch`, `head_sha`, `html_url`, `event`.
- Action = f(head_branch, run_attempt, conclusion):
  | branch | attempt | conclusion | action |
  |---|---|---|---|
  | not main | any | any | none |
  | main | any | cancelled/skipped | none |
  | main | 1 | failure | rerun failed jobs once |
  | main | 2 | success | none (summary: re-run passed) |
  | main | 2 | failure | confirmed red: file/update + dispatch |
  | main | 2+ (rerun by a person) | failure | treated as attempt >=2, confirmed red path (idempotent update) |

## Red-default-branch item (GitHub issue, label `red-main`)
- Title: `Default branch is red: <gate or step, ...>`
- Body managed block:
  - `gates:` one per line, `gate:<name>` or `step:<job> / <step>` (never empty)
  - `runs:` run URLs, newest last
  - `suspect:` head merge; `since-last-green:` merges list or `no earlier green run found`
  - forward-only note
- State: open / held (`board:stalled`) / closed.
- Invariant: at most one open (FR-012).

## Close ground
Latest completed main suite run is `success` for every `gates:` entry.

## Weakening verdict
`{weakens: bool, reasons: [path|step-change]}` from `board_gate_weakening.py`.

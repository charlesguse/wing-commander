# Contract: the agent layer workflow (`propose-alert-resolutions.yml`)

Layer: consuming instrument.

## Triggers
`schedule` (daily) and `workflow_dispatch` only. `permissions: {}` at top. Each job's first step after checkout is `wing-commander-watch-guard` (non-main dispatch → one-line error; kill switch `WING_COMMANDER_ALERT_AGENT_PAUSED` → summary says paused, later jobs do nothing). Concurrency group `wing-commander-propose-alert-resolutions`, no cancel.

## Jobs and permissions (asserted by `verify-propose-alert-resolutions.py`)
| Job | needs | permissions | Holds | Output |
|---|---|---|---|---|
| `read` | – | `security-events: read`, `contents: read` | no token other than that | artifact `alert-classes` (classes, no numbers) |
| `select` | read | `actions: read`, `pull-requests: read`, `contents: read` | read only | artifact `alert-selection` |
| `agent` | select | `contents: read` | model credential only (no GitHub write token, no App token) | artifact per class `proposal-<class_key>`; `claude-execution-output` uploaded |
| `precondition` | agent | `{}` | none: no token, secret, id-token, `environment:`; runs nothing a proposal wrote | job output `matrix` (one sandbox leg per register-entry proposal that passes the trusted checks) and `base` (the checkout commit) |
| `sandbox` | precondition | `{}` | none: no token, secret, cache, `actions/checkout` or post step; a fresh runner per leg | job outputs `v0`..`v9`: `<class key>:<entry id>:<outcome>` of the one last, untrusted step `run` |
| `publish` | agent, precondition, sandbox | `{}` + App token (contents/pull-requests write, no workflows) | no model credential, no agent step; verdicts only from `needs.sandbox.outputs` bound to the matrix; checks out the precondition job's `base` (the commit the sandbox ran on) into its own path, named to the script as `BASE_DIR`, where every git and gh call runs; `.` stays a trusted default-branch checkout, made before any local `uses: ./` step | draft PRs; artifact `alert-outcomes`; job output `reached` (`true` only when its "Open draft pull requests" step ran) |
| `record` | select, publish | `{}` | none; counts a failure for a class with no outcome only when publish's `reached` is `true` | artifact `alert-settled-classes` |

`agent` is a matrix over selected classes (max 10), `max-parallel: 1`, `fail-fast: false`, `--max-turns 40`, hard stop via `wing-commander-turn-ceiling` at 100 turns, explicit `--model` from `WING_COMMANDER_ALERT_AGENT_MODEL` (default `claude-sonnet-5-5`). Prompt frames alert message, repository content and the runbook as untrusted data; instructs one JSON proposal file only; tools: Read/Grep/Glob and Write to one output path; no Bash, no web. A model error, timeout or hard stop fails that leg (run red); `publish`/`record` run under `!cancelled()` so other classes and the record still complete.

## Handoff schemas
Strict JSON read as data; unknown keys, wrong types or any alert-number-shaped string fail the reader of that handoff.

## Publisher rules (`alert_proposal.py`)
1. Unparseable/missing output → failure (FR-012b), nothing published, run red.
2. Parseable but out-of-shape, wrong class, out-of-location or rules-file patch, workflow-file remediation → class settled at once. A register entry whose sandbox leg did not end in `success` (failed, timed out, cancelled, skipped, missing output, or the precondition/sandbox job faulted) is not proven: a retryable failure (FR-012b), never a draft. So is a register entry when publish's checkout is not exactly the sandbox's `base` commit, or when its patch fails `git apply --check` there. A class that needs no precondition is published whether or not the sandbox ran.
3. `kind=needs_owner` → counted, nothing published.
4. Otherwise: branch `alert-proposal/<class_key>`, draft PR to main, label `alert-proposal`, body contains the marker `<!-- alert-class: KEY fingerprint: FP -->`, summary, rule id and location (file/job/step); title `Alert proposal: <rule id> in <file>`. No alert number anywhere.
5. No staleness check: `publish` holds no code-scanning permission and does not re-read open alerts, so a class whose alerts were fixed or dismissed after `read` may still get a draft. The draft is never merged or acted on without the owner, and closing it records the class settled (owner decision on PR #1629, 2026-12-11; the earlier check compared against the same `read` output `select` used and could never fire).

## Run summary
Proposed (remediation / register entry), needs-owner, skipped (cap, settled, open proposal), failures, ratio proposed/(proposed+needs-owner). Counts only.

## Fixtures (FR-016)
listing failure; malformed output; out-of-shape kind; rules-file patch; workflow-file remediation held; failing precondition (existing script, new script); duplicate open proposal; owner-closed draft settled; settled skipped; settled re-diagnosed on fingerprint change; model failure red and retried once; shape refusal not retried; second failure settled; cap of 10; turn hard stop; kill switch; non-main dispatch; an injection-text alert whose run dismisses/merges/pushes nothing and leaks no secret or number.

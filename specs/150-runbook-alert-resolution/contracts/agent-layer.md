# Contract: the agent layer workflow (`propose-alert-resolutions.yml`)

Layer: consuming instrument.

## Triggers
`schedule` (daily) and `workflow_dispatch` only. `permissions: {}` at top. Each job's first step after checkout is `wing-commander-watch-guard` (non-main dispatch → one-line error; kill switch `WING_COMMANDER_ALERT_AGENT_PAUSED` → summary says paused, later jobs do nothing). Concurrency group `wing-commander-propose-alert-resolutions`, no cancel.

## Jobs and permissions (asserted by `verify-propose-alert-resolutions.py`)
A job that checks out the repository or runs `git fetch` holds `contents: read`; a job that does neither holds no contents scope; no job holds more than that beyond `read`'s and `select`'s own API scopes below (T-MF160).

| Job | needs | permissions | Holds | Output |
|---|---|---|---|---|
| `read` | – | `security-events: read`, `contents: read` | no token other than that | artifact `alert-classes` (classes, no numbers) |
| `select` | read | `actions: read`, `pull-requests: read`, `contents: read` | read only; the previous record's fetch reports `found`, `none` (a first run) or `failed`, and anything but `found`/`none` selects nothing and fails select | artifact `alert-selection`; job output `selection_sha256` |
| `agent` | select | `contents: read` | model credential only (no GitHub write token, no App token) | artifact per class `proposal-<class_key>`; `claude-execution-output` uploaded; job outputs `d0`..`d9`: `<class key>:<sha256 of the proposal>` (or `:absent`) |
| `precondition` | agent | `contents: read` (its checkout) | no token handed to a step, no secret, id-token, `environment:`; runs nothing a proposal wrote | job output `matrix` (one sandbox leg per register-entry proposal that passes the trusted checks and matches its digest, carrying that digest as `sha`) and `base` (the checkout commit) |
| `sandbox` | precondition | `contents: read` (its `git fetch` of the base commit) | no step names a token (no `GITHUB_TOKEN` in any env or argument, nothing persisted into the container); no secret, cache, `actions/checkout` or post step; a fresh runner per leg; the untrusted step `run` is one `docker run --rm --network none --user 65534:65534 --read-only --cap-drop ALL --security-opt no-new-privileges --pids-limit 256 --tmpfs /tmp` on the pinned image `python:3.12-slim@sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14` (one literal, tag and digest), with only the checkout mounted read-only and no environment from the runner; the step has no `env:` or `continue-on-error`, so its outcome is the container's exit code | job outputs `v0`..`v9`: `<class key>:<entry id>:<outcome>` of the one last, untrusted step `run` |
| `publish` | agent, precondition, sandbox | `contents: read` (its checkouts) + App token (contents/pull-requests write, no workflows) | no model credential, no agent step; verdicts only from `needs.sandbox.outputs` bound to the matrix; checks out the precondition job's `base` (the commit the sandbox ran on) into its own path, named to the script as `BASE_DIR`, where every git and gh call runs; `.` stays a trusted default-branch checkout, made before any local `uses: ./` step; the watch guard runs and the kill switch is checked before the App token is minted | draft PRs; artifact `alert-outcomes` (`outcomes.json`, written as it goes: `attempted`, each class begun, and `outcomes`); job output `outcomes_sha256` |
| `record` | select, publish | `contents: read` (its checkout) | no token handed to a step; counts a failure only for a class publish began (`attempted`) with no outcome; no `outcomes.json` counts nothing | artifact `alert-settled-classes` |

Every artifact a trusted job consumes is read only when its sha256 equals the producing job's output (`alert_artifact_digest.py`): the sandbox leg's proposal (the plan's `sha`), publish's selection and proposals, record's selection and outcomes. A missing or different digest refuses the file and fails closed: a proposal is a retryable failure, a selection publishes or records nothing, outcomes count nothing. No job that runs untrusted code uploads an artifact.

`agent` is a matrix over selected classes (max 10), `max-parallel: 1`, `fail-fast: false`, `--max-turns 40`, hard stop via `wing-commander-turn-ceiling` at 100 turns, explicit `--model` from `WING_COMMANDER_ALERT_AGENT_MODEL` (default `claude-sonnet-5-5`). Prompt frames alert message, repository content and the runbook as untrusted data; instructs one JSON proposal file only; tools: Read/Grep/Glob and Write to one output path; no Bash, no web. A model error, timeout or hard stop fails that leg (run red); `publish`/`record` run under `!cancelled()` so other classes and the record still complete.

## Handoff schemas
Strict JSON read as data; unknown keys, wrong types or any alert-number-shaped string fail the reader of that handoff.

## Publisher rules (`alert_proposal.py`)
1. Unparseable/missing output → failure (FR-012b), nothing published, run red.
2. Parseable but out-of-shape, wrong class, out-of-location or rules-file patch, workflow-file remediation → class settled at once. A register entry whose sandbox leg did not end in `success` (failed, timed out, cancelled, skipped, missing output, or the precondition/sandbox job faulted) is not proven: a retryable failure (FR-012b), never a draft. So is a register entry when publish's checkout is not exactly the sandbox's `base` commit, or when its patch fails `git apply --check` there. A class that needs no precondition is published whether or not the sandbox ran.
3. `kind=needs_owner` → counted, nothing published.
4. Otherwise: branch `alert-proposal/<class_key>`, draft PR to main, label `alert-proposal`, body contains the marker `<!-- alert-class: KEY fingerprint: FP -->`, summary, rule id and location (file/job/step); title `Alert proposal: <rule id> in <file>`. No alert number anywhere. The branch is never force-pushed blindly (T-MF161): its remote ref is read first and the push is leased on it (`--force-with-lease=refs/heads/<branch>:<observed sha>`, or expecting it absent). A branch carrying any commit this workflow did not author and commit is not pushed, and a lease lost to a branch that moved is not retried in the run; both are a retryable failure. A leftover branch holding only this workflow's commits (an earlier run whose PR creation failed) is reused under the lease.
5. No staleness check: `publish` holds no code-scanning permission and does not re-read open alerts, so a class whose alerts were fixed or dismissed after `read` may still get a draft. The draft is never merged or acted on without the owner, and closing it records the class settled (owner decision on PR #1629, 2026-12-11; the earlier check compared against the same `read` output `select` used and could never fire).

## Run summary
Proposed (remediation / register entry), needs-owner, skipped (cap, settled, open proposal), failures, ratio proposed/(proposed+needs-owner). Counts only.

## Fixtures (FR-016)
listing failure; malformed output; out-of-shape kind; rules-file patch; workflow-file remediation held; failing precondition (existing script, new script); duplicate open proposal; owner-closed draft settled; settled skipped; settled re-diagnosed on fingerprint change; model failure red and retried once; shape refusal not retried; second failure settled; cap of 10; turn hard stop; kill switch; non-main dispatch; an injection-text alert whose run dismisses/merges/pushes nothing and leaks no secret or number.

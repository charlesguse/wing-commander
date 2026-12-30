# Contract: implement and pr-conversation job layout

## implement.yml
| Job | Credentials | Runs agent code | Reads |
|---|---|---|---|
| `gate-suite-implement-cycle` | none | gate suite | starting head |
| `implement-pre` | App token | none | lifecycle state, spec identity, stop marker |
| `implement` | model cred, read-only token | cycle agent | starting-head verdict |
| `implement-publish` | App token | none | cycle commits (bundle `implement-cycle`) |
| `gate-suite-implement-retry` | none | gate suite (own budget) | cycle head |
| `implement-retry` | model cred, read-only token | retry agent | retry verdict |
| `implement-retry-publish` | App token | none | retry head |
| `implement-finish` | App token, model cred | progress composer (read-only agent) | cycle and retry results |
| `gate-suite-implement-post` / `implement-dispatch` | as today | as today | published head (FR-015) |

`implement-finish` holds the steps the `implement` job ran after its retry:
the retry read-back, the consolidated outcome, findings, the progress comment
and the lifecycle record. They need the retry's published commits, so they
cannot stay in a job the retry waits for. It runs on every cycle, retry or
not; `stalled` also fires when it fails. Between jobs, flags and SHAs travel
as job outputs and prose as artifacts (`implement-pre-context`,
`implement-cycle-agent-context`, `implement-cycle-context`,
`implement-retry-context`).

`implement-pre` holds the steps that need the App token before the agent
runs: the preflight and refusal comments, the spec identity checks, the
prerequisite stop and the idempotency guard. `implement` reads the recorded
iteration again before it starts, so a branch that moved in between runs no
agent. `implement-publish` runs whenever the agent job recorded its starting
head, also after a failed agent, so committed work is never lost with the
runner; `stalled` fires when any of the three fails.

Every gate-suite and publish job carries its parent's concurrency group,
lifecycle `if:` and kill-switch check (FR-010).

## pr-conversation.yml
`act-pre` (App token, relay-risk marker, no agent) → `act` (narrowed token,
comment-only `gh` allowlist) → `act-publish` (push, open PR, create issue +
`spec-request`, apply `permission-request` to the needs-permission PR).
Stop leg keeps its own job with `actions: write`.

## Gate obligations
- Gate 181: credential set and `act` allowlist denials.
- credential-free gate: retry site registered, exemption empty.
- guards gate: concurrency, lifecycle, kill switch on every gate-suite/publish job.
- git-hardening: hardened git calls after an agent step in credential-bearing jobs only.

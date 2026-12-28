# Contract: implement and pr-conversation job layout

## implement.yml
| Job | Credentials | Runs agent code | Reads |
|---|---|---|---|
| `implement` | model cred, read-only token | cycle agent | — |
| `gate-suite-implement-cycle` | none | gate suite | agent head |
| `implement-publish` | App token | none | cycle verdict |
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
as job outputs and prose as artifacts (`implement-cycle-context`,
`implement-retry-context`).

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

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
| Job | Credentials | Runs agent code | Matrix |
|---|---|---|---|
| `act-pre` | App token | none | every leg |
| `act-stop` | App token, `actions: write` | none | `stop` legs |
| `act` | model cred, narrowed token (`issues`/`pull-requests: write`) | act agent | the other legs |
| `act-publish` | App token | none | the other legs |

`act-pre` posts the relay-risk marker, routes the leg and names the branch a
spin-off's commits go to. `act` works on that branch with a comment-only `gh`
allowlist. `act-publish` checks and pushes the commits, opens the PR or files
the issue from the classified draft, applies `permission-request` to the
needs-permission PR, commits a fold and replies. The new-spec issue is a
`spec-proposal`: FR-016 keeps the label "where that route applies it today",
and that has been `spec-proposal` since the owner's decision of 2026-12-03.

The leg's confirmation environment is on `act-publish` and `act-stop`, not on
`act`: a job starts only when every leg of the matrix it needs has finished,
so a held `act` leg would hold back every other leg's publishing (spec 033
FR-020). The agent of a held leg may not comment, so nothing leaves the run
before the approval.

Between jobs a leg travels as artifacts: `pr-conversation-leg-<id>` (act-pre's
context), `pr-conversation-act-<id>` (the agent's result),
`pr-conversation-fold-section-<id>` (a fold's drafted section, which the next
leg's agent reads) and the commit bundle.

## Gate obligations
- Gate 181: credential set and `act` allowlist denials.
- credential-free gate: retry site registered, exemption empty.
- guards gate: concurrency, lifecycle, kill switch on every gate-suite/publish job.
- git-hardening (Gate 150): hardened git calls in credential-bearing jobs only.
  `implement-publish`, `implement-retry-publish`, `implement-finish` and
  `act-publish` call `wing-commander-harden-git` before any other git call; it
  covers every later step, so no hook a job installs for itself runs. A fold
  commit's run id is therefore a `commit-trailer` input, not a hook.

# Contract: the merge-evidence status (FR-008–FR-015)

Layer: consuming instrument.

**Context**: `wing-commander/merge-evidence`. **States posted**: `success`, and `failure` only as an overwrite of a `success` this identity posted on the same head. Never `pending`/`error`.

## Workflow `wing-commander-merge-evidence-status.yml`

- Triggers: `schedule */10`, `workflow_run` of the PR-time lint workflow, `workflow_dispatch`. No `pull_request_target`: GitHub refuses it on a public repository by default, and every such run ended in `startup_failure`; a new head, a reopen or a draft marked ready waits for the next scheduled run (GitHub starts schedules best effort, usually about ten minutes apart) or for the PR-time lint workflow, which runs only on pull requests that touch its paths.
- Both jobs check out the default branch only and run `wing-commander-watch-guard` (refuses off the default branch; kill switch `WING_COMMANDER_MERGE_VERDICT_STATUS_PAUSED`).
- Job `verdicts`: read-only `github.token`; writes artifact `merge-evidence-post-plan`.
- Job `post`: `environment: merge-evidence-status`; its own `github.token` is `contents: read` only (the default-branch checkout); only job naming the posting App id/key; posts via the App token; its only write is the commit status API call.
- Neither job checks out a PR ref, runs an agent, or merges / approves / labels / pushes / comments.

## Refusals

Missing/refused credential → job fails visibly, posts nothing, no fallback token. Unreadable plan or head moved → entry skipped, reason logged.

## Ignored statuses

A status of this context from any other identity is ignored by the poster and the audit.

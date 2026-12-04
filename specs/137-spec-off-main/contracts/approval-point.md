# Contract: approval point tool

Interface of `.github/scripts/wc_approval_point.py`, called through the composite `wing-commander-approval-point`. This is an internal interface (the composite sits outside the published surface until promoted). Any gate reads this contract.

## Commands

### `record --spec-dir D --pr N`
- Preconditions: PR N is merged, its head ref starts with the draft prefix, its base starts with the spec prefix, and the merger is a maintainer and not the bot.
- Action: derives the hash from the `spec.md` carried by PR N's head (via `refs/pull/N/head`), then writes `approval` into `D/spec-meta.json`.
- Exit codes: 0 recorded (or identical already), 2 precondition failed (message names which), 3 conflicting existing record. Never exits 0 silently when it wrote nothing.

### `verify --spec-dir D`
- Re-reads GitHub's record of `approval.pr` (merge commit, merger, merge time) and re-derives the hash from the PR's refs.
- Output (JSON on stdout): `{"state": "unchanged|changed-open|changed-cleared|unreadable|disagrees", "approved_sha256": ..., "current_sha256": ..., "reasons": [...]}`
- Exit codes: 0 for `unchanged` or `changed-cleared`; 10 for `changed-open`; 11 for `unreadable` or `disagrees`; 1 for an internal error. A nonzero code never prints a "passed" line.

### `diff --spec-dir D`
- Prints a unified diff from the approved content (recovered from the PR refs) to the current `spec.md`, and any covering justification. Fails with exit 11 when the approved content is unrecoverable, never comparing against empty.

## Invariants
- Hash is over raw bytes; no normalisation.
- Only `verify`/`diff` results decide the finding; agent prose does not.
- A rebased feature branch changes nothing: input is the PR's refs, not branch commits.

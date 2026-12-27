# Contract: approval point tool

Interface of `.github/scripts/wc_approval_point.py`, called through the composite `wing-commander-approval-point`. This is an internal interface (the composite sits outside the published surface until promoted). Any gate reads this contract.

## Commands

Every command takes `--spec-prefix P` and `--draft-prefix D` (defaults `spec/` and `spec-draft/`): the configured branch prefixes, which the composite passes from the stage's `spec-prefix` and `spec-draft-prefix` inputs.

### `record --spec-dir D --pr N`
- Preconditions: PR N is merged, its head ref starts with the draft prefix, its base is the spec prefix plus the head's slug, and the merger is a maintainer and not a bot (GitHub's `is_bot`, `type: Bot` or a `[bot]` login suffix).
- Action: derives the hash from the `spec.md` carried by PR N's head commit (read through the API), then writes `approval` into `D/spec-meta.json`.
- Exit codes: 0 recorded (or identical already), 2 precondition failed (message names which), 3 conflicting existing record. Never exits 0 silently when it wrote nothing.

### `verify --spec-dir D`
- Re-reads GitHub's record of `approval.pr` (merge commit, merger, merge time) and re-derives the hash from the PR's refs.
- Output (JSON on stdout): `{"state": "unchanged|changed-open|changed-cleared|unreadable|disagrees", "approved_sha256": ..., "current_sha256": ..., "reasons": [...]}`
- Exit codes: 0 for `unchanged` or `changed-cleared`; 10 for `changed-open`; 11 for `unreadable` or `disagrees`; 1 for an internal error. A nonzero code never prints a "passed" line.

### `diff --spec-dir D`
- Prints a unified diff from the approved content (recovered from the PR refs) to the current `spec.md`, and any covering justification. Fails with exit 11 when the approved content is unrecoverable, never comparing against empty.

### `find-pr --slug S`
- Prints the number of the most recently merged PR from `<draft-prefix>S` into `<spec-prefix>S` (plan uses it when run without a PR number).
- Exit codes: 0 found, 4 none, 1 a failed read.

### `review-finding --spec-dir D --round N`
- For the lifecycle review gate, every round. A lifecycle is series when `D/spec-meta.json` says so or when `find-pr` finds a merged draft PR (the branch's own claim alone is not trusted).
- Prints a JSON list: empty when the lifecycle is not series or `verify` gives 0; otherwise one in-scope finding (the review gate's finding schema) naming the state. The title carries no round number: the finding has one stable identity across rounds (spec 151, FR-014), and a recurrence after a fold is detected by the shared reviewer's memory, not by a round-specific title.
- Exit codes: 0 printed; 1 a failed read (the gate treats the round as not completed).

## Invariants
- Hash is over raw bytes; no normalisation.
- Only `verify`/`diff` results decide the finding; agent prose does not.
- A rebased feature branch changes nothing: input is the PR's refs, not branch commits.

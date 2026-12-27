# Data Model: merge verdict check (spec 147)

All records are JSON; spec 125's data model is reused and extended, not replaced.

## Verdict (spec 125 record, extended)

| Field | Notes |
|-------|-------|
| `pr` int, `head` str (40-hex), `kind` ∈ bump/board-fix/final/spec/maintainer | unchanged |
| `conditions[]` `{name, result ∈ met/unmet/not-read, reason}` | extended with the merge-only conditions moved in under FR-004 (research D3) |
| `complete` bool | false when any input was not read; an incomplete verdict never passes |
| `first_unmet` | first condition whose result is not `met` |

**Passes** = complete ∧ every condition `met` ∧ `head` equals the PR's current head at decision time.
**State transitions**: a verdict is immutable for its head; a new head produces a new verdict and the old one becomes "stale" (treated as missing).

## FreshVerdict result (returned by `fresh_verdict()`)

`{verdict, outcome ∈ pass/unmet/no-verdict, read_at, reason}`. `no-verdict` covers unreadable, incomplete, head-moved and mismatched `--head`.

## Merge-evidence status

GitHub commit status on the head: `context = wing-commander/merge-evidence`, `state ∈ {success, failure}` (never `pending`, never `error`), `description` ≤ 140 chars (first unmet on failure), `creator` = posting App.

| Prior state on head (from posting identity) | Verdict | Action |
|---|---|---|
| none | pass | post `success` |
| none | not pass | nothing |
| `success` | pass | nothing |
| `success` | not pass | post `failure` |
| `failure` | pass | post `success` |
| `failure` | not pass | nothing |
| any, from another identity | any | ignored |

## Post plan (`post-plan.json`, artifact between the two posting jobs)

`{"schema": 1, "computed_at": ISO, "default_branch": str, "entries": [{"pr": int, "head": str, "outcome": "pass"|"unmet"|"no-verdict", "first_unmet": str|null}]}`. The `post` job validates the schema, treats unknown fields and malformed entries as skipped (logged), and re-reads each head before acting.

## Audit entry additions

`status`: `{"state": "present"|"absent", "found": [{"context","state","creator"}]}`; `ruleset`: one of `no ruleset`, `active`, `active (bypass list not empty)`, `inactive (break-glass)`, `not read`; `enforced`: true only for `status.state == present` ∧ `ruleset == active`. Section gains `ruleset_events[]` `{at, ruleset, change ∈ switched-off|bypass-widened}`.

## Ruleset definition (`.github/rulesets/main-merge-evidence.json`)

Target `~DEFAULT_BRANCH` restricted to `main`; rules `pull_request` and `required_status_checks` with context `wing-commander/merge-evidence` and the posting App's `integration_id` as a documented placeholder the owner fills in; `bypass_actors: []`; `enforcement: active`. Never applied by the feature.

## Credentials

| Credential | Permission | Held by |
|---|---|---|
| Posting App | Commit statuses: write | `post` job via environment `merge-evidence-status` |
| Audit App | Administration: read | `audit` job only |
| `github.token` | read-only | all other jobs |

# Data Model

## EpisodeRecord (`episodes.json`, metrics branch)
- `version`: 1
- `episodes`: map keyed by registry feature name:
  - `start`: date of first called-out build, or the date a stale builder was first seen
  - `state`: current diagnosable state, or `stale`, or `paused`
  - `diagnosed`: bool
  - `record_url`: comment URL, once posted
  - `clean_builds`: consecutive non-called-out builds read while the builder is not stale (0 to 2); the episode closes at 2
  - `stale`: bool
- Missing file: read as empty only when no `wc-diagnosis-record` marker exists on the Board status issue; otherwise unreadable (FR-007, FR-011). A manual `fresh_episode_record` input starts it empty (FR-007a).

## DueFeature (computed, not stored)
`feature`, `workflow_or_stage`, `state`, `called_out_since`, `reason` (two-build or stale), `fresh` (bool).

## Evidence (per due feature, `evidence.json`)
`failing`: last_good, first_bad (url, start), jobs_good[], jobs_bad[], annotations[], commits[]. `not_running`: last_run, missed_cadence, commits[]. `quiet`: last_signal, runs[], commits[]. `unreadable`: reason, last_readable_build. All states: own_records[], open_prs[], `unreadable_items[{item, reason}]`, `links[]` (the allowlist for agent link validation).

## AgentResult (validated)
`{feature: {cause: str, links: [str]}}` for the features given only; each link must be in that feature's `links[]`.

## Markers (hidden HTML comments in comments)
`wc-diagnosis-record:<feature>:<start>` (proof of a posted record), `wc-diagnosis-agent-day:<UTC date>` (agent-day proof), `wc-board-stale:<date>`, `wc-board-recovered:<date>`.

## State transitions
none → open (two consecutive called-out builds, or first seen stale) → diagnosed (record posted) → closed (two consecutive non-called-out builds, none while stale). A change between diagnosable states, or into or out of paused, never closes it.

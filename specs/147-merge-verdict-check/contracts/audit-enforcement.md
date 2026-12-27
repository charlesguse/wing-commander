# Contract: audit enforcement fields (FR-018–FR-020, FR-023)

Layer: consuming instrument. Amends `specs/125-merge-evidence-audit/contracts/merge-evidence-report.md` (sections 2 and 4).

Each audit entry gains:

- `status`: `present` when the newest status of context `wing-commander/merge-evidence` from the posting identity on the merged PR's last head, created before `merged_at`, was `success`; otherwise `absent` with the statuses found (context, state, creator). A `success` overwritten by `failure` before the merge is `absent`.
- `ruleset`: `no ruleset` | `active` | `active (bypass list not empty)` | `inactive (break-glass)` | `not read`.
- `enforced`: true only when `status` is `present` and `ruleset` is `active`.

The section gains `ruleset_events[]` (switched off, or bypass list became non-empty, inside the window).

**As built** (reconciliation): `status.state` is also `not read` when the head's statuses could not be read, and `status.found` lists every status of the context, a foreign creator's included, which never counts. The posting identity is the repository variable `WING_COMMANDER_MERGE_EVIDENCE_STATUS_APP_SLUG` (unset: nothing counts as ours). A ruleset counts only when it requires the status context on `main`; one that requires it with no posting App pinned (`integration_id` unset or `0`, the shipped placeholder) is `active (integration_id not set)`, which is not enforcement; `active` beats `active (bypass list not empty)` beats `active (integration_id not set)` beats `inactive (break-glass)` when several apply. The ruleset in force at the merge is each ruleset's newest history version at or before `merged_at`; a ruleset deleted before the audit runs leaves no history to read, so it cannot be reported. Events are `{at, ruleset, change}` with `change` of `switched-off`, `bypass-widened`, or `requirement-removed` (a version after which the ruleset no longer requires the status context on `main`: the rule or the context dropped, or `main` left its `ref_name`).

Ruleset state is read only by the `audit` job using the Administration-read App. No token or a refusal gives `not read` for every entry, never `active`. The audit workflow's other permissions stay read-only; it posts nothing.

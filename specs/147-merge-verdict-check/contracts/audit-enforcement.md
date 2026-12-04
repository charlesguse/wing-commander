# Contract: audit enforcement fields (FR-018–FR-020, FR-023)

Layer: consuming instrument. Amends `specs/125-merge-evidence-audit/contracts/merge-evidence-report.md` (sections 2 and 4).

Each audit entry gains:

- `status`: `present` when the newest status of context `wing-commander/merge-evidence` from the posting identity on the merged PR's last head, created before `merged_at`, was `success`; otherwise `absent` with the statuses found (context, state, creator). A `success` overwritten by `failure` before the merge is `absent`.
- `ruleset`: `no ruleset` | `active` | `active (bypass list not empty)` | `inactive (break-glass)` | `not read`.
- `enforced`: true only when `status` is `present` and `ruleset` is `active`.

The section gains `ruleset_events[]` (switched off, or bypass list became non-empty, inside the window).

Ruleset state is read only by the `audit` job using the Administration-read App. No token or a refusal gives `not read` for every entry, never `active`. The audit workflow's other permissions stay read-only; it posts nothing.

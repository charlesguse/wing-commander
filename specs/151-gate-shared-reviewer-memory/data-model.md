# Data Model

Spec 127's round record is the base; this feature adds the following for kind `final`. All additions are optional or kind-gated, so fix-PR records are unchanged.

## Final-PR review request
- `pr` (int), `kind = "final"`, `issue` (lifecycle issue), `spec_dir`, `purpose_version` (`series-approved-merge:<sha>` or `main-merge-base:<sha>`), `dismissals` (must be empty).

## Round record (final)
| Field | Notes |
|---|---|
| `kind` | `final` |
| `round` | confirmed shared round number, starts at 1 (FR-008) |
| `head` | reviewed head sha |
| `verdict` | `clean`, `findings`, `undetermined`, `incomplete` |
| `purpose` | answer over all FRs: `upheld`/`negative`/`undeterminable`, `unmet[]` (requirement ids), `deferred[]` (ids with the `[maintainer]` task) |
| `purpose_version` | which spec text was used |
| `gate_suite` | result of the gate suite on the reviewed head |
| `findings[]` | `id`, `status` (`upheld`, `reopened`, `dismissed`, `resolved`, `confirmed`), `scope`, `reason`, optional `possible_repeat_of`, `folded` flag |
| `diff_lines`, `diff_fp` | reviewed head's diff size and fingerprint; omitted when git cannot measure |
| `fresh_memory` | true on the first moved round |
| `premove_rounds` | completed old gate rounds (budget only) |
| `premove_stop_fp` | old stop's stored diff fingerprint (re-arm only), when present |

## Finding
- Identity: stable id carried across rewording (citation or overlapping range gives a "possible repeat" flag, new id).
- Transitions per spec 127 `TRANSITIONS`; the approval-point finding has fixed id, status open while the check fails, and may be changed only by deterministic code.
- Unmet requirement: tracked like a finding keyed by its requirement id (FR-007).

## Round budget
`used = premove_rounds + count(confirmed shared rounds)`; stop when `used >= FINAL_BUDGET (5)`. Refused (paused) rounds write no record and add nothing.

## Not-converging inputs
Per round: `new_in_scope` (newly upheld or reopened), `recurrences`, `open_in_scope`, `diff_lines`, `diff_fp`. Derived from confirmed shared records only.

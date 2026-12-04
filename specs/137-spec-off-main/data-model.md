# Data Model: Spec Off Main (137)

## Lifecycle layout (in `spec-meta.json`)

| Field | Type | Rule |
|---|---|---|
| `layout` | `"series"` or absent | Written by intake and never changed afterwards. Absent means `main` (today). A stage reads this and never the repository variable (FR-012). |
| `spec_branch` | string or null | Set to `spec/NNN-slug` at intake under `series`. Today it is null at intake and set by plan. |

Transition: `layout` is fixed when the lifecycle starts and is immutable.

## Approval point (in `spec-meta.json`, key `approval`)

| Field | Type | Rule |
|---|---|---|
| `spec_sha256` | 64 hex chars | SHA-256 of the approved `spec.md` bytes, as carried by the merged draft PR |
| `pr` | integer | The merged draft spec PR |
| `merge_commit` | 40 hex chars | GitHub's merge commit for that PR |
| `merged_by` | login string | Must be a maintainer; the bot is never valid |
| `merged_at` | ISO-8601 UTC | GitHub's merge time |

Written once, by deterministic code, right after the draft PR merges. A second write is refused unless the values are identical. Legacy lifecycles have no `approval` key.

## Justification (file `approval-justifications.json`, next to `spec-meta.json`)

A JSON list of entries:

| Field | Type | Rule |
|---|---|---|
| `covers_spec_sha256` | 64 hex chars | The `spec.md` hash this entry covers |
| `text` | non-empty string | Why the spec changed |
| `stage` | `implement` or `converge` | Author stage |
| `at` | ISO-8601 UTC | When written |

An entry clears the finding only while `covers_spec_sha256` equals the current `spec.md` hash.

## Approval verdict (computed, not stored)

| State | Meaning | Final-review result |
|---|---|---|
| `unchanged` | Current hash equals `approval.spec_sha256` and the record agrees with GitHub | Reports "matches the approved version" |
| `changed-open` | Hash differs and no entry covers the current hash | Diff shown; open in-scope finding |
| `changed-cleared` | Hash differs and an entry covers the current hash | Diff plus justification shown; no finding |
| `unreadable` | Missing, malformed, or the approved content cannot be recovered from the PR's refs | Posted to the lifecycle issue; open blocking finding; never reported as unchanged |
| `disagrees` | The stored record differs from GitHub's | Treated as `unreadable` |

## Approved-but-unbuilt listing row

`branch`, `spec` (NNN-slug), `approved_at`, `status` (`active` or `abandoned`), `issue`.
Built from `spec/*` branches that carry `approval` with no merged final PR. Abandoned means the lifecycle issue is closed and the final PR is not merged.

## Entities from the spec

- Draft spec PR: base `spec/NNN-slug` under series, `main` under legacy.
- Feature branch: exists from intake onward under series.
- Repository setting: `WING_COMMANDER_SPEC_LAYOUT`, read only at intake.

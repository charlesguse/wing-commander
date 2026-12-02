# Data model: 138-auto-dismiss-decided-alerts

## Register entry (`.github/decided-alert-classes.json`, array)

| Field | Type | Rule |
|-------|------|------|
| `id` | string | unique, `[a-z0-9-]+`; appears in every dismissal note |
| `rule_id` | string | exactly one code-scanning rule id; unique across entries |
| `precondition` | array of strings | argv, no shell; run from repo root; exit 0 = proven; 600 s timeout |
| `reason` | string | one of `false positive`, `won't fix`, `used in tests` |
| `note` | string | contains `id`; at most 280 chars; states only a repository fact the precondition proves |

Invalid when: a field is missing or of the wrong type, `reason` is outside
the set, `note` lacks `id` or is too long, or `rule_id`/`id` repeats. An
invalid entry (both entries, for a duplicate) dismisses nothing and is a
failure (FR-013).

## Alert (read from the API, never stored)

`number`, `state`, `rule.id`, `created_at`, `updated_at`, `dismissed_at`,
`most_recent_instance.ref`.

## Alert disposition (per alert, per run)

`dismissed` | `left-open:precondition-failed` | `left-open:precondition-unevaluable`
| `left-open:malformed-entry` | `left-open:possibly-reopened` |
`left-open:dismissal-refused` | `untouched:unregistered` |
`untouched:not-open`.

Transitions: only `open` alerts of a valid registered rule with a passing
precondition and no reopen signal move to `dismissed`. Nothing else is
written.

## Run outcome

Per rule: entry id, precondition result (`pass`/`fail`/`unevaluable`), and
the alerts with dispositions. Per run: unregistered-untouched count, paused
flag, overall `ok`/`failed`, and, for each pull request whose alerts were
dismissed (`most_recent_instance.ref` = `refs/pull/N/merge`), its "Code
scanning results" check state as read after the dismissals (`success`,
`failure`, another conclusion, or not readable). The check state is a
report only: it never changes the outcome, and nothing is re-run. `failed` if any disposition is a `left-open:`
other than `possibly-reopened`, or the listing failed.

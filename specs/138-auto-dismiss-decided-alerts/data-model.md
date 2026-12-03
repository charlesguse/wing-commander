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

## Verdicts file (`preconditions` job -> `dismiss` job, artifact `decided-alert-verdicts`)

One JSON object, `verdicts.json`, written by `decided_alert_preconditions.py`
and read by `dismiss_decided_alerts.py` strictly as data (schema and reader:
`wc_decided_alert_register.read_verdicts`):

| Field | Type | Rule |
|-------|------|------|
| `register_sha256` | string | sha256 hex of the register file's bytes the verdicts were computed from |
| `commit` | string | the commit SHA the `preconditions` job checked out (its checkout step's `commit` output) |
| `verdicts` | array | one record per valid register entry; empty for an empty register or a paused run |
| `verdicts[].rule_id` | string | names a valid entry in the `dismiss` job's own read of the register; unique |
| `verdicts[].verdict` | string | `pass` (exit 0), `fail` (exit 1) or `unevaluable` |
| `verdicts[].detail` | string | one of `exit status N`, `timed out`, `could not start`, `exit status lost`, `not run: the run's time budget is spent` |

No other key, at either level. The `dismiss` job rejects the whole file
(every entry `unevaluable`, nothing dismissed, run failed) when it is
missing or unreadable, breaks any rule above, or its `register_sha256` is
not the hash of the register that job read, or its `commit` is not the
commit that job checked out. A valid entry with no record is
`unevaluable` on its own. `detail` is limited to those forms so the summary
can print it.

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

Per rule: entry id, precondition result (`pass`/`fail`/`unevaluable`, read
from the verdicts file), and
the alerts with dispositions. Per run: unregistered-untouched count, paused
flag, overall `ok`/`failed`, and, for each pull request whose alerts were
dismissed (`most_recent_instance.ref` = `refs/pull/N/merge`), its "Code
scanning results" check state as read after the dismissals (`success`,
`failure`, another conclusion, or not readable). The check state is a
report only: it never changes the outcome, and nothing is re-run. `failed` if any disposition is a `left-open:`
other than `possibly-reopened`, any valid entry's verdict is not `pass`
(whether or not its rule has an open alert), a register entry is
malformed, the verdicts file was rejected, or the listing failed.

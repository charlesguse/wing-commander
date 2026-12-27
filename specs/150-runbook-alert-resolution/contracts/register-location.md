# Contract: register `location` and per-entry verdicts

Layer: consuming instrument. Extends `specs/138-auto-dismiss-decided-alerts/contracts/register-and-script.md`; unchanged rules there still hold.

## Entry
See data-model.md. An entry's `location` keys are exactly `file`, `job`, `step`; `step` without `job` is invalid; empty strings are invalid.

## Matching (`wc_alert_location.match(entry, resolved)`)
1. `rule_id` equal, else no match.
2. No `location` → match (spec 138 behaviour).
3. `file` equal; if `job` set it equals the resolved job; if `step` set it equals the resolved step. A resolved `null` never matches a set value.

## Validation
Both entries of an overlapping pair are invalid for that rule (reported as problems with `rule_id`); no dismissal for that rule. Existing 138 checks stay. `id` duplicates remain invalid; `rule_id` duplicates are now allowed only when locations are present on all of them and non-overlapping.

## Verdicts
Keyed by `entry_id`. A `fail` or `unevaluable` verdict leaves open only the alerts that entry matches; other entries still dismiss. Run exit status is non-zero when any entry failed or is invalid. Summary lines add: matched entry id per dismissal (as 138 lists alerts today), and a count of alerts of registered rules left unmatched by location.

## Fixtures (one per branch, FR-006)
precondition fails; failing entry beside passing entry of same rule; alert outside location; alert moved within job/step; overlapping entries; unresolvable location (file-level fallback); register without locations (138 regression).

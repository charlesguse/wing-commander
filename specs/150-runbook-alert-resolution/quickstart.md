# Quickstart: validating the feature

Prerequisites: a checkout of main plus the feature's changes; `python3`; for the live checks, the owner has created `WING_COMMANDER_ALERT_AGENT_PAUSED` unset and (optionally) `WING_COMMANDER_ALERT_AGENT_MODEL`.

## 1. Deterministic layer
```
python .github/scripts/run-local-gates.py verify-dismiss-decided-alerts
python -m unittest .github/scripts/test_dismiss_decided_alerts.py
```
Expect: entry with location dismisses only the alert inside it; moved alert still matches; overlapping entries invalidate the rule; failing entry beside passing entry leaves only its own alerts open and the run red (contracts/register-location.md).

## 2. Each registered case
For each precondition under `.github/scripts/preconditions/`: run it on main (exit 0), then on its checked-in failing fixture (non-zero). The dismissal fixtures confirm an alert of the case is dismissed on main and left open on the broken fixture.

## 3. Agent layer (fixtures, no network)
```
python .github/scripts/run-local-gates.py verify-propose-alert-resolutions
```
Expect one draft-PR proposal each for the remediable and register-able fixture classes, a needs-owner count for the third, nothing dismissed or merged, a second run skipping the settled class, and no alert number in any produced text (contracts/agent-layer.md).

## 4. After merge (prove-after-merge)
Dispatch `propose-alert-resolutions.yml` from main; check the run summary counts, that draft PRs carry no alert number, and that only the owner merges them.

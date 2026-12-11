# Data Model

## Register entry (extends spec 138)

```json
{"id": "str [a-z0-9-]+", "rule_id": "str", "location": {"file": "str", "job": "str?", "step": "str?"},
 "precondition": ["argv", "..."], "reason": "false positive|won't fix|used in tests", "note": "str ≤280, contains id"}
```
- `location` optional. `step` requires `job`; `file` required when `location` is present; no other keys.
- Unique: `id`. Overlap rule (invalidates both entries): same `rule_id` and (either has no location, or one location is a prefix of the other in file→job→step order, or equal).
- Valid entries are matched to an alert when `rule_id` equals the alert's rule and the entry has no location, or the alert's resolved `(file, job, step)` is inside it.

## Verdicts file (preconditions → dismiss)
`{register_sha256, commit, verdicts:[{entry_id, verdict, detail}]}`. `entry_id` replaces `rule_id` (unique per entry). Everything else as spec 138.

## Resolved alert location
`{file, job|null, step|null}`, derived from instance path, start line and the file at the instance's commit. Unresolvable parts are null.

## Alert class (handed on by `read`)
`{class_key, rule_id, location{file,job,step}, count, message, fingerprint, oldest_created_at}`. No alert number. `class_key` and `fingerprint` per research R5.

## Selection (handed on by `select`)
`{selected:[class...], skipped:{cap:n, settled:n, open_proposal:n}}`.

## Proposal (agent output, one JSON file per class)
```json
{"class_key": "…", "kind": "remediation|register_entry|needs_owner",
 "summary": "≤200 chars, no alert number",
 "patch": "unified diff (remediation, register_entry)",
 "entry_id": "register_entry only"}
```
Publisher refuses: unknown keys; `kind` outside the three; `class_key` not selected; a patch touching files outside the class's `location.file` (remediation) or outside `.github/decided-alert-classes.json`, `.github/scripts/preconditions/`, and fixture dir (register_entry); any path under `CLAUDE.md`, `.claude/`, `.specify/memory/`; any path under `.github/workflows/` for a remediation (→ needs owner, held); alert numbers in text.

## Precondition verdict (precondition → publish)
`{class_key, verdict: pass|fail|unevaluable, detail: fixed forms}`.

## Settled-class record (artifact `alert-settled-classes`)
`{"classes": [{"class_key", "fingerprint", "state": "settled|failed", "failures": int, "settled_at": ISO8601, "reason": "owner|closed|failures|shape|workflow-held|precondition"}]}`.
Transitions: never-seen → (call failure) `failed(1)` → (second failure) `settled(failures)`; any shape/precondition/workflow refusal or needs_owner → `settled`; owner-closed draft → `settled`; fingerprint change → entry removed.

## Run outcome
Counts: proposed (remediation, register_entry), needs_owner, skipped by cause, failures; ratio `proposed/(proposed+needs_owner)`. No alert number.

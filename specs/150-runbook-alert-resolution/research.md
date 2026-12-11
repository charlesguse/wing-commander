# Research: Resolve runbook-covered code-scanning alerts

No `[NEEDS CLARIFICATION]` marker remains in spec.md. The decisions below were left to the plan.

## R1 — How a location is expressed (FR-001, FR-002)
**Decision**: Register `location` is an object `{"file": ".github/workflows/x.yml", "job": "<job key>"?, "step": "<step id or name>"?}`. A step needs a job. `file` alone matches the whole file.
**Rationale**: Matches the runbook's own vocabulary (workflow, job, step) and the spec's class definition (step, else job, else file). Job keys and step ids are stable across edits that move lines.
**Alternatives**: line ranges (break on every edit); content hashes of the step (break on unrelated step edits); alert fingerprint (changes when analysis changes).

## R2 — Resolving an alert to job and step
**Decision**: `wc_alert_location.py` takes the alert's `most_recent_instance.location.path` and `start_line`, reads that file **at the instance's `commit_sha`** (so line numbers refer to the analysed text), and maps the line to the enclosing job and step with a small line-oriented reader of the `jobs:` mapping (job key at one indent level; steps as `- ` items under `steps:`). A step's identity is its `id:` if present, else its `name:`, else `index:N`. Anything unparseable resolves to the file level only (never a guess), so an entry with a narrower location does not match and the alert falls to the agent layer.
**Rationale**: stdlib only (no YAML dependency exists in `.github/scripts/`); falling back to the file level fails closed. Matching is by name, so a line move inside the same step still matches (US1 scenario 4).
**Alternatives**: PyYAML (new dependency, no line numbers); matching on main's text at the current line (wrong after a move).

## R3 — Reader credentials (FR-010a)
**Decision**: The `read` job has `permissions: security-events: read` and no other scope; it checks out main with `token: ''` (public repository, unauthenticated clone) and fetches an instance's `commit_sha` the same way. If a fetch fails the alert resolves to the file level.
**Rationale**: Honors "no other credential" literally; spec 138's jobs list `contents: read`, but here no token is needed.
**Alternatives**: add `contents: read` (a read scope the spec did not grant).

## R4 — Verdicts per entry (FR-003a)
**Decision**: Spec 138's verdicts file is keyed by `rule_id`, which is unique there. With several entries per rule it is keyed by entry `id` (already unique and validated). `read_verdicts` and both scripts change together; the file format version is not published, and the register hash + commit binding is unchanged. Overlap: two entries of one rule overlap when their locations are nested or equal in file→job→step, or when either has no location. Both overlapping entries become invalid for that rule (FR-003). A failing entry leaves only its own alerts open; the run still ends red.
**Rationale**: Smallest change that satisfies the spec 138 narrowing.
**Alternatives**: keep `rule_id` keys and add location to the key (two keys to keep in sync).

## R5 — Class key, fingerprint, ordering (FR-007, FR-012a)
**Decision**: `class_key = sha256(rule_id + "\0" + file + "\0" + job + "\0" + step)[:16]`. `fingerprint = sha256(count + "\0" + newest alert created_at + "\0" + oldest alert created_at)[:16]`. No alert number is in either. Order: never-seen first, then classes with a recorded failure under the same fingerprint (after never-seen), then by oldest-alert time ascending; cap 10. The reader hands on `{rule_id, location, count, message, fingerprint, oldest_created_at}` only, where `message` is the rule's own message text, truncated and passed as data.
**Rationale**: Deterministic (IX); no number leaves the reader.
**Alternatives**: hashing alert numbers (allowed but invites a leak into artifacts).

## R6 — The four entries and draft notes (FR-004)
Each note ≤280 characters, contains the entry `id`, and states only what the precondition proves. **The owner approves or edits each note in the entry's own PR** (spec clarification 2026-12-09); these are drafts.

| id | rule | location | precondition script | reason | draft note |
|---|---|---|---|---|---|
| `no-actions-cache` | `actions/cache-poisoning/*` rule(s) the runbook lists | none (whole repo) | existing cache gate (no workflow restores/saves an Actions cache) | false positive | `no-actions-cache: no workflow in this repository restores or saves an Actions cache; the gate proves it on main.` |
| `ref-written-by-automation` | `actions/untrusted-checkout/*` | per workflow/job | `preconditions/ref_written_by_maintainers.py` | won't fix | `ref-written-by-automation: the checked-out ref is written only by repository automation or maintainers; the guard proves it on main.` |
| `toctou-before-agent` | `actions/untrusted-checkout-toctou/*` | per step | `preconditions/step_before_agent.py` | won't fix | `toctou-before-agent: the step runs before any agent step in its job, or after the checkout is removed and redone; the guard proves the order on main.` |
| `injection-generated-value` | `actions/code-injection/*` | per step | `preconditions/expression_is_generated.py` | false positive | `injection-generated-value: the interpolated expression is a GitHub-generated number or SHA; the guard proves its source on main.` |

Exact rule ids come from the runbook's per-rule sections when it is published (delivery step 3 precedes none of these; step 2 PRs take the ids from the alerts the runbook names). Each precondition ships with a fixture it fails on (FR-006).

## R7 — Runbook delivery (spec Assumptions, clarification 2026-12-10)
**Decision**: Publish the generic runbook as `docs/alerts-runbook.md` (three diagnosis questions, per-rule sections). The agent job reads it from the checkout of main. Owner copies the generic text in; the plan adds the file's shape (headings `## Diagnosis questions`, `## Rule: <rule id>` with Claim / Diagnosis / Action / Dismissal note) and a gate that rejects digits that look like alert numbers (`#\d+` and `alerts/\d+`).

## R8 — Settled-class record (FR-012a, FR-012b)
**Decision**: Artifact `alert-settled-classes` (JSON, no alert numbers), retention 90 days. The `select` job finds the latest successful-or-not run of this workflow through `actions: read` and downloads it (the pattern `wing-commander-merge-evidence.yml` uses for `merge-evidence-ledger`). The `record` job (no scope beyond default) writes the new copy from the publish job's per-class outcomes; concurrency group serialises runs. Record per class: `{class_key, fingerprint, state: settled|failed, failures: n, settled_at}`. A fingerprint change drops the entry. Owner-closed drafts are found by `select` through `pull-requests: read`: PRs labelled `alert-proposal` whose body carries `<!-- alert-class: KEY fingerprint: FP -->`; closed and unmerged → recorded as settled under that fingerprint.
**Rationale**: Matches repository precedent; no tracking issue (FR-013).

## R9 — Publishing credential and PRs
**Decision**: The `publish` job mints a short-lived App token through `_shared/scoped-app-token` (contents: write, pull-requests: write; **no** workflows permission, so `.github/workflows/` edits cannot be pushed even by a bug) and opens draft PRs from `alert-proposal/<class_key>`; label `alert-proposal`. If the App token is unavailable the run fails visibly and proposes nothing. The agent's change is delivered as a patch file read as data and applied with `git apply --check` limited to the allowed paths before commit.
**Alternatives**: `github.token` (PRs would not trigger CI; Principle V says a dedicated App).

## R10 — Precondition job for proposed entries (FR-010d)
**Decision**: `precondition` job: `permissions: {}`, checks out nothing from the agent but receives the patch as an artifact, applies it to a fresh clone of main in the runner temp directory, and runs the proposed entry's precondition with `decided_alert_preconditions.run_precondition` (existing timeouts and output limits). It uploads a verdict `{class_key, verdict, detail}` using the fixed `detail` forms. `publish` reads only that. Because the job runs agent-authored script code, it holds no token, secret, id-token or `environment:`, and the gate asserts this (Gate 152's matcher).

## R11 — Names
Kill switch `WING_COMMANDER_ALERT_AGENT_PAUSED` (read by each script so it can say it is paused); model variable `WING_COMMANDER_ALERT_AGENT_MODEL` (default `claude-sonnet-5-5`; only `claude-opus-5-5` accepted as the opt-in, anything else falls back to default). Both are owner-created repository variables. Schedule `47 5 * * *` (after dismissal's `23 5 * * *`); the agent run also requires the latest dismissal run to have concluded on the same day, else it reads the alerts itself and applies the register match (reuses `wc_alert_location.py`) so a class a register entry covers is never proposed.

## R12 — No-alert-number enforcement (SC-005)
**Decision**: One function `alert_proposal.assert_no_alert_numbers(text)` rejects `/alerts?/\d+`, `#\d+`-with-"alert" context and bare handed-on numeric alert ids; every script calls it before writing summary, handoff or PR text, and a gate scans the fixture runs' outputs. The agent transcript is clean because no number is in its input.

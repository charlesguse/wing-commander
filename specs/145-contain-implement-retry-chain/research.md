# Research: Contain Implement's Retry Chain

No `[NEEDS CLARIFICATION]` markers remain in spec.md; the clarifications
section settles the open choices. Decisions below record plan-level choices.

## D1: Job layout of the retry chain
- **Decision**: `implement` (cycle agent, no write credential) → `gate-suite-implement-retry` (credential-free, contained composite, own budget) → `implement-retry` (retry agent, no write credential, reads verdict) → `implement-retry-publish` (push, App token, no agent code). A cycle-level publish job pushes the cycle agent's commits before/independent of the retry decision.
- **Rationale**: spec FR-001/002/005; mirrors spec 095's main leg and the board loop's fix/publish split.
- **Alternatives**: keep retry inside `implement` with a narrowed token (rejected: spec requires no write token in any agent job); share one gate job for both legs (rejected: needs separate budgets and verdicts, FR-008).

## D2: Retry-leg suite on the head
- **Decision**: run the head's own suite in a separate worktree; take only the verdict writer and suite-existence check from the trusted checkout; no commits → verdict on the unchanged head.
- **Rationale**: matches main leg (spec round-2 fold); schema has no "nothing to check".

## D3: Timeout and missing prerequisite as `fail`
- **Decision**: step-level `timeout` wrapper set below the job timeout so the composite writes `fail` with reason naming timeout and budget; same for a missing prerequisite. Verdict schema unchanged. Budget is a fixed constant listed in `docs/reference.md`; value chosen to match the main leg's 25-minute suite budget with a job timeout above it (exact numbers set in tasks).
- **Rationale**: FR-008/009; spec 133 FR-007 precedent.
- **Alternatives**: new `timeout` outcome (rejected: amends spec 095 schema).

## D4: Missing-prerequisite stop
- **Decision**: after the single escalation comment, the dispatch job writes no next-cycle dispatch; a marker on the lifecycle issue makes later automatic dispatch a no-op; manual `workflow_dispatch` ignores the marker. Amend spec 133 contract and Gate 193.
- **Rationale**: FR-012, spec 123 stalled hand-off precedent.

## D5: Which head spec 133's post-agent suite gates
- **Decision**: the retry publish job's head when a retry ran, else the cycle head; the reading job selects by `needs` result of the retry jobs. (FR-015)

## D6: pr-conversation `act` split
- **Decision**: `act-pre` (App token, posts relay-risk marker, no agent), `act` (narrowed token `issues: write` + `pull-requests: write`, allowlist denials per FR-006), `act-publish` (push, PR open, new-spec issue + label, FR-017 label on needs-permission PR), stop leg unchanged. Manual steps stay as spec 033/146 define.
- **Rationale**: owner answers in spec clarifications.

## D7: Gate placement
- **Decision**: extend Gate 181 for credential set and `act` allowlist; extend the credential-free, snapshot-integrity and preflight gates for the retry site and empty exemption; extend an existing guard gate for FR-010/011 (job-name list drives it from `SITES` plus new publish jobs); extend the existing git-hardening check for FR-007, applying only to credential-bearing jobs. Each gets a self-test mutation.
- **Rationale**: CLAUDE.md "one home" and FR-014.

## D8: Guards on split jobs
- **Decision**: factor concurrency group, lifecycle `if:` and kill-switch check into the same composite/`if:` expressions the parent used; review-fixup publish re-checks the kill switch in its first step. Run `review-step-gating` skill.

## D9: Waiver citation
- **Decision**: delete the `EXEMPT_GATE_SUITE_SITES` entry and the #889 backlog line citing it in one change; run the waiver-citation check (Gate 124) locally.

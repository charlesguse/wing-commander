# Implementation Plan: Contain Implement's Retry Chain

**Branch**: `spec/145-contain-implement-retry-chain` | **Date**: 2026-12-04 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `/specs/145-contain-implement-retry-chain/spec.md`

## Summary

Split implement's escalation-retry chain out of the credential-bearing
`implement` job into three jobs, following spec 095's main-leg pattern: a
credential-free retry-leg gate-suite job, a retry-agent job holding no write
credential, and a retry publish job that pushes the retry agent's commits.
The cycle agent and the pr-conversation `act` agent get the same treatment:
the jobs that run them lose the App token, and a post-agent publish job pushes
(and, for `act`, opens PRs and issues). Gate 181 is extended to check the
credential set of agent jobs and `act`'s allowlist denials. The retry-leg
suite gets its own budget and records timeout and missing-prerequisite as
`fail` with a named reason. Every new gate-suite or publish job carries its
parent's concurrency, lifecycle and kill-switch guards, held by a gate.
`EXEMPT_GATE_SUITE_SITES` is emptied.

## Technical Context

**Language/Version**: GitHub Actions YAML; Python 3 (stdlib + pyyaml) for gates; bash in `run:` steps

**Primary Dependencies**: existing composites `wing-commander-contained-gate-suite`, `wing-commander-metrics-summary`; `.github/scripts/wc_gate_suite_sites.py`; Gates 181 (`verify-agent-credential-scrub.py`), 193, `verify-gate-suite-credential-free.py`, `verify-snapshot-integrity-statement.py`, `verify-implement-gate-suite-preflight.py`

**Storage**: N/A (gate-verdict artifact per spec 095's unchanged schema; lifecycle-issue comments)

**Testing**: each gate's built-in self-test (mutate the requirement, expect failure); `python .github/scripts/run-local-gates.py <name>`; post-merge re-drive via `prove-after-merge`

**Target Platform**: GitHub Actions runners (caller-supplied container)

**Project Type**: CI workflow/gate tooling (no application source)

**Performance Goals**: N/A; extra jobs add runner minutes per cycle (accepted, spec 058 floor)

**Constraints**: workflow comments are load-bearing (gates byte-compare them); shared shell goes in composites; the repository is public; `container-shell-safety` and `review-step-gating` skill passes apply to the edits

**Scale/Scope**: `implement.yml`, `pr-conversation.yml`, `board-loop.yml` (guard check only), ~6 gate scripts, `docs/reference.md`, spec 133 contract

## Constitution Check

*GATE: passes before Phase 0; re-checked after Phase 1.*

- I Guide: repo keeps its own rules (single-home logic, gates with self-tests) — PASS
- II Model tiering: no model or tier change — PASS
- III GitHub-native: escalation is a lifecycle-issue comment, clear is manual dispatch — PASS
- IV Automation-first: every surviving manual step still reaches the lifecycle issue (spec 033/146 unchanged) — PASS
- V Security (non-negotiable): this feature is its enforcement; narrowed `act` token is a named, gated exception — PASS
- VI Portability: no consumer-specific content; adopter-configured model credential preserved — PASS
- VII Two interfaces: a new reference-listed budget/reason is published contract; documented per FR-013 — PASS
- VIII Green check means what it says: timeout is `fail`, never `skipped`; missing verdict is failure — PASS
- IX Deterministic code gates durable actions: publish jobs read verdicts and re-check the kill switch in code — PASS
- X Bounded autonomy: missing-prerequisite stops cycles after one escalation — PASS

Post-design re-check: PASS, no violations; Complexity Tracking empty.

## Project Structure

### Documentation (this feature)

```text
specs/145-contain-implement-retry-chain/
├── plan.md
├── research.md
├── data-model.md
├── quickstart.md
├── contracts/
│   └── job-layout.md
└── tasks.md             # tasks stage
```

### Source Code (repository root)

```text
.github/workflows/implement.yml          # new jobs: gate-suite-implement-retry, implement-retry, implement-retry-publish, implement-publish
.github/workflows/pr-conversation.yml    # act split: act-pre (marker), act (agent), act-publish, stop leg unchanged
.github/scripts/wc_gate_suite_sites.py   # add retry site, empty EXEMPT_GATE_SUITE_SITES
.github/scripts/verify-gate-suite-credential-free.py
.github/scripts/verify-snapshot-integrity-statement.py
.github/scripts/verify-implement-gate-suite-preflight.py
.github/scripts/verify-agent-credential-scrub.py   # Gate 181 extension
.github/scripts/<gate 193 script>        # head-published amendment
.github/scripts/<guard + git-hardening checks>     # extend nearest existing gates
.github/actions/                         # composite for shared guard/preflight shell if repeated
docs/reference.md                        # retry budget, reasons, stop behaviour
specs/133-post-agent-gate-verdict/contracts/  # live contract amendment
```

**Structure Decision**: Edit existing workflows and extend existing gates; add
no parallel gate. Shared shell goes to a composite under `.github/actions/`.

## Complexity Tracking

No constitution violations.

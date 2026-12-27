# Implementation Plan: The Merge-Evidence Verdict Decides Merges, and a Check Carries It

**Branch**: `spec/147-merge-verdict-check` | **Date**: 2026-12-04 | **Spec**: [spec.md](spec.md) | **Issue**: #1509

**Layer**: consuming instrument (Principle VII). No `workflow_call` stage workflow changes; no published input, secret or output is added or renamed.

## Summary

Three mergers (board loop, lifecycle review gate, a session's own fix PR) stop evaluating their own merge conditions and read one verdict, computed fresh for the exact head by the existing merge-evidence code (`.github/scripts/wc_merge_evidence.py`, spec 125). A new wrapper workflow posts that verdict as a commit status on the head, from a separate posting App confined to one protected-environment job; the daily audit learns to report status presence and ruleset state; a ruleset definition and written steps ship unapplied.

Technical approach, in five pieces (details in [research.md](research.md)):

1. **`fresh_verdict()`** — one function in `wc_merge_evidence.py` that fetches a fresh snapshot of one PR's exact head and returns the spec 125 record (`evaluate()`), plus a CLI subcommand `verdict --pr N [--head SHA]` (the session entry point, FR-007). Exit 0 = passes for that head; 1 = unmet (prints first unmet); 2 = unreadable/incomplete/head mismatch (treated as "no verdict").
2. **Mergers read it**: `board_merge.decide()` and `lifecycle_merge_preconditions.evaluate()` call `fresh_verdict()`; their own condition code is deleted once each condition has moved into `evaluate()` for the kind (FR-004 parity table in research.md D3). Switches (`WING_COMMANDER_BOARD_AUTO_MERGE`, `..._LIFECYCLE_AUTO_MERGE`, the kill switches) stay in the mergers.
3. **Posting workflow** `wing-commander-merge-evidence-status.yml`: job `verdicts` (read-only token, runs `wc_merge_evidence.py` for each open PR, no posting credential) → artifact `merge-evidence-post-plan`; job `post` (protected environment `merge-evidence-status`, holds the posting App key, no checkout beyond the default branch, no PR code) validates the plan and posts/overwrites the commit status `wing-commander/merge-evidence`.
4. **Audit**: `run_audit` adds per-merge `status` (presence/absent + what was found) and `ruleset` (five FR-019 states) and a list of switch-off / bypass-widened events (FR-020), reading ruleset state with a separate read-only App (`Administration: read`) held only by the audit job.
5. **Shipped, not applied**: `.github/rulesets/main-merge-evidence.json`, `docs/setup.md` steps (App creation, environment confinement, apply, break-glass, remove), `docs/reference.md`, amended contracts for specs 125, 115 and 062, and the CLAUDE.md fix-PR rule (owner approves wording in the PR).

## Technical Context

**Language/Version**: Python 3 (stdlib only, run with `python3 -I`), GitHub Actions YAML, bash in `run:` blocks (existing pattern).

**Primary Dependencies**: `gh` CLI / REST (existing `_gh_json` helpers), `actions/create-github-app-token` (already used by the pipeline for App tokens), existing composites `wing-commander-watch-guard` and `wing-commander-metrics-summary`.

**Storage**: Actions artifacts only (`merge-evidence-ledger` unchanged; new `merge-evidence-post-plan`, 1-day retention). No new persistent store.

**Testing**: fixture-driven `verify-*.py` gates registered in `run-local-gates.py` / `lint-workflows.yml`, unit tests under `.github/scripts/tests/`, merge-evidence fixtures under `.github/scripts/fixtures/merge-evidence/`.

**Target Platform**: GitHub Actions `ubuntu-latest`; local sessions for the CLI entry point.

**Project Type**: CI/CD tooling in a workflow repository.

**Performance Goals**: status follows a passing verdict within ~10 minutes of the head changing (research D5).

**Constraints**: posting job runs no PR code and no agent; posting credential reachable by one job only; zero agent turns (SC-006); API use stays above the existing `RATE_LIMIT_FLOOR`.

**Scale/Scope**: tens of open PRs; one status per PR head.

**Unknowns**: none left open; clarification-class choices the spec delegated (status name, environment name, entry point, posting timing) are decided in research.md.

## Constitution Check

*Gate: passes before Phase 0 and again after Phase 1.*

| Principle | Result |
|-----------|--------|
| I Guide / dogfood | Pass — built through the lifecycle. |
| II Model tiering | Pass — no agent step is added (SC-006). |
| III GitHub-native | Pass — status and ruleset are ordinary GitHub objects. |
| IV Automation-first | Pass — App creation and applying the ruleset are owner settings, reported in docs/setup.md, not assumed. |
| V Security | Pass — dedicated Apps only (no PAT); posting App `statuses: write` only, key in a protected environment used by one job; audit App `administration: read` only; no PR code checked out; the posting job never merges, approves or comments; Principle V's list of bot merges is unchanged. |
| VI Portability | Pass — repo name, App ids and status name come from variables/inputs with defaults; nothing hardcoded to a repository. |
| VII Two interfaces | Pass — only `wing-commander-*.yml` wrappers and `.github/scripts` change; the posting workflow is a wrapper with its own triggers. |
| VIII A green check means what it says | Pass, with obligations — every new gate carries fixtures for each failure branch; the "single home" gate fails on a second copy of a condition (FR-005/SC-002); the status never counts itself in "checks green" (FR-012). |
| IX Deterministic judgment | Pass — verdict and posting decision are deterministic code; agents never decide. |
| X Bounded autonomy | Pass — every bot merge already re-derives from a fresh snapshot of the exact head; this makes that derivation the single shared one. Switches and kill switches stay in the mergers. Constitution text listing the lifecycle's ten gates remains true because those conditions move into the verdict, not away. No amendment needed. |

No violations; Complexity Tracking is empty.

**Re-check after Phase 1 design**: unchanged — the two-job split in the posting workflow is what keeps Principle V satisfied (credential never in the job that computes from untrusted data).

## Project Structure

### Documentation (this feature)

```text
specs/147-merge-verdict-check/
├── plan.md
├── research.md
├── data-model.md
├── quickstart.md
├── contracts/
│   ├── verdict-entry-point.md      # CLI + fresh_verdict() contract
│   ├── merge-evidence-status.md    # status name, states, post-plan, overwrite rule
│   └── audit-enforcement.md        # audit entry additions, ruleset states
└── tasks.md                        # produced by the tasks stage
```

### Source Code (repository root)

```text
.github/scripts/
├── wc_merge_evidence.py            # + fresh_verdict(), `verdict` CLI, `post-plan` and
│                                   #   enforcement fields in run_audit; merger-only
│                                   #   conditions moved into evaluate() per kind
├── wc_merge_evidence_post.py       # NEW: validates a post-plan, posts/overwrites the status
├── board_merge.py                  # decide() reads fresh_verdict(); own conditions removed
├── lifecycle_merge_preconditions.py# evaluate() reads fresh_verdict(); switches stay
├── verify-merge-verdict-single-home.py  # NEW gate: no second copy of a condition (FR-005)
├── verify-merge-evidence-status.py      # NEW gate: posting workflow shape (FR-009/011/014/015)
├── verify-merge-evidence-ruleset.py     # NEW gate: ruleset file shape (FR-016, SC-007)
├── verify-merge-evidence.py        # extended: audit enforcement fixtures
├── fixtures/merge-evidence/        # + status/post-plan/ruleset/enforcement fixtures
└── tests/                          # unit tests for the above
.github/workflows/
├── wing-commander-merge-evidence-status.yml   # NEW posting wrapper (jobs verdicts, post)
├── wing-commander-merge-evidence.yml          # audit job gets the Administration-read App token
├── board-loop.yml                  # merge step: call fresh verdict; record verdict+head
└── lifecycle-review-gate.yml       # merge job: same
.github/rulesets/main-merge-evidence.json      # shipped, never applied
docs/setup.md, docs/reference.md, CLAUDE.md (owner-approved wording)
specs/125-…/contracts/merge-evidence-report.md,
specs/115-…/contracts/board-merge.md,
specs/062-…/contracts/readiness-and-merge.md   # live contracts amended (FR-022)
```

**Structure Decision**: extend the existing merge-evidence module rather than add a parallel evaluator (one home); add one small, separately testable poster script so the credential-holding job runs a minimal, auditable program.

## Complexity Tracking

None.

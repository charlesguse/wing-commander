# Implementation Plan: Candidate credential isolation

**Branch**: `spec/136-candidate-credential-isolation` | **Date**: 2026-12-04 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `specs/136-candidate-credential-isolation/spec.md`

## Summary

Main already isolates candidate code: `prepare-candidate`, `verify`,
`e2e-scaffold` and `e2e-agent` are credential-free; `prepare`, `e2e-stage` and
`act` are credentialed. This plan builds the remainder: a single result
validator (FR-003/004), a version-bump path allowlist (FR-005), the
failure-arm routing for every refusal (FR-013) including a gating
`e2e-stage` refusal (FR-007), a dedicated isolation gate with a job
classification register (FR-008/010), and the doc and contract amendments
(FR-012). Details: [research.md](research.md).

## Technical Context

**Language/Version**: Python 3 scripts, bash, GitHub Actions YAML

**Primary Dependencies**: existing composite actions, `actions/upload-artifact` / `download-artifact`, `run-local-gates.py` registry

**Storage**: artifacts (JSON envelope + payload); classification register JSON

**Testing**: fixture-driven gate self-tests under `.github/scripts/` (Principle VIII); `auto-update-spec-kit-tests/`

**Target Platform**: GitHub Actions runners

**Project Type**: CI workflow and tooling

**Performance Goals**: N/A

**Constraints**: no new job on runs with no candidate (FR-009); published `workflow_call` surface unchanged; comments are load-bearing (re-run gate suite)

**Scale/Scope**: one workflow (`auto-update-spec-kit.yml`), ~3 scripts, 1 gate, 3 docs

## Constitution Check

- I Guide: built through the pipeline. Pass.
- II Model tiering: no new agent steps. Pass.
- III GitHub-native: refusals reported on the issue. Pass.
- IV Automation-first: hold is removed by a maintainer as today. Pass.
- V Security: strengthens it; artifact content treated as data. Pass.
- VI Portability: no hardcoded repo names. Pass.
- VII Two interfaces: the updater is a wrapper; no published input, secret or output changes. Pass.
- VIII Green check: new gate registered, runs locally and in CI, every failure branch fixtured. Pass.
- IX Deterministic judgment: validation and allowlist are code. Pass.
- X Bounded autonomy: dependency-bump merge is unchanged. It still requires verification to pass. Pass.

Post-design re-check: pass; no Complexity Tracking entries.

## Project Structure

```text
specs/136-candidate-credential-isolation/
├── plan.md  research.md  data-model.md  quickstart.md
└── contracts/candidate-result.md

.github/scripts/
├── validate_candidate_result.py        # new (single home for FR-004)
├── check_version_bump_paths.py         # new (FR-005)
├── verify-candidate-credential-isolation.py   # new gate (FR-008)
├── candidate-job-classes.json          # new register
└── fixtures/candidate-isolation/       # per-branch fixtures
.github/workflows/auto-update-spec-kit.yml   # prepare, e2e-stage, act: validate + failure arm
.github/scripts/run-local-gates.py / gate registry   # register the gate
docs/reference.md
specs/027-.../contracts/auto-update-spec-kit-workflow.md
specs/034-.../contracts/e2e-verification-tier.md
```

**Structure Decision**: scripts beside the existing gates; no change to the
candidate jobs' credential posture.

## Complexity Tracking

None.

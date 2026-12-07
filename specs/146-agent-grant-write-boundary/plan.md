# Implementation Plan: Agent grants that cannot write under .git or apply labels

**Branch**: `spec/146-agent-grant-write-boundary` | **Date**: 2026-12-04 | **Spec**: [spec.md](spec.md)
**Issue**: #1505 (closes #1466 and #1488 when the gates land)

## Summary

Close three silent write-boundary gaps by grant, not by prompt:

1. **Git write options (FR-001..003).** Remove raw `git log`/`git diff`/`git show` grants from every agent step. Steps that use git reads call the read-only wrapper `.github/scripts/git_read.py` through a pristine copy the agent cannot edit. `wing-commander-tool-args` also appends denies for the three prefixes, so an adopter re-grant cannot reopen them.
2. **Act-agent label and issue writes (FR-004..006).** pr-conversation's act agent loses `gh issue create`, `gh issue edit`, `gh label create`, `gh api`, `gh pr edit` and any `gh pr create` form that can attach a label. A deterministic post-agent step creates and labels the new-spec issue from the agent's drafted title and body, and applies `permission-request` to the needs-permission PR. Intake's agent loses `gh issue edit` and `gh label create` on root lifecycles too, and its labelling moves to deterministic steps.
3. **Root-lifecycle write denies (FR-007/008).** `wing-commander-tool-args` always renders the `.claude/`, `.git/` and `.wing-commander-pipeline/` Edit/Write denies, whatever the project layout or `no-write-paths`.

One new gate (`verify-agent-grant-write-boundary.py`) checks all of it from the grant each agent receives, with a fixture for each named bypass.

## Technical Context

**Language/Version**: Bash (composite action steps), Python 3 (gates, wrapper), GitHub Actions YAML
**Primary Dependencies**: `wing-commander-tool-args`, `git_read.py`, `wc_gh_grant.py`, the `.wc-pristine-repo` pattern from board-loop.yml
**Storage**: N/A (files in the repository)
**Testing**: `python .github/scripts/run-local-gates.py <name>`; fixtures under `.github/scripts/fixtures/`
**Target Platform**: GitHub Actions runners, the pipeline repository and adopter repositories
**Project Type**: CI pipeline tooling (workflows, composites, gate scripts)
**Constraints**: Workflow comments are byte-compared by gates, so comment edits re-run the suite. Shared logic has one home. No private downstream names.
**Scale/Scope**: about 13 workflow files hold raw git read grants. Two (pr-conversation act, intake) change label behaviour. Four contracts and Gate 133 fixtures change.

No `NEEDS CLARIFICATION` markers remain in spec.md. Choices the spec leaves to the plan are in [research.md](research.md).

## Constitution Check

Gate: every principle must hold before Phase 0 and again after Phase 1.

| Principle | Result | Note |
|---|---|---|
| I. Guide | Pass | This repo adopts the boundary it publishes. |
| II. Cost-conscious tiering | Pass | No model change. |
| III. GitHub-native | Pass | Labels and issues stay GitHub objects. |
| IV. Automation-first | Pass | Deterministic steps replace agent actions. |
| V. Security (least privilege) | Pass, strengthens | Removes grants and appends denies after composition. Broad adopter grants (`Bash`, `Bash(git:*)`, `Bash(gh:*)`) remain an accepted residual gap, recorded in the contract. |
| VI. Portability | Pass | Pristine wrapper copy works under `.wing-commander-pipeline/` in adopter repos (research D2). |
| VII. Two interfaces | Pass | The published input contract is unchanged. The new denies narrow behaviour only for the named prefixes. |
| VIII. Green check means what it says | Pass | The gate reads the composed grant, and each fixture must fail it. |
| IX. Deterministic judgment | Pass | Issue creation and labelling move into deterministic code. |
| X. Bounded autonomy | Pass | Filing goes through a deterministic step, as the constitution requires. |

Post-design re-check: unchanged. No violations, so Complexity Tracking is empty.

## Project Structure

### Documentation (this feature)

```text
specs/146-agent-grant-write-boundary/
├── plan.md
├── research.md
├── data-model.md
├── quickstart.md
└── contracts/
    ├── agent-grant-boundary-gate.md
    └── contract-amendments.md
```

### Source Code (repository root)

```text
.github/actions/wing-commander-tool-args/action.yml   # always-rendered path denies; appended git/gh denies
.github/actions/<new> wing-commander-act-file-issue/  # deterministic new-spec / permission-request step (name settled in tasks)
.github/workflows/{clarify,plan,tasks,implement,finalize,cleanup,rebase,board-loop,intake,pr-conversation}.yml
.github/scripts/verify-agent-grant-write-boundary.py  # new gate
.github/scripts/verify-write-boundary.py              # Gate 133 empty-no-write-paths fixtures updated
.github/scripts/fixtures/agent-grant-write-boundary/  # one fixture per bypass
docs/reference.md                                     # gate listing (FR-010)
specs/{026,033,090,114}-*/contracts/                  # amended live contracts
```

**Structure Decision**: a new gate rather than extending Gate 93, so Gate 93's read-only check stays intact (spec assumption) while the new gate covers every agent step (research D3).

## Implementation Phases

1. **Tool-args (US3, FR-007/008).** Always add the three root denies piecewise, deduped on the normalized form. Append `Bash(git log:*)`, `Bash(git diff:*)`, `Bash(git show:*)`, `Bash(gh issue create:*)`, `Bash(gh issue edit:*)`, `Bash(gh label create:*)` as appended denies, but only for steps that opt in through an input (research D4), so stages that legitimately use them (watchdog, board-loop) are unaffected. Update the contracts and Gate 133 fixtures.
2. **Git grants (US1).** Drop the raw grants where unused. Elsewhere switch to the pristine wrapper grant. Update prompts that name `git log/diff` by hand (the tooling statement is rendered, so mostly automatic).
3. **Act agent and intake (US2).** Add the post-agent filing step. Reduce the act grant. Update the classifier prompt and `spinoff-routing.md`. Replace the artifact-url recovery that keys off the agent's report. Move root intake labelling to deterministic steps.
4. **Gate and docs (FR-009/010).** Add the gate with fixtures, register it in `run-local-gates.py` and `docs/reference.md`, repoint any waiver citing #1466 or #1488, and close both issues after the gate lands.

## Complexity Tracking

None.

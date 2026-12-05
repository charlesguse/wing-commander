# Contract: agent-grant-boundary gate

Script: `.github/scripts/verify-agent-grant-write-boundary.py`. Runs in the PR-time suite and is listed in `docs/reference.md` (FR-010).

## Checks (each names workflow, step and grant entry on failure)

1. **Git (FR-001/003)**: no agent step's effective allowed list holds `Bash(git log…)`, `Bash(git diff…)`, `Bash(git show…)` or bare `Bash`/`Bash(git:*)` in a repo-owned grant. The wrapper grant `python3 -I <pristine path>/.github/scripts/git_read.py` passes only when the path is the trusted copy. A look-alike path fails. `git status`, `git ls-tree` and `git branch` pass.
2. **Act routes (FR-004/006)**: no pr-conversation act grant holds `gh issue create`, `gh issue edit`, `gh label create`, `gh api`, `gh pr edit`, or a `gh pr create` not paired with the label denies.
3. **spec-request (FR-006)**: no agent grant in any workflow can put `spec-request` on an issue. PR-label grants are ignored by this check only.
4. **Root denies (FR-008)**: rendering `wing-commander-tool-args` with an empty project and `no-write-paths` omitting any protected path still yields `Edit(<path>**)`/`Write(<path>**)` for all three.
5. **Filing label (FR-005)**: no step that calls `wing-commander-act-file-issue` passes `label: spec-request`. The new-spec issue is filed as a `spec-proposal` (owner decision 2026-12-03, Maintenance backlog line bl-cd9207b6); only the owner applies `spec-request`.

## Fixtures (FR-009), one per bypass, each must fail the gate

| Fixture | Bypass |
|---|---|
| `git-log-output-git-config` | write-capable step with `Bash(git log:*)` |
| `clarify-git-diff-output` | clarify grant with `Bash(git diff:*)` |
| `act-route-issue-create` | act route holding an issue-create or label-write grant (also `gh api`, `gh issue edit`) |
| `act-route-pr-label` | act route holding `gh pr edit` or label-capable `gh pr create` |
| `root-overridden-no-write-paths` | root lifecycle, `no-write-paths` omitting a protected path |
| `intake-root-label-grant` | intake agent holding `gh issue edit` or `gh label create` |
| `filing-step-spec-request` | the deterministic filing step labelling the new-spec issue `spec-request` |

Plus passing fixtures: the fixed workflows, a wrapper grant, a raw `git status`.

## Accepted residual gap

Broad adopter grants (bare `Bash`, `Bash(git:*)`, `Bash(gh:*)`) are not stopped by prefix denies. The contract records this, as spec 114's containment contract does.

# Data Model: Agent grants write boundary

## Agent grant
- **Fields**: workflow, job, step, `allowed` (list), `disallowed` (list), origin (`literal`, `composite-default` or `input-default`).
- **Rule**: the gate evaluates the composed value, not the literal text, so a deny appended by `wing-commander-tool-args` counts.

## Protected path set
- `.claude/`, `.git/`, `.wing-commander-pipeline/`.
- Always rendered as `Edit(<normalized>**)` and `Write(<normalized>**)`, and named once in the write-paths statement.
- A caller's `no-write-paths` and a subfolder project add paths. They never remove these.
- Deduped on the normalized form (`normalize-write-path-prefix.sh`).

## Protected command set (always-deny-tools)
| Subject | Prefixes |
|---|---|
| Git write-to-file | `Bash(git log:*)`, `Bash(git diff:*)`, `Bash(git show:*)` |
| Issue and label write (act agent, intake) | `Bash(gh issue create:*)`, `Bash(gh issue edit:*)`, `Bash(gh label create:*)`, `Bash(gh api:*)` |
| PR label write (act agent) | `Bash(gh pr edit:*)`, label-bearing `gh pr create` forms |

Raw `git status`, `git ls-tree` and `git branch` are not in the set.

## Protected label set
- `spec-request` (minimum). Applied only by deterministic steps and the owner. A PR label is out of scope for the FR-006 check and in scope for the FR-004 check on act routes.

## Act route
- One of: fold, new-spec, small-unrelated-change, manual-step-permission and its variants.
- **State**: `drafted` (the agent wrote title and body) → `filed` (deterministic step created the issue or PR and labelled it) or `skipped` (no draft, nothing created).

## Filing request (input to the deterministic step)
- `route`, `title`, `body`, `label`, `kind` (`issue` or `pr-label`), `target` (the PR number, for `pr-label`).
- **Validation**: non-empty title and body for `issue`. `label` must be in the route's allowed set (`spec-request`/`spec-proposal` for new-spec, `permission-request` for needs-permission).
- **Output**: `url`, which pr-conversation's artifact-url recovery reads.

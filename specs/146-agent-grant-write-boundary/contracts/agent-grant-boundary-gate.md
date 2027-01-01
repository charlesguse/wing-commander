# Contract: agent-grant-boundary gate

Script: `.github/scripts/verify-agent-grant-write-boundary.py`. Runs in the PR-time suite and is listed in `docs/reference.md` (FR-010).

## Checks (each names workflow, step and grant entry on failure)

A step's effective grant is its allowed list minus its `always-deny-tools` (check 6 proves the action renders those whatever the caller overrides). A `default-disallowed-tools` entry is not subtracted: `disallowed-tools-override` replaces it and an extra-allowed copy drops it. `Bash(*)` and `Bash(:*)` count as bare `Bash`.

1. **Git (FR-001/003)**: no agent step's effective allowed list holds `Bash(git log…)`, `Bash(git diff…)`, `Bash(git show…)` or bare `Bash`/`Bash(git:*)` in a repo-owned grant. The wrapper grant `<pristine path>/git_read.py` passes only when the path is the trusted copy, run by its own path. A look-alike path fails, and so does a grant, a prompt or a composite's prompt text that runs it through `python3`. `git status`, `git ls-tree` and `git branch` pass.
2. **Act routes (FR-004/006)**: no pr-conversation act grant holds `gh issue create`, `gh issue edit`, `gh label create`, `gh api`, `gh pr edit`, or a `gh pr create` not paired with the label denies.
3. **spec-request (FR-006)**: no agent grant in any workflow can put `spec-request` on an issue. PR-label grants are ignored by this check only.
4. **Root denies (FR-008)**: rendering `wing-commander-tool-args` with an empty project and `no-write-paths` omitting any protected path still yields `Edit(<path>**)`/`Write(<path>**)` for all three.
5. **Filing label (FR-005)**: no step that calls `wing-commander-act-file-issue` passes `label: spec-request`. The new-spec issue is filed as a `spec-proposal` (owner decision 2026-12-03, Maintenance backlog line bl-cd9207b6); only the owner applies `spec-request`. A `kind: pr-label` call passes a `head-ref` (the branch the stage named for the leg); the step that produces its `target`, when it recovers the URL with `gh pr list`, filters `--head` on that same ref and never on title. A `kind: issue` call in a matrix job passes a `dedupe-key` naming `matrix.`. `--self-test` runs the composite's pr-label path against a stub `gh`: a PR whose head is not `head-ref` is not labelled.
6. **Always-deny renders (FR-004/006)**: rendering `wing-commander-tool-args` with `always-deny-tools`, a `disallowed-tools-override`, and the same entries as `extra-allowed-tools` still yields every always-deny entry in disallowed-tools.
7. **File writes**: a file grant is an `Edit(<path>)` rule for the checkout (`Edit(./**)`) or for one named temp file. A bare `Edit`/`Write`, `Edit(*)`, a folder outside the checkout, a wildcard there and any `Write(<path>)` (Claude Code matches none) fail. An agent step's prompt and each tool list it can run with name the same temp files; pr-conversation's two act lists each hold the files of their own route. An agent that runs `gh pr create` is granted a `*pr-body.md` file for `--body-file`.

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
| `filing-step-pr-label-no-head-ref` | the pr-label filing step with no `head-ref` |
| `filing-step-recovery-by-title` | the label target recovered by PR title, not by head ref |
| `filing-step-run-id-dedupe` | a matrix job's issue filing keyed on the run id alone |
| `bash-star-grant`, `bash-colon-star-grant` | `Bash(*)` / `Bash(:*)`, bare Bash in another spelling |
| `default-deny-not-counted` | a raw git grant cancelled only by a `default-disallowed-tools` entry an override replaces |
| `always-deny-dropped-by-override` | a compose step that drops always-deny when an override is set |
| `interpreter-push-path`, `interpreter-read-path` | `git_push.py` or `git_read.py` granted through `python3` |
| `interpreter-read-prompt` | a prompt that runs `git_read.py` through `python3` |
| `files-bare-edit`, `files-bare-write`, `files-star-edit` | a file grant that names no folder |
| `files-absolute-folder`, `files-parent-folder`, `files-temp-folder`, `files-temp-folder-itself` | a file grant outside the checkout that is not one named temp file |
| `files-path-write`, `files-workspace-one-slash` | a grant that matches nothing: `Write(<path>)`, and an absolute path with one leading slash |
| `files-commit-file-not-granted`, `files-prompt-file-not-granted`, `files-one-list-missing` | a temp file the prompt names and a tool list does not grant |
| `files-grant-not-in-prompt` | a granted temp file the prompt does not name |
| `files-pr-create-no-body-file` | `gh pr create` with no temp file for the body |

Plus passing fixtures: the fixed workflows, a wrapper grant, a raw `git status`.

## Accepted residual gap

Broad adopter grants (bare `Bash`, `Bash(git:*)`, `Bash(gh:*)`) are not stopped by prefix denies. The contract records this, as spec 114's containment contract does.

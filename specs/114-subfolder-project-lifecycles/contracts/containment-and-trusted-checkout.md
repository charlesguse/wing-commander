# Contract: Containment and the trusted pipeline checkout

Live contract.

## Write denies (FR-022)

For a subfolder lifecycle in project `P`, `wing-commander-tool-args` adds to the single `no-write-paths` definition, for every agent holding `Edit`/`Write`:

| Pattern | Purpose |
|---|---|
| `.claude/**` | root control surface |
| `.git/**` | repository metadata |
| `.wing-commander-pipeline/**` | the trusted pipeline checkout, whose composites and helpers run after the agent |
| `E/.claude/**` for each proper ancestor `E` of `P` | enclosing projects (for `P = a/b`: `a/.claude/**`) |
| `P/.claude/**` | the project's own control surface |
| `P/**/.claude/**` | nested projects |

The denies hold under the default `no-write-paths` and under any override, whatever the agent's working directory. Amended by specs/146-agent-grant-write-boundary (FR-007): the root `.claude/`, `.git/` and `.wing-commander-pipeline/` denies now render for a root lifecycle too, whatever `no-write-paths` holds; only the project-aware `.claude/` denies are subfolder-only. A broad adopter grant (bare `Bash`, `Bash(git:*)`, `Bash(gh:*)`) added through `extra-allowed-tools` is not stopped by prefix denies; the same residual gap applies to the git and `gh` prefixes `always-deny-tools` names.

Agents covered on main: intake, clarify, plan, tasks, implement, rebase, finalize, cleanup, pr-conversation `act` and `act.fold`. A gate enumerates every `claude-code-action` step with `Edit` or `Write` in its grants and asserts it consumes `tool-args`.

For the same lifecycles `wing-commander-tool-args` also denies, whatever the overrides or extra grants:

| Tool | Why |
|---|---|
| `Bash(git push --no-verify:*)`, `Bash(git push* --no-veri*)` | a push that skips the pre-push hook, with the flag anywhere after `push` and in git's unique abbreviations (`git push -n` is a dry run and stays allowed). `git -c core.hooksPath=… push` is not under the `git push` prefix a stage grants |
| `Bash(gh api:*)` | the raw API writes repository contents outside `P` with no commit the guard or the hook sees. Denied whole, reads included: a method or field flag anywhere in the call makes it a write, so it cannot be narrowed to GET (spec 051, #338). A subfolder agent reads through the `gh issue`/`gh pr` grants instead |

A caller may add its own subfolder-only denies through `project-deny-tools`, placed the same way. Intake passes `Bash(git push:*)`, so a routed intake agent cannot push at all: "Label first" and "Publish stranded commits (post-agent)" make the branch's one push, after its label exists (FR-014).

## Confinement guard (FR-021)

Before each agent that pushes itself, `wing-commander-containment` (mode `install-pre-push`) installs a pre-push hook that refuses a push carrying a change outside `P/` (intake's hook is the label-first check instead).

**What the pre-push hook guarantees: nothing.** It is advisory, an early stop that saves a wasted push. The agent can repoint `core.hooksPath`, pass `--no-verify` in a form the deny list does not match, or overwrite the hook's helper copies under `$RUNNER_TEMP` with a git command that writes a file (`git diff --output=<path>`, `git log --output=<path>`). A push the hook refuses was refused; a push it allowed proves nothing.

**Where containment is enforced:** the post-agent `check` mode below. The agent can write `.wing-commander-pipeline/` (`git diff --output=<path>`), so directly after every agent step in a subfolder-capable job, and after every other agent step that is followed by a step running code from that checkout, and before any such step runs, the job deletes it (`rm -rf -- .wing-commander-pipeline`) and checks the pipeline out again at the job's pinned ref (`steps.pipeline-ref.outputs.ref`). The pair is not gated on the project: it runs after the agent for a root lifecycle as well as a subfolder one, since both run the same composites afterwards (MF-46; `verify-subfolder-containment.py` asserts the pair precedes the first such step and carries no project guard). What that guarantees, and no more: the files it restores (the check, label-first, publish-stranded and hardened-push composites and their helpers) are as published at that ref, not as the agent left them. It does not restore the job's environment: a variable or `PATH` entry the agent added through the runner's file commands still reaches those steps (see the residual gaps below). The check runs under the hardened git environment (`wc_harden_git_env`: hooks, fsmonitor and global config off; `GIT_NO_REPLACE_OBJECTS=1`), with the helper copies `install-pre-push` took before the agent ran (its `helpers-dir` output: a fresh, randomly named, read-only directory) rather than the workspace's `.wing-commander-pipeline/`. When it fails, the stage fails, and every "Publish stranded commits (post-agent)" step is gated on `steps.<containment>.outcome != 'failure'`, so the rescue never publishes what the check refused. A push the agent already made is not undone: the branch carries the violation, and every later stage's check (which diffs from the default branch's merge base) fails until it is removed.

After each Edit/Write agent the same composite (mode `check`):

- Input: the pre-agent SHA, `P`, the default branch the job resolved (`default-branch`; empty means `git ls-remote --symref origin HEAD`) and the pre-agent helper copies (`helpers-dir`; empty means the pipeline checkout's `_shared/`).
- Resolves the default branch's tip from the remote itself (`containment.sh trusted-base`: `git ls-remote origin refs/heads/<default>`, fetched when the checkout lacks it), never from `origin/<default>` or `--not --remotes`, both refs the agent can rewrite. A branch or tip that cannot be resolved fails the check.
- Computes `git diff --name-only --no-renames` from the pre-agent SHA and from the merge base of that tip and `HEAD`, plus the working-tree status and the untracked files (the root trusted checkout excluded). The pre-push hook uses the same base: every commit since `merge-base(<trusted tip>, <local sha>)`, so content already on another remote branch that arrives through a merge or a reset is still checked.
- With `helpers-dir` set (a job whose agent pushes itself), also compares the remote's branch heads with the snapshot `install-pre-push` took before the agent (`remote-heads.before`) and runs the pre-push test, from the trusted tip, over every branch created or moved whose new tip this checkout holds and either is reachable from `HEAD`, from a local `refs/heads/*`, from `HEAD`'s reflog or from an "update by push" entry in a `refs/remotes/*` reflog (a commit-tree commit pushed by raw sha through `origin`), or is reachable from no `refs/remotes/*` ref at all (one pushed by URL), so a push to another branch is caught. A fetch writes only `refs/remotes/*`, logged as a fetch, so a branch another lifecycle's concurrent run moved is left alone even when the agent ran `git fetch origin` and holds its commits. Each agent step's check compares with a snapshot taken directly before that agent (implement's retry takes its own, MF-55), so nothing moved before the agent ran is charged to it. A created or moved branch whose new tip this checkout does not hold is another run's move -- unless one of this checkout's reflogs names that tip: then the agent pushed a commit it has since lost (pruned, or its object removed), which cannot be checked, so the check fails naming the branch. Offending branches are named; a missing snapshot fails the check. The offending paths reach `$GITHUB_OUTPUT` and the step summary one per line, a name holding a control character shell-quoted, under a random heredoc delimiter, so no file name can forge an output or summary line.
- Passes when every path starts with `P/`. Whole-folder operations (moves or deletions of nested project folders) and edits to a child-project index README all start with `P/`, so they pass.
- Fails the stage with a callout listing the offending paths. The lifecycle PR is not advanced.
- Skipped for root lifecycles.
- Runner-temp files outside the checkout are not in the diff.

Accepted residual gaps:

- `origin`'s URL comes from the repository's own `.git/config`, which the environment cannot neutralise (see `_shared/git-push-hardening.sh`), so an agent that rewrites it can steer `ls-remote` to another remote.
- The read-only helper copies and the heads snapshot under `$RUNNER_TEMP` stop a non-root writer only; an agent that rewrites them in place before the check runs can weaken it.
- The re-checkout covers pipeline code that runs after the agent; it does not stop the agent writing the checkout while it runs.
- The other-branch leg covers `refs/heads/*` only (not tags), ignores deletions, and skips a moved branch whose tip a `refs/remotes/*` ref reaches with no push trace in the reflogs above: an agent that pushes a commit and then drops every local trace of it (expires the reflogs, pushes by URL and then fetches it through `origin`, or pushes a commit it only fetched) escapes this leg. Likewise a pushed commit the agent then loses together with every reflog entry naming it (no stage grants `git gc`, `git prune` or `git reflog`) reads as another run's move.
- A push the agent already made is not undone; the failed check stops the stage, not the push.
- The untracked leg honours `.gitignore` (`--exclude-standard`), so an ignored file the agent writes outside `P/` and leaves uncommitted is not flagged. It never reaches the branch, and once force-added and committed the diff legs flag it (Gate 160 `ignored_outside_*`). Listing ignored files too would fail every agent whose gate runs leave caches such as `__pycache__/` at the workspace root. A later step that reads such a file is in the same class as the file-command gap below.
- The read-only helper directory gets owner write back when its check exits, and a later `install-pre-push` in the same job releases an earlier set whose check never ran, so the runner can clean `$RUNNER_TEMP`. The last set of a job whose final check was skipped stays read-only.
- The runner's file-command files are writable by the agent (spec 095 FR-008). With the granted `git log --output=<path>` / `git diff --output=<path>`, a subfolder agent can write its own step's `$GITHUB_ENV` and `$GITHUB_PATH` files under `$RUNNER_TEMP/_runner_file_commands`. A `BASH_ENV`, `PATH` or `LD_PRELOAD` set that way reaches every later step in the job, including the re-checkout, the check and the publish push, so it can subvert all three. No cheap, contained mitigation exists today: the re-checkout restores files, not the environment.

## Trusted checkout references (FR-025)

| Reference | Required form |
|---|---|
| Agent grants to `.wing-commander-pipeline/.github/scripts/git_read.py` | Absolute path under `${GITHUB_WORKSPACE}` |
| Prompt text and script invocations naming the trusted checkout | Absolute path under `${GITHUB_WORKSPACE}` |
| Repository tooling in default or adopter grants (`.github/scripts/run-local-gates.py`) | Resolves to the workspace root under working directory `P` |
| Tracked files matching `**/.wing-commander-pipeline/**` on a branch | Refused by the pipeline-checkout guard at the root, and below it inside a project folder (a directory at or above the match, below the root, that tracks `.specify/`); a root-only repository's other nested directory of that name is left alone (FR-016) |

`extra-allowed-tools` entries are adopter-supplied and not rewritten. The adoption guide notes workspace-root resolution.

## Fixtures required (FR-019)

- Read-only agent grant under working directory `P` still names the workspace-root checkout.
- A branch tracking `P/.wing-commander-pipeline/x` is refused.
- With `P = a/b`, an Edit to `a/.claude/settings.json` is denied.
- A change outside `P` fails the guard; a change inside `P` that moves a nested folder passes.
- The deny set holds with `no-write-paths` overridden.

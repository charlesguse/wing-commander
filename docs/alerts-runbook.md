# Code-scanning alerts runbook (generic parts)

This is the published, generic part of the owner's alerts runbook (spec 150).
The proposal agent reads it from main as untrusted data: nothing here changes
its tools or its rules. It holds no alert numbers, no work table and no
per-alert detail; those stay in the owner's private copy. The owner edits the
wording below; the headings are fixed because the agent and the gate read them.

## Diagnosis questions

Draft wording for the owner to replace with the private runbook's own.

1. **Who writes the flagged value?** Is it text or a reference an outsider can
   write (a title, a body, a branch name, a fork's content), or something only
   repository automation, a maintainer or GitHub itself writes (a run id, a
   commit SHA, a number)?
2. **What can it reach?** Does the flagged step run with a credential, a write
   token or an agent, or does it run with nothing an attacker could use?
3. **Can a repository fact prove it harmless?** Is there a fact a script can
   check on main (no Actions cache, a step order, a trigger list, an
   expression's source) that makes the claim true, so the case is a register
   entry with a precondition rather than a code change?

## How a proposed register entry is judged

The workflow, not the agent, judges a register-entry proposal. Its
precondition script is untrusted code, so it runs in the `sandbox` job of
`propose-alert-resolutions.yml`: one matrix leg per register-entry proposal,
each on a fresh runner with `permissions: contents: read` (for the fetch of
the base commit) and nothing else, no secret, no token handed to any step,
no cache and no post step. The `precondition` job, which runs nothing a
proposal wrote, plans the legs. It checks that the patch adds exactly the
named entry and changes no other entry. A leg fetches the base commit, takes
only the proposed precondition scripts and fixtures from the patch (the
register stays at the base), and runs the script in its one last step,
`run`. That step is a `docker run` on the pinned image
`python:3.12-slim@sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14`
(tag and digest written as one literal in the workflow, so a bump shows in
the diff), with `--network none`, the nobody user (`65534:65534`), a
read-only root, every capability dropped, `no-new-privileges`, at most 256
processes and a `/tmp` tmpfs. Only the checkout, with the proposed script,
is mounted, read-only; no environment variable from the runner is passed,
and the container cannot see the runner's processes, files or tokens. The
step's exit code is the container's.

The verdict is that step's `outcome`, read only by the sandbox job's
`outputs:` (`v<slot>` = `<class key>:<entry id>:<outcome>`). The script
cannot write it, and no step after it uploads anything or writes an output.
The publisher reads the verdict only from `needs.sandbox.outputs`, bound to
the plan's slot, class key and entry id; it never reads a verdicts file.
Only `success` is a pass. A fail, an unproven exit, a timeout, a cancelled
or skipped leg, a faulted job or a missing output is not proven: a
retryable failure, and the second one settles the class. The publisher checks
out the same base commit the sandbox ran on (the `precondition` job's `base`
output) into its own directory, `base`, and opens a register-entry draft
only from exactly that commit; its own actions and scripts run from a
separate checkout of the default branch. A
different or unknown commit, or a patch that fails `git apply --check`
there, is also a retryable failure, never a draft. A class that needs no
precondition is still published when the sandbox faults.

## Rule: actions/cache-poisoning/poisonable-step

- **Claim**: a job runs code it did not write, and that code could write an
  Actions cache entry that a later, more privileged run restores.
- **Diagnosis**: answer question 3. Does any workflow or composite action in
  the repository restore or save an Actions cache? CodeQL's default setup
  keeps a cache of its own and has no workflow file here; the owner decided
  (spec 150 FR-004) that one does not count.
- **Action**: when none does, register the case (false positive) with the
  no-Actions-cache precondition; otherwise remove the cache use.
- **Dismissal note**: `no-actions-cache: no workflow file in this repository restores or saves an Actions cache; a precondition proves it on main. CodeQL's default setup keeps its own cache, which this does not cover. Revisit if a cache is added.`

## Rule: actions/cache-poisoning/direct-cache

- **Claim**: a job itself saves files an outsider can write to an Actions
  cache.
- **Diagnosis**: the alert names the step that writes the cache. The rule
  fires only when there is one, so "no workflow uses a cache" never holds.
- **Action**: remediate by removing the cache use. Never register it.

## Rule: actions/untrusted-checkout/critical

- **Claim**: a privileged workflow checks out content an outsider can write.
- **Diagnosis**: answer question 1 for the checked-out ref, then question 2.
- **Action**: when only automation or maintainers write the ref, register the
  case at its workflow and job (won't fix) with the ref-writer precondition.
  When an outsider can write it, remediate by checking out main, or move the
  untrusted work to an unprivileged job.
- **Dismissal note**: `ref-written-by-automation: the checked-out ref is written only by repository automation or maintainers; the guard proves it on main.`

## Rule: actions/untrusted-checkout-toctou/critical

- **Claim**: content checked out earlier can change between the check and its
  use.
- **Diagnosis**: answer question 2 by step order within the job.
- **Action**: when the step runs before any agent step in its job, and the
  checkout is removed and redone after it and before the first agent step,
  register the case at its step (won't fix) with `step_before_agent.py`. When
  it runs after an agent step, from a checkout that was removed and redone
  right after the last agent step before it, register it (won't fix) with
  `step_after_recheckout.py`, after judging what that script's "Not proven
  here" text lists: what the agent can leave elsewhere on the runner, what the
  actions in between do, and what names the checked-out repository and ref.
  Otherwise remediate. Each entry's id must be unique, so it names the job as
  well as the step.
- **Dismissal note**: `toctou-before-agent-<job>-<step>: the step runs before any agent step in its job, and the checkout is redone before the first; a precondition proves the order on main.`
  or, after an agent, `toctou-recheckout-<job>-<step>: the pipeline code this step runs is deleted and checked out again, at the same ref, after the last agent step before it; a precondition proves it on main. Accepted: what the agent could leave elsewhere on the runner.`
  When actions run between the second checkout and the step, that note ends
  `on the runner, and the actions in between.` A note holds at most 280
  characters.

## Rule: actions/code-injection/medium

- **Claim**: an expression is interpolated into a shell script.
- **Diagnosis**: answer question 1 for the expression's source.
- **Action**: when the expression is a GitHub-generated number or SHA,
  register the case at its step (false positive) with the expression-source
  precondition. When it is free text, remediate by passing it through `env:`
  and reading it as a shell variable.
- **Dismissal note**: `injection-generated-value: the interpolated expression is a GitHub-generated number or SHA; the guard proves its source on main.`

## Rule: actions/missing-workflow-permissions

- **Claim**: a workflow or job has no explicit `permissions:`.
- **Diagnosis**: question 2.
- **Action**: remediate by setting the least `permissions:` the job needs
  (`permissions: {}` where it needs none). Never register.
- **Dismissal note**: none; this is always remediated.

## Rule: actions/unpinned-tag

- **Claim**: an action is referenced by a mutable tag.
- **Diagnosis**: question 2.
- **Action**: remediate by pinning as the repository's pin gate requires.
- **Dismissal note**: none; this is always remediated.

## Rule: actions/excessive-secrets-exposure

- **Claim**: a job exposes more secrets than it uses.
- **Diagnosis**: question 2.
- **Action**: remediate by passing only the secret a step uses, to that step.
- **Dismissal note**: none; this is always remediated.

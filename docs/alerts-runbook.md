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

## Rule: actions/cache-poisoning/direct-cache

- **Claim**: a workflow restores a cache an attacker could have poisoned.
- **Diagnosis**: answer question 3. Does any workflow or composite action in
  the repository restore or save an Actions cache?
- **Action**: when none does, register the case (false positive) with the
  no-Actions-cache precondition; otherwise remove the cache use.
- **Dismissal note**: `no-actions-cache: no workflow in this repository restores or saves an Actions cache; the gate proves it on main.`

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
- **Action**: when the step runs before any agent step in its job, or after
  the checkout is removed and redone, register the case at its step (won't
  fix) with the step-order precondition; otherwise remediate.
- **Dismissal note**: `toctou-before-agent: the step runs before any agent step in its job, or after the checkout is removed and redone; the guard proves the order on main.`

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

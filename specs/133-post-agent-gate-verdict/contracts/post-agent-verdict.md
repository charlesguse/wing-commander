# Contract: post-agent verdict (live; fixed like code)

## Jobs in `implement.yml`

- `implement-finish` (spec 145 moved these from the `implement` job, which
  the escalation retry's own jobs now follow) — outputs: `tasks-converged`
  (today's tasks-only reading), `handoff`, `routed`, `truncated`,
  `head-sha`, plus the values `implement-dispatch` needs. Neither it nor
  `implement` dispatches.
- **Published head** (spec 145 FR-015): `head-sha` is the head this cycle
  published -- `implement-retry-publish`'s push when a retry ran, else the
  cycle's own -- read back from the spec branch by `implement-finish`'s
  `branch-advance` step after every publish job has finished
  (`implement-finish` needs `implement-retry-publish`). Its own
  lifecycle-record commit may sit on top of it.
- `gate-suite-implement-post` — `needs: [implement-finish]`;
  `if: !cancelled() && needs.implement-finish.result == 'success' &&
  (needs.implement-finish.outputs.tasks-converged == 'true' ||
  needs.implement-finish.outputs.handoff == 'true')`; `permissions: contents: read`;
  no App token, no `environment:` secrets; same `runs-on`/`container` as
  `gate-suite-implement-cycle`; `timeout-minutes: 30`; composite input
  `suite-timeout-minutes: "25"` (budget < timeout); outputs `script-exists`,
  `ready`, `missing`.
- `implement-dispatch` — `needs: [implement-finish, gate-suite-implement-post,
  gate-suite-implement-cycle]`;
  `if: !cancelled() && needs.implement-finish.result == 'success' &&
  needs.implement-finish.outputs.final-ok == 'true'`; holds the App
  token; reads the verdict with `wing-commander-gate-verdict`
  (`site: implement-post`, `expected-head-sha: needs.implement-finish.outputs.head-sha`,
  `gate-job-result`). Publishes the final `converged`. When the post job
  never reached the prepare composite (`script-exists` empty), whether the
  repository has a suite is read off this job's own checkout of the same
  trusted commit, so a repository with no suite still converges on tasks
  alone (FR-013). Its lifecycle-issue note is `continue-on-error`: a
  comment that fails to post never strands the dispatch (FR-014).
- `stalled` — also `needs: implement-dispatch`; a failed `implement-dispatch`
  reaches its abnormal-termination arm, named as the failed post-agent step
  (`Dispatch next step (implement-dispatch job)`), as a failed dispatch in
  the implement job did before.
- `fold-turn-release` — also `needs: implement-dispatch`, so the fold turn
  is held until the cycle's hand-off is done.

## workflow_call outputs

`converged` is sourced from `jobs.implement-dispatch.outputs.converged`.
Other outputs keep their names.

## Decision rule

See `data-model.md` table. Any unreadable input → not converged when the
repository has a suite and the cycle would converge.

**Missing prerequisite** (spec 145 FR-012, amending the table's
missing-prerequisite row): when the repository has a suite and
`gate-suite-implement-post` ran (`result == 'success'`) but reported
`ready != 'true'`, the verdict is `fail` with reason
`gate-suite prerequisite missing: <missing>`. That gap, or the same gap in
`gate-suite-implement-cycle` (`script-exists == 'true'`, `ready != 'true'`),
on a cycle that did not converge sets `prereq-stop`. Below the cap,
"Dispatch next step" then posts one lifecycle-issue comment whose first line
is `<!-- wing-commander:gate-suite-prerequisite-stop -->`, naming the
prerequisite, and dispatches nothing (it used to dispatch the next cycle).
At the cap the hand-off is unchanged. While that marker is the newest of it
and `<!-- wing-commander:gate-suite-prerequisite-stop-cleared -->` among bot
comments, the implement job's idempotency guard no-ops a dispatch a bot
triggered; a dispatch a person triggered posts the clear marker and runs. A
gate job that died is not a missing prerequisite, and a repository with no
suite is never stopped.

## Stall hand-off to finalize

Before dispatching finalize with `converged=false` on a `handoff=true` cycle,
`implement-dispatch` posts one comment on the lifecycle issue starting
`<!-- wing-commander:post-agent-verdict -->` carrying outcome, head and the
fenced first failing gate (or "no verdict produced: <reason>"). The same note
is posted on every other hand-off to finalize with `converged=false` (the
iteration cap, where the post job did not run), and the non-convergence note
below starts with the same marker, so the newest marker comment is always the
handing-off cycle's own. Finalize reads the newest such comment and includes
it in the final PR body. Finalize's `workflow_dispatch` inputs are unchanged.

## Non-convergence rendering

Lifecycle comment and step summary name "post-agent full suite" and quote the
first failing gate in a fence, distinct from the unchecked-tasks reason.

## Cycle outcome record (watchdog artifact)

The implement job's "Record cycle outcome for watchdog" step writes its
`converged` field before the post-agent job runs, so it keeps the
**tasks-only** reading (the `tasks-converged` value). The final decision is
the `converged` output of `implement-dispatch` (the workflow_call output) and
the lifecycle comment it posts; the watchdog artifact's `converged` is a
signal about the agent's own report, not the cycle's final verdict (FR-006,
partial, by decision).

## Gate invariants

- `verify-gate-suite-credential-free.py`: `gate-suite-implement-post` holds
  `contents: read` only and no App-token step; `implement-dispatch` is its
  registered reader.
- No `run-local-gates.py` invocation in `implement-dispatch`.
- The dispatch step exists exactly once in `implement.yml`, in
  `implement-dispatch` (`verify-implement-post-verdict.py`, Gate 193, which
  also pins the post job's `if:` and budget, the `converged` output's
  source, finalize's inputs, the reason strings and the by-name guidance,
  runs the "Decide convergence" script under bash against every row of
  data-model.md's "Cycle decision" table, and pins the `stalled` and
  `fold-turn-release` edges and the tolerated issue note, the published
  head the verdict is bound to, and the missing-prerequisite stop).

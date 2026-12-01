# Contract: the agent-ran signal and its stall-path consumption

**Files**: all 8 sweep-stage workflows (publication); `implement.yml`,
`finalize.yml`, `clarify.yml`, `intake.yml`, `pr-conversation.yml`,
`tasks.yml` (consumption, via each stage's existing `stalled`/survivor job
and the shared `wing-commander-chain-stop-notice` composite, spec 041).

## Publication (every job with at least one agent step, all 8 stages)

Immediately after each agent step, before the credential refresh
(contracts/wing-commander-context-relay.md), an `if: !cancelled() &&
steps.<agent-id>.outcome != 'skipped'` step invokes the shared
`wing-commander-agent-ran-signal` composite (CLAUDE.md single-home rule;
maintainer review of PR #407):

```yaml
- name: Record agent-ran signal
  if: "!cancelled() && steps.<agent-id>.outcome != 'skipped'"
  id: agent-ran
  uses: ./.wing-commander-pipeline/.github/actions/wing-commander-agent-ran-signal
  with:
    agent-outcome: ${{ steps.<agent-id>.outcome }}
```

Corrected from this contract's original design (maintainer review of PR
#407): the value passed is `steps.<agent-id>.outcome`, never `.conclusion`.
The agent step itself already carries `continue-on-error: true` (spec 037),
which rewrites a real failure's `.conclusion` to `success` — only
`.outcome` preserves the true result, so reading `.conclusion` here would
have signaled a failed agent as having run to completion.

The job's `outputs:` block gains:

```yaml
agent-ran:
  value: ${{ steps.agent-ran.outputs.ran }}
agent-conclusion:
  value: ${{ steps.agent-ran.outputs.conclusion }}
```

For a job with more than one agent step (`implement.yml`), each agent
step's own `agent-ran`-shaped step shares neither `id` nor step name
verbatim (`agent-ran-cycle` / `agent-ran-retry` / `agent-ran-progress`) but
all three write to the *same* `$GITHUB_OUTPUT` keys the job output maps
from — the last one to run wins, by construction (research.md D3), which is
what "the most recent agent step that ran" requires.

No field carries model-authored text (FR-014). `conclusion` is one of the
three enum values GitHub Actions itself assigns
(`success`/`failure`/`cancelled`) — never free text, never copied from the
agent's own output.

The composite also publishes `started` (#889/#972): `'false'` only when
the agent step's outcome is `failure` AND its execution transcript
(`transcript-path`, defaulting to the same
`${{ runner.temp }}/claude-execution-output.json` that
`wing-commander-agent-verdict` and `wing-commander-metrics-summary` read) is
absent or empty — the agent action failed in its own setup (run
37866026318: its runtime install failed on an image without `unzip`)
before the agent started. Any other outcome, or a non-empty transcript,
reads `'true'`; only the file's presence is checked, never its content, so
`started` is a boolean, not prose. A stale transcript left by an earlier
agent step in the same job reads `'true'`, which only keeps the pre-existing
agent-ran wording. The six consuming stages publish it as a job output
alongside the other two, with the same most-recent-wins `||` chain where a
job has more than one agent step -- except implement's progress composer,
which runs only after a cycle or retry succeeded and never pushes, so its
own setup failure must not erase that cycle's work (FR-015); implement's
`agent-started` reads the retry and cycle signals only:

```yaml
agent-started:
  value: ${{ steps.agent-ran.outputs.started }}
```

## Consumption (the six stages with an existing survivor job)

Inside each survivor job's existing "Determine which dependency did not
start" step (spec 041's `id: reason`), two new branches are inserted ahead
of the existing fallback (corrected from this contract's original single-
branch design — maintainer review of PR #407, FR-004/FR-011/SC-003):

A named failure always outranks the credential-only diagnosis (third
maintainer review of PR #407: the original precedence had the credential
branch wrongly outrank a real, later, named failure and discard the named
step when both were known):

An agent action that failed before its agent started outranks all of
them (#889/#972): every post-agent step that fails after it is a
consequence, so a named one is kept only as trailing context:

```text
when needs.<entry-job>.outputs.agent-ran == 'true'
 and needs.<entry-job>.outputs.agent-started == 'false':
    reason = "the agent step's action failed in its own setup before the
              agent started (concluded: <agent-conclusion>; no execution
              transcript was written) -- the runner environment (the job's
              container image or the action's setup), not the agent, is
              the cause; the agent step's log names the setup step that
              failed[, and the '<failed-post-agent-step>' step after it did
              not complete either][; the post-agent credential could not
              be re-established either]"
when needs.<entry-job>.outputs.agent-ran == 'true'
 and needs.<entry-job>.outputs.failed-post-agent-step is non-empty
 and needs.<entry-job>.outputs.credential-refresh-ok == 'false':
    reason = "the agent step ran (concluded: <agent-conclusion>); the
              credential could not be re-established, and step
              '<failed-post-agent-step>' failed after it"
when needs.<entry-job>.outputs.agent-ran == 'true'
 and needs.<entry-job>.outputs.failed-post-agent-step is non-empty:
    reason = "the agent step ran (concluded: <agent-conclusion>) and the
              '<failed-post-agent-step>' step after it did not complete"
when needs.<entry-job>.outputs.agent-ran == 'true'
 and needs.<entry-job>.outputs.credential-refresh-ok == 'false':
    reason = "the agent step ran (concluded: <agent-conclusion>) and the
              post-agent wing-commander-bot credential re-establishment
              failed ... -- treat the credential, not the agent or a
              downstream step, as the cause"
when needs.<entry-job>.outputs.agent-ran == 'true':
    reason = "the agent step ran (concluded: <agent-conclusion>) and a
              step after it did not complete"
else:
    # unchanged — today's existing diagnosis, including the distinction
    # between a failed prerequisite job and a skipped one
```

`credential-refresh-ok` is published by `wing-commander-post-agent-
credential-status` (a new step deferred to each job's own last steps, after
every business-logic/report step; in rebase.yml it runs instead just before
"Publish rebased branch", which reads it to tell a credential refusal from a
branch race, #661). That composite never fails the job
itself (second maintainer review of PR #407) — it warns and publishes
`ok=false` when the re-mint or refresh did not succeed, since a transient
failure at this, the job's own last step, with every earlier step healthy,
means the stage already did its work; hard-failing would report a false
"stalled" outcome for a run that succeeded. `failed-post-agent-step` is
published by the shared `wing-commander-failed-post-agent-step` composite
(third maintainer review of PR #407, replacing the original design's
`toJSON(steps)` scan, which could exceed Linux's 128 KiB per-env-var limit
in `implement.yml`'s 87-step job and assumed `steps` serializes in
execution order): each call site supplies an explicit, ordered list of
`{name, conclusion}` candidates — its own hard-failing (non-`continue-on-
error`) steps, named by their own `name:` field (a further polish pass,
also third maintainer review, replaced the bare step id the stall notice
used to print with this readable name) — and the composite selects the
LAST one whose `.conclusion == "failure"`, excluding the agent step itself
so it is never misnamed as the cause. It is still the job's actual last
step, since the `steps` context only carries the outcomes of steps that
already ran by that point.

The chain-stop notice's "stage did not start" body (spec 041's rendering,
`wing-commander-chain-stop-notice`) is passed this reason string as-is —
its own template already interpolates `<reason>` freely, so no template
change is needed beyond dropping the hard-coded "No implementation attempt
was made" sentence when `agent-ran == 'true'` (that sentence remains
verbatim for the `agent-ran` unset case — FR-012's "today's diagnosis
unchanged").

### Cancellation (FR-013)

The `Record agent-ran signal` step is gated
`!cancelled() && steps.<agent-id>.outcome != 'skipped'` (Publication,
above), not `if: always()`: once the run itself is cancelled it does not
run, so it never performs work in the cancel window, and `agent-ran` stays
unset. The survivor job's existing `!cancelled()` guard (spec 041 D4) — on
the *job* condition — keeps a cleanly cancelled run from reaching the
notice at all, so the unset signal is never read there. `agent-conclusion`
reads `cancelled` only when the agent step itself concluded `cancelled`
while the run was not: the step still runs then, and the reason string
renders "...concluded: cancelled" rather than mis-describing the stage as
"never started."

## Lifecycle-record resume wording (FR-015)

`wing-commander-chain-stop-notice`'s existing `restart-command` input
(caller-rendered per stage, spec 041 D7) is passed a resume-oriented
sentence instead of its current restart-from-zero phrasing when
`agent-ran == 'true'`: the caller (each stage workflow, not the composite)
chooses the string; the composite's own contract is unchanged.

When `agent-started == 'false'` (#889/#972) the caller passes the plain
re-dispatch line instead of "failed after running; its pushed commits are
on the branch", and passes `agent-started` to the notice composite, whose
body then reads "the agent never started ... pushed no commits" and says
that when the runner environment (the job's container image or the agent
action's own setup) is the cause a re-dispatch fails the same way until it
is fixed, while a transient download or network error clears on one.
`verify-post-agent-credential-refresh.py` (check 6) requires the wiring
in all six stages; `verify-implement-stall-notice-unchanged.py` and
`verify-chain-stop-notice-body.py` execute the shipped branches.

## Not in scope for consumption

`plan.yml` (no survivor job exists — research.md D4) and
`auto-update-spec-kit.yml`'s `e2e-agent` (not part of the
`wing-commander-chain-stop-notice` pattern at all; `e2e-stage` relays the
signal as its own outputs) publish this signal with no reader. Verified by the new gate's structural check only asserting
*publication* uniformly across all 8, and asserting *consumption* only for
the six named stages (contracts/post-agent-credential-refresh-gate.md does
not cover consumption at all — that is proven by
`.github/scripts/verify-implement-stall-notice-unchanged.py`'s existing
family, extended in the same PR to the new branch, not by the new gate).

`rebase.yml`'s `rebase` job (spec 073, #558) publishes this signal too, for
the same reason and with the same shape of gap: it has no separate
survivor/`stalled` job at all, so nothing consumes `wing-commander-agent-
ran-signal`'s own outputs. Unlike `plan.yml`, the job still needs to name a
post-agent step failure — it does so directly, job-locally, by reading
`wing-commander-failed-post-agent-step`'s `outputs.step` from its own
"Abandon and escalate" step, never through a job output a second job relays
(contracts/wing-commander-context-relay.md's `rebase.yml` section).

`board-loop.yml`'s five agent steps (triage's and route's proposals, the
Fixer, the Reviewer and Review-fixup) publish this signal with no reader
too, since their jobs became full Gate 68 subjects (#733/#848). The board
loop routes a failed agent through its own verdict steps, not through a
survivor job. `lifecycle-review-gate.yml`'s Reviewer (spec 062) is the
same: it publishes the signal and nothing reads it.

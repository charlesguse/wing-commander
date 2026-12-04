# Research: Order the final-PR merge after finalize's last write

No `[NEEDS CLARIFICATION]` markers remain in spec.md. The decisions below
settle the build questions the spec leaves to the plan.

## D1 — How the harness finds the issue's finalize run

**Decision**: Add a `run-name:` to the wrapper `.github/workflows/wing-commander-6-finalize.yml`
that ends in `(#<issue>)`, e.g. `Wing Commander · 6 finalize (#${{ inputs.issue }})`. The
harness lists runs with
`gh run list --repo "$E2E_REPO" --workflow wing-commander-6-finalize.yml --json databaseId,status,conclusion,displayTitle,createdAt`
and keeps those whose `displayTitle` ends in `(#<ISSUE>)`.

**Rationale**: a `workflow_dispatch` run exposes its inputs nowhere `gh run list` can filter on,
so the issue number must reach a listable field. The wrapper is the consuming instrument
(constitution VII), the default home for a trigger-side convention, and `finalize.yml`
(the published contract) stays untouched. The issue number is unique per harness attempt,
which also binds the match to this attempt (no stale run from another lifecycle).

**Alternatives**: filter by `headBranch` (a dispatch run's branch is the default branch, so it
cannot tell lifecycles apart); read the concurrency group (not exposed by the API); read the
run's job logs (heavy, fragile); add a workflow_call output or input to `finalize.yml`
(widens the published surface for a harness-only need, VII).

## D2 — Which run is "current" (FR-007a)

**Decision**: Among matching runs take the one with the greatest `createdAt`, ties broken by
the greatest `databaseId`. `gh run list` reports a run id's *latest attempt* status and
conclusion, so a re-run in progress reads `in_progress` / `queued` under the same id and
cannot be mistaken for the earlier completed attempt. A refresh run is a new id with a later
`createdAt` and supersedes the older one the moment it is listed.

**Residual window**: between a refresh run's dispatch and its appearance in the list (seconds)
the older completed run is current. This is accepted: the dispatcher of a refresh is the
pipeline itself, which acts only after the final PR exists, and the `stage:review` label is
already on the issue from the earlier run, so the window pre-exists and is bounded by
GitHub's dispatch latency, not by the poll interval. Recorded as a known limit in
quickstart.md. Narrowed after review: a completed run whose completion (`updatedAt`) is earlier
than the final PR branch's head commit date is stale and decided as none visible, so a refresh
that follows a push (review fixes) cannot be pre-empted by the run before it (data-model.md).

**No run listed at all**: treated as "current run not yet visible" and waits under D4's
allowance (the label can only come from a finalize run, so absence is transient or an API gap).

## D3 — Decision logic lives in a pure shared script

**Decision**: New `.github/actions/_shared/auto-release-e2e-finalize-run-decision.sh`, same
idiom as `auto-release-e2e-gate-allowance-decision.sh`: pure, reads only its arguments,
prints one token, never calls `gh` or writes a verdict. The poll step does the `gh run list`
read and the durable action (merge or `write_verdict`).

**Rationale**: Principle IX (judgment gating a durable action is deterministic code) and
Principle VIII (every failure branch exercised by a fixture). CLAUDE.md: shared logic has one home.

**Tokens**: `merge` (current run completed `success`), `wait` (queued / in progress / none
visible, allowance not spent), `stalled` (completed non-success and the issue carries
`stage:stalled` → caller defers to the existing terminal `stage:stalled` verdict,
`fail-incomplete`), `fail-conclusion` (completed non-success, no `stage:stalled`),
`fail-timeout` (still queued / in progress / none visible and the allowance spent). See
contracts/finalize-run-decision.md.

## D4 — Allowance and its clock (FR-007d)

**Decision**: Reuse `GATE_BLOCKED_ALLOWANCE_SECONDS` and a new per-gate marker
`gate_finalize_wait_since`, started the first poll the issue carries `stage:review` *and* the
merge decision is `merge` (PR mergeable), never reset, same shape as `gate_unreported_since`.
The existing label wait keeps its own marker and verdict text unchanged.

**Alternatives**: reuse `gate_unreported_since` (conflates two verdicts, and a label wait
would shorten the run wait); a new limit (spec forbids).

## D5 — Verdict mapping on a non-success completion (FR-007b)

**Decision**: On `stalled` the poll `exit`s nothing itself: it skips the merge and lets the
existing terminal check (`stage:stalled` in the issue read) end the loop, so `fail-incomplete`
is produced by unchanged code. On `fail-conclusion` it calls
`write_verdict "fail-wrong-output"` naming the run id and its conclusion.
Timeout uses `fail-wrong-output` naming run id and status.

**Order of the checks**: the merge is gated at the existing `merge)` branch, after the
`stage:review` label check, so the label wait and its verdict are untouched.
The `stage:stalled` label is read from the poll's own `$labels` (read the previous iteration);
the `stalled` token therefore needs the label to have landed. If the stalled job has not yet
added it, the decision reads `fail-conclusion` and a `fail-wrong-output` ends the attempt
naming the failed run: both classify as a pipeline defect and name the run, so the one-poll
skew costs only the verdict word. Recorded rather than closed with an extra re-read.

## D6 — The 006 contract amendment (FR-007c)

**Decision**: Edit `specs/006-finalize-stage/contracts/finalize-workflow.md` "Post-PR contract"
to the shipped order: (1) label flip + PR label mirror, (2) re-review request and
announcement, (3) metadata commit and push, (4) remaining-manual-work comment; plus a line
that auto-release.yml's merge waits on the run, not the label. Contracts are live and fixed
like code (CLAUDE.md). Implement stage does this edit; the plan stage may not touch it.

## D7 — The gate (FR-005, SC-003)

**Decision**: Extend the execution-based harness style of
`verify-auto-release-gate-waits-for-stage.py` in a new gate
`verify-auto-release-merge-waits-for-finalize-run.py`: it runs the shipped poll step
(`wc_shell_harness.run_step`) against a `gh` stub that serves a mergeable `spec/` PR, the
label `stage:review`, and a scripted `gh run list`, and records merges. Mutations: drop the
run check; read only the first listed run (stale-run bug); treat `failure` as success;
treat in-progress as success; drop the allowance. A unit table for the pure decision script
lives in the same gate. Registered in the gate registry like its neighbours.

**Alternatives**: static text check that the step mentions `gh run list` (rejected: VIII,
a gate must run its subject).

## D8 — Poll cost

One extra `gh run list` per poll iteration, only while the `spec/` gate is at `merge` with
`stage:review` present and not yet merged. Read failures count toward the existing
`gate_failures` (`MAX_GATE_FAILURES`), so an unreadable list ends in the existing
repeated-failure verdict, never a merge.

## D9 — Documentation (FR-009)

docs/reference.md lists the finalize row's outputs and the harness's limits; check whether
`GATE_BLOCKED_ALLOWANCE_SECONDS` is listed and add the new use of it plus the wrapper's
`run-name` format. The implement stage decides from the diff; no limit or default changes.

# Contract: Proof Outcome Taxonomy

Supersedes, for implementation purposes, the three-branch table in
`specs/057-autonomous-board-loop/contracts/prove-step.md`'s "Re-drive"
section (`conclusion == success` / `conclusion in {failure, timeout}` /
uncorrelated). During implementation that section is edited to point at
this taxonomy (FR-019/research.md D9).

## The eight `outcome_reason` values (SC-003)

Computed by `board_prove.py` (research.md D6), never by the workflow's own
shell conditionals, and always accompanied by a distinct, named sentence on
the issue (FR-009):

| `outcome_reason` | Meaning | Issue stays open? | Distinguished from |
|---|---|---|---|
| `group-busy` | FR-001a's pre-dispatch check found `wing-commander-board-loop-directed-proof` already occupied; nothing was dispatched | yes | every other reason — no dispatch attempt was even made |
| `not-started` | dispatched, correlated, but the correlated run's own `status` never left `queued` before the wait budget exhausted | yes | `unfinished` (below) — this run never began executing anything |
| `unfinished` | dispatched, correlated, started, but did not reach a terminal `conclusion` inside the wait budget | yes | `not-started` — this run did begin, and (research.md D6) is proof it needs a bound established (FR-002a's "the feature MUST establish that bound rather than assume it"), not merely a queue problem |
| `displaced` | the dispatch's pending slot was taken by a later run before it could even queue for correlation, or correlation found no matching run at all where one was expected | yes | `uncorrelated` (below) — this is eviction, not ambiguity |
| `uncorrelated` | correlation returned an ambiguous result (two or more matching titles) | yes | `displaced` — a data problem in correlation, not a scheduling one |
| `no-target` | `directed_stage()` found no aimable job (FR-010a) reaches the changed behaviour, though `board-loop.yml` itself is a valid re-drive target for something | yes, for a human to close after reading the evidence | `nothing-reaches` — this is a job-level gap, not a workflow-level one |
| `nothing-reaches` | `redrive_target()` found no dispatchable workflow at all references the changed path(s) | yes | `no-target` — this is a workflow-level gap; no candidate workflow exists to even consider a job within |
| `success` / `failure` | the directed (or, for an external target, whole-workflow) run reached a terminal conclusion | closes on `success` (FR-010), stays open on `failure` | every reason above — this is the only branch where a real run actually finished |
| `excluded` (specs/148-directed-run-exclusion) | the directed run stood down because its target issue is excluded from the board (reason from the `directed-stand-down` artifact: `closed`, `board:stalled`, the excluding label, …), or `directed-admission` could not read the issue (reason `unreadable`, the run concluded `failure`); the artifact alone decides, whatever the run concluded -- a `directed-admission` that failed with no artifact (checkout, token) is a plain `failure` | yes; not recoverable | `success`/`failure` — the run finished but never exercised the fix, so it is neither a proof nor a failed proof. Marker `step=prove`, `outcome_reason=excluded`; metrics label `proof: not proven, target excluded`; the comment states, without the Actions tab, that the proof did not run and why; for `board:stalled` it tells the maintainer to remove the label and re-dispatch (prove never removes it) |

## Recording rule (FR-008, FR-009)

Every row above that is not `success` leaves the issue open, carrying:

1. which of the eight conditions applied, in words a maintainer does not
   need the Actions tab to parse (SC-007);
2. enough to decide whether to look at the fix or at the loop (FR-009) —
   concretely, `group-busy`/`not-started`/`unfinished`/`displaced` point at
   the loop's own scheduling, `uncorrelated` points at the composite's
   correlation (out of this feature's scope to fix, but worth naming),
   `no-target`/`nothing-reaches` point at the mechanism's own reach, and
   `failure` points at the fix itself.

`specs/096-durable-prove-entry` (research.md D4) additionally writes this
same `outcome_reason` value onto the board item marker itself (every
`prove`/`proven`-step write, not only the comment), alongside a
`recovery_attempted` boolean. This is the only one of the nine rows above
`board_prove_recovery.is_recoverable()` treats as recoverable: `uncorrelated`
— never `displaced` (above), which is a mid-flight eviction after a run had
already started, not the never-started case this feature recovers. The
other recoverable marker shape, `board_prove_displacement.RECORDED_REASON`
(`"prove run displaced"`), is not a row in this table at all: it comes from
the separate after-the-fact detection
(`specs/060-self-redrive-concurrency/contracts/concurrency-groups.md`
FR-010b) for a `pull_request: closed` run whose `prove-gate`/`prove` never
even started, so no live run's `board_prove.outcome_reason()` was ever
computed for it. No new `outcome_reason` value is introduced to this table
by either source.

## Cost line / metrics record label (FR-012)

`board-loop.yml`'s existing "Determine this run's outcome for the metrics
record" step (`:2775-2789`) maps each `outcome_reason` to a `run-label`
distinct from today's four (`stood down`, `closed on merge evidence
alone`, `proof run uncorrelated`, `proof: <conclusion>`), so an abandoned
dispatch's cost is visible in the same durable metrics record every other
stage already emits, under a label naming the condition — never folded
back into the generic `proof run uncorrelated` label the current tree
uses for every non-`success`/`failure` case today.

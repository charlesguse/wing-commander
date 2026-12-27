# Contract: `final` round of the shared reviewer

## Dispatch (gate → `wing-commander-shared-pr-reviewer.yml`)
Inputs: `pr`, `kind=final`, `dismissals` (empty). Refused in `prepare` with a run-summary line, no agent run and no record, when:
- `dismissals` is non-empty (FR-006);
- `WING_COMMANDER_LIFECYCLE_REVIEW_GATE_PAUSED` or `WING_COMMANDER_SHARED_REVIEWER_PAUSED` is set; the line names the switch (FR-016). The gate's switch never stops a `fix` round;
- budget spent (`pre-move + confirmed >= 5`): a hand-off record is written, no agent runs (FR-011).

## Agents
Find and check jobs use `WING_COMMANDER_SHARED_REVIEW_*` model and turn variables, defaults Sonnet and 40 turns. `WING_COMMANDER_LIFECYCLE_REVIEW_GATE_MODEL` is read by nothing. Only the check job may dismiss.

## Verdict (deterministic)
1. agent job failed or output malformed → `incomplete`
2. any open in-scope finding (including approval-point) or unmet requirement → `findings`
3. code run result missing → `incomplete`
4. no purpose source or purpose undeterminable → `undetermined`
5. otherwise `clean`

Order 1-3 applies to every kind; the `clean` rule in 5 for `final` requires purpose upheld and zero open in-scope findings.

## Outputs the gate reads
Confirmed round records only (marker plus run artifact); the open set; the verdict; deferrals; the gate-suite result. Disposition (fold in-scope into `tasks.md`, file out-of-scope, auto-merge when switched on) keeps its current contracts (FR-012). Dedupe against already-folded items is by shared finding id and requirement id.

## Gate enforced
`verify-lifecycle-gate-single-memory.py` fails if the gate computes identity or feeds convergence by any other path.

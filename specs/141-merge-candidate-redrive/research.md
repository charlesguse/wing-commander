# Research: 141-merge-candidate-redrive

No `[NEEDS CLARIFICATION]` markers remain in spec.md; the spec's Clarifications section settled them. The decisions below are the plan-level choices the spec left to the plan.

## D1 Trigger and shape

- **Decision**: a new workflow `wing-commander-merge-redrive.yml` on `push` to the default branch, with a read-only `decide` job and one write job `redrive` (needs `decide`).
- **Rationale**: spec Assumptions require a push per merge, separate from the daily read-only build. Splitting jobs satisfies FR-016, since only `redrive` holds `actions: write` and `pull-requests: write`.
- **Alternatives**: extend the proof-list workflow (rejected: breaks FR-017); trigger on `pull_request: closed` (rejected: runs before the merge commit is on the branch and runs with PR-head context).

## D2 One home for the rules

- **Decision**: `merge_redrive.py` holds the decision functions. It imports `actions_only`, `reaching_workflows`, `redrive_target`, `is_safe_redrive_target` and `OUTCOME_REASONS` from `board_prove.py`, and adds the "who drives this merge" rule there in `board_prove.py` so both mechanisms consult it (FR-003). `verify-merge-redrive.py` fails if the workflow or another script copies these rules (SC-006).
- **Rationale**: CLAUDE.md "Shared logic has exactly one home."
- **Alternatives**: a composite action for the logic (rejected: it is Python decision logic, and the existing rules already live in `board_prove.py`).

## D3 Who drives a merge

- **Decision**: a merge is the board loop's when its PR carries the board loop's merge marker (the same marker the board loop's prove step reads to find its own fix PRs); otherwise this step's. The implement stage names the exact marker by reading `board-loop.yml`'s prove job. `board_prove.merge_driver(pr)` returns `"board-loop"` or `"merge-redrive"`; both sides call it.
- **Rationale**: FR-003 demands one rule in one home.
- **Alternatives**: decide by merger identity (rejected: a session and the owner merge under the same account as the board loop's token in some setups).

## D4 Dispatchable set (narrow first)

- **Decision**: start from workflows `is_safe_redrive_target` accepts, then drop `board-loop.yml`, wrappers whose kill switch variable is set, and agent-bearing wrappers, then call `redrive_target`. When the narrowed set is empty and the pre-narrowing set was not, the notice reason is the one that removed the last candidate ("not dispatchable unattended", "paused" only when every otherwise dispatchable wrapper is paused, "agent-bearing"). New reasons `paused`, `agent-bearing` and `not-dispatchable-unattended` extend `OUTCOME_REASONS`.
- **Agent-bearing test**: parse each job of the wrapper's reach (including called workflows and composites); a job is agent-bearing when it passes a model credential input (an `anthropic_api_key` or OAuth-token input, named by the agent action's `action.yml`) to the agent action. The test reads the inputs the action declares for credentials; it does not match on secret names alone.
- **Pause test**: the wrapper's kill switch is read from the `vars` context at run time by the `decide` job, which receives the repository variables as a JSON map through the `vars` context and checks names matching the wrapper's declared `WING_COMMANDER_*_PAUSED` switch.

## D5 Dispatch and wait

- **Decision**: the `redrive` job calls `wing-commander-dispatch-and-wait` (correlates by `attempt-token`, as the board loop's prove step does) in the same job and waits up to a bounded time (30 minutes, job timeout 40). A run that is unfinished at the bound gives the "unfinished" notice.
- **Rationale**: reuses the existing correlation and its outcome taxonomy; a later pickup job would add a second trigger and a second place to deduplicate.
- **Alternatives**: a `workflow_run`-triggered recorder (rejected: needs correlating back to the merge).

## D6 Idempotency

- **Decision**: one comment per merge. The step first lists the PR's comments for its marker (D7) with this merge's SHA; a hit ends the job with no dispatch. Otherwise it creates the comment as a claim before dispatching, and edits that same comment into the record or notice afterwards. The `redrive` job also sits in a concurrency group keyed by the merge SHA with `cancel-in-progress: false`. This makes FR-004 hold on a re-run, including one after a dispatch but before the final edit.

## D7 Record markers and the proof list's record rule

- **Decision**: all bodies start with a hidden marker line, `<!-- wing-commander:merge-redrive: {"kind": "candidate|set-apart", "reason": "R", "run": "ID"} -->`, written and read through `board_item_marker.render_marker()`/`marker_regexes()` (the marker wrapper's one home). Spec 124's record rule ignores comments carrying the `wing-commander:merge-redrive` marker, so a candidate never counts as a proof (FR-009). Bodies never contain the words "proven" or "not proven"; a gate fixture checks it.
- **Rationale**: spec 124 counts comments by form; a bot comment with the marker is set apart explicitly.

## D8 Attempt status in the proof list

- **Decision**: `wc_proof_list.py` derives per-entry `attempt` from (a) this step's markers and (b) the board loop's prove-step notices, mapped through one function `attempt_status(outcome)` where success and failure are `candidate` and every other reason is `set-apart`. The report adds three counts, named "attempt candidate / attempt set apart / attempt none" so they are not read as spec 124's existing "runs set apart". The names-only form keeps a one-word status per state-4/5 entry. `proof-list-report.md` is updated in the same change.

## D9 Board status unconfirmed candidates

- **Decision**: `wc_board_status.py` lists candidates older than 24 hours with no record comment, oldest first, from the proof list section's attempt data, so the daily build stays read-only.

## D10 Kill switch and ref guard

- **Decision**: `wing-commander-watch-guard` with `switch-name: WING_COMMANDER_MERGE_REDRIVE_PAUSED` and the default-branch refusal, as the proof list does. The owner creates the variable (FR-014).

## D11 Reference docs

- **Decision**: `docs/reference.md` gains the step's row and corrects the prove-step and proof-list descriptions (FR-018).

# Research: Backlog Line Recovery (139)

No `[NEEDS CLARIFICATION]` markers remain in spec.md. Decisions below close the plan-level unknowns.

## D1. Single home for the rule
- **Decision**: Extend `decide_line_item()` in `.github/scripts/board_backlog_lines.py`. The workflow's select step passes it the live PR states and queued/running run data it already reads, and acts on the result. No rule text goes into a `run:` block (FR-012).
- **Rationale**: The function is already pure over what the job read, and the existing fixtures live in `verify-board-backlog-lines.py`.
- **Alternatives**: A new module (a second home for line state, rejected). Logic in board-loop.yml (rejected by CLAUDE.md).

## D2. Input shape: caller reads, function decides
- **Decision**: Add `pr_states` to the request, as `{pr_number: "open"|"merged"|"closed"|"unreadable"}`, plus `active_runs`, the PR numbers or branches with a queued or running board-loop run. The workflow reads only the PRs that newest markers name. A missing key means unreadable.
- **Rationale**: Keeps the function pure and testable. "Unreadable" is the safe default (FR-006, SC-004).
- **Alternatives**: The function calls `gh` itself (impure, hard to fixture).

## D3. Output shape
- **Decision**: Keep the existing keys and add `claimed_outside` (line ids, for the run summary and Board status), `recover` (a list of `{line_id, pr, action: "release"|"tick", proof}`), `unrecorded_holds` (held lines with no PR), and `notes` (one-line reasons per FR-014). `awaiting` stays for backward compatibility until the after-the-fact tick moves into `recover`; the tasks stage decides whether to fold it in.
- **Rationale**: One decision, with the actions as data the workflow only executes through the helper.

## D4. Telling loop claims from session claims
- **Decision**: The evidence is the newest loop-authored marker for the id, read through `_line_markers`. A step in ACTIVE_STEPS, awaiting merge, handed over, stalled, merged or prove qualifies. Absent, or at a let-go step (stood-down, released, closed or recovered), means claimed outside. FR-005 is met by the claim step writing its first marker as part of the claim, with a same-run visible release if the marker post fails.
- **Rationale**: Uses only backlog-issue evidence (FR-004). No change to the helper's claim token.
- **Alternatives**: A distinct annotation token for loop claims (changes spec 121's grammar, and a hand edit could forge it). A timing heuristic (rejected by FR-004).

## D5. Held-step marker records the PR (FR-019)
- **Decision**: `hold_for_keywords()` passes the open PR to `write_marker(STALLED_STEP, 0, pr, ...)`. That function today passes `None` for pr. The stall paths in board-loop.yml (red gate, review not converged) pass the PR too. Markers with no PR read as "hold with no recorded PR": reported and left alone. `keyword_hold` must look up the line's open PR by branch.
- **Rationale**: Keeps the newest marker as the single evidence source (SC-004).

## D6. Closed-unmerged recovery (FR-006/007)
- **Decision**: Release the line through the helper's release op, which clears the annotation. Post one loop record carrying a new marker step `recovered` (a let-go step) with the PR, so a second tick sees a let-go marker and does nothing (idempotent, FR-011). Add the step to `board_item_marker` and to the let-go set.
- **Rationale**: A let-go marker ends the "names the line" evidence, which also makes the release permanent. This follows the issue path's precedent: fresh triage, nothing carried forward.

## D7. After-the-fact tick (FR-008/009/010/018)
- **Decision**: The tick runs when the newest marker names a PR, the PR is merged, and no board-loop run for the PR's branch is queued or running. It goes through `board_backlog_edit.py --op tick` with "(fixed by #N)". When no proof was observed, the workflow drives one recovery proof run, per spec 096's existing mechanism, and records the outcome on the line. Idempotence comes from the tick itself: once ticked, the line is not unchecked, so the rule does not fire again, and the proof run is gated on the same event.
- **Alternatives**: A separate proof-state store (rejected: more state to drift).

## D8. Release op amendment (FR-015)
- **Decision**: In `board_backlog_edit.py`, the release op accepts an unchecked in-progress line when the caller-supplied loop-marker evidence says no qualifying marker names it, or its newest marker is at the held step. It refuses other qualifying markers and ticked lines. The helper reads the marker through `board_item_marker`. The edit is made to the backlog-lines contract in spec 121 in the same change.
- **Rationale**: Every backlog edit stays inside the helper.

## D9. Board status listing (FR-003)
- **Decision**: The Board status renderer lists lines claimed outside the loop, using the same `decide_line_item()` output. Its exact hook is settled in tasks.

## D10. Verification
- **Decision**: Extend `verify-board-backlog-lines.py` with an exhaustive decision-table fixture over state × marker × PR state, and fail if any combination is unasserted (SC-005). Include run 45552549538's shape. Add a "single home" check that no workflow `run:` block carries the rule. Update `docs/reference.md` if it lists these behaviours.

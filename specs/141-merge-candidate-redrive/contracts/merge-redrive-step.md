# Contract: the merge re-drive step

**Trigger**: `push` to the default branch. Refused (no dispatch, no comment) for any other ref (FR-013) and when `WING_COMMANDER_MERGE_REDRIVE_PAUSED` is set (FR-014).

**Permissions**: workflow default `contents: read`, `actions: read`, `pull-requests: read`. Only job `redrive` adds `actions: write`, `issues: write` and `pull-requests: write` (the comment endpoint is the issues API), with `GITHUB_TOKEN` (FR-016).

**Order of decisions** (all in `merge_redrive.py`):

1. Find the merged PR for the pushed commit; none → stop (direct push).
2. `merge_driver` is `board-loop` → stop.
3. `actions_only` false → stop, post nothing.
4. A comment with this merge's marker exists → stop (FR-004).
5. Narrow the dispatchable set; `redrive_target`; none → post the set-apart notice with the reason.
6. Dispatch one run via `wing-commander-dispatch-and-wait`; wait up to the bound.
7. Conclusion `success` or `failure` → candidate record; otherwise set-apart notice with the board loop's reason.

**Never**: claims a proof, reads a conclusion as a verdict, runs an agent, dispatches `board-loop.yml`, or posts more than one comment per merge.

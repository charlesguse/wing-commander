# Research: Hand a red default branch to the board loop at once

No `[NEEDS CLARIFICATION]` markers remain in spec.md. The decisions below
settle the build choices the spec leaves open. The setup script was denied in
this run, so repository facts were read directly with Read/Grep; names marked
"verify" must be confirmed by the tasks/implement stage.

## D1. Trigger shape: a new `workflow_run` workflow, not a job in the suite

- **Decision**: A new workflow `red-main-handoff.yml` triggered by
  `workflow_run` (types: completed) on the suite workflow's display name,
  filtered to `head_branch == main`. It reads `run_attempt` and `conclusion`.
  - attempt 1, `failure` -> `gh run rerun <id> --failed` (once). Done.
  - attempt 2, `failure` -> confirmed red: file or update the item, dispatch.
  - attempt 2, `success` -> nothing (summary says the re-run passed).
  - `cancelled`, `skipped`, other branch -> nothing (FR-004).
- **Rationale**: a job inside the suite run cannot observe its own re-run.
  `workflow_run` fires per attempt, so "at most once" (FR-002) is simply
  "attempt 1 only": attempt 2 never re-runs. No state store needed. Lint Gate 2
  (workflow_run names resolve) already guards the display-name reference.
- **Alternatives**: a final job in the suite (cannot see re-run; also gives the
  suite a write credential, against FR-008); a schedule poller (misses the
  5-minute target of SC-002).

## D2. Deterministic code lives in one script plus one composite

- **Decision**: `.github/scripts/red_main_handoff.py` holds every decision
  (classify run, collect failed jobs/steps, suspect merges, find open item,
  render body, update). A composite `.github/actions/red-main-handoff/` wraps
  the `gh` calls; the workflow has no inline jq (CLAUDE.md "one home").
- **Rationale**: constitution IX; fixtures (FR-015) test the pure functions.

## D3. How the item enters the board loop (FR-009)

- **Decision**: file a GitHub issue authored by the pipeline token, carrying
  a new label `red-main` plus the existing `pipeline-defect`-style pipeline
  label route that `classify_issue` already admits (verify which label
  family: `PIPELINE_LABEL_EXACT` in `board_eligibility.py`). `red-main` is
  added to the pipeline-applied label set so a human-applied copy is not
  trusted (constitution V: classify by who applied the label, as it does for
  existing labels via `_most_recent_labeled_actor_association`).
- **Rationale**: reuses an admitted authorization; not a backlog line.
- **Alternatives**: a backlog line (constitution X rejects, FR-009); a
  `spec-request` (only owner applies).

## D4. Ranking first (FR-010)

- **Decision**: in `board_eligibility.select()`, after the
  `in_flight_candidate()` early return and before the oldest-first scan, call
  a new `red_main_candidate()` that returns the open, eligible, unheld
  `red-main` issue (same hold skips as the scan: `board:stalled`, excluded,
  `prove` marker etc. -- implemented by running the scan's per-issue checks,
  factored into one helper so there is no second copy). Update
  `specs/061-marker-owned-in-flight/contracts/in-flight-detection.md` to name
  the ranking. Implement-cycle stand-down is unchanged (entry gate 2).
- **Alternatives**: bump `createdAt` ordering (hack); a separate selector
  (second home for selection).

## D5. One open item, update on later reds (FR-012)

- **Decision**: lookup = open issues with label `red-main`. Zero -> file.
  One -> update body (managed block between marker comments, merged set-union
  of gates, run links, suspects) via an edit that re-reads and retries, like
  `board_backlog_edit.py`. Held (`board:stalled`) -> update, keep held, say so,
  no dispatch. More than one (should not occur) -> update the oldest and
  report the anomaly in the summary.
- **Dispatch**: `gh workflow run board-loop.yml` (verify its dispatch inputs
  and that the board loop is dispatchable).

## D6. Naming gates, including non-gate steps (FR-005)

- **Decision**: read the re-run attempt's jobs (`gh run view --json jobs` /
  jobs API `filter=latest`), take steps with conclusion `failure`. A step
  matching a registry gate (`run-local-gates.py` names, derived from the suite)
  is named by gate; any other is `job / step`. Never empty: if no failed step is
  readable, name the failed job; if no job, the run itself.
- **Close ground (FR-011)**: store the named gates as machine-readable lines in
  the item body. `board_triage.py` gains `red_main_green()` reading the latest
  completed default-branch suite run's jobs/steps and closing if every named
  entry succeeded; the live contract `specs/057-autonomous-board-loop/contracts/triage.md`
  gains the third close ground.

## D7. Suspect merges (FR-006)

- **Decision**: head = `head_sha` of the run. Since-last-green = commits on main
  between the latest earlier `success` run of the suite on main (found with
  `gh run list --branch main --workflow ... --status success`) and head,
  listed via `gh api compare` (read-only API in the composite). None found ->
  state it. Report-only runs are the assumed input (Assumptions).

## D8. Weakening hold (FR-013)

- **Decision**: a pure function `weakens_gate(changed_files, diff, item_gates)`
  in a new `.github/scripts/board_gate_weakening.py`, called by
  `board_merge.py` for red-main items. True when the PR touches the gate's
  script, its fixtures dir, its waiver register entry, or the suite workflow
  hunk for that step (step removed, `if:` added/changed, `continue-on-error:`
  added, `run:`/args changed). Result: review proceeds, merge step sets
  `board:stalled` hold instead of merging. Conservative: when the step cannot
  be located in the diff, any change to the workflow's step block holds.

## D9. Credentials (FR-008)

- **Decision**: the workflow's permissions: `actions: write` (rerun and
  dispatch), `issues: write`, `contents: read`. No agent step, no PAT. Gate
  verifying "no agent step in red-main-handoff.yml" added to an existing
  verify script.

## D10. Docs and switches (FR-016)

- **Decision**: no new repository variable. Update `docs/reference.md` with
  the workflow, trigger, label and ranking. Existing kill switch and
  auto-merge variables apply through the board loop.

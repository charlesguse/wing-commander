# Contract: `lifecycle-review-gate.yml`

Repository-only workflow (no `workflow_call` — research.md D1). Trigger:
`schedule:` (a conservative cadence, e.g. every 15 minutes — the exact
cron expression is an implementation-time choice, not a design one) plus
`workflow_dispatch` (optional `pr-number` input). Owner decision,
2026-12-04 (review 2 or 3 PRs per run): a run with no `pr-number` (the
schedule, or an input-less hand run) only selects, then dispatches one
run of this same workflow per selected PR (job `fan-out`), so that at
most `LIFECYCLE_REVIEW_BATCH_SIZE` (3, capped by
`lifecycle_readiness.MAX_BATCH_SIZE`) per-PR runs are queued or running
at once: one already in flight takes a place in the batch, whether or not
its PR is still a candidate, and a selecting run that cannot list the runs
dispatches nothing. A hand run with `pr-number` is not held to the batch
size: it reviews that PR at once, and later selecting runs count it.
Selecting runs share one
concurrency group (`wing-commander-lifecycle-review-gate`); each per-PR
run joins `wing-commander-lifecycle-review-gate-pr-<N>`, so two runs never
review one PR at once while different PRs are reviewed side by side.
A per-PR run's title is `lifecycle-review-gate PR #<N>`; a selecting run
skips a PR whose per-PR run is already queued or running.

## Job graph

1. **`kill-switch`** — `if: vars.WING_COMMANDER_LIFECYCLE_REVIEW_GATE_PAUSED == 'true'`
   short-circuits the whole run; no other job starts, nothing is recorded
   (there is nothing yet to stand down from until a PR is selected).

2. **`select`** — lists open PRs, filters to `spec-meta.json.stage ==
   "review"` and same-repository/default-base only (D2, T077/F5 — a fork
   PR's `headRefName` is never trusted as a same-repository branch), keeps
   those whose `review_gate.head_sha` (if any) differs from the PR's
   current `headRefOid` (T074/F3: `review_gate` is read from the lifecycle
   issue's own marker, `wc_lifecycle_review_marker.py` — nothing this gate
   does ever commits to the reviewed branch, so no peel is needed;
   T069/T075's commit-subject peel, `wc_review_gate_settled_head.py`, is
   deleted), drops a PR whose lifecycle issue is closed (#889; a failed
   read of the issue's state drops nothing, `readiness` re-reads it), drops
   a PR whose final-round budget is spent, and drops a PR stopped as
   `not-converging` whose diff against main still matches the stopped
   round's recorded fingerprint (spec 116 FR-008, spec 151 FR-011,
   `wc_lifecycle_final_round.py select`; see "Round budget"),
   then picks, oldest first and each PR once, the first batch-size (less
   the per-PR runs already queued or running) whose
   checks and mergeability `lifecycle_readiness.py`'s `select_prefilter()`
   accepts (#889; `select_batch()` makes the whole choice), or the oldest
   outright when none is ready and a place in the batch is free, so
   `readiness` states its unmet condition. Active runs are listed one
   not-completed status at a time, never from the newest 100 runs alone. A selecting run outputs the chosen PRs as `dispatch-prs` for
   `fan-out`; a per-PR run (batch size 1, its own PR only) outputs
   `pr-number`, `issue`, `spec-dir`,
   `head-sha` (the PR's raw current head), `review-gate-head-sha` (the
   RECORDED value read off the marker, threaded through for `readiness` to
   compare against its own fresh snapshot rather than comparing `head-sha`
   against itself), or nothing (clean exit, the common case — SC-009's "at
   most one round per SHA" starts here, before any billable step runs).

3. **`readiness`** — calls `lifecycle_readiness.py` (contracts/readiness-
   and-merge.md) against `select`'s `head-sha`. `ready: false` → posts
   `unmet_reason` on the lifecycle issue (FR-001 scenario 4) and stops;
   `ready: true` → proceeds to `review`.

4. **`review`** — runs no agent of its own (spec 151, FR-009). When
   `WING_COMMANDER_SHARED_REVIEWER_PAUSED` is set it stands down
   (`paused`) without dispatching. Otherwise, unless a confirmed shared
   round that reached a verdict (`clean`, `findings`, `undetermined`)
   already exists at the head, it dispatches
   `wing-commander-shared-pr-reviewer.yml` (kind `final`, with
   `premove-stopped` and an `attempt-token`) through
   `wing-commander-dispatch-and-wait` and waits for that run. It then
   reads the confirmed shared round at the reviewed head
   (`wc_lifecycle_final_round.py read`; contracts/round-record.md of spec
   127) into the `lifecycle-review-findings` artifact. If there is no
   confirmed round, or the round's verdict is incomplete, `parse-failed`
   is set and the round is retried: an `incomplete` round at the head is
   never reused, so the next run dispatches a new round. An `incomplete`
   round still uses one of the 5 rounds of the `final` budget (spec 151
   FR-011); when it was the last one, the read reports
   `budget-exhausted` and the PR is handed to a person. When the read of
   an earlier round, before any dispatch, already reports
   `budget-exhausted`, the shared reviewer is not dispatched at all (it
   would refuse the round anyway) and the PR goes to a person (spec 151
   FR-011).

5. **`disposition`** — deterministic (D11): `wc_lifecycle_final_round.py
   dispose` reads the current `review_gate` marker (T074) and the shared
   round. It folds open in-scope findings and unmet requirements into a
   tasks.md section, one line per shared finding id or requirement id
   (`[KEY]`). A key whose fold task is still unchecked is pending: not
   folded again, but still open. A key whose task is checked and which
   is still open is a recurrence. It takes the not-converging decision
   from `wc_convergence.evaluate_shared` over the confirmed shared
   records; a recurrence is read against each earlier round's fold state
   at that round's own head, not the current tasks.md (spec 151 FR-012);
   a head git can no longer read carries the round before's fold state
   and is reported as `fold-state-unread` with a warning.
   Whatever the outcome (`clean`, `findings`, `undetermined`,
   `not-converging`, `budget-exhausted`), it files at most 3 open
   out-of-scope findings that are not filed yet
   (`wing-commander-durable-failure-issue`). Which ids are filed is read
   from the markers of the bot's `found-by:lifecycle-review-gate` issues
   (`wc_lifecycle_final_round.filed_from_github`, `to_file`); only when
   that read fails is it replayed from the confirmed records, with a
   warning. The rest are filed by the next round. Only if the fold section is
   non-empty does it call `wing-commander-fold-commit`, then
   `wing-commander-fold-dispatch` (contracts/fold-integration.md). It
   keeps no fingerprint ledger and writes nothing durable itself: it
   outputs this round's data (round, outcome, findings_open) for `report`
   to write, once, into the marker. (T074/F3: `disposition` no longer
   commits `review_gate` anywhere, because a commit to the reviewed
   branch is exactly what made auto-merge unreachable.)
   T070/FR-013/FR-020: "clean" means the shared verdict is clean, with
   no open in-scope item. A round whose only items are out-of-scope
   (still filed above) is clean and gets the same passing status as a
   round with no findings at all. A round with no source of purpose is
   `undetermined`, never clean.

6. **`report`** — the review_gate marker's SOLE writer (T074/F3): posts
   the round's outcome to the lifecycle issue -- round number, head SHA,
   finding count, result (FR-015) -- and a cost line pointing at the
   shared reviewer's run, which carries the round's agent cost (this
   gate runs no agent). When `review` stood down because the shared
   reviewer is paused, it posts only a stand-down: no status and no
   marker. Otherwise it appends the marker
   (`wc_lifecycle_review_marker.py write`) to that same comment, unless
   the round failed/parse-failed (in which case nothing is written to the
   marker). The marker is not the budget: the `final` budget counts the
   shared reviewer's confirmed rounds, so an `incomplete` round written
   there uses one of the 5 rounds even though no marker is written.

7. **`merge`** — `if: vars.WING_COMMANDER_LIFECYCLE_AUTO_MERGE == 'true'`,
   and needs `report` (and its success, T082): `report` is the
   `review_gate` marker's sole writer, so `merge` never reads the marker
   before this round's value has landed. Re-checks the kill switch
   immediately before this durable action through its own step `env:`
   (`KILL_SWITCH_PAUSED` from `vars.WING_COMMANDER_LIFECYCLE_REVIEW_GATE_PAUSED`),
   which is the "equivalent minimal re-check" `wing-commander-board-stop-check`
   names — that composite itself is NOT used: it re-checks a board-loop
   issue's maintainer stop request and cancels an earlier board-loop run,
   neither of which exists for a lifecycle PR, and its paused input has to
   be resolved by the caller anyway because a composite `run:` cannot read
   `vars`. Per T078 this re-check is defence in depth, not a guaranteed
   mid-run kill (a `vars.` expression is only as fresh as the context the
   run was handed): a pause reliably takes effect on the next run, bounded
   by the `kill-switch` job and every job's job-level `if:`. It then calls `lifecycle_merge_preconditions.py` fresh against the
   *current* head SHA (not the SHA `review` evaluated, in case it moved —
   FR-026), and on `may_merge: true` runs
   `gh pr merge --squash "$PR" --match-head-commit "$SHA"`, then announces
   the merge on the lifecycle issue (FR-029). On any unmet condition,
   states which one (FR-027) and does not merge. On a workflow-scope
   refusal, states that reason and stops (FR-030, D14) — never falls back
   to `merge` (`gh pr merge` with `--admin` or similar) or any other
   route.

## Round budget

The shared reviewer's fixed `FINAL_BUDGET` (5, `wc_shared_review.py`;
spec 151 FR-011), counting the old gate's completed rounds
(`premove_state`). No repository variable changes it, and
`WING_COMMANDER_SHARED_REVIEW_ROUND_BUDGET` does not apply to a final
PR. The shared reviewer checks the budget in `prepare`; once it is
spent, it writes a hand-off and runs no agent. `read` then reports
`budget-exhausted` and the run posts the reason and the still-open count
on the lifecycle issue (US2 scenario 4, FR-022). `select` never picks a
budget-spent PR again; a human takes it from there. A not-converging
stop is picked again only once its diff against main changes: a rebase
or a merge of main that leaves the PR's own changes as they were does
not re-select it, and a push that changes them does. The comparison is
with the stopped round's `diff_fp`, from its confirmed shared record or
from `premove_stop_fp`. When no fingerprint is recorded, a moved head
alone re-selects it.

## Edge cases this contract states explicitly

- **PR or issue closed mid-round** (spec.md Edge Cases): every job
  re-checks `wing-commander-lifecycle-gate`'s `is-open` output
  immediately before its own next durable action; a closed PR/issue mid-
  round stops the round without posting findings — the same
  re-check-before-a-durable-action discipline
  `wing-commander-board-stop-check` applies to board-loop issues (that
  composite itself is not used here; see job 7).
- **Two lifecycle PRs ready at once**: a selecting run picks up to the
  batch size of them, oldest first, and dispatches one per-PR run each;
  the per-PR concurrency groups keep one round per PR (owner decision,
  2026-12-04).
- **Human changes-requested review during a round**: `disposition` and
  `merge` both re-read `gh pr view --json reviews` fresh (D6) rather than
  a value cached earlier in the same run — a round that completes after a
  human's `CHANGES_REQUESTED` review does not overwrite or race it,
  because nothing this workflow does calls `REQUEST_CHANGES` or dismisses
  an existing review.

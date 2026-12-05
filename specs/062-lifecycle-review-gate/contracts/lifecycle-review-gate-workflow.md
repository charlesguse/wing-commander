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
   a PR stopped as `not-converging` or `budget-exhausted` whose diff
   against main still matches the stopped round's recorded fingerprint
   (spec 116 FR-008, `wc_convergence.py rearmed`; see "Round budget"),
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

4. **`review`** — the reviewer step (contracts/review-and-findings.md):
   Claude Code's `code-review` capability via the `Skill` tool, an
   explicit model/turn ceiling, a `COMMENT`-only posted review
   (`wing-commander-post-review-comment`), and the fenced
   `wing-commander-review-findings` block schema-validated against
   `board-review-finding.schema.json`.

5. **`disposition`** — deterministic (D11): reads the current `review_gate`
   marker (T074), partitions findings by `in_scope`, dedupes against its
   `folded_fingerprints`/`filed_fingerprints`, files out-of-scope survivors
   (`wing-commander-durable-failure-issue`), renders in-scope survivors
   into a tasks.md section, and — only if that section is non-empty —
   calls `wing-commander-fold-commit` then `wing-commander-fold-dispatch`
   (contracts/fold-integration.md). Writes nothing durable itself: it
   outputs this round's data (round, outcome, findings_open, the
   post-round fingerprint sets) for `report` to write, once, into the
   marker (T074/F3 — `disposition` no longer commits `review_gate`
   anywhere, since a commit to the reviewed branch is exactly what made
   auto-merge unreachable). T070/FR-013/FR-020: "clean" here means zero
   open IN-SCOPE survivors after dedup — a round whose only survivors are
   out-of-scope (still filed above) resolves `outcome: "clean"` and gets
   the same passing status as a round with no findings at all, never a
   round whose raw counts alone were nonzero.

6. **`report`** — the review_gate marker's SOLE writer (T074/F3): posts
   the round's outcome to the lifecycle issue -- round number, head SHA,
   finding count, result (FR-015) -- and the cost line via
   `wing-commander-metrics-summary`'s existing `cost-line` output
   (FR-036) — the 8-stage pattern, not `board-loop.yml`'s silent-metrics
   pattern (research finding: board-loop never renders a cost line;
   this gate follows the stages that do, since spec.md US6 scenario 3
   requires the existing single home). Appends the marker
   (`wc_lifecycle_review_marker.py write`) to that same comment, unless
   the round failed/parse-failed (in which case nothing is written, so a
   retryable round never counts against the budget or FR-021's dedup).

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

`env.LIFECYCLE_REVIEW_ROUND_BUDGET: 5` (D12). `disposition` checks the
round (`review_gate.round` + 1) against it once the round's review has
reported findings, before any fold or filing; on exhaustion the run posts the reason and the still-open findings to the lifecycle
issue (US2 scenario 4, FR-022) and does not select this PR again until
its diff against main changes (#889): a rebase or a merge of main that
leaves the PR's own changes as they were does not re-select it, a push
that changes them does. The comparison is with the exhausted round's own
record, which its review posted at the marker's head; a record with no
diff fingerprint falls back to the moved head. Once the budget is raised
past the marker's round the PR is no longer stopped, and a moved head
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

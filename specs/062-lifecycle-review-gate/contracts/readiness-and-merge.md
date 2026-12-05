# Contract: Readiness and Merge Preconditions

## `.github/scripts/lifecycle_readiness.py`

```python
def evaluate(pr_number: int) -> LifecycleReadinessDecision:
    """FR-001/FR-004/FR-005/FR-006. Fetches gh pr view <pr_number> --json
    headRefOid,statusCheckRollup,mergeable,mergeStateStatus fresh — never
    a value captured earlier in this run, matching board_readiness.py's
    own stated discipline. See data-model.md §4."""
```

### Conditions, in the order the report names them

1. **Checks green on the fresh `head_sha`** — every entry in the fresh
   `statusCheckRollup` belongs to `head_sha`; an empty rollup is
   `checks_green: false` (a head with no checks is not green —
   constitution VIII). Only each check's newest result counts: the rule is
   `board_readiness.py`'s own, called rather than copied (#889).
2. **Gate suite green on `head_sha`** — the `lint-workflows` entry within
   that same fresh rollup, not a second local re-run (matching
   `board_readiness.py`'s own precedent exactly).
3. **Mergeable** (new relative to `board_readiness.py` — D5): GitHub's
   `mergeable` field is `MERGEABLE` (not `UNKNOWN`/`CONFLICTING`); the
   board loop's readiness job never checks this because it never merges
   (only board-loop.yml's `merge` job does, for its fix PRs, with
   `WING_COMMANDER_BOARD_AUTO_MERGE` on -- spec 115), so no existing code
   answers this question for a lifecycle PR yet.
4. **Not yet reviewed at this head SHA** (new relative to
   `board_readiness.py` — D5): `review_gate.head_sha != head_sha`
   (FR-004/FR-005 — a pass never carries over to a head it was not derived
   on). `head_sha` here is the RECORDED value `select` reads off the
   lifecycle issue's own marker (T074/F3, `wc_lifecycle_review_marker.py`,
   threaded through as its own `review-gate-head-sha` output), compared
   against a fresh `gh pr view` snapshot's `headRefOid` — never `select`'s
   own captured PR head compared against itself, which always reads
   "already reviewed" (T069/#476 this cycle's convergence finding).

   **T074/F3 amendment**: `review_gate` no longer lives in `spec-meta.json`
   and is never committed to the reviewed branch — it lives on the
   lifecycle issue's own marker instead, written once per round by
   `report` alone. Since nothing this gate does ever commits to the
   reviewed branch, its head never moves on its own account, and no peel
   is needed: T069's `wc_review_gate_settled_head.settled_head` (a
   commit-subject peel `select` and `lifecycle_merge_preconditions.py`
   both used to recognise this gate's own bookkeeping) is deleted (T075/F2
   — that peel matched on commit *subject alone*, a forgeable trust
   boundary anyone who could push to the branch could exploit).
5. **Kill switch clear**: `WING_COMMANDER_LIFECYCLE_REVIEW_GATE_PAUSED !=
   'true'`, re-read in this step's own `env:` rather than assumed from the
   job-level `if:` (FR-006). Defence in depth, not a guaranteed mid-run
   kill (T078/F6): it is a `vars.` expression, not a live Variables read,
   so a pause reliably takes effect on the next run — the workflow states
   this once, at the `readiness` job's own `KILL_SWITCH_PAUSED` env.

`ready: true` only when all five hold. Any single failure is a normal
outcome (FR-001 scenario 4): the unmet condition is stated on the
lifecycle issue rather than a pass reported, and the PR is picked up
again on a later run.

## `.github/scripts/lifecycle_merge_preconditions.py`

```python
def evaluate(pr_number: int) -> LifecycleMergePreconditions:
    """FR-026/FR-027/FR-030. Calls lifecycle_readiness.evaluate() fresh,
    then re-derives the three merge-only conditions below against the
    same fresh snapshot. See data-model.md §5."""
```

### Conditions

1–5. Every `lifecycle_readiness.py` condition above, re-derived fresh
   (never the `review` job's earlier evaluation — the head SHA may have
   moved since, spec.md Edge Cases: "the head SHA moves mid-round").
6. **Round clean at this exact head SHA**:
   `review_gate.head_sha == head_sha and review_gate.outcome == "clean"`.
   The `head_sha` half is evaluated against the same raw fresh
   `headRefOid` condition 4 above uses — T074/F3: `review_gate` never
   lives on the reviewed branch, so nothing this gate does ever moves that
   head on its own account, and no peel (T069, deleted by T075) is needed.
   `--match-head-commit` below targets that same current tip.
7. **Zero open in-scope findings**: `review_gate.findings_open == 0`
   (redundant with 6 in the common case, but independently checked —
   FR-026 lists it separately, and a finding could in principle be
   reopened by a later process without changing `outcome`).
8. **No unresolved human changes-requested review**: fresh `gh pr view
   --json reviews`; any `CHANGES_REQUESTED` review whose author is not
   this App's own bot identity blocks the merge (FR-026, US4 scenario 4).
9. **The decided-alert register is untouched**
   (`decided_alert_register_untouched`; spec 138 FR-011, Principle X): the
   pull request's changed files, read fresh over REST after the head
   (every page, beside the pull's own `changed_files` count and head, the
   pull read again after the pages), name no file at
   `.github/decided-alert-classes.json` and none renamed from it. A file
   list that cannot be read, is not exactly its count long, was counted at
   another head, or was paged while the head moved fails this condition. Such a pull request
   is left to the owner. The path is fixed in this repository, never an
   input or a variable (constitution VII).
10. **Principle X names the register condition**
    (`principle_x_names_register`; spec 138 FR-011d): the constitution read
    from the default branch at merge time carries the literal "does not
    touch the decided-alert register", the lifecycle gate's own clause, in
    Principle X's own section (read through
    `wc_constitution.principle_section`). The register named only for the
    board loop's merges or under "What stays human" does not count. An unreadable constitution fails
    it. This is the parity check spec 119 chose for its hold label: no
    lifecycle auto-merge happens while the code enforces a condition
    Principle X does not name.

Conditions 9 and 10 read the register path, the rename rule, the
whole-list rule and Principle X only through
`.github/scripts/wc_decided_alert_register.py`, the rule's one home, which
the board loop's merge (`board_merge.py`) shares.

**Amended by spec 147 (FR-002, FR-006).** `evaluate()` no longer carries
these ten conditions. It reads the fresh merge-evidence verdict for the
exact head (`wc_merge_evidence.fresh_verdict()`, the one home of every
merge condition, kind `final`; conditions 1–10 above are what that verdict
requires) and decides solely from it, the kill switch
(`WING_COMMANDER_LIFECYCLE_REVIEW_GATE_PAUSED`) and the auto-merge
variable (`WING_COMMANDER_LIFECYCLE_AUTO_MERGE`) excepted. Its conditions
are `kill_switch_clear` and `merge_verdict` (`MERGER_CONDITIONS`).
`may_merge` is true only when both hold; `unmet_reason` is the verdict's
first unmet condition, `no_verdict` when it could not be read, was
incomplete or the head moved, or `wrong_kind` for a verdict of another kind;
`pending` stays true only when the gate suite's own report is all that is
missing. FR-027 still requires stating *which* condition failed.

## On `may_merge: true`

`gh pr merge --squash "$PR" --match-head-commit "$SHA"` (contracts/
lifecycle-review-gate-workflow.md job 7). `--match-head-commit` is a
second, independent guard beyond the fresh re-derivation above — if
GitHub's own view of the head SHA has moved between this script's read
and the merge call, the merge itself fails rather than merging a
different commit than the one just evaluated (belt-and-suspenders against
the exact race spec.md's Edge Cases name).

On success: announce on the lifecycle issue with the head SHA, the round
number, and the conditions checked (FR-029). On failure: if the failure
text matches GitHub's workflow-scope refusal, state that reason and stop
(FR-030, research.md D14); otherwise state the generic failure and stop.
Never `--admin`, never a second merge method, never a route around the
refusal (FR-030, CLAUDE.md's "Working the issue board" merge-scope
rule).

## On `may_merge: false`

State `unmet_reason` on the lifecycle issue (FR-027); the PR remains open
for a human. This is the shipped-default path for every lifecycle PR
until a maintainer sets `WING_COMMANDER_LIFECYCLE_AUTO_MERGE` (SC-005).

## Gate: `verify-lifecycle-readiness.py`

Fixtures (mirroring `verify-board-readiness.py`'s six-case shape, plus
the two conditions this script adds):
1. Stale check summary (rollup reflects an older `headRefOid`) → not
   ready.
2. No checks at all on the head → not ready.
3. `mergeable: CONFLICTING` → not ready, named distinctly from "checks
   not green".
4. `review_gate.head_sha` already equals the fresh head → not ready
   ("already reviewed at this SHA"), distinct from every other reason.
5. Kill switch set → not ready, stand-down recorded.
6. All five conditions hold → ready.

## Gate: `verify-lifecycle-merge-preconditions.py`

Fixtures:
1. Every readiness condition holds but `review_gate.outcome ==
   "findings"` → `may_merge: false`, reason names "round not clean".
2. Readiness holds, round clean, but an open human `CHANGES_REQUESTED`
   review exists → `may_merge: false`, reason names the human review.
3. Readiness holds, round clean, no human review, `findings_open == 0` →
   `may_merge: true`.
4. Head SHA moved between the review round and this evaluation
   (`review_gate.head_sha != current head_sha`) → `may_merge: false`,
   falls through to readiness condition 4 above, reason names "not yet
   reviewed at this SHA" rather than a merge-specific reason (the stale
   round is simply not a round for this head at all).
5. Everything else holds, but a changed file is the decided-alert
   register, was renamed to it, or was renamed from it → `may_merge:
   false`, reason `decided_alert_register_untouched`. The same when the
   file list is unreadable, shorter or longer than the pull's count, or
   counted at another head. A path that only resembles the register
   merges.
6. Everything else holds, but Principle X's own section does not carry
   "does not touch the decided-alert register" (the phrase only in a Sync
   Impact Report above it or in a later section, or the register named only
   for the board loop's merges and under "What stays human"), or the
   constitution could not be read →
   `may_merge: false`, reason `principle_x_names_register`.

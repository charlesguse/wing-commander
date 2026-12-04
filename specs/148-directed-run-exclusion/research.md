# Research: Directed Board-Loop Runs Honour Board Exclusion

No `[NEEDS CLARIFICATION]` markers remain in spec.md. The decisions below
resolve the build-level unknowns the spec leaves to the plan.

Note: the run's `setup-plan.sh` call was denied by the run's tool allowlist,
so the plan artifacts were written by hand from the template.

## D1: Where the directed exclusion check runs

- **Decision**: A new `directed-admission` job in `board-loop.yml`, running
  only when `inputs.directed-stage` is `triage`, `review` or `readiness`.
  It reads the issue live (`gh issue view --json state,labels`), resolves
  the duplicate marker and the linked spec-request state, and calls one new
  function `board_eligibility.directed_admission()`. That function calls
  the existing `is_excluded()`; it carries no second copy of the rule
  (FR-001). `resolve-model`, `triage`, and the directed branches of
  `review`/`readiness` gain `needs.directed-admission.outputs.admitted`
  conditions.
- **Rationale**: One job gates all three stages, so a new aimable stage has
  one place to opt in. Doing it in a job rather than a step per stage keeps
  `is_excluded()` as the only home. `resolve-model` already reads the
  directed issue, so it must also wait (it is harmless, but a stood-down run
  should do no work).
- **Alternatives**: a step inside each stage job (three copies, drift
  risk); doing it in the prove step before dispatch (misses FR-004's
  "live state when the run starts" and manual dispatches).

## D2: Reuse of the duplicate re-admission carve-out

- **Decision**: `directed_admission()` takes the issue JSON, its comments
  and the spec-request state map, and uses `_find_duplicate_marker()` and
  `spec_request_numbers_to_resolve()` exactly as `select` does.
- **Rationale**: FR-001 and User Story 1 scenario 3.

## D3: Unreadable, non-numeric or PR targets

- **Decision**: `directed_admission()` returns `(False, "unreadable")` for
  an issue it cannot read, a non-numeric input, or a number that names a
  PR. The job then exits non-zero, so the run fails visibly (FR-004) and
  nothing downstream runs.
- **Rationale**: Never treat unreadable as admitted.

## D4: How the prove step learns a directed run stood down

- **Decision**: The stand-down is carried by the directed run's own
  artifact, `directed-stand-down` (one JSON file: `{"reason": "..."}`),
  uploaded by `directed-admission` when it stands down. The prove step,
  after the redrive composite returns `success`, lists the dispatched run's
  artifacts (`gh api` / `gh run download`) and, when the artifact exists,
  reads the reason. When the redrive concludes `failure`, the prove step
  inspects the run's jobs; a failed `directed-admission` job means
  `unreadable`. A new pure function `board_prove.directed_run_effect()`
  turns those two reads into `(stood_down, reason)`.
- **Rationale**: The stand-down must conclude successfully and post no
  comment on the issue (FR-002), so neither a conclusion nor a comment can
  carry it. Reading the issue's live state again in prove would be racy
  (FR-004). An artifact is per-run, deterministic and not on the issue.
- **Alternatives**: a distinctive job name (cannot hold the reason);
  re-reading the issue in prove (racy); a run-name suffix (the run name is
  fixed at dispatch).

## D5: New proof outcome

- **Decision**: `OUTCOME_REASONS` gains `excluded`; `outcome_reason()`
  takes a new `directed_exclusion_reason` argument and returns `excluded`
  when the conclusion is `success` or `failure` and a reason is set. The
  exclusion reason (`closed`, `board:stalled`, the excluding label,
  `unreadable`) is carried alongside in the comment text and the marker's
  detail, not as a ninth-and-tenth outcome. The issue stays open, no
  `proven` marker is written, and the metrics `run-label` is
  `proof: not proven, target excluded`. Priority: `group-busy`,
  `nothing-reaches`, `no-target` stay ahead of it. `board_prove_recovery`'s
  recoverable set is unchanged (`excluded` is not recoverable).
- **Rationale**: FR-005, FR-006 and the spec's own Assumption that it is
  a new row, not folded into `no-target`.

## D6: Per-stage table and its gate

- **Decision**: `board_eligibility.DIRECTED_EXCLUSION` maps every stage in
  `board_prove.aimable_jobs` to `"checked"` or `("exempt", reason)`:
  triage, review, readiness checked; prove exempt with the spec's reason.
  New gate `verify-directed-run-exclusion.py` fails when an aimable job is
  absent from the table, when a `checked` stage's `if:` in `board-loop.yml`
  does not depend on `directed-admission`, when `directed-admission` calls
  anything but `board_eligibility.directed_admission` (no inline
  re-derivation), and when the exempt row has no reason. Each failure
  branch gets a checked-in fixture (Principle VIII).
- **Rationale**: FR-008 and SC-005.

## D7: Prove stays exempt

- **Decision**: `prove-gate`/`prove` gain no admission check, including
  `directed-recovery=true`. Spec 096's recovery contract is untouched.
- **Rationale**: FR-003 and the round-4 clarification.

## D8: Contract amendments

- **Decision**: Amend
  `specs/060-self-redrive-concurrency/contracts/directed-proof-run.md`
  (per-stage exclusion table, the `directed-admission` job) and
  `proof-outcome-taxonomy.md` (a new `excluded` row, its `unreadable`
  detail, its metrics label) in this feature's own contracts first, folded
  into those files during implementation (contracts stay live). Update
  `docs/reference.md` if it lists the directed-run behaviour or outcomes.

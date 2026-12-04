# Research: merge verdict check (spec 147)

No `[NEEDS CLARIFICATION]` markers remain in spec.md. The spec delegated six choices to the plan; each is decided here.

## D1. Status name

- **Decision**: `wing-commander/merge-evidence` (commit status context). A repository variable is not introduced; the name is a constant in `wc_merge_evidence.py` shared by the poster, the audit, the ruleset file and the gates.
- **Rationale**: namespaced like the existing `lifecycle-review-gate` status; one constant means the ruleset, poster and audit cannot drift (a gate checks the ruleset file against the constant).
- **Alternatives**: `merge-evidence` (collides more easily with a hand-posted context); a variable (every consumer of the name would have to read it, and a ruleset file cannot).

## D2. Session entry point and the fresh verdict

- **Decision**: `python3 -I .github/scripts/wc_merge_evidence.py verdict --pr N [--head SHA]`. It fetches a fresh snapshot of the PR (same `collect` path as the hourly run, restricted to one PR), runs `evaluate()`, re-reads the head, and prints the spec 125 record as JSON plus a one-line summary. Exit 0: complete, no unmet condition, record head equals the re-read head (and equals `--head` when given). Exit 1: complete with an unmet condition (first unmet printed). Exit 2: unreadable, incomplete, or head moved: "no verdict". The mergers import the same `fresh_verdict(repo, pr, ...)` function.
- **Rationale**: FR-003/FR-007; one code path for all three mergers and the poster; exit codes let CLAUDE.md prose stay a single sentence.
- **Alternatives**: reading the hourly ledger (rejected by the spec: stale, never authorizes a merge); a separate script (second home for the conditions).

## D3. Moving merger-only conditions into the verdict (FR-004)

- **Decision**: build a parity table first (task 1 of implement): each condition in `board_merge.evaluate_fix`/`evaluate_bump` and `lifecycle_merge_preconditions.CONDITIONS`, mapped to the spec 125 condition that already covers it or to a new condition added to `evaluate()` for that kind. Known merge-only items to move: decided-alert register untouched, `principle_x_names_register`, hold label, no unresolved human changes-requested, snapshot completeness, size-and-path backstop for `board-fix`, bump verification at the head. Stay in the mergers as switches: `WING_COMMANDER_BOARD_AUTO_MERGE`, `WING_COMMANDER_BOARD_LOOP_PAUSED`, `WING_COMMANDER_LIFECYCLE_AUTO_MERGE`, `WING_COMMANDER_LIFECYCLE_REVIEW_GATE_PAUSED` (clarification round 4), and the refusal handling after GitHub refuses.
- **Rationale**: no condition may be dropped; the verdict stays about the head's evidence. The table is also the fixture index: one fixture per moved condition proving the merger refuses when only that condition fails.
- **Alternatives**: leave some conditions in the mergers (violates FR-005); put the switches in the verdict (would turn statuses red when paused, rejected in round 4).
- **Risk**: new conditions change spec 125 verdicts for open PRs (the hourly record and audit gain conditions). Merge-only conditions are added with result `met` for kinds that do not merge by bot (spec, maintainer) so existing audit history is not rewritten; `validate_record` accepts the extended list.

## D4. Posting job shape and credential confinement

- **Decision**: new wrapper `wing-commander-merge-evidence-status.yml`, two jobs:
  - `verdicts`: `permissions: contents/pull-requests/checks/statuses/actions: read`; checkout of the default branch only; runs `wc_merge_evidence.py post-plan` which computes a fresh verdict per open PR and writes `post-plan.json` (`[{pr, head, verdict: pass|fail|incomplete, first_unmet}]`); uploads it. No posting credential.
  - `post`: `needs: verdicts`, `environment: merge-evidence-status`, `permissions: {}`; checkout of the default branch; `actions/create-github-app-token` with the posting App's id/key from that environment; runs `wc_merge_evidence_post.py` which re-reads each PR's current head, drops entries whose head moved, looks up the existing status of the name on the head, and posts per the rule in D6. Never merges, approves, labels, pushes or comments (FR-011).
- **Rationale**: FR-009, FR-014, FR-015. The job holding the key runs a small script on trusted data only; the job that reads PR-derived data holds only `github.token` read permissions. The environment's name is `merge-evidence-status`; the owner restricts it to the default branch in settings (docs/setup.md).
- **Alternatives**: one job (credential and PR-derived parsing together; rejected); `github.token` (rejected by owner).
- **Refusal off the default branch**: reuse `wing-commander-watch-guard` in both jobs; kill switch `WING_COMMANDER_MERGE_VERDICT_STATUS_PAUSED` (FR-013).

## D5. Posting timing

- **Decision**: triggers are `schedule` (`*/10 * * * *`), `pull_request_target` (`opened`, `synchronize`, `reopened`, `ready_for_review`) and `workflow_run` completion of the PR-time lint workflow, plus `workflow_dispatch`. `pull_request_target` runs the default branch's definition and the workflow never checks out the PR (the `ref:` is pinned to the default branch, as in the existing audit workflow). A concurrency group per workflow serializes runs without cancelling.
- **Rationale**: a head's status follows its passing verdict within minutes once checks finish, which matters only after a ruleset is applied (spec round 3). The schedule is the backstop for missed events.
- **Alternatives**: hourly only (a bot merge could be refused for up to an hour once enforced); `check_suite` events (noisier, same effect as `workflow_run`).
- **Residual**: after a ruleset is applied, a merger can still meet a refusal on a head not yet posted; it hands it to a maintainer per specs 115 and 062 (spec Edge Cases). Documented in docs/reference.md "Known limits".

## D6. Post/overwrite rule

- **Decision**: for each plan entry whose head is still current: if verdict = pass and the head has no passing status of the name from the posting identity → post `success`. If verdict ≠ pass and the newest status of the name on that head from the posting identity is `success` → post `failure` (description = first unmet). Otherwise post nothing. The posting identity is established by the statuses' `creator.login` equal to the App's slug (read from `GET /app`-equivalent via the token action output).
- **Rationale**: FR-008, FR-010, FR-012. A hand-posted status of the same name by anyone else is ignored by both poster and audit.
- **Alternatives**: always post pending/failure (turns spec/maintainer PRs red before a ruleset exists; rejected by spec).

## D7. Verdict must not read its own status

- **Decision**: `_checks_condition` excludes the context `wing-commander/merge-evidence` the same way it already excludes `lifecycle-review-gate` (rule `without-gate-status`). One shared exclusion tuple.
- **Rationale**: FR-012; otherwise a status the verdict produced could feed the next verdict.

## D8. Audit additions

- **Decision**: `build_audit_entry` gains `status` ∈ {`present`, `absent (found: …)`} computed from the statuses list for the merged head, taking the newest status of the name from the posting identity created before `merged_at`; and `ruleset` ∈ {`no ruleset`, `active`, `active (bypass list not empty)`, `inactive (break-glass)`, `not read`}. State at merge time comes from `GET /repos/{r}/rulesets` plus each ruleset's history (`/rulesets/{id}/history`). A second step, with its own App token (`Administration: read`, held only by the `audit` job), is the only reader. With no token or a refusal every entry is `not read`, never `active`. Switch-off / bypass-widened events in the window become their own section entries (FR-020).
- **Rationale**: FR-018 to FR-020, FR-023. Only `active` counts as enforced.
- **Alternatives**: reading the audit log API (org-level only; rejected).

## D9. Gates (Principle VIII)

- `verify-merge-verdict-single-home.py` — AST/regex check that `board_merge.py` and `lifecycle_merge_preconditions.py` import and call `fresh_verdict` and contain no condition names beyond switches; fixture with a planted copy must fail.
- `verify-merge-evidence-status.py` — the posting workflow: pinned default-branch checkout, no `pull_request.head` reference, no checkout of PR refs, `post` job is the only one naming the App secret, no merge/approve/label/comment/push call; fixtures per violation.
- `verify-merge-evidence-ruleset.py` — ruleset targets only `main`, requires pull request and the status context from the posting App's integration id placeholder, empty bypass list, and is not applied (SC-007: no `rulesets` call that creates one anywhere in `.github/`).
- `verify-merge-evidence.py` extended with enforcement fixtures for all five ruleset states and status present/absent/foreign.
- Each registered in `run-local-gates.py` and `lint-workflows.yml`; comments canonical per CLAUDE.md "single home".

## Appendix D3a. FR-004 parity table

Left column: the condition in the merger today. Right column: where the verdict covers it (spec 125 condition in `wc_merge_evidence.evaluate()`), or "move" with the kind that gains it.

### `board_merge.evaluate_fix` (`CONDITIONS_FIX`, kind `board-fix`)

| Merger condition | Verdict home |
|---|---|
| `switch_on` | stays in merger (`WING_COMMANDER_BOARD_AUTO_MERGE`) |
| `kill_switch_clear` | stays in merger (`WING_COMMANDER_BOARD_LOOP_PAUSED`) |
| `snapshot_complete` | covered: `complete` / `not_read` (`board_merge.snapshot_complete`) |
| `eligible_class` | covered: `assign_kind()` (kind `board-fix`) |
| `decided_alert_register_untouched` | move: `decided_alert_register_untouched` for kinds `bump`, `board-fix`, `final`; `met` for `spec`, `maintainer` |
| `checks_green` | covered: `checks_green_with_gate_suite` |
| `gate_suite_green` | covered: `checks_green_with_gate_suite` |
| `review_converged` | covered: `review_verdict_at_head` |
| `backstop_holds` | move: `size_path_backstop` for `board-fix` (size and path measured at the exact head; `met` for other kinds) |

### `board_merge.evaluate_bump` (`CONDITIONS_BUMP`, kind `bump`)

| Merger condition | Verdict home |
|---|---|
| `switch_on`, `kill_switch_clear` | stay in merger |
| `snapshot_complete` | covered: `complete` |
| `attributed_to_auto_update` | covered: `assign_kind()` (kind `bump`) |
| `decided_alert_register_untouched` | move (as above) |
| `checks_green`, `gate_suite_green` | covered: `checks_green_with_gate_suite` |
| `verification_passed_at_head` | covered: `verification_confirmed` |

### `lifecycle_merge_preconditions.CONDITIONS` (kind `final`)

| Merger condition | Verdict home |
|---|---|
| `checks_green`, `gate_suite_green` | covered: `checks_green_with_gate_suite` (rule `without-gate-status`) |
| `mergeable` | move: `mergeable` for kind `final` (GitHub's `mergeable` at the exact head) |
| `reviewed_at_this_head` | covered: `gate_round_at_head` |
| `kill_switch_clear` | stays in merger (`WING_COMMANDER_LIFECYCLE_REVIEW_GATE_PAUSED`) |
| `round_clean` | covered: `round_clean` |
| `no_open_findings` | covered: `zero_open_in_scope` |
| `no_unresolved_human_review` | covered: `no_unresolved_changes_requested` |
| `decided_alert_register_untouched` | move (as above) |
| `principle_x_names_register` | move: `principle_x_names_register` for kind `final` |

Also stays in the merger: `WING_COMMANDER_LIFECYCLE_AUTO_MERGE`, and the refusal handling after GitHub refuses.

## D10. Documentation and rules

- `docs/reference.md` (FR-021) and `docs/setup.md` (App creation, environment, apply, break-glass, removal; audit App); live contract amendments (FR-022).
- CLAUDE.md's fix-PR merge rule changes to "compute the verdict fresh; the verdict wins". That is a change to rules agents run under, so the implement PR carries the wording as a separate commit and flags it for the owner's approval (CLAUDE.md "Deciding without the owner", item 1). The ruleset and App creation remain owner settings.

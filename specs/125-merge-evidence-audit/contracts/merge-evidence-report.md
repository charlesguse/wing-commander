# Contract: merge evidence reports

Layer: consuming instrument; not part of the `workflow_call` published contract. Live: fix like code.

## 1. Reading the current verdict for a pull request (FR-018)

```
gh api "repos/<owner>/<repo>/actions/artifacts?name=merge-evidence-ledger&per_page=100" \
  --jq '[.artifacts[] | select((.expired | not) and .workflow_run.head_branch == "main")] | sort_by(.created_at) | last | .workflow_run.id'
gh run download <run id> -n merge-evidence-ledger -D <empty dir>
jq '.records["<pr>@<head>"]' <dir>/ledger.json
```

The ledger is found by artifact name, not by the latest successful run: the daily audit runs and paused runs upload no ledger.

The reader MUST compare `<head>` with the PR's current `headRefOid`. No record for the current head means "not yet computed", never "met". `written_at` shows how old the ledger is.

## 2. Ledger invariants

- Exactly one record per `(pr, head)`; a later run replaces it.
- A record never counts evidence naming another commit (FR-010), never counts a maintainer-account record (FR-009), and never reports `met` for a condition that depended on a part not read (FR-005).
- No record, artifact or section is a check run or commit status, and no merge job reads the ledger or the section (FR-017, FR-019). **Amended by spec 147:** a merge job reads the verdict itself, computed fresh for the exact head (`wc_merge_evidence.fresh_verdict()`), never the ledger or the section; and a separate workflow, `wing-commander-merge-evidence-status.yml` (spec 147 contracts/merge-evidence-status.md), posts the `wing-commander/merge-evidence` commit status from a fresh verdict. This audit workflow still writes no status.
- Every record a run writes passes `wc_merge_evidence.validate_record()` (data-model.md's VerdictRecord as a type). A record that does not fails the run before it reaches the ledger or the audit.
- A `maintainer` record's `review_round_record` is met only when the shared reviewer's newest round on the pull request, at any head (`wc_shared_review.deciding_round()`), names the exact head, reads `clean`, was posted by the App and is confirmed by the run it names (`wc_shared_review.confirm_record()`). A round at an earlier head never decides once a newer round exists at another head, so a force-push back to an earlier clean head is unmet (owner decision on #890, 2026-11-28). **Amended for #1635 (owner decision, 2026-12-13):** a round that reads `undetermined` also meets the condition when its one gap is the check that fails without the fix (`problem_real` and `change_fixes` positive against a purpose the round had, `check_fails_without_fix` not determinable, nothing open, as both the comment and the confirming run's artifact record it; `wc_merge_evidence.text_only_exempt_round()`) and deterministic code proves the change is description text only (`wc_text_only_change.description_only_change()`: every file in a changed-file list read whole at the head is a workflow or action metadata file read at the merge base and the head, neither side uses a YAML alias, and the two are byte-identical and parse equal once the values of `description` keys at documentation positions -- workflow_call and workflow_dispatch inputs, workflow_call outputs and secrets, an action's own, its inputs' and outputs' -- are cut out; a `description` key anywhere else is behaviour). The reviewer's own verdict is unchanged (spec 127 FR-014).
- A `board-fix` record carries `backstop`: the board loop's size-and-path backstop measurement as its readiness report on the pull request recorded it (`{holds, head}`, from the App's newest `decision:` line; `wc_merge_evidence.recorded_backstop()`), or null when there is none. The record's own `size_path_backstop` condition still treats the backstop as held at its head. **Amended for #1528 (owner decision, 2026-12-05):** the audit replay of a merged `board-fix` PR evaluates `size_path_backstop` from the `backstop` of the ledger record for (pr, last head) computed at or before the merge (`wc_merge_evidence.with_ledger_backstop()`): a recorded breach, or a measurement at another commit, is unmet. A merge with no such record, or one whose record carries no `backstop`, leaves the condition out, as before.
- `reported_conditions` holds conditions reported beside the verdict that never change `first_unmet` or the result. Today it holds one, `ci_definition_from_default_branch`, which is unmet when the PR changes any path under `.github/`.

## 3. Audit section in "Board status"

A collapsed `<details>` block: header (window, built time, watching-period end, the note that owner and session merges are not told apart); one line per merged PR — `#N kind merged_commit as-of-merge result, first unmet, merged by, recorded|reconstructed` plus linked decision record; then "reached main without a pull request"; then open PRs' latest verdicts naming their heads. Statuses `never`, `paused`, `failed`, `unreadable` replace the body with a one-line notice. Over size: names-only form with a "shortened" line, every entry still present.

## 4. Workflow surface

- Triggers: `schedule` hourly (`7 * * * *`) and daily (`41 5 * * *`); `workflow_dispatch` with one input `job`.
- Refuses on a non-default ref before reading any pull request, check or artifact (each job first checks out the default branch, never the dispatched ref, because the refusal and the pause test live in the `wing-commander-watch-guard` composite); writes nothing while `WING_COMMANDER_MERGE_EVIDENCE_PAUSED` is set.
- Permissions are read-only; artifacts: `merge-evidence-ledger`, `merge-evidence-section`. **Amended by spec 147:** the `audit` job alone later holds a second, read-only credential (an App with Administration: read) to report whether a ruleset enforced the status (spec 147 FR-018 to FR-023); no job of this workflow posts anything.

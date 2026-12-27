# Research: Feature Health Diagnosis

No `[NEEDS CLARIFICATION]` markers remain in spec.md. The decisions below settle choices the spec leaves to the plan. `.specify/scripts/bash/setup-plan.sh` was denied in this run, so the plan files were written by hand.

## D1. Where the code lives
- **Decision**: One new script, `.github/scripts/wc_feature_diagnosis.py`, with subcommands `due`, `gather`, `pick`, `validate`, `post` and `stale-check`. It reuses `wc_feature_health.py` for reading the registry and the report. A new workflow, `.github/workflows/wing-commander-feature-diagnosis.yml`, has a daily schedule and a `workflow_dispatch` input `fresh_episode_record`.
- **Rationale**: Shared logic has one home. Decision logic is deterministic code (FR-003, Principle IX) and unit-testable from fixtures.
- **Alternatives**: Extend the feature-health workflow. Rejected: it is read-only with a 15-minute limit, and the diagnosis needs write permissions, so the permissions must not merge.

## D2. Episode record store
- **Decision**: A JSON file `episodes.json` on the metrics branch (`WING_COMMANDER_METRICS_BRANCH`), read and written only by the diagnosis script. The "a record was posted" proof is kept apart from it: the hidden marker `<!-- wc-diagnosis-record:<feature>:<episode-start> -->` in each posted Board status comment. The script reads it by listing the comments of the Board status issue, completely or not at all.
- **Rationale**: The two stores are independent, so losing the file does not lose the proof (FR-007). The metrics branch is already the repo's durable store for run records. Pagination that cannot be completed reads as unreadable (FR-011).
- **Alternatives**: A hidden block in the Board status body. Rejected: the one writer rewrites that body daily. Issue-comment-only state. Rejected: a second writer, and ordering is harder to prove.
- **Open for owner**: if the metrics branch is unavailable, the store reads as unreadable and the diagnosis skips (loud, safe).

## D3. Ordering for idempotence
- **Decision**: `post` writes the episode record first (marks "diagnosing"), then the comment with its marker, then the backlog line. On a rerun a marker found with no matching episode entry repairs the entry instead of posting again.
- **Rationale**: SC-004 and FR-007: no duplicate record if the run dies between steps.

## D4. Agent step
- **Decision**: One `claude-code-action` step on Sonnet (`claude-sonnet-5-5`) with `--max-turns 8`, no write token (`contents: read` only, its own job), no web tools, tools limited to Read on the evidence file. Input is `evidence.json`, framed as untrusted data. Output is strict JSON `{feature: {cause, links[]}}`. `validate` drops any entry for a feature not given, any link not in that feature's gathered link set, and any entry that fails the schema. It neutralises mentions, HTML comments, `wing-commander` pipeline markers and closing keywords in all non-system text.
- **Cap**: at most 5 features go to the agent, longest called out first. The rest say "cause not worked out because of the daily limit".
- **Daily limit proof**: before the agent job, a deterministic step reads a marker comment `<!-- wc-diagnosis-agent-day:YYYY-MM-DD -->` on the Board status issue and posts it before the invocation starts (so a failed run still counts). If the read is incomplete, the agent job is skipped (FR-008).
- **Alternatives**: Opus. Rejected by the spec (Sonnet; Principle II).

## D5. Notifying the owner (FR-009)
- **Decision**: The record comment always carries a code-added mention of the repository owner login (`github.repository_owner`). The bot-opened issue may not notify, and a mention is cheap and certain.
- **Rationale**: The spec asks the plan to check; a mention costs nothing. Evidence text is neutralised so only this mention is live.

## D6. Backlog line
- **Decision**: Written with `board_backlog_edit.py` (fetch, apply, write, read back, retry) with line `- [ ] diagnosis: <feature> — <comment url>`. Skipped for the feature named `board loop`. Failure is named in the comment text (the comment is posted last, after the attempt) and does not fail the record.

## D7. Staleness of builders (FR-012)
- **Decision**: `due` computes the staleness of the three builders (feature health, proof list, merge evidence audit) from the last successful run of each builder's workflow via the Actions runs API. Each builder maps to its registry feature. Staleness threshold is more than 2 days; a builder whose kill switch is set is not stale. The "Waiting on you" row is built in `wc_board_status.py` only if absent on main when implementing (check at implement time; add a test that asserts exactly one row per stale report).
- **Rationale**: Reading run history, not reports, keeps the diagnosis working when feature health itself is dead.

## D8. FR-015 staleness check
- **Decision**: A separate job `board-status-staleness` in the diagnosis workflow with no `needs`. It parses the "Updated" line in the Board status body, comments on the Roadmap issue once per stoppage (marker `<!-- wc-board-stale:<updated-date> -->`) and once on recovery (marker `<!-- wc-board-recovered:<updated-date> -->`). It stands down only on `WING_COMMANDER_BOARD_STATUS_PAUSED`. The schedule is `47 17 * * *`, away from board-status's own time (check `board-status.yml` at implement time) and from feature health's `29 6`.

## D9. Kill switch
- **Decision**: `WING_COMMANDER_FEATURE_DIAGNOSIS_PAUSED`, read through the `wing-commander-watch-guard` composite. The owner creates it. It gates the diagnosis jobs only, never the staleness job. Board status's diagnosis block reads the switch to show "paused".

## D10. Board status diagnosis block
- **Decision**: `wc_board_status.py` gets a block that reads `episodes.json` and a small `diagnosis-status.json` artifact (skipped / paused / cause-not-worked-out notices and last good run date), uploaded by the diagnosis workflow. Spec 126's section and contract are untouched.

## D11. Permissions (SC-005)
- Jobs: `gather` (`contents: read`, `actions: read`, `pull-requests: read`, `issues: read`), `agent` (`contents: read` only, no token for writes), `post` (`issues: write`, `contents: write` only for the metrics branch push via a scoped step), `staleness` (`issues: write`). A new `verify-feature-diagnosis.py` gate fails on any other write permission, any agent-job write token, or any write command outside the allowlist of FR-010.

## D12. Gates
- New `verify-feature-diagnosis.py` plus fixtures under `.github/scripts/fixtures/feature-diagnosis/`, wired into `lint-workflows.yml` and `run-local-gates.py` the way `verify-feature-health.py` is.

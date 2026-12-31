# Reference: what the pipeline does, its defaults and its limits

This page is the map: every loop this repository runs, what each one may do,
the default for each knob, and what this repository has set it to. It is
written to be looked things up in. Explanations live in one place each and
are not repeated here:

| For | Read |
|---|---|
| What a repository variable means | [setup.md §3](setup.md#3-repository-variables) |
| Every input of a published stage | [adoption.md, "Stage reference"](adoption.md#stage-reference) |
| How a stage works inside | [architecture.md](architecture.md) |
| The rules a session follows on the board | [CLAUDE.md](../CLAUDE.md) |
| Why a rule exists | [the constitution](../.specify/memory/constitution.md) |

**Two layers** (constitution VII), marked on every section below:

- **Published**: a `workflow_call` stage (`.github/workflows/<stage>.yml`)
  that any repository can pin. Its defaults are the stage's own input
  defaults.
- **This repository**: a wrapper (`wing-commander-*.yml`) or a workflow that
  exists only here. An adopter gets none of it by pinning a stage.

When this page and the code disagree, the code is right; fix the page. Nothing
checks it against the workflows yet (see [Keeping this current](#keeping-this-current)).

## At a glance

| Loop | What it does | Layer | Runs on | Uses an agent | Can merge |
|---|---|---|---|---|---|
| [Feature lifecycle](#feature-lifecycle) | issue → spec → plan → tasks → implement → final PR → cleanup | published stages, this repository's wrappers | events and dispatches | yes | no |
| [Spec PR review](#spec-pr-review) | reviews a settled draft spec PR, pushes small fixes, reports | this repository | hourly | yes | no |
| [Shared PR reviewer](#shared-pr-reviewer) | reviews one session fix PR on request and posts a round record, report-only | this repository | dispatch | yes | no |
| [Lifecycle review gate](#lifecycle-review-gate) | reviews up to 3 final PRs per run side by side, sends findings back for a fix cycle, may merge | this repository | every 10 minutes | yes | final PRs, behind a switch |
| [PR conversation](#pr-conversation) | acts on a maintainer's comment or review on a final PR | published stage, this repository's wrapper | PR comments and reviews | yes | no |
| [Board loop](#board-loop) | works one open issue: triage → route → fix → review → merge → prove | this repository | hourly | yes | its own fix PRs, behind a switch; never a Spec Kit bump PR |
| [Watchdog](#watchdog) | inspects every finished stage run and files defects | published stage, this repository's wrapper | after each stage run | yes | no |
| [Auto-release](#releases-and-upgrades) | proves the unreleased head end to end, then tags a release | this repository | daily | no (it drives the stages, which do) | no (it tags) |
| [Spec Kit updater](#releases-and-upgrades) | detects, verifies and proposes a Spec Kit upgrade | published stage, this repository's wrapper | daily | yes | no (only the owner merges its PR) |
| [Housekeeping](#housekeeping-and-observability) | rebase, cleanup, metrics, board status, proof list, image checks | mixed | events and daily | rebase and cleanup | no |

## Feature lifecycle

*Published stages; the triggers are this repository's wrappers.*

| Stage | Starts when (wrapper) | Model default | Turn budget | Produces |
|---|---|---|---|---|
| intake | a maintainer applies `spec-request` to an issue | `claude-opus-5-5` | 50 | draft spec PR (`spec-draft/NNN-slug` → `main`), `spec:NNN-slug` and `stage:spec` labels, clarification questions on the issue |
| clarify | a maintainer comments on a lifecycle issue in `stage:spec` or `stage:clarify` | `claude-opus-5-5` | 65 | the answers folded into the draft spec PR |
| plan | the spec PR merges | `claude-sonnet-5-5` | 110 | the plan on `spec/NNN-slug`; a plan PR, or a direct commit (see `plan-review`) |
| tasks | the plan lands | `claude-sonnet-5-5` | 60 | `tasks.md`, then a dispatch of implement |
| implement | dispatched by tasks, by itself for the next cycle, or by a review fold | `claude-sonnet-5-5` | 180 | one implement ⟲ converge cycle; then the next cycle or a dispatch of finalize |
| finalize | dispatched by implement | `claude-haiku-5-5` | 20 | the final PR (`spec/NNN-slug` → `main`), `stage:review`, manual steps reported on the issue |
| cleanup | a lifecycle PR closes; also daily | `claude-haiku-5-5` | 20 | when the final PR merges: branches deleted, `stage:done`, issue closed. A draft spec PR closed unmerged: draft branch deleted, issue left open. Any other lifecycle PR closed unmerged: `stage:stalled`, branches kept |

Limits and rules:

| Rule | Default | Knob |
|---|---|---|
| Entry | only a maintainer's `spec-request` label starts intake | none (constitution V) |
| Plan review | `pr`: a plan PR waits for a human merge. `auto` commits the plan and goes on to tasks | `WING_COMMANDER_PLAN_REVIEW` |
| Spec layout | `main`: the draft spec PR merges into the default branch. `series`: it merges into `spec/NNN-slug` (the configured spec prefix) and `main` moves only with the final PR. Recorded as `layout` in `spec-meta.json`, lowercased and checked once by intake; any other recorded value stops plan. Under `series` the plan stage records the approved `spec.md` hash through the `wing-commander-approval-point` composite action (`wc_approval_point.py`, gate `verify-approval-point.py`; a re-run without a PR number finds the merged draft PR on GitHub), finalize reports any change since approval, every lifecycle review round raises an unjustified change or an unreadable approval point as an in-scope finding so the PR cannot merge clean, `board-status` lists approved-but-unbuilt specs as `active` or `abandoned` (from the lifecycle issue's state), cleanup removes the feature branch of a rejected draft only while no draft has merged into it, and the daily end-to-end run alternates layout on each verification that actually ran (and runner mode every two) so mode and layout cover four combinations in four runs, setting the test repository's intake wrapper to that turn's layout and recording it as the verdict's `layout` beside `mode` (`verify-series-layout-wiring.py`) | `WING_COMMANDER_SPEC_LAYOUT` |
| Tasks review | `auto`: `tasks.md` is committed. `pr` opens a tasks PR | `WING_COMMANDER_TASKS_REVIEW` |
| Implement cycles per lifecycle | 5, then a `stage:stalled` hand-off that names how to resume | `WING_COMMANDER_MAX_ITERATIONS` |
| A failed implement pass | retried once, one tier up (`claude-opus-5-5`); a second failure stalls the lifecycle. A pass that built nothing counts as failed: buildable tasks remain, and it checked no task, landed no `converge:` commit, committed nothing outside the spec folder and named no valid blocker. That one is retried even when it already ran on the escalation model, on that same model. Every retry is given the failed pass's reason and closing message to read as data. A pass whose agent never started (the action failed in its own setup) is not retried and stalls at once. Neither agent can push: `implement-pre` runs the lifecycle guards, `implement` runs the agent with the model credential and a read-only token, and `implement-publish` checks its commits, pushes them with the App token and reads the result back. The retry runs the same way in jobs of its own: `gate-suite-implement-retry` runs the gate suite with no credential, `implement-retry` runs the agent, and `implement-retry-publish` pushes. `implement-finish` then reads the result of the pass and its retry back from the branch | `WING_COMMANDER_IMPLEMENT_ESCALATION_MODEL` |
| Implement on Opus | off; the `model:opus` label on the lifecycle issue opts in | label, or `WING_COMMANDER_IMPLEMENT_MODEL` |
| Implement on Haiku | off; the `model:haiku` label opts in (retry goes to Sonnet, `model:opus` wins) | label, `WING_COMMANDER_IMPLEMENT_HAIKU_MAX_TURNS` (180) |
| Hard turn stop | every agent step's `--max-turns` is 2.5 × its turn budget, rounded up | fixed (`wing-commander-turn-ceiling`) |
| Retry-leg gate suite in implement | a fixed budget of its own, separate from the cycle leg's: 25 minutes for the suite, inside a 30-minute step timeout, inside a 45-minute timeout for `gate-suite-implement-retry`. A suite still running at the budget is stopped and the verdict is `fail` with the reason `retry-leg suite exceeded its 25-minute budget (timeout)`, never `skipped`; the watchdog's cycle-outcome record keeps it as `fail` with that reason. A verdict that never arrived (the job was cancelled or lost) reads as a failure too. A timeout never lets the cycle converge | fixed |
| Post-agent gate suite in implement | after the agent step, a credential-free job (`gate-suite-implement-post`) runs the full gate suite on the head the cycle pushed, with a 25-minute budget inside a 30-minute step timeout. A cycle whose tasks are all checked converges only on a pass bound to that head (no suite in the repository: the tasks alone decide; a missing prerequisite, an absent, unbound or red verdict: not converged, and the issue comment names the post-agent full suite and its first failing gate). On a stall hand-off the verdict is informational: posted on the issue and carried into the final PR body, never blocking the hand-off. `implement-dispatch` reads it and makes the one dispatch | none |
| Missing gate-suite prerequisite in implement | when the repository has a gate suite and the post-agent or cycle-start gate job ran but found something it needs missing (pyyaml, actionlint, the pipeline checkout), the verdict is `fail` with the reason `gate-suite prerequisite missing: <name>`. Below the iteration cap the cycle posts one comment on the lifecycle issue starting `<!-- wing-commander:gate-suite-prerequisite-stop -->` that names it, and dispatches no next cycle; at the cap the hand-off to finalize is unchanged. While that stop stands, an implement run a bot dispatched does nothing; one a person dispatches posts `<!-- wing-commander:gate-suite-prerequisite-stop-cleared -->` and runs. A gate job that died is not a missing prerequisite, and a repository with no suite is never stopped (spec 145 FR-012) | fixed; a manual implement dispatch clears it |
| Paths the implement agent may not write | `.claude/`, `.git/` | `WING_COMMANDER_IMPLEMENT_NO_WRITE_PATHS` |
| Defects a stage files while working | implement and finalize file them, intake, clarify, plan and tasks do not; only a defect that can fail silently is filed, a loud or no-effect one is dropped and listed with its reason in the run summary; at most 3 per run after the drops (an implement cycle and its retry count separately when the cycle built nothing), labelled `found-by:<stage>` | `WING_COMMANDER_<STAGE>_FINDINGS_FILING_ENABLED`, `WING_COMMANDER_FINDINGS_CAP`, `WING_COMMANDER_FINDINGS_LABEL_PREFIX` |
| Concurrency | one spec's stages run one at a time; different specs run in parallel; intake runs one at a time per issue, intakes for different issues run in parallel, and each reserves its feature number with a `spec-number:[P/]NNN` label for the length of the run | fixed |
| Lifecycles in implement at once | three, by convention only ([CLAUDE.md](../CLAUDE.md)); no code enforces it | none |
| Runner and container | `ubuntu-latest`, no container | `WING_COMMANDER_RUNNER`, `WING_COMMANDER_CONTAINER_IMAGE` |
| Project in a subfolder | off; a maintainer routes a lifecycle to a project folder | [adoption.md](adoption.md#multiple-projects-in-one-repository) |

What a human still does in a lifecycle: apply `spec-request`, answer the
clarification questions, merge the spec PR, merge the plan PR when
`plan-review` is `pr`, and merge the final PR unless
[lifecycle auto-merge](#merge-classes) is on.

### Spec PR review

*This repository only: `spec-pr-review.yml`, hourly at :41 UTC, or dispatched with a PR number.*

| Rule | Value |
|---|---|
| Reviews | an open draft spec PR (`spec-draft/*`) that is settled: `stage:spec` and not `stage:clarify`, no open clarification marker, and the head is no newer than the bot's "ready" announcement. A dispatch by a human maintainer skips the announcement check |
| Reviewer | `claude-opus-5-5`, effort `high`, turn budget 30 (`WING_COMMANDER_SPEC_REVIEW_MODEL`, `WING_COMMANDER_SPEC_REVIEW_EFFORT`) |
| Rounds | 5 per spec PR; 2 failed attempts per head, then it stops |
| May push | fixes and clarification markers inside the spec's own directory, at most 200 changed lines per push |
| Finding title | at most 120 characters, the limit in `.github/schemas/board-review-finding.schema.json`, which the reviewer's prompt states (Gate 85 holds the two equal, here and in the lifecycle review gate's and the board loop's reviewer prompts). A finding whose only fault is a longer title is kept, its title clipped to the limit and ending in `…`; the step logs the original length and the review body says how many titles were clipped (`admit_finding()` in `verify-board-review-finding-schema.py`, which all three consumers call; Gate 85 fails a consumer that does not). A finding that breaks the schema any other way fails the round; the lifecycle review gate and the board loop drop it, and the board loop stalls a round whose only findings were dropped. A rejection that names a failing string field gives its length, never its text |
| Never | approves, requests changes or merges. It posts one comment review and the `spec-pr-review` commit status, which is `success` only for "ready for the owner" |
| Counts | only in-scope findings (a spec defect: buildability, a conflict, or a contradictory, untestable or undecided requirement) toward "not ready", fixes and markers. A plan-level finding is listed as report-only and recorded on the lifecycle issue for the plan stage |
| Stopped round | a budget or convergence stop never announces the PR ready; markers it pushed still move the issue to `stage:clarify` |
| Kill switch | `WING_COMMANDER_SPEC_REVIEW_PAUSED` |

[CLAUDE.md](../CLAUDE.md) separately tells sessions to give a spec PR at most
four review rounds before the owner decides. That is a rule for sessions; the
5 above is this workflow's own budget. A fix PR's review loop has the same
two numbers: the session stops and asks when pass 4 is not clean, and the
loop's budget is 5.

### Shared PR reviewer

Report-only (spec 127). A session dispatches `wing-commander-shared-pr-reviewer.yml`
on one of its fix PRs; it posts one round record and writes nothing else.

| Rule | Value |
|---|---|
| Reviews | one fix PR, or one lifecycle final PR (kind `final`, spec 151), per dispatch, from the default branch only; any other ref, a spec or plan PR, dismissals that are not a JSON list of `{id, reason}`, any dismissal on a final PR (only its checking job dismisses), or the kill switch ends in a run-summary line and no record |
| Final PRs | asked about every functional requirement of the approved spec (the merged draft spec PR's spec.md, verified by `wc_approval_point.py`, or spec.md at the merge base), never the PR's own text; a requirement is deferred only when an unchecked `[maintainer]` task names it and the checking job agrees; the record states the gate suite's result and carries a code-made `approval-point` finding no agent can close; a round is also refused while `WING_COMMANDER_LIFECYCLE_REVIEW_GATE_PAUSED` is `true`, which never stops a fix PR's round |
| Jobs | `guard`, `prepare`, `code-run` (no secret, runs the change's named check and the gate suite as data), `find`, `check` (no shared context), `record` (the only poster) |
| Code-run sandbox | the PR's code runs as the throwaway user `wc-code-run` (created through passwordless sudo, no sudo of its own), each command on a fresh copy of the PR tree (a git repository with the repository's URL as origin) with a 600 s limit (1200 s for the gate suite), the named check (an added test file, else a modified one) also once on the merge-base tree with only its own file from the PR (`named_check_without_fix`), at most 4096 processes, a 44-minute step limit inside a 48-minute job limit, and every process of that user is killed before the runner writes the result; a runner without passwordless sudo runs nothing and stages the results as missing |
| Agents | `claude-sonnet-5-5` for both, turn budget 40 each, no effort override, a 22-minute step limit inside a 30-minute job limit, read-only tools with Read confined to the workspace and the trees (`--permission-mode default` pinned), no web (`WING_COMMANDER_SHARED_REVIEW_FIND_MODEL`, `WING_COMMANDER_SHARED_REVIEW_CHECK_MODEL`, `WING_COMMANDER_SHARED_REVIEW_FIND_MAX_TURNS`, `WING_COMMANDER_SHARED_REVIEW_CHECK_MAX_TURNS`) |
| Verdict | `clean`, `findings`, `undetermined` or `incomplete`, computed by code in that order of precedence |
| Rounds | 5 confirmed rounds per fix PR (`WING_COMMANDER_SHARED_REVIEW_ROUND_BUDGET`); a final PR's 5 are fixed (`wc_shared_review.FINAL_BUDGET`, not that variable) and count the old gate's completed rounds; then a hand-off record listing the open findings and no verdict; a round counts only while its run keeps the `shared-review-<head>` artifact, which is kept 90 days (GitHub's maximum), so a PR open longer starts its rounds and memory again |
| Never | pushes, labels, merges or approves; its verdict is read by no existing reviewer or skill |
| Kill switch | `WING_COMMANDER_SHARED_REVIEWER_PAUSED` |

### Lifecycle review gate

*This repository only: `lifecycle-review-gate.yml`, every 10 minutes at :07, :17, :27, :37, :47 and :57 UTC.*

| Rule | Value |
|---|---|
| Reviews | up to 3 open final PRs in review at once (`LIFECYCLE_REVIEW_BATCH_SIZE`, a constant in the workflow, capped at 3 by `lifecycle_readiness.MAX_BATCH_SIZE`; owner decision, 2026-12-04), the oldest that are ready, each reviewed in its own run of the workflow that the scheduled run dispatches: `spec/NNN-slug` → `main`, stage `review`, no buildable task left unchecked, head not yet reviewed, checks green and mergeable. An older PR that is not ready yet is skipped for that run, not waited on, and so is a PR whose own review run is already queued or running; when none is ready and a review run's place is free, the oldest is stood down with its unmet condition posted on its lifecycle issue. A PR whose only unmet condition is that every lint unit is green but the `lint` aggregate has not reported yet (for up to 15 minutes after the last unit finished) is pending, not stood down: nothing is posted and a later run re-evaluates it |
| Reviewer | runs no agent of its own: each round dispatches the [shared PR reviewer](#shared-pr-reviewer) (kind `final`) and waits for it, so the round's find and check agents are that reviewer's, `claude-sonnet-5-5` with a turn budget of 40 each (`WING_COMMANDER_SHARED_REVIEW_FIND_MODEL`, `WING_COMMANDER_SHARED_REVIEW_CHECK_MODEL`, `WING_COMMANDER_SHARED_REVIEW_FIND_MAX_TURNS`, `WING_COMMANDER_SHARED_REVIEW_CHECK_MAX_TURNS`), and the round's cost is in that run; `WING_COMMANDER_LIFECYCLE_REVIEW_GATE_MODEL` is retired and read by nothing |
| In flight | one round per PR at a time (a concurrency group per PR number); rounds on different PRs run at once, so up to 3 reviewer agents share the usage window. A hand run with no input selects and dispatches like the schedule; a hand run with `pr-number` reviews that PR only, if it passes the same filters, and is not held to the 3 (later scheduled runs count it) |
| Findings | read only from the shared reviewer's confirmed round at the reviewed head; open in-scope findings and unmet requirements are folded into `tasks.md`, one task per shared finding id or requirement id, and built by one more implement cycle; one whose task is still unchecked is not folded again; the next round reviews the new head. A round with no source of purpose (the approved spec could not be recovered) is `undetermined`, never clean |
| Rounds | 5, fixed (`wc_shared_review.FINAL_BUDGET`; `WING_COMMANDER_SHARED_REVIEW_ROUND_BUDGET` does not apply), counting the rounds the gate ran before spec 151. A round with no confirmed record does not count; an `incomplete` round (its agent job failed or no code run) does use one of the 5, is never reused at its head, and a new round is dispatched, or the PR is handed to a person once the 5 are spent. A spent budget is never selected again |
| Stops early | from round 3, as `not-converging`, read from the shared round records: when the count (in-scope findings newly upheld or reopened that round) is not falling, half or more are in code an earlier round wrote, a folded finding comes back, the diff churns two rounds running, or the diff grew by more than half. The PR is handed to a human and is selected again only once its diff against main changes |
| Merges | only when `WING_COMMANDER_LIFECYCLE_AUTO_MERGE` is `true` (default off), and only when all nine conditions hold on the exact head: checks green (as defined under [Board loop](#board-loop)), gate suite green, mergeable, reviewed at this head, kill switch clear, round clean, no open findings, no unresolved human changes-requested review, and no change to the decided-alert register (`.github/decided-alert-classes.json`, a rename to or from it counting), read from the PR's changed files at merge time, a list that cannot be read in full refusing. Every merge also needs Principle X, read from the default branch at merge time, to name that register condition. A PR that touches the register is left to the owner |
| Kill switch | `WING_COMMANDER_LIFECYCLE_REVIEW_GATE_PAUSED` stops the review and the merge, and the shared reviewer refuses a final round while it is set. `WING_COMMANDER_SHARED_REVIEWER_PAUSED` stops every shared round: the gate then stands down without dispatching (no status, no marker), so nothing is merged: no round was recorded at that head. A switch set after a round was dispatched makes the shared reviewer refuse it; the gate reads that refusal as paused too (no status, no marker, nothing counted toward the budget), never as a failed round |

The constitution names one more condition, no hold label on the lifecycle
issue. It arrives with spec 119 and is not in the code on `main` yet.

### PR conversation

*Published stage `pr-conversation.yml`; this repository's wrapper listens to reviews, review comments and comments on pull requests.*

A maintainer's comment or review on a final PR is classified and acted on:
review findings become tasks and one more implement cycle builds them. Bots
get no run, and a non-maintainer gets a reply naming who can ask. Model
`claude-sonnet-5-5` with a turn budget of 40 (`WING_COMMANDER_PR_CONVERSATION_MODEL`;
a `model:opus` label escalates). To make it propose and wait for approval
before it acts, set `WING_COMMANDER_PR_CONVERSATION_CONFIRM_CATEGORIES`: the
agent then drafts first, and nothing is pushed, opened, filed or posted for
that request until you approve.

The agent runs without the App token. It can comment and commit locally; the
jobs after it push, open pull requests, file issues and label. Each request
runs in four jobs (spec 145 FR-016/FR-017): `act-pre` (App token, no agent)
posts the relayed-risk marker and picks the route; `act-stop` runs the stop
legs with `actions: write` and no agent; `act` runs the agent; `act-publish`
(App token, no agent) pushes the agent's local commits with hooks and config
disabled, opens the PR, files and labels the new-spec issue and labels the
needs-permission PR. `act` is the one named exception to "no agent job holds
a write credential": its token holds `issues: write` and `pull-requests: write`
so it can reply, never `contents: write` or the App token, and its grant is
`gh issue comment`, `gh pr comment`, read-only `gh` calls, file edits and local
`git add`/`git commit` (no `git push`, `gh api`, `gh pr create`/`edit`,
`gh issue create`/`edit` or `gh label`). `verify-agent-credential-scrub.py`
(Gate 181) holds that set: an agent job in implement, the retry or act holds
the model credential, a read-only `github.token` (act's narrowed one aside)
and the registry password only as `container.credentials`.

New functionality that needs its own spec is filed as a `spec-proposal` and
listed under the Roadmap issue's "Proposed" header, best effort, the same way
the board loop files one. It never applies `spec-request`: the owner promotes
the proposal or closes it.

A comment on a lifecycle *issue* is not handled here: it starts clarify.

## Board loop

*This repository only: `board-loop.yml`, hourly at :13 UTC. One item at a time; it stands down while an implement cycle is running.*

| Step | What it does | Limit |
|---|---|---|
| select | picks an in-flight item first, else the oldest eligible open issue | one item per run |
| triage | checks the issue against current `main`; closes it only on evidence the code read itself (a failed cited run that ended on a rate-limit rejection or an API 429, in one turn at zero cost; or an upstream action bump) | turn budget 15 |
| route | decides fix-shaped or spec-shaped. Deterministic, gate-shaped work with no design trade-off is a fix, even when it edits a workflow. The route agent's own spec stands only when it names its ground: two or more options the owner must choose between, two or more pipeline stages the change spans (`PIPELINE_STAGES` in `board_route_backstop.py`), or clarify questions; one naming none is refused and routed as a fix (reason `spec_ungrounded`), and an accepted ground is shown on the proposal. Spec-shaped work is filed as a `spec-proposal` and never fixed; every `spec-proposal` the loop files (here or on a fix or readiness size breach) also gets a line under the Roadmap issue's "Proposed" header, best effort | turn budget 25 |
| fix | writes the fix on `fix/<issue>-<slug>` and opens a PR labelled `board:owned` | turn budget 60; 6 files and 120 changed lines |
| review | a second agent with no shared context reviews; in-scope findings are fixed in the same PR | 5 rounds; the same `not-converging` rule as the review gate |
| merge | squash-merges at the exact reviewed head | only when the merge switch is on |
| prove | re-drives one run that reaches the change, records the evidence and closes the issue (the fix PR names its issue as `Board item: #N`, never with a closing keyword, so the merge leaves it open); a change to docs, specs or a gate script only closes on the merge evidence (a renamed file counts its old path too); never entered for a Spec Kit bump | one dispatch |

| Rule | Value |
|---|---|
| Eligible issue | authored by a maintainer, labelled by a maintainer, or filed by the pipeline under its own labels (`pipeline-defect`, `auto-update:*`, `found-by:*`) |
| Never selected | `board:stalled`, any `disposition:*` label (a reopened `disposition:duplicate` issue is re-admitted once the `spec-request` it duplicated has closed), any `stage:*` or `spec:*` label, `spec-proposal`, `spec-request`, and the two issues their own workflows manage, `auto-update:tracking` and `auto-release:failed` |
| Spec-shaped, whatever its size | a change to a published stage's inputs or a composite's inputs and outputs |
| Workflow files | a fix that edits `.github/workflows/` is held under `board:stalled` unless `WING_COMMANDER_BOARD_CAN_PUSH_WORKFLOWS` is `true` (default off), which also needs the App's Workflows permission |
| Stalled | `board:stalled` after the round budget is spent, a review that stops converging, a backstop breach, a fix it cannot push, a fixer that made no change (route proposes "fix" for work blocked on something not yet on main, and the fixer commits nothing rather than rebuild it; a file the fixer added and left empty counts as no change, since it cannot delete one), or three not-ready outcomes on one PR. Only a human removing the label re-admits the issue, and that starts a fresh round budget |
| Round budget | a hard cap of 5 on the round of every loop-started review, converged or not: a review that would run at a round past it never starts and the item stalls (`budget-spent`). A directed review is not counted. A moved head after a converged review goes back to review at round + 1 |
| Reviewed head | readiness needs the last converged review to have covered the exact head it judges; a push after it is not ready (`head-moved`) and routes back to review. The merge audit's review condition counts only a review of the merged PR's last head |
| Gate suite aggregate | a skipped `lint` aggregate is passed over, never read as green: green needs at least one non-skipped `lint` entry, all successful, in readiness, the merge gate and the audit |
| Not-ready hold | a durable hold is carried unchanged by a directed review and lifted only by a moved head or a person removing `board:stalled`; the marker records `nr_cleared_head_sha` and `nr_cleared_by` |
| Checks green | every check's newest result on the PR's head is a success, neutral or skipped; an earlier attempt of the same workflow run (one that was re-run) does not count, but a separate run of the same workflow on that head (another event, a reopened PR) is its own check and must be green too, except that a cancelled job of the gate suite's workflow (lint-workflows) is decided by a later run of the same job that did not skip (a PR closed and reopened mid-run); another workflow's later run answers a different event, so it never sets a cancelled one aside. A cancelled check is not green, but it is not a failure either: the not-ready outcome clears when the check is re-run, instead of holding the item until a new commit. The lifecycle review gate and the merge audit use the same rule |
| Model | `claude-sonnet-5-5` (`WING_COMMANDER_BOARD_LOOP_MODEL`); a `model:opus` label on the issue opts in to Opus |
| Fix PR merge needs | switch on, kill switch clear, a complete snapshot of the head, an eligible fix PR (the App's own, `fix/<number>-…` → `main`, not touching the constitution), no change to the decided-alert register (`.github/decided-alert-classes.json`, a rename to or from it counting), checks green, gate suite green, review converged, backstop holds |
| Spec Kit bump PR | never merged by the loop, whatever the merge switch says: only the owner merges one (owner decision, 2026-12-03). The loop never looks for one, and the "Board status" issue lists an open one under "Waiting on you" |
| Merge switch | `WING_COMMANDER_BOARD_AUTO_MERGE`, default off. Off, the loop still fixes, reviews and reports, and a human merges |
| Maintenance backlog lines | off. With `WING_COMMANDER_BOARD_BACKLOG_LINES` set to `true`, the loop takes one unchecked line from the "Maintenance backlog" issue when no issue is eligible. A held line is released with `python .github/scripts/board_backlog_edit.py --issue N --op release --line-id ID [--bot-login LOGIN]` or by deleting its hold annotation (`--bot-login`, default `$BOT_LOGIN`, names the loop's bot account, and a login that posted no marker on an issue that carries markers refuses the release; without it the one Bot account that posted board item markers on the issue is used, an issue with no marker on it has nothing to protect, and a marker no single Bot account can be credited with refuses the release); the next run closes the held attempt's open PR (its branch is kept) before it claims anything, and the line is then claimed fresh under a new id and branch. The same release also frees an in-progress line that no loop marker names (a session's claim, which the loop never resumes, holds, ticks or edits and lists in its run summary and on Board status as claimed outside the loop; Board status tells the loop's markers by `WING_COMMANDER_BOT_LOGIN`, default `wing-commander-bot[bot]`) and one held at the loop's held step. A line whose recorded PR closed unmerged is released and triaged again from main; a held, awaiting-merge, handed-over or active line whose recorded PR merged with no run active is ticked "by #PR" with one directed recovery proof run unless its newest marker shows the proof already ran (specs/139); the tick waits while any board-loop run for the PR's branch, or any directed prove run, is queued or running, or the run list cannot be read in full. The Maintenance backlog issue is never closed: every close path refuses it when no backlog line id is set. A line that is fix-shaped except for one decision is asked about once on that issue (its `[wc:bl-... asked N]` token); the first maintainer reply naming an option, or a `Custom:` line, binds it and the line is then fixed per that answer. A run whose line step fails, or reads a decision it cannot use, starts no item at all (a claimed line may be in flight), with the metrics label `backlog line step failed`, and its select job ends red, as a failed issue read does. The line step runs with the switch off too, so a line step that keeps failing holds the whole board, issues included, with a red run each hour until it succeeds; a claim whose write to the issue failed ends the run red too. A line the loop holds with no new step for 12 hours (one whose ready PR waits for a merge is not held), and an issue body past 80% of the 256 KB GitHub keeps, are listed on Board status under "Waiting on you". A directed dispatch (`directed-issue`) is not held: it starts no selected item but its directed jobs run |
| Kill switch | `WING_COMMANDER_BOARD_LOOP_PAUSED` |
| Red default branch | `red-main-handoff.yml` runs when the gate suite (`lint · workflows`) finishes on `main`. A failed first attempt gets one re-run of its failed jobs (a person's later re-run is never repeated); a second failure files, or updates, the one open `red-main` issue (named gates, run links, suspect merges) and dispatches `board-loop.yml`. The loop ranks that item right after the in-flight one and ahead of the oldest-first scan, closes it when the latest `main` suite run is green for every gate it names (`red_main_green`), and holds a fix PR that edits, removes or softens the failing gate (`board:stalled`, review still done). A held item is updated but not dispatched. No agent step, no new switch: `WING_COMMANDER_BOARD_LOOP_PAUSED` still stops the loop |

## Watchdog

*Published stage `watchdog.yml`; this repository's wrapper runs it after every run of stages 1–7 and rebase, and on dispatch to re-inspect a run.*

| Rule | Value |
|---|---|
| Does | collects signals from the finished run, diagnoses them, and files, comments on or reopens one `pipeline-defect` issue per finding, titled `watchdog: <class>` and labelled `🐕 · <class>`. It reports every finding on the lifecycle issue |
| Never | proposes a diff, opens a PR or fixes anything. The board loop picks its issues up |
| Diagnose model | `claude-opus-5-5`, turn budget 30 (`WING_COMMANDER_DIAGNOSE_MODEL`) |
| Reported but not filed | `denied-tool`, `narrative-drift`, `trusted-file-tampered`, and a spec branch's red gate suite (`gate-suite-failure`, `gate-self-test-failure`): the lifecycle issue carries it, and a suite red on `main` is the red-main handoff's |
| Usage window exhausted | one `usage-limit` issue instead of a finding per stalled run |
| Turn-budget trend | flags a stage whose runs keep reaching their turn budget. It looks at the stage's last 10 runs and raises a trend finding: `watch` at 3 runs in a row at or over budget, `elevated` when any run in that window used 0.6 or more of the hard stop, `critical` when both hold (`WING_COMMANDER_TURN_BUDGET_*`) |
| Watching itself | `wing-commander-8b-watchdog-self.yml` checks each watchdog run with no agent. A failed check files one `pipeline-defect` issue per distinct failure, comments on it when the failure repeats (also while it is `board:stalled`, and reopening it if it had closed), and closes it when a later run checks out healthy. A chain of the watchdog inspecting itself stops writing after 3 (`WING_COMMANDER_WATCHDOG_SELF_DISPATCH_CAP`) |
| Haiku shadow trial | off. Setting `WING_COMMANDER_DIAGNOSE_SHADOW_SINCE` runs `claude-haiku-5-5` beside diagnose (turn budget 8) for 102 days from that date or 300 compared runs. It is recorded and acts on nothing. Its summary gives a verdict from 50 compared runs |
| Kill switch | `WING_COMMANDER_WATCHDOG_PAUSED` |

## Releases and upgrades

*This repository only, except the Spec Kit updater stage.*

| Workflow | Runs | Does | Limits and switches |
|---|---|---|---|
| `auto-release.yml` | daily, 09:09 UTC | if `main` has moved past the last `vX.Y.Z` tag, or an earlier failure is open that this day's run could clear (one in that day's mode, or one from before the stages ran, which either mode clears), scaffolds the test repository with the stages at that commit and drives one trivial feature through the whole lifecycle with no human; a pass with unreleased work tags a release | 150-minute cap. Alternates by day between the default runner and the container image. Patch by default; minor when a merged PR carries `release:minor`; never major. Kill switches `WING_COMMANDER_AUTO_RELEASE_PAUSED` (set through `auto-release-switch.yml`) and `WING_COMMANDER_AUTO_RELEASE_E2E_CONTAINER_PAUSED`. A failure opens an `auto-release:failed` issue |
| `release.yml` | dispatched by auto-release, or by hand | lints the published stages, creates the exact tag and the GitHub Release, and moves the floating major tag forward | a breaking release must start a new major |
| Spec Kit updater | daily, 07:13 UTC | re-checks the pinned version, detects a newer upstream release, waits for it to settle, verifies it (minor and major candidates also run in a scratch repository) and opens a bump PR, or a revert PR when the pinned version stops passing. The candidate's CLI, and the agent that runs its scripts, run only in jobs that hold no App token, scratch token, `id-token` or `environment:` binding and hand their output on as data (Gate 152). Each candidate job uploads a result envelope (run, attempt, outcome, payload hash and size) that the credentialed job validates as data with `validate_candidate_result.py` before acting on a pass; the version-bump diff must also stay inside the path allowlist (`check_version_bump_paths.py`: `.specify/` except `.specify/memory/`, `.claude/skills/speckit-*`, and the `SPECKIT_SUPPORTED_VERSION` line of the preflight action), and every added or changed `.specify/scripts/` file must be byte-for-byte the release's own, with the release file's executable bit, read from upstream's source at the release tag that `prepare` fetches itself (only when the bump touches `.specify/scripts/`, retrying a failed clone once). The envelope's payload must be the one file the consumer reads. Any refusal takes the same failure arm as a failed verify; a pass whose result never reached the credentialed job (a failed write, upload or download) takes it too, but is reported as a stage/infrastructure problem, not a refusal. Gate 195 fails a candidate job that gains a credential route (any `secrets` or `github.token` use outside its named allowlist), an unclassified candidate job, a credentialed job that runs candidate code (`candidate-job-classes.json`) or reads a candidate output in `run:` or `with:`, or anywhere else unless it is one of that job's registered `claim-outputs`, or a copy of the result envelope's writer outside its one home, `validate_candidate_result.py --write`, which each candidate job runs with `python3 -I` after its last candidate step | settle window 1 daily check. Models `claude-sonnet-5-5`. Kill switch `WING_COMMANDER_AUTO_UPDATE_SPEC_KIT_PAUSED`. A reply resumes an open question only from an `OWNER`, `MEMBER` or `COLLABORATOR` on the App's own `auto-update:tracking` issue, and never for a candidate not newer than the pin. A failed upgrade labels the tracking issue `auto-update:failed` and records the version as `failed=` in its marker; that version is held (no agent step, no comment) while it is the latest release and the label is on. Removing the label retries it. A newer release is not held and goes ahead with the label left on; automation never removes the label. A label with no recorded version holds nothing. Its verify job, which runs the candidate's own scripts, holds `contents: read`, no App token and no `environment:` binding (Gate 152 fails it if one returns; Gate 7 registers it as unbound, with the three candidate jobs above), so setting `environment` on the stage leaves those four jobs without an approval prompt. Only the owner merges the PR (owner decision, 2026-12-03); the board loop never does |
| `wing-commander-e2e-reference-image.yml` | when the image's files change on `main` | rebuilds the reference container image, checks the agent starts in it, then moves the `WING_COMMANDER_CONTAINER_IMAGE` pin and copies the pinned digest to the private dogfood image | needs `WING_COMMANDER_REFERENCE_IMAGE_SYNC_TOKEN`; the copy needs the dogfood package to grant this repository write access, and is skipped while `WING_COMMANDER_PRIVATE_IMAGE_DOGFOOD_IMAGE` is unset |
| Private-image dogfood | daily, 08:37 UTC | proves a stage can pull a private image with the registry secrets | skipped while `WING_COMMANDER_PRIVATE_IMAGE_DOGFOOD_IMAGE` is unset |

## Housekeeping and observability

| Workflow | Layer | Runs | Does |
|---|---|---|---|
| rebase | published stage, wrapper | every push to `main` by a non-bot actor; nightly, 04:17 UTC | brings each open spec branch up to date with `main` (`rebase`, or `merge` with `WING_COMMANDER_SPEC_BRANCH_SYNC`); an agent resolves conflicts (`claude-sonnet-5-5`, turn budget 50); one it cannot resolve is left untouched and reported on the lifecycle issue |
| cleanup | published stage, wrapper | a lifecycle PR closes; daily, 06:53 UTC | see the lifecycle table |
| metrics-persist | published stage, wrapper | after each stage run; a daily sweep at 06:37 UTC | appends one record per agent run (turns, tokens and cost, where the run reports them) to `records.jsonl` on the `metrics` branch (`WING_COMMANDER_METRICS_BRANCH`, `_PATH`, `_PAUSED`) |
| `board-status.yml` | this repository | daily, 07:17 UTC | rewrites the "Board status" issue: what waits on the owner (a backlog line the board loop has not moved for 12 hours or whose ready PR waits for a merge, a nearly full Maintenance backlog issue, and a feature-health, proof-list or merge-evidence report with no good build for 2 days, included), what is in the pipeline, the backlog's size, `main`'s CI, the last release, the switches `WING_COMMANDER_AUTO_RELEASE_PAUSED`, `WING_COMMANDER_BOARD_LOOP_PAUSED`, `WING_COMMANDER_BOARD_AUTO_MERGE`, `WING_COMMANDER_BOARD_CAN_PUSH_WORKFLOWS`, `WING_COMMANDER_LIFECYCLE_AUTO_MERGE` and `WING_COMMANDER_BOARD_BACKLOG_LINES` (each read by the one switch rule under "Kill switches"), the proof list's section and the feature-health section. No agent. `WING_COMMANDER_BOARD_STATUS_PAUSED` stops it, and stops the section's rewrite with it. `WING_COMMANDER_BOT_LOGIN` (default `wing-commander-bot[bot]`) names the board loop's account, whose markers tell its backlog lines from ones claimed outside the loop |
| `wing-commander-proof-list.yml` | this repository | daily, 06:19 UTC; dispatch from the default branch only | builds the proof list: for each merge to the default branch in the last 30 days, whether a workflow run could show it working and whether anything is on record. Read-only, no agent, no App token; it uploads one artifact that `board-status.yml` shows as a collapsed section of "Board status". A dispatch from another branch is refused. A build that passes 23 minutes, or a single `git` or `gh` call that waits 2, fails with a one-line error before the job's 25-minute timeout. `WING_COMMANDER_PROOF_LIST_PAUSED` stops it |
| `wing-commander-merge-evidence.yml` | this repository | hourly at :07 (verdicts) and daily, 05:41 UTC (audit); dispatch from the default branch only | the merge evidence audit ([spec](../specs/125-merge-evidence-audit/spec.md)): an hourly verdict for every open pull request into `main`, kept in the `merge-evidence-ledger` artifact, and a daily audit of every merge of the last 30 days with the verdict as of the merge and every commit that reached `main` without a pull request, which `board-status.yml` shows as a collapsed section. It only watches: read-only permissions, no agent, no App token, no merge, label, comment, check or status, and no merge job reads it. A dispatch from another branch is refused. `WING_COMMANDER_MERGE_EVIDENCE_PAUSED` stops it; `WING_COMMANDER_BOT_LOGIN` names the pipeline App's login (`<slug>[bot]`) so its records can be told from a maintainer's; unset, it defaults to `wing-commander-bot[bot]`, and an empty login makes every verdict incomplete |
| `wing-commander-feature-health.yml` | this repository | daily, 06:29 UTC; dispatch from the default branch only | gives each feature one health state (healthy, idle, quiet, not running, failing, paused, not configured or unreadable) from its run history, its kill switch and its own output signal, so a feature that runs green but produces nothing shows as quiet. A workflow's history is its newest 100 finished runs, plus the newest 100 of each conclusion when there are more. Registry: `.github/scripts/feature-health-registry.json`, checked against this file by `verify-feature-health.py`. Read-only, no agent, no App token; it uploads one artifact that `board-status.yml` shows as a section of "Board status". It files nothing. A dispatch from another branch is refused. `WING_COMMANDER_FEATURE_HEALTH_PAUSED` stops it |
| `wing-commander-feature-diagnosis.yml` | this repository | daily, 07:53 UTC (the diagnosis) and 17:47 UTC (the Board status staleness check); dispatch from the default branch only, with the maintainer-only input `fresh_episode_record` | the diagnosis of feature health's call-outs (specs/152-feature-health-diagnosis). When a feature has been *failing*, *quiet*, *not running* or *unreadable* in two consecutive daily feature-health builds, or one of feature health, the proof list or the merge evidence audit has gone more than 2 days without a good build, it gathers the evidence with code (the last good, first bad and newest failing run, each job's result, the error annotations, the default-branch commits between them, the feature's own records and the open pull requests naming its workflow; an item it cannot read is named, never skipped) and posts one record per episode as a comment on the "Board status" issue, with one Maintenance backlog line that states the defect (state, dates, the newest run's error; never the proposed cause) and links the record (none for the board loop). One Sonnet agent step (`claude-sonnet-5-5`, turn budget 8, at most 5 features, longest called out first, at most once per UTC day, no write token and no web tools) proposes a likely cause; its JSON is validated and made inert, and the proposal is never acted on. The episode record is `episodes.json` on the metrics branch; the diagnosis block of Board status shows each open episode, a skip, a pause and a cause not worked out. A separate `staleness` job comments once on the Roadmap issue when Board status has not been rewritten for more than 2 days, and once on recovery. `WING_COMMANDER_FEATURE_DIAGNOSIS_PAUSED` stops the diagnosis's own writes; only `WING_COMMANDER_BOARD_STATUS_PAUSED` stops the staleness job. If GitHub Actions as a whole stops, nothing in this repository notices. It starts no run and changes no repository variable or setting |
| `dismiss-decided-alerts.yml` | this repository | daily, 05:23 UTC; dispatch (no other trigger) | dismisses open code-scanning alerts of the rule classes the owner decided, listed in `.github/decided-alert-classes.json` (ships as `[]`; every entry is owner-merged). Two jobs, both checking out `main` (owner decision, 2026-12-03). `preconditions` holds `contents: read` and no credential (no token, secret, id-token or `environment:`; Gate 152 holds it): it runs every valid entry's precondition (argv, no shell, 600 s each, all of them within 15 minutes, so its summary is written before the job's 20-minute timeout) and uploads a verdicts file, one `pass`/`fail`/`unevaluable` record per entry tied to the register's sha256 and to the commit it checked out. `dismiss` alone holds `security-events: write`, beside `contents: read` and nothing else; it runs no register command, downloads the verdicts file and reads it as data, and dismisses an open alert, with its entry's reason and note, only when the entry is valid in its own read of the register, the register hash and the commit match its own and the verdict is `pass`. Its GitHub calls share 10 minutes, under its 15-minute timeout. A failed or unevaluable precondition (whether or not its rule has an open alert), a missing verdict, a missing, malformed or mismatching verdicts file (including one from another commit of `main`: `main` moved between the jobs, or moved before a "Re-run failed jobs" handed `dismiss` an earlier attempt's verdicts; dispatch again), a malformed entry, a refused dismissal or a failed listing leaves the alerts open and turns the run red; a `preconditions` job that fails skips `dismiss`, so nothing is dismissed without verdicts. Alerts of unregistered rules, alerts not open and alerts that look reopened by a maintainer are never written. The repository uses the default code-scanning setup, which has no workflow file to follow, so a session or the owner dispatches it when a pull request's `Code scanning results` check is red; the daily run catches the rest. After dismissing, the summary reports the state of each affected pull request's `Code scanning results` check (the `CodeQL` check run); it re-runs nothing (a dismissal has been seen to turn that check green by itself). A dispatch from a branch other than the default branch is refused in each job with a one-line error before its script step and dismisses nothing (the shared `wing-commander-watch-guard` refusal, as the watchers use). No agent, no App token. The logic is in `.github/scripts/decided_alert_preconditions.py` and `.github/scripts/dismiss_decided_alerts.py`, held by `verify-dismiss-decided-alerts.py`, which also fails on any other trigger, job or permission. `WING_COMMANDER_DECIDED_ALERTS_PAUSED` makes both scripts do nothing (each job still runs and its summary says paused), so nothing is dismissed |
| fold-cycle-guard | published stage, wrapper | after an implement run | re-dispatches, once, an implement run that was cancelled while still queued |
| `lint-workflows.yml` | this repository | every pull request that touches workflows, actions, scripts, docs, a root Markdown file or another document a gate reads (its `pull_request: paths:` list names each one); pushes to `main` that touch the same paths (its `push: paths:` list, which `verify-gate-wiring.py` holds equal to the pull-request list); daily; dispatch (the suite on `main` only) | the gate suite, split into eight `lint-shard-N` jobs plus `harness-tests`, each gate its own step, and a `lint` aggregate job (the check name every verdict reader matches, in a workflow named exactly `lint · workflows`) that runs `always()`, times out after 5 minutes, and fails unless every unit is `success`; the target is a verdict within 10 minutes. On push, schedule and a dispatch on `main` the units and aggregate run too, report-only: a red run on `main` says which merge broke the branch and nothing blocks, refuses or files anything on it. A dispatch on any other ref skips them, since its checks would land on that ref's head, which a pull request's readiness reads as its own. `names-and-tags` (Gates 1, 26 and 124) runs on every event but a pull request. Readers of a pull request's `lint` check read its head's rollup, which a run on `main` joins only when that branch holds nothing but `main`'s commits (a merge makes a new commit, and a sync, by rebase or `--no-ff` merge, leaves the branch's own commits on top), where both check the same tree. `verify-lint-aggregate.py` and `verify-lint-shard-layout.py` hold that layout. `python .github/scripts/run-local-gates.py` runs the same set locally. A newer push to a pull request cancels the run still going for its older head; push, schedule and dispatch runs are never cancelled |
| workflow-security gates in `lint-workflows.yml` | this repository | with the gate suite | four gates ([spec](../specs/132-workflow-trigger-security/spec.md)). `verify-zizmor.py` (Gate 179) runs the analyser pinned in `.github/scripts/zizmor-pin.txt` (version and release checksum) offline over every workflow and composite action (an analyser that is not installed fails only where `WING_COMMANDER_REQUIRE_ZIZMOR=true`, which lint's Gate 179 step sets; a local run without it skips the scan with a note), with `.github/zizmor.yml` (the `self-repository` audit is off with a recorded reason; its `unpinned-uses` policy is the one home of the trusted-publisher list: `actions/*`, `github/*` and `anthropics/*` by ref, everything else by SHA); a finding passes only with a record in `.github/scripts/zizmor-findings-waivers.json` (control and tracker named), one record per (file, audit, location), and per trigger for a workflow-level `dangerous-triggers` finding (its `trigger` field, which must name a trigger the workflow has), and a record matching no finding fails as stale. `.github/actions/_shared/install-zizmor.sh` is the one home of the install (checksum verified before extraction, version checked, `$GITHUB_PATH` last; Gate 194, `verify-install-zizmor.py`). lint's Gate 179 step runs it with the pull request's pin (Gate 178 allows lint no `uses: ./`); `wing-commander-install-zizmor` runs it with the pin beside the composite, for the credential-free gate-suite jobs: board-loop's `gate-suite-fix` and `gate-suite-review-fixup` and implement's `gate-suite-implement-cycle`, `gate-suite-implement-retry` and `gate-suite-implement-post`, so those suites scan too. There the install is `continue-on-error` without the opt-in, so a failed install skips the scan with the note, and a head that pins another zizmor version than the one installed runs its suite without it on PATH and skips too. `verify-untrusted-checkout-local-uses.py` (Gate 178, the one home of that rule; Gates 104 and 125 keep only their own trusted-copy step checks) judges step-level `uses:` references only, not any other action or workflow reference, and fails a job whose `./` action or workflow reference resolves inside a checkout or extracted artifact of untrusted code, or where an untrusted tree lies at or below the referenced directory. An untrusted placement (artifact download, extraction, `cp`/`mv`/`rsync`, cache restore, a `clean: false` checkout, a `run:` git checkout of another ref, every placement a `run:` step makes, in order, following `cd`/`pushd`/`popd`/`git -C`/`working-directory`) taints every trusted copy at or below its path; a copy is trusted again only by a cleaning re-checkout (after a recognised removal when the placement was not git checkout-style) or the sidecar integrity guard, with the conditions and the later-`./`-step `if:` rule in [the contract](../specs/132-workflow-trigger-security/contracts/untrusted-checkout-gate.md). A copy write-protected by an earlier `chmod -R a-w` (no `container:`, no later `sudo`/`chmod`/`chown`/`setfacl`) is not tainted by a placement at an enclosing path; a later `./` step also counts as gated when it requires a success-only step that ran after the last restoring step; and a non-recursive `cp`/`mv` of one literal-named temp-root file places nothing (contract rules 7 to 9). Targets resolve through the workspace spellings and `env:` literals; an unresolved one is applied at `.`. Local composites a job calls are walked at the call, and each register entry must name an existing workflow with a `workflow_call` trigger; `.github/scripts/repo-only-reusable-workflows.json` lists the reusable workflows only this repository calls; a `workflow_call` workflow missing from it is treated as a published stage, not as repo-only. `verify-adopter-event-policy.py` (Gate 177) checks that every event a `wing-commander-*.yml` wrapper listens to appears in the `wc-event-policy` sample in [adoption.md](adoption.md). No change here creates or edits an Actions event policy |
| agent grant write boundary (`verify-agent-grant-write-boundary.py`, Gate 200) | this repository | with the gate suite | [spec](../specs/146-agent-grant-write-boundary/spec.md). Resolves each agent step's effective grant (the `wing-commander-tool-args` defaults minus its own `always-deny-tools`, which it proves the action renders whatever override is set; `Bash(*)` counts as bare `Bash`) and fails a raw `git log`/`git diff`/`git show` (each takes `--output=<path>`; the one trusted form is the `git_read.py` wrapper from a read-only pipeline copy), an act-route issue, PR or label write, any agent grant that can put `spec-request` on an issue, a `wing-commander-act-file-issue` step that passes `label: spec-request` (the new-spec issue is a `spec-proposal`), a root lifecycle whose compose step drops a protected path, and a file grant that reaches past the checkout: an agent that edits files holds `Edit(./**)`, which `wing-commander-tool-args` emits as the workspace's absolute path, and each temp file its prompt tells it to write, by name. `wing-commander-tool-args` takes `always-deny-tools` (denies for every layout, appended after any override) and always renders the `.claude/`, `.git/` and `.wing-commander-pipeline/` Edit/Write denies, once each, whatever `no-write-paths` holds. Write-capable stages read git through the `git_read.py` wrapper in the read-only pipeline checkout (`.wing-commander-pipeline/`, or the board loop's `wc-pristine` snapshot). pr-conversation's act agent holds no `gh pr create`, issue-create, label or `gh pr edit` tool: in the `act-publish` job the `wing-commander-act-file-issue` composite creates and labels the new-spec issue, opens a spin-off PR from the leg's branch and labels the needs-permission PR (only a PR from the branch the stage named for the leg, so a reworded title still matches and no other bot PR is labelled), and intake's root lifecycles get their `spec:` and `stage:spec` labels from a deterministic step. Accepted residual gap: a broad adopter grant (bare `Bash`, `Bash(git:*)`, `Bash(gh:*)`) added through `extra-allowed-tools` is not stopped by prefix denies |
| token-permission gate in `lint-workflows.yml` (Gate 12) | this repository | with the gate suite | `verify-gate-12-token-permissions.py` checks every `gh`/API call in a workflow or composite against the token it runs under: `github.token` against the job's `permissions:`, an App token against the grant in [setup.md](setup.md) (Contents, Issues and Pull requests write), or, when that token's `actions/create-github-app-token` mint names `permission-*` inputs, against those inputs alone. Under such a narrowed token a `POST .../issues/N/comments` needs issues and pull-requests write, since N may be either; a call site that only posts on one kind is recorded in `.github/scripts/gate-12-comment-target-waivers.json` (target `issue` or `pull-request`, an open tracker cited) and needs that kind's scope alone, and an entry matching no such call fails as stale. `verify-gate-12.py` is its self-test, including mutations that switch each of these rules off |
| workflow size gate in `lint-workflows.yml` (Gate 206) | this repository | with the gate suite | `verify-workflow-size.py` fails any file in `.github/workflows/` and any `action.yml` under `.github/actions/` over 490,000 bytes, naming the file, its size and GitHub's limit: GitHub refuses to start a workflow file over 512,000 bytes, with no run on a schedule, an empty failed run on a push and a `startup_failure` on a dispatch, while actionlint and every other gate pass. To stay under it, a step's whole `run:` body can move byte for byte into `.github/scripts/board-loop-steps/<job>-<step>.sh`, called as `run: bash -e <script>` (the shell GitHub gives an unspecified-shell step); the gates that read such a body read the workflow through `wc_workflow_step_scripts.py`, which puts it back in place, or scan the step script itself as shell (Gates 48 and 126). The same gate fails a call to a missing step script, a step script nothing calls, one called from two steps and one holding a `${{ }}` expression, which GitHub never expands there. board-loop.yml's select job is the only user |
| `.github/dependabot.yml` (Dependabot, `github-actions` only) | this repository | weekly, Monday 04:23 UTC; a release is proposed once it is 7 days old; one grouped pull request, at most 2 open | keeps the SHA-pinned third-party actions current ([spec 132](../specs/132-workflow-trigger-security/spec.md) FR-009b): each pin's SHA and its `# vX.Y.Z` comment change together, across `.github/workflows/` and every composite under `.github/actions/` (`_shared/` included). It also proposes tag bumps for the trusted publishers. **Human step before merge:** Dependabot cannot write Gate 170's registers, so the bump pull request fails Gate 170 until you run `python3 .github/scripts/wc_action_pins.py --write` on its branch and push the result (it adds the new refs' rows to `action-runtime-pins.json`, drops the replaced ones, and moves or drops their `action-runtime-waivers.json` waivers), or edit the rows by hand. A human merges every bump pull request; nothing merges them automatically. `wc_action_pins.py --bump [--write]` does a bump by hand |
| agent-startup-check | published stage | called by the image workflows | checks that the agent action can start inside a container image |

Dispatch-only helpers in this repository: `wing-commander-trial-summary.yml`
(summarises the shadow trial), `wing-commander-watchdog-test.yml` (injects a
failure for the watchdog to find), `migrate-stranded-review-lifecycles.yml`,
`auto-update-spec-kit-scratch-preflight.yml` (readiness check for a test
repository) and `auto-release-switch.yml`.

A pull-request check with no schedule: `pr-closing-keyword-guard.yml` runs on
every pull request (opened, edited, reopened and each push; no `paths:`
filter) and fails it when its title, body or a commit message uses a closing
keyword (close, fix or resolve, any form) on an open `disposition:tracking`
issue, read live from the label. Gate 182 runs its self-test. Read-only, no
agent, no App token, a 5-minute timeout; a newer event on the same pull
request cancels the run still going. It is not a required check.

## Merge classes

Who may merge what. The bot is the pipeline's GitHub App.

| Pull request | Default | The bot merges it when | Reverted by |
|---|---|---|---|
| Spec PR | a human | never | — |
| Plan PR (only with `plan-review: pr`) | a human | never | — |
| Final PR of a lifecycle | a human | `WING_COMMANDER_LIFECYCLE_AUTO_MERGE` is `true` and the [review gate's](#lifecycle-review-gate) conditions hold | one revert of the squash commit |
| Board loop fix PR | a human | `WING_COMMANDER_BOARD_AUTO_MERGE` is `true` and the [board loop's](#board-loop) conditions hold | one revert of the squash commit |
| Spec Kit bump PR | the owner (owner decision, 2026-12-03) | never | one revert of the squash commit |
| Constitution amendment | a human | never | — |
| A session's own fix PR (one of the owner's sessions) | that session, once a separate session has validated the bug and the fix; a fix that has to merge before it can be verified may merge first, and the session that made it fixes what the validating session finds (the owner's standing instruction of 2026-11-13, quoted in [CLAUDE.md](../CLAUDE.md), which also says which PRs still wait for the owner; the `review-until-clean` skill is the procedure); otherwise a human | never | one revert of the squash commit |
| Any other PR (a contributor's, or a session's that the row above does not cover) | a human | never | — |

A merge GitHub refuses, for example a workflow-file change without the
Workflows permission, goes to a maintainer. Nothing is pushed to `main`
another way.

"A human" includes a Claude Code session acting on the owner's instruction
under the owner's GitHub account; see the [README](../README.md#how-this-repository-is-operated).

Every merge above is decided by one thing: the merge-evidence verdict,
computed fresh for the exact head at the moment of the merge
(`wc_merge_evidence.fresh_verdict()`; a session runs
`python3 -I .github/scripts/wc_merge_evidence.py verdict --pr N --head SHA`,
which exits 0 only on a pass). The board loop's and the lifecycle gate's
mergers keep only their own switches (`WING_COMMANDER_BOARD_AUTO_MERGE`, the
board loop's and the review gate's kill switches, and
`WING_COMMANDER_LIFECYCLE_AUTO_MERGE`) and the handling of a refusal from
GitHub; a verdict that cannot be read, is incomplete, or names a head that has
moved is no verdict and no merge. The ledger below is never read to decide.
The same verdict is posted as the `wing-commander/merge-evidence` commit status
on a pull request's head by a separate App (see
[Merge-evidence status](#merge-evidence-status)).

What the [merge evidence audit](#housekeeping-and-observability) records
about these merges, and changes none of them: for each pull request into
`main`, a verdict on the exact head, and for each merge of the last 30 days
the verdict as of the merge, marked recorded or reconstructed. A bump PR
needs its confirmed verification record, a board loop fix PR the App's
converged review verdict at the head, a final PR the review gate's clean
round at the head, a maintainer PR the shared reviewer's newest round at
the head, clean and confirmed by its run (or `undetermined` only for want
of a check that fails without the fix, when code proves the change is
workflow or action `description` text alone, in at most 20 files; owner
decision on #1635, 2026-12-13); a spec PR has no round record
counted, so it reads unmet. A pass report or decision record (a
session's or the owner's) posted under a maintainer's account is listed, never
counted; the audit links a decision record on the merge entry. Every kind also needs
green checks with the gate suite among them, so a pull request with no checks
reads unmet.

Each audit entry also says whether the merge was enforced: whether a passing
`wing-commander/merge-evidence` status from the posting App stood on the head
at the merge (`status`), what state the repository's ruleset was in then
(`ruleset`: `no ruleset`, `active`, `active (bypass list not empty)`,
`active (integration_id not set)`, `inactive (break-glass)` or `not read`), and
`enforced`, true only for a present status under an `active` ruleset. The
section lists ruleset switch-offs, widened bypass lists, and edits after which
a ruleset no longer requires the status on `main`. Reading rulesets needs the audit App
(Administration: read); without it every entry says `not read`, never `active`.

Also always the owner's: promoting a `spec-proposal` to `spec-request`,
answering a clarification question no earlier decision settles, model tier
and spend, credentials, App permissions and repository variables.

### Merge-evidence status

`wing-commander-merge-evidence-status.yml` posts the commit status
`wing-commander/merge-evidence` (state `success`, or `failure` only as an
overwrite of its own earlier `success` on the same head when the verdict no
longer passes or cannot be read; never `pending` or `error`) on each open pull
request into the default branch whose fresh verdict passes. It runs every ten minutes and after the PR-time lint workflow completes. It has
no `pull_request_target` trigger: GitHub refuses that event on a public
repository by default. A new head, a reopen or a draft marked ready is picked
up by the next scheduled run (best effort, usually within about ten minutes),
or sooner by the lint workflow on a pull request that touches its paths.
Two jobs split the work: `verdicts` reads with `github.token` and writes a plan;
`post` alone holds the posting App's credential, through the
`merge-evidence-status` environment, and writes nothing but that status. It
checks out the default branch only. It fails rather than passing having done
less: a missing App client id or key fails before the token step, naming the
setting, and a refused credential fails at the token step; either way nothing
is read or posted. An unreadable head or status, a malformed plan entry or a
refused post fails the run once every other pull request has been handled. A head that moved since the plan is not a failure. Each run's job
summary has a table per pull request (verdict, prior status, action), and the
`merge-evidence-status-report` artifact (kept 7 days) holds the same as
`post-report.json` and `post-report.md` with the plan it read, also for a run
that stopped at the setup check or the token step. Nothing requires the status until the owner
applies `.github/rulesets/main-merge-evidence.json`
([docs/setup.md](setup.md#6-optional-enforce-the-merge-evidence-verdict-spec-147));
nothing in this repository applies it.

## Kill switches

Each is a repository variable; unset means running. A pause takes effect no
later than the next run.

Every switch, pause or permission, is read by one rule (owner decision,
2026-11-27): it is on when its value is `true` compared case-insensitively,
with nothing trimmed. That is GitHub's own `vars.X == 'true'` comparison, so
`True` and `TRUE` are on, while `true ` (with a space), `yes` and `1` are off.
`verify-board-status.py` runs the readers of the switches the "Board status"
issue reports against this rule, and fails on any other switch reader it does
not know. Every reader follows it: a workflow that hands a switch to a shell
or script step hands over GitHub's `vars.X == 'true'`, never the raw value,
unless the step reads it through `wc_board_status._switch_on`.

| Switch | Stops |
|---|---|
| `WING_COMMANDER_BOARD_LOOP_PAUSED` | the board loop, including its merges |
| `WING_COMMANDER_LIFECYCLE_REVIEW_GATE_PAUSED` | the lifecycle review gate's reviews and merges |
| `WING_COMMANDER_SPEC_REVIEW_PAUSED` | spec PR review |
| `WING_COMMANDER_SHARED_REVIEWER_PAUSED` | the shared PR reviewer's rounds; a stopped dispatch writes a run-summary line and no record |
| `WING_COMMANDER_WATCHDOG_PAUSED` | the watchdog and its self-check |
| `WING_COMMANDER_AUTO_RELEASE_PAUSED` | auto-release (set it by dispatching `auto-release-switch.yml`) |
| `WING_COMMANDER_AUTO_RELEASE_E2E_CONTAINER_PAUSED` | only auto-release's container runs |
| `WING_COMMANDER_AUTO_UPDATE_SPEC_KIT_PAUSED` | the Spec Kit updater |
| `WING_COMMANDER_BOARD_STATUS_PAUSED` | the daily Board status rewrite, the proof list's section included |
| `WING_COMMANDER_PROOF_LIST_PAUSED` | the daily proof-list build; the section then shows "paused" |
| `WING_COMMANDER_MERGE_REDRIVE_PAUSED` | the merge re-drive step (`wing-commander-merge-redrive.yml`): on a push to the default branch that merged a change only Actions runs, it dispatches one run through `GITHUB_TOKEN` (`actions: write`, `issues: write`, `pull-requests: write` on its one job, no agent, never `board-loop.yml`, never a paused or agent-bearing wrapper) and posts one candidate record or set-apart notice on the PR; a board-owned PR is the board loop's, not this step's. The proof list shows each entry's attempt status and Board status lists unconfirmed candidates. A candidate is never a proof |
| `WING_COMMANDER_MERGE_EVIDENCE_PAUSED` | the merge evidence audit's hourly verdicts and daily audit; the section then shows "paused" |
| `WING_COMMANDER_MERGE_VERDICT_STATUS_PAUSED` | posting the merge-evidence status (no status is posted or changed while set; mergers still read the verdict) |
| `WING_COMMANDER_FEATURE_HEALTH_PAUSED` | the daily feature-health build; the section then shows "paused" |
| `WING_COMMANDER_FEATURE_DIAGNOSIS_PAUSED` | the daily feature diagnosis's own writes (records, backlog lines, the episode record); Board status's diagnosis block then says "paused". It does not stop the Board status staleness check |
| `WING_COMMANDER_METRICS_PAUSED` | metrics records |
| `WING_COMMANDER_DECIDED_ALERTS_PAUSED` | the decided-alert dismissal; the run summary then says "paused" |
| `WING_COMMANDER_ALERT_AGENT_PAUSED` | the alert proposal agent (`propose-alert-resolutions.yml`); the run summary then says "paused" and nothing is proposed |

The alert proposal agent's model is `claude-sonnet-5-5` by default;
`WING_COMMANDER_ALERT_AGENT_MODEL` set to `claude-opus-5-5` opts in to Opus
(any other value means the default). It is a model choice, not a switch.

The alert proposal agent (`propose-alert-resolutions.yml`, spec 150) runs on a
daily schedule (one scheduled run a day) and on `workflow_dispatch` from the
default branch only. It groups open code-scanning alerts into classes (rule
plus file, job and step), diagnoses at most 10 classes per run with one agent
call each (40 turns per class; hard stop at 2.5× through
`wing-commander-turn-ceiling`), and opens draft pull requests only: a
remediation, or a register entry. It never dismisses, merges or approves, and
no alert number appears in any output. The `alert-settled-classes` artifact
carries the settled-class record from run to run (90 days). A register entry
may carry a `location` (`file`, optionally `job`, `step`) that narrows the
alerts it covers; without one it covers every alert of its rule. The agent
skips an alert a register entry matches only when that entry's precondition
passes (the dismissal will dismiss it); one whose precondition fails, is
unproven or cannot be evaluated stays in its class and is listed as held in
the run summary by class key and entry id. Each
proposed register entry's precondition runs in its own leg of the `sandbox`
job, on a fresh runner holding only `contents: read` (for its fetch of the
base commit) and handing no token to any step, with no secret or cache, inside a
`docker run` container on a pinned `python:3.12-slim@sha256:...` image (no
network, the nobody user, read-only, no capabilities, only the checkout
mounted read-only, no runner environment), under the
precondition timeout (`RUN_TIMEOUT` in `alert_proposals_precondition.py`,
10 minutes). Its verdict is that step's outcome, read only through the
job's outputs. Anything but `success` (a fail, a timeout, a skipped or
faulted leg) is not proven: a failure retried on the next run, never a
draft. A class that failed turns the run red. A failure is counted against the
class when its agent run errored or hit the hard stop (a proposal it wrote is
then not used), when there is no usable or proven proposal, when the class's
branch moved or holds a commit the workflow did not write, or when publish did
not finish the class; the second one settles it as needing the owner until its
alerts change. When only a git or `gh` call failed while publishing, the run is
red and its summary counts the failure, but the settled-class record does not
change, so the class is retried on every run. A register-entry draft opens only from the same base commit the
sandbox ran on. Each handoff artifact is read only when its sha256 matches
the one its producing job recorded in its outputs; a mismatch fails closed.
A failed fetch of the previous settled-class record selects nothing that
run; the fetch pages back through every completed run, and only when no run
has ever recorded one does select start from an empty record (and say so).
The runbook the agent reads
is `docs/alerts-runbook.md`.

The feature lifecycle has no pause variable. To stop one lifecycle, close its
issue or its PR; to stop new ones, do not apply `spec-request`.

## Schedules

All times UTC.

| When | Workflow |
|---|---|
| every 10 minutes | merge-evidence status |
| hourly at :07 | merge evidence verdicts |
| hourly at :13 | board loop |
| every 10 minutes from :07 (:07, :17, :27, :37, :47, :57) | lifecycle review gate |
| hourly at :41 | spec PR review |
| 04:17 | rebase |
| 05:41 | merge evidence audit |
| 05:43 | the gate suite on `main` |
| 06:19 | proof list |
| 06:29 | feature health |
| 06:37 | metrics-persist sweep |
| 06:53 | cleanup |
| 07:13 | Spec Kit updater |
| 07:17 | board status |
| 07:53 | feature diagnosis |
| 08:37 | private-image dogfood |
| 09:09 | auto-release |
| 17:47 | feature diagnosis (Board status staleness check) |

Pipeline agent runs and Claude Code sessions draw on one usage window when the
pipeline authenticates with a Claude subscription token.

## Labels

[setup.md §4](setup.md#4-labels) lists the labels to create and what each means.
The pipeline also creates these as it needs them:

| Label | Written by | Means |
|---|---|---|
| `spec:NNN-slug` | intake | ties an issue to its spec directory |
| `spec-number:[P/]NNN` | intake | a repository label (on no issue) reserving a feature number while an intake runs; removed at the end of the run, and one left behind only skips that number |
| `spec-proposal` | board loop, pr-conversation | spec-shaped work waiting on the owner, who promotes it by adding `spec-request` or closes it; it starts nothing |
| `stage:stalled` | intake, clarify, tasks, implement, finalize, cleanup, pr-conversation, migrate-stranded-review-lifecycles | a stage could not finish; the comment beside it says how to resume |
| `pipeline-defect`, `🐕 · <class>` | watchdog | a finding and its class |
| `found-by:<stage>` | a stage's filing step | a defect a stage met during its own work |
| `route-out-of-boundary:<stage>` | implement, finalize | a task the stage may not write, routed to a maintainer |
| `auto-update:tracking`, `auto-update:failed` | Spec Kit updater | its tracking issue; a failed upgrade, which holds the failed version while it is the latest release, until a maintainer removes the label |
| `auto-release:failed` | auto-release | a release attempt that did not pass |
| `red-main` | red-main-handoff | the one open issue for a confirmed-red default branch; the board loop works it first |
| `usage-limit` | watchdog | the shared usage window ran out |
| `rebase:blocked` | rebase | a spec branch it could not bring up to date |

Applied by a maintainer or a session: `spec-request`, `model:opus`,
`model:haiku`, `release:minor`, `disposition:confirmed`,
`disposition:false-positive`, `disposition:tracking` (the three tracking
issues; the board loop never selects them) and `parked` (a closed lifecycle
that waits on the owner).

## This repository's settings

*This repository's instance, as read on 2026-11-10. A snapshot: check a live
value with `gh variable list`, or read the switches the daily "Board
status" issue reports. Any variable not listed is unset and takes its default.*

| Variable | Default | Here |
|---|---|---|
| `WING_COMMANDER_PLAN_REVIEW` | `pr` | `auto`: no plan PR; the plan is committed and tasks follows |
| `WING_COMMANDER_TASKS_REVIEW` | `auto` | `auto` |
| `WING_COMMANDER_MAX_ITERATIONS` | 5 | 5 |
| `WING_COMMANDER_BOARD_AUTO_MERGE` | off | `true`: the board loop merges its fix PRs (never a Spec Kit bump PR) |
| `WING_COMMANDER_BOARD_CAN_PUSH_WORKFLOWS` | off | `true`: the board loop may fix workflow files |
| `WING_COMMANDER_BOARD_BACKLOG_LINES` | off | off |
| `WING_COMMANDER_LIFECYCLE_AUTO_MERGE` | off | off: a human merges every final PR |
| `WING_COMMANDER_SPEC_REVIEW_PAUSED` | not paused | `true`: spec PR review is paused |
| `WING_COMMANDER_WATCHDOG_PAUSED` | not paused | `false` |
| `WING_COMMANDER_DIAGNOSE_SHADOW_SINCE` | unset | `2026-10-22`: the Haiku shadow trial is running, through 2027-01-31 (UTC) |
| `WING_COMMANDER_CONTAINER_IMAGE` | no container | set to a digest of the reference image, so every stage job runs in the container |
| `WING_COMMANDER_PRIVATE_IMAGE_DOGFOOD_IMAGE` | unset | set |
| `WING_COMMANDER_AUTO_RELEASE_E2E_REPO` | unset | set, so auto-release runs |
| `WING_COMMANDER_AUTO_UPDATE_SPEC_KIT_E2E_SCRATCH_REPO` | unset | set, so minor and major Spec Kit upgrades can be verified |

Every model variable is unset, so each stage runs on the default in the
tables above. No kill switch is set except spec PR review's.

## Known limits

- The board loop, the review gates, the watchdog's self-check, board status
  and auto-release exist only in this repository. An adopter that pins the
  stages gets the feature lifecycle, rebase, PR conversation, the watchdog and
  the Spec Kit updater, and writes its own wrappers for each.
- The lifecycle review gate can stop `not-converging` on a pull request a
  fresh reviewer would pass, and the PR then waits for a human (#1110).
- An implement cycle builds what fits in one agent run. A lifecycle whose
  remaining tasks all edit one very large file can make little progress per
  cycle and reach the iteration cap.
- A session in a sandbox whose token cannot read Actions variables cannot see
  the settings above. The "Board status" issue shows only
  `WING_COMMANDER_AUTO_RELEASE_PAUSED`, `WING_COMMANDER_BOARD_LOOP_PAUSED`,
  `WING_COMMANDER_BOARD_AUTO_MERGE`, `WING_COMMANDER_BOARD_CAN_PUSH_WORKFLOWS`,
  `WING_COMMANDER_LIFECYCLE_AUTO_MERGE` and `WING_COMMANDER_BOARD_BACKLOG_LINES`.
- Nothing enforces the three-lifecycle limit in implement.
- The merge evidence audit records after the fact and blocks nothing; what
  blocks is the verdict every merger reads, and, once the owner applies the
  shipped ruleset, the posted status. After a ruleset is applied a merger can
  still meet GitHub's refusal on a head whose status is not yet posted (up to
  about ten minutes after its checks finish); it hands the PR to a maintainer.
  A session's merge of its own fix PR is checked by the verdict its CLAUDE.md
  rule has it compute, which nothing enforces for a session. The audit cannot tell a session's merge from the owner's (both merge under
  the owner's account), a pull request merged within an hour of opening has
  only a reconstructed verdict, and spec PRs read unmet while they have no
  checks. A maintainer PR (a session's fix PR) reads met only on the shared
  reviewer's newest round at its exact head, clean, with the run it names
  confirming it. Beside the verdict, each record reports whether the PR
  changed anything under `.github/`, in which case its CI ran a definition
  it could have written. That report blocks nothing.
  Its 30-day watching period ends on the date its section's header names.
- The proof list's scan under-reads: a literal mention counts only for
  `.github/` paths in non-comment text, a script resolves only as a
  top-level `.github/scripts/*.py` or `.sh` (not a hyphenated `.py`, not a
  subdirectory, except a board-loop step script, which is read back into its step), a `.sh` is not read for what it runs, and no
  composite-calls-composite edge exists. A change only to `.claude/skills/speckit-implement/SKILL.md` lands in
  state 3 although `implement.yml` hands that file to its agent. State 3 means
  the scan found no edge, not that nothing runs the change.
- A session's proof posted on an issue shared by several merges counts for a
  merge only when it names that merge's PR; one that names none counts for
  none. The list never says a change is proven or not.
- The proof list's "runs set apart" count is large: 197 in a dry run on real
  data, beside 41 entries. Most of it is `pull_request` runs on branches
  deleted after a squash-merge, whose head commits are not in the checkout.
  That is the count as defined (a run that cannot be placed on this
  repository's history), so it is kept, not trimmed.
- Nothing outside a session checks that session's own merge of a fix PR until
  the owner applies the shipped ruleset. `main` has no branch protection by
  default, and the separate session's validation is a report on the pull
  request, posted under the owner's account.

## Keeping this current

Nothing checks this page yet. Until a gate does (#1093), a change that adds,
removes or renames one of these updates this page in the same pull request:

- a workflow, or a workflow's schedule or trigger;
- a repository variable a workflow reads (the meaning goes in
  [setup.md §3](setup.md#3-repository-variables), where Gate 205 requires
  a row for it, the default and this repository's value here);
- a default model, turn budget, round budget or size limit;
- a label the pipeline writes or reads;
- a merge condition or a kill switch.

# Tasks: Board loop asks one owner decision on the backlog

**Input**: Design documents from `specs/149-one-decision-backlog-route/`

**Prerequisites**: plan.md, spec.md, research.md, data-model.md, contracts/one-decision-route.md, quickstart.md

**Tests**: The spec's gates (SC-001..SC-005) are the tests. Each gate and fixture is written failing-first, before the code it checks. Paths are under `.github/scripts/` unless stated.

**Organization**: Grouped by user story. Run only the gates for changed files, by name: `python .github/scripts/run-local-gates.py <name>`. The full suite runs after the agent step. Workflow comments are load-bearing: treat comment edits in `board-loop.yml` and `board-status.yml` as code edits.

## Phase 1: Setup

- [X] T001 Read `board_backlog_lines.py`, `board_backlog_edit.py`, `board_route_backstop.py`, `wc_message_parts.py`, `verify-board-backlog-lines.py`, `verify-board-route-backstop.py` and the board-loop.yml route/fix steps; note the existing `STATES`, `_line_markers`, `select_line`, `annotate`, `decide_line_item`, `PROPOSAL_CATEGORIES`, `normalize_category` and `route_final_diff` entry points (no file change).

---

## Phase 2: Foundational (Blocking Prerequisites)

**Purpose**: Line-state grammar that every story relies on.

- [X] T002 Add failing fixtures to `verify-board-backlog-lines.py` for the `asked` and `answered` states in the `[wc:<bl-id> <state> <detail>]` token (parse, render, id kept), per data-model.md "Line state".
- [X] T003 Extend `STATES` in `board_backlog_lines.py` with `asked` (detail: question comment id) and `answered` (detail: `<option-key> <answer-comment-id>`) so T002 passes (FR-005, FR-005a; research R1).

**Checkpoint**: states parse and round-trip.

---

## Phase 3: User Story 1 - A line needing one small decision is fixed, not turned into a spec (Priority: P1) 🎯 MVP

**Goal**: Route, ask, bind the first qualifying answer, select answered lines first, hold/release, withdraw, fix per the option, and check the final diff.

**Independent Test**: Replay the SC-001 corpus; feed answer fixtures through the parser; run `verify-board-backlog-lines`; a line routed `fix-one-decision` is asked once, not worked unanswered, and fixed per the maintainer's option.

### Routing and backstop (FR-001, FR-001a, FR-007, FR-011)

- [X] T004 [P] [US1] Create the replay corpus `fixtures/one-decision/sc001/corpus.json` with #1204, #1209, #1210, #1211 (option drafts, expected `fix-one-decision` when at least two drafts pass) and negatives #1174, #1185 (research R9, SC-001).
- [X] T005 [US1] Add failing cases to `verify-board-route-backstop.py`: the corpus replay recording each draft's verdict; fewer than two passing drafts gives `spec` with reason `one_decision_options_failed`; `contract_widening` and `over_threshold` override the agent; an issue given `fix-one-decision` keeps today's routing.
- [X] T006 [US1] In `board_route_backstop.py` add `fix-one-decision` to `PROPOSAL_CATEGORIES`, an `options` input (`{key, summary, implications, draft_diff}`, route proposal in data-model.md), the per-option vetting in `route()`, and `normalize_category` handling for issues (research R5; contract "route(...)").
- [X] T007 [US1] Add the `fix-one-decision` category and `options` array (>= 2 entries) to the route agent's output schema and prompt in `.github/workflows/board-loop.yml`, with a one-decision line routed only for backlog lines (FR-001).

### Asking (FR-002, FR-003)

- [X] T008 [P] [US1] Add a failing fixture to the `wc_message_parts` verifier gate for the line-identifier part; extend `wc_message_parts.py` with that part only, reusing `render_explanation` and `render_options` (FR-003, research R6).
- [X] T009 [US1] In `board-loop.yml` post the question on #889 for a `fix-one-decision` route via the shared renderer (quoted line, issue, why it matters, >= 2 options, evidence, recommendation, `bl-` id) and annotate the line `asked` through `board_backlog_edit.py` (FR-002).

### Answering (FR-004, FR-004a, SC-002)

- [X] T010 [P] [US1] Create `verify-board-decision-answer.py` with fixtures for a valid answer, non-maintainer, bot, the App, reply before the question, wrong id, withdrawn or already-answered question, two options, a second qualifying reply (`not_taken`), a reply carrying extra instructions, and a Custom reply (only the Custom line, fenced). Register the gate so `run-local-gates.py` finds it.
- [X] T011 [US1] Create `board_decision_answer.py` with pure `parse(comments, question, bot_login)` returning `answered(option|custom, custom_text, comment_id)`, `not_taken(comment_id)` or `ignored` (contract "Answer parser"; data-model "Answer").
- [X] T012 [US1] In `board-loop.yml` call the parser for each `asked` line: on `answered`, annotate the line `answered` (id kept, option bound), write the App-authored line marker comment `<!-- wing-commander-line-marker id=… option=… answer=… held=… -->` (data-model.md `Line marker`), and on `not_taken` post the App's not-taken note on #889 (FR-004a, FR-005a).

### Line state: selection, hold, release, withdrawal (FR-005b-e, SC-004)

- [X] T013 [US1] Add failing fixtures to `verify-board-backlog-lines.py`: answered-first selection; topmost among several answered lines; `asked`, `held`, `in-progress`, `proposal`, `fixed`, `evidence` skipped; holding an answered line keeps id and option (`held answered:<opt> <id>`); release restores `answered`; held answered line with deleted token restored from the marker; unheld answered line with deleted token withdrawn; `asked` token deleted gives withdrawal and a later reply ignored.
- [X] T014 [US1] In `board_backlog_lines.py` change `select_line` (answered first, then unannotated), `annotate`'s hold path, and the release rule so a `held` line whose detail begins `answered:` restores `answered`; leave every other release unchanged (FR-005c, FR-005d; research R2, R3).
- [X] T015 [US1] In `board_backlog_lines.py` `decide_line_item` handle a deleted token: read the line marker only if authored by the App login (reuse `_line_markers`) and restore `answered` when its `held=true`; otherwise treat as withdrawn, post the App's `wing-commander-withdrawn id=…` comment, and let the line be routed afresh (FR-005b, FR-005d, FR-005e; research R3, R4). Keep the marker's `held` mirror updated by the hold and release path.
- [X] T016 [US1] Amend `specs/121-board-backlog-line-items/contracts/backlog-lines.md` (live contract) with the selection rule and the release rule from `contracts/one-decision-route.md` (FR-005c, FR-005d).

### Fixing and final-diff check (FR-006, FR-006a, FR-009)

- [X] T017 [US1] In `board-loop.yml` pass the bound option to the fix prompt as a fenced untrusted-data block (never prose instructions), skip re-routing for an offered option, and make the fix PR's first comment link both the question and the answer comments (FR-006; research R7).
- [X] T018 [US1] Add a failing case to `verify-board-route-backstop.py` for a final diff with a spec verdict, then wire `route_final_diff` in `board-loop.yml` for an answered line: on a spec verdict record the failure on #889, open no PR and file a `spec-proposal` citing the answer (FR-006a).
- [X] T019 [US1] In `board-loop.yml` route a `custom` answer back through `route()` with only the Custom line's fenced text bound; on a fix verdict fix per it with the id kept, on a spec verdict record on #889 and file a `spec-proposal` citing the answer (FR-009).

**Checkpoint**: User Story 1 is complete and testable alone through `verify-board-route-backstop`, `verify-board-decision-answer` and `verify-board-backlog-lines`.

---

## Phase 4: User Story 2 - The owner sees what is waiting on them (Priority: P2)

**Goal**: Each `asked` line is listed in Board status.

**Independent Test**: With one `asked` line, render the report: the line shows with its `bl-` id and question link; once answered or withdrawn it is gone.

- [X] T020 [US2] Add a failing fixture to the Board status gate (the existing `verify-*` gate that covers `board-status.yml`'s waiting-on-owner section) covering an `asked` line listed with id and question link, and `answered` and withdrawn lines not listed (FR-008, SC-003).
- [X] T021 [US2] In `.github/workflows/board-status.yml` list every `asked` line in the waiting-on-owner items with its `bl-` id and a link to the question comment (research R8).

**Checkpoint**: Stories 1 and 2 both work.

---

## Phase 5: Polish & Cross-Cutting Concerns

- [X] T022 [P] Update `docs/reference.md` if the new route changes any listed loop, default, limit or switch (CLAUDE.md says which changes must update it); skip if none does.
- [X] T023 Run the gates for the changed files by name (`verify-board-backlog-lines`, `verify-board-route-backstop`, `verify-board-decision-answer`, the `wc_message_parts` verifier, the Board status gate and any workflow-comment gate) and fix failures; follow quickstart.md steps 1-4.
- [X] T024 Add the "single home" check: assert in the nearest existing gate that the question is rendered only by `wc_message_parts` (no second renderer) (FR-003).

---

## Maintainer follow-up

- [ ] T025 [maintainer] After merge, prove the route in Actions with the `prove-after-merge` skill: re-drive one board-loop run that reaches the one-decision path and record the evidence on the PR or #1249.

---

## Dependencies & Execution Order

- Phase 1 then Phase 2 (T002 before T003) block everything.
- US1: T004 before T005; T005 before T006; T006 before T007; T008 before T009 (needs T007); T010 before T011 before T012; T013 before T014 before T015; T016 after T014; T017-T019 after T012 and T006.
- US2 (T020, T021) needs T003 only and can run beside US1.
- Polish follows all stories; T025 follows merge.

## Parallel Examples

- T004, T008 and T010 touch different files and can start together after T003.
- T020/T021 can run beside the US1 line-state work.

## Implementation Strategy

MVP is User Story 1 (the whole feature per the spec); US2 follows as a small increment. Failing-first fixtures precede each code change; run only the touched gates by name after each cluster.

## Phase 6: Convergence

- [X] T026 In `.github/workflows/board-loop.yml` run the final-diff backstop for an answered line (`ROUTE_REASON == answered_option`, or a custom answer) before "Push the fix branch"/"Open the PR", so a spec verdict opens no PR: record the failure on the backlog issue and file a `spec-proposal` citing the answer comment, instead of leaving an open PR under a breach notice; add a fixture to `verify-board-route-backstop.py` per FR-006a (partial)

## Review Gate Round 1 Findings

- [X] Review finding: Answer marker posted before backlog edit; a failed edit leaves the line stuck asked forever

  If board_backlog_edit --op answer fails after the marker comment posts, bda.parse sees bound set and never returns answered again, so the line is never answered.

  - .github/workflows/board-loop.yml

  Detail: Maintainer replies bl-x opt-a; marker posts; edit loses the concurrency race; later runs report asked indefinitely.

- [X] Review finding: Held-answered-line restore is dead code: progress op drops the option and no held=true marker is ever posted

  Claiming with the progress op turns the answered token into in-progress and drops the option, so a later hold/release withdraws the line instead of restoring its answer.

  - .github/scripts/board_backlog_lines.py
  - .github/workflows/board-loop.yml

  Detail: The workflow only renders held as False; the answered: detail branch in annotate is unreachable.

- [X] Review finding: Answered-breach step files a spec-proposal but leaves the backlog line in-progress

  When an answered line's final diff breaches the backstop, the line is never moved to proposal, so later runs may resume it and file duplicate spec-proposals.

  - .github/workflows/board-loop.yml

  Detail: data-model.md says answered -> proposal; the existing route-proposal op is not called after filing.

- [X] Review finding: HTML-comment marker sanitising by sequential replace can be defeated by nesting, allowing forged markers

  Replacing '<!--' then '-->' once lets input like '<!<!---->--' rebuild a working marker inside an App-authored comment, which the parser trusts.

  - .github/scripts/board_decision_answer.py
  - .github/workflows/board-loop.yml

  Detail: The same one-pass pattern is in the workflow's one() lambda. _app_matches trusts any marker in an App comment body.

- [X] Review finding: Re-asked line after a custom answer can never be answered: old marker for the id shadows replies

  Once a marker exists, parse ignores later qualifying replies unless their id is greater than the bound answer, and never returns answered again, so a re-ask is unanswerable.

  - .github/scripts/board_decision_answer.py

  Detail: The maintainer replies Custom, routing re-asks with a new question id, and the reply to the new question is treated as not_taken.

- [X] Review finding: clear_note restores answered token for any line carrying the detail, not just held lines

  release and recover-release now return a released answered line to answered with the same id, instead of requiring a fresh claim.

  - .github/scripts/board_backlog_lines.py

  Detail: Restrict the restore to line['state'] == 'held'. A held line whose annotation regex fails would also raise on match.start().

- [X] Review finding: Empty-string membership test ('' in '+-') counts blank diff lines as changed in measure_backstop

  ln[:1] in "+-" is True for an empty string, so blank lines inflate the changed count and can wrongly drop an option as over_threshold.

  - .github/workflows/board-loop.yml

  Detail: The same idiom is in the final-diff step's counter. Use ln.startswith(('+', '-')).

- [X] Review finding: Gate assertion 'a and b or c' passes regardless of backstop_verdict

  Because 'or' binds looser than 'and', the final-diff check passes whenever the reason is post_push_final_diff_breach, so a wrong verdict is not caught.

  - .github/scripts/verify-board-route-backstop.py

  Detail: Parenthesise as (verdict == 'spec') and (reason in (...)).

- [X] Review finding: Unrelated whitespace edit: 'outside =bs.render(' in verify-board-status.py

  The diff changes 'outside = bs.render(' to 'outside =bs.render(' on a line the PR has no reason to touch.

  - .github/scripts/verify-board-status.py

## Review Gate Round 2 Findings

- [X] Review finding: Claiming an answered backlog line writes an empty detail that verify() rejects, then drops the answered carry on retry

  The progress claim with empty detail yields `answered:<opt> <id>`, but verify() compares against the sanitised empty string, so the edit fails or retries and the retry rewrites the token without the carry.

  - .github/scripts/board_backlog_edit.py
  - .github/scripts/board_backlog_lines.py

  Detail: Add a progress case in verify() that accepts an ANSWERED_DETAIL_RE detail, and keep the carry in annotate() for an in-progress to in-progress rewrite.

- [X] Review finding: held=true line marker is never posted, so the answered-line restore path is dead

  The only render_line_marker caller passes held=False, so answer_records never sees held=true and treats a hand-deleted held answered token as withdrawn.

  - .github/scripts/board_decision_answer.py
  - .github/workflows/board-loop.yml

  Detail: Tests pass only because fixtures hand-write a held=true marker that production never produces.

- [X] Review finding: Custom answer re-runs route-propose, which can return fix-one-decision again and re-ask, dropping the answer binding

  normalize_category accepts fix-one-decision for a backlog line, so a second question is posted and ask-claimed rewrites the in-progress token to asked, losing the answered carry.

  - .github/workflows/board-loop.yml
  - .github/scripts/board_route_backstop.py

  Detail: Treat fix-one-decision as invalid when a bound answer exists, or skip ask for a line with a bound answer.

- [X] Review finding: vet_options accepts keys 'custom'/'option' that collide with the reserved CUSTOM sentinel

  An option keyed `custom` is stored as option=custom, so bound_answer and route() take the custom branch and look for a Custom: line that is not there.

  - .github/scripts/board_route_backstop.py

  Detail: Reject the keys custom and option in vet_options with reason malformed.

- [X] Review finding: answer_records withdraws every question whose id left the backlog body, including pruned or released lines

  Ticked then pruned or released lines have a question comment with no id in the body, so a 'decision withdrawn' comment is posted for each, and released answered lines are withdrawn instead of reselected.

  - .github/scripts/board_backlog_lines.py

  Detail: Withdraw only when an unannotated line with the question's text key exists.

- [X] Review finding: annotate() loses the answered carry on an in-progress write with a non-empty detail

  The carry applies only to an empty detail, so a later progress note replaces `answered:opt id` and a later hold and release reverts the line to un-annotated.

  - .github/scripts/board_backlog_lines.py

  Detail: Keep the carry as a prefix on every in-progress and held rewrite when the current detail matches ANSWERED_DETAIL_RE.

- [X] Review finding: asked_lines() never sets asked_at, so the board status age column is always '-'

  classify() reads asked.get('asked_at'), but asked_lines() does not populate it from the question comment's created_at.

  - .github/scripts/wc_board_status.py

  Detail: Look up the question comment's created_at and put it in the asked entry.

- [X] Review finding: Answer loop posts a duplicate marker comment on each retry of a failed answer edit

  A retry that finds the marker already posted still posts another 'answer taken' comment plus marker.

  - .github/workflows/board-loop.yml

  Detail: Skip posting when live_marker is already present and run only the answer edit.

# Research: Board loop asks one owner decision on the backlog

No `[NEEDS CLARIFICATION]` markers remain in spec.md. The decisions below settle
the items the spec's Assumptions hand to the plan stage.

## R1. Awaiting-decision and answered line state

- **Decision**: Extend `board_backlog_lines.STATES` (`in-progress, held, proposal,
  fixed, evidence`) with two annotation states: `asked` (awaiting decision) and
  `answered`. Both use the existing `[wc:<bl-id> <state> <detail>]` token.
  `asked` detail carries the question comment id; `answered` detail carries the
  bound option key (`opt-1`..`opt-n`, or `custom`) and the answer comment id.
- **Rationale**: The token grammar already encodes id + state + detail, so the
  `bl-` identifier survives by construction (FR-005a, SC-004). A distinct state
  keeps `asked` apart from `held` (FR-005).
- **Alternatives**: a side table in a comment (a second source of truth); reusing
  `held` with a detail (conflates with spec 121 release rules, FR-005).

## R2. Line selection and the 121 contract amendment

- **Decision**: `select_line` takes the topmost unchecked `answered` line first,
  else the topmost unannotated line. `asked`, `held`, `in-progress`, `proposal`,
  `evidence` lines are skipped. Amend
  `specs/121-board-backlog-line-items/contracts/backlog-lines.md` (a live
  contract) in the same change. Issues-first (constitution X) and the existing
  switches and `selection_gate` are untouched.
- **Rationale**: FR-005c, SC-005.

## R3. Hold and release of an answered line

- **Decision**: `annotate(..., "held")` on an `answered` line keeps the id and
  moves the bound option into the held detail (`held answered:<opt>`). Release of
  such a line restores `answered` instead of dropping the token (FR-005d). The
  line marker is an App-authored comment on #889,
  `<!-- wing-commander-line-marker id=bl-… option=… answer=<comment-id> -->`,
  written when the answer is bound. When a held answered line's token is found
  deleted, `decide_line_item` reads the marker (author must equal the App login,
  as `_line_markers` already filters) and re-annotates `answered`.
- **Rationale**: The marker is the only record that survives a hand edit of the
  body. Filtering by App author reuses `_line_markers`.
- **Alternatives**: store the option in the line text (rewritable by anyone).

## R4. Withdrawal

- **Decision**: token deleted on an `asked` line, or on an unheld `answered` line
  with no hold, means withdrawn: no marker is consulted for the unheld case; the
  line is routed afresh and its question comment is marked withdrawn by a new
  App comment (`wing-commander-withdrawn id=…`) so a later reply is ignored
  (FR-005b, FR-005e). The decision to distinguish held from unheld rests on the
  line marker carrying a `held=true|false` mirror written by the hold path.
  *(Plan-level risk, see Risks in plan.md.)*

## R5. Outcome name in the route schema and backstop

- **Decision**: add the proposal category `fix-one-decision` to
  `board_route_backstop.PROPOSAL_CATEGORIES` and to the route agent's schema,
  with an `options` array (>= 2 entries, each with a drafted diff). `route()`
  gains a per-option pass: each draft goes through the same contract-widening and
  threshold checks as a normal fix; failing options are dropped; fewer than two
  survivors returns the `spec` verdict with reason `one_decision_options_failed`
  (FR-001a). Spec verdicts remain absolute (FR-001). Only backlog lines may use
  the category; for issues `normalize_category` maps it to `spec`/today's
  routing (FR-011).
- **Rationale**: Constitution IX: the backstop, not the agent, decides.

## R6. Question rendering and answer parsing

- **Decision**: reuse `wc_message_parts.render_explanation` and `render_options`
  (the spec 130 renderer; it already carries `EXPLANATION_MARKER` and
  `OPTIONS_MARKER`). Extend the parts only by the line identifier. No second
  renderer (FR-003). Answer parsing goes in a new `board_decision_answer.py`:
  pure function over (comments, question, bot_login) returning
  `answered | not_taken | ignored`. Author association must be OWNER, MEMBER or
  COLLABORATOR and not a bot or the App; `created_at` after the question's;
  exactly one option; Custom takes only the Custom line, fenced as data.
- **Rationale**: Pure, fixture-testable code (SC-002).

## R7. Carrying the option into the fix

- **Decision**: the fix prompt receives the bound option as a fenced data block
  (`<untrusted-data>`-style fence used elsewhere in board-loop.yml), never as
  prose instructions; the first PR comment cites both comment URLs (FR-006).
  After the fix, the existing final-diff `route_final_diff` runs; a spec verdict
  records on #889, opens no PR, and files a `spec-proposal` citing the answer
  (FR-006a). Custom answers re-enter `route()` with the custom text bound (FR-009).

## R8. Board status

- **Decision**: `board-status.yml`'s waiting-on-owner collection lists every
  `asked` line with its `bl-` id and a link to the question comment (FR-008).
  `answered` and withdrawn lines are not listed.

## R9. SC-001 replay

- **Decision**: a pinned corpus under `.github/scripts/fixtures/` holds the four
  small-choice lines (#1204, #1209, #1210, #1211) with their option drafts, and
  the two negatives (#1174, #1185). A `verify-*` gate replays them through
  `route()`.

## Risks

- Held vs unheld distinction after a hand deletion relies on the marker mirror
  (R4); tasks must give it a failing-first fixture.
- Editing a live 121 contract and workflow comments: re-run the gate suite
  (workflow comments are load-bearing).

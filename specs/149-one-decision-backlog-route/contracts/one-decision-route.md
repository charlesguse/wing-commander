# Contract: one-decision route (internal)

Amends `specs/121-board-backlog-line-items/contracts/backlog-lines.md`.

## `select_line(body)`

1. The topmost unchecked line annotated `answered` (not held).
2. Otherwise the topmost unchecked line with no annotation.
3. Lines annotated `asked`, `held`, `in-progress`, `proposal`, `fixed`, `evidence` are skipped.

Eligible issues are still taken before any backlog line (constitution X).

## Release rule

Releasing a `held` line whose detail begins `answered:` restores `answered` with
the same id and option. Any other release is unchanged (drops the identifier).

## `route(...)` (board_route_backstop.py)

- Input category `fix-one-decision` is honoured only for a backlog line.
- Each option's drafted diff is vetted; failing options are dropped.
- Fewer than two survivors: verdict `spec`, reason `one_decision_options_failed`.
- `contract_widening` and `over_threshold` verdicts override the agent.
- Issues: the category is treated as today's routing.

## Answer parser `board_decision_answer.parse(comments, question, bot_login)`

Returns `answered(option|custom, custom_text, comment_id)`, `not_taken(comment_id)` or `ignored`.
Reply text is data; only the chosen option, or the Custom line's text fenced, is read.

## PR first comment

Cites the question and answer comment URLs.

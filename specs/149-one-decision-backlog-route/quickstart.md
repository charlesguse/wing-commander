# Quickstart: validating the one-decision route

Prerequisites: a checkout of the branch; Python 3.

1. Route replay (SC-001):
   `python .github/scripts/run-local-gates.py verify-board-route-backstop`
   Expect #1204, #1209, #1210, #1211 to yield `fix-one-decision` when at least two drafts pass; #1174 and #1185 not.
2. Answer parsing (SC-002, FR-004/004a):
   `python .github/scripts/run-local-gates.py verify-board-decision-answer`
   Expect non-maintainer, bot, App, pre-question, second and wrong-id replies to leave state unchanged.
3. Line states (SC-004, FR-005 to FR-005e):
   `python .github/scripts/run-local-gates.py verify-board-backlog-lines`
   Expect answered-first selection, topmost among answered, held/release keeping id and option, hand deletion handled both ways.
4. Board status (SC-003): render the report with one `asked` line; it is listed with id and link, and gone once answered.
5. Final gate: `python .github/scripts/run-local-gates.py --jobs 4` (background).

After merge, prove it in Actions with the `prove-after-merge` skill.

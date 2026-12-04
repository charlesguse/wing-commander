# Quickstart: validating 139

Prerequisites: a repository checkout, Python 3.

1. Run the decision-table gate: `python .github/scripts/run-local-gates.py verify-board-backlog-lines`. Every state × marker × PR-state cell must pass. This includes the run 45552549538 shape (a session claim, no loop marker, open PR) and the idempotent second-run cases.
2. Check the single-home gate: `python .github/scripts/run-local-gates.py verify-board-backlog-lines`. No workflow `run:` block may carry the rule.
3. Check the amended release. In a fixture body, `board_backlog_edit.py --op release` frees a session-claimed in-progress line and a stalled in-progress line. It refuses a line whose newest marker is active, awaiting-merge, handed-over, merged or prove, and a ticked line.
4. After merge (`prove-after-merge`): re-drive one board-loop run against a backlog with a session-claimed line and check that the run summary names it as claimed outside the loop and nothing else touched it.

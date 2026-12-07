# Quickstart: validating 141-merge-candidate-redrive

Prerequisites: the repo checked out; PyYAML installed.

1. Unit and fixture gate: `python .github/scripts/run-local-gates.py verify-merge-redrive verify-proof-list verify-board-prove`. Expect each SC-007 fixture (kill switch set, non-default ref, no run needed, nothing dispatchable, agent-bearing only, already acted on) to end with no dispatch.
2. Single-home check: the same gate fails when a copy of `actions_only`, `reaching_workflows`, `redrive_target` or the who-drives rule is pasted into a workflow or another script (SC-006).
3. Wording check: no fixture body contains "proven" or "not proven" (SC-003).
4. Proof list: build the report over the fixture window with one candidate, one set-apart and one untried entry; confirm three attempt statuses, the three counts, and the one-word status in the names-only form (SC-005).
5. After merge, per `prove-after-merge`: with the owner's variable unset, merge a small workflow change by hand and confirm one dispatched run and one comment on the PR; merge a docs-only change and confirm nothing.

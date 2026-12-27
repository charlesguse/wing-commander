# Quickstart: validating the change

Prerequisites: repository root, Python 3 with PyYAML.

1. Self-test (all new cases, real-tree mutations, rule-disable check):
   `python .github/scripts/run-local-gates.py verify-untrusted-checkout-local-uses`
   Expected: `N cases and M shipped-workflow mutations ok`.
2. Gate on main:
   `python .github/scripts/verify-untrusted-checkout-local-uses.py`
   Expected: exit 0, no waiver/allowlist added (SC-002).
3. Audit:
   `python .github/scripts/verify-untrusted-checkout-local-uses.py --audit`
   Expected: every called composite with a placement step listed as walked (SC-003); record the flagged-job count before any workflow edit (FR-013).
4. Spot checks (User Story 1): a fixture with sidecar checkout, then `download-artifact` at `.`, then `./.wing-commander-pipeline/...` fails; the same with the download at a sibling path passes.
5. Register (User Story 4): add a register entry for a missing file, then for a workflow without `workflow_call`; each fails naming the entry; revert.
6. Full gate suite for touched gates: `python .github/scripts/run-local-gates.py --jobs 4` (docs/reference.md and contract edits included).

Details: [contracts/gate-changes.md](contracts/gate-changes.md), [data-model.md](data-model.md).

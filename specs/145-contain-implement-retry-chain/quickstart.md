# Quickstart: validating the feature

Prerequisites: checkout with the change; python3 with pyyaml.

1. Gates for touched files, by name:
   `python .github/scripts/run-local-gates.py <gate-name>` for Gate 181,
   credential-free, snapshot-integrity, gate-suite-preflight, Gate 193,
   Gate 124. Expect all pass; each self-test fails when its requirement is reverted.
2. `EXEMPT_GATE_SUITE_SITES` is empty: grep `wc_gate_suite_sites.py`.
3. Full suite: `python .github/scripts/run-local-gates.py --jobs 4` (background).
4. After merge (`prove-after-merge`): re-drive one implement cycle that reaches
   the retry leg; confirm the retry verdict came from `gate-suite-implement-retry`
   and commits were published by `implement-retry-publish`. Drive one `act`
   command and confirm the publish job opened any PR/issue.
5. Harness: force the retry suite past its budget → verdict `fail` naming the
   timeout and budget; set the kill switch before publish → publish stops.

See [contracts/job-layout.md](contracts/job-layout.md) and [data-model.md](data-model.md).

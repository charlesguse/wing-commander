# Quickstart: validating 136-candidate-credential-isolation

Prerequisites: checkout of the implement branch; Python 3.

1. Gate and validators' self-tests:
   `python .github/scripts/run-local-gates.py candidate-credential-isolation`
   Expect: pass, with one fixture per failure route (context step, secret,
   App-token action, write permission incl. `id-token`, credential input,
   unclassified candidate job, credentialed job running candidate code,
   candidate output in `run:`).
2. Result validation fixtures: run `validate_candidate_result.py` against the
   fixture set (missing, malformed, wrong run, stale attempt, oversized, hash
   mismatch, `passed=true` with missing/failing/disagreeing artifact, carried-
   over attempt accepted). Expect each refusal exits non-zero with its reason;
   the carried-over case exits 0.
3. Path allowlist fixtures: diffs touching `.github/workflows/`,
   `.specify/memory/`, other `.claude/` paths, other lines of the preflight
   action, symlinks and renames out of the set are rejected; a real past bump
   shape (#1324) is accepted.
4. Docs: `docs/reference.md` and the spec 027 / 034 contracts describe the
   split, validation, allowlist, agreement rule and failure arm; the doc gates
   pass.
5. After merge, re-drive one updater run with a candidate (`prove-after-merge`)
   and confirm candidate jobs held no credential and the PR matches today's.

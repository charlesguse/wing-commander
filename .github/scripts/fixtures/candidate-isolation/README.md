# Candidate isolation fixtures (spec 136)

- `validator-cases.json`: one case per `refusal-reason` of
  `validate_candidate_result.py` plus accepted, carried-over attempt, failure
  claim without artifact, and instruction-like diagnostics treated as data.
  Run by `test-validate-candidate-result.py`.
- `allowlist-cases.json`: version-bump path allowlist cases (workflow edit,
  other action file, preflight non-version line, `.specify/memory/`,
  non-speckit `.claude/`, renames, symlink, mode change, `..`, absolute path,
  allowed bump). Run by `test-check-version-bump-paths.py`.
- `gate/*.yml`: one passing and one failing workflow per branch of
  `verify-candidate-credential-isolation.py` (context step, App secret, write
  permission, missing permissions, agent in credentialed job, output in
  `run:` text, unclassified job). Line 1 `# expect:`, line 2 `# register:`.

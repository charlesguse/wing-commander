# Candidate isolation fixtures (spec 136)

- `validator-cases.json`: one case per `refusal-reason` of
  `validate_candidate_result.py` plus accepted, carried-over attempt, failure
  claim without artifact, and instruction-like diagnostics treated as data.
  Run by `test-validate-candidate-result.py`.
- `allowlist-cases.json`: version-bump path allowlist cases (workflow edit,
  other action file, preflight non-version line, `.specify/memory/`,
  non-speckit `.claude/`, renames, symlink, mode change, `..`, absolute path,
  allowed bump, `.specify/scripts/` files pinned to the release's bytes).
  Run by `verify-version-bump-paths.py`.
- `gate/*.yml`: passing and failing workflows for each branch of
  `verify-candidate-credential-isolation.py` (context step, any credential
  reference outside the allowlist -- another secret, `github.token`, a
  checkout `token:`, `toJSON(secrets)`, `secrets: inherit` -- write
  permission, missing permissions, agent in credentialed job, output in
  `run:` text, unclassified job, a local `uses: ./` action in a candidate
  job with no agent session). Line 1 `# expect:`, line 2 `# register:`.

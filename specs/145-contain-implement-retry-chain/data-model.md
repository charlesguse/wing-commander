# Data Model

## Gate-suite site (`wc_gate_suite_sites.SITES`)
Fields: workflow, gate_job, reader. New entry `implement-retry` →
(`implement.yml`, `gate-suite-implement-retry`, `implement-retry`).
`EXEMPT_GATE_SUITE_SITES` becomes `{}`.

## Gate verdict (spec 095 schema, unchanged)
`outcome` ∈ {pass, fail}; `reason` free text. Reasons introduced:
- `retry-leg suite exceeded its <N>-minute budget (timeout)` → fail
- `gate-suite prerequisite missing: <name>` → fail
A missing/absent verdict read by a consumer is treated as fail.

## Agent job credential set (checked by Gate 181)
Allowed: model credential (OIDC role / `CLAUDE_CODE_OAUTH_TOKEN` /
`ANTHROPIC_API_KEY`), read-only `github.token`,
`WING_COMMANDER_CONTAINER_REGISTRY_PASSWORD` only in `container.credentials`.
Forbidden: App token, App private key, `contents: write`.
Named exception: `pipeline-repo-token`, read-only, only as the `token:` of the
pipeline repository's own checkout with `persist-credentials: false`. Without
it no agent can start where the pipeline repository is private.
Named exception: `act` job, `issues: write` + `pull-requests: write`, plus
tool-allowlist denials (`git push`, `gh api`, `gh pr create`,
`gh issue create`, `gh issue edit`, `gh pr edit`, `gh label`).

## Stop marker (missing prerequisite)
State on lifecycle issue: escalation comment with a fixed marker line naming
the prerequisite. Transition: none → escalated (one cycle) → cleared by manual
dispatch. While escalated, automatic implement dispatch is a no-op.

## Post-agent verdict head (spec 133 amendment)
published_head = retry publish job head if a retry ran, else implement head,
read back from the branch by `implement-finish` (`head-sha`), whose own
lifecycle-record commit may sit on top of it.

# Quickstart: validating the boundary

Prerequisites: a checkout of the feature branch with the change applied.

1. **Gate on the fixed workflows**: `python .github/scripts/run-local-gates.py verify-agent-grant-write-boundary`. It passes.
2. **Gate on each bypass fixture**: the same gate over `.github/scripts/fixtures/agent-grant-write-boundary/`. Each of the six fixtures fails and names the step and grant entry. See [the gate contract](contracts/agent-grant-boundary-gate.md).
3. **Root denies**: render `wing-commander-tool-args` with an empty project and `no-write-paths` set to empty, then to `docs/`. Both outputs deny Edit/Write for `.claude/`, `.git/` and `.wing-commander-pipeline/` once each. A subfolder render is unchanged.
4. **Existing gates**: `python .github/scripts/run-local-gates.py verify-write-boundary` and the tool-args and tooling-statement gates, which pass with the updated fixtures.
5. **After merge (Actions-only)**: re-drive a pr-conversation new-spec route and a needs-permission route (`prove-after-merge`). The issue and PR are created and labelled by the post-agent step, and the agent's run output shows a refused attempt if it tries a label write.

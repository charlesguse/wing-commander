# Research: Agent grants that cannot write under .git or apply labels

No `[NEEDS CLARIFICATION]` markers were open in spec.md. These are the choices the spec left to the plan.

## D1: Label for the new-spec route

- **Decision**: The post-agent step takes the label as an input and uses `spec-request` today, because `pr-conversation.yml` still applies it on main. If PR #1481 has merged by implement time, the tasks stage follows main and uses `spec-proposal`. `spec-request` stays in the protected set either way.
- **Rationale**: The spec ties the label to main at planning time. A single input keeps the switch to one line.
- **Alternatives**: Hard-coding the label in the step (would drift from #1481).

## D2: Pristine wrapper copy for write-capable steps

- **Decision**: Reuse the pattern the reviewer step and board-loop already use. A trusted checkout of the pipeline repository is made read-only (`chmod -R a-w`) before the agent step, and the grant names `Bash(python3 -I <that path>/.github/scripts/git_read.py:*)`. In adopter repos the path is under `.wing-commander-pipeline/`. The `.wing-commander-pipeline/` Write deny already stops the agent editing it.
- **Rationale**: The wrapper is trusted only if the agent cannot rewrite it. The pattern exists and is gated.
- **Alternatives**: A copy in `$RUNNER_TEMP` (breaks the one-home rule, needs a new path convention). A deny on `--output` (prefix denies cannot cover abbreviations or the `=`/space spellings; the wrapper's own rationale, #513/#518).

## D3: New gate versus extending Gate 93

- **Decision**: Add `verify-agent-grant-write-boundary.py`. It resolves each agent step's effective grant (literal, composite `default-allowed-tools` and input defaults) and applies three rules: no raw `git log`/`diff`/`show`, no label or issue write on act routes, and `spec-request` cannot be applied to an issue. It also renders `wing-commander-tool-args` for a root lifecycle with overridden `no-write-paths`. Gate 93 is untouched.
- **Rationale**: Gate 93 is scoped to read-only steps. The new rules cover all steps and a different subject (labels), and mixing them would weaken Gate 93's single purpose.
- **Alternatives**: Extending Gate 93 (muddies its scope and its waiver set).

## D4: How the appended denies stay out of stages that need the commands

- **Decision**: Add an input `always-deny-tools` (default empty) to `wing-commander-tool-args`, appended after composition like `project-deny-tools` but for every project layout, and left out of the tooling statement. Each affected caller passes it: all agent steps pass the three git prefixes, pr-conversation act passes the issue and label prefixes plus `gh api`, `gh pr edit` and `gh pr create` forms that can label, and intake passes `gh issue edit` and `gh label create`.
- **Rationale**: Implements spec 095 FR-018, spec 114 and the #1310 precedent without hard-wiring a deny into stages such as watchdog or board-loop that legitimately file issues. The caller's input contract stays as published.
- **Alternatives**: A global deny in tool-args (breaks board-loop and watchdog filing). Reusing `project-deny-tools` (ignored on root lifecycles, which is the gap).

## D5: Confining `gh pr create` on the needs-permission route

- **Decision**: Drop `--label` capability by granting only `Bash(gh pr create:*)` together with an appended deny `Bash(gh pr create*--label*)`, plus `Bash(gh pr create*-l *)`. The deterministic step labels the PR. If the gate cannot prove a form is label-free, the grant is removed and the step opens the PR deterministically from the agent's drafted title and body.
- **Rationale**: A prefix deny cannot cover every spelling (`--label=x`, `-l`, abbreviations), so the gate treats any `gh pr create` grant as suspect unless paired with those denies. Removal is the safe fallback.
- **Alternatives**: Leave `gh pr create` open (violates FR-004). Always move PR creation to the deterministic step (larger change; deferred unless the deny pairing fails its fixture).

## D6: Deterministic filing step shape

- **Decision**: A composite under `.github/actions/` takes route, title, body and label, and refuses an empty title or body, so no draft means no issue. It dedupes by looking for an open issue with the same title created by the bot in the same run, then writes the created URL as an output. pr-conversation's artifact-url recovery reads that output and stops listing by label.
- **Rationale**: Constitution IX and X, and the one-home rule. The recovery no longer depends on the agent's report.
- **Alternatives**: Inline `run:` blocks in pr-conversation.yml (breaks the one-home rule).

## D7: Manual-step-permission performed set

- **Decision**: The classifier prompt names the act step's reduced tools. A step needing a removed command routes to `needs-permission` or `performed:false` with a reason. Update `specs/033-*/contracts/spinoff-routing.md`. SC-005 records the narrower set as intended.
- **Rationale**: The spec decides this. The plan only places the edit.

## D8: Intake root lifecycles

- **Decision**: Reuse the deterministic `spec:`/`stage:spec` labelling steps that subfolder intake already runs, for every lifecycle. Pass `gh issue edit` and `gh label create` through `always-deny-tools`.
- **Rationale**: The spec decides this (FR-006). Reuse avoids a second labelling path.

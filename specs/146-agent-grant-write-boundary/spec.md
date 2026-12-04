# Feature Specification: Agent grants that cannot write under .git or apply labels

**Feature Branch**: `146-agent-grant-write-boundary`

**Created**: 2026-12-04

**Status**: Draft

**Input**: User description: "Agent grants that cannot write under .git or apply labels (#1505). Two open proposals show agent grants that are wider than the deny rules around them assume, and each fails silently. #1466: a Bash grant such as `git log --output=.git/config` can write under `.git/` despite spec 095's Edit/Write deny; the same applies to `git diff --output`, which clarify grants. #1488: pr-conversation's act agent still holds `gh issue edit`, `gh api` and `gh label create` for its other routes, so only its prompt and Gate 93 stop it applying `spec-request`. Also in scope, to confirm first: on a lifecycle with no subfolder project, the Edit/Write denies for `.claude/`, `.git/` and `.wing-commander-pipeline/` are re-asserted only in the subfolder branch of `wing-commander-tool-args/action.yml`, so a root lifecycle relies on the caller's `no-write-paths` default alone; if that still holds on main, a root lifecycle gets the same denies. Goal: every agent grant is checked by a gate against the paths and labels it must never write, whatever the project layout, with a fixture for each bypass above."

## Background (state of main on 2026-12-04)

- Read-only agent steps already reach git only through the read-only wrapper (`.github/scripts/git_read.py`), and Gate 93 fails a read-only step granted raw git. Write-capable agent steps (intake, clarify, plan, tasks, implement, finalize, cleanup, pr-conversation's act agent, board-loop's write steps) still hold raw `git log`, `git diff` and/or `git show` grants, each of which accepts an option that writes its output to a named file.
- pr-conversation's act agent holds one grant shared by all of its routes, including `gh issue edit`, `gh api` and `gh label create`. Its new-spec route is told by its prompt to create an issue and apply `spec-request`; nothing but the prompt keeps a different route from doing the same.
- Confirmed on main: `wing-commander-tool-args/action.yml` adds the `.claude/`, `.git/` and `.wing-commander-pipeline/` write denies only when a subfolder project is set. A root lifecycle gets them only if the caller's `no-write-paths` input still contains them. A caller that overrides `no-write-paths` drops them without any error.

## Clarifications

### Session 2026-12-04

- Q: Deny write options on every git read command in every grant (via the existing read-only wrapper), or remove those commands from grants that do not need them, or both? → A: Both (C). Remove git read grants where a step does not use them, and route every remaining git read through the read-only wrapper (`.github/scripts/git_read.py`). No agent step keeps a raw git read grant. Precedent: constitution V (least-privilege allowlist per stage) and the wrapper's own rationale (#513/#518) that a deny rule cannot close the bypass reliably, so agents get no raw git grant.
- Q: Split pr-conversation's act routes so only the route that needs label writes holds them, or move label writes out of the agent into a deterministic post-agent step? → A: Move both issue creation and labelling for the new-spec route into a deterministic post-agent step that works from the agent's drafted title and body (C, owner's choice). An agent that keeps `gh issue create` could still create a labelled issue, so only this closes the hole (constitution X: filing happens through a deterministic filing step, never by the agent's own hand). The label the step applies follows whichever label is on main when this is planned (open PR #1481 switches this route's label to `spec-proposal`).
- Q: How should FR-006 treat intake's root-lifecycle agent, which can apply `spec-request` through its `gh issue edit` grant? → A: Option 1. Intake's `spec:`/`stage:spec` labelling moves to deterministic steps for root lifecycles too, as subfolder lifecycles already do (spec 114 FR-014), and intake's agent loses its `gh issue edit` and `gh label create` grants.
- Q: Does FR-002's "other raw git read grant" include commands with no write-to-file option (`git status`, `git ls-tree`, `git branch`)? → A: Option 1. FR-002 covers only git commands that accept a write-to-file option: `git log`, `git diff`, `git show` and any other git command like them. `git status`, `git ls-tree` and `git branch` may stay raw grants.
- Q: Must the git write-option and label-write boundaries hold even when an adopter's `extra-allowed-tools` or `allowed-tools-override` re-grants them? → A: Option 1. Yes. `wing-commander-tool-args` appends the denies after composing the allowed list, so no adopter input can reopen them (following spec 095 FR-018, spec 114 and #1310). FR-001 and FR-004 say so.
- Q: Should FR-007 override spec 090 §2's empty-list rendering for every `wing-commander-tool-args` caller, or only for lifecycle agents that hold Edit/Write? → A: Option 1. Every caller: the three denies are always rendered. This replaces spec 090's `contracts/write-boundary-mechanism.md` §2 empty-list rendering and spec 114's `contracts/containment-and-trusted-checkout.md` "Root lifecycles keep today's semantics" clause. The plan updates both contracts and Gate 133's empty-`no-write-paths` fixtures in the same change.
- Q: How should FR-004's ban on act-route label writes treat the needs-permission route's `permission-request` label and the `gh pr create` grants it needs? → A: Option 1. FR-005's deterministic post-agent step also applies `permission-request` to the needs-permission route's PR, and the act agent's `gh pr edit` and `gh pr create --label` grants are confined so they cannot write a label, or removed. This applies the earlier #1505 choice (label writes move to deterministic steps) to the one other route that labels.
- Q: Must FR-001 and FR-004 hold against broad adopter grants (bare `Bash`, `Bash(git:*)`, `Bash(gh:*)`) that prefix-matching denies cannot stop? → A: Option 1. No. The adopter-input guarantee covers re-grants of the named command prefixes (`git log`/`git diff`/`git show`, `gh issue create`/`gh issue edit`, `gh label create`, `gh api`, and for FR-004 `gh pr create`/`gh pr edit`). Broad grants are an accepted residual gap, recorded as spec 114's containment contract records its own. This narrows the round-1 answer above to what the appended-deny mechanism can test, and keeps the published input contract.
- Q: Does FR-006's "`spec-request` can be applied by any agent grant" include putting the label on a pull request? → A: Option 1. No: issue labels only. Intake starts only on `issues: labeled`, so a PR-label grant is outside FR-006 and its gate ignores it. (Act-route PR-label grants are still bounded by FR-004.)
- Q: With FR-004 removing `gh issue edit`/`gh pr edit`/`gh api`/`gh label create` from every act route, what should a manual-step-permission step that needs one of them do? → A: The classifier no longer marks it `performed:true`; it routes the step to `needs-permission`, or to `performed:false` with a reason. Spec 033's live contract `contracts/spinoff-routing.md` already defines "Performed" as a step "`pr-conversation.act`'s own tool allowlist already covers", so narrowing that allowlist narrows the performed set. The classifier prompt names the act step's reduced tools, and SC-005 records the narrower performed set as an intended change. No deterministic executor for arbitrary drafted label or issue writes is added; that would widen the spec.
- Q: Must FR-006's removal of `gh issue edit`/`gh label create` from root intake also hold when an adopter's `extra-allowed-tools` or `allowed-tools-override` re-grants them? → A: Yes. `gh issue edit` and `gh label create` are denied after the allowed list is composed on every intake run, root as well as subfolder, by the same appended-deny mechanism subfolder intake already uses (`intake.yml` `project-deny-tools`, appended by `wing-commander-tool-args`), following the round-1 answer on the label-write boundary. As in round 2, broad grants (bare `Bash`, `Bash(gh:*)`) stay the accepted residual gap.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - No git grant can write under protected paths (Priority: P1)

The owner relies on the stage write boundary (specs 090/095) to keep every agent from writing `.git/`, `.claude/` and `.wing-commander-pipeline/`. Today an agent holding a raw git read grant can write into any of them through a write option on a read command, and nothing reports it. After this feature, no agent step holds a raw git read grant: steps that do not use git reads lose the grant, and every remaining git read goes through the read-only wrapper, which refuses write options. A gate fails any grant that brings the bypass back.

**Why this priority**: `.git/config` holds the persisted credential header and hook configuration. A write there can change what later trusted steps run, and nothing would show it.

**Independent Test**: Run the gate against the current workflows plus a fixture workflow whose write-capable agent step holds a raw `Bash(git log:*)` (and one with `Bash(git diff:*)`). The gate fails each fixture and names the step and the grant. On the fixed workflows it passes.

**Acceptance Scenarios**:

1. **Given** a write-capable agent step whose grant allows a git command that accepts a write-to-file option, **When** the gate runs, **Then** it fails, naming the workflow, the step and the offending grant entry.
2. **Given** the clarify stage's agent, **When** it tries `git diff --output=.git/config`, **Then** the call is refused and no file is written.
3. **Given** any agent in any stage, **When** it tries `git log --output=<protected path>` under any accepted spelling of the option (full name, `=` or space-separated value, abbreviation git accepts), **Then** the call is refused.

---

### User Story 2 - Label writes reach only the route that needs them (Priority: P1)

The owner alone starts intake by applying `spec-request` (CLAUDE.md, "Working the issue board"). pr-conversation's act agent can apply any label from every route, so only its prompt keeps a small-change or permission route from labelling an issue `spec-request` and starting a lifecycle. After this feature, the new-spec route's issue is created and labelled by a deterministic post-agent step from the title and body the agent drafted, the same step applies `permission-request` to the needs-permission route's PR, no act route holds a grant that can create an issue or apply a label, and a gate fails any act-agent grant that reopens it.

**Why this priority**: an unwanted `spec-request` starts a full pipeline run, spending agent budget, and nothing flags that the owner never applied the label.

**Independent Test**: Run the gate against pr-conversation.yml and a fixture in which any act route's agent holds `gh issue create`, `gh issue edit`, `gh api` or `gh label create` in a form that can create an issue or write a label. The gate fails the fixture, naming the route and the grant entry.

**Acceptance Scenarios**:

1. **Given** pr-conversation's act agent on any route, **When** it attempts to create an issue or add `spec-request` (or any label) to any issue by any granted command, **Then** the attempt is refused.
2. **Given** the new-spec route, **When** it runs, **Then** the agent drafts the issue title and body, and a deterministic post-agent step creates the issue from that draft and applies the route's label (the label on main when this is planned), with the same title, body and label outcome as today.
3. **Given** a fixture grant that gives any act route `gh issue create`, `gh api` or `gh issue edit` able to create an issue or write a label, **When** the gate runs, **Then** it fails.
4. **Given** the new-spec route's agent produced no draft, **When** the post-agent step runs, **Then** no issue is created.
5. **Given** the needs-permission route, **When** it opens its PR, **Then** the agent's PR-creation grant cannot attach a label, and the deterministic post-agent step applies `permission-request` to that PR, with the same label outcome as today.
6. **Given** a fixture grant that gives any act route `gh pr edit` or `gh pr create` able to write a label, **When** the gate runs, **Then** it fails.

---

### User Story 3 - Root and subfolder lifecycles get the same write denies (Priority: P2)

A root lifecycle (no subfolder project) must not depend on the caller leaving `no-write-paths` at its default to keep the `.claude/`, `.git/` and `.wing-commander-pipeline/` denies. After this feature, those denies are applied whatever the project layout and whatever the caller passes.

**Why this priority**: the gap exists only for callers that override `no-write-paths`. It is real, but narrower than Stories 1 and 2.

**Independent Test**: Render the tool arguments for a root lifecycle with `no-write-paths` set to a value that leaves out all three paths. The rendered Edit/Write denies and the write-paths statement still list all three.

**Acceptance Scenarios**:

1. **Given** a root lifecycle and a caller `no-write-paths` that omits `.git/`, **When** the tool arguments are rendered, **Then** `.git/`, `.claude/` and `.wing-commander-pipeline/` are all denied to Edit/Write and named in the write-paths statement.
2. **Given** a subfolder lifecycle, **When** the tool arguments are rendered, **Then** the result is unchanged from today's.
3. **Given** a caller `no-write-paths` that already includes the three paths, **When** rendered, **Then** each appears once (no duplicates).

---

### Edge Cases

- A grant that names a wrapper rather than raw git (the read-only wrapper) is not itself a bypass. The gate must accept it and must not let a raw grant that merely looks like the wrapper's path through.
- An option abbreviation or spelling git accepts in a later version (for example `--outp=`) must be covered by the same refusal, not by a list of spellings that has to grow.
- A step whose allowed tools come from a composite or an input default instead of a literal in the workflow must still be checked, from the value the agent actually receives.
- A published stage running in an adopter's repository, where the pipeline checkout sits at `.wing-commander-pipeline/` beside the adopter's tree, must keep its git and label boundaries the same as here.
- `gh api` can write labels (and other things) through any endpoint. A route that keeps `gh api` for a read must not get label-write ability with it.
- A caller that legitimately widens `no-write-paths` must not be able to drop the three always-denied paths by doing so.
- An adopter's `extra-allowed-tools` or `allowed-tools-override` that re-grants one of the named command prefixes (raw `git log`/`git diff`/`git show`, `gh issue create`/`gh issue edit`, `gh label create`, `gh api`, `gh pr create`/`gh pr edit`) must not reopen either boundary; the denies win. A broad adopter grant (bare `Bash`, `Bash(git:*)`, `Bash(gh:*)`) is outside this guarantee: prefix-matching denies cannot stop it, and it is recorded as an accepted residual gap.
- A grant that puts `spec-request` on a pull request is not an FR-006 failure (intake starts only on `issues: labeled`); for act routes it is still an FR-004 failure.
- An adopter grant that re-grants `gh issue edit` or `gh label create` to intake's agent, on a root or a subfolder lifecycle, is overridden by the appended denies (FR-006).
- A manual-step-permission step that needs a command removed from the act grant is not `performed:true`; it is routed to `needs-permission` or reported `performed:false` with a reason (FR-004).
- A caller that passes an empty `no-write-paths` still gets the three always-denied paths.
- A raw `git status`, `git ls-tree` or `git branch` grant is not a bypass and the gate must not fail on it.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: No agent step in any workflow MAY hold a grant that lets a git command write its output to a file the agent names. This covers read-only and write-capable steps alike, and it holds when an adopter's `extra-allowed-tools` or `allowed-tools-override` re-grants `git log`, `git diff` or `git show` by its command prefix: the denies are appended after the allowed list is composed, so such a re-grant cannot reopen them (as spec 095 FR-018 does for the write boundary). Broad adopter grants (bare `Bash`, `Bash(git:*)`) are an accepted residual gap, recorded as spec 114's containment contract records its own.
- **FR-002**: The remedy MUST do both: remove the git read grant from every agent step that does not use it, and route every remaining git read through the read-only wrapper (`.github/scripts/git_read.py`), which refuses write options. FR-002 covers git commands that accept a write-to-file option: `git log`, `git diff`, `git show` and any other git command with such an option. No agent step, read-only or write-capable, MAY keep a raw grant for any of them. Git commands with no write-to-file option (`git status`, `git ls-tree`, `git branch`) MAY stay raw grants. A write-capable step MUST invoke a copy of the wrapper the agent cannot have modified, as the reviewer step already does.
- **FR-003**: A gate MUST fail when any agent step's effective grant reopens the FR-001 bypass, naming the workflow, step and grant entry. It MUST read the grant the agent actually receives, including values supplied through composites and input defaults.
- **FR-004**: No route of pr-conversation's act agent MAY hold a grant able to create an issue or write a label on an issue or a pull request (`gh issue create`, `gh issue edit`, `gh label create`, `gh api`, `gh pr edit`, `gh pr create --label`, or any equivalent). Where a route still needs one of those commands for another purpose (for example the needs-permission route's `gh pr create`), its grant MUST be confined so it cannot create an issue or write a label; otherwise it is removed. Refusal is by grant, not by prompt, and it holds when an adopter's `extra-allowed-tools` or `allowed-tools-override` re-grants one of those command prefixes: the denies are appended after the allowed list is composed. Broad adopter grants (bare `Bash`, `Bash(gh:*)`) are an accepted residual gap, as in FR-001. A manual-step-permission step that needs one of the removed commands is no longer classified `performed:true`: the classifier routes it to `needs-permission`, or to `performed:false` with a reason, because spec 033's `contracts/spinoff-routing.md` defines "Performed" as a step the act step's own tool allowlist already covers. The classifier prompt names the act step's reduced tools. No deterministic executor is added for arbitrary drafted label or issue writes.
- **FR-005**: The new-spec route MUST keep producing the issue it produces today, but the agent only drafts its title and body. A deterministic post-agent step MUST create the issue from that draft and apply the route's label; the agent neither creates the issue nor applies the label. The label is whichever one this route uses on main when the feature is planned (`spec-request` today; open PR #1481 switches it to `spec-proposal`). With no draft, the step creates nothing. The same deterministic step MUST also apply `permission-request` to the PR the needs-permission route opens, so that route's label outcome is unchanged while its agent applies no label. This replaces the act agent's issue creation and labelling in spec 033's `contracts/spinoff-routing.md` (the `new-spec` route's issue and label, and the needs-permission PR's `permission-request` label), and the artifact-url recovery that contract keys off the agent's report; the plan updates that contract in the same change.
- **FR-006**: A gate MUST fail when any pr-conversation act route holds a grant able to create an issue or write a label, and MUST fail if `spec-request` can be applied to an issue by any agent grant in any workflow. FR-006's `spec-request` check covers issue labels only: intake starts only on `issues: labeled`, so a grant that can put `spec-request` on a pull request is outside it and this check ignores it (act-route PR-label grants still fail under FR-004). This includes intake's agent on root lifecycles: intake's `spec:`/`stage:spec` labelling moves to deterministic steps for root lifecycles as it already has for subfolder lifecycles (spec 114 FR-014), and intake's agent holds no `gh issue edit` or `gh label create` grant. On every intake run, root and subfolder alike, `gh issue edit` and `gh label create` are denied after the allowed list is composed (the appended-deny mechanism subfolder intake already uses: `intake.yml` `project-deny-tools`, appended by `wing-commander-tool-args`), so an adopter's `extra-allowed-tools` or `allowed-tools-override` that re-grants either prefix cannot reopen them. Broad adopter grants (bare `Bash`, `Bash(gh:*)`) are the accepted residual gap, as in FR-001.
- **FR-007**: The `.claude/`, `.git/` and `.wing-commander-pipeline/` Edit/Write denies MUST apply to every lifecycle, root and subfolder alike, whatever the caller passes as `no-write-paths`. Each path appears once in the rendered denies and the write-paths statement. This applies to every `wing-commander-tool-args` caller, including one that passes an empty `no-write-paths`. It replaces the empty-list rendering in spec 090's `contracts/write-boundary-mechanism.md` §2 and the "Root lifecycles keep today's semantics" clause in spec 114's `contracts/containment-and-trusted-checkout.md`. It also replaces the same empty-list rendering restated in spec 026's `contracts/tool-composition-action.md` (the `write-paths-statement` row) and pass condition (b) of spec 090's `contracts/write-boundary-gate.md` (the rendered statement "states exactly the given prefixes and no others"). All four contracts and Gate 133's empty-`no-write-paths` fixtures are updated in the same change.
- **FR-008**: A gate MUST fail when the rendered tool arguments for a root lifecycle, given a `no-write-paths` that omits any of the three paths, lack a deny for it.
- **FR-009**: Each bypass this spec names MUST have a fixture in the gate that covers it, and that gate MUST fail on it: `git log --output=` into `.git/`, `git diff --output=` from clarify's grant, any pr-conversation act route holding an issue-create or label-write grant, and a root lifecycle with an overridden `no-write-paths`. It MUST also pass on the fixed workflows.
- **FR-010**: Each gate added or extended MUST run in the PR-time gate suite and be listed where `docs/reference.md` lists gates.

### Key Entities

- **Agent grant**: the allowed-tools value an agent step receives, after composites and defaults are resolved.
- **Protected path set**: `.git/`, `.claude/`, `.wing-commander-pipeline/`, always denied to agent writes. A subfolder lifecycle adds its project-specific `.claude/` paths.
- **Protected label set**: labels no agent grant may apply; only deterministic steps (and the owner) apply them. At minimum, `spec-request`.
- **Act route**: one of pr-conversation's act-agent routes (fold, new-spec, small-unrelated-change, manual-step-permission and its variants).

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: Zero agent steps across all workflows hold a grant that allows a git write-to-file option, as reported by the gate on main.
- **SC-002**: Each of the four named bypasses has a fixture, and the gate fails on 100% of them.
- **SC-003**: Zero pr-conversation act routes can create an issue or apply any label to an issue or a pull request through the agent's grant; the new-spec route's issue is created and labelled, and the needs-permission route's PR is labelled `permission-request`, only by the deterministic post-agent step. A refused attempt shows in that run's output.
- **SC-004**: Root and subfolder lifecycles render the same three always-denied paths in 100% of tested `no-write-paths` values, including empty and overridden ones.
- **SC-005**: No stage changes what it produces on its normal path, with one intended exception: pr-conversation's manual-step-permission performed set narrows to steps the act step's reduced tools cover, and steps needing a removed command route to `needs-permission` or `performed:false` with a reason (FR-004). Existing gates and e2e runs pass unchanged apart from the new denies and that narrower performed set.

## Assumptions

- "Write options" means any option of a granted command that writes to a file the caller names. For git log/diff/show that is `--output` in all spellings git accepts. The existing read-only wrapper's refusal rules are the reference.
- Write-capable stages may keep their Write/Edit tools. This feature narrows only Bash routes around the Edit/Write deny, not the deny itself.
- The protected label set starts as `spec-request`. Adding more labels is a later change to the same gate.
- The new-spec route's issue stays a maintainer-confirmed path in adopter repositories. This feature moves its creation and labelling out of the agent into a deterministic step and does not remove it.
- If PR #1481 has merged when this is planned, the new-spec route's label is `spec-proposal`; `spec-request` stays in the protected label set either way.
- The read-only wrapper is reachable from write-capable stages through a copy the agent cannot edit (a pristine copy, as the reviewer step uses); how that copy is provided is the plan's choice.
- Gate 93's read-only check stays. The new or extended gate covers write-capable steps too, and the plan stage decides whether that means extending Gate 93 or adding a gate.
- Closing #1466 and #1488 is part of this lifecycle once the gates land. Any waiver register citing either is repointed in the same change.
- Broad adopter grants (bare `Bash`, `Bash(git:*)`, `Bash(gh:*)`) cannot be stopped by prefix-matching denies. They are an accepted residual gap of FR-001 and FR-004, recorded as spec 114's containment contract records its own; the published input contract is unchanged.

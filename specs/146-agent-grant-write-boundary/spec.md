# Feature Specification: Agent grants that cannot write under .git or apply labels

**Feature Branch**: `146-agent-grant-write-boundary`

**Created**: 2026-12-04

**Status**: Draft

**Input**: User description: "Agent grants that cannot write under .git or apply labels (#1505). Two open proposals show agent grants that are wider than the deny rules around them assume, and each fails silently. #1466: a Bash grant such as `git log --output=.git/config` can write under `.git/` despite spec 095's Edit/Write deny; the same applies to `git diff --output`, which clarify grants. #1488: pr-conversation's act agent still holds `gh issue edit`, `gh api` and `gh label create` for its other routes, so only its prompt and Gate 93 stop it applying `spec-request`. Also in scope, to confirm first: on a lifecycle with no subfolder project, the Edit/Write denies for `.claude/`, `.git/` and `.wing-commander-pipeline/` are re-asserted only in the subfolder branch of `wing-commander-tool-args/action.yml`, so a root lifecycle relies on the caller's `no-write-paths` default alone; if that still holds on main, a root lifecycle gets the same denies. Goal: every agent grant is checked by a gate against the paths and labels it must never write, whatever the project layout, with a fixture for each bypass above."

## Background (state of main on 2026-12-04)

- Read-only agent steps already reach git only through the read-only wrapper (`.github/scripts/git_read.py`), and Gate 93 fails a read-only step granted raw git. Write-capable agent steps (intake, clarify, plan, tasks, implement, finalize, cleanup, pr-conversation's act agent, board-loop's write steps) still hold raw `git log`, `git diff` and/or `git show` grants, each of which accepts an option that writes its output to a named file.
- pr-conversation's act agent holds one grant shared by all of its routes, including `gh issue edit`, `gh api` and `gh label create`. Its new-spec route is told by its prompt to create an issue and apply `spec-request`; nothing but the prompt keeps a different route from doing the same.
- Confirmed on main: `wing-commander-tool-args/action.yml` adds the `.claude/`, `.git/` and `.wing-commander-pipeline/` write denies only when a subfolder project is set. A root lifecycle gets them only if the caller's `no-write-paths` input still contains them. A caller that overrides `no-write-paths` drops them without any error.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - No git grant can write under protected paths (Priority: P1)

The owner relies on the stage write boundary (specs 090/095) to keep every agent from writing `.git/`, `.claude/` and `.wing-commander-pipeline/`. Today an agent holding a raw git read grant can write into any of them through a write option on a read command, and nothing reports it. After this feature, no agent grant in any workflow lets a git command write a file. A gate fails any grant that brings the bypass back.

**Why this priority**: `.git/config` holds the persisted credential header and hook configuration. A write there can change what later trusted steps run, and nothing would show it.

**Independent Test**: Run the gate against the current workflows plus a fixture workflow whose write-capable agent step holds a raw `Bash(git log:*)` (and one with `Bash(git diff:*)`). The gate fails each fixture and names the step and the grant. On the fixed workflows it passes.

**Acceptance Scenarios**:

1. **Given** a write-capable agent step whose grant allows a git command that accepts a write-to-file option, **When** the gate runs, **Then** it fails, naming the workflow, the step and the offending grant entry.
2. **Given** the clarify stage's agent, **When** it tries `git diff --output=.git/config`, **Then** the call is refused and no file is written.
3. **Given** any agent in any stage, **When** it tries `git log --output=<protected path>` under any accepted spelling of the option (full name, `=` or space-separated value, abbreviation git accepts), **Then** the call is refused.

---

### User Story 2 - Label writes reach only the route that needs them (Priority: P1)

The owner alone starts intake by applying `spec-request` (CLAUDE.md, "Working the issue board"). pr-conversation's act agent can apply any label from every route, so only its prompt keeps a small-change or permission route from labelling an issue `spec-request` and starting a lifecycle. After this feature, a route that has no label to apply holds no grant that can apply one, and a gate fails any act-agent grant that reopens it.

**Why this priority**: an unwanted `spec-request` starts a full pipeline run, spending agent budget, and nothing flags that the owner never applied the label.

**Independent Test**: Run the gate against pr-conversation.yml and a fixture in which a non-label route's agent holds `gh issue edit`, `gh api` or `gh label create`. The gate fails the fixture, naming the route and the grant entry.

**Acceptance Scenarios**:

1. **Given** pr-conversation's act agent on a route that applies no label, **When** it attempts to add `spec-request` to any issue by any granted command, **Then** the attempt is refused.
2. **Given** the route that does create a spec-request issue, **When** it runs, **Then** the issue is created and labelled exactly as it is today, in the way FR-005 settles.
3. **Given** a fixture grant that gives a non-label route `gh api` or `gh issue edit`, **When** the gate runs, **Then** it fails.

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

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: No agent step in any workflow MAY hold a grant that lets a git command write its output to a file the agent names. This covers read-only and write-capable steps alike.
- **FR-002**: The remedy for git read grants MUST be one of: route every git read through a wrapper that refuses write options, or remove the git read grant from steps that do not need it. [NEEDS CLARIFICATION: Deny write options on every git read command in every grant (via the existing read-only wrapper), or remove those commands from grants that do not need them, or both?]
- **FR-003**: A gate MUST fail when any agent step's effective grant reopens the FR-001 bypass, naming the workflow, step and grant entry. It MUST read the grant the agent actually receives, including values supplied through composites and input defaults.
- **FR-004**: On pr-conversation's act agent, only the route that has to apply a label MAY hold a grant able to write labels (`gh issue edit`, `gh label create`, `gh api`, or any equivalent). Every other route MUST be refused label writes by grant, not by prompt alone.
- **FR-005**: The new-spec route MUST keep creating the spec-request issue it creates today. How the label write is confined is open. [NEEDS CLARIFICATION: Split pr-conversation's act routes so only the route that needs label writes holds them, or move label writes out of the agent into a deterministic post-agent step?]
- **FR-006**: A gate MUST fail when any pr-conversation act route other than the one FR-005 settles holds a label-write grant, and MUST fail if `spec-request` can be applied by any agent grant outside that path.
- **FR-007**: The `.claude/`, `.git/` and `.wing-commander-pipeline/` Edit/Write denies MUST apply to every lifecycle, root and subfolder alike, whatever the caller passes as `no-write-paths`. Each path appears once in the rendered denies and the write-paths statement.
- **FR-008**: A gate MUST fail when the rendered tool arguments for a root lifecycle, given a `no-write-paths` that omits any of the three paths, lack a deny for it.
- **FR-009**: Each gate MUST carry a fixture for each bypass this spec names, and MUST fail on it: `git log --output=` into `.git/`, `git diff --output=` from clarify's grant, a non-label pr-conversation route holding a label-write grant, and a root lifecycle with an overridden `no-write-paths`. It MUST also pass on the fixed workflows.
- **FR-010**: Each gate added or extended MUST run in the PR-time gate suite and be listed where `docs/reference.md` lists gates.

### Key Entities

- **Agent grant**: the allowed-tools value an agent step receives, after composites and defaults are resolved.
- **Protected path set**: `.git/`, `.claude/`, `.wing-commander-pipeline/`, always denied to agent writes. A subfolder lifecycle adds its project-specific `.claude/` paths.
- **Protected label set**: labels no agent may apply outside a sanctioned path. At minimum, `spec-request`.
- **Act route**: one of pr-conversation's act-agent routes (fold, new-spec, small-unrelated-change, manual-step-permission and its variants).

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: Zero agent steps across all workflows hold a grant that allows a git write-to-file option, as reported by the gate on main.
- **SC-002**: Each of the four named bypasses has a fixture, and the gate fails on 100% of them.
- **SC-003**: Zero pr-conversation act routes other than the sanctioned one can apply any label. A refused attempt shows in that run's output.
- **SC-004**: Root and subfolder lifecycles render the same three always-denied paths in 100% of tested `no-write-paths` values, including empty and overridden ones.
- **SC-005**: No stage changes what it produces on its normal path. Existing gates and e2e runs pass unchanged apart from the new denies.

## Assumptions

- "Write options" means any option of a granted command that writes to a file the caller names. For git log/diff/show that is `--output` in all spellings git accepts. The existing read-only wrapper's refusal rules are the reference.
- Write-capable stages may keep their Write/Edit tools. This feature narrows only Bash routes around the Edit/Write deny, not the deny itself.
- The protected label set starts as `spec-request`. Adding more labels is a later change to the same gate.
- The new-spec route's spec-request issue stays a maintainer-confirmed path in adopter repositories. This feature confines where the label write happens and does not remove it.
- Gate 93's read-only check stays. The new or extended gate covers write-capable steps too, and the plan stage decides whether that means extending Gate 93 or adding a gate.
- Closing #1466 and #1488 is part of this lifecycle once the gates land. Any waiver register citing either is repointed in the same change.

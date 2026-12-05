# Tasks: Agent grants that cannot write under .git or apply labels

**Input**: Design documents from `/specs/146-agent-grant-write-boundary/`

**Prerequisites**: plan.md, spec.md, research.md (D1-D8), data-model.md, contracts/agent-grant-boundary-gate.md, contracts/contract-amendments.md, quickstart.md

**Tests**: The spec requires gate fixtures (FR-009): one failing fixture per named bypass plus passing fixtures. These are the test tasks, written before the change that fixes each bypass.

**Organization**: Grouped by user story. Gate checks and fixtures for a story sit in that story's phase. Run only the gates for changed files, by name: `python .github/scripts/run-local-gates.py <name>`. The full suite runs after the agent step.

## Format: `[ID] [P?] [Story] Description`

## Path Conventions

Repository root paths: `.github/actions/`, `.github/workflows/`, `.github/scripts/`, `docs/`, `specs/`.

---

## Phase 1: Setup

- [x] T001 Read `.github/actions/wing-commander-tool-args/action.yml`, `.github/scripts/git_read.py`, the `.wc-pristine-repo` steps in `.github/workflows/board-loop.yml`, and `.github/scripts/verify-write-boundary.py` (Gate 133) and `.github/scripts/verify-readonly-agent-git.py` or the Gate 93 script, so later tasks reuse their parsing helpers and the pristine-copy pattern instead of copying them
- [x] T002 List every agent step holding a raw `git log`/`git diff`/`git show` grant (about 13 files under `.github/workflows/`) and record the list in a comment block at the top of the new gate script created in T005, to drive US1 edits

---

## Phase 2: Foundational (blocks all stories)

**Purpose**: The appended-deny input and the gate skeleton every story builds on.

- [x] T003 Add input `always-deny-tools` (default empty) to `.github/actions/wing-commander-tool-args/action.yml`: appended to the disallowed list after composition for every project layout, deduped, and left out of the tooling statement and `shell-commands` (research D4, contracts/contract-amendments.md spec 026 row)
- [x] T004 [P] Amend `specs/026-configurable-tool-lists/contracts/tool-composition-action.md` to document `always-deny-tools` and the `write-paths-statement` row never rendering the empty-list sentence
- [x] T005 Create `.github/scripts/verify-agent-grant-write-boundary.py` with a resolver for each agent step's effective grant (literal, composite `default-allowed-tools`, input defaults, appended denies per data-model.md "Agent grant"), a `--fixtures` mode over `.github/scripts/fixtures/agent-grant-write-boundary/`, and failure output naming workflow, step and grant entry (contracts/agent-grant-boundary-gate.md)
- [x] T006 Register the gate in `.github/scripts/run-local-gates.py` and list it in `docs/reference.md` where gates are listed (FR-010)

**Checkpoint**: Gate runs with no checks yet; `always-deny-tools` is available.

---

## Phase 3: User Story 1 - No git grant can write under protected paths (P1) 🎯 MVP

**Goal**: No agent step holds a raw `git log`/`diff`/`show` grant; remaining reads use the pristine wrapper.

**Independent Test**: The gate fails the `git-log-output-git-config` and `clarify-git-diff-output` fixtures and passes the fixed workflows, a wrapper grant and a raw `git status`.

### Fixtures and gate check

- [x] T007 [P] [US1] Add fixtures `git-log-output-git-config` and `clarify-git-diff-output` (each must fail) and passing fixtures for the trusted wrapper grant and raw `git status`/`git ls-tree`/`git branch`, plus a look-alike wrapper path fixture that must fail, under `.github/scripts/fixtures/agent-grant-write-boundary/`
- [x] T008 [US1] Implement check 1 (Git, FR-001/003) in `.github/scripts/verify-agent-grant-write-boundary.py`: fail raw `git log`/`diff`/`show`, bare `Bash` and `Bash(git:*)` in repo-owned grants; accept only the trusted pristine wrapper path

### Implementation

- [x] T009 [US1] Add a reusable pristine-pipeline-copy step (read-only checkout path, `.wing-commander-pipeline/` aware for adopter repos, research D2) as a composite under `.github/actions/` or by reusing the existing board-loop step, one home only, and document it in `docs/reference.md`
- [x] T010 [P] [US1] Remove raw git read grants and pass the three git prefixes through `always-deny-tools` in `.github/workflows/clarify.yml`, `.github/workflows/plan.yml` and `.github/workflows/tasks.yml`, switching to the pristine wrapper grant where the stage uses git reads
- [x] T011 [P] [US1] Same change in `.github/workflows/implement.yml`, `.github/workflows/finalize.yml` and `.github/workflows/cleanup.yml`
- [x] T012 [P] [US1] Same change in `.github/workflows/rebase.yml`, `.github/workflows/board-loop.yml` write steps, `.github/workflows/intake.yml` and `.github/workflows/pr-conversation.yml` (git part only), and any other workflow the T002 list names
- [x] T013 [US1] Update prompts that name `git log`/`git diff` by hand to the wrapper form wherever the tooling statement does not render it automatically (grep `.github/` prompt files)
- [x] T014 [US1] Run `verify-agent-grant-write-boundary`, Gate 93 and the tool-args gates by name; fix any workflow-comment byte-compare gate the edits trip

**Checkpoint**: SC-001 holds on main; US1 deliverable alone closes #1466.

---

## Phase 4: User Story 2 - Label writes reach only the route that needs them (P1)

**Goal**: No act route or intake agent can create an issue or write a label; a deterministic step files and labels.

**Independent Test**: The gate fails `act-route-issue-create`, `act-route-pr-label` and `intake-root-label-grant` and passes the fixed workflows.

### Fixtures and gate checks

- [x] T015 [P] [US2] Add fixtures `act-route-issue-create` (also `gh api`, `gh issue edit` variants), `act-route-pr-label` (`gh pr edit`, label-capable `gh pr create`) and `intake-root-label-grant`, each must fail, under `.github/scripts/fixtures/agent-grant-write-boundary/`; add a passing fixture for a `gh pr create` grant paired with the label denies and one for a PR-label grant outside FR-006
- [x] T016 [US2] Implement checks 2 and 3 (act routes FR-004/006; `spec-request` on issues FR-006, ignoring PR-label grants) in `.github/scripts/verify-agent-grant-write-boundary.py`

### Implementation

- [x] T017 [US2] Create the deterministic filing composite `.github/actions/wing-commander-act-file-issue/action.yml` and its script under `.github/actions/_shared/` or `.github/scripts/` per data-model.md "Filing request": inputs route, title, body, label, kind, target; refuses an empty title or body; dedupes on same-run bot title; outputs `url`; the label is an input (research D1/D6)
- [x] T018 [US2] In `.github/workflows/pr-conversation.yml`, reduce the act grant: remove `gh issue create`, `gh issue edit`, `gh label create`, `gh api`, `gh pr edit`; confine `gh pr create` with the research D5 denies via `always-deny-tools`; fall back to removing it if the T015 pairing fixture cannot prove it label-free
- [x] T019 [US2] In `.github/workflows/pr-conversation.yml`, have the new-spec route agent write a draft title and body, add the post-agent step calling the T017 composite for the new-spec issue (label per research D1: follow main's label at implement time) and for the needs-permission PR's `permission-request` label, and replace the artifact-url recovery with the composite's `url` output
- [x] T020 [US2] Update the classifier prompt in `.github/workflows/pr-conversation.yml` (and any prompt file it reads) to name the act step's reduced tools and to route steps needing a removed command to `needs-permission` or `performed:false` with a reason (research D7)
- [x] T021 [P] [US2] Amend `specs/033-*/contracts/spinoff-routing.md`: issue creation and labels belong to the post-agent step, artifact-url comes from its output, "Performed" narrows to the reduced tools (contracts/contract-amendments.md)
- [x] T022 [US2] In `.github/workflows/intake.yml`, run the existing deterministic `spec:`/`stage:spec` labelling steps for root lifecycles too, remove `gh issue edit` and `gh label create` from the agent grant, and pass both through `always-deny-tools` on every intake run (research D8)
- [x] T023 [US2] Update docs naming the act agent's label and issue behaviour (grep `docs/` and `.github/` prompts for `gh issue create`, `spec-request`) so they match the new split
- [x] T024 [US2] Run `verify-agent-grant-write-boundary` and the pr-conversation, intake, spec-request and tool-args gates by name

**Checkpoint**: SC-003 holds; US2 deliverable alone closes #1488.

---

## Phase 5: User Story 3 - Root and subfolder lifecycles get the same write denies (P2)

**Goal**: The `.claude/`, `.git/` and `.wing-commander-pipeline/` Edit/Write denies render for every layout and every `no-write-paths`.

**Independent Test**: Rendering for a root lifecycle with empty or overridden `no-write-paths` still denies all three, once each.

- [x] T025 [P] [US3] Add fixture `root-overridden-no-write-paths` (must fail) and a passing fixture where the paths are present once, under `.github/scripts/fixtures/agent-grant-write-boundary/`
- [x] T026 [US3] Implement check 4 (root denies, FR-008) in `.github/scripts/verify-agent-grant-write-boundary.py`: render `wing-commander-tool-args` for an empty project with `no-write-paths` empty and omitting each path
- [x] T027 [US3] In `.github/actions/wing-commander-tool-args/action.yml`, always render the three `Edit(<normalized>**)`/`Write(<normalized>**)` denies and name them once in the write-paths statement, deduped on the normalized form (`normalize-write-path-prefix.sh`), for root and subfolder, including empty `no-write-paths` (FR-007)
- [x] T028 [US3] Update Gate 133's empty-`no-write-paths` fixtures in `.github/scripts/verify-write-boundary.py` and its fixture directory from "may write any path" to the three-path statement
- [x] T029 [P] [US3] Amend `specs/090-stage-write-boundary/contracts/write-boundary-mechanism.md` §2 and `specs/090-stage-write-boundary/contracts/write-boundary-gate.md` pass condition (b)
- [x] T030 [P] [US3] Amend `specs/114-subfolder-project-lifecycles/contracts/containment-and-trusted-checkout.md`: remove "Root lifecycles keep today's semantics" and record the broad-grant residual gap for git and gh prefixes
- [x] T031 [US3] Run `verify-write-boundary`, `verify-agent-grant-write-boundary` and the tooling-statement and tool-args gates by name

**Checkpoint**: SC-004 holds.

---

## Phase 6: Polish and cross-cutting

- [x] T032 Grep `.github/scripts/` for waiver registers citing #1466 or #1488 (`grep -rnE '"#N"|issue *= *\([^)]*\bN\b'`) and repoint any to the Maintenance backlog issue (`decided_by` hits stay)
- [x] T033 [P] Add the broad-grant residual gap note (bare `Bash`, `Bash(git:*)`, `Bash(gh:*)`) to the gate contract in `specs/146-agent-grant-write-boundary/contracts/agent-grant-boundary-gate.md` only if wording drifted during build, and to `docs/reference.md`
- [x] T034 Run the quickstart.md steps 1-4 locally and confirm every one of the six bypass fixtures fails the gate and the fixed workflows pass
- [x] T035 Check that no workflow comment edit broke a byte-compare gate, by running the gates for each changed workflow by name

---

## Phase 7: Maintainer follow-up

- [ ] T036 [maintainer] After merge, re-drive a pr-conversation new-spec route and a needs-permission route (`prove-after-merge`) and record that the post-agent step created and labelled the issue and PR
- [ ] T037 [maintainer] Close issues #1466 and #1488 once the gate is on main and no waiver register cites them

---

## Dependencies and Execution Order

- Phase 1 then Phase 2 (T003 blocks every `always-deny-tools` use; T005 blocks all gate checks).
- US1, US2 and US3 each depend only on Phase 2. US1 and US2 both edit `pr-conversation.yml` and `intake.yml`, so do US1 first for those files. US3's T027 edits the same action file as T003, so it follows T003.
- Within a story: fixtures, then gate check (fixtures fail), then implementation (fixtures' fixed-workflow run passes).
- Polish after all stories; maintainer follow-up last.

## Parallel Examples

- Phase 3: T007, then T010, T011, T012 in parallel (different workflow files).
- Phase 4: T015 and T021 in parallel with T017.
- Phase 5: T025, T029, T030 in parallel.

## Implementation Strategy

**MVP**: Phase 1, 2 and User Story 1 (closes #1466). Then US2 (closes #1488), then US3, then Polish. Each story ships as an independently testable increment; no story changes normal-path output except the narrower manual-step-permission performed set (SC-005).

## Notes

- The label for the new-spec route follows main at implement time (research D1).
- Keep the gate green by naming gates for changed files only; the full suite runs after the agent step.

## Review Gate Round 1 Findings

- [x] Review finding: implement always-deny-tools denies the git_read.py wrapper that default-allowed-tools grants

  Deny wins over the grant, so implement.cycle and implement.retry lose git log/diff/show; gate 200 does not notice

  - .github/workflows/implement.yml

  Detail: Lines ~1269 and ~2287; other stages deny git log/diff/show instead

- [x] Review finding: needs-permission recovery can label an unrelated bot PR with permission-request

  The recovery query no longer filters on permission-request, so the first bot PR created since leg start is labelled

  - .github/workflows/pr-conversation.yml

  Detail: gh pr list recovery step; the composite only checks open, bot-authored and created since leg start

- [x] Review finding: Gate 200 misses claude_args --allowedTools values that are single-quoted or unquoted

  grants() yields an empty allowed list for such steps, so raw git log or issue-write grants pass silently

  - .github/scripts/verify-agent-grant-write-boundary.py

  Detail: Regex matches double-quoted values only; the deny subtraction is an exact string match and ignores extra-allowed-tools

- [x] Review finding: Gate 200 prefix checks miss narrower gh api/gh issue grants and git --no-pager forms

  Whole-prefix equality does not flag Bash(gh api graphql:*), Bash(gh issue edit 5:*) or Bash(git --no-pager log:*)

  - .github/scripts/verify-agent-grant-write-boundary.py

- [x] Review finding: act-file-issue reuse check lists only 50 issues, compares timestamps as strings and swallows gh errors

  A failed or truncated lookup returns nothing, so a re-run files a duplicate spec-request issue

  - .github/actions/wing-commander-act-file-issue/action.yml

- [x] Review finding: intake root label step has dead PROJECT variable and trusts created-ref slug without checking the issue number

  A pushed branch from another lifecycle could be picked up, giving this issue the wrong spec: label and stage:spec

  - .github/workflows/intake.yml

  Detail: The step's if: requires project == '', so PROJECT is always empty

- [x] Review finding: Read the drafted issue step silences jq errors and gives a generic failure when the draft file is missing

  A missing or malformed act-drafted-content.json gives empty title and body, and the composite only warns; a multi-line title is silently truncated

  - .github/workflows/pr-conversation.yml

## Review Gate Round 2 Findings

- [x] Review finding: Act-file-issue duplicate check does not survive a job re-run (leg-start recomputed)

  Lookup counts only issues created at or after leg-start, which pr-conversation recomputes on each execution, so a re-run files a second identical issue.

  - .github/actions/wing-commander-act-file-issue/action.yml

  Detail: Anchor dedupe on a hidden body marker (PR number + item id) or the first attempt's leg-start.

- [x] Review finding: Gate 200 misses git log/diff/show grants with -C/-c options before the subcommand

  GIT_RAW skips only single-word options, so `Bash(git -C . diff:*)` or `git -c k=v log` passes the gate and permits --output writes under .git/.

  - .github/scripts/verify-agent-grant-write-boundary.py

  Detail: Accept -C/-c/--git-dir/--work-tree with arguments before the subcommand; add failing fixtures.

- [x] Review finding: Gate 200 label-write checks miss broader wildcard grants like Bash(gh issue:*)

  under() only matches exact or narrower command prefixes, so parent-group grants (gh issue, gh label, gh pr) that include label writes pass the gate.

  - .github/scripts/verify-agent-grant-write-boundary.py

  Detail: Also flag any proper parent prefix of a label-write command; add a fixture.

- [x] Review finding: gh label create --force without color/description can reset canonical label styling

  The create step overwrites an existing label's colour and description and swallows real creation errors.

  - .github/actions/wing-commander-act-file-issue/action.yml

- [x] Review finding: pr-label branch compares createdAt to leg-start as raw strings, unlike the issue branch

  String comparison breaks if leg-start has fractional seconds or an offset; the issue branch converts to epoch.

  - .github/actions/wing-commander-act-file-issue/action.yml

- [x] Review finding: Filing step trusts agent-writable act-drafted-content.json as issue title/body source

  The act agent has Write and can rewrite the drafted file before the deterministic filing step reads it.

  - .github/workflows/pr-conversation.yml

- [x] Review finding: gh pr create label denies are prefix globs and miss -lLABEL glued form

  Deny patterns do not cover every spelling, so the agent could open a PR already labelled.

  - .github/workflows/pr-conversation.yml

- [x] Review finding: Intake root-lifecycle labelling silently skipped when created-ref slug is empty

  If the agent created the spec but branch lookup found nothing, the issue gets no spec:/stage:spec labels and the run stays green.

  - .github/workflows/intake.yml

  Detail: Add a loud failure when specified is true and the label step did not run.

## Review Gate Round 3 Findings

- [ ] Review finding: rebase.yml prompts still tell agent to run denied `git diff --name-only --diff-filter=U`

  Grants swapped to git_read.py and raw git diff denied, but the rebase/merge prompts (lines 972, 986) still instruct raw git diff, so the agent cannot list conflicted files.

  - .github/workflows/rebase.yml

  Detail: always-deny-tools denies Bash(git diff:*) at lines 918/934 while prompt lines 972 and 986 still instruct it.

- [ ] Review finding: new-spec reply/outstanding steps prefer agent-reported artifact-url over the deterministically filed URL

  `steps.act-result.outputs.artifact-url || steps.spinoff-issue.outputs.url` lets an agent-supplied URL override the trusted filed issue URL, so consumers can disagree with the Roadmap step.

  - .github/workflows/pr-conversation.yml

  Detail: Lines 2953 and 3020; Roadmap step uses spinoff-issue.url only.

- [ ] Review finding: act-file-issue dedupe marker uses run_id only, so a second filing in the same run is treated as already filed

  The existing-issue lookup matches only the body marker keyed on run_id, ignoring the title, so distinct issues filed in one run collapse into the first.

  - .github/actions/wing-commander-act-file-issue/action.yml

- [ ] Review finding: needs-permission recovery reads expected PR title from agent-writable act-drafted-content.json

  The agent holds Write and can rewrite the file, so recovery can match and label an unrelated bot PR permission-request.

  - .github/workflows/pr-conversation.yml

  Detail: The new-spec step already reads the trusted steps.leg.outputs.drafted-content instead.

- [ ] Review finding: gh pr create label deny globs match title/body text and miss other spellings

  Patterns `gh pr create*-l *` and `*-l?*` match any command containing those characters, including in quoted titles, and cannot enumerate every label flag spelling.

  - .github/workflows/pr-conversation.yml

- [ ] Review finding: Gate 200 ignores allowed-tools-override and ${{ extra-allowed-tools entries

  A caller can pass a raw git log or label-write grant through those inputs and the gate sees no violation.

  - .github/scripts/verify-agent-grant-write-boundary.py

- [ ] Review finding: intake root-lifecycle labelling runs even when the agent failed or reported specified != true

  The labelling step only requires a found branch and not-cancelled, so a partial agent run still moves the lifecycle to stage:spec.

  - .github/workflows/intake.yml

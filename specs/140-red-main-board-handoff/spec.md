# Feature Specification: Hand a red default branch to the board loop at once

**Feature Branch**: `140-red-main-board-handoff`

**Created**: 2026-12-03

**Status**: Draft

**Input**: User description: "When the gate suite is red on the default branch, hand it to the board loop at once, at the front of its queue" (lifecycle issue #1450)

## Context

The full gate suite is checked on every pull request, but each pull request is checked against the default branch as it was when its checks ran. Two pull requests that are each green can therefore combine into a default branch that is red, and today nothing says so until an unrelated pull request fails. On 2026-12-01 a reviewed, green pull request (#1352), 40 commits behind, failed a gate as soon as the default branch was merged into it.

A separate Maintenance-backlog fix makes the suite run, report-only, on every push to the default branch and on the daily schedule. This feature is what happens when one of those default-branch runs is red: the failure is confirmed, handed to the board loop as one item, and worked first.

### Decided by the owner (2026-12-02)

- **Fix forward only.** Nothing in this feature reverts a merge. The item names the suspect merge so that a person or a session can revert it when that is the better call.
- **A red default branch goes to the front of the queue**, and the fix starts from the failing run itself rather than waiting for the next scheduled pass.
- **The failing run dispatches the board loop; it does not fix anything itself.** The gate-suite workflow gains no agent and no write credential of its own. Triage, review and merge logic stays in the board loop, its one home.

## Clarifications

### Session 2026-12-04

- Q: Should the re-run be skipped when the first failure is plainly a gate's own failure rather than a transport fault? → A: No. Always re-run once, whatever the failure (FR-001).
- Q: What happens to a later confirmed-red run that fails a gate whose item is still open? → A: It adds its run link and any new suspect merges to the open item (FR-012).
- Q: How is a fix that edits the failing gate's own script, fixtures or waiver treated? → A: It is opened and reviewed, then held under the loop's existing hold for a person to merge (FR-013).
- Q: When the board loop has an item mid-flight across runs, does the red-default-branch item wait or take over at once? → A: It waits. It is the first fresh item once the in-flight item finishes or is held, keeping constitution Principle X's one item at a time and the spec 061 `select()` contract (FR-010, US3-2, SC-002).
- Q: Does a red-default-branch item wait while an implement cycle is in flight (board-loop entry gate 2), or bypass that stand-down? → A: It waits. The dispatched run stands down as today, and the item is taken first by the first board-loop run after the cycle ends; SC-002's 5-minute target applies only when no implement cycle is in flight (FR-010, SC-002).
- Q: When the default branch is green again before the loop takes the item, how is it closed? → A: On a new deterministic close ground: the latest default-branch suite run is green for every gate the item names, read by code, recorded as a named triage change (FR-011, Assumptions).
- Q: Is there one open red-default-branch item at a time, or one per broken gate? → A: One open red-default-branch item at a time. Every later confirmed-red run updates it, adding any new failing gates, its run link and any new suspect merges (FR-012, SC-004).
- Q: Is a red `workflow_dispatch` suite run on the default branch handled like a push or scheduled run? → A: Yes. It is added to FR-001's trigger list; a red dispatch on the default branch is the same evidence as a red push run (FR-001).
- Q: Should FR-013's hold also cover a fix that deletes, skips (`if:`) or softens (`continue-on-error:`, changed arguments) the failing gate's step in the suite workflow? → A: Yes. FR-013 and SC-005 cover any change that deletes, skips or softens that step, as well as the gate's script, fixtures and waiver entry: removing or skipping the step is the cheapest way to weaken a gate (FR-013, US4, SC-005).
- Q: When the open red-default-branch item is held (`board:stalled`), what does a later confirmed-red run that fails a gate the item does not name do? → A: It updates the held item as FR-012 says and keeps it held for a person, stating in the update and in its run summary that the item is held (FR-012, FR-014).
- Q: When a confirmed-red run's failed jobs failed only in steps that are not registry gates (checkout, setup, install), what does the item name, and how does FR-011's close-on-green treat it? → A: The item names each failed step (job and step name) as one of its gates, so FR-011's close-on-green requires that step to be green on the latest default-branch suite run. FR-011 can then never close an item that names nothing, and the breakage still reaches the board (FR-005, FR-011, Edge Cases).
- Q: When a later confirmed-red run updates the open red-default-branch item (FR-012) instead of filing one, must it also dispatch a board-loop run? → A: Yes, unless the item is held (`board:stalled`). Every confirmed-red run that updates an open, unheld item dispatches a board-loop run, as a run that files one does; a held item is excluded from selection, so no dispatch is made for it (FR-007, FR-012, US3-1, SC-002).
- Fold (spec review round 5): FR-010's last sentence, SC-002 and US3-3 now say the red-default-branch item is taken first by the first board-loop run after an implement cycle ends **unless a board-loop item was already in flight, which resumes first** (spec 061 `select()`); the red item is then the next item taken. This removes their contradiction with FR-010's no-interrupt rule and US3-2 (FR-010, SC-002, US3-3).

## User Scenarios & Testing *(mandatory)*

### User Story 1 - A confirmed red default branch becomes one board item, worked first (Priority: P1)

The owner merges two pull requests that are each green. Together they break a gate on the default branch. The suite's run on the default branch goes red, its failed jobs are re-run once and go red again. The run then files one board item that names the failing gate, links the run, and names the merge that came before it, and it dispatches the board loop straight away. The board loop takes that item before any ordinary backlog line, triages it against the current default branch, opens a fix pull request, reviews it, and merges it under its existing conditions. The owner learns about the breakage from the item, not from an unrelated pull request failing days later.

**Why this priority**: This is the whole feature. Without it, a red default branch stays silent until it surprises someone.

**Independent Test**: Put a deliberately failing gate on a test branch that the suite treats as the default branch (or replay a recorded red run). Confirm that exactly one item is filed with the gate name, run link and suspect merge, that a board-loop run is dispatched by the failing run, and that this run selects that item ahead of an eligible backlog line.

**Acceptance Scenarios**:

1. **Given** a default-branch suite run that fails and whose re-run of the failed jobs also fails, **When** the second failure is recorded, **Then** exactly one board item is filed carrying the failing gate or gates, a link to the run, and the suspect merge, and a board-loop run is dispatched from that run.
2. **Given** a filed red-default-branch item and at least one eligible ordinary backlog line or issue, **When** the board loop selects its next item, **Then** it selects the red-default-branch item first.
3. **Given** the board loop has selected the red-default-branch item, **When** it works it, **Then** it uses the same triage, route, fix, review, merge and prove steps, backstop and kill switches as any other item, and never reverts a merge.
4. **Given** the suite workflow's red path, **When** it files and dispatches, **Then** it does so without an agent step and without any credential beyond what filing one item and dispatching one run need.

---

### User Story 2 - A transport failure does not start a fix attempt (Priority: P1)

A default-branch suite run goes red because a download did not arrive, a runner was lost, or another transient fault hit it. The failed jobs are re-run once and pass. Nothing is filed and the board loop is not dispatched.

**Why this priority**: Without this, every flaky download costs one agent run and one usage-window slice, shared with the owner's own sessions.

**Independent Test**: Simulate a first-attempt failure that passes on re-run and confirm that no item is filed and no dispatch is made.

**Acceptance Scenarios**:

1. **Given** a default-branch suite run whose first attempt fails, **When** the failed jobs are re-run once and pass, **Then** no item is filed and no board-loop run is dispatched.
2. **Given** a default-branch suite run, **When** its first attempt fails, **Then** the failed jobs are re-run at most once by this feature, never more.

---

### User Story 3 - Repeated red runs do not flood the board (Priority: P2)

The default branch stays red for several pushes while a fix is in progress. Each push re-runs the suite and each run is red twice. The board shows one open red-default-branch item, not one per push or per gate.

**Why this priority**: The board loop works one item at a time. Duplicate items for one breakage would waste runs and bury other work.

**Independent Test**: Produce two confirmed-red runs while the first item is still open — one failing the same gate, one failing that gate plus a new one — and confirm the board holds exactly one open red-default-branch item, which now names both gates and both run links.

**Acceptance Scenarios**:

1. **Given** an open red-default-branch item, **When** a later confirmed-red run fails the same gate or gates, a mix of covered and new gates, or only new gates, **Then** no second red-default-branch item is opened; the later run adds any new failing gates, its run link and any new suspect merges to the open item (FR-012), and, unless the item is held (`board:stalled`), dispatches a board-loop run (FR-007).
2. **Given** a board-loop item already in flight (mid-flight across runs) when a dispatch arrives, **When** that item finishes or is held, **Then** the red-default-branch item is the first fresh item after the item already in flight, and the in-flight item is not interrupted (FR-010).
3. **Given** an implement cycle in flight when a dispatch arrives, **When** the dispatched board-loop run starts, **Then** it stands down as today, and the red-default-branch item is taken first by the first board-loop run after the cycle ends, unless a board-loop item was already in flight, which resumes first (spec 061 `select()`); the red-default-branch item is then the next item taken (FR-010).

---

### User Story 4 - A fix that weakens the failing gate is not merged without a person (Priority: P2)

The cheapest way to turn a gate green is to weaken it. When the board loop's fix for a red-default-branch item edits the failing gate's own script, fixtures or waiver register, or deletes, skips or softens the failing gate's step in the suite workflow, the fix is not merged automatically.

**Why this priority**: It protects the meaning of a green check (constitution VIII) at the exact moment the loop is under pressure to produce one.

**Independent Test**: Give the loop a red-default-branch item whose only available fix edits the failing gate's script, and confirm the fix pull request is held for a person rather than merged.

**Acceptance Scenarios**:

1. **Given** a fix pull request for a red-default-branch item that changes the failing gate's own script, fixtures or waiver register, **When** the loop's merge step evaluates it, **Then** the fix pull request is still reviewed, and is held for a person to merge under the loop's existing hold rather than merged automatically (FR-013).
2. **Given** a fix pull request for a red-default-branch item that deletes the failing gate's step from the suite workflow, adds or changes an `if:` that skips it, adds `continue-on-error:` to it, or changes its arguments, **When** the loop's merge step evaluates it, **Then** the fix pull request is still reviewed, and is held for a person to merge rather than merged automatically (FR-013).

---

### Edge Cases

- **Several merges land between two suite runs.** "The merge that came before it" is ambiguous. By default the item names the merge at the head of the red run as the suspect and also lists every merge since the default branch's last green suite run, so a person can bisect.
- **No earlier green run is recorded** (for example the first run after report-only mode is turned on). The item names the head merge and says no earlier green run was found.
- **The run is cancelled** (superseded by a newer push, or cancelled by hand). A cancelled run is neither red nor green: nothing is re-run, filed or dispatched.
- **The default branch goes green again before the board loop takes the item** (another merge fixed it). Triage closes the item on a deterministic ground: the latest default-branch suite run is green for every gate the item names, read by code, not by a model. The close cites that run (FR-011).
- **The board loop's kill switch is set, or its auto-merge switch is off.** The item is still filed and the dispatch is still made. The loop then behaves as those switches say: paused, or fixing and reviewing without merging.
- **The re-run itself cannot start** (for example an API refusal). The run reports that it could not confirm the failure, and does not file or dispatch on a single unconfirmed red.
- **The fix pull request edits a workflow file** while the loop is not set to push workflow files. The item is held for a maintainer under the loop's existing workflow-push hold, unchanged by this feature.
- **The failing gate is not one gate** (several gates fail together). One item names every failing gate from that run.
- **The re-run fails only in steps that are not registry gates** (checkout, setup, install). The item names each failed step by job and step name as one of its gates, so the breakage still reaches the board, and FR-011 closes the item only once those steps are green on the latest default-branch suite run (FR-005, FR-011).
- **A later red run fails a different gate while the item is open.** The open item gains the new gate; no second item is opened (FR-012). It is closed only when the latest default-branch suite run is green for every gate it names (FR-011).
- **A later red run arrives while the open item is held for a person** (`board:stalled`). The run updates the held item as FR-012 says and leaves it held; the update and the run summary both say that the item is held. It dispatches no board-loop run, since a held item is excluded from selection (FR-007, FR-012, FR-014).
- **The board loop has an item mid-flight, or an implement cycle is in flight, when the dispatch arrives.** The red-default-branch item waits; an item already in flight resumes first, and the red-default-branch item is the next item taken (FR-010).

## Requirements *(mandatory)*

### Functional Requirements

**Confirming the failure**

- **FR-001**: When a gate-suite run on the default branch (a push to it, the daily schedule, or a `workflow_dispatch` run on it) ends with one or more failed jobs, the system MUST re-run the failed jobs once before treating the default branch as red. Every first failure is re-run, whatever its kind: the system MUST NOT skip the re-run because the failure looks like a gate's own failure rather than a transport fault (owner answer, 2026-12-04).
- **FR-002**: The system MUST NOT re-run any default-branch suite run more than once for this feature.
- **FR-003**: A run whose failed jobs pass on that re-run MUST NOT file an item or dispatch the board loop.
- **FR-004**: A cancelled run, or a run on any branch other than the default branch (including every pull-request run), MUST NOT be re-run, file an item or dispatch the board loop through this feature.

**Handing it to the board loop**

- **FR-005**: When a default-branch suite run is red on both its first attempt and its re-run, the system MUST file one board item for the board loop carrying: every gate that failed on the re-run, a link to the run, the suspect merge (FR-006), and a statement that the fix is forward-only. A failed step on the re-run that is not a registry gate (for example checkout, setup or install) MUST be named as one of the item's gates by its job and step name, so that every failure on the re-run is named and the item never names nothing (owner answer, 2026-12-04).
- **FR-006**: The suspect merge MUST be the merge at the head of the red run. When one or more merges landed since the default branch's last green suite run, the item MUST also list each of them. When no earlier green run is found, the item MUST say so.
- **FR-007**: Having filed the item, or updated an open one that is not held (FR-012), the same run MUST dispatch a board-loop run immediately, rather than leave the item for the next scheduled pass. A run that updates an item held for a person (`board:stalled`) MUST NOT dispatch one, since a held item is excluded from selection (owner answer, 2026-12-04).
- **FR-008**: The suite workflow MUST NOT gain an agent step, and the red path MUST hold no write credential beyond what filing or updating that one item and dispatching one board-loop run need. The decision to re-run, file and dispatch MUST be made by deterministic code (constitution IX), not by a model.
- **FR-009**: The filed item MUST enter the board loop through an authorization it already accepts (constitution V, X): a filing the pipeline makes under a label only it applies. It MUST NOT be a Maintenance backlog line, which constitution X takes only while `WING_COMMANDER_BOARD_BACKLOG_LINES` is on and only when no eligible issue is waiting. It MUST NOT require a new kind of entry that the loop's authorization rules do not already name.

**Working it first**

- **FR-010**: When the board loop selects its next item and an open red-default-branch item is eligible, it MUST select that item as the first fresh item after any item already in flight: ahead of every ordinary backlog line and every other eligible fresh issue. An item already in flight (mid-flight across runs) MUST NOT be interrupted; the red-default-branch item waits until that item finishes or is held, keeping constitution Principle X's one item at a time and the in-flight-first rule of the spec 061 `select()` contract. This ranking is the one addition placed in front of that contract's oldest-first fallback, and `specs/061-marker-owned-in-flight/contracts/in-flight-detection.md` is updated to name it. When an implement cycle is in flight, the dispatched board-loop run MUST stand down as it does today (board-loop entry gate 2); the item MUST then be taken first by the first board-loop run after the cycle ends, unless a board-loop item was already in flight, which resumes first (spec 061 `select()`); the red-default-branch item is then the next item taken (owner answer, 2026-12-04).
- **FR-011**: The board loop MUST work a red-default-branch item through the same triage, route, fix, review, merge and prove steps, size-and-path backstop and kill switches as any other item, triaging against the current default branch. It MUST use the same merge conditions as any other item, with one exception only: FR-013's gate-weakening hold. It MUST NOT revert a merge for this item. Triage gains one named change for this item: it MUST close the item, citing the run, when the latest default-branch suite run is green for every gate the item names — including a failed non-gate step named as a gate under FR-005, which must itself be green on that run — a check made by deterministic code (constitution IX), not by a model (owner answer, 2026-12-04). Since the item always names at least one gate (FR-005), this close ground can never close an item that names nothing. It is a third close ground beside the two that the live triage contract `specs/057-autonomous-board-loop/contracts/triage.md` allows today, and that contract is updated to name it, as FR-010 names the spec 061 contract update.
- **FR-012**: There MUST be at most one open red-default-branch item at a time. While it is open, a later confirmed-red run MUST NOT open a second one, whichever gates it fails. Instead it MUST update the open item, adding any failing gates the item does not already name, its run link, and any suspect merges the item does not already list (owner answer, 2026-12-04), and then dispatch a board-loop run (FR-007). When the open item is held for a person (`board:stalled`), the run MUST still update it this way and MUST leave it held, not release it, stating in the update and in its run summary that the item is held, and MUST NOT dispatch a board-loop run (answer, 2026-12-04).
- **FR-013**: A fix pull request for a red-default-branch item that changes the failing gate's own script, its fixtures, or a waiver register entry for that gate, or that deletes the failing gate's step from the suite workflow, skips it (an added or changed `if:`), or softens it (an added `continue-on-error:` or changed arguments), MUST NOT be merged by the board loop without a person. The loop MUST still open and review such a fix, then hold it for a person to merge under the loop's existing hold (`board:stalled`) rather than merge it (owner answer, 2026-12-04).

**Reporting**

- **FR-014**: Every red-default-branch run that files an item, updates an open one (FR-012), or declines to file (re-run passed, re-run could not start) MUST state in its own run summary which of those happened and why, and, when it updated an item that is held for a person, that the item is held (FR-012).
- **FR-015**: Every decision this feature adds — re-run, file, update, dispatch, select-first, close-on-green, hold — MUST have a checked-in fixture that exercises its failure branch (constitution VIII).
- **FR-016**: The repository's reference documentation MUST list the new behaviour, its trigger, and any switch it adds, as `docs/reference.md` requires of a new loop or default.

### Key Entities

- **Red-default-branch item**: the one open board item filed when a default-branch suite run is red twice, and updated by every later confirmed-red run while it is open. Carries the failing gate or gates (a failed step that is not a registry gate is named by job and step name), the run links, the suspect merge and the merges since the last green run, and a forward-only note. Ranked as the first fresh item after any item already in flight. Closed when the latest default-branch suite run is green for every gate it names.
- **Suspect merge**: the merge at the head of the red run, plus the list of merges since the last green default-branch suite run.
- **Confirmed red run**: a default-branch suite run whose first attempt and single re-run both fail.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: A gate broken on the default branch is reported on the board within one suite run of the merge that broke it (the failing run plus its one re-run), not when an unrelated pull request next fails.
- **SC-002**: A board-loop run starts on a confirmed-red default branch within 5 minutes of the re-run's failure when no board-loop item and no implement cycle is in flight and the red-default-branch item is not held — whether that run filed the item or updated an open one. When a board-loop item is in flight, the red-default-branch item is the first fresh item after it; when an implement cycle is in flight, it is taken first by the first board-loop run after the cycle ends, unless a board-loop item was already in flight, which resumes first (spec 061 `select()`); the red-default-branch item is then the next item taken.
- **SC-003**: A first-attempt failure that passes on re-run starts no agent run: zero items filed, zero board-loop dispatches.
- **SC-004**: At most one red-default-branch item is open at any time, however many red default-branch runs follow, and whichever gates they fail, before it is fixed; each confirmed-red run is reflected in it as the one item FR-005 files or FR-012 updates.
- **SC-005**: No red-default-branch fix that edits the failing gate's own script, fixtures or waiver entry, or deletes, skips or softens the failing gate's step in the suite workflow, is merged without a person, across every recorded instance.
- **SC-006**: No merge is reverted by the pipeline as a result of this feature.

## Assumptions

- The Maintenance-backlog fix that makes the suite run report-only on pushes to the default branch and on the daily schedule has landed or lands first; this feature depends on those runs existing.
- The board loop's existing item selection, triage, review, merge conditions, backstop, workflow-push hold and kill switches are reused unchanged, apart from ranking this item as the first fresh item (FR-010), the hold FR-013 adds, and one named triage change: closing the item when the latest default-branch suite run is green for every gate it names, read by code (FR-011). Triage otherwise keeps handing an item it cannot settle to a person under `board:stalled` as today.
- The board loop's implement-cycle stand-down (entry gate 2) and its one-item-at-a-time rule are unchanged; a red-default-branch item waits behind both (FR-010).
- A `workflow_dispatch` suite run on the default branch counts as the same evidence as a push or scheduled run (FR-001).
- "The merge that came before it" is read as FR-006 states (head merge, plus every merge since the last green run), since several merges can land between two suite runs.
- Whether a release should refuse while the default branch's latest suite run is red is deferred until there are a few weeks of data on how often red is real; it is out of scope here.
- This feature is an early exercise of the board loop merging its own fix pull request, and possibly one that edits a workflow file; both remain under the existing `WING_COMMANDER_BOARD_AUTO_MERGE` and workflow-push settings, which this feature does not change.
- Out of scope: reverting merges automatically, and a merge queue.

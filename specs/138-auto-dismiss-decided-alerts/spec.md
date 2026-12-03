# Feature Specification: Dismiss owner-decided code-scanning alert classes automatically

**Feature Branch**: `138-auto-dismiss-decided-alerts`

**Created**: 2026-12-01

**Status**: Draft

**Input**: User description: "Dismiss owner-decided code-scanning alert classes automatically, re-proving the reason each time" (issue #1424)

**Layer**: Consuming instrument (Principle VII). This feature is one of this repository's own workflows operating on this repository's own code-scanning alerts. It adds nothing to the published `workflow_call` stage surface.

## Context

Some code-scanning alerts belong to a class the owner has already decided:
the same rule, dismissed for the same reason each time, where the reason is
a fact about this repository that an existing gate already proves. Each new
alert of such a class still turns a pull request's code-scanning check red
and waits for the owner to dismiss it by hand. Sessions cannot do it for the
owner, because their GitHub access does not reach the code-scanning alert
API.

The owner chose this approach on 2026-12-01 over two others. Turning the
query off would go silent if the reason ever stopped holding and would leave
no dismissal trail. Running the same script by hand would not be automatic.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - A decided alert is dismissed while its reason still holds (Priority: P1)

A pull request or a push to main raises a code-scanning alert whose rule the
owner has already decided. The dismissal workflow's next run (its daily
run, or a dispatch when a pull request's code-scanning check is red) finds
the rule in the register, and runs that class's precondition, which
passes. The workflow then dismisses the alert with the registered reason and
note. The owner never has to touch it, and the alert carries an ordinary
dismissal record that anyone can read and reopen.

**Why this priority**: This is the whole value of the feature: one owner
decision per class instead of one per alert.

**Independent Test**: Register one class whose precondition passes on
current main, raise (or have open) an alert of that rule, and run the
workflow. The alert ends dismissed with exactly the registered reason and
note, and the run summary lists it as dismissed.

**Acceptance Scenarios**:

1. **Given** an open alert whose rule is in the register and whose precondition passes, **When** the workflow runs, **Then** the alert is dismissed with the registered dismissal reason and note, and the run summary lists the alert, its rule and the outcome.
2. **Given** an alert the workflow dismissed, **When** a maintainer reopens it, **Then** it is open again with its dismissal history intact. The workflow does not hide or delete history.
3. **Given** several open alerts of the same registered rule, **When** the workflow runs, **Then** the precondition is evaluated for that run and every alert of the rule gets the same outcome, except an alert a maintainer reopened after this workflow dismissed it, which stays open (FR-011a).

---

### User Story 2 - The workflow refuses to dismiss once the reason stops holding (Priority: P1)

A class was decided because some fact about the repository was true, and an
existing gate proves that fact. Later a change makes the fact false, so the
precondition fails. A new alert of that rule appears. The workflow leaves it
open and says in the run summary that the precondition failed for that rule.
The owner learns the day the reason stops holding, instead of the dismissal
quietly continuing.

**Why this priority**: This is what makes automatic dismissal safer than
turning the query off. Without it the feature is a silent suppression.

**Independent Test**: Register a class whose precondition is made to fail
(for example against a fixture that breaks the proven fact). Run the
workflow with an open alert of that rule. The alert stays open, the summary
names the rule and the failed precondition, and the run's result makes the
failure visible rather than reporting a clean pass.

**Acceptance Scenarios**:

1. **Given** an open alert whose rule is registered and whose precondition fails, **When** the workflow runs, **Then** the alert stays open and the run summary names the rule, the alert and the failing precondition.
2. **Given** a precondition that cannot run at all (missing script, crash, timeout), **When** the workflow runs, **Then** that is treated as a failed precondition: nothing is dismissed for that rule, and the summary says the precondition could not be evaluated.
3. **Given** a precondition that fails, **When** the run finishes, **Then** the failure is visible on the run itself (not only in summary text), so it surfaces where the owner already looks for red runs.

---

### User Story 3 - Alerts outside the register are never touched (Priority: P1)

Alerts whose rule the owner has not decided keep the current behaviour
exactly: they stay open, red, and waiting for the owner.

**Why this priority**: This is the safety bound. Any dismissal outside the
register would be the workflow making the owner's decision for them.

**Independent Test**: With open alerts of both registered and unregistered
rules, run the workflow. Only registered-rule alerts change state; every
other alert's state, reason and note are unchanged.

**Acceptance Scenarios**:

1. **Given** an open alert whose rule is not in the register, **When** the workflow runs, **Then** the alert's state is unchanged and the workflow makes no write to it.
2. **Given** an alert that is already dismissed or fixed, **When** the workflow runs, **Then** it is not modified, whether or not its rule is registered.
3. **Given** an alert that a maintainer reopened after the workflow dismissed it, **When** the workflow runs again, **Then** the workflow does not dismiss it again. A maintainer's reopen is sticky, and the run summary lists the alert as reopened by a maintainer.

---

### User Story 4 - The owner adds a new decided class (Priority: P2)

The owner decides that a new rule should be dismissed for a stated reason,
and that an existing gate proves the reason. A register entry naming the
rule, the precondition, the dismissal reason and the note is added. From
then on alerts of that rule are handled as in Stories 1 and 2.

**Why this priority**: The register starts with whatever classes motivated
the feature. Growing it is less frequent, but it must be governed.

**Independent Test**: Add an entry to the checked-in register file on the
owner's word. Confirm it takes effect on the next run, and confirm that a
pull request touching the register file is refused by both the board loop's
merge and the lifecycle review gate's auto-merge.

**Acceptance Scenarios**:

1. **Given** a proposed register entry, **When** it is added, **Then** it takes effect only on the owner's word (FR-011): the board loop's merge and the lifecycle review gate's auto-merge both refuse any pull request that touches the register file, and the owner merges it.
2. **Given** a register entry that is malformed (missing rule id, precondition, reason or note, or a reason that is not a valid dismissal reason), **When** the workflow runs, **Then** it dismisses nothing for that entry and reports the malformed entry in the run summary as a failure.

---

### Edge Cases

- Two register entries name the same rule: the register is invalid. The workflow dismisses nothing for that rule and reports it.
- An alert is dismissed by a maintainer while the workflow is running: the workflow does not overwrite a dismissal it did not make.
- The code-scanning alert listing fails or returns partial data (API error, pagination failure, rate limit): the run fails visibly and does not report "nothing to dismiss".
- The register is empty: the run succeeds, dismisses nothing and says so.
- The dismissal write is refused (permission, API error): the alert stays open and the run fails visibly, naming the alert.
- The verdicts file the `preconditions` job hands the `dismiss` job is missing, unreadable, malformed, or computed from another version of the register or another commit of main: every entry is unevaluable, nothing is dismissed and the run fails visibly (FR-005, FR-009).
- An alert on a pull request's head that has not merged: the precondition is evaluated against main, never against the pull request's code (see FR-009). The alert is dismissed only when main proves the reason.
- A precondition passes on main but the pull request itself breaks the proven fact: the pull request's own gate run for that fact goes red on the pull request, independently of this feature.
- The register file cannot be read: the run fails visibly and dismisses nothing.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: The system MUST keep a register of decided alert classes. Each entry names exactly one code-scanning rule id, a precondition that must pass, a dismissal reason from the set the code-scanning service accepts, and a dismissal note.
- **FR-002**: The system MUST run on a recurring daily schedule and on manual dispatch, and on no other trigger (owner decision, 2026-12-02). This repository uses GitHub's default code-scanning setup, which has no workflow file, so the system does not follow the analysis: a session or the owner dispatches it when a pull request's code-scanning check is red, and the daily run catches every other alert. A dispatch from any branch other than the default branch MUST end in a one-line error before the script step and dismiss nothing (owner decision, 2026-12-02), through the repository's shared default-branch refusal (the `wing-commander-watch-guard` composite) rather than a skipped job, which would leave no message.
- **FR-003**: On each run the system MUST read every open code-scanning alert of this repository. A listing that fails or is incomplete MUST fail the run visibly rather than be read as "no alerts".
- **FR-004**: For each open alert whose rule is in the register, the system MUST run that entry's precondition, and dismiss the alert with the registered reason and note only when the precondition passes in that same run.
- **FR-005**: When a precondition fails, or cannot be evaluated, the system MUST leave every alert of that rule open. It MUST name the rule, the alerts and the precondition outcome in the run summary, and MUST make the run's result visibly unsuccessful.
- **FR-006**: The system MUST NOT write to any alert whose rule is not in the register, and MUST NOT modify an alert that is not open.
- **FR-007**: Every dismissal MUST be an ordinary dismissal record on the alert, reversible by reopening the alert, with the registered note identifying it as made by this workflow under a named register entry.
- **FR-008**: The decision about whether to dismiss MUST be made by deterministic code reading the register and the precondition's exit status (Principle IX). No agent or model invocation decides a dismissal.
- **FR-009**: The workflow MUST run in two jobs that each check out main only and never check out, build or execute pull-request code (owner decision, 2026-12-03). Preconditions run against main, in a `preconditions` job that holds `contents: read` and no credential: no token, secret or id-token in any environment, and no deployment environment. It hands its verdicts to a `dismiss` job as data (a file tied to the register's content), never as anything that job executes. The `dismiss` job, and only that job, is granted `security-events: write`; it runs no register command, and it dismisses with the workflow's own token, not the pipeline's GitHub App (owner decision, 2026-12-01). It holds `contents: read` and `security-events: write` and no other permission (owner decision, 2026-12-02), and it runs only after the `preconditions` job succeeded.
- **FR-010**: The register MUST live in a checked-in file in this repository, so every entry is reviewable in a pull request (owner decision, 2026-12-01). Because the file is public, each entry's dismissal note MUST state only a fact about this repository that the entry's precondition proves, and nothing else about the alert.
- **FR-011**: A new register entry takes effect only on the owner's word, as for a rules file: no session or board-loop merge may add a class (owner decision, 2026-12-01). A change to the register file is governed like a change to the rules agents run under. This is enforced deterministically (owner decision, 2026-12-01): the board loop's merge and the lifecycle review gate's auto-merge both refuse any pull request that touches the register file, as the board loop's merge already does for the constitution (the lifecycle review gate's merge had no path refusal before the prerequisite feature of FR-011e; #1454 added one, read with the board loop's from `.github/scripts/wc_decided_alert_register.py`, which holds the register path, the rename rule and the whole-file-list rule), and CLAUDE.md lists the register file under "Ask first". The refusal binds the lifecycle auto-merge of this feature's own final PR as well, so that PR waits for the owner to merge it.
- **FR-011c**: The register-path refusal in both merge paths (board-loop merge and lifecycle review gate auto-merge), together with the CLAUDE.md "Ask first" line for the register file, MUST land in a separate pull request that the owner merges before this feature's final PR (owner decision, 2026-12-01). Because the lifecycle review gate runs from the default branch, that order is what holds this feature's own final PR: the refusal is already on the default branch when the final PR, which creates the register file, reaches the gate. The final PR creates the register file and does not itself add the refusal.
- **FR-011d**: Constitution Principle X MUST be amended to name the register-path refusal as a lifecycle-merge condition, in a separate pull request the owner merges before this feature's final PR (owner decision, 2026-12-01), following spec 119. The lifecycle review gate's merge check that reads Principle X from the default branch at merge time ships in the FR-011c refusal pull request (owner decision, 2026-12-01). Its purpose is parity with spec 119: no lifecycle auto-merge enforces the register refusal until Principle X names it. Delivered: constitution 3.1.0 (#1451) carries the clause "does not touch the decided-alert register" in Principle X's lifecycle-merge list, and the gate's tenth condition, `principle_x_names_register` (#1454), refuses while Principle X's own section does not carry that clause; the register refusal itself is the ninth, `decided_alert_register_untouched`.
- **FR-011b**: Each refusal in FR-011 (board-loop merge, lifecycle review gate auto-merge) MUST be exercised by a checked-in fixture: a pull request touching the register file is refused by each path, and one not touching it is not refused on that account. These fixtures ship in the FR-011c refusal pull request (owner decision, 2026-12-01).
- **FR-011e**: The prerequisites (the register-path refusal in both merge paths, the CLAUDE.md "Ask first" line, the Principle X check, FR-011b's fixtures, and the Principle X amendment) are a second feature, outside this lifecycle (owner decision, 2026-12-01). An owner session writes both prerequisite pull requests (the amendment PR and the refusal PR) outside the lifecycle, as spec 062's amendment contract was. This lifecycle's plan and tasks treat FR-011's enforcement, FR-011b, FR-011c and FR-011d as already on main, and cover only the dismissal workflow and the register file.
- **FR-011a**: The system MUST NOT re-dismiss an alert that was reopened after this workflow dismissed it.
- **FR-012**: The run summary MUST list, for every registered rule with open alerts, the alerts considered, the precondition outcome, and each alert's resulting state. It MUST also state the count of alerts left untouched because their rule is unregistered.
- **FR-013**: A malformed or duplicate register entry MUST cause no dismissal for the rule it names and MUST be reported as a failure in the run summary.
- **FR-014**: The system MUST have a repository-level kill switch in the `WING_COMMANDER_*_PAUSED` family. While it is set the workflow dismisses nothing and says so in the run summary.
- **FR-015**: Every failure branch (failed precondition, unevaluable precondition, malformed register, failed listing, refused dismissal, unregistered rule) MUST be exercised by a checked-in fixture (Principle VIII).
- **FR-016**: The system MUST NOT re-run any check or analysis (owner decision, 2026-12-02). A pull request's red code-scanning check was observed to turn green by itself, with no re-run and no new push, once its alerts were dismissed (2026-12-01 and 2026-12-02). After dismissing, the run summary reports the state of each affected pull request's code-scanning check; that report never changes what the run does or its outcome.
- **FR-017**: The feature MUST NOT turn any query off or change which alerts are raised.
- **FR-018**: docs/reference.md MUST list the new workflow, its schedule, its kill switch and its register location, per that document's own update rule.

### Key Entities

- **Register entry**: one decided class, with a rule id (unique within the register), a precondition (an existing gate or script whose pass proves the reason), a dismissal reason (one of the values the code-scanning service accepts), and a dismissal note (human-readable, naming the entry and stating only the repository fact its precondition proves; nothing else about the alert, since the register file is public).
- **Alert**: an open code-scanning alert of this repository, with its rule id, state and number.
- **Run outcome**: per registered rule, the precondition result and the alerts dismissed or left open. Per run, the count of unregistered alerts left untouched and the overall pass or fail.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: For a registered class whose precondition holds, a new alert is dismissed by the first workflow run after its analysis completes (a dispatch, or at the latest the next daily run), with no owner dismissal, in every observed case.
- **SC-002**: The owner's manual dismissals of alerts from registered classes drop to zero.
- **SC-003**: Zero alerts of unregistered rules change state because of this workflow, verifiable from the dismissal records of every alert.
- **SC-004**: When a registered class's precondition stops passing, the first run after that leaves its alerts open and is visibly unsuccessful, so the owner learns within one scheduled interval.
- **SC-005**: Every dismissal the workflow made can be traced from the alert's own record to a named register entry, and can be undone by one reopen.

## Assumptions

- Code scanning is already enabled on this repository and produces alerts on pull requests and on main. This feature changes only who dismisses alerts of registered classes.
- Each class's precondition is an existing gate (a `verify-*.py` or similar) already in the gate registry. This feature reuses that gate instead of writing a second copy of the check.
- Preconditions run on main, not on the pull request that raised the alert. A precondition proves a fact about the repository, and the pull request's own gate run already covers a pull request that would break that fact.
- The schedule interval is daily unless the plan finds a reason for another value, matching other daily jobs in this repository.
- The open question in the issue (whether a dismissal re-evaluates a pull request's code-scanning check without a new push) was a plan-stage research item. It was settled by observation on 2026-12-01 and 2026-12-02 (the check turned green by itself), and the owner removed the re-run path (FR-016).
- A maintainer reopening an alert is a decision about that alert. Re-dismissing it automatically would reverse the owner, so a reopen is sticky. Undo: the maintainer dismisses the alert by hand.
- The initial register contents are the classes that motivated the issue. Each entry is still added only on the owner's word (FR-011). Because this feature's own final PR creates the register file, and the register-path refusal is already on the default branch by then (FR-011c), the lifecycle review gate refuses to auto-merge it, and the owner merges it.
- Delivery takes three pull requests in order, each merged by the owner: the Principle X amendment (FR-011d), the register-path refusal with the CLAUDE.md "Ask first" line, the Principle X check and FR-011b's fixtures (FR-011c), then this feature's final PR. The first two are a second feature written by an owner session outside this lifecycle (FR-011e); this lifecycle's tasks cover only the workflow and the register file.

## Clarifications

### Session 2026-12-01 (spec review round 2)

- Q: Does the lifecycle review gate's new register-path refusal need a Principle X amendment, as spec 119's ninth gate did? → A: **Yes** (option 1). Principle X is amended in a separate PR the owner merges before the final PR, and the merge check refuses until Principle X names the register refusal, following spec 119 (FR-011d).
- Q: Since the lifecycle gate runs from the default branch, what deterministically holds this feature's own final PR from auto-merge? → A: **A separate PR lands first** (option 1). The register-path refusal in both merge paths, with the CLAUDE.md "Ask first" line, lands in a separate PR the owner merges before the final PR; the final PR then creates the register file (FR-011c).

### Session 2026-12-01 (spec review round 3)

- Q: Which PR carries FR-011d's check that reads Principle X, and what is it for, given the final PR is owner-merged and never decided by the lifecycle gate? → A: **The FR-011c refusal PR** (option 1). Its purpose is parity: no lifecycle auto-merge enforces the register refusal until Principle X names it, as in spec 119 (FR-011d).
- Q: Who writes the amendment PR and the refusal PR, and do FR-011b's fixtures ship with the refusal PR? → A: **An owner session, outside the lifecycle** (option 1), as spec 062's amendment contract was. The refusal PR carries FR-011b's fixtures. Plan and tasks treat FR-011, FR-011b and FR-011d as already on main (FR-011e).
- Scope (owner, same reply): the prerequisites are a second feature; this lifecycle's tasks cover only the workflow and the register file (FR-011e).

### Session 2026-12-02 (final PR, owner decision)

- Q: The implement stage could not converge because the `workflow_run` trigger names no workflow (the default code-scanning setup has none) and is an unwaived dangerous trigger. Which triggers does the workflow keep? → A: **`schedule` and `workflow_dispatch` only.** A session or the owner dispatches it when a pull request's code-scanning check is red; otherwise the daily run catches it. Whether `workflow_run` fires for the default setup may be tested later, separately; this feature does not depend on it (FR-002).
- Q: Does the job keep `actions: write` to re-run a still-red check? → A: **No.** The job holds `contents: read` and `security-events: write` only, and the script re-runs nothing; a still-red check is at most a line in the run summary (FR-009, FR-016).
- Q: A precondition inherited the whole step environment, the job's token included. Does it keep it? → A: **No.** The precondition's environment carries neither `GH_TOKEN` nor `GITHUB_TOKEN` (nor any other variable `gh` reads a token from). Preconditions are offline gates; one that needs the token fails or is unevaluable, which fails the run (FR-005). The script's own API calls keep the token. (Superseded on 2026-12-03 by the two-job split below.)

### Session 2026-12-03 (final PR, owner decision)

- Q: The precondition ran as the same user, in the same job, as the script that holds `security-events: write`; stripping the token variables kept the token out of its way, not out of its reach. How is that made a real boundary? → A: **Two jobs.** A credential-free `preconditions` job runs the preconditions and uploads their verdicts, tied to the register's hash; the `dismiss` job alone holds the write permission, runs no register command, and reads the verdicts strictly as data, dismissing only for a valid entry whose verdict is `pass` and whose register hash matches (FR-009).

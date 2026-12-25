# Feature Specification: Feature Health Diagnosis — When a Feature Is Called Out, Find Out Why

**Feature Branch**: `spec/152-feature-health-diagnosis`

**Created**: 2026-12-25

**Status**: Draft

**Input**: User description: "Feature health: when a feature is called out, find out why" (lifecycle issue #1653)

**Layer**: consuming instrument (Principle VII). The feature reads this repository's own run history, board and feature-health reports, and records its findings in this repository. It adds nothing to the published contract of the `workflow_call` stage workflows.

## Background

Feature health (spec 126) gives each feature in its registry one state from its runs, its cadence, its kill switch and its own output signal, and calls out on the "Board status" issue every feature that is *failing*, *quiet*, *not running*, *paused* or *unreadable*. It stops there. Someone has to notice the call-out, then work out the cause by hand from run history.

The issue cites recent cases where that second half cost real time or did not happen at all:

- From 2026-12-22 02:20 UTC to 2026-12-25, 73 hourly board loop runs ended green and did no work. They all resumed one backlog line whose fix (#1649) had already merged, while Board status said the loop was "working" that line. Finding the cause meant reading every run's job list, the loop's markers on the Maintenance backlog issue (#889) and that issue's body's write history.
- Feature health itself has not built since 2026-12-06: its job passes its 15-minute limit every night. The proof list and the merge evidence audit have not built since 2026-12-01. Board status shows each of these only in a section at the bottom.

Those known defects are being fixed as ordinary pull requests. This feature is for the failures nobody has predicted: once a feature stays called out, one bounded, read-only diagnosis gathers what stopped, since when, the first bad run beside the last good one, and what changed between them, and leaves one record of it.

**Revisits an owner decision.** On 2026-11-22 the answer to spec 126's question 3 was "show only in the Board status report and file nothing" (spec 126 FR-009, FR-013, User Story 4). This feature leaves the health report itself unchanged, and adds one diagnosis record per episode, a comment on the Board status issue with one Maintenance backlog line linking it (FR-009 below). Leaving that record changes the 2026-11-22 decision, so the owner's approval of this spec is the approval of that change.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - A called-out feature comes with its evidence already gathered (Priority: P1)

When a feature stays in a diagnosable state (FR-001) long enough (FR-002), the owner or a session finds one diagnosis record for it. The record says which feature, which state, since when, the last good run beside the first bad run (each with a link), each job's result in both runs, the error annotations of the bad run, the commits to the default branch between the two runs, and the newest records the feature itself writes where its registry entry names any. Nobody has to read run history by hand to start working on it.

**Why this priority**: This is the whole value. Every case in the Background was slow because that evidence had to be put together by hand.

**Independent Test**: From checked-in fixtures of run history and two consecutive feature-health reports in which one feature is *failing* and another is *healthy*, run the diagnosis and confirm exactly one record is produced, for the failing feature, holding every evidence item FR-004 lists, and none for the healthy one.

**Acceptance Scenarios**:

1. **Given** a feature that has been *failing* for the required number of consecutive builds (FR-002), **When** the diagnosis runs, **Then** exactly one record is produced for it, naming the state, the first build that called it out, the last good run and the first bad run with links, each job's conclusion in both, the bad run's error annotations and the default-branch commits between the two runs.
2. **Given** a feature that is *not running*, **When** the diagnosis runs, **Then** its record names the last run it had, the cadence it missed, and the commits since that run that touched the feature's workflows, in place of a first bad run.
3. **Given** a feature that is *quiet*, **When** the diagnosis runs, **Then** its record names the last time its output signal occurred, the runs since then and their results, and the commits between that time and now that touched the feature's workflows or scripts.
4. **Given** a feature that is *unreadable*, **When** the diagnosis runs, **Then** its record gives the reason feature health recorded and the last build in which it was readable.
5. **Given** a feature with no run that ever succeeded within the history read, **When** the diagnosis runs, **Then** the record says there is no last good run in the window instead of inventing one.

---

### User Story 2 - One record per episode, never a repeat (Priority: P1)

A feature that stays called out for days gets one record, not one per build. When it recovers and later fails again, that is a new episode and gets a new record.

**Why this priority**: A diagnosis that repeats every night is the noise that spec 126 chose to avoid by filing nothing. Without the one-per-episode rule this feature would undo that choice.

**Independent Test**: Feed five consecutive builds in which one feature stays *failing*, then two in which it reads *healthy*, then three in which it is *failing* again, and confirm exactly two records are produced, one per episode.

**Acceptance Scenarios**:

1. **Given** a feature already diagnosed in its current episode, **When** later builds still call it out, **Then** no further record is produced.
2. **Given** a feature whose called-out state changes within one episode (for example *failing* to *unreadable*), **When** the next build runs, **Then** no new record is produced; the change does not start a new episode (FR-006).
3. **Given** a feature whose episode has ended (FR-006) and which is called out again, **When** it has again been called out for the required builds, **Then** a new record is produced.
4. **Given** the record of past episodes cannot be read, **When** the diagnosis would run, **Then** no record is produced for any feature, and Board status says the diagnosis was skipped and why (FR-011).

---

### User Story 3 - The diagnosis observes; it never acts (Priority: P1)

The diagnosis reads and records. It never re-runs, cancels, unpauses, labels, closes, comments on or fixes anything beyond writing its one record (a Board status comment and its Maintenance backlog line, FR-009) and the staleness comments of FR-015, and those writes are made by deterministic code. The likely cause its agent step names is a proposal shown in the record, never acted on.

**Why this priority**: A watcher that acts on what it watches can make a stall worse, and Principle IX puts every durable write behind deterministic code.

**Independent Test**: Run the diagnosis against fixtures with a called-out feature and confirm that the only writes it makes are the record and backlog line of FR-009, and that a fixture asking it to perform any other write is refused by the check of SC-005.

**Acceptance Scenarios**:

1. **Given** any called-out feature, **When** the diagnosis runs, **Then** it starts no workflow run and makes no write other than the record, its backlog line and the episode record (FR-010).
3. **Given** the agent step fails or is rate-limited, **When** the diagnosis runs, **Then** the evidence record is still written and says the cause was not worked out (FR-005).
4. **Given** the called-out feature is the board loop, **When** its record is written, **Then** no Maintenance backlog line is filed for it (FR-009).
5. **Given** the diagnosis's kill switch is set, **When** its schedule fires, **Then** it stands down, writes nothing and Board status says it is paused.

---

### User Story 4 - The watcher can be seen to stop (Priority: P2)

When feature health itself stops building, nothing is called out and nothing is diagnosed. The owner can still see that the watcher has stopped.

**Why this priority**: Feature health went 19 days without a build (2026-12-06 to 2026-12-25) while Board status mentioned it only at the bottom. A diagnosis that depends on feature health inherits that blind spot.

**Independent Test**: With fixtures in which the latest feature-health build is older than its cadence plus tolerance, build Board status and confirm the stale report is called out above the other sections, and that the diagnosis records it as *not running* for feature health itself.

**Acceptance Scenarios**:

1. **Given** the latest feature-health report is older than one daily interval plus one further interval, **When** Board status is rebuilt, **Then** the staleness is called out at the top of Board status, not only in the report's own section (FR-012).
2. **Given** feature health, the proof list or the merge evidence audit has not built within its cadence plus tolerance, **When** the diagnosis runs from the newest report it can read, **Then** the stale builder is treated as a *not running* feature and is diagnosed like any other (FR-012).
3. **Given** the Board status body's "Updated" line is more than two days old and `WING_COMMANDER_BOARD_STATUS_PAUSED` is not set, **When** the in-repository staleness check runs (FR-015), **Then** it comments once on the Roadmap issue for that stoppage, and comments again once when Board status is being rewritten again.
4. **Given** Board status missed only one day's rewrite, **When** the staleness check runs, **Then** it writes nothing.
5. **Given** `WING_COMMANDER_BOARD_STATUS_PAUSED` is set, **When** the staleness check runs, **Then** it stands down and writes nothing.

---

### Edge Cases

- **A paused feature.** *Paused* is a deliberate switch the owner set; it is called out by feature health but is not diagnosed (FR-001). A paused feature's open episode does not end while it is paused, and does not start one.
- **Not configured and idle.** Neither is called out by feature health, so neither is diagnosed.
- **A feature called out in its first build after the feature registry adds it.** It needs the same number of consecutive called-out builds as any other (FR-002); there is no back-dating from history.
- **A feature made of several workflows.** The record names the workflow or stage whose state made the feature called out (spec 126 FR-018), and gathers evidence from that workflow's runs, never pooled across workflows.
- **Several features called out on the same day.** Each gets its own record; the cost limit of FR-008 decides how many can be diagnosed that day, and the rest wait for the next day in the order of FR-008, still within their episode.
- **A cause already being fixed.** The record links any open pull request whose branch or title names the feature's workflow, so a reader can see the fix is in flight; the diagnosis does not decide that the episode is resolved.
- **Run logs expired or a read refused.** Any evidence item that cannot be read is named in the record as unreadable with its reason; the record is still written with the rest, and never presents a partial read as the whole (Principle VIII).
- **The board loop is what stopped.** The record is a comment on the Board status issue, so it reaches the owner without the board loop; no Maintenance backlog line is filed for the board loop itself (FR-009).
- **The backlog line cannot be written.** The record's comment names the line that could not be written, and the record still counts as written (FR-009).
- **Board status itself stops being rewritten.** Nothing is called out on Board status, so the staleness check of FR-015 comments on the Roadmap issue instead. If GitHub Actions as a whole stops, nothing notices; `docs/reference.md` states that gap (FR-014).
- **Feature health is called out by its own report.** Feature health's own row reflects its previous build (spec 126 edge case); if it is called out it is diagnosed like any other feature, from the newest report available.

## Requirements *(mandatory)*

### Functional Requirements

#### When a diagnosis runs

- **FR-001**: The diagnosable states MUST be *failing*, *quiet*, *not running* and *unreadable*, as spec 126 defines them. *Paused* is called out by feature health but MUST NOT be diagnosed; *not configured*, *idle* and *healthy* are never diagnosed.
- **FR-002**: A feature MUST be diagnosed once it has been in a diagnosable state in two consecutive daily feature-health builds. A missed build (no report that day) neither counts toward the two nor breaks them; the two are the two newest reports that exist.
- **FR-003**: The system MUST decide when to diagnose, which features to diagnose and whether an episode is new in deterministic code from the feature-health reports and the episode record (FR-007), never from an agent's judgment (Principle IX).

#### What a record holds

- **FR-004**: Each record MUST name the feature (and its workflow or stage under spec 126 FR-018), its diagnosable state, the date of the first build in this episode that called it out, and, for the state it is in:
  - *failing*: the last good run and the first bad run after it, each with its link and start time; each job's conclusion in both; the bad run's error annotations; the commits to the default branch between the two runs' start times;
  - *not running*: the last run it had, the cadence it missed, and the commits since that run that touched the feature's workflows;
  - *quiet*: the last time its output signal occurred, the runs since then with their conclusions, and the commits since then that touched the feature's workflows or scripts;
  - *unreadable*: the reason feature health recorded and the date of the last build in which the feature was readable;
  - in every state: the newest records the feature itself writes (for example the board loop's markers on the Maintenance backlog issue), where its registry entry names a place to read them, and any open pull request whose branch or title names the feature's workflows.
- **FR-005**: The evidence of FR-004 MUST be gathered by deterministic code with no agent. Any item the system cannot read MUST be named in the record as unreadable with its reason; the record MUST NOT be withheld for one missing item, and MUST NOT present a partial read as complete. After the evidence is gathered, one agent step on the Sonnet tier reads the evidence of the features due that day and names a likely cause for each, with links; the step runs only on a day at least one feature is due (FR-008). The likely cause is a proposal shown in the record and MUST NOT be acted on by the system. No Opus carve-out applies, so no constitution amendment is needed. If the agent step fails or is rate-limited, the evidence record MUST still be written and MUST say the cause was not worked out.

#### Episodes

- **FR-006**: An episode MUST start at the first build that puts a feature in a diagnosable state after it was last not in one, and MUST end when the feature reads in a non-called-out state (*healthy*, *idle* or *not configured*) in two consecutive builds. A change between diagnosable states, or into or out of *paused*, MUST NOT end an episode. A feature called out again after its episode ended starts a new episode.
- **FR-007**: The system MUST keep a durable record of each feature's open episode and whether it has been diagnosed, so that a feature gets at most one record per episode across builds and reruns. Two runs over the same reports and episode record MUST produce the same records.

#### Cost

- **FR-008**: The diagnosis MUST run at most once per day across all features. Its agent step (FR-005) MUST declare an explicit model (Sonnet) and turn budget (Principle II); the plan sets the turn budget and `docs/reference.md` lists it. The agent step MUST run at most once per day across all features, covering every feature due that day in one invocation, or, when its budget cannot cover all of them, the ones that have been called out longest first, the rest waiting for the next day.

#### Where the record goes and what the system does

- **FR-009**: Each record MUST be written by deterministic code as a comment on the "Board status" issue, and Board status MUST link the newest record for each feature from that feature's call-out. The comment is the record. For each record the system MUST also add one checklist line to the Maintenance backlog issue linking the comment, so the board loop can pick up the fix, except when the called-out feature is the board loop itself, when no line is filed. The line MUST be written only through `board_backlog_edit.py`; a line that cannot be written (for example because the body would exceed GitHub's size limit) MUST be named in the record's comment and MUST NOT fail the record. Because the Board status issue was opened by a bot account, a comment on it may notify nobody; the record MUST reach the owner, so the plan checks whether it does and mentions the owner's account in the comment if needed. This changes spec 126's "file nothing" decision of 2026-11-22 for diagnosis records only; the health report itself still files nothing.
- **FR-010**: The system MUST start no workflow run and MUST make no durable write other than the record comments and Maintenance backlog lines of FR-009, the episode record of FR-007 and the staleness comments of FR-015 on the Roadmap issue: it never re-runs, cancels, labels, closes, edits or comments on any pull request or issue outside FR-009 and FR-015, never changes a repository variable or setting, and never pushes a commit.
- **FR-011**: When the feature-health reports or the episode record cannot be read, the system MUST produce no record for any feature and Board status MUST say the diagnosis was skipped, why, and the date of its last good run.
- **FR-012**: Board status MUST call out at its top, above every other section, any of its own collapsed reports (feature health, the proof list, the merge evidence audit) whose newest build is older than its cadence plus one further interval, with the date of its last good build. A pull request that follows #1654 adds a "Waiting on you" row to Board status for such a report with no good build for 3 days; this call-out MUST build on that row and MUST NOT add a second call-out for the same report. The diagnosis MUST treat such a stale builder as a *not running* feature of its own and diagnose it under FR-002 to FR-009, from the newest report it can read.
- **FR-013**: The system MUST carry a repository-level kill switch in the `WING_COMMANDER_*_PAUSED` family; while it is set the diagnosis writes nothing and Board status says it is paused. Creating the variable is the owner's.
- **FR-014**: `docs/reference.md` MUST describe the diagnosis, its schedule, its kill switch, its agent step's model and turn budget, where its records go and the staleness check of FR-015, in the "Housekeeping and observability" entry for feature health, and list any new workflow or schedule the plan adds. It MUST also state the gap FR-015 leaves: if GitHub Actions as a whole stops, nothing in this repository notices.
- **FR-015**: One in-repository check, separate from the Board status rewrite and from feature health's report, MUST comment once per stoppage on the Roadmap issue when Board status has not been rewritten for more than two days, and MUST comment once when it is being rewritten again. It MUST read the "Updated" line of the Board status issue body, never the issue's `updated_at` (which moves on any edit); it MUST run at a time of day away from the Board status rewrite's own, so that one missed day does not raise it; and it MUST stand down while `WING_COMMANDER_BOARD_STATUS_PAUSED` is set. Where the plan can make this check a step of the diagnosis's own daily workflow that depends on neither report, that is preferred to adding another workflow. No check runs outside this repository's Actions.

### Key Entities

- **Diagnosable feature**: a feature-health registry feature (or one of its workflows or stages) in *failing*, *quiet*, *not running* or *unreadable*; or a Board status report whose builder has gone stale (FR-012).
- **Episode**: the span from the first build that calls a feature out to the second consecutive build that reads it not called out; holds the feature, its start date, its current state and whether it has been diagnosed.
- **Diagnosis record**: one per episode, a comment on the Board status issue; the feature, its state, since when, the evidence of FR-004 with links, the unreadable items with reasons, and the agent step's proposed likely cause with links, or a note that the cause was not worked out (FR-005).
- **Backlog line**: one Maintenance backlog checklist line per record linking the record's comment, except for the board loop itself (FR-009).
- **Staleness comment**: one Roadmap issue comment per Board status stoppage, and one when it recovers (FR-015).
- **Episode record**: the durable store of open episodes that FR-007 keeps.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: In a checked-in fixture of consecutive builds (five *failing*, two *healthy*, three *failing*), exactly two records are produced for that feature, and none for a feature that is *healthy* throughout.
- **SC-002**: For a called-out feature, a reader can name the last good run, the first bad run and the commits between them from the record alone, without opening run history, in 100% of the fixture cases for *failing*.
- **SC-003**: A record is produced within one day after the second consecutive build that calls a feature out, unless FR-008's daily limit defers it, in which case the deferral is visible on Board status.
- **SC-004**: Two runs over the same reports and episode record produce the same records (none new on the second).
- **SC-005**: A check fails on a checked-in fixture where the diagnosis's workflow holds a write permission or performs a write that FR-010 does not allow.
- **SC-006**: In a fixture where the newest feature-health report is older than two daily intervals, Board status calls the stale report out at its top, and the diagnosis produces a *not running* record for feature health itself.
- **SC-007**: Each failure branch (unreadable reports, unreadable episode record, an unreadable evidence item, the kill switch set) has a checked-in fixture, and none of them produces a record that reads as complete.
- **SC-008**: In fixtures of the Board status body, an "Updated" line more than two days old produces exactly one Roadmap comment per stoppage and one on recovery; a one-day gap or a set `WING_COMMANDER_BOARD_STATUS_PAUSED` produces none.
- **SC-009**: In a fixture where the agent step fails, the record is still written and says the cause was not worked out; in a fixture where the called-out feature is the board loop, no backlog line is written.

## Assumptions

- **Two consecutive builds** (issue question 1): a single bad build can be a one-off (a 429, a runner outage) that feature health's own windows already partly absorb; two builds cost one day of delay against far fewer records for transient trouble. The owner may choose one.
- **An episode ends after two consecutive non-called-out builds** (issue question 4), the same count that starts a diagnosis, so a feature flapping between *failing* and *healthy* from one build to the next does not get a new record each time.
- **At most one diagnosis run a day** (issue question 5), matching feature health's own daily cadence. The agent step's tier is Sonnet (owner's choice, 2026-12-24, answered at clarify); its turn budget is the plan's to set.
- **Paused is not diagnosed**: the issue's goal names failing, quiet, not running and unreadable; a paused feature was paused by the owner on purpose.
- **Evidence from what the repository already records**: run listings, job results, annotations, commits and the records features already write. No new instrumentation is added to the features themselves.
- **Feature health's own build time** (its 15-minute limit) and the proof list's and merge evidence audit's builds are being fixed separately as pull requests; this feature depends on feature health building, and FR-012 covers the case where it does not.
- **The board loop's known stall** (resuming a line whose fix merged) and the "waiting on you" row for a stuck line are separate fixes in flight, not part of this feature.

### Out of scope

- Fixing anything a diagnosis finds. A record may lead to a fix; the diagnosis never makes one.
- Changing how spec 126 decides a feature's state, its call-outs, or its registry beyond naming, per entry, where the feature's own records can be read (FR-004).
- Diagnosing a step that failed inside a run that ended green (spec 126 leaves this out of scope too).
- Health or diagnosis for an adopter's wrappers.

[NEEDS CLARIFICATION: When the stalled builder is feature health itself, what counts as the two consecutive builds that start a diagnosis and end its episode, and does FR-011 still skip it?]
[NEEDS CLARIFICATION: When a stale builder is also a registry feature, does its FR-012 staleness share that feature's episode or open a separate one?]
[NEEDS CLARIFICATION: How should the record link appear on Board status, given spec 126's call-out layout is a live contract the spec says it leaves unchanged?]
[NEEDS CLARIFICATION: Should FR-012 depend on the unmerged #1654 follow-up row, and which threshold wins: 3 days or cadence plus one interval?]
[NEEDS CLARIFICATION: Does the diagnosis's own kill switch (FR-013) also stop the Board status staleness check of FR-015?]

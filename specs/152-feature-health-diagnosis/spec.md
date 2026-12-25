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

**Revisits an owner decision.** On 2026-11-22 the answer to spec 126's question 3 was "show only in the Board status report and file nothing" (spec 126 FR-009, FR-013, User Story 4). This feature leaves the health report itself unchanged, and adds one diagnosis record per episode (FR-009 below). Leaving that record changes the 2026-11-22 decision, so the owner's approval of this spec is the approval of that change.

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

The diagnosis reads and records. It never re-runs, cancels, unpauses, labels, closes, comments on or fixes anything beyond writing its one record, and the record is written by deterministic code.

**Why this priority**: A watcher that acts on what it watches can make a stall worse, and Principle IX puts every durable write behind deterministic code.

**Independent Test**: Run the diagnosis against fixtures with a called-out feature and confirm that the only write it makes is the record of FR-009, and that a fixture asking it to perform any other write is refused by the check of SC-005.

**Acceptance Scenarios**:

1. **Given** any called-out feature, **When** the diagnosis runs, **Then** it starts no workflow run and makes no write other than the record (FR-010).
2. **Given** the diagnosis's kill switch is set, **When** its schedule fires, **Then** it stands down, writes nothing and Board status says it is paused.

---

### User Story 4 - The watcher can be seen to stop (Priority: P2)

When feature health itself stops building, nothing is called out and nothing is diagnosed. The owner can still see that the watcher has stopped.

**Why this priority**: Feature health went 19 days without a build (2026-12-06 to 2026-12-25) while Board status mentioned it only at the bottom. A diagnosis that depends on feature health inherits that blind spot.

**Independent Test**: With fixtures in which the latest feature-health build is older than its cadence plus tolerance, build Board status and confirm the stale report is called out above the other sections, and that the diagnosis records it as *not running* for feature health itself.

**Acceptance Scenarios**:

1. **Given** the latest feature-health report is older than one daily interval plus one further interval, **When** Board status is rebuilt, **Then** the staleness is called out at the top of Board status, not only in the report's own section (FR-012).
2. **Given** feature health, the proof list or the merge evidence audit has not built within its cadence plus tolerance, **When** the diagnosis runs from the newest report it can read, **Then** the stale builder is treated as a *not running* feature and is diagnosed like any other (FR-012).
3. **Given** the Board status rewrite itself has stopped, **When** the owner is not looking at the repository, **Then** [NEEDS CLARIFICATION: Is a Board status that stops being rewritten covered only by what this repository's own Actions can notice, or must one check run outside this repository's Actions so that its silence is seen?]

---

### Edge Cases

- **A paused feature.** *Paused* is a deliberate switch the owner set; it is called out by feature health but is not diagnosed (FR-001). A paused feature's open episode does not end while it is paused, and does not start one.
- **Not configured and idle.** Neither is called out by feature health, so neither is diagnosed.
- **A feature called out in its first build after the feature registry adds it.** It needs the same number of consecutive called-out builds as any other (FR-002); there is no back-dating from history.
- **A feature made of several workflows.** The record names the workflow or stage whose state made the feature called out (spec 126 FR-018), and gathers evidence from that workflow's runs, never pooled across workflows.
- **Several features called out on the same day.** Each gets its own record; the cost limit of FR-008 decides how many can be diagnosed that day, and the rest wait for the next day in the order of FR-008, still within their episode.
- **A cause already being fixed.** The record links any open pull request whose branch or title names the feature's workflow, so a reader can see the fix is in flight; the diagnosis does not decide that the episode is resolved.
- **Run logs expired or a read refused.** Any evidence item that cannot be read is named in the record as unreadable with its reason; the record is still written with the rest, and never presents a partial read as the whole (Principle VIII).
- **The board loop is what stopped.** The record must still reach the owner, so where it goes cannot depend on the board loop picking it up (FR-009).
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
- **FR-005**: The evidence of FR-004 MUST be gathered by deterministic code with no agent. Any item the system cannot read MUST be named in the record as unreadable with its reason; the record MUST NOT be withheld for one missing item, and MUST NOT present a partial read as complete. Beyond that evidence, [NEEDS CLARIFICATION: Is the deterministic evidence record the whole diagnosis, or does an agent then read the record and name a likely cause with links — and if so, on which model tier and turn budget?]

#### Episodes

- **FR-006**: An episode MUST start at the first build that puts a feature in a diagnosable state after it was last not in one, and MUST end when the feature reads in a non-called-out state (*healthy*, *idle* or *not configured*) in two consecutive builds. A change between diagnosable states, or into or out of *paused*, MUST NOT end an episode. A feature called out again after its episode ended starts a new episode.
- **FR-007**: The system MUST keep a durable record of each feature's open episode and whether it has been diagnosed, so that a feature gets at most one record per episode across builds and reruns. Two runs over the same reports and episode record MUST produce the same records.

#### Cost

- **FR-008**: The diagnosis MUST run at most once per day across all features. Any agent step it carries (FR-005) MUST declare an explicit model and turn budget (Principle II) and MUST run at most once per day across all features, covering every feature due that day in one invocation, or, when its budget cannot cover all of them, the ones that have been called out longest first, the rest waiting for the next day.

#### Where the record goes and what the system does

- **FR-009**: Each record MUST be written by deterministic code to [NEEDS CLARIFICATION: Where does the diagnosis record go — a Maintenance backlog line the board loop can pick up, a comment on the "Board status" issue, or a new issue per episode? A backlog line is no help when the board loop is what stopped.], and Board status MUST link the newest record for each feature in its call-outs. This changes spec 126's "file nothing" decision of 2026-11-22 for diagnosis records only; the health report itself still files nothing.
- **FR-010**: The system MUST start no workflow run and MUST make no durable write other than the records of FR-009 and the episode record of FR-007: it never re-runs, cancels, labels, closes, edits or comments on any pull request or issue outside FR-009, never changes a repository variable or setting, and never pushes a commit.
- **FR-011**: When the feature-health reports or the episode record cannot be read, the system MUST produce no record for any feature and Board status MUST say the diagnosis was skipped, why, and the date of its last good run.
- **FR-012**: Board status MUST call out at its top, above every other section, any of its own collapsed reports (feature health, the proof list, the merge evidence audit) whose newest build is older than its cadence plus one further interval, with the date of its last good build. The diagnosis MUST treat such a stale builder as a *not running* feature of its own and diagnose it under FR-002 to FR-009, from the newest report it can read.
- **FR-013**: The system MUST carry a repository-level kill switch in the `WING_COMMANDER_*_PAUSED` family; while it is set the diagnosis writes nothing and Board status says it is paused. Creating the variable is the owner's.
- **FR-014**: `docs/reference.md` MUST describe the diagnosis, its schedule, its kill switch and where its records go, in the "Housekeeping and observability" entry for feature health, and list any new workflow or schedule the plan adds.

### Key Entities

- **Diagnosable feature**: a feature-health registry feature (or one of its workflows or stages) in *failing*, *quiet*, *not running* or *unreadable*; or a Board status report whose builder has gone stale (FR-012).
- **Episode**: the span from the first build that calls a feature out to the second consecutive build that reads it not called out; holds the feature, its start date, its current state and whether it has been diagnosed.
- **Diagnosis record**: one per episode; the feature, its state, since when, the evidence of FR-004 with links, the unreadable items with reasons, and, if FR-005 settles it so, a likely cause.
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

## Assumptions

- **Two consecutive builds** (issue question 1): a single bad build can be a one-off (a 429, a runner outage) that feature health's own windows already partly absorb; two builds cost one day of delay against far fewer records for transient trouble. The owner may choose one.
- **An episode ends after two consecutive non-called-out builds** (issue question 4), the same count that starts a diagnosis, so a feature flapping between *failing* and *healthy* from one build to the next does not get a new record each time.
- **At most one diagnosis run a day** (issue question 5), matching feature health's own daily cadence; the model tier of any agent step is part of the FR-005 question, since spend and model tier are the owner's to choose.
- **Paused is not diagnosed**: the issue's goal names failing, quiet, not running and unreadable; a paused feature was paused by the owner on purpose.
- **Evidence from what the repository already records**: run listings, job results, annotations, commits and the records features already write. No new instrumentation is added to the features themselves.
- **Feature health's own build time** (its 15-minute limit) and the proof list's and merge evidence audit's builds are being fixed separately as pull requests; this feature depends on feature health building, and FR-012 covers the case where it does not.
- **The board loop's known stall** (resuming a line whose fix merged) and the "waiting on you" row for a stuck line are separate fixes in flight, not part of this feature.

### Out of scope

- Fixing anything a diagnosis finds. A record may lead to a fix; the diagnosis never makes one.
- Changing how spec 126 decides a feature's state, its call-outs, or its registry beyond naming, per entry, where the feature's own records can be read (FR-004).
- Diagnosing a step that failed inside a run that ended green (spec 126 leaves this out of scope too).
- Health or diagnosis for an adopter's wrappers.

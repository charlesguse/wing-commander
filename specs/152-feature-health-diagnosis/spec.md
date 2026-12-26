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
4. **Given** the record of past episodes cannot be read, **When** the diagnosis would run, **Then** no record is produced for any feature, and Board status's diagnosis block says the diagnosis was skipped and why (FR-011).
5. **Given** no episode record exists and the diagnosis has never posted a record, **When** the diagnosis runs, **Then** the episode record is read as empty and created before any record is posted; **Given** instead a record has been posted before, **Then** no record is produced for any feature and the notice says the episode record is missing and names the manual way back (FR-007, FR-007a, FR-011).

---

### User Story 3 - The diagnosis observes; it never acts (Priority: P1)

The diagnosis reads and records. It never re-runs, cancels, unpauses, labels, closes, comments on or fixes anything beyond writing its one record (a Board status comment and its Maintenance backlog line, FR-009) and the staleness comments of FR-015, and those writes are made by deterministic code. The likely cause its agent step names is a proposal shown in the record, never acted on.

**Why this priority**: A watcher that acts on what it watches can make a stall worse, and Principle IX puts every durable write behind deterministic code.

**Independent Test**: Run the diagnosis against fixtures with a called-out feature and confirm that the only writes it makes are those FR-010 allows (the record and backlog line of FR-009, the episode record of FR-007 and the staleness comments of FR-015), and that a fixture asking it to perform any other write is refused by the check of SC-005.

**Acceptance Scenarios**:

1. **Given** any called-out feature, **When** the diagnosis runs, **Then** it starts no workflow run and makes no write other than the record, its backlog line, the episode record and the staleness comments of FR-015 (FR-010).
3. **Given** the agent step fails or is rate-limited, **When** the diagnosis runs, **Then** the evidence record is still written and says the cause was not worked out (FR-005).
4. **Given** the called-out feature is the board loop, **When** its record is written, **Then** no Maintenance backlog line is filed for it (FR-009).
5. **Given** the diagnosis's kill switch is set, **When** its schedule fires, **Then** it stands down and makes none of its own writes (records, backlog lines, episode record), and Board status's diagnosis block says it is paused. The Board status staleness check of FR-015 is not stopped by this switch (FR-013).

---

### User Story 4 - The watcher can be seen to stop (Priority: P2)

When feature health itself stops building, nothing is called out and nothing is diagnosed. The owner can still see that the watcher has stopped.

**Why this priority**: Feature health went 19 days without a build (2026-12-06 to 2026-12-25) while Board status mentioned it only at the bottom. A diagnosis that depends on feature health inherits that blind spot.

**Independent Test**: With fixtures in which feature health's last good build is older than its cadence plus one interval, build Board status and confirm the stale report has one row in *Waiting on you*, and that the diagnosis produces a record for feature health itself the first time it sees it stale.

**Acceptance Scenarios**:

1. **Given** feature health's last good build is more than its daily cadence plus one further interval old (more than 2 days), **When** Board status is rebuilt, **Then** the staleness is called out by one row in *Waiting on you*, Board status's first section, not only in the report's own section, and never by a second row for the same report (FR-012).
2. **Given** feature health, the proof list or the merge evidence audit is stale (FR-012) and its own kill switch is not set, **When** the diagnosis runs, **Then** the stale builder is diagnosed the first time the diagnosis sees it stale, as a signal of that builder's registry feature and in that feature's episode, with the *failing* evidence of FR-004 if the builder has run since its last good build and the *not running* evidence if it has not (FR-012); while the builder stays stale its episode does not end, even if its feature reads *idle*, and no further record is produced (FR-006).
3. **Given** a builder is stale and the feature-health reports cannot be read, **When** the diagnosis runs, **Then** the stale builder is still diagnosed from its own run history (FR-011's report skip does not apply to it); **Given** instead the episode record cannot be read, **Then** no record is produced (FR-011).
4. **Given** a builder whose own kill switch is set, **When** it has not built, **Then** it is not stale and is not diagnosed for staleness.
5. **Given** the Board status body's "Updated" line is more than two days old and `WING_COMMANDER_BOARD_STATUS_PAUSED` is not set, **When** the in-repository staleness check runs (FR-015), **Then** it comments once on the Roadmap issue for that stoppage, and comments again once when Board status is being rewritten again. This holds whether or not the diagnosis's own kill switch is set.
6. **Given** Board status missed only one day's rewrite, **When** the staleness check runs, **Then** it writes nothing.
7. **Given** `WING_COMMANDER_BOARD_STATUS_PAUSED` is set, **When** the staleness check runs, **Then** it stands down and writes nothing.

---

### Edge Cases

- **A paused feature.** *Paused* is a deliberate switch the owner set; it is called out by feature health but is not diagnosed (FR-001). A paused feature's open episode does not end while it is paused, and does not start one.
- **Not configured and idle.** Neither is called out by feature health, so neither is diagnosed.
- **A feature called out in its first build after the feature registry adds it.** It needs the same number of consecutive called-out builds as any other (FR-002); there is no back-dating from history.
- **A feature made of several workflows.** The record names the workflow or stage whose state made the feature called out (spec 126 FR-018), and gathers evidence from that workflow's runs, never pooled across workflows.
- **Several features called out on the same day.** Each gets its own evidence record that same day; nothing is deferred. Only the agent step is capped (FR-008): the features it does not cover have records that say the cause was not worked out because of the daily limit.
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
- **FR-002**: A feature MUST be diagnosed once it has been in a diagnosable state in two consecutive daily feature-health builds. A missed build (no report that day) neither counts toward the two nor breaks them; the two are the two newest reports that exist. The one exception is a stale builder (FR-012), which is diagnosed the first time the diagnosis sees it stale.
- **FR-003**: The system MUST decide when to diagnose, which features to diagnose and whether an episode is new in deterministic code from the feature-health reports and the episode record (FR-007), never from an agent's judgment (Principle IX).

#### What a record holds

- **FR-004**: Each record MUST name the feature (and its workflow or stage under spec 126 FR-018), its diagnosable state, the date of the first build in this episode that called it out (for an episode started by a stale builder, FR-012, the date the diagnosis first saw that builder stale stands in for it), and, for the state it is in:
  - *failing*: the last good run and the first bad run after it, each with its link and start time; each job's conclusion in both; the bad run's error annotations; the commits to the default branch between the two runs' start times;
  - *not running*: the last run it had, the cadence it missed, and the commits since that run that touched the feature's workflows;
  - *quiet*: the last time its output signal occurred, the runs since then with their conclusions, and the commits since then that touched the feature's workflows or scripts;
  - *unreadable*: the reason feature health recorded and the date of the last build in which the feature was readable;
  - in every state: the newest records the feature itself writes (for example the board loop's markers on the Maintenance backlog issue), where its registry entry names a place to read them, and any open pull request whose branch or title names the feature's workflows.
- **FR-005**: The evidence of FR-004 MUST be gathered by deterministic code with no agent. Any item the system cannot read MUST be named in the record as unreadable with its reason; the record MUST NOT be withheld for one missing item, and MUST NOT present a partial read as complete. After the evidence is gathered, one agent step on the Sonnet tier reads the evidence of the due features picked for it that day (FR-008) and names a likely cause for each, with links; the step runs only on a day at least one feature is due (FR-008). The likely cause is a proposal shown in the record and MUST NOT be acted on by the system. No Opus carve-out applies, so no constitution amendment is needed. If the agent step fails or is rate-limited, the evidence record MUST still be written and MUST say the cause was not worked out. The agent step's inputs and outputs are untrusted (Principles V and IX):
  - the agent's inputs MUST be framed as untrusted data, and the agent step MUST hold no write token and no web tools;
  - its output MUST be read as strict JSON, for the features it was given only; a link in it MUST be kept only when it is one of the evidence links gathered for that feature; an entry that fails any of these checks loses only that feature's cause, and that feature's record says the cause was not worked out;
  - everything in the record the system did not write itself (the agent's text, and the gathered pull request titles, branch names, commit subjects and annotations) MUST be made inert before it is posted: mentions, HTML comments, pipeline markers and closing keywords are neutralised. The owner mention of FR-009 is added by deterministic code, outside that text.

#### Episodes

- **FR-006**: An episode MUST start at the first build that puts a feature in a diagnosable state while it has no open episode, or when the diagnosis first sees the feature's builder stale (FR-012) while it has no open episode, and MUST end when the feature reads in a non-called-out state (*healthy*, *idle* or *not configured*) in two consecutive builds. Staleness counts as called out: an episode MUST NOT end while the feature's builder is stale, and builds read while it is stale MUST NOT count toward those two. A change between diagnosable states, or into or out of *paused*, MUST NOT end an episode. A feature called out again after its episode ended starts a new episode.
- **FR-007**: The system MUST keep a durable record of each feature's open episode and whether it has been diagnosed, so that a feature gets at most one record per episode across builds and reruns. Two runs over the same reports and episode record MUST produce the same records. An episode record that does not exist MUST be read as empty only while the diagnosis has never posted a diagnosis record; the diagnosis's first run creates the episode record before it posts any diagnosis record. Once any diagnosis record has been posted, an episode record that does not exist MUST be read as unreadable (FR-011). Whether a diagnosis record has been posted MUST be read from proof kept outside the episode record itself, so that losing the episode record does not lose that proof; if that proof cannot be read completely, the episode record MUST be read as unreadable too.
- **FR-007a**: So that a lost episode record does not stop the diagnosis for good, the diagnosis MUST accept a manual-start input that begins a fresh, empty episode record. A run that begins a fresh episode record writes one new record for each feature that FR-001, FR-002 and FR-012 make due, even when the lost episode record had already diagnosed it; a *paused* feature still gets none. Only a maintainer starting the diagnosis by hand sets it; no schedule and no agent sets that input. FR-011's notice for a missing episode record MUST name this way back.

#### Cost

- **FR-008**: The schedule MUST start the diagnosis once per day. A maintainer's manual start (including FR-007a's) or a rerun MAY run it again the same day; FR-007 keeps such a run's records from repeating. Diagnosis runs MUST never overlap. Its agent step (FR-005) MUST declare an explicit model (Sonnet) and turn budget (Principle II); the plan sets the turn budget and `docs/reference.md` lists it. The agent step MUST run at most once per UTC day across all features and all runs, covering the features due that day in one invocation: an invocation that started counts even if it failed, and when the system cannot tell whether one already ran that UTC day, the agent step MUST NOT run. Records written in a run whose agent step does not run for this reason MUST say the cause was not worked out because of the daily limit. Every due feature's evidence record MUST be written the same day; nothing is deferred to a later day. Only the agent step is capped: deterministic code MUST pick at most a fixed number of the due features for it, those called out longest first (the plan sets the number and `docs/reference.md` lists it), and the records of the other due features MUST say the cause was not worked out because of the daily limit.

#### Where the record goes and what the system does

- **FR-009**: Each record MUST be written by deterministic code as a comment on the "Board status" issue. Board status MUST carry a diagnosis block of its own, written by Board status's one writer, with one line per feature that has an open episode, linking that episode's record, or saying the episode is not yet diagnosed while it has no record; the same block carries the notices that the diagnosis was skipped (FR-011), is paused (FR-013), or did not work out a cause (FR-005). Spec 126's feature-health section and its contract stay as they are. The comment is the record. For each record the system MUST also add one checklist line to the Maintenance backlog issue linking the comment, so the board loop can pick up the fix, except when the called-out feature is the board loop itself, when no line is filed. The line MUST be written only through `board_backlog_edit.py`; a line that cannot be written (for example because the body would exceed GitHub's size limit) MUST be named in the record's comment and MUST NOT fail the record. Because the Board status issue was opened by a bot account, a comment on it may notify nobody; the record MUST reach the owner, so the plan checks whether it does and mentions the owner's account in the comment if needed. This changes spec 126's "file nothing" decision of 2026-11-22 for diagnosis records only; the health report itself still files nothing.
- **FR-010**: The system MUST start no workflow run and MUST make no durable write other than the record comments and Maintenance backlog lines of FR-009, the episode record of FR-007 and the staleness comments of FR-015 on the Roadmap issue: it never re-runs, cancels, labels, closes, edits or comments on any pull request or issue outside FR-009 and FR-015, never changes a repository variable or setting, and never pushes a commit.
- **FR-011**: When the feature-health reports or the episode record cannot be read, the system MUST produce no record for any feature and Board status's diagnosis block MUST say the diagnosis was skipped, why, and the date of its last good run. The one exception is a stale builder (FR-012): its staleness is read from its own run history, so unreadable reports do not stop its diagnosis; an episode record that cannot be read still does. An episode record that is missing after a diagnosis record has been posted, or whose posted-record proof cannot be read completely, is unreadable (FR-007); for a missing one the notice MUST say the episode record is missing and name the manual way back of FR-007a.
- **FR-012**: Board status MUST call out, in *Waiting on you*, its first section, any of its own collapsed reports (feature health, the proof list, the merge evidence audit) whose last good build is older than its cadence plus one further interval (more than 2 days for a daily report), with the date of that last good build. The call-out is one "Waiting on you" row per stale report; a pull request that follows #1654 already adds that row with this threshold, so this feature builds the row only if it is not already on main, and MUST NOT add a second one. A builder whose own kill switch is set is not stale. Staleness MUST be read from the builder's own run history, not from a report. The diagnosis MUST treat staleness as one more diagnosable signal for that builder's registry feature, sharing that feature's episode (keyed by its registry name), and MUST diagnose it the first time it sees the builder stale, for all three builders. Staleness counts as called out: the episode does not end while the builder is stale, and builds read meanwhile do not count toward FR-006's two; once the builder is no longer stale, the episode ends under FR-006 after two consecutive builds that do not call the feature out. A builder that stays stale while its feature reads *idle* therefore keeps one episode and gets one record. Its record carries FR-004's *failing* evidence when the builder has run since its last good build, and the *not running* evidence when it has not.
- **FR-013**: The system MUST carry a repository-level kill switch in the `WING_COMMANDER_*_PAUSED` family; while it is set the diagnosis makes none of its own writes (records, backlog lines, episode record) and Board status's diagnosis block says it is paused. This switch MUST NOT stop the staleness check of FR-015. Creating the variable is the owner's.
- **FR-014**: `docs/reference.md` MUST describe the diagnosis, its schedule, its kill switch, its agent step's model, turn budget and daily cap on the features given to it (FR-008), where its records go and the staleness check of FR-015, in the "Housekeeping and observability" entry for feature health, and list any new workflow or schedule the plan adds. It MUST also state the gap FR-015 leaves: if GitHub Actions as a whole stops, nothing in this repository notices.
- **FR-015**: One in-repository check, separate from the Board status rewrite and from feature health's report, MUST comment once per stoppage on the Roadmap issue when Board status has not been rewritten for more than two days, and MUST comment once when it is being rewritten again. It MUST read the "Updated" line of the Board status issue body, never the issue's `updated_at` (which moves on any edit); it MUST run at a time of day away from the Board status rewrite's own, so that one missed day does not raise it; and it MUST stand down while `WING_COMMANDER_BOARD_STATUS_PAUSED` is set, and only then: the diagnosis's own kill switch (FR-013) does not stop it. In the diagnosis's daily workflow the check MUST be a job of its own that depends on neither report, so that neither the diagnosis's kill switch nor a failure in the diagnosis can skip it. No check runs outside this repository's Actions.

### Key Entities

- **Diagnosable feature**: a feature-health registry feature (or one of its workflows or stages) in *failing*, *quiet*, *not running* or *unreadable*, or whose builder has gone stale (FR-012), staleness being one more signal for that registry feature.
- **Episode**: the span from the first build that calls a feature out (or the first time the diagnosis sees its builder stale) to the second consecutive build that reads it not called out, builds read while its builder is stale not counting (FR-006); keyed by the feature's registry name; holds the feature, its start date, its current state (including staleness, FR-012) and whether it has been diagnosed.
- **Diagnosis block**: a block of Board status, written by Board status's one writer, with one line per feature with an open episode linking its newest record, plus the skipped, paused and cause-not-worked-out notices (FR-009).
- **Diagnosis record**: one per episode, a comment on the Board status issue; the feature, its state, since when, the evidence of FR-004 with links, the unreadable items with reasons, and the agent step's proposed likely cause with links, or a note that the cause was not worked out (FR-005).
- **Backlog line**: one Maintenance backlog checklist line per record linking the record's comment, except for the board loop itself (FR-009).
- **Staleness comment**: one Roadmap issue comment per Board status stoppage, and one when it recovers (FR-015).
- **Episode record**: the durable store of open episodes that FR-007 keeps; read as empty only before any diagnosis record has been posted, unreadable if missing after that (FR-007, FR-011), and begun afresh only by a maintainer's manual start (FR-007a).

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: In a checked-in fixture of consecutive builds (five *failing*, two *healthy*, three *failing*), exactly two records are produced for that feature, and none for a feature that is *healthy* throughout.
- **SC-002**: For a called-out feature, a reader can name the last good run, the first bad run and the commits between them from the record alone, without opening run history, in 100% of the fixture cases for *failing*.
- **SC-003**: A record is produced within one day after the second consecutive build that calls a feature out.
- **SC-004**: Two runs over the same reports and episode record produce the same records (none new on the second).
- **SC-005**: A check fails on a checked-in fixture where the diagnosis's workflow holds a write permission that FR-010's writes do not need (or gives its agent step any write token, FR-005), or performs a write that FR-010 does not allow.
- **SC-006**: In a fixture where feature health's last good build is more than two days old, Board status calls the stale report out with exactly one row in *Waiting on you*, and the diagnosis produces a record for feature health itself on the first run that sees it stale (with *failing* evidence if feature health has run since its last good build, *not running* evidence if not), in feature health's own episode; the same holds when the feature-health reports cannot be read; a builder whose own kill switch is set produces no staleness row or record; and in a fixture where a builder stays stale for five days while its feature reads *idle*, exactly one record is produced (FR-006, FR-012).
- **SC-007**: Each failure branch (unreadable reports, unreadable episode record, an unreadable evidence item, the kill switch set) has a checked-in fixture, and none of them produces a record that reads as complete. The episode-record fixtures also cover three cases of FR-007: a first run (no episode record and no record ever posted: read as empty, the episode record is created before any diagnosis record is posted); a lost episode record (no episode record but a record has been posted: no record for any feature, and the notice says the episode record is missing and names the way back of FR-007a); and posted-record proof that cannot be read completely (no record for any feature, the episode record read as unreadable).
- **SC-008**: In fixtures of the Board status body, an "Updated" line more than two days old produces exactly one Roadmap comment per stoppage and one on recovery; a one-day gap or a set `WING_COMMANDER_BOARD_STATUS_PAUSED` produces none; and with the diagnosis's own kill switch set and Board status stale, exactly one Roadmap comment is produced.
- **SC-009**: In a fixture where the agent step fails, the record is still written and says the cause was not worked out; in a fixture where the called-out feature is the board loop, no backlog line is written; in a fixture with more features due than the agent step's daily cap (FR-008), every due feature's record is written that day and the uncovered ones say the cause was not worked out because of the daily limit; and in fixtures of a second run on the same UTC day (a manual start or a rerun) after an agent invocation that started, whether it succeeded or failed, and of a run that cannot tell whether one started that day, the agent step does not run, no record repeats one already posted (FR-007), and any record written says the cause was not worked out because of the daily limit (FR-008).
- **SC-010**: In a checked-in fixture whose gathered evidence and agent output hold a forged pipeline marker, a mention, a link that was not gathered and an entry for a feature that is not due, the posted records carry none of them live: the marker and the mention are inert, the ungathered link is dropped, the entry for the feature not due is ignored, and only the owner mention added by code notifies anyone (FR-005).

## Assumptions

- **Two consecutive builds** (issue question 1): a single bad build can be a one-off (a 429, a runner outage) that feature health's own windows already partly absorb; two builds cost one day of delay against far fewer records for transient trouble. The owner may choose one.
- **An episode ends after two consecutive non-called-out builds** (issue question 4), the same count that starts a diagnosis, so a feature flapping between *failing* and *healthy* from one build to the next does not get a new record each time.
- **One scheduled diagnosis run a day** (issue question 5), matching feature health's own daily cadence; a maintainer's manual start or a rerun may run it again the same day, but the agent step runs at most once per UTC day across all runs (FR-008, answered at clarify 2026-12-25). The agent step's tier is Sonnet (owner's choice, 2026-12-24, answered at clarify); its turn budget is the plan's to set.
- **Paused is not diagnosed**: the issue's goal names failing, quiet, not running and unreadable; a paused feature was paused by the owner on purpose.
- **Evidence from what the repository already records**: run listings, job results, annotations, commits and the records features already write. No new instrumentation is added to the features themselves.
- **Feature health's own build time** (its 15-minute limit) and the proof list's and merge evidence audit's builds are being fixed separately as pull requests; this feature depends on feature health building, and FR-012 covers the case where it does not.
- **The board loop's known stall** (resuming a line whose fix merged) and the "waiting on you" row for a stuck line are separate fixes in flight, not part of this feature.

### Out of scope

- Fixing anything a diagnosis finds. A record may lead to a fix; the diagnosis never makes one.
- Changing how spec 126 decides a feature's state, its call-outs, or its registry beyond naming, per entry, where the feature's own records can be read (FR-004).
- Diagnosing a step that failed inside a run that ended green (spec 126 leaves this out of scope too).
- Health or diagnosis for an adopter's wrappers.
- Changing spec 126's feature-health section of Board status or its contract; the record links live in the diagnosis block (FR-009).

## Clarifications

### Session 2026-12-25 (second round, reply on #1653)

- Q: When the stalled builder is feature health itself, what starts and ends its episode, and does FR-011 skip it? → A: A stale builder (any of the three) is diagnosed the first time the diagnosis sees it stale, read from the builder's own run history; FR-011's unreadable-reports skip does not apply, an unreadable episode record still stops it; the episode ends under FR-006 as written; evidence is FR-004's *failing* set if the builder has run since its last good build, *not running* if not; a builder whose own kill switch is set is not stale (FR-002, FR-011, FR-012).
- Q: Does a stale builder's staleness share its registry feature's episode? → A: Yes; one more diagnosable signal for that feature, one episode keyed by registry name (FR-012, Key Entities).
- Q: How does the record link appear on Board status? → A: A diagnosis block of Board status's own, written by its one writer, one line per feature with an open episode linking the newest record, also carrying the skipped, paused and cause-not-worked-out notices; spec 126's section and contract unchanged (FR-009).
- Q: Does FR-012 depend on the #1654 row, and which threshold? → A: FR-012 owns the call-out at cadence plus one interval since the last good build (more than 2 days for a daily report), as one "Waiting on you" row per stale report, built only if not already on main and never a second one (FR-012).
- Q: Does the diagnosis's kill switch stop the FR-015 check? → A: No; only `WING_COMMANDER_BOARD_STATUS_PAUSED` does. The check is its own job in the diagnosis's workflow (FR-013, FR-015, SC-008).

### Session 2026-12-25 (third round, reply on #1653)

- Q: When the daily agent budget cannot cover every due feature, are the uncovered features' records deferred or written the same day? → A: Written the same day; nothing is deferred. Only the agent step is capped: deterministic code picks at most a fixed number of due features for it, longest called out first (number set by the plan, listed in `docs/reference.md`); the others' records say the cause was not worked out because of the daily limit (FR-008, FR-014, SC-003, SC-009, Edge Cases).
- Q: Should FR-005 require untrusted-input framing and deterministic validation of the agent's output? → A: Yes, extended to the evidence: inputs framed as untrusted data, no write token and no web tools; output read as strict JSON for the given features only, links kept only when gathered, a failing entry loses only that feature's cause; everything the system did not write itself is made inert (mentions, HTML comments, pipeline markers, closing keywords) before posting, with the owner mention added by code outside it (FR-005, SC-010).

### Session 2026-12-25 (fourth round, reply on #1653)

- Q: When the episode record does not exist (the diagnosis's first run, or a store that was lost), is it read as empty or as unreadable under FR-011? → A: Option 1. Read as empty only while the diagnosis has never posted a record; once one has been posted, a missing episode record is unreadable and FR-011 skips every record, its notice saying the episode record is missing. The proof that a record was posted sits outside the episode record; if it cannot be read completely, the episode record is unreadable too. The first run creates the episode record before posting any record. The notice names the way back: a maintainer starts the diagnosis by hand once with an input that begins a fresh episode record; no schedule or agent sets it (FR-007, FR-007a, FR-011, SC-007, Key Entities).

### Session 2026-12-25 (fifth round, reply on #1653)

- Q: Should an episode whose feature's builder is still stale (FR-012) be kept open even when two consecutive feature-health builds read the feature not called out? → A: Option 1. Staleness counts as called out: an episode also starts when the diagnosis first sees the builder stale, does not end while the builder is stale, and builds read meanwhile do not count toward FR-006's two. This replaces the second round's "ends under FR-006 as written". The date first seen stale stands in for the first build that called the feature out (FR-004). A builder stale for five days while its feature reads *idle* gives one record (FR-004, FR-006, FR-012, SC-006, User Story 4, Key Entities).
- Q: Does FR-008's at-most-once-a-day cap apply to a maintainer's manual start (FR-007a) or a rerun on a day the scheduled diagnosis already ran? → A: Option 1. The schedule starts the diagnosis once a day; a manual start or rerun may run again the same day, with FR-007 keeping records from repeating. The agent step runs at most once per UTC day across all runs: a started invocation counts even if it failed, and when the system cannot tell whether one ran, it does not run; records written without it say the cause was not worked out because of the daily limit. Runs never overlap. A fresh episode record (FR-007a) writes one new record for each feature still called out (FR-007a, FR-008, SC-009, Assumptions).

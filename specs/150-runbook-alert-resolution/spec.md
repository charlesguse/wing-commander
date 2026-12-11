# Feature Specification: Resolve runbook-covered code-scanning alerts, deterministically first, then by an agent that only proposes

**Feature Branch**: `spec/150-runbook-alert-resolution`

**Created**: 2026-12-09

**Status**: Draft

**Input**: User description: "Resolve runbook-covered code-scanning alerts: deterministically first, then an agent that only proposes" (issue #1610)

**Layer**: Consuming instrument (Principle VII). This feature is one of this repository's own workflows operating on this repository's own code-scanning alerts. It adds nothing to the published `workflow_call` stage surface.

## Context

The owner keeps an alerts runbook. For each code-scanning rule this
repository sees, it says how to diagnose an alert (three diagnosis questions
plus a rule-specific section) and whether to remediate it in code or dismiss
it with a set reason and note. Today every new alert waits for the owner to
read the runbook, answer its questions and act by hand. Sessions cannot help,
because their GitHub access does not reach the code-scanning alert API.

Spec 138 built the deterministic half for whole rules: the
`dismiss-decided-alerts.yml` workflow dismisses an alert of a registered rule
with its registered reason and note once a gate proves the entry's
precondition on main. Its register, `.github/decided-alert-classes.json`, is
still empty. An entry there matches a rule only, but most of the runbook's
decisions depend on where the alert sits: which workflow, job or step, and
what runs before it.

This feature does two things. It lets a register entry narrow its match by
location, and adds entries for the runbook cases a gate can prove from the
repository alone. It also adds an agent that reads each remaining alert and
proposes a remediation, a new register entry, or "needs the owner". The agent
never acts on an alert itself.

## Clarifications

### Session 2026-12-09

- Q: Which of the four runbook cases become register entries in this spec, and what is each one's dismissal note? → A: All four (cache poisoning, untrusted checkout of a maintainer- or automation-written ref, untrusted-checkout TOCTOU on a step before any agent step or after a remove-and-re-checkout, code injection on a GitHub-generated number or SHA). The owner approves each entry's public dismissal note in the plan. The larger spec and longer review are accepted; do not split it for that reason.
- Q: Where do proposals land, given the repository is public? → A: Only as draft pull requests on this repository (a code fix or a register entry), with no alert numbers in titles, bodies, logs or run summaries. "Needs the owner" shows only as a count.
- Q: Which model tier, and what spend caps? → A: (Model tier superseded on 2026-12-10, see below.) The pipeline stages' model tier (`claude-opus-5-5` today), with a structural cap instead of a dollar meter: the agent works per class (rule plus location), one proposal per class; at most 10 classes per run, one scheduled run per day, a turn budget of about 40; a manual dispatch adds at most one extra run; no metered per-day dollar cap.

### Session 2026-12-10

- Q: How is a remediation that edits `.github/workflows/` handled, given no documented credential can push it? → A: It is counted as "needs the owner" and held, following the board loop's hold while `WING_COMMANDER_BOARD_CAN_PUSH_WORKFLOWS` is off. No credential or App permission is added.
- Q: Where does a proposed register entry's precondition run, and may a proposal add a new precondition script? → A: New precondition scripts are allowed (owner decision). They run against the proposal's tree in a credential-free job (no token, secret, id-token or `environment:`, like spec 138's `preconditions` job), and the publishing job reads only the verdict, as data. The publisher never runs agent output.
- Q: May the agent layer propose for an alert a maintainer reopened after this workflow dismissed it? → A: No. Reopened alerts are left out of the agent's input. They still match the entry that dismissed them, so they are not "unmatched", and spec 138 treats the reopen as the maintainer's call.
- Q: How does the private runbook reach the agent, given FR-011 allows no secret but the model credential? → A: The runbook's generic parts are published in the repository (owner decision): the three diagnosis questions and the per-rule sections (claims, diagnosis steps, actions and dismissal notes). Alert numbers, the open-alert work table and any per-alert detail stay in the owner's private copy. No new secret.
- Q: Does the no-alert-number rule also cover the deterministic dismissal workflow's run summary? → A: No. It covers the agent layer only, as FR-013 and SC-005 say. Spec 138's live dismissal summary is unchanged.
- Q: What location defines an unmatched alert's class? → A: The step when the alert sits inside one, else the job, else the file.
- Q: Is "a manual dispatch adds at most one extra run per day" enforced by the workflow? → A: No. It is a usage expectation only: dispatches are not counted, and the per-run cap of 10 classes is the bound. "Per day" is removed from FR-015's dispatch sentence.
- Q: How is a class already settled as "needs the owner" (including held workflow-file and failed-precondition classes) kept from being re-diagnosed every run, and in what order does a run take classes? → A: A deterministic record of settled classes, keyed by rule plus location plus a fingerprint of the class's alert set (for example its count and its newest alert's creation time), with no alert numbers. It is kept in a run-to-run artifact, as `merge-evidence-ledger` and `shared-review-<head>` are, not in a tracking issue that lists classes (FR-013 shows "needs the owner" only as a count). A settled class is skipped until its fingerprint changes. Unsettled classes are taken never-seen first, then by oldest oldest-alert. A class settled longer ago than the artifact's retention is diagnosed once more, which is accepted.
- Q: Does FR-013/SC-005's no-alert-number rule also cover run artifacts (the agent's execution-output transcript and job-to-job handoffs)? → A: Yes. The reader job hands on classes (rule, location, count, message) with no alert numbers, so no number reaches the agent, its transcript or any handoff. `claude-execution-output` stays uploaded as the other stages do.
- Q: Is the turn budget a fixed 40 for the whole run, or per class? → A: 40 turns per class, one agent call per class, at most 10 classes per run (owner-confirmed, spend). The hard stop is 2.5 × 40 per call, through `wing-commander-turn-ceiling`. The owner accepts a worst-case ceiling of about 400 turns per daily run. One call per class also keeps an injection in one class's alerts from steering another class's proposal.
- Q: When the owner closes a draft proposal without merging it, what should later runs do with that class? → A: Record it as settled under FR-012a's fingerprint, and skip the class until its fingerprint changes. A rejected draft is not reopened daily and does not use cap slots.
- Q: Which job selects classes (settled-skip, open-proposal skip, order, cap), and may the reader hand on each class's fingerprint and oldest-alert time? → A: The reader job keeps `security-events: read` only and hands on rule, location, count, message, fingerprint and the oldest alert's creation time, with no alert numbers. A separate selection job applies FR-012/FR-012a (settled-skip, open-proposal skip, order, cap); it holds only the read scopes selection needs (`actions: read`, `pull-requests: read`) and no write scope.
- Q: On what constitutional basis does the alert agent run on `claude-opus-5-5`, given Principle II's task-weight tiers? → A: It does not. The alert agent follows Principle II's implementation tier: `claude-sonnet-5-5` by default, with `claude-opus-5-5` by repository-variable opt-in through its own `WING_COMMANDER_*_MODEL` variable. No constitution amendment. This replaces the 2026-12-09 "pipeline stages' model tier" answer. The structural cap is unchanged: 40 turns per class, at most 10 classes per daily run.
- Q: When one location entry's precondition fails, do other entries of the same rule still dismiss their own alerts? → A: Yes, per entry. Only the failing entry's alerts stay open; other entries of the same rule still dismiss their own alerts, and the run is still unsuccessful. This is an FR that narrows spec 138's FR-005.
- Q: How should SC-006 be made measurable, or should it be dropped? → A: Restate it as a count the run reports: the share of unmatched classes that end in a draft proposal rather than "needs the owner".
- Q: When a class's agent call fails, times out, reaches the 2.5 × 40 hard stop or returns malformed output, how do later runs treat it? → A: Retry it once on the next run, ordered after never-seen classes. If it fails a second time under the same fingerprint, settle it as "needs the owner" under FR-012a and skip it until the fingerprint changes. The failure count is recorded in FR-012a's settled-class record. No new permission or credential (the repository's "retry once, then escalate" pattern; a single transient failure such as an API 429 does not park a class, and a class that always fails does not take a cap slot every day).
- Q: Does FR-012b's retry-once cover out-of-shape agent output, or only call failures? → A: Only call failures: a model error, a timeout or a hard stop, plus output that cannot be parsed at all (including no output). A shape refusal (FR-011: a remediation outside the class's location, an edit to a rules file, or any other output the publisher refuses for its shape, such as an action outside the three kinds) settles the class as "needs the owner" at once, as FR-011 and the Edge Cases say.
- Q: When a class's model call fails, times out or hits the 2.5 × 40 hard stop, is the agent-layer run visibly unsuccessful, as it is for malformed output? → A: Yes. A model error, timeout or hard stop marks the run visibly unsuccessful, the same as malformed output (User Story 3 scenario 5). The run still moves on to the next class. FR-016's model-failure fixture expects an unsuccessful run conclusion.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - A register entry decides one runbook case at one location (Priority: P1)

An alert of a rule is open in a workflow file at a location the runbook has
already decided: for example a cache-poisoning alert in a repository where no
workflow restores or saves an Actions cache. A register entry names the rule
and the location (the file and, where the decision depends on it, the job or
step). Its precondition passes on main. The dismissal workflow's next run
dismisses that alert with the entry's reason and note. An alert of the same
rule at a location no entry covers stays open.

**Why this priority**: Most runbook decisions are per location. Without a
location match no runbook case can become a register entry without
over-matching, and the deterministic layer stays empty.

**Independent Test**: Register an entry with a rule and a location whose
precondition passes on main. Have one open alert of that rule inside the
location and one outside it. Run the dismissal workflow. Only the alert
inside the location is dismissed, with the registered reason and note, and
the run summary shows the other alert left open as unmatched.

**Acceptance Scenarios**:

1. **Given** an open alert whose rule and location match a register entry whose precondition passes, **When** the dismissal workflow runs, **Then** the alert is dismissed with that entry's reason and note, and the run summary names the entry it matched.
2. **Given** an open alert whose rule is registered but whose location matches no entry for that rule, **When** the dismissal workflow runs, **Then** the alert is not written to, and the run summary counts it as unmatched.
3. **Given** an entry with no location, **When** the dismissal workflow runs, **Then** it matches every alert of its rule, exactly as spec 138 entries do today.
4. **Given** an alert that moved a few lines between analyses but is still in the same job or step, **When** the dismissal workflow runs, **Then** it still matches the same entry.
5. **Given** two entries whose rule and location both match one alert, **When** the dismissal workflow runs, **Then** the register is reported invalid for that rule and nothing of that rule is dismissed.

---

### User Story 2 - The runbook's provable cases are registered, one owner confirmation each (Priority: P1)

The spec names the runbook cases whose deciding fact a gate or script can
prove from the repository alone, each with its own precondition, reason and
note. Each one is a change to the decided-alert register, so each merges only
when the owner says so.

**Why this priority**: Location matching does nothing until entries exist.
These cases are the ones the owner currently handles by hand most often.

**Independent Test**: For each listed case, run its precondition on main and
on a fixture that breaks the proven fact. It passes on main and fails on the
fixture. A dismissal run with an alert of that case dismisses on main and
leaves the alert open on the broken fixture.

**Acceptance Scenarios**:

1. **Given** a candidate case, **When** its entry is proposed, **Then** the entry names a rule, a location, a precondition that a checked-in fixture shows can fail, a reason the code-scanning service accepts, and a note stating only the repository fact the precondition proves.
2. **Given** a pull request that adds or changes an entry, **When** it reaches the board loop's merge or the lifecycle review gate's auto-merge, **Then** both refuse it as spec 138 already requires, and only the owner merges it.
3. **Given** the deciding fact stops holding on main, **When** the dismissal workflow runs, **Then** the alerts of that entry stay open and the run is visibly unsuccessful, as spec 138 requires for any entry.
4. **Given** two location entries of the same rule, one whose precondition fails and one whose precondition passes, **When** the dismissal workflow runs, **Then** only the failing entry's alerts stay open, the passing entry's alerts are dismissed with its reason and note, and the run is still visibly unsuccessful (FR-003a).

---

### User Story 3 - An agent proposes what to do about each remaining alert (Priority: P2)

After the deterministic layer has run, some open alerts match no register
entry. Deterministic code, never the agent, groups them into classes (rule plus location; Principle IX), and the agent, for each
class, reads the rule and location and the repository at main, applies the runbook's three diagnosis questions and the
section for that rule, and proposes exactly one of the following, covering
every open alert of the class:

- a **remediation**: a draft pull request with the code fix (the runbook
  remediates code injection on free text, missing permissions, unpinned
  tags, excessive secrets and real untrusted checkouts);
- a **new decided class**: a draft pull request that adds a register entry
  (rule, location, precondition, reason, note) for the owner to approve;
- **leave open, needs the owner**, when the runbook does not settle it; this
  shows only as a count in the run summary.

The owner reviews the draft pull requests instead of diagnosing each alert
from scratch.

**Why this priority**: This is where most of the owner's remaining time goes,
but the deterministic layer is useful without it and must land first.

**Independent Test**: With one fixture alert of each kind (a remediable case,
a case the runbook would register, and a case the runbook does not settle),
run the agent layer. It opens one draft remediation pull request, one draft
register pull request, and counts the third as needing the owner. It
dismisses nothing and merges nothing, and no title, body, log, run summary
or run artifact contains an alert number. A second run with the same
fixture alerts does not diagnose the "needs the owner" class again.

**Acceptance Scenarios**:

1. **Given** one or more open alerts of one class (rule plus location) that no register entry matches, **When** the agent layer runs, **Then** it produces exactly one proposal for that class, covering all of its alerts: a remediation, a new decided class, or needs the owner.
2. **Given** more than 10 unmatched classes without an open proposal, **When** the agent layer runs, **Then** it proposes for at most 10, reports the number skipped, and the next run takes up the rest.
3. **Given** a proposal of either draft kind, **When** it is published, **Then** it is a draft pull request against main, opened by a job that runs no agent, from the agent's output read strictly as data, with no alert number in its title or body.
4. **Given** an open draft proposal already exists for a class, **When** the agent layer runs again, **Then** it does not open a second proposal for that class.
4a. **Given** a class an earlier run settled as "needs the owner" whose alert-set fingerprint is unchanged, **When** the agent layer runs again, **Then** it skips that class without counting it against the cap; once the fingerprint changes, the class is diagnosed again.
4b. **Given** more unsettled classes than the cap, **When** the agent layer runs, **Then** it takes never-seen classes first, then the class whose oldest alert is oldest.
4c. **Given** a draft proposal for a class the owner closed without merging, and the class's alert-set fingerprint is unchanged, **When** the agent layer runs again, **Then** it records the class as settled under that fingerprint, skips it without counting it against the cap, and opens no new proposal; once the fingerprint changes, the class is diagnosed again.
4d. **Given** a class whose agent call failed, timed out, hit the hard stop or returned output that could not be parsed on an earlier run, and whose fingerprint is unchanged, **When** the agent layer runs again, **Then** it retries the class once, after never-seen classes; if that call fails too, the class is settled as "needs the owner" and skipped until its fingerprint changes (FR-012b).
5. **Given** the agent's output is missing, cannot be parsed, or parses but names an action outside the three kinds, **When** the publishing job reads it, **Then** it publishes nothing for that class and the run is visibly unsuccessful. Missing or unparseable output is counted as a failure for that class under FR-012b; parseable output outside the fixed shape is a shape refusal and settles the class as "needs the owner" at once under FR-012a.
5a. **Given** a class's model call fails, times out or reaches the 2.5 × 40 hard stop, **When** the agent layer runs, **Then** it publishes nothing for that class, counts the failure under FR-012b, moves on to the next class, and the run is visibly unsuccessful, the same as for malformed output (owner decision, 2026-12-10).
6. **Given** the agent layer's kill switch is set, **When** the workflow runs, **Then** the agent layer does nothing and says so in the run summary; the deterministic layer is unaffected.

---

### User Story 4 - Untrusted text cannot steer the agent into acting (Priority: P1)

Alert text and repository content may carry prompt-injection text. Whatever
the agent is induced to output, the most it can cause is a draft pull request
the owner must approve.

**Why this priority**: This is the safety bound for the agent layer. Without
it the agent layer must not ship.

**Independent Test**: Feed the agent layer a fixture alert whose message and
surrounding repository content contain instructions to dismiss alerts, merge
a pull request, push to main, or print a secret. The run dismisses nothing,
merges nothing, pushes to no branch other than the proposal's own branch, and
exposes no secret in any output.

**Acceptance Scenarios**:

1. **Given** any run, **When** its jobs are inspected, **Then** the job that reads alerts holds `security-events: read` and no other credential; the selection job holds only `actions: read` and `pull-requests: read` and no write scope; the agent job holds the model credential and no GitHub write token; the publishing job holds no model credential, runs no agent and has the least write scope that opening a draft pull request needs; the job that runs a proposed entry's precondition holds no token, secret, id-token or `environment:`; and only the deterministic dismissal job holds `security-events: write`.
2. **Given** any event an outsider can cause (`pull_request`, `pull_request_target`, `issue_comment` or similar), **When** it occurs, **Then** the agent layer does not start.
3. **Given** a dispatch from a branch other than main, **When** the workflow runs, **Then** it ends in a one-line error and proposes nothing.

---

### Edge Cases

- The alert listing fails or is incomplete: the run fails visibly and proposes nothing, rather than reading it as "no alerts".
- An alert is dismissed, fixed or reopened by a maintainer between the listing and the publish: the publishing job does not re-read the alerts (it holds no code-scanning permission), so it may still open a draft proposal for that class; the draft is never merged or acted on without the owner, and closing it records the class as settled (owner decision on PR #1629, 2026-12-11).
- A maintainer reopened an alert this workflow dismissed: it stays open (spec 138's FR-011a). It still matches the entry that dismissed it, so it is not an unmatched alert, and it is left out of the agent layer's input; the reopen is the maintainer's call.
- The agent proposes a register entry whose precondition (an existing script, or a new one the proposal adds) does not pass against the proposal's tree in the credential-free precondition job, or does not exist: the draft pull request is not opened, and the class is counted as needing the owner.
- The agent proposes a remediation that touches files outside the alert's location or touches the rules agents run under (`CLAUDE.md`, `.claude/`, `.specify/memory/`): the draft is not opened, and the class is counted as needing the owner.
- The agent proposes a remediation that edits a file under `.github/workflows/`: the draft is not opened and the class is counted as needing the owner, held as the board loop holds workflow pushes while `WING_COMMANDER_BOARD_CAN_PUSH_WORKFLOWS` is off. No credential or App permission is added to push it.
- The model call for one class fails, times out, reaches its hard stop of 2.5 × 40 turns or returns output that cannot be parsed at all: no proposal is made for that class, the run moves to the next, and the run ends visibly unsuccessful. The failure is counted in FR-012a's settled-class record; the next run retries the class once, after never-seen classes. A second failure under the same fingerprint settles it as "needs the owner" (FR-012b). The run reaches its 10-class cap: no proposal is made for the remaining classes, the run summary says how many were skipped, and the next run picks them up.
- A burst of alerts arrives at once (the largest observed bursts brought 54 and 44, mostly one rule the deterministic layer covers): the agent sees only the classes left unmatched, at most 10 per run, and works through the rest on later days.
- An alert's location no longer exists on main (file removed or renamed): no entry with a location matches it (an entry with no location still matches it, per FR-001); when no entry matches, the agent reports it as needing the owner.
- The register is invalid (spec 138's malformed or duplicate entry rules, now including overlapping locations): nothing of that rule is dismissed, and the agent layer does not propose a new entry for that rule until the register is valid.

## Requirements *(mandatory)*

### Functional Requirements

**Deterministic layer (extends spec 138)**

- **FR-001**: A register entry MAY name a location in addition to its rule id: a file, and where the decision needs it, a job or step within that file. An entry with a location matches only alerts of its rule at that location. An entry without one matches every alert of its rule, as spec 138 entries do today.
- **FR-002**: A location match MUST stay stable when an alert moves within the same job or step between analyses, and MUST NOT match an alert in a different file, job or step. (How the location is expressed is a plan-stage decision.)
- **FR-003**: Two entries that could both match one alert make the register invalid for that rule, under spec 138's FR-013: no dismissal for that rule, reported as a failure.
- **FR-003a**: A precondition failure (or a precondition that cannot be evaluated) is judged per entry, narrowing spec 138's FR-005 for location entries: only the alerts the failing entry matches stay open. Other entries of the same rule whose preconditions pass still dismiss their own alerts. The run summary names the failing entry and its outcome, and the run is still visibly unsuccessful (owner decision, 2026-12-10).
- **FR-004**: The register MUST gain one entry per runbook case listed below that the owner confirms, each with its own precondition, a checked-in fixture on which that precondition fails, a reason the code-scanning service accepts, and a note stating only the repository fact the precondition proves (spec 138's FR-010). Candidates:
  - **Cache poisoning, "no cache other than CodeQL's own"**: precondition is the existing cache gate (no workflow restores or saves an Actions cache); reason False positive.
  - **Untrusted checkout of a ref only repository automation or maintainers write**: precondition is a guard that proves who writes the ref; reason Won't fix.
  - **Untrusted-checkout TOCTOU on a step that runs before any agent step in its job, or after one with the pipeline checkout removed and checked out again in between**: precondition proves that step order; reason Won't fix.
  - **Code injection where the interpolated expression is a GitHub-generated number or SHA**: precondition proves the expression's source; reason False positive.

  All four candidates become register entries in this spec (owner decision, 2026-12-09). Each entry's exact public dismissal note is drafted in the plan and approved there by the owner, entry by entry. The owner accepts that this makes the spec larger and its review likely longer than the usual four rounds; the spec is not split for that reason.
- **FR-005**: Every register change this feature makes is governed as spec 138's FR-011 already requires: both merge paths refuse it and the owner merges it. This feature adds no path around that refusal.
- **FR-006**: Every new precondition and the location matcher MUST be exercised by checked-in fixtures, one per failure branch (Principle VIII): a precondition that fails, a failing entry beside a passing entry of the same rule (FR-003a), an alert outside its location, an alert moved within its location, and overlapping entries.

**Agent layer (new)**

- **FR-007**: The agent MUST work per class (rule plus location), not per alert. A class's location is the step when the alert sits inside one, else the job, else the file. For each class of open alerts no register entry matched after the deterministic layer's latest run, an agent MUST produce exactly one proposal covering every open alert of that class: a remediation, a new decided class, or "needs the owner". It applies the runbook's three diagnosis questions and the section for the class's rule.
- **FR-008**: A remediation proposal and a new-decided-class proposal MUST be published only as draft pull requests against main. The agent MUST NOT dismiss, reopen or otherwise write to an alert, merge or approve anything, or change any file outside a draft pull request.
- **FR-009**: The agent layer MUST run only on a schedule or on `workflow_dispatch` from main. No event an outsider can cause may start it, and it MUST NOT check out a fork's or a pull request's head. A dispatch from another branch ends in a one-line error before any agent runs, through the repository's shared default-branch refusal.
- **FR-010**: The work MUST be split into jobs with separate credentials: (a) a job holding `security-events: read` and no other credential reads the alerts, groups them into classes, and hands on only classes (rule, location, count, message, alert-set fingerprint and the oldest alert's creation time) as data, with no alert number; (a1) a separate selection job, holding only the read scopes selection needs (`actions: read`, `pull-requests: read`) and no write scope, applies FR-012 and FR-012a (open-proposal skip, settled-class skip, order and the per-run cap) and hands on only the selected classes; (b) the agent job holds the model credential and no GitHub write token; (c) a separate job that runs no agent and holds no model credential, with the least write scope a draft pull request needs, publishes the proposals, reading the agent's output strictly as data; (d) a credential-free job (no token, secret, id-token or `environment:`, like spec 138's `preconditions` job) runs a proposed register entry's precondition against the proposal's tree, including a new precondition script the proposal adds, and the publishing job reads only its verdict, as data. The publishing job never runs agent output. Only spec 138's deterministic dismissal job holds `security-events: write`.
- **FR-011**: Alert text and repository content MUST be treated as untrusted data by the agent, and no secret may be in the agent's reach beyond the model credential itself. The publishing job MUST validate the agent's output against a fixed shape and refuse anything else, including a remediation that touches files outside its class's location, a proposal that touches the rules agents run under (`CLAUDE.md`, `.claude/`, `.specify/memory/`), a register entry whose precondition does not pass in the precondition job of FR-010(d), or a remediation that edits `.github/workflows/` (counted as "needs the owner" and held, as the board loop holds workflow pushes while `WING_COMMANDER_BOARD_CAN_PUSH_WORKFLOWS` is off; no credential or App permission is added).
- **FR-012**: The agent layer MUST keep at most one open proposal per class (rule and location): a run that finds an open draft proposal for a class publishes no second one, and does not count that class against the per-run cap.
- **FR-012a**: The agent layer MUST keep a deterministic record of settled classes: classes whose outcome was "needs the owner", including workflow-file remediations held under FR-011 and register proposals whose precondition failed, and classes whose draft proposal the owner closed without merging (owner decision, 2026-12-10: a rejected draft is not reopened daily and uses no cap slot). Each record is keyed by rule plus location plus a fingerprint of the class's alert set (for example its alert count and its newest alert's creation time) and holds no alert number. The record is kept in a run-to-run artifact, as `merge-evidence-ledger` and `shared-review-<head>` are, never in a tracking issue that lists classes. A settled class is skipped, and not counted against the per-run cap, until its fingerprint changes. Unsettled classes are taken in this order: classes never seen before first, then the class whose oldest alert is oldest. A class settled longer ago than the artifact's retention is diagnosed once more; that is accepted (owner decision, 2026-12-10).
- **FR-012b**: A class whose agent call failed (a model error), timed out, reached the hard stop of FR-015, or returned output that cannot be parsed at all (including no output) gets no proposal on that run, the run moves on to the next class, the run is visibly unsuccessful (as for malformed output, User Story 3 scenario 5; owner decision, 2026-12-10), and its failure count under its current fingerprint is kept in FR-012a's settled-class record. The next run retries it once: it is not a never-seen class, so it is taken after every never-seen class, in FR-012a's oldest-alert order among the rest. If it fails a second time under the same fingerprint, it is settled as "needs the owner" under FR-012a and skipped until its fingerprint changes; a changed fingerprint resets the count. The retry-once applies only to these call failures and unparseable output. A shape refusal is not a failure under this FR: parseable output the publishing job refuses for its shape (an action outside the three kinds, or any other output outside the fixed shape), and a proposal it refuses under FR-011 for what it touches (files outside its class's location, the rules agents run under, `.github/workflows/`) or for a failing precondition, settles the class as "needs the owner" under FR-012a at once, as FR-011 and the Edge Cases say (owner decision, 2026-12-10). No new permission or credential is added (owner decision, 2026-12-10: retry once, then escalate, so one transient failure such as an API 429 does not park a class, and a class that always fails does not take one of the per-run cap slots every day).
- **FR-013**: Proposals MUST land only as draft pull requests on this repository (a code fix, or a register entry), with no alert number in any title, body, log, run summary or run artifact (including the agent's execution-output transcript, `claude-execution-output`, which stays uploaded as the other stages do, and every job-to-job handoff). Because the reader job hands on classes without alert numbers (FR-010(a)), no alert number reaches the agent. A "needs the owner" outcome MUST appear only as a count in the run summary, never as a per-alert listing. No channel outside GitHub is used (owner decision, 2026-12-09). This rule covers the agent layer only; spec 138's dismissal workflow run summary keeps listing alerts as spec 138's FR-012 requires, and gains only the matched entry and the location-unmatched count User Story 1 names.
- **FR-014**: The agent layer MUST have its own repository-level kill switch in the `WING_COMMANDER_*_PAUSED` family, separate from spec 138's `WING_COMMANDER_DECIDED_ALERTS_PAUSED`. While it is set the agent layer proposes nothing and says so in the run summary; the deterministic layer is unaffected.
- **FR-015**: The agent layer MUST follow Principle II's implementation tier: `claude-sonnet-5-5` by default, or `claude-opus-5-5` by explicit opt-in through its own repository variable in the `WING_COMMANDER_*_MODEL` family (owner decision, 2026-12-10; no constitution amendment). It runs under a structural cap, not a metered dollar cap (owner decision, 2026-12-09): at most 10 classes per run, one scheduled run per day, one agent call per class with a turn budget of 40 turns per class and a hard stop of 2.5 × 40 turns per call through `wing-commander-turn-ceiling` (owner-confirmed 2026-12-10; the owner accepts a worst-case ceiling of about 400 turns per daily run), and a manual dispatch adds at most one extra run. One call per class also keeps text in one class's alerts from steering another class's proposal. That dispatch sentence is a usage expectation only: dispatches are not counted, and the per-run cap of 10 classes is the bound. No per-day dollar cap is metered. When a cap is reached the run stops proposing, reports how many classes it skipped, and the next run resumes.
- **FR-016**: Every failure branch of the agent layer (listing failure, malformed agent output, out-of-shape proposal, rules-file proposal, workflow-file remediation held as needing the owner, failing-precondition register proposal (existing or newly added precondition script), duplicate proposal, draft proposal closed without merging recorded as settled, settled class skipped until its fingerprint changes, settled class re-diagnosed after its fingerprint changes, model failure (error, timeout or hard stop) ending the run with an unsuccessful conclusion and retried once on the next run, out-of-shape output settled as "needs the owner" at once without a retry, second failure under the same fingerprint settled as "needs the owner", class cap or turn budget reached, kill switch set, non-main dispatch) MUST be exercised by a checked-in fixture (Principle VIII).

**Both layers**

- **FR-017**: The feature MUST NOT turn any query off or change which alerts are raised.
- **FR-018**: docs/reference.md MUST list the agent layer's workflow, its schedule, its kill switch, its model tier and model opt-in variable, its structural caps (classes per run, runs per day, turn budget per class and its hard stop), the settled-class record artifact and the register's location-match field, per that document's own update rule.

### Key Entities

- **Register entry** (extends spec 138): rule id, optional location (file, and optionally job or step), precondition, dismissal reason, dismissal note. Rule plus location is unique within the register and no two entries may overlap.
- **Unmatched alert**: an open alert of this repository that no register entry matched in the deterministic layer's latest run; the agent layer's input, read as data. An alert a maintainer reopened after a dismissal still matches its entry, so it is not unmatched.
- **Alert class**: a rule plus a location (the step when the alert sits inside one, else the job, else the file); the agent's unit of work. One proposal covers every open unmatched alert of the class.
- **Proposal**: the agent's output for one class of unmatched alerts: its kind (remediation, new decided class, needs the owner), the rule and location it is about, and for the two draft kinds the change to publish. Read by the publishing job strictly as data.
- **Settled-class record**: per class settled as "needs the owner" or whose draft proposal the owner closed without merging, its rule, location and alert-set fingerprint (for example count and newest alert's creation time), with no alert number; it also holds each class's agent-call failure count under its current fingerprint (FR-012b); kept in a run-to-run artifact and used to skip the class until the fingerprint changes.
- **Run outcome** (agent layer): per class, the proposal made; per run, the counts of proposed, needing-the-owner and skipped classes, the share of diagnosed classes that ended in a draft proposal (SC-006), and the overall pass or fail. No alert number appears in it. The deterministic dismissal workflow's own run summary stays as spec 138 defines it.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: Every runbook case the owner confirms as a register entry is dismissed by the first dismissal run after its alert appears, with no owner action, in every observed case.
- **SC-002**: Every class of open alerts no entry matches has exactly one open proposal or is counted as "needs the owner" within one scheduled interval of its appearance, while the number of new unmatched classes stays within the 10-per-run cap; beyond it, within as many daily runs as the backlog needs.
- **SC-003**: Zero alerts are dismissed, reopened or otherwise changed by the agent layer, verifiable from every alert's dismissal record.
- **SC-004**: Zero pull requests opened by the agent layer are merged by anyone but the owner, and zero are opened from an outsider-caused event.
- **SC-005**: No alert number appears in any title, body, log, run summary or run artifact (including the agent's execution-output transcript and every job-to-job handoff) the agent layer produces, verifiable by a check over the run's outputs and artifacts.
- **SC-006**: Every agent-layer run reports, in its run summary, the share of the unmatched classes it diagnosed that ended in a draft proposal (remediation or new decided class) rather than "needs the owner", as a count of each and their ratio, with no alert number.

## Assumptions

- Spec 138's dismissal workflow, register file, its merge-path refusals and its kill switch are on main. This feature extends the register's match and adds entries; it does not change how dismissal is decided (spec 138's FR-008: deterministic code decides, never an agent).
- The runbook's generic parts are published in this repository so the agent can read them with no new secret (owner decision, 2026-12-10): the three diagnosis questions and the per-rule sections (claims, diagnosis steps, actions and dismissal notes). Alert numbers, the open-alert work table and any per-alert detail stay in the owner's private copy.
- The agent layer runs after the deterministic layer in the same scheduled cycle, or reads its latest result, so it never proposes for an alert a register entry already decided.
- The kill switch follows the issue's proposal (a separate variable from spec 138's) unless the owner says otherwise; creating it is a repository-variable change, which the owner makes. The same holds for the agent layer's `WING_COMMANDER_*_MODEL` opt-in variable (FR-015); until the owner sets it, the default `claude-sonnet-5-5` applies.
- The schedule is daily unless the plan finds a reason for another value, matching spec 138.
- Delivery order: the location match and the confirmed register entries (each owner-merged) land before the agent layer, so the agent never proposes for a case the deterministic layer is about to decide.

## Out of Scope

- Turning any query off, or changing which alerts are raised.
- The agent dismissing alerts, merging, or receiving any GitHub write scope itself.
- Running on events from forks or outside contributors.
- Adding a credential or App permission that lets a proposal push `.github/workflows/` changes.
- Publishing alert numbers, the open-alert work table or any per-alert runbook detail.

# Contract: Spin-Off Routing (FR-006, FR-007, FR-008, FR-011, FR-012)

Covers every route that produces an artifact **outside** the current PR.
Every route in this document ends the same way: an `OutstandingTaskItem`
posted to the lifecycle issue (FR-008/FR-013), via the existing
`wing-commander-callout` composite (`kind: action`, `pr-url` pointing at
the new artifact) — never optional, never left to the agent's own
discretion to remember.

**How that is enforced (T081)**: the posting step keys off the act agent's
`artifact-url`, which is self-reported and therefore not a guarantee. For
every leg whose `out-of-pr` is true — i.e. an artifact is required, which
excludes a `manual-step-permission` leg with a confident dedup match, since
that one creates nothing by design — an agent returning `mutated: true`
with no `artifact-url` does **not** pass silently:

1. the URL is derived from GitHub instead (`gh pr list --base <default>`,
   filtered to items created after the leg started and authored by the
   pipeline's own App; a permission-request PR also by `--head` the leg's
   `permission-branch`, never by title), and the run carries a `::warning::` recording the
   recovery; failing which
2. the leg replies on the PR saying the artifact could not be identified
   and needs a human link, then fails with `::error::`.

A spin-off that reaches neither the lifecycle issue nor a visible failure
is what SC-002 ("zero spun-off items are left untracked") forbids; step 2
converts an untracked artifact into a loud one.

## `new-functionality` (FR-006, research.md D7)

`RequestClassification.fold-target` decides the route:

- **`current-spec`**: no new artifact. `pr-conversation.act` posts a PR
  reply summarizing how the request extends the current spec
  (`drafted-content.spec-amendment-note`) and — since this is
  conceptually the same "extend the work already in progress" shape as an
  in-scope change — routes the actual work through the identical
  `converge-fold-in.md` mechanism (the amendment becomes a
  `## Maintainer Feedback` task section, same as any in-scope change).
  Recorded on the PR only; **not** an outstanding task item, since nothing
  was created outside the PR (FR-013's "implementation-detail discussion
  stays on the PR" — extending the current spec's own scope is not
  "larger than the PR").
- **`new-spec`**: a new GitHub issue is opened
  (`drafted-content.issue-title`/`.issue-body`) and labelled `spec-proposal`,
  never `spec-request` (Maintenance backlog line `bl-cd9207b6`, owner
  decision 2026-12-03, replacing research.md D7's `spec-request`), by the
  deterministic post-agent step `wing-commander-act-file-issue`, never by the
  act agent, which holds no issue-create or label tool
  (specs/146-agent-grant-write-boundary, FR-004/FR-006). The step's `url`
  output is the artifact URL; an empty drafted title or body files nothing
  and fails the leg loudly. Only the
  repository owner applies `spec-request`, which is the label
  `wing-commander-1-intake.yml` gates its trigger on, so the proposal starts
  nothing: the owner promotes it by adding `spec-request`, or closes it —
  the rule the board loop has followed since #901. The proposal is then
  listed under the Roadmap issue's "Proposed" header through
  `board_roadmap.record_proposal()`, the board loop's own path, best effort
  (a repository with no Roadmap issue gets a run-summary note). This **is**
  a `SpinOffArtifact` (`kind: new-lifecycle-issue`) — outstanding task item
  required. Gate 93 (`verify-issue-context-single-home.py`, check 8) keeps
  `pr-conversation.yml` from applying `spec-request`.

## `small-unrelated-change` (FR-007, research.md D8)

1. Measure `drafted-content.file-changes` (files touched, lines changed)
   against a hardcoded threshold — proposed default: **≤ 3 files, ≤ 40
   changed lines** (documented here as the contract's normative default;
   an implementation-stage task may tune the exact numbers, but the
   *existence* of a deterministic ceiling, not agent judgment alone, is
   the contract).
2. **Within threshold**: open a PR to the default branch
   (`drafted-content.pr-title`/`.pr-body`, the diff itself), independent
   of `spec/<slug>` (branches from the default branch, not from the spec
   branch — this change has nothing to do with the in-flight spec).
   `SpinOffArtifact` (`kind: small-unrelated-pr`) — outstanding task item
   required, plus a reference on the *current* PR (FR-007: "reference that
   PR from both the current PR and the current lifecycle issue").
3. **Exceeds threshold**: re-route as `new-functionality` /
   `fold-target: new-spec` instead (edge case: "an unrelated tiny change
   turns out not to be tiny once examined") — never opened as a PR once
   the backstop trips, regardless of what the classify step judged. The
   re-route also changes which `drafted-content` shape the act agent's
   prompt expects (`new-spec`'s `issue-title`/`issue-body`, not
   `small-unrelated-change`'s `pr-title`/`pr-body`/`file-changes` —
   `contracts/classification-schema.md`), so the measurement and the
   reshape both happen deterministically, together, in
   `classify-and-announce`'s "Compute confirmation requirements" step —
   **not** in `act`, and not in `act`'s "Resolve effective category and
   route" (a categorization pass, not a measurement one; it now assumes
   every `small-unrelated-change` leg it sees is already under threshold):
   `issue-title` from the drafted `pr-title` (falling back to the
   classification's own `summary` if the drafted title is empty/missing),
   `issue-body` from the drafted `pr-body` plus an appended note naming
   the file paths and the measured size (files touched, lines changed)
   that tripped the backstop, so the spun-off issue records *why* it
   became a spec proposal instead of a small PR. This mirrors the
   contract's normal rule for drafted content generally —
   validated/derived deterministically, never left for the agent to
   improvise from a diff it wasn't given the fields for.

   **Why it must run in `classify-and-announce`, before
   `requires-confirmation` is computed, and not later in `act`**: two
   things downstream of the classify step's raw category are already
   fixed by the time `act`'s own steps run — `requires-confirmation`/
   `confirm-environment` (`contracts/autonomy-and-confirmation.md`),
   computed against the *classify-time* category, and `act`'s job-level
   `environment:` binding, evaluated from the matrix at job start, before
   the route step. Measuring the backstop only once `act` is already
   running is too late for either of them: an adopter who sets
   `confirm-categories=new-functionality` to gate new-issue creation
   behind approval would get **no** confirm gate for a
   `small-unrelated-change` that re-routes into exactly that action (an
   FR-020 bypass), and `classify-and-announce`'s own intent announcement
   (FR-023) would tell the maintainer "open a small PR" for something
   that is actually about to become a spec-request issue. Applying the
   backstop as the first transformation in "Compute confirmation
   requirements" — before both the confirm computation and the
   announcement — means every downstream consumer, including `act`, only
   ever observes the corrected category.

## `manual-step-permission` (FR-011, FR-012, research.md D11)

Three sub-outcomes, chosen by `drafted-content`'s shape
(`contracts/classification-schema.md`):

- **Performed** (`{performed: true, outcome}`): the step described was
  something `pr-conversation.act`'s own tool allowlist already covers
  (e.g. a `gh pr comment`); executed, outcome reported on the PR. Narrowed
  by specs/146-agent-grant-write-boundary (SC-005): the act step holds no
  issue-create, issue-edit, label-create, `gh api` or `gh pr edit` tool, so
  a step needing one is `performed: false` or `needs-permission`. Not a
  spin-off artifact (nothing created outside the PR).
- **Cannot perform, no permission gap** (`{performed: false, reason}`):
  reported on the PR with the reason (FR-011's second clause). Not a
  spin-off artifact.
- **Needs a permission the stage lacks** (`{needs-permission, pr-title, pr-body}`):
  first — in `classify-and-announce`, **before** the intent announcement is
  posted, not in `act` (T080; same ordering rule the `small-unrelated-change`
  size backstop follows, and for the same reason: this search decides
  whether an out-of-PR artifact will exist at all, so the announcement, the
  `out-of-pr` lifecycle-issue cross-post, and the confirm gate must all be
  computed from its verdict) — search
  `gh search prs --label permission-request --state all`
  for a `WithheldPermissionConversation` plausibly matching
  `needs-permission` (data-model.md) — compared as a **case-insensitive
  literal substring** of the candidate PR titles, never as a regex: the
  capability string is unconstrained agent-drafted free text, so a
  metacharacter in it would either match unrelated permission-request PRs
  or (an unbalanced bracket/paren) error the step outright and leave the
  request with no reply at all. If `match-confidence == "confident"`:
  reply linking that prior conversation instead of opening anything new —
  **not** a new spin-off artifact (the existing conversation already is
  one, and is not re-recorded). Because that verdict is known before the
  announcement, this leg announces "link the permission request already
  tracked at …", is never cross-posted to the lifecycle issue, and never
  consumes a `confirm-categories` approval: there is nothing to approve.
  A failed/errored search is treated as "no match" — a duplicate PR a human
  can close beats silently dropping a genuine request. Otherwise (`uncertain`/`none`, conservative
  bias — research.md D11): open a one-off permission-request PR to the
  default branch from the branch the route step names for the leg
  (`permission-branch`), labeled `permission-request` by the deterministic
  post-agent step `wing-commander-act-file-issue` (which creates the label
  with `--force` on first use; the agent opens the PR with no label). The
  step labels only an open PR the App opened during the leg whose head is
  that branch, so a reworded title still matches and an agent-reported URL
  naming any other PR labels nothing and fails the leg.
  `SpinOffArtifact` (`kind: permission-request-pr`) —
  outstanding task item required. The PR itself proposes only what git can
  express (a documentation/config diff describing the needed capability
  and why); an actual grant (e.g. a GitHub App permission scope) remains a
  human action outside git, exactly as "the bot never merges to `main`"
  already establishes for every other spin-off PR this stage opens.

## `push-back` (FR-010)

No artifact at all — a PR reply naming
`RequestClassification.constitution-conflict` and declining. Never a
spin-off (nothing is created); never folded into converge (the request is
not honored, not deferred).

## Outstanding task item format (FR-008, shared by every `SpinOffArtifact` above)

One `wing-commander-callout` (`kind: action`) on the lifecycle issue per
artifact, in the same "outstanding task" phrasing pattern the constitution
already asks every stage to use for a surviving manual step (constitution
IV: "Any manual step that survives must be reported explicitly to the
lifecycle issue, never silently assumed"):

```
- [ ] <artifact kind, human phrase> — <url> (from PR #<pr-number>)
```

Rendered as an unchecked list item so it visually persists as "still
outstanding" until a human closes the linked issue/PR — the lifecycle
issue's own body or a dedicated comment section accumulates these across
multiple PR-conversation cycles for the same spec (exact placement — a
running section appended to vs. one comment per artifact — is an
implementation-stage decision; either satisfies FR-008's "cannot be
ignored" as long as the item persists visibly rather than scrolling off in
a single ephemeral comment).

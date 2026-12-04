# Research: untrusted-checkout gate gaps

No `[NEEDS CLARIFICATION]` markers remain in spec.md. Decisions below fix the
points the spec delegates to the plan.

## D1. Structure: keep one file, split into functions

**Decision**: Keep a single script. Replace `_place`/`analyse_job` with a
`Walker` that holds the job's trees and emits exposures; add `parse_run()`
(shell scanner) and `resolve_path()`.
**Rationale**: Gate 178 is one home for the rule (CLAUDE.md "one home"); a
second module would need a shared-code location for no gain.
**Alternatives**: separate `_shared` module — rejected, single consumer.

## D2. Tree model and taint (FR-001, FR-002)

**Decision**: A tree is `(path, trusted, kind, if_expr, tainted_by)`. An untrusted
placement at path P sets `trusted=False` on every tree whose path equals P or
lies below P, and appends/replaces the tree at P. A tree placed at a path
below a trusted tree does not alter the parent (a placement taints only what it
encloses). A cleaning checkout at P still removes trees below P (existing
behaviour) — except that restored trust is governed by D3. The `./` check
fails when the longest enclosing tree is untrusted **or** any untrusted tree
lies at or below the referenced directory (FR-001 last sentence), unless that
tree's trust was restored.
A placement at or below a trusted copy's `.git/` taints the whole copy (spec
edge case).
**Alternatives**: keep "clean=False preserves nested trust" — that is the
reversed FR-016a expectation.

## D3. Restoring means (FR-003)

**Decision**: Each tainted tree records `tainted_by` (list of placement
descriptors: kind ∈ {git-checkout-style, other}, `if:`, step index, whether
made at root). Restore events:

- (i) *cleaning checkout* of a trusted copy at the same path. If every
  taint is git checkout-style, the checkout alone restores. Otherwise a
  *removal* must have been recorded after the last non-git taint and before
  the checkout; the removal is a `run:` step recognised by `parse_run` as
  `rm` with `-r` (any flag order, `-f` optional; `git clean` is not a
  removal) whose target is the copy's path
  or an enclosing path; for the root, `rm -rf` of `.`, `./*`, `./.[!.]*`,
  `"$GITHUB_WORKSPACE"/*`-style spellings, or `find . -mindepth 1 -delete`.
  Anything else is not a removal.
- (ii) *guard run*: a step whose `uses:` or `run:` names the sidecar
  integrity guard (the pipeline-checkout guard of #611; implement locates its
  exact reference by grep of `.github/actions`), valid only over
  `.wing-commander-pipeline`, only when all taints are root-made git
  checkout-style placements and no git command ran between the last taint and
  the guard.

A restoring step counts only if its `if:` is absent or string-equal to every
tainting placement's `if:` and it is not `continue-on-error: true`. A later
`./` step into the restored tree additionally needs: no status function other
than a bare `success()` in its `if:` (detected by regex over `always()`,
`cancelled()`, `failure()`, and any `!`/`==`/`!=` applied to `success()`), or
the `if:` references `steps.<id>.outcome == 'success'` / `.conclusion` for
every restoring step id (so restoring steps need ids; a restoring step with
no id can't be referenced and thus never satisfies the gating clause).
**Rationale**: matches the spec word for word; every branch is a self-test
case (FR-004).

## D4. Shell scanner for `run:` steps (FR-005, FR-006)

**Decision**: Split the script into logical commands (newline, `;`, `&&`,
`||`, `|`, `&`, line continuation, ignoring `#` comments and text inside
quotes where the command word is not in command position — the existing
"`unzip` inside an echo" case stays). Process commands in order with a state
`cwd` (starting at `working-directory`):

- `cd X`, `pushd X` set cwd (relative to cwd); `popd` pops; an unfollowable
  target (unresolved var, `cd -`, `cd` with no arg) sets cwd to `.` and flags
  "lost", after which every placement is applied at `.`.
- `git [-C D] <verb>` with verb in the FR-005 list: applied at the root of
  the tracked checkout containing the resolved directory = that directory
  only when a checkout tree sits exactly there, else `.`.
- `tar -x…`, `unzip`: target from `-C`/`-d`/`--directory`, else cwd.
- `cp` (any flags), `mv`, `rsync`: target = last positional (or `-t DIR`);
  target resolved by D5.
- `gh pr checkout`, `gh run download`, `gh release download`: at cwd (`-D`/
  `--dir` if present).
Every command yields zero or one placement; all are applied in order.
**Rationale**: replaces the `elif` chain (gap b, "cp after tar") and regex
anchors that miss `git -C`.
**Alternatives**: `shlex`/bashlex — shlex handles quoting adequately for
this fixed command list; bashlex is a new dependency. Chosen: `shlex`-style
tokenising inside the scanner, falling back to "unresolved → `.`" on a
parse error (fail closed).

## D5. Target resolution (FR-008, FR-016)

**Decision**: `resolve_path(token, scopes)`:
1. Substitute `${{ github.workspace }}`, `$GITHUB_WORKSPACE`,
   `${GITHUB_WORKSPACE}` with the workspace root, giving a workspace-relative
   path.
2. Substitute `$NAME`, `${NAME}`, `${{ env.NAME }}` using literals from
   step `env:`, then job `env:`, then the enclosing composite's `env:`
   (nearest first) — unless (a) the same `run:` text assigns `NAME=`, or
   (b) an earlier step in the job (or a walked composite step) has `run:`
   text naming `GITHUB_ENV`. A literal containing `${{`, `$` or backticks is
   unresolved.
3. A `${{ runner.temp }}` / `$RUNNER_TEMP` / `${RUNNER_TEMP}` prefix without
   `..` → outside the workspace, no placement.
4. Any other absolute path, a `..` that leaves the workspace after
   `normpath`, or any still-unresolved expression → placement at `.`.
Workspace-relative `..` that stays inside is normalised.
**Rationale**: matches FR-016's ordering and fail-closed fallback.

## D6. Case-insensitive action names (FR-007)

**Decision**: Lower-case the `uses:` string up to `@` before matching the four
recognised names; keep the original for messages.

## D7. Composite walking (FR-009 to FR-011)

**Decision**: When a step's `uses:` is `./…`, after the exposure check on the
reference itself, resolve the directory and read `action.yml` / `action.yaml`.
Resolution reads the **checked-in tree** (`--root`), mapping a reference inside
a trusted sub-path copy to its path relative to that copy's root: for tree at
`T`, a reference `./T/rest` reads `<root>/rest`. A reference already reported
exposed is not walked. Missing, unreadable, unparsable, or non-`runs.using:
composite` action → `<error>` entry naming the composite (fail closed; a
remote `uses:` inside is not walked). Walk the composite's `runs.steps` with
the same `Walker`, in the calling job's tree state, with the composite's
`env:` pushed as the nearest scope, and a call stack; a repeat on the stack is
an `<error>` (cycle). Exposure messages carry the call chain
(workflow, job, step, composite step).
**Alternatives**: read from the placed tree on disk — the workspace doesn't
exist at lint time; rejected.

## D8. Register validation (FR-012)

**Decision**: In `scan()`, for each register entry, require
`.github/workflows/<name>` exists, parses, and `workflow_call ∈ _events`.
Failures are `<error>` entries naming the entry and reason
(`missing file` / `no workflow_call trigger`). Unparsable → a distinct reason.

## D9. Audit output (SC-003)

**Decision**: `--audit` additionally prints each local composite containing a
placement step and whether it was walked, plus the totals; a composite with a
placement that was never reached from any job is listed as "not called".
SC-003's 100% is read as: every composite with a placement that some job calls
is walked (a never-called composite has no calling job to judge it in; it is
listed).

## D10. Self-test strategy (FR-004, FR-015, SC-004)

**Decision**: Table-driven cases as now, plus a `_composite()` helper writing
`.github/actions/<n>/action.yml` fixtures. Add a mutation self-check: a
`RULES` registry names each new rule; the self-test runs the case table with
each rule's switch disabled (module-level flag set) and requires at least one
case to flip — this is how SC-004 is checked rather than asserted. Replace
the "artifact download keeps a nested trusted sidecar" case with its opposite.
Real-tree mutations remain.

## Rollout survey (FR-013)

The gate could not be run in this plan run. Static grep of `cp`/`mv`
placements on main shows the targets are `$RUNNER_TEMP/...` (outside the
workspace under FR-016), `$SPEC_DIR/spec-meta.json`, `$OUT_DIR/...`,
`$PATHS_FILE`, `$hooks_dir/`, `$trusted/`, `$body_file`, `$before_file`,
`$meta`, `.specify/init-options.json` and `artifact/record-….md`. Variables
with an `env:` literal resolve (D5); those defined in the script itself
(`hooks_dir`, `trusted`, `body_file`, `before_file`, `meta`, `OUT_DIR` when
assigned in the `run:`) will be unresolved and fall back to `.`. Composites
containing a placement step by static grep: chain-stop-notice,
contained-gate-suite, gate-bundle, gate-verdict (checkout/cache/extract), plus
`cp`/`mv` in containment, fetch-job-logs, fold-commit, stalled-handoff.
Expected flags are therefore those jobs where such a step precedes a `./`
reference with trusted trees in scope. **Exact count and job names: not
measurable here; the first implement task records them** (`--audit` output)
and any job whose repair would change a published input/secret/output goes to
the owner. A `mv … "$SPEC_DIR/spec-meta.json"` after a `./` use is harmless;
only placements *followed* by a `./` reference flag.

# Contract: `verify-untrusted-checkout-local-uses.py`

**Layer**: consuming instrument gate.

## Invocation
`python3 .github/scripts/verify-untrusted-checkout-local-uses.py [--audit] [--self-test]`

`--audit` prints every job whose `./` reference resolves in an untrusted tree and exits 0 (for the FR-014 report); the default mode exits 1 on any.

## Rule (FR-016a)
- Trusted copy: checkout of the running repo at `github.sha` (top-level and repo-only reusable workflows), or of the pipeline repo at the resolved pipeline ref (published stages), at any path.
- Untrusted tree: any other checkout (PR head, item branch, consumer repo at any ref), artifact extraction or step-written content inside the workspace.
- A `./` reference fails when its path lies inside an untrusted tree, or when any untrusted tree lies at or below the referenced directory. Trust comes from repository and ref, never from a directory name.
- Composites are judged per calling job (see rule 5 below).

### Rules added by spec 142 (untrusted-checkout gate gaps)
1. **Taint.** An untrusted placement at a path taints every trusted tree at or below it (artifact download, archive extraction, `cp`/`mv`/`rsync`, cache restore, `actions/checkout` with `clean: false`, a `run:` git checkout of another ref). A placement at or below a copy's own `.git/` taints the whole copy. A placement inside a copy taints only that sub-path.
2. **Restoring means (exactly two).** (i) A trusted cleaning checkout (`clean: true`, the default) of the copy at that path restores it after git checkout-style placements alone (`git checkout`, `switch`, `reset --hard`, `pull`, `merge`, `rebase`, `clean: false` checkouts); after any other placement it restores only when a recognised removal came after the last such placement and before the checkout: `rm` with `-r`/`-R` (any flag order) of the copy's path or an enclosing one, and for the root `.`, `./*`, `./.[!.]*`-style globs, workspace-expression globs or `find . -mindepth 1 -delete`. This holds at the root as at a nested path. (ii) The sidecar integrity guard (the #611 pipeline-checkout guard) restores only `.wing-commander-pipeline`, only when every taint is a root-made git checkout-style placement and no git command ran between the last taint and the guard. A restoring step counts only when its `if:` is absent or equal to the `if:` of every tainting placement and it is not `continue-on-error: true`. A later `./` step into a restored copy fails when its `if:` carries `always()`, `cancelled()`, `failure()` or a negated or compared `success()`, unless it is gated on `steps.<id>.outcome == 'success'` (or `.conclusion`) for every restoring step (restoring steps need ids).
3. **Placement forms.** Every placement a `run:` step makes is applied, in order: `git checkout|switch|reset --hard|restore --source|pull|merge|rebase|am|apply|stash pop/apply` (at the root of the tracked checkout containing the directory, honouring `git -C`), `gh pr checkout`, `gh run download`, `gh release download`, `tar -x`, `unzip`, `cp`, `mv`, `rsync`. `cd`, `pushd`, `popd`, subshell scope and `working-directory` are followed; a `cd` that cannot be followed puts later placements at `.`. Action names are matched case-insensitively. **Known limit:** a `run:` command outside this list that writes into the workspace is not read as a placement.
4. **Path resolution.** `${{ github.workspace }}`, `$GITHUB_WORKSPACE` and `${GITHUB_WORKSPACE}` mean the root. `$NAME`, `${NAME}` and `${{ env.NAME }}` resolve to a literal in the step, job or enclosing composite `env:` (nearest first), except when the same `run:` assigns the name or an earlier step's `run:` text (or a walked composite step's) names `GITHUB_ENV`. A `${{ runner.temp }}`/`$RUNNER_TEMP`/`${RUNNER_TEMP}` prefix without `..` is outside the workspace and places nothing; any other absolute path, a `..` that escapes, or an unresolved expression is applied at `.` (fail closed). **Known limit:** a `$GITHUB_ENV` write made by a script a step calls, or by a remote action, is not seen.
5. **Composites.** A local composite a job calls is walked at the point of the call, from the checked-in tree (a reference under a trusted sub-path copy reads the path relative to that copy's root); its placements apply to the calling job's trees and its `./` references are judged against them. An exposure inside one names the composite and its step. An unreadable, unparsable or non-composite `action.yml`, or a cycle, fails the gate naming the composite. `--audit` lists composites that contain a placement step and whether they were walked.
6. **Register.** Each entry of `repo-only-reusable-workflows.json` must name an existing workflow that declares `workflow_call`; otherwise the gate fails naming the entry and the reason.
7. **Write-protected copy (FR-017).** A placement at a path enclosing a nested trusted copy does not taint it when an earlier `run:` step ran `chmod -R a-w <copy>` (the copy's path, or a path enclosing only that copy) after the copy's last trusted checkout, that step's `if:` is absent or equal to the placement's and it is not `continue-on-error: true`, the job has no `container:`, the placement is not at or inside the copy, and neither the placing step nor any step between the `chmod` and the placement runs `sudo`, `chmod`, `chown` or `setfacl`.
8. **Gated through a success-only step (FR-018).** A later `./` step into a restored copy also counts as gated on every restoring step when its `if:` requires that a step X ran (`steps.X.outcome != 'skipped'` or `== 'success'`, or `.conclusion`), X comes after the last restoring step, X's own `if:` has no status check other than `success()`, and no tainting placement lies between. A restoring step without an `id:` (the sidecar guard steps) is still a restoring step.
9. **One fixed-name temp file (FR-019).** A `cp`/`mv` with no recursive flag whose sources are each one literal-named file (no glob) under a `runner.temp` root, not named `action.yml`/`action.yaml`, and whose target text names neither, places nothing even when its target is unresolved.

## Classification input
`repo-only-reusable-workflows.json` (FR-016b). A `workflow_call` workflow not listed is a published stage.

## Fixtures
exposed job (fails); safe job (passes); artifact-extracted tree (fails); sidecar at pipeline ref (passes); pristine repo at `github.sha` (passes); unlisted `workflow_call` treated as repo-only (fails).

## Out of scope
Agent-writable workspace exposure stays with spec 086's gates. Gate 151 is unchanged.

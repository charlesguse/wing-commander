# Data model: gate state

## Tree
| Field | Meaning |
|---|---|
| path | workspace-relative, normalised (`.` = root) |
| trusted | bool; false after any enclosing untrusted placement until restored |
| tainted_by | list of Taint (empty when trusted and never tainted) |
| restored_by | list of step ids that restored it (for the `./` `if:` gating test) |

## Taint
| Field | Meaning |
|---|---|
| kind | `git` (checkout-style: checkout `clean: false`, `git checkout/switch/reset/pull/merge/rebase`) or `other` (artifact, extraction, cp/mv/rsync, cache, apply/am/stash, gh downloads, unresolved) |
| at_root | placement made at `.` |
| if_expr | the placement step's `if:` (None if absent) |
| step | step label/index |
| git_after | a git command ran after it before now (blocks guard means) |
| removal_after | a recognised removal of the tree's path came after it |

## Placement (parser output)
`(path, trusted, kind, clean, source_step, chain)` where `chain` is the
call chain through composites.

## Walker state
`trees[]`, `env_scopes[]` (step, job, composite stack), `github_env_written`,
`call_stack[]`, `exposed[]`, `errors[]`.

## State transitions
- untrusted placement at P: every tree at/below P → untrusted, Taint added.
- trusted cleaning checkout at P: restores per FR-003 (i) when taint conditions hold; else stays untrusted.
- guard run (sidecar only): restores per FR-003 (ii).
- later untrusted enclosing placement: re-taints, clears `restored_by`.

## Register entry
`name` → must exist in `.github/workflows/` and declare `workflow_call`.

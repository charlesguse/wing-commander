# Contract delta: Gate 178 (untrusted-checkout gate)

Delta against the live contract
`specs/132-workflow-trigger-security/contracts/untrusted-checkout-gate.md`,
applied to that file at implement time (FR-014).

## CLI (unchanged flags, extended output)
- `verify-untrusted-checkout-local-uses.py [--root DIR]` — exit 1 on any exposure or `<error>` entry; `::error::` lines.
- `--audit` — adds: composites containing a placement step, walked or not-called, with counts.
- `--self-test` — runs the case table, the real-tree mutations and the rule-disable check.

## Output line formats
- Exposure: `<wf>: job `<job>` step `<step>` runs `<uses>` from an untrusted tree at `<path>`.` — inside a composite, appended: ` via composite `<name>` step `<cstep>``.
- Error entries (`job == <error>`): unreadable register; register entry `<name>`: `missing file` | `no workflow_call trigger`; composite `<ref>`: `unreadable` | `unparsable` | `cycle`.

## Rules the contract text must state
1. Enclosing placement taints every tree at/below it; `./` fails if an untrusted tree is at/below the referenced directory.
2. Restoring means (i) and (ii) with their limits, the removal forms recognised, the `if:`/`continue-on-error` conditions, and the later-`./`-step status-check rule.
3. Recognised placement forms (FR-005) and **known limit**: a `run:` command outside the list that writes into the workspace is not read as a placement.
4. Path resolution (FR-008, FR-016): workspace spellings, `env:` literal scopes, the reassignment and `$GITHUB_ENV` overrides, temp-root outside-workspace rule, unresolved → `.`. **Known limit**: a `$GITHUB_ENV` write by a called script or remote action is not seen.
5. Composite walking from the checked-in tree, call-chain naming, fail-closed on unreadable/cyclic composites.
6. Register validation.

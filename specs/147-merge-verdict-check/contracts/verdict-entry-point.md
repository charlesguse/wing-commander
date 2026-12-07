# Contract: fresh verdict entry point (FR-001–FR-003, FR-006, FR-007)

Layer: consuming instrument.

## `fresh_verdict(repo, pr, bot_login, *, expect_head=None, ...) -> FreshVerdict`

- Fetches a snapshot of PR `pr` at call time, evaluates it with `evaluate()`, then re-reads the PR's head. Returns `outcome="pass"` only if the verdict is complete, has no unmet condition and its head equals the re-read head (and `expect_head` when given).
- Any read failure, incomplete record or head mismatch returns `outcome="no-verdict"`; it never raises past the caller as a pass.
- Never consults the stored ledger and never reads the merge-evidence status.

## CLI

`python3 -I .github/scripts/wc_merge_evidence.py verdict --pr N [--head SHA] [--repo R] [--bot-login L]`

| Exit | Meaning | stdout |
|---|---|---|
| 0 | passes for the exact head | JSON record + `verdict: pass head=<sha>` |
| 1 | complete, a condition unmet | JSON record + `verdict: unmet first_unmet=<name>` |
| 2 | no verdict (unreadable / incomplete / head moved / `--head` mismatch) | reason |

## Mergers

- Board loop `decide` and lifecycle `evaluate` call `fresh_verdict()` and merge only on `pass`; their merge record names the verdict outcome, its head and, on refusal, `first_unmet` (FR-006). Switches stay in the merger; a refusal by GitHub is handled exactly as specs 115/062 define.
- Session rule (CLAUDE.md): run the CLI on the exact head; exit ≠ 0 means do not merge even when the 2026-11-13 standing instruction would allow it.

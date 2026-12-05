# Contract: Directed-Run Exclusion

Amends `specs/060-self-redrive-concurrency/contracts/directed-proof-run.md`
and `proof-outcome-taxonomy.md`; folded into them during implementation.

## Per-stage table (FR-003, FR-008)

| Stage | On a directed run | Reason |
|---|---|---|
| `triage` | exclusion-checked | can close the issue |
| `review` | exclusion-checked | comments on the issue |
| `readiness` | exclusion-checked | comments on the issue |
| `prove` (incl. `directed-recovery=true`) | exempt | an ordinary prove never consults the rule; admits its target by its own checks |

## `directed-admission` job (`board-loop.yml`)

- Runs when `inputs.directed-stage` is `triage`, `review` or `readiness`.
- Reads the issue live; calls `board_eligibility.directed_admission()`
  only (no inline rule).
- Admitted: output `admitted=true`; stages run as today.
- Excluded: output `admitted=false`, step summary names the reason,
  uploads artifact `directed-stand-down`; concludes success; no comment,
  label or close on the issue.
- Unreadable (after retried reads) / non-numeric / a PR: uploads
  `directed-stand-down` with reason `unreadable`, then fails; nothing
  downstream runs.
- No override input exists.

## Proof outcome (`excluded`)

| Case | Prove step records | Issue |
|---|---|---|
| redrive `success` or `failure` and artifact present | `excluded`, reason from artifact (`unreadable` included) | open |
| redrive `failure`, no artifact (any other failure) | plain `failure`, recoverable | open |
| `board:stalled` reason | comment tells the maintainer to remove `board:stalled` and re-dispatch; prove never removes it | open |

Comment states, without the Actions tab, that the proof did not run and
why; metrics label `proof: not proven, target excluded`.

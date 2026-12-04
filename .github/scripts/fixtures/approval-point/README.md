# approval-point fixtures (spec 137)

`cases.json` holds one case per failure branch of `contracts/approval-point.md`.
`verify-approval-point.py` materialises each case in a temp directory and runs
`wc_approval_point.py` against it.

- verify states: unchanged, changed-open, changed-cleared (and a second edit re-opening), unreadable (no record; content gone), disagrees (edited merger or hash; bot merger), rebased branch
- record branches: ok, bot merger, not merged, wrong base, conflicting second write, identical second write
- diff: shows the change; refuses when the approved content is unrecoverable

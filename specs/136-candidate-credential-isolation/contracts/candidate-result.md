# Contract: candidate result envelope and its validation

Layer: consuming instrument and internal scripts (the updater is a wrapper
workflow; no published `workflow_call` input, secret or output name changes).

## Producer (candidate jobs)

Upload artifact `candidate-result-<kind>` containing `candidate-result.json`
(shape: data-model.md) and the payload file. Jobs hold no repository
credential. Their job outputs (`passed`, `diagnostics-attempt`) remain as
claims.

## Consumer (credentialed jobs: `prepare`, `e2e-stage`, `act`)

1. Download the artifact into an empty directory; never execute from it.
2. Run `python -I .github/scripts/validate_candidate_result.py --kind K --dir D`
   with the claim and attempt passed via `env:` (never in `run:` text).
3. Exit 0 → proceed. Non-zero → write `refusal-reason`, report it on the issue
   or as a failed check, and take the existing failure arm (label
   `auto-update:failed`, hold `failed=<version>`).
4. For `prepare-diff`, additionally run
   `check_version_bump_paths.py`; a violation takes the same failure arm.
5. `e2e-stage` refusal of `e2e-agent`'s pass fails the job or sets relayed
   `passed=false`, failing `verify`'s end-to-end tier.

## Invariants

- An output alone never triggers acting on a pass.
- A failure claim takes the failure arm with or without a valid artifact.
- Artifact content is data; no field is interpolated into `run:` text.

## Gate contract

`verify-candidate-credential-isolation.py` (see research D6) fails on each
route in FR-008 and on an unclassified job that runs candidate code; each
failure branch has a checked-in fixture and a self-test.

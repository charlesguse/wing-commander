# Data Model: 136-candidate-credential-isolation

## Candidate result envelope (`candidate-result.json`)

| Field | Type | Rule |
|-------|------|------|
| `schema` | const `1` | unknown value refused |
| `kind` | enum `prepare-diff`, `verify`, `e2e-agent` | must match the consuming job's expectation |
| `run-id` | string digits | must equal `github.run_id` |
| `run-attempt` | string digits | must equal the producing job's `diagnostics-attempt` |
| `version` | string | candidate version; must equal `prepare`'s `candidate-version` |
| `outcome` | enum `pass`, `fail` | compared with the job's output claim |
| `payload` | object `{name, sha256, bytes}` | file in same artifact; hash and size must match |
| `diagnostics` | string, ≤ 4096 chars | data only, never interpreted |

Unknown keys are refused. Size bounds: envelope 64 KiB; payload per kind
(diff 10 MiB, diagnostics 1 MiB).

## Validation outcome

`{accepted: bool, refusal-reason: enum(missing, malformed, wrong-run, stale-attempt, wrong-version, oversized, hash-mismatch, claim-disagrees, path-violation), action: enum(proceed, failure-arm)}`.
Every `accepted=false` maps to `failure-arm` (FR-013); a failure claim maps to
`failure-arm` regardless.

## Version-bump path allowlist

Ordered rules: allow `.specify/**` minus `.specify/memory/**`; allow
`.claude/skills/speckit-*/**`; allow the preflight action file only for the
`SPECKIT_SUPPORTED_VERSION` line; everything else rejected. Applies to both
sides of renames; symlinks rejected. Within `.specify/scripts/`, which
credentialed stages execute, an added or modified file must match by sha256
the corresponding file of the release being installed
(`.specify/scripts/<variant>/<rel>` ↔ the release's `scripts/<variant>/<rel>`,
and `<variant>/markdown_sections.py` ↔ `src/specify_cli/markdown_sections.py`),
read from upstream's source at the release tag that the credentialed job
fetches itself; deletions are allowed (owner decision, 2026-12-04).

## Job classification register

`.github/scripts/candidate-job-classes.json`: `{workflow, job, class: candidate|credentialed, claim-outputs?}`.
A candidate entry's `claim-outputs` lists the outputs a credentialed job may
read outside `run:` and `with:` (in `env:`, `if:`, `name:` or its own
`outputs:`); any other candidate output there fails Gate 195.
Candidate today: `prepare-candidate`, `verify`, `e2e-scaffold`, `e2e-agent`.
Credentialed today: `prepare`, `e2e-stage`, `act`.

## State transitions

candidate job → uploads artifact + output claim → credentialed job validates →
`proceed` (act on pass) | `failure-arm` (label `auto-update:failed`, hold
`failed=<version>` until a maintainer removes the label).

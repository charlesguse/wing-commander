# Research: 136-candidate-credential-isolation

No `[NEEDS CLARIFICATION]` markers remain in spec.md. The decisions below
close the open design choices the spec leaves to the plan. Starting point
(spec Session 2026-12-03): `prepare-candidate`, `verify`, `e2e-scaffold` and
`e2e-agent` are already credential-free under Gate 152's family
(`verify-gate-suite-credential-free.py` is the nearest precedent for the
shape); `prepare`, `e2e-stage`, `act` are credentialed. The plan builds only
what remains.

Note: the CI setup script (`setup-plan.sh`) was denied in this run, so the
plan files were written by hand from the template.

## D1. Result envelope: one JSON file per candidate result

- **Decision**: Each candidate job uploads, beside its payload, a
  `candidate-result.json` envelope (see contracts/candidate-result.md) with
  `kind`, `run-id`, `run-attempt`, `outcome`, `version`, `payload-sha256`,
  `payload-bytes`. A single validator script
  (`.github/scripts/validate_candidate_result.py`) is the one home for the
  checks (FR-004) and is called from credentialed jobs only.
- **Rationale**: One home for the shape (CLAUDE.md "exactly one home"); the
  stamp reuses spec 034's `diagnostics-attempt` idea, so a carried-over
  candidate job on "Re-run failed jobs" still validates.
- **Alternatives**: validating inline in each `run:` (pasted copies, rejected);
  trusting job outputs (rejected by FR-003).

## D2. Attempt stamp: the attempt the producing job reports

- **Decision**: The credentialed job passes the producing job's
  `diagnostics-attempt` output as `WANT_ATTEMPT` (read in `env:`, validated as
  digits). The envelope's `run-attempt` must equal it; a lower stamp is
  refused as stale.
- **Rationale**: Spec clarification 2026-12-01.

## D3. Output vs artifact agreement (FR-003)

- **Decision**: The validator takes the claimed outcome (from `env:`, checked
  against `{true,false,''}`) and the artifact's `outcome`. Pass is acted on
  only when both say pass. A failure claim always takes the failure arm,
  artifact or not. Disagreement or pass-without-valid-artifact exits non-zero
  with a `refusal-reason` output and routes to the existing `act` failure arm
  (`auto-update:failed` label, `failed=<version>` hold) — no new arm (FR-013).
- **Alternatives**: a new refusal-only arm (rejected: second outcome path,
  spec 034 contract forbids it).

## D4. Version-bump path allowlist (FR-005)

- **Decision**: A deterministic checker
  (`.github/scripts/check_version_bump_paths.py`) reads the diff's file list
  (`git diff --name-status -M` incl. both sides of renames and mode/symlink
  changes) and allows exactly: `.specify/**` except `.specify/memory/**`;
  `.claude/skills/speckit-*/**`; and
  `.github/actions/wing-commander-preflight/action.yml` only when the sole
  changed line pair is the `SPECKIT_SUPPORTED_VERSION` constant. Runs in
  `prepare` (credentialed) before the branch is pushed. Symlinks, new
  executable bits outside `.specify/scripts`, and paths with `..` or absolute
  forms are rejected.
- **Rationale**: Evidence in spec (#1149, #1157, #1232, #1324 touched only
  these paths). Deterministic code per Principle IX.

## D5. Size bound

- **Decision**: Envelope ≤ 64 KiB; payload bound declared per `kind` in the
  contract (diff ≤ 10 MiB, diagnostics ≤ 1 MiB); checked by size before parse.

## D6. Gate

- **Decision**: Extend the Gate-152 family with a new
  `verify-candidate-credential-isolation.py` rather than amending Gate 152
  (which is scoped to the gate-suite job). It reads a job-classification
  register (`candidate` / `credentialed`) for every workflow that can execute
  an unadopted release (today the updater), fails on any unclassified job that
  runs candidate code, any credential route in a candidate job (context step,
  `secrets.*`, App-token action, `permissions` write incl. `id-token`,
  credential inputs), and any credentialed job that runs candidate code,
  agent sessions over candidate results, or interpolates a candidate output
  into `run:`. Registered in the gate registry and run by
  `run-local-gates.py`; every failure branch has a fixture (Principle VIII).
- **Alternatives**: patching Gate 152 (rejected: different subject).

## D7. e2e-stage refusal gates (FR-007)

- **Decision**: `e2e-stage` validates `e2e-agent`'s artifact before pushing; a
  refusal fails the job or sets relayed `passed=false`, so `verify`'s
  end-to-end tier fails. Spec 034's contract is amended accordingly (FR-012).

## D8. Runs with no candidate (FR-009)

- **Decision**: No new job runs without a candidate; any new step lives inside
  existing credentialed jobs behind existing candidate `if:` guards. A fixture
  asserts no new unconditional job.

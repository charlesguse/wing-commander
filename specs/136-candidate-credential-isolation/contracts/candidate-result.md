# Contract: candidate result envelope and its validation

Layer: consuming instrument and internal scripts (the updater is a wrapper
workflow; no published `workflow_call` input, secret or output name changes).

## Producer (candidate jobs)

Each candidate job writes `candidate-result.json` (shape: data-model.md)
beside its payload file, through the envelope's one writer, which lives
beside its reader: `python3 -I .github/scripts/validate_candidate_result.py
--write --kind K --version V --outcome pass|fail --payload FILE`, run as a
`run:` step after the job's last step that runs candidate code, never as a
local `uses: ./` action (Gate 195 fails a workflow or action that carries
the envelope's shape itself). Both files travel
in the artifact the job already uploaded before spec 136; no new artifact
name is introduced:

| Job | `kind` | Artifact | Payload |
|---|---|---|---|
| `prepare-candidate` | `prepare-diff` | `auto-update-spec-kit-prepare-candidate` | `candidate.bundle` |
| `e2e-agent` | `e2e-agent` | `auto-update-spec-kit-e2e-agent-output` | `e2e-agent-output.bundle` |
| `verify` | `verify` | `verify-diagnostics` | `verify-diagnostics.json` |

Jobs hold no repository credential. Their job outputs (`passed`,
`diagnostics-attempt`) remain as claims. Two producers also report whether
THIS attempt handed its result on, so a consumer can tell a hand-off
failure from a refusal: `e2e-agent`'s `output-uploaded` and `verify`'s
`handoff` (`true` only when the envelope was written and uploaded).

## Consumer (credentialed jobs: `prepare`, `e2e-stage`, `act`)

1. Download the artifact into an empty directory; never execute from it.
2. Run `python -I .github/scripts/validate_candidate_result.py --kind K --dir D`
   with the claim and attempt passed via `env:` (never in `run:` text). The
   validator prints `accepted`, `refusal-reason` and `action`; reasons are
   `missing`, `malformed`, `wrong-run`, `stale-attempt`, `wrong-version`,
   `oversized`, `hash-mismatch`, `path-violation` and `claim-disagrees`.
   It opens the envelope and the payload without following a link, checks
   that the opened file is the one it measured, and reads at most the size
   bound.
3. Exit 0 → proceed. Non-zero → report it and take the existing failure arm
   (label `auto-update:failed`, hold `failed=<version>`). No job output
   carries the reason; each consumer reports it where it already reports:
   - `prepare`: the validator's printed `refusal-reason` and an `::error::`
     line in "Validate the candidate result", which fails the job, so
     `act`'s prepare-failure arm comments and labels.
   - `e2e-stage`: the same, in "Validate the e2e agent's result"; its
     `agent-result` output (`refused`) lets `verify` word the end-to-end
     failure as a refusal.
   - `act`: "Load verify diagnostics" names the reason in the
     `failure-detail` it comments on the issue.
4. A pass claim whose result never reached the consumer (`e2e-agent`'s
   `output-uploaded` or `verify`'s `handoff` is not `true`, or the
   consumer's download failed) is a hand-off failure, not a refusal: it is
   reported as a stage/infrastructure problem (`e2e-stage`'s `agent-result`
   is `not-handed-off`), never as a refusal of the candidate. It is still
   never acted on, so the outcome is the same failure arm.
5. For `prepare-diff`, additionally run `check_version_bump_paths.py
   --release-dir R`, where R is upstream Spec Kit's source at the release
   tag, fetched by `prepare` itself (`wc_fetch_release_source` in
   `candidate-output.sh`), never from the candidate's output. A path
   outside the allowlist, or an added or changed `.specify/scripts/` file
   whose bytes are not the release's own corresponding file (sha256), takes
   the same failure arm.
6. `e2e-stage` refusal of `e2e-agent`'s pass fails the job, failing
   `verify`'s end-to-end tier.

## Invariants

- An output alone never triggers acting on a pass.
- A failure claim takes the failure arm with or without a valid artifact.
- Artifact content is data; no field is interpolated into `run:` text.
- `.specify/scripts/`, which credentialed stages execute, changes only to
  the release's own bytes (owner decision, 2026-12-04); a deletion there
  adds no code and is allowed. The trust placed in the upstream tag itself
  is the same the candidate's install already places in it.

## Gate contract

`verify-candidate-credential-isolation.py` (see research D6) fails on each
route in FR-008 and on an unclassified job that runs candidate code. In a
candidate job, any `secrets` reference or `github.token` fails unless that
exact site is in the gate's `CANDIDATE_CREDENTIAL_ALLOWLIST` (container
registry and model credentials, and the job's own read-only token at named
sites). Each failure branch has a checked-in fixture and a self-test.

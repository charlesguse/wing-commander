# Quickstart: validating Spec Off Main (137)

Prerequisites: a test repository with the pipeline installed, a maintainer account, and `WING_COMMANDER_SPEC_LAYOUT` set as described below. Contract: [contracts/approval-point.md](contracts/approval-point.md). Data shapes: [data-model.md](data-model.md).

## 1. Gates locally

Run the gates the change touches by name (`python .github/scripts/run-local-gates.py <name>`): `verify-approval-point`, `verify-series-layout-wiring`, and the existing gates that name the draft prefix. Each failure branch has a fixture.

## 2. Series lifecycle (US1, US2, US3)

1. Set `WING_COMMANDER_SPEC_LAYOUT=series`. File a lifecycle.
2. Expect: `spec/NNN-slug` exists, the draft PR base is that branch, and `spec-meta.json` has `layout: series`.
3. Merge the draft PR as a maintainer. Expect: `main`'s head is unchanged, plan starts, and `spec-meta.json` gains `approval`.
4. Edit `spec.md` on the feature branch during implement. Expect: the final review shows the diff and an open finding. After a justification is written, expect it cleared, then re-opened by a further edit.
5. Expect: the final PR adds the spec directory, the gate suite ran, and it is the only PR with base `main`.

## 3. Unreadable and tampered approval point (US3)

Delete or edit `approval` on the feature branch. Expect: the final review reports it on the lifecycle issue and raises a blocking finding. Rebase the feature branch and expect it still verifies.

## 4. Legacy and in-flight (US4, US5)

With the switch on, drive a lifecycle whose spec is already on `main` and one with a draft PR open against `main`. Both finish unchanged. Flip the variable mid-flight and confirm the next stage follows the recorded layout.

## 5. Numbering, listing, cleanup (US6)

Two approved specs on feature branches: a third lifecycle gets a new number; both appear in the Board status "Approved, unbuilt specs" section after the daily refresh. Close a draft PR unmerged: both branches go. Close the final PR unmerged: the branch stays, `spec-meta.json` gains `abandoned: true`, and it is listed as abandoned.

## 6. Daily run schedule (FR-020)

Over four consecutive scheduled verifications, confirm all four layout x runner-mode pairs ran. With the container leg paused, confirm each run reports that the four-combination obligation was dropped.

#!/usr/bin/env bash
# The one home for "may this split-off gate-suite or publish job act?"
# (specs/145-contain-implement-retry-chain FR-010, contracts/job-layout.md):
# the guard a job split from a parent re-runs before its own durable action,
# so the split never loses the parent's lifecycle, kill-switch or verdict
# check. Run by wing-commander-publish-guard from its own
# $GITHUB_ACTION_PATH, never a workspace-relative path.
#
# Each input is already resolved by the caller: the lifecycle read comes
# from the caller's wing-commander-lifecycle-gate step, the kill switch from
# the calling job's own `vars.` comparison (a composite cannot read `vars`),
# and the verdict from wing-commander-gate-verdict (the one fail-closed
# reader). This file only combines them, fail-closed:
#   - a lifecycle state other than "true" (closed, or a read that failed and
#     left it empty) stands down;
#   - PAUSED "true" stands down;
#   - when REQUIRE_VERDICT is "true", any verdict outcome but "pass" --
#     including an empty one, which is what a cancelled or lost gate job
#     leaves its reader -- stands down.
#
# Env: IS_OPEN, PAUSED, REQUIRE_VERDICT, VERDICT_OUTCOME, VERDICT_REASON,
#      JOB_LABEL.
# Writes `proceed` (true/false) and `reason` to $GITHUB_OUTPUT; always
# exits 0, so the caller's own `if:` on `proceed` is the one gate.
set -uo pipefail

label="${JOB_LABEL:-this job}"
proceed=true
reason="lifecycle open, kill switch clear"

if [ "${IS_OPEN:-}" != "true" ]; then
  proceed=false
  if [ "${IS_OPEN:-}" = "false" ]; then
    reason="the lifecycle issue is closed"
  else
    reason="the lifecycle issue's state could not be read"
  fi
elif [ "${PAUSED:-}" = "true" ]; then
  proceed=false
  reason="the kill switch is set"
elif [ "${REQUIRE_VERDICT:-true}" = "true" ]; then
  case "${VERDICT_OUTCOME:-}" in
    pass)
      reason="lifecycle open, kill switch clear, gate verdict pass"
      ;;
    "")
      proceed=false
      reason="no gate verdict was read (a missing verdict is a failure)"
      ;;
    *)
      proceed=false
      reason="gate verdict ${VERDICT_OUTCOME}: ${VERDICT_REASON:-no reason given}"
      ;;
  esac
fi

# The reason is built from fixed text and two values the caller resolved;
# strip line breaks so it stays one output line.
reason="$(printf '%s' "$reason" | tr '\r\n' '  ')"
printf 'proceed=%s\nreason=%s\n' "$proceed" "$reason" >> "$GITHUB_OUTPUT"
if [ "$proceed" = "true" ]; then
  echo "publish guard ($label): proceeding -- $reason." >> "$GITHUB_STEP_SUMMARY"
else
  echo "publish guard ($label): standing down -- $reason." >> "$GITHUB_STEP_SUMMARY"
fi
exit 0

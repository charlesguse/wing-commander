#!/usr/bin/env bash
# Pure decision function for the finalize-run wait the `poll` step applies
# before it merges the final PR (specs/143-finalize-merge-ordering,
# contracts/finalize-run-decision.md). finalize.yml writes `stage:review`
# first and commits its metadata after; the harness must not merge until
# the issue's current finalize run has completed successfully, or the merge
# can strand that run's last write. Takes the current run's status and
# conclusion, whether the issue carries stage:stalled, the wait-since
# marker, the loop's elapsed time and the allowance -- never calls `gh` or
# the network, and reads nothing beyond its own arguments.
#
# Invoke with `bash .github/actions/_shared/auto-release-e2e-finalize-run-
# decision.sh "$STATUS" "$CONCLUSION" "$STALLED" "$WAIT_SINCE" "$NOW"
# "$ALLOWANCE"`.
#
# STATUS is the current run's status, or the empty string when no matching
# run is visible. CONCLUSION is empty unless the run completed. STALLED is
# `true` when the issue carries stage:stalled, else `false`: the caller
# computes it with the poll step's labels_have, the single home for the
# comma-wrapped label match. WAIT_SINCE is a `$SECONDS` snapshot from the
# first observation, or empty. NOW is the loop's `$SECONDS`. ALLOWANCE is
# GATE_BLOCKED_ALLOWANCE_SECONDS.
#
# Prints one token on stdout:
#   start            -- not completed (or none visible), WAIT_SINCE empty:
#                       record WAIT_SINCE=NOW, do not merge.
#   wait             -- not completed (or none visible), allowance unspent.
#   merge            -- completed with conclusion success.
#   stalled          -- completed, non-success, stage:stalled on the issue.
#   fail-conclusion  -- completed, non-success, no stage:stalled.
#   fail-timeout     -- not completed (or none visible), allowance spent.
# A completed run with an empty conclusion is non-success. A missing
# required argument, a STATUS outside the run statuses `gh run list`
# reports (or empty), or a STALLED other than true/false, exits non-zero.
set -uo pipefail

if [ "$#" -lt 6 ]; then
  echo "usage: STATUS CONCLUSION STALLED WAIT_SINCE NOW ALLOWANCE (all six arguments required)" >&2
  exit 2
fi

status="$1"
conclusion="$2"
stalled="$3"
wait_since="$4"
now="$5"
allowance="$6"

# A non-numeric NOW/ALLOWANCE (or WAIT_SINCE when set) would make the
# arithmetic below error and fall through to `wait`, so the timeout would
# never fire: reject it instead, as a missing argument is.
case "$now" in ''|*[!0-9]*) echo "NOW must be an integer: '$now'" >&2; exit 2 ;; esac
case "$allowance" in ''|*[!0-9]*) echo "ALLOWANCE must be an integer: '$allowance'" >&2; exit 2 ;; esac
case "$wait_since" in *[!0-9]*) echo "WAIT_SINCE must be an integer or empty: '$wait_since'" >&2; exit 2 ;; esac
# A mangled STATUS (e.g. `Completed`) would otherwise read as not
# completed and wait: reject it.
known_statuses=" requested queued pending waiting in_progress completed "
if [ -n "$status" ] && [[ "$known_statuses" != *" $status "* ]]; then echo "STATUS must be a run status or empty: '$status'" >&2; exit 2; fi
case "$stalled" in true|false) ;; *) echo "STALLED must be true or false: '$stalled'" >&2; exit 2 ;; esac

if [ "$status" = "completed" ]; then
  if [ "$conclusion" = "success" ]; then
    echo "merge"
  elif [ "$stalled" = "true" ]; then
    echo "stalled"
  else
    echo "fail-conclusion"
  fi
  exit 0
fi

if [ -z "$wait_since" ]; then
  echo "start"
  exit 0
fi

if [ $((now - wait_since)) -ge "$allowance" ]; then
  echo "fail-timeout"
  exit 0
fi

echo "wait"

#!/usr/bin/env bash
# Deterministic verification that a completed watchdog (stage 8) run actually
# did its job. No LLM involved — every check reads the Actions API or a run
# artifact.
#
# Why this exists: a watchdog run can be GREEN and still have failed. The
# agent steps inside watchdog.yml run with continue-on-error: true, so a
# crashed diagnose agent never turns its job red (observed: run 30136381350,
# agent died with "non-human actor" in 5s, run stayed green), and the jobs
# API reports the step's POST-continue-on-error conclusion (success), so the
# crash is invisible in job/step conclusions of the agent step itself. What
# IS visible is the workflow's own conditional reporting steps — they encode
# the true outcome:
#   - diagnose step 'Report "diagnose failed" to lifecycle issue' runs (not
#     skipped) exactly when the agent crashed;
#   - report-unhandled-failure's conditional steps run exactly when its
#     "Determine failed jobs" gate found an internal failure;
#   - collect's 'Report "could not inspect"...' runs exactly when evidence
#     gathering failed.
# This script turns those into hard pass/fail, plus a runtime-anomaly band
# derived from the run's own workflow history.
#
# Usage (env vars):
#   RUN_ID        (required) the watchdog run to verify
#   GH_TOKEN      (required) token with actions:read (+ issues:write if
#                 CREATE_ISSUE=true)
#   REPO          (required) owner/name
#   CREATE_ISSUE  "true" to file/append a pipeline-defect issue on failure,
#                 one per distinct failure fingerprint (see the filing arm),
#                 and to close the open ones when a run verifies healthy
#                 (default "false" — report-only, for tests)
#   GITHUB_STEP_SUMMARY  honored when set
#
# Exit code: 0 = verified healthy; 1 = verification FAILED (caller's job
# turns red); 2 = script could not verify (API errors) — also red, because
# "could not verify" must never read as "verified".

set -uo pipefail

fail_reasons=()
note() { echo "::notice::verify-watchdog: $1"; }
reason() { fail_reasons+=("$1"); echo "::error::verify-watchdog: $1"; }
# A run-level duration-band reason is a symptom whose presence depends on
# this workflow's recent history (the median moves, the history fetch can
# fail), not on the defect: recorded apart as well, so the filing arm's
# fingerprint can leave it out whenever another reason names the failure.
band_reasons=()
band_reason() { reason "$1"; band_reasons+=("$1"); }

api() { gh api "repos/$REPO/$1"; }

run_json="$(api "actions/runs/$RUN_ID")" || { echo "::error::cannot fetch run $RUN_ID"; exit 2; }
conclusion="$(jq -r '.conclusion' <<<"$run_json")"
workflow_id="$(jq -r '.workflow_id' <<<"$run_json")"
started="$(jq -r '.run_started_at' <<<"$run_json")"
updated="$(jq -r '.updated_at' <<<"$run_json")"
run_url="$(jq -r '.html_url' <<<"$run_json")"
duration=$(( $(date -d "$updated" +%s) - $(date -d "$started" +%s) ))
note "run $RUN_ID conclusion=$conclusion duration=${duration}s"

# A cancelled run (a newer run superseded it via concurrency, or someone
# cancelled it) was stopped from outside before it could decide anything: its
# jobs are cancelled or skipped by design, so every check below would read
# that as a defect (#1499). Nothing of the watchdog's own was verified, and
# nothing failed -- stand down. A watchdog that breaks concludes 'failure' or
# 'timed_out', never 'cancelled', so this hides no defect.
if [ "$conclusion" = "cancelled" ]; then
  note "run $RUN_ID was cancelled before it finished; nothing to verify"
  exit 0
fi

# ── Check 1: honest conclusion ──────────────────────────────────────────────
if [ "$conclusion" != "success" ]; then
  reason "run conclusion is '$conclusion', not success"
fi

# startup_failure (and any zero-job run) is its own shape: GitHub registers
# the run with no jobs, no logs (/logs 404s), no artifacts — none of the
# evidence the checks below read will ever exist, so verdict now.
if [ "$conclusion" = "startup_failure" ] || \
   [ "$(api "actions/runs/$RUN_ID/jobs?per_page=1" | jq -r '.total_count')" = "0" ]; then
  reason "run never started (startup_failure / zero jobs) — GitHub could not even begin it; no job-level evidence exists"
fi
# (The step/artifact checks below no-op harmlessly on a zero-job run; the
# two reasons above already fail it.)

# ── Checks 3-6 setup: step-level truth in the conditional reporting steps ──
# Fetched here (before check 2) because check 2's duration-floor arm below
# needs the rate-limited evidence this section computes.
jobs_json="$(api "actions/runs/$RUN_ID/jobs?per_page=100")" || { echo "::error::cannot fetch jobs"; exit 2; }
# GitHub publishes a finished job's step list after the job itself: for a
# short while the jobs API reports the job completed while its steps are
# still `pending` with no conclusion (#1501 -- every check run within
# seconds of the inspected run's end read the diagnose read-back as
# 'absent' and filed a false defect). Re-read until no step of a completed
# job is unsettled; a step the API never settles still fails check 4 below
# (fail closed). A fixture step with no `status` counts as settled.
unsettled_steps() {
  jq '[.jobs[] | select(.status // "completed" | . == "completed")
       | .steps[]? | select((.status // "completed") != "completed")] | length' <<<"$jobs_json"
}
settle_tries="${WD_STEP_SETTLE_TRIES:-6}"
settle_delay="${WD_STEP_SETTLE_DELAY:-10}"
for (( t = 1; t <= settle_tries; t++ )); do
  [ "$(unsettled_steps)" = "0" ] && break
  note "the jobs API still lists $(unsettled_steps) unsettled step(s) of completed jobs; re-reading in ${settle_delay}s ($t/$settle_tries)"
  sleep "$settle_delay"
  jobs_json="$(api "actions/runs/$RUN_ID/jobs?per_page=100")" || { echo "::error::cannot fetch jobs"; exit 2; }
done

# step <job-name-suffix> <step-name> -> conclusion (empty if job/step absent).
# Job display names carry the reusable-workflow prefix ("watchdog / diagnose");
# match on suffix so this works for stage 8, 8b, and direct calls alike.
step() {
  jq -r --arg j "$1" --arg s "$2" \
    '[.jobs[] | select(.name == $j or (.name | endswith("/ " + $j)))
      | .steps[] | select(.name == $s) | .conclusion] | first // empty' <<<"$jobs_json"
}

# Rate-limited evidence: the diagnose job's "Report 'rate-limited' to
# lifecycle issue" step ran (not skipped) exactly when the classifier found
# a usage-window rejection (contracts/verifier-suppression.md,
# specs/047-rate-limited-verdict) — no new API call, jobs_json already
# covers this step. An unreadable lookup (empty $c, e.g. a gh stub failure
# upstream) resolves to false: fail safe, never silently suppress a real
# reason.
c="$(step diagnose 'Report "rate-limited" to lifecycle issue')"
rate_limited=false
[ -n "$c" ] && [ "$c" != "skipped" ] && rate_limited=true

# The diagnose job is skipped on two healthy paths: collect could not gather
# evidence and, since spec 058, collect gathered evidence and found no
# signal at all, deciding the inspection itself (FR-011). Computed here
# (ahead of check 2) because MF-01's floor arm below needs it: a clean
# no-agent inspection is legitimately faster than any agent-bearing run
# the floor was scaled from.
diagnose_conclusion="$(jq -r '[.jobs[] | select(.name == "diagnose" or (.name | endswith("/ diagnose"))) | .conclusion] | first // empty' <<<"$jobs_json")"

# epoch: an ISO-8601 time in any shape the API emits - whole seconds and
# Z as observed, or fractional seconds and a +/-HH:MM offset as the REST
# docs show (step times) - since bare fromdateiso8601 accepts only the
# first and, on anything else, errors the whole program. One home for every
# timestamp jq reads here: the history durations (check 2), the diagnose
# job's duration and shadow span (the diagnose ceiling) and the failed-step
# pointer below; no bare fromdateiso8601 outside this definition.
JQ_EPOCH='def epoch: sub("\\.[0-9]+"; "")
        | if test("[+-][0-9]{2}:[0-9]{2}$")
          then .[-6:] as $o | (.[:-6] + "Z" | fromdateiso8601)
               - (($o[0:1] + "1" | tonumber) * (($o[1:3] | tonumber) * 3600 + ($o[4:6] | tonumber) * 60))
          else fromdateiso8601 end;'

# The diagnose shadow's span (spec 110), in the one diagnose job check 1
# times and check 8 reads the log of (the first): its steps -- every one
# named "diagnose shadow"/"diagnose-shadow", together the diagnose job's
# contiguous tail, both of which Gate 146 holds -- from the first start to
# the last completion, skipped steps ignored, as "from_epoch to_epoch
# from_date to_date". One home for check 1's duration ceiling and check
# 8's log cut, so the two always leave out the same span; empty when no
# shadow step ran or none has a time JQ_EPOCH can read.
shadow_span="$(jq -r "$JQ_EPOCH"'
  [[.jobs[] | select(.name == "diagnose" or (.name | endswith("/ diagnose")))]
   | first // {} | (.steps // [])[] | select((.name // "") | test("diagnose[ -]shadow"; "i"))
       | select(.conclusion != "skipped")
   | (try [(.started_at | epoch), (.completed_at | epoch)] catch empty)]
  | if length == 0 then empty
    else [(map(.[0]) | min), (map(.[1]) | max)]
         | "\(.[0]) \(.[1]) \(.[0] | todate) \(.[1] | todate)" end' <<<"$jobs_json" 2>/dev/null)" || shadow_span=""
shadow_from_epoch="" shadow_to_epoch="" shadow_from="" shadow_to=""
if [ -n "$shadow_span" ]; then
  read -r shadow_from_epoch shadow_to_epoch shadow_from shadow_to <<<"$shadow_span"
fi

# ── Check 2: runtime anomaly vs. this workflow's own successful history ────
# Median of the last 20 successful runs (excluding this one). Bounds are
# deliberately loose — this gates issue creation, and a run with real
# Findings legitimately takes several times a quiet run (triage/act
# matrices do real work) — but they still catch the two observed shapes:
# an instant death (agent crashed in seconds) and a multi-minute stall
# (diagnose hung 44 minutes; watchdog.yml previously had no timeouts).
hist="$(api "actions/workflows/$workflow_id/runs?status=success&per_page=21" \
  | jq -r --arg id "$RUN_ID" "$JQ_EPOCH"'
      .workflow_runs[] | select((.id|tostring) != $id)
       | ((.updated_at | epoch) - (.run_started_at | epoch))' \
  | head -20)" || hist=""
count="$(wc -l <<<"$hist" | tr -d ' ')"
if [ -n "$hist" ] && [ "$count" -ge 3 ]; then
  median="$(sort -n <<<"$hist" | awk -v n="$count" 'NR == int((n+1)/2)')"
  # Clamps per the 2026-07-24 run audit, re-scaled for spec 058: the healthy
  # run is no longer "collect + diagnose + report". An inspection whose
  # aggregate signal set is empty decides in `collect` and skips the diagnose
  # agent entirely (FR-011), so the cheapest genuine success is now collect
  # (~25s) plus report-unhandled-failure (~8s) run sequentially — ~33s. The
  # old 40s absolute floor would have failed every one of those as "too fast
  # to have done real work". 20s leaves ~40% headroom under that measured
  # minimum while still catching instant-death territory (an agent that dies
  # in seconds, and the zero-job shapes check 1 already owns). The floor
  # exists only for the bootstrap window of fewer than 3 prior runs the
  # median term cannot cover — do not remove it. Ceiling 900s is ~7x the
  # worst healthy findings-bearing run (128s) yet catches the observed 2689s
  # hang three times over.
  floor=$(( median * 2 / 5 )); [ "$floor" -lt 20 ] && floor=20
  ceiling=$(( median * 6 )); [ "$ceiling" -lt 900 ] && ceiling=900
  note "duration band from $count runs: median=${median}s floor=${floor}s ceiling=${ceiling}s"
  # MF-01: the floor arm (and its 20s bootstrap guard) is scaled from
  # agent-bearing history and only means something when THIS run also ran
  # the agent -- a clean collect-only inspection (diagnose skipped) is
  # legitimately faster than any run the median was computed over. The
  # ceiling arm stays unconditional: a stall is a stall whether or not the
  # agent ran.
  if [ -n "$diagnose_conclusion" ] && [ "$diagnose_conclusion" != "skipped" ] \
     && [ "$duration" -lt "$floor" ]; then
    if [ "$rate_limited" = "true" ]; then
      note "run finished in ${duration}s, under the ${floor}s floor — expected, rate-limited run (one-turn rejection)"
    else
      band_reason "run finished in ${duration}s — under the ${floor}s floor (median ${median}s); too fast to have done real work"
    fi
  elif [ "$duration" -gt "$ceiling" ]; then
    band_reason "run took ${duration}s — over the ${ceiling}s ceiling (median ${median}s); something stalled"
  fi
else
  note "fewer than 3 prior successful runs; skipping the duration band"
fi

# Any job red at all (belt-and-braces; conclusion above should already say).
failed_jobs="$(jq -r '[.jobs[] | select(.conclusion != null and .conclusion != "success" and .conclusion != "skipped") | .name] | join(", ")' <<<"$jobs_json")"
[ -n "$failed_jobs" ] && reason "failed jobs: $failed_jobs"

# Checks 3, 4 and the duration ceiling below all presuppose an agent that
# ran, so they are scoped to a diagnose that did (diagnose_conclusion is
# computed above, ahead of check 2).

# Diagnose-job duration ceiling — much tighter than the run-level band,
# because this job's cost is bounded by --max-turns, not by finding count
# (healthy max observed 74s). This is the check that would have flagged the
# 44-minute hang at the 5-minute mark.
if [ "$diagnose_conclusion" = "skipped" ]; then
  # A skipped diagnose has no duration to bound, and is a valid healthy
  # shape in its own right — not merely "ran under the ceiling". Stated as
  # its own passing branch so a future reader does not read the silence
  # here as an unchecked gap.
  note "diagnose skipped — no agent ran, so no agent-duration ceiling applies"
  # Valid, but only when the run said SOMETHING. diagnose skips for exactly
  # two reasons: collect found no signal at all (spec 058 — collect's own
  # deterministic reporter posts the pass) or collect could not read the
  # evidence (check 5 below owns that, and fails on it). A run that skipped
  # the agent and posted neither inspected something and recorded nothing —
  # the silent-success shape this whole verifier exists to refuse.
  c="$(step collect 'Report "passed inspection" to lifecycle issue (empty signal set, no agent)')"
  cni="$(step collect 'Report "could not inspect" to lifecycle issue')"
  # A collect that never started (an upstream job such as
  # verify-image-prerequisites failed, so collect was skipped) decided
  # nothing: the failed-jobs check above already names the real cause.
  collect_conclusion="$(jq -r '[.jobs[] | select(.name == "collect" or (.name | endswith("/ collect"))) | .conclusion] | first // "missing"' <<<"$jobs_json")"
  # A collect job absent from the list (or with no conclusion yet) reads
  # "missing", not skipped, so it still reaches the reason below.
  if [ "$collect_conclusion" != "skipped" ] && \
     { [ -z "$c" ] || [ "$c" = "skipped" ]; } && \
     { [ -z "$cni" ] || [ "$cni" = "skipped" ]; }; then
    reason "diagnose was skipped but neither of collect's reporters ran — the run decided something and recorded nothing"
  fi
else
  # The diagnose shadow (spec 110) runs last in this job under its own
  # 5-minute bound and acts on nothing, so its span (shadow_span above,
  # gaps between its steps included) is subtracted here: a slow shadow is
  # not a stalled acting diagnose and must not file anything (SC-003). A
  # step time JQ_EPOCH cannot read leaves no span and subtracts nothing,
  # so the acting bound is never lost to it.
  d_secs="$(jq -r "$JQ_EPOCH"'
    [.jobs[] | select(.name == "diagnose" or (.name | endswith("/ diagnose")))
    | select(.started_at != null and .completed_at != null)
    | ((.completed_at | epoch) - (.started_at | epoch))
    ] | first // empty' <<<"$jobs_json")"
  if [ -n "$d_secs" ] && [ -n "$shadow_from_epoch" ]; then
    d_secs=$(( d_secs - (shadow_to_epoch - shadow_from_epoch) ))
  fi
  if [ -n "$d_secs" ] && [ "$d_secs" -gt 300 ]; then
    reason "the diagnose job ran ${d_secs}s (normal is under 75s; hard ceiling 300s) — the agent stalled"
  fi
fi

# 3 + 4 only apply when the diagnose job actually ran.
if [ -n "$diagnose_conclusion" ] && [ "$diagnose_conclusion" != "skipped" ]; then
  # 3. The diagnose agent crashed (continue-on-error hid it from the job).
  c="$(step diagnose 'Report "diagnose failed" to lifecycle issue')"
  if [ -n "$c" ] && [ "$c" != "skipped" ]; then
    reason "the diagnose agent FAILED (its 'diagnose failed' reporter ran, conclusion=$c) — the inspected run was never actually inspected"
  fi
  # 4. The read-back that parses the agent's structured output must have run.
  c="$(step diagnose 'Read back diagnose outcome')"
  if [ "$c" != "success" ]; then
    reason "diagnose read-back step conclusion is '${c:-absent}' — the agent's output was never validated"
  fi
fi

# 5. Evidence collection degraded to "could not inspect".
c="$(step collect 'Report "could not inspect" to lifecycle issue')"
if [ -n "$c" ] && [ "$c" != "skipped" ]; then
  reason "collect could not gather evidence (its 'could not inspect' reporter ran)"
fi

# 6. The internal safety net fired: something inside this green run failed.
for s in 'Report unhandled job failure' 'Report unhandled job failure to run summary'; do
  c="$(step report-unhandled-failure "$s")"
  if [ -n "$c" ] && [ "$c" != "skipped" ]; then
    reason "the unhandled-failure safety net fired ('$s' ran) — an internal job/step failed inside this run"
  fi
done
c="$(step report-unhandled-failure 'Determine failed jobs')"
if [ -n "$c" ] && [ "$c" != "success" ]; then
  reason "the safety net's own gate did not run cleanly (conclusion=$c) — failures could pass unreported"
fi

# ── Check 7: the diagnose output itself is real ─────────────────────────────
# Scoped to the OUTPUT ARTIFACT only, never the job log: the prompt is
# echoed verbatim into job logs, so grepping a log for prompt-adjacent text
# false-positives on every run.
tmpdir="$(mktemp -d)"
if gh run download "$RUN_ID" -R "$REPO" -n claude-execution-output-diagnose -D "$tmpdir" 2>/dev/null; then
  out="$tmpdir/claude-execution-output.json"
  if [ -f "$out" ]; then
    # "Found nothing" needs a real, successful terminal result record: an
    # empty log ('[]'), a missing record, is_error=true, or an error
    # subtype (error_max_turns, error_during_execution) all mean the run
    # was never truly inspected — observed live as run 30134852122 posting
    # "passed inspection" over an artifact that was literally '[]'.
    # NB: jq's // treats false like null, so `.is_error // true` would turn
    # a healthy is_error=false into true — compare directly instead.
    if ! jq -e '([.[] | select(.type=="result")] | last) as $r
        | $r != null and $r.is_error == false and $r.subtype == "success"' \
        "$out" >/dev/null 2>&1; then
      if [ "$rate_limited" = "true" ]; then
        note "diagnose execution log has no successful terminal result — expected, rate-limited run"
      else
        reason "diagnose execution log has no successful terminal result record (empty output, is_error, or an error subtype) — the agent never produced a real verdict"
      fi
    fi
    # Legacy fabrication tripwire (the old prompt's example locator).
    if grep -aq 'WebFetch denied 4 times across turns 12,15,19,22' "$out"; then
      reason "diagnose output contains the old prompt's example locator — fabricated evidence"
    fi
  fi
elif [ -n "$diagnose_conclusion" ] && [ "$diagnose_conclusion" != "skipped" ]; then
  reason "diagnose ran but left no execution-output artifact — the agent crashed before writing output, or the runner was hard-killed; no forensic record exists"
else
  note "no diagnose execution-output artifact (diagnose never ran)"
fi
rm -rf "$tmpdir"

# ── Check 8: crash signatures in the diagnose job log (backstop) ────────────
# The jobs API cannot see a crash inside a continue-on-error step (it
# reports the post-rescue conclusion), and the read-back logic that encodes
# the truth has regressed before. Grep the raw log for the crash signatures
# observed to date. A 404 means GitHub never persisted the log (seen on
# force-killed jobs) — flagged, never treated as a pass.
diagnose_job_id="$(jq -r '[.jobs[] | select(.name == "diagnose" or (.name | endswith("/ diagnose"))) | .id] | first // empty' <<<"$jobs_json")"
if [ -n "$diagnose_job_id" ] && [ "$diagnose_conclusion" != "skipped" ]; then
  if dlog="$(api "actions/jobs/$diagnose_job_id/logs" 2>/dev/null)"; then
    # spec 110: the diagnose shadow runs in this job and acts on nothing,
    # so a shadow that crashes or exhausts its turns is not a crashed
    # diagnose (SC-003). Log lines stamped strictly inside the shadow's
    # span (shadow_span above: after its first start's second, before its
    # last completion's) are left out; every other line, including the
    # boundary seconds an acting step may share, is read.
    if [ -n "$shadow_span" ]; then
      dlog="$(printf '%s\n' "$dlog" | awk -v from="${shadow_from%Z}" -v to="${shadow_to%Z}" \
        '/^[0-9][0-9][0-9][0-9]-/ { ts = substr($0, 1, 19); if (ts > from && ts < to) next } { print }')"
    fi
    if printf '%s' "$dlog" | grep -aEq '##\[error\]Action failed with error|SDK execution error|Workflow initiated by non-human actor|json-schema is not valid JSON'; then
      reason "diagnose job log carries an agent crash signature that continue-on-error hid from every API conclusion"
    fi
  else
    note "diagnose job log unavailable (404) — crash-signature check could not run"
  fi
fi

# ── Verdict ─────────────────────────────────────────────────────────────────
summary() { [ -n "${GITHUB_STEP_SUMMARY:-}" ] && echo "$1" >> "$GITHUB_STEP_SUMMARY"; echo "$1"; }

title_base="watchdog-verify: stage 8 run failed deterministic verification"

# Close on recovery (owner decision, 2026-12-13): a run that verifies
# healthy closes every open issue this script filed, with a comment naming
# the run. The issues exist to say "the watchdog is broken"; once a
# watchdog run works end to end that is no longer true, and nothing else
# ever closed them (the registry outage of 7 to 9 December left ten open
# for days after it cleared). A failure that comes back reopens its issue
# through the filing arm below, so the history stays on one issue. Only an
# issue carrying a fingerprint marker as a whole body line is this
# script's own; a line a person re-saved with CRLF endings still counts,
# as it does to the filing arm's splitlines(). Best effort: a list or close that fails is a warning,
# never a red verdict on a healthy run.
close_recovered() {
  local open n
  if ! open="$(gh issue list -R "$REPO" --state open --label pipeline-defect --limit 100 \
       --search "\"$title_base\" in:title" --json number,title,body)"; then
    echo "::warning::verify-watchdog: could not list the open verifier issues to close on recovery - any that exist stay open."
    return 0
  fi
  for n in $(jq -r --arg t "$title_base" '.[]
      | select((.title // "") | startswith($t))
      | select((.body // "") | split("\n") | map(rtrimstr("\r")) | any(test("^<!-- watchdog-verify-fingerprint: [0-9a-f]{12} -->$")))
      | .number' <<<"$open" 2>/dev/null); do
    if gh issue close "$n" -R "$REPO" --reason completed \
         --comment "🐕‍🦺 **Watchdog verifier** — run [$RUN_ID]($run_url) verified healthy, so this is closed as recovered. It reopens if the same failure comes back."; then
      note "closed issue #$n on recovery"
    else
      echo "::warning::verify-watchdog: could not close issue #$n on recovery - it stays open."
    fi
  done
}

if [ "${#fail_reasons[@]}" -eq 0 ]; then
  summary "✅ **watchdog run [$RUN_ID]($run_url) verified healthy** — conclusion, duration (${duration}s), step-level outcomes, and diagnose output all check out."
  [ "${CREATE_ISSUE:-false}" != "true" ] || close_recovered
  exit 0
fi

summary "❌ **watchdog run [$RUN_ID]($run_url) FAILED deterministic verification** (${#fail_reasons[@]} reason(s)):"
for r in "${fail_reasons[@]}"; do summary "- $r"; done

if [ "${CREATE_ISSUE:-false}" = "true" ]; then
  # One issue per distinct failure, never one issue per title (#962): a
  # fixed title deduped every later failure, whatever its cause, onto the
  # oldest open one - and once the board loop had stalled that issue
  # (board:stalled, which it never re-reads), a new failure appended there
  # was invisible to everything. The fingerprint is the fail reasons with
  # every digit run collapsed (so a duration, a median or a run id never
  # splits one failure into two), sorted, hashed; it rides in the body as a
  # hidden marker and in the title as a suffix. The run-level duration-band
  # reasons (band_reasons) are left out whenever another reason remains:
  # whether a crashing run also lands under the floor depends on that day's
  # history median, and must not split one defect into two issues. A band
  # breach alone is still its own fingerprint.
  fp_basis=()
  for r in "${fail_reasons[@]}"; do
    in_band=false
    for b in "${band_reasons[@]}"; do [ "$r" = "$b" ] && in_band=true; done
    [ "$in_band" = "true" ] || fp_basis+=("$r")
  done
  [ "${#fp_basis[@]}" -gt 0 ] || fp_basis=("${fail_reasons[@]}")
  fingerprint="$(printf '%s\n' "${fp_basis[@]}" | sed -E 's/[0-9]+/N/g' | LC_ALL=C sort -u | sha256sum | cut -c1-12)"
  fp_marker="<!-- watchdog-verify-fingerprint: $fingerprint -->"
  title="$title_base [$fingerprint]"

  # Deterministic pointers a triager needs, from data already fetched above:
  # the run this watchdog run was inspecting (stage 8's run-name carries its
  # id: "inspect <workflow> run <id> (...)" / "re-inspect run <id>", so the
  # LAST "run <digits>" is it, whatever the workflow's name holds), and
  # where the diagnose job broke. continue-on-error reports the agent's
  # failed steps as success in the jobs API, so a step whose conclusion is
  # failure is used when there is one, and otherwise the step whose time
  # window holds the job log's first ##[error] line.
  inspected_id="$(jq -r '.display_title // ""' <<<"$run_json" | grep -oE 'run [0-9]+' | tail -1 | grep -oE '[0-9]+')"
  diag='def diag: .jobs[] | select(.name == "diagnose" or (.name | endswith("/ diagnose")));'
  diagnose_job_url="$(jq -r "$diag"' [diag | .html_url // empty] | first // empty' <<<"$jobs_json")"
  first_error="$(printf '%s\n' "${dlog:-}" | grep -a -m1 '##\[error\]')"
  # "<number>|<name>" of the step, or empty.
  failed_step="$(jq -r "$diag"' [diag | .steps[]? | select(.conclusion == "failure")
    | "\(.number)|\(.name)"] | first // empty' <<<"$jobs_json")"
  step_how="its jobs-API conclusion is failure"
  # A step whose times cannot be read (see JQ_EPOCH) is skipped on its own.
  if [ -z "$failed_step" ] && [ -n "$first_error" ]; then
    failed_step="$(jq -r --arg ts "${first_error%% *}" "$diag$JQ_EPOCH"'
      ($ts | epoch) as $t
      | [diag | .steps[]? | select(.started_at != null and .completed_at != null)
         | select(try ((.started_at | epoch) <= $t and (.completed_at | epoch) >= $t) catch false)
         | "\(.number)|\(.name)"] | first // empty' <<<"$jobs_json" 2>/dev/null)"
    step_how="it was running when the job log's first ##[error] line was written"
  fi

  body="🐕‍🦺 **Watchdog verifier** — run [$RUN_ID]($run_url) failed verification:"$'\n'
  for r in "${fail_reasons[@]}"; do body+="- $r"$'\n'; done
  body+=$'\n'"**Pointers**"$'\n'
  if [ -n "$inspected_id" ]; then
    body+="- Inspected run: [$inspected_id](${run_url%/actions/runs/*}/actions/runs/$inspected_id)"$'\n'
  else
    body+="- Inspected run: not recoverable from this run's title"$'\n'
  fi
  if [ -n "$diagnose_job_url" ]; then
    if [ -n "$failed_step" ]; then
      body+="- Diagnose job: [job]($diagnose_job_url); first failed step: [${failed_step#*|}]($diagnose_job_url#step:${failed_step%%|*}:1) ($step_how)"$'\n'
    else
      body+="- Diagnose job: [job]($diagnose_job_url); no failed step is determinable from the jobs API or the job log"$'\n'
    fi
  else
    body+="- Diagnose job: absent from this run"$'\n'
  fi
  if [ -n "$first_error" ]; then
    body+="- First error in the diagnose job log: \`$(cut -c1-300 <<<"${first_error#*##\[error\]}" | tr -d '`')\`"$'\n'
  fi
  body+=$'\n'"_Filed automatically by the deterministic stage-8b verifier._"$'\n'"$fp_marker"

  # The dedup search's failure is its own outcome, never "no issue exists":
  # reading a failed search as an empty result is exactly what made settle
  # file a duplicate issue every day (#167), and this arm shipped with the
  # same shape (#169). On search failure, skip filing - the verification
  # failure above still turns the caller red, and a skipped filing is
  # recoverable while a duplicate issue is noise someone must triage.
  # A found issue is a duplicate when it carries this failure's marker AND
  # either the board loop will still read it or it is held under
  # board:stalled. board_eligibility.is_excluded() is the one home for
  # "the board loop will not act on this issue"; an issue it excludes for
  # any other reason (disposition:*, lifecycle labels) is somebody else's
  # and gets no comment. A stalled issue is the exception (owner decision,
  # 2026-12-12, reversing #962's "file anew"): it waits on the owner, the
  # Board status report lists it, and filing anew each time the loop
  # stalled the last one turned one two-day registry outage into ten
  # issues (#1583 to #1605). The exception is taken by asking is_excluded()
  # about the issue without that one label, never by reading its reason:
  # it names board:stalled first, so the reason alone would also admit an
  # issue that is stalled AND settled. It is imported from this script's
  # own directory, never the caller's cwd. With no open match, the newest
  # closed issue carrying the marker is reopened and takes the comment:
  # close_recovered above closes on a healthy run, and a failure that
  # comes back belongs on the issue that already holds its history. A
  # closed issue the board would exclude by label is left closed, as an
  # open one would be left alone. The marker must be a whole body
  # line, so log text quoted into a body can never pass for one. A
  # classifier that cannot run is reported as itself and, like a failed
  # search, files nothing.
  scripts_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
  if ! candidates="$(gh issue list -R "$REPO" --state all --label pipeline-defect --limit 100 \
       --search "\"$title_base\" $fingerprint in:title" --json number,title,state,labels,body)"; then
    echo "::error::verify-watchdog: the pipeline-defect issue search FAILED - not filing, to avoid creating a duplicate of an issue the search could not see (#167). The verification failure above still stands."
  elif ! existing="$(python3 -I -c '
import json, sys
sys.path.insert(0, sys.argv[3])
from board_eligibility import STALLED_LABEL, is_excluded
title_base, marker = sys.argv[1], sys.argv[2]
closed = None
for issue in sorted(json.loads(sys.stdin.read().strip() or "[]"), key=lambda i: i["number"]):
    kept = [l for l in (issue.get("labels") or [])
            if (l.get("name") if isinstance(l, dict) else l) != STALLED_LABEL]
    is_open = (issue.get("state") or "").upper() != "CLOSED"
    if (issue.get("title") or "").startswith(title_base) \
       and marker in (issue.get("body") or "").splitlines() \
       and not is_excluded(dict(issue, labels=kept, state="OPEN"))[0]:
        if is_open:
            print(issue["number"], "open")
            break
        closed = issue["number"]
else:
    if closed is not None:
        print(closed, "closed")
' "$title_base" "$fp_marker" "$scripts_dir" <<<"$candidates")"; then
    echo "::error::verify-watchdog: classifying the found pipeline-defect issues FAILED (board_eligibility could not run) - not filing, to avoid a duplicate of an issue that could not be classified. The verification failure above still stands."
  elif [ -n "$existing" ]; then
    existing_state="${existing#* }"
    existing="${existing%% *}"
    if [ "$existing_state" = "closed" ]; then
      gh issue reopen "$existing" -R "$REPO" \
        && note "reopened issue #$existing (same fingerprint $fingerprint came back)"
    fi
    gh issue comment "$existing" -R "$REPO" --body "$body" \
      && note "appended to existing issue #$existing (same fingerprint $fingerprint)"
  elif [ "$(jq 'length' <<<"$candidates" 2>/dev/null || echo 100)" -ge 100 ]; then
    # The search read open and closed issues together and came back at its
    # --limit 100 ceiling with no match: an older issue carrying this
    # fingerprint may sit outside the window, so "no match" is not known.
    # Same bias as a failed search - file nothing rather than a duplicate.
    # The search is narrowed to THIS fingerprint (it is in every title this
    # script writes), so closed issues for other failures never fill the
    # window: reaching the ceiling takes 100 issues titled with this one
    # fingerprint, which the reopen above keeps from accumulating.
    echo "::error::verify-watchdog: the pipeline-defect issue search returned its 100-issue ceiling with no match for fingerprint $fingerprint - not filing, since an older issue with it may lie outside the window. The verification failure above still stands."
  else
    gh issue create -R "$REPO" --title "$title" --label pipeline-defect --body "$body" \
      && note "created pipeline-defect issue (fingerprint $fingerprint)"
  fi
fi

exit 1

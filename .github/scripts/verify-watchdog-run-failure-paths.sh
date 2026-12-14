#!/usr/bin/env bash
# Gate 36 — verify-watchdog-run.sh's failure branches actually execute (#169).
#
# The stage-8b verifier is itself a safety net, and until this harness its
# error-handling branches had never run anywhere: the two `exit 2` fetch
# guards, the startup_failure shape, the history-fetch fallback, and the
# CREATE_ISSUE filing arm — which carried the same read-a-failed-search-as-
# empty defect that made settle file a duplicate issue every day (#167).
# A branch that only runs when a dependency fails needs a fixture that makes
# it fail; this file is that fixture set, following the injectable-failure
# shape of auto-update-spec-kit-tests/gh_stub.py (GH_STUB_FAIL, PR #168).
#
# Mechanics: a `gh` stub on PATH serves canned Actions-API shapes from a
# fixture dir, records every invocation, and fails any call whose argv
# matches a regex in $WD_STUB_FAIL (one per line). Scenarios drive the REAL
# shipped script through healthy and failing dependency states; mutations
# (the list at the bottom) are then applied to a COPY of the script, beside
# copies of the modules it imports, and the harness asserts each one's
# covering scenario, and only that one, goes red for the right reason
# (constitution VIII — the assertion is checked, not just the coverage).
#
# Usage: .github/scripts/verify-watchdog-run-failure-paths.sh
# Exit code: 0 = every scenario and mutation behaved; 1 = otherwise.

set -uo pipefail

SCRIPT=".github/scripts/verify-watchdog-run.sh"
bad=0
ok()   { echo "[ok] $1"; }
fail() { bad=$((bad+1)); echo "[FAIL] $1"; }

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

# ── The gh stub ─────────────────────────────────────────────────────────────
mkdir -p "$work/bin"
cat > "$work/bin/gh" <<'STUB'
#!/usr/bin/env bash
# Records argv; fails on $WD_STUB_FAIL regex match; otherwise serves the
# fixture shaped like the real API response for the endpoint asked about.
argv="$*"
printf '%s\n' "$argv" >> "$WD_CALL_LOG"
while IFS= read -r sel; do
  [ -n "$sel" ] || continue
  if grep -Eq "$sel" <<<"$argv"; then
    echo "gh: Not Found (HTTP 404) [injected: $sel]" >&2
    exit 1
  fi
done <<<"${WD_STUB_FAIL:-}"

case "$1" in
  api)
    path="$2"
    case "$path" in
      */actions/runs/*/jobs\?per_page=100)
        # jobs.first.json, when present, is served once (the full jobs read
        # before GitHub has settled the steps), then jobs.json (#1501).
        if [ -f "$WD_FIXTURES/jobs.first.json" ] && [ ! -e "$WD_FIXTURES/.jobs-first-served" ]; then
          : > "$WD_FIXTURES/.jobs-first-served"
          cat "$WD_FIXTURES/jobs.first.json"
        else
          cat "$WD_FIXTURES/jobs.json"
        fi;;
      */actions/runs/*/jobs*)   cat "$WD_FIXTURES/jobs.json";;
      */actions/runs/*)         cat "$WD_FIXTURES/run.json";;
      */actions/workflows/*/runs*) cat "$WD_FIXTURES/history.json";;
      */actions/jobs/*/logs)    cat "$WD_FIXTURES/diagnose.log";;
      *) echo "gh-stub: unmodelled api path $path" >&2; exit 1;;
    esac;;
  run)
    # gh run download <id> -R <repo> -n <name> -D <dir>
    dir=""
    name=""
    prev=""
    for a in "$@"; do
      [ "$prev" = "-D" ] && dir="$a"
      [ "$prev" = "-n" ] && name="$a"
      prev="$a"
    done
    if [ "$name" != "claude-execution-output-diagnose" ]; then
      echo "gh-stub: unmodelled artifact name '$name'" >&2
      exit 1
    fi
    if [ -f "$WD_FIXTURES/artifact.json" ] && [ -n "$dir" ]; then
      cp "$WD_FIXTURES/artifact.json" "$dir/claude-execution-output.json"
      exit 0
    fi
    echo "no artifact matches claude-execution-output-diagnose" >&2
    exit 1;;
  issue)
    case "$2" in
      list)    cat "$WD_FIXTURES/issue-search.json" 2>/dev/null || echo '[]';;
      comment) exit 0;;
      create)  exit 0;;
      close)   exit 0;;
      reopen)  exit 0;;
      *) echo "gh-stub: unmodelled issue subcommand $2" >&2; exit 1;;
    esac;;
  *) echo "gh-stub: unmodelled command $1" >&2; exit 1;;
esac
STUB
chmod +x "$work/bin/gh"

# ── Fixtures: one healthy watchdog run, in the API's real shapes ────────────
mkdir -p "$work/fixtures"
cat > "$work/fixtures/run.json" <<'JSON'
{"id": 9001, "conclusion": "success", "workflow_id": 777,
 "run_started_at": "2026-08-25T01:00:00Z", "updated_at": "2026-08-25T01:02:00Z",
 "display_title": "inspect Wing Commander · 1 intake run 8999 (failure)",
 "html_url": "https://example.invalid/o/r/actions/runs/9001"}
JSON
# Steps carry the exact display names the verifier keys on; conclusions are
# the healthy set (reporters skipped, read-back and the safety-net gate
# green). total_count feeds the zero-jobs startup check.
cat > "$work/fixtures/jobs.json" <<'JSON'
{"total_count": 3, "jobs": [
  {"id": 1, "name": "watchdog / collect", "conclusion": "success",
   "started_at": "2026-08-25T01:00:05Z", "completed_at": "2026-08-25T01:00:35Z",
   "steps": [
     {"name": "Report \"could not inspect\" to lifecycle issue", "conclusion": "skipped"}
   ]},
  {"id": 2, "name": "watchdog / diagnose", "conclusion": "success",
   "html_url": "https://example.invalid/o/r/actions/runs/9001/job/2",
   "started_at": "2026-08-25T01:00:40Z", "completed_at": "2026-08-25T01:01:40Z",
   "steps": [
     {"number": 15, "name": "Diagnose", "conclusion": "success",
      "started_at": "2026-08-25T01:00:50Z", "completed_at": "2026-08-25T01:01:10Z"},
     {"number": 16, "name": "Compute agent run verdict", "conclusion": "success",
      "started_at": "2026-08-25T01:01:10Z", "completed_at": "2026-08-25T01:01:11Z"},
     {"name": "Report \"diagnose failed\" to lifecycle issue", "conclusion": "skipped"},
     {"name": "Read back diagnose outcome", "conclusion": "success"}
   ]},
  {"id": 3, "name": "watchdog / report-unhandled-failure", "conclusion": "success",
   "started_at": "2026-08-25T01:01:45Z", "completed_at": "2026-08-25T01:01:55Z",
   "steps": [
     {"name": "Determine failed jobs", "conclusion": "success"},
     {"name": "Report unhandled job failure", "conclusion": "skipped"},
     {"name": "Report unhandled job failure to run summary", "conclusion": "skipped"}
   ]}
]}
JSON
cat > "$work/fixtures/history.json" <<'JSON'
{"workflow_runs": [
  {"id": 8001, "run_started_at": "2026-08-24T01:00:00Z", "updated_at": "2026-08-24T01:02:00Z"},
  {"id": 8002, "run_started_at": "2026-08-23T01:00:00Z", "updated_at": "2026-08-23T01:02:10Z"},
  {"id": 8003, "run_started_at": "2026-08-22T01:00:00Z", "updated_at": "2026-08-22T01:01:50Z"},
  {"id": 8004, "run_started_at": "2026-08-21T01:00:00Z", "updated_at": "2026-08-21T01:02:05Z"}
]}
JSON
cat > "$work/fixtures/artifact.json" <<'JSON'
[{"type": "result", "num_turns": 7, "is_error": false, "subtype": "success",
  "result": "no findings"}]
JSON
printf 'clean diagnose log with no crash signatures\n' > "$work/fixtures/diagnose.log"
printf '[]\n' > "$work/fixtures/issue-search.json"

# ── Scenario driver ─────────────────────────────────────────────────────────
# run_scenario <script> <stub-fail-regexes> <CREATE_ISSUE> [<cwd>] ->
# populates $rc and $out; the per-scenario assertions read both. With a
# cwd, the script runs from there by its absolute path.
run_scenario() {
  local script="$1" stub_fail="$2" create="$3" cwd="${4:-.}"
  script="$(cd "$(dirname "$script")" && pwd)/$(basename "$script")"
  : > "$work/calls.log"
  rm -f "$work/fixtures/.jobs-first-served"
  out="$(cd "$cwd" && PATH="$work/bin:$PATH" \
      WD_STEP_SETTLE_DELAY=0 WD_STEP_SETTLE_TRIES=3 \
      WD_FIXTURES="$work/fixtures" WD_CALL_LOG="$work/calls.log" \
      WD_STUB_FAIL="$stub_fail" \
      RUN_ID=9001 REPO=o/r GH_TOKEN=stub CREATE_ISSUE="$create" \
      GITHUB_STEP_SUMMARY="" bash "$script" 2>&1)"
  rc=$?
}

# scenarios <script> <tag> — the harness's whole truth table. `tag` prefixes
# every report line so mutation runs read distinctly.
scenarios() {
  local script="$1" tag="$2"

  # s1: the run fetch itself fails -> exit 2, never "verified".
  run_scenario "$script" '/actions/runs/9001$' false
  if [ "$rc" = "2" ] && grep -q "cannot fetch run" <<<"$out"; then
    ok "$tag s1: run-fetch failure exits 2 (could not verify != verified)"
  else
    fail "$tag s1: expected exit 2 + 'cannot fetch run', got rc=$rc: $(tail -1 <<<"$out")"
  fi

  # s2: the jobs fetch fails -> exit 2.
  run_scenario "$script" 'jobs\?per_page=100' false
  if [ "$rc" = "2" ] && grep -q "cannot fetch jobs" <<<"$out"; then
    ok "$tag s2: jobs-fetch failure exits 2"
  else
    fail "$tag s2: expected exit 2 + 'cannot fetch jobs', got rc=$rc: $(tail -1 <<<"$out")"
  fi

  # s3: healthy run, but the HISTORY fetch fails -> the duration band is
  # skipped (its fallback branch executes) and the verdict is still 0.
  run_scenario "$script" 'workflows/777/runs' false
  if [ "$rc" = "0" ] && grep -q "fewer than 3 prior successful runs" <<<"$out"; then
    ok "$tag s3: healthy run verifies (exit 0) with the history fallback branch executed"
  else
    fail "$tag s3: expected exit 0 + history fallback, got rc=$rc: $(tail -2 <<<"$out")"
  fi

  # s4: startup_failure -> exit 1 with the never-started reason (no job
  # evidence exists; artifact download also fails, exercising its notice arm).
  cp "$work/fixtures/run.json" "$work/run.json.bak"
  cp "$work/fixtures/jobs.json" "$work/jobs.json.bak"
  mv "$work/fixtures/artifact.json" "$work/artifact.json.bak"
  sed -i 's/"success"/"startup_failure"/' "$work/fixtures/run.json"
  printf '{"total_count": 0, "jobs": []}\n' > "$work/fixtures/jobs.json"
  run_scenario "$script" '' false
  if [ "$rc" = "1" ] && grep -q "never started" <<<"$out"; then
    ok "$tag s4: startup_failure is a red verdict, not a pass over missing evidence"
  else
    fail "$tag s4: expected exit 1 + 'never started', got rc=$rc: $(tail -2 <<<"$out")"
  fi
  mv "$work/run.json.bak" "$work/fixtures/run.json"
  mv "$work/jobs.json.bak" "$work/fixtures/jobs.json"
  mv "$work/artifact.json.bak" "$work/fixtures/artifact.json"

  # s4b (#1499): a cancelled run is stood down on -- exit 0, no issue filed.
  sed -i 's/"conclusion": "success"/"conclusion": "cancelled"/' "$work/fixtures/run.json"
  run_scenario "$script" '' true
  created="$(grep -c '^issue create' "$work/calls.log" || true)"
  if [ "$rc" = "0" ] && [ "$created" = "0" ] && grep -q "was cancelled" <<<"$out"; then
    ok "$tag s4b: a cancelled run is not a defect (exit 0, nothing filed)"
  else
    fail "$tag s4b: expected exit 0, no issue, got rc=$rc create=$created: $(tail -2 <<<"$out")"
  fi
  sed -i 's/"conclusion": "cancelled"/"conclusion": "success"/' "$work/fixtures/run.json"

  # s5: a failing run wants to file, but the dedup SEARCH fails -> no issue
  # is created (a failed search is not an empty result - the #167 shape).
  sed -i 's/"conclusion": "success"/"conclusion": "failure"/' "$work/fixtures/run.json"
  run_scenario "$script" 'issue list' true
  created="$(grep -c '^issue create' "$work/calls.log" || true)"
  if [ "$rc" = "1" ] && [ "$created" = "0" ] && grep -q "not filing" <<<"$out"; then
    ok "$tag s5: dedup-search failure skips filing instead of creating a duplicate"
  else
    fail "$tag s5: expected exit 1, zero 'issue create' calls and a 'not filing' notice; got rc=$rc create-calls=$created"
  fi

  # s6: same failing run, search WORKS. With nothing found, a new issue is
  # created whose title and body carry this failure's fingerprint; with an
  # open, board-eligible issue carrying that same fingerprint marker, the
  # comment arm runs and create does not (proves the stub returns the real
  # shape and the dedup arm consumes it).
  run_scenario "$script" '' true
  fp="$(grep -oE 'watchdog-verify-fingerprint: [0-9a-f]{12}' "$work/calls.log" | head -1 | grep -oE '[0-9a-f]{12}$')"
  created="$(grep -c '^issue create' "$work/calls.log" || true)"
  if [ "$rc" = "1" ] && [ "$created" = "1" ] && [ -n "$fp" ] \
     && grep -qF "verification [$fp] --label" "$work/calls.log"; then
    ok "$tag s6: nothing found -> one new issue, fingerprint $fp in its title and body"
  else
    fail "$tag s6: expected one 'issue create' carrying a fingerprint in title and body; got create=$created fp='$fp' rc=$rc"
  fi
  # issue_fixture <labels-json> <fingerprint> -> the search finds one open
  # issue, #42, under the title base with that fingerprint's marker.
  issue_fixture() {
    jq -n --argjson labels "$1" --arg fp "$2" \
      '[{number: 42, state: "OPEN", labels: $labels,
         title: ("watchdog-verify: stage 8 run failed deterministic verification [" + $fp + "]"),
         body: ("earlier failure\n<!-- watchdog-verify-fingerprint: " + $fp + " -->")}]' \
      > "$work/fixtures/issue-search.json"
  }
  issue_fixture '[{"name": "pipeline-defect"}]' "$fp"
  run_scenario "$script" '' true
  commented="$(grep -c '^issue comment 42' "$work/calls.log" || true)"
  created="$(grep -c '^issue create' "$work/calls.log" || true)"
  if [ "$rc" = "1" ] && [ "$commented" = "1" ] && [ "$created" = "0" ]; then
    ok "$tag s6: a found issue with the same fingerprint gets a comment, not a duplicate"
  else
    fail "$tag s6: expected one 'issue comment 42' and zero creates; got comment=$commented create=$created rc=$rc"
  fi

  # s16: the same-fingerprint issue carries board:stalled. It waits on the
  # owner and the Board status report lists it, so the repeat is a comment
  # there -- filing anew after every stall made ten issues of one outage
  # (#1583 to #1605; owner decision 2026-12-12, reversing #962).
  issue_fixture '[{"name": "pipeline-defect"}, {"name": "board:stalled"}]' "$fp"
  run_scenario "$script" '' true
  commented="$(grep -c '^issue comment 42' "$work/calls.log" || true)"
  created="$(grep -c '^issue create' "$work/calls.log" || true)"
  if [ "$rc" = "1" ] && [ "$commented" = "1" ] && [ "$created" = "0" ]; then
    ok "$tag s16: a board:stalled match gets the comment, not a duplicate"
  else
    fail "$tag s16: expected one 'issue comment 42' and zero creates; got comment=$commented create=$created rc=$rc"
  fi

  # s35 (#962): the same-fingerprint issue is excluded from the board for
  # any other reason (here a settled disposition) -> it is not this
  # failure's tracker, a comment there is read by nothing, so a new issue
  # is filed instead.
  issue_fixture '[{"name": "pipeline-defect"}, {"name": "disposition:wontfix"}]' "$fp"
  run_scenario "$script" '' true
  commented="$(grep -c '^issue comment' "$work/calls.log" || true)"
  created="$(grep -c '^issue create' "$work/calls.log" || true)"
  if [ "$rc" = "1" ] && [ "$commented" = "0" ] && [ "$created" = "1" ]; then
    ok "$tag s35: a match excluded for another reason is not appended to -- a new issue is filed"
  else
    fail "$tag s35: expected zero comments and one create; got comment=$commented create=$created rc=$rc"
  fi
  # ... and board:stalled beside that other reason changes nothing:
  # is_excluded() names board:stalled first, so a check on its reason
  # alone would comment on an issue that is stalled AND settled.
  issue_fixture '[{"name": "pipeline-defect"}, {"name": "board:stalled"}, {"name": "disposition:wontfix"}]' "$fp"
  run_scenario "$script" '' true
  commented="$(grep -c '^issue comment' "$work/calls.log" || true)"
  created="$(grep -c '^issue create' "$work/calls.log" || true)"
  if [ "$rc" = "1" ] && [ "$commented" = "0" ] && [ "$created" = "1" ]; then
    ok "$tag s35: a stalled match that is also excluded for another reason is not appended to"
  else
    fail "$tag s35: stalled and settled: expected zero comments and one create; got comment=$commented create=$created rc=$rc"
  fi
  # ... and the same holds for a CLOSED match: one the board would exclude
  # by label is not reopened (s36 covers the closed match that is).
  issue_fixture '[{"name": "pipeline-defect"}, {"name": "disposition:wontfix"}]' "$fp"
  sed -i 's/"state": "OPEN"/"state": "CLOSED"/' "$work/fixtures/issue-search.json"
  run_scenario "$script" '' true
  reopened="$(grep -c '^issue reopen' "$work/calls.log" || true)"
  created="$(grep -c '^issue create' "$work/calls.log" || true)"
  if [ "$rc" = "1" ] && [ "$reopened" = "0" ] && [ "$created" = "1" ]; then
    ok "$tag s35: a closed match excluded by label stays closed -- a new issue is filed"
  else
    fail "$tag s35: closed and settled: expected zero reopens and one create; got reopen=$reopened create=$created rc=$rc"
  fi

  # s36: the same-fingerprint issue is CLOSED (close_recovered closed it on
  # a healthy run, or a person did) and the failure is back -> it is
  # reopened and takes the comment; no new issue.
  issue_fixture '[{"name": "pipeline-defect"}]' "$fp"
  sed -i 's/"state": "OPEN"/"state": "CLOSED"/' "$work/fixtures/issue-search.json"
  run_scenario "$script" '' true
  reopened="$(grep -c '^issue reopen 42' "$work/calls.log" || true)"
  commented="$(grep -c '^issue comment 42' "$work/calls.log" || true)"
  created="$(grep -c '^issue create' "$work/calls.log" || true)"
  if [ "$rc" = "1" ] && [ "$reopened" = "1" ] && [ "$commented" = "1" ] && [ "$created" = "0" ]; then
    ok "$tag s36: a closed match is reopened and commented on, not duplicated"
  else
    fail "$tag s36: expected one reopen and one comment on 42 and zero creates; got reopen=$reopened comment=$commented create=$created rc=$rc"
  fi

  # s37: a HEALTHY run closes the open issue this script filed (a marker
  # line in its body), and only that one: an issue under the same title
  # base with no marker line is somebody else's and stays open. With
  # CREATE_ISSUE off nothing is listed or closed.
  sed -i 's/"conclusion": "failure"/"conclusion": "success"/' "$work/fixtures/run.json"
  jq -n --arg fp "$fp" \
    '[{number: 42, state: "OPEN", labels: [{name: "pipeline-defect"}, {name: "board:stalled"}],
       title: ("watchdog-verify: stage 8 run failed deterministic verification [" + $fp + "]"),
       body: ("earlier failure\n<!-- watchdog-verify-fingerprint: " + $fp + " -->")},
      {number: 43, state: "OPEN", labels: [{name: "pipeline-defect"}],
       title: "watchdog-verify: stage 8 run failed deterministic verification (notes)",
       body: "a person wrote this; it quotes `<!-- watchdog-verify-fingerprint: 000000000000 -->` mid-line"}]' \
    > "$work/fixtures/issue-search.json"
  run_scenario "$script" '' true
  closed42="$(grep -c '^issue close 42' "$work/calls.log" || true)"
  closed="$(grep -c '^issue close' "$work/calls.log" || true)"
  if [ "$rc" = "0" ] && [ "$closed42" = "1" ] && [ "$closed" = "1" ]; then
    ok "$tag s37: a healthy run closes the verifier's own open issue, and only that"
  else
    fail "$tag s37: expected rc 0 and exactly one close, of 42; got rc=$rc close42=$closed42 close=$closed: $(tail -2 <<<"$out")"
  fi
  # A marker line a person re-saved with CRLF endings is still the
  # verifier's own, as it is to the filing arm.
  jq -n --arg fp "$fp" \
    '[{number: 42, state: "OPEN", labels: [{name: "pipeline-defect"}],
       title: ("watchdog-verify: stage 8 run failed deterministic verification [" + $fp + "]"),
       body: ("earlier failure\r\n<!-- watchdog-verify-fingerprint: " + $fp + " -->\r\nedited by hand\r\n")}]' \
    > "$work/fixtures/issue-search.json"
  run_scenario "$script" '' true
  closed42="$(grep -c '^issue close 42' "$work/calls.log" || true)"
  if [ "$rc" = "0" ] && [ "$closed42" = "1" ]; then
    ok "$tag s37: a marker line with a CRLF ending still closes on recovery"
  else
    fail "$tag s37: CRLF body: expected rc 0 and one close of 42; got rc=$rc close42=$closed42"
  fi
  run_scenario "$script" '' false
  touched="$(grep -c '^issue ' "$work/calls.log" || true)"
  if [ "$rc" = "0" ] && [ "$touched" = "0" ]; then
    ok "$tag s37: with CREATE_ISSUE off a healthy run touches no issue"
  else
    fail "$tag s37: CREATE_ISSUE off: expected rc 0 and no issue calls; got rc=$rc calls=$touched"
  fi
  run_scenario "$script" 'issue list' true
  closed="$(grep -c '^issue close' "$work/calls.log" || true)"
  if [ "$rc" = "0" ] && [ "$closed" = "0" ] && grep -q "stay open" <<<"$out"; then
    ok "$tag s37: a failed list on a healthy run closes nothing and stays green"
  else
    fail "$tag s37: failed list: expected rc 0, zero closes and a 'stay open' warning; got rc=$rc close=$closed"
  fi
  sed -i 's/"conclusion": "success"/"conclusion": "failure"/' "$work/fixtures/run.json"

  # s38: the search comes back at its 100-issue ceiling with no match for
  # this fingerprint -> an older issue carrying it may lie outside the
  # window, so nothing is filed (a new issue there could be a duplicate).
  # At the ceiling WITH a match in the window, the match takes the comment.
  jq -n '[range(100) | {number: (. + 100), state: "CLOSED", labels: [{name: "pipeline-defect"}],
       title: "notes on watchdog-verify: stage 8 run failed deterministic verification",
       body: "the title search matches this, the title base does not"}]' \
    > "$work/fixtures/issue-search.json"
  run_scenario "$script" '' true
  created="$(grep -c '^issue create' "$work/calls.log" || true)"
  if [ "$rc" = "1" ] && [ "$created" = "0" ] && grep -q "100-issue ceiling" <<<"$out"; then
    ok "$tag s38: a search at its ceiling with no match files nothing"
  else
    fail "$tag s38: expected rc 1, zero creates and a ceiling notice; got rc=$rc create=$created"
  fi
  jq --arg fp "$fp" '.[0] |= (.number = 42 | .state = "OPEN"
       | .title = ("watchdog-verify: stage 8 run failed deterministic verification [" + $fp + "]")
       | .body = ("earlier failure\n<!-- watchdog-verify-fingerprint: " + $fp + " -->"))' \
    "$work/fixtures/issue-search.json" > "$work/fixtures/issue-search.json.tmp" \
    && mv "$work/fixtures/issue-search.json.tmp" "$work/fixtures/issue-search.json"
  run_scenario "$script" '' true
  commented="$(grep -c '^issue comment 42' "$work/calls.log" || true)"
  created="$(grep -c '^issue create' "$work/calls.log" || true)"
  if [ "$rc" = "1" ] && [ "$commented" = "1" ] && [ "$created" = "0" ]; then
    ok "$tag s38: at the ceiling, a match inside the window still takes the comment"
  else
    fail "$tag s38: ceiling with a match: expected one comment on 42 and zero creates; got comment=$commented create=$created rc=$rc"
  fi
  # The search itself is narrowed to this failure's fingerprint, so closed
  # issues for OTHER failures can never fill the window and block filing.
  if grep -E '^issue list ' "$work/calls.log" | grep -q -- "--search .* $fp in:title"; then
    ok "$tag s38: the duplicate search is narrowed to this fingerprint"
  else
    fail "$tag s38: the duplicate search does not name fingerprint $fp: $(grep -E '^issue list ' "$work/calls.log" | head -1)"
  fi

  # s17 (#962): an open, eligible issue under the same title base but with
  # a different fingerprint is a different failure -> a new issue.
  issue_fixture '[{"name": "pipeline-defect"}]' "000000000000"
  run_scenario "$script" '' true
  commented="$(grep -c '^issue comment' "$work/calls.log" || true)"
  created="$(grep -c '^issue create' "$work/calls.log" || true)"
  if [ "$rc" = "1" ] && [ "$commented" = "0" ] && [ "$created" = "1" ]; then
    ok "$tag s17: a different-fingerprint issue is not appended to -- a new issue is filed"
  else
    fail "$tag s17: expected zero comments and one create; got comment=$commented create=$created rc=$rc"
  fi
  printf '[]\n' > "$work/fixtures/issue-search.json"

  # s18: the filed body points at the inspected run (from the run title)
  # and at the diagnose step the log's first ##[error] line fell in. Every
  # step reads success in the jobs API (continue-on-error), as on
  # 2026-10-09, so the step comes from the log line's timestamp; at
  # 01:01:10 the Diagnose step (ending 01:01:10) wins over the verdict
  # step starting that same second.
  cp "$work/fixtures/diagnose.log" "$work/diagnose.log.bak"
  printf '2026-08-25T01:01:00.1000000Z starting\n2026-08-25T01:01:10.5000000Z ##[error]unzip is required to install Bun\n' > "$work/fixtures/diagnose.log"
  run_scenario "$script" '' true
  if [ "$rc" = "1" ] \
     && grep -qF 'Inspected run: [8999](https://example.invalid/o/r/actions/runs/8999)' "$work/calls.log" \
     && grep -qF 'first failed step: [Diagnose](https://example.invalid/o/r/actions/runs/9001/job/2#step:15:1)' "$work/calls.log" \
     && grep -qF 'First error in the diagnose job log: `unzip is required to install Bun`' "$work/calls.log"; then
    ok "$tag s18: the filed body names the inspected run, the failed diagnose step and its first error"
  else
    fail "$tag s18: expected inspected-run, failed-step and first-error pointers in the filed body; got rc=$rc: $(grep -E 'Inspected run|Diagnose job|First error' "$work/calls.log" | tr '\n' ' ')"
  fi

  # s23: the same failure with the step times in the shape the REST docs
  # show (fractional seconds, a -07:00 offset) instead of the whole-second
  # Z observed: the log line still lands in the Diagnose step, never in
  # "no failed step is determinable".
  cp "$work/fixtures/jobs.json" "$work/jobs.json.bak_ts"
  sed -i 's/"2026-08-25T01:00:50Z", "completed_at": "2026-08-25T01:01:10Z"/"2026-08-24T18:00:50.000-07:00", "completed_at": "2026-08-24T18:01:10.000-07:00"/;
          s/"2026-08-25T01:01:10Z", "completed_at": "2026-08-25T01:01:11Z"/"2026-08-24T18:01:10.000-07:00", "completed_at": "2026-08-24T18:01:11.000-07:00"/' \
    "$work/fixtures/jobs.json"
  run_scenario "$script" '' true
  if [ "$rc" = "1" ] \
     && grep -qF 'first failed step: [Diagnose](https://example.invalid/o/r/actions/runs/9001/job/2#step:15:1)' "$work/calls.log"; then
    ok "$tag s23: offset/fractional step times still locate the failed diagnose step"
  else
    fail "$tag s23: expected the Diagnose step pointer with offset step times; got rc=$rc: $(grep -o 'Diagnose job: [^)]*)[^)]*' "$work/calls.log")"
  fi
  mv "$work/jobs.json.bak_ts" "$work/fixtures/jobs.json"
  mv "$work/diagnose.log.bak" "$work/fixtures/diagnose.log"

  # s19: the same failure, but this time the run also landed under the
  # history-derived duration floor (30s against a 48s floor). Whether it
  # does depends on that day's median, not the defect, so the fingerprint
  # must still be s6's - one defect, one issue.
  cp "$work/fixtures/run.json" "$work/run.json.bak_fp"
  sed -i 's/"updated_at": "2026-08-25T01:02:00Z"/"updated_at": "2026-08-25T01:00:30Z"/' "$work/fixtures/run.json"
  run_scenario "$script" '' true
  fp19="$(grep -oE 'watchdog-verify-fingerprint: [0-9a-f]{12}' "$work/calls.log" | head -1 | grep -oE '[0-9a-f]{12}$')"
  if [ "$rc" = "1" ] && grep -q "too fast to have done real work" <<<"$out" \
     && [ -n "$fp" ] && [ "$fp19" = "$fp" ]; then
    ok "$tag s19: an incidental duration-floor breach leaves the fingerprint unchanged ($fp19)"
  else
    fail "$tag s19: expected the floor breach and s6's fingerprint '$fp'; got fp='$fp19' rc=$rc"
  fi
  cp "$work/run.json.bak_fp" "$work/fixtures/run.json"

  # s20: the verifier run from another directory (a working-directory:, a
  # caller outside the repo root) still classifies the found issues -
  # board_eligibility is imported from the script's own directory - so the
  # same-fingerprint eligible issue is commented, not left unfiled.
  issue_fixture '[{"name": "pipeline-defect"}]' "$fp"
  run_scenario "$script" '' true "$work"
  commented="$(grep -c '^issue comment 42' "$work/calls.log" || true)"
  if [ "$rc" = "1" ] && [ "$commented" = "1" ] && ! grep -q "not filing" <<<"$out"; then
    ok "$tag s20: run from outside the repo root, the dedup arm still classifies and comments"
  else
    fail "$tag s20: expected one 'issue comment 42' from a foreign cwd; got comment=$commented rc=$rc: $(grep -m1 'not filing' <<<"$out")"
  fi

  # s22: a candidate whose body holds the marker only inside quoted log text
  # (the first-error excerpt), not as a line of its own, is not this
  # failure's issue - a new one is filed.
  jq -n --arg fp "$fp" \
    '[{number: 42, state: "OPEN", labels: [{name: "pipeline-defect"}],
       title: ("watchdog-verify: stage 8 run failed deterministic verification [" + $fp + "]"),
       body: ("- First error in the diagnose job log: `<!-- watchdog-verify-fingerprint: " + $fp + " -->`")}]' \
    > "$work/fixtures/issue-search.json"
  run_scenario "$script" '' true
  commented="$(grep -c '^issue comment' "$work/calls.log" || true)"
  created="$(grep -c '^issue create' "$work/calls.log" || true)"
  if [ "$rc" = "1" ] && [ "$commented" = "0" ] && [ "$created" = "1" ]; then
    ok "$tag s22: a marker that is only quoted log text is not a match -- a new issue is filed"
  else
    fail "$tag s22: expected zero comments and one create; got comment=$commented create=$created rc=$rc"
  fi
  printf '[]\n' > "$work/fixtures/issue-search.json"

  # s21: the inspected run's id is the LAST "run <digits>" in the title, so
  # a workflow whose own name carries one cannot misdirect the pointer.
  sed -i 's/inspect Wing Commander · 1 intake run 8999/inspect Nightly run 2 smoke run 8999/' "$work/fixtures/run.json"
  run_scenario "$script" '' true
  if [ "$rc" = "1" ] \
     && grep -qF 'Inspected run: [8999](https://example.invalid/o/r/actions/runs/8999)' "$work/calls.log"; then
    ok "$tag s21: a 'run <n>' inside the workflow name does not displace the inspected run id"
  else
    fail "$tag s21: expected the inspected-run pointer to name 8999; got rc=$rc: $(grep -o 'Inspected run: [^ ]*' "$work/calls.log")"
  fi
  mv "$work/run.json.bak_fp" "$work/fixtures/run.json"
  sed -i 's/"conclusion": "failure"/"conclusion": "success"/' "$work/fixtures/run.json"

  # ── specs/047-rate-limited-verdict: the verifier's rate-limited suppression ──
  cp "$work/fixtures/run.json" "$work/run.json.bak_rl"
  cp "$work/fixtures/jobs.json" "$work/jobs.json.bak_rl"
  cp "$work/fixtures/artifact.json" "$work/artifact.json.bak_rl"

  # A rate-limited diagnose job: "Report rate-limited..." ran, "Report
  # diagnose failed..." was skipped, a short (under-floor) run duration, and
  # a terminal artifact shaped like the real #300/#278 evidence (429).
  cat > "$work/fixtures/run.json" <<'JSON'
{"id": 9001, "conclusion": "success", "workflow_id": 777,
 "run_started_at": "2026-08-25T01:00:00Z", "updated_at": "2026-08-25T01:00:15Z",
 "html_url": "https://example.invalid/runs/9001"}
JSON
  cat > "$work/fixtures/jobs.json" <<'JSON'
{"total_count": 3, "jobs": [
  {"id": 1, "name": "watchdog / collect", "conclusion": "success",
   "started_at": "2026-08-25T01:00:00Z", "completed_at": "2026-08-25T01:00:05Z",
   "steps": [
     {"name": "Report \"could not inspect\" to lifecycle issue", "conclusion": "skipped"}
   ]},
  {"id": 2, "name": "watchdog / diagnose", "conclusion": "success",
   "started_at": "2026-08-25T01:00:05Z", "completed_at": "2026-08-25T01:00:10Z",
   "steps": [
     {"name": "Report \"rate-limited\" to lifecycle issue", "conclusion": "success"},
     {"name": "Report \"diagnose failed\" to lifecycle issue", "conclusion": "skipped"},
     {"name": "Read back diagnose outcome", "conclusion": "success"}
   ]},
  {"id": 3, "name": "watchdog / report-unhandled-failure", "conclusion": "success",
   "started_at": "2026-08-25T01:00:11Z", "completed_at": "2026-08-25T01:00:14Z",
   "steps": [
     {"name": "Determine failed jobs", "conclusion": "success"},
     {"name": "Report unhandled job failure", "conclusion": "skipped"},
     {"name": "Report unhandled job failure to run summary", "conclusion": "skipped"}
   ]}
]}
JSON
  cat > "$work/fixtures/artifact.json" <<'JSON'
[{"type": "rate_limit_event", "status": "rejected", "resetsAt": "2026-08-25T05:00:00Z"},
 {"type": "result", "num_turns": 0, "is_error": true, "subtype": "success",
  "terminal_reason": "api_error", "api_error_status": 429, "result": ""}]
JSON

  # s7: rate-limited diagnose, nothing else wrong -> exits 0, no pipeline-
  # defect issue created or commented.
  run_scenario "$script" '' true
  created="$(grep -c '^issue create' "$work/calls.log" || true)"
  commented="$(grep -c '^issue comment' "$work/calls.log" || true)"
  if [ "$rc" = "0" ] && [ "$created" = "0" ] && [ "$commented" = "0" ]; then
    ok "$tag s7: rate-limited diagnose alone verifies healthy, no pipeline-defect issue"
  else
    fail "$tag s7: expected exit 0 and zero issue create/comment calls; got rc=$rc create=$created comment=$commented"
  fi

  # s8: rate-limited diagnose AND an unrelated red job (collect) -> exits 1
  # for the unrelated reason alone; the suppressed reasons stay silent.
  sed -i 's/"name": "watchdog \/ collect", "conclusion": "success"/"name": "watchdog \/ collect", "conclusion": "failure"/' "$work/fixtures/jobs.json"
  run_scenario "$script" '' true
  created="$(grep -c '^issue create' "$work/calls.log" || true)"
  if [ "$rc" = "1" ] && [ "$created" = "1" ] \
     && grep -q "failed jobs: watchdog / collect" <<<"$out" \
     && ! grep -q "too fast to have done real work" <<<"$out" \
     && ! grep -q "no successful terminal result record" <<<"$out"; then
    ok "$tag s8: rate-limited diagnose plus an unrelated red job fails, and files, for that reason alone"
  else
    fail "$tag s8: expected exit 1 + one issue-create naming only the unrelated red job, got rc=$rc create=$created: $(tail -5 <<<"$out")"
  fi
  sed -i 's/"name": "watchdog \/ collect", "conclusion": "failure"/"name": "watchdog \/ collect", "conclusion": "success"/' "$work/fixtures/jobs.json"

  # s9: rate-limited diagnose AND a stalled RUN duration (ceiling breach) ->
  # exits 1 for the stall alone -- proves the ceiling arm is genuinely
  # unaffected by the floor-arm suppression.
  cat > "$work/fixtures/run.json" <<'JSON'
{"id": 9001, "conclusion": "success", "workflow_id": 777,
 "run_started_at": "2026-08-25T01:00:00Z", "updated_at": "2026-08-25T02:00:00Z",
 "html_url": "https://example.invalid/runs/9001"}
JSON
  run_scenario "$script" '' false
  if [ "$rc" = "1" ] && grep -qE "over the [0-9]+s ceiling" <<<"$out" \
     && ! grep -q "too fast to have done real work" <<<"$out" \
     && ! grep -q "no successful terminal result record" <<<"$out"; then
    ok "$tag s9: a rate-limited diagnose plus a stalled run fails for the stall alone"
  else
    fail "$tag s9: expected exit 1 naming only the ceiling breach, got rc=$rc: $(tail -5 <<<"$out")"
  fi

  # s10: the "Report rate-limited..." step is absent from the jobs response
  # (a degraded/unreadable evidence read, the same real 429 artifact) ->
  # rate_limited resolves to false and the pre-existing checks (floor,
  # missing successful terminal result) still fire -- fails safe, never a
  # silent pass over a run that really was rejected.
  cp "$work/jobs.json.bak_rl" "$work/fixtures/jobs.json"
  cat > "$work/fixtures/run.json" <<'JSON'
{"id": 9001, "conclusion": "success", "workflow_id": 777,
 "run_started_at": "2026-08-25T01:00:00Z", "updated_at": "2026-08-25T01:00:15Z",
 "html_url": "https://example.invalid/runs/9001"}
JSON
  run_scenario "$script" '' false
  if [ "$rc" = "1" ] && grep -q "too fast to have done real work" <<<"$out" \
     && grep -q "no successful terminal result record" <<<"$out"; then
    ok "$tag s10: the rate-limited report step absent from the jobs response fails safe -- pre-existing checks still fire, never a silent pass"
  else
    fail "$tag s10: expected exit 1 with both pre-existing reasons firing, got rc=$rc: $(tail -5 <<<"$out")"
  fi

  mv "$work/run.json.bak_rl" "$work/fixtures/run.json"
  mv "$work/jobs.json.bak_rl" "$work/fixtures/jobs.json"
  mv "$work/artifact.json.bak_rl" "$work/fixtures/artifact.json"

  # ── MF-01: the floor arm must key off THIS run's own diagnose_conclusion,
  # not just the median, against history that still predates the clean path
  # (fixtures/history.json here is the file-top old-shape set: four ~120s
  # agent-bearing runs, median 120s, floor 48s) -- the exact transition
  # window fold(leg-0) flagged: for the first runs after merge, the "last 20
  # successful runs" history is still all agent-bearing.
  cp "$work/fixtures/run.json" "$work/run.json.bak_mf01"
  cp "$work/fixtures/jobs.json" "$work/jobs.json.bak_mf01"
  cp "$work/fixtures/artifact.json" "$work/artifact.json.bak_mf01"

  # s14: a 33s clean-path run (diagnose skipped, pass posted from collect)
  # against the OLD-shape history (floor=48s from that history alone) must
  # still PASS -- the floor arm does not apply when diagnose didn't run.
  sed -i 's/"updated_at": "2026-08-25T01:02:00Z"/"updated_at": "2026-08-25T01:00:33Z"/' "$work/fixtures/run.json"
  cat > "$work/fixtures/jobs.json" <<'JSON'
{"total_count": 3, "jobs": [
  {"id": 1, "name": "watchdog / collect", "conclusion": "success",
   "started_at": "2026-08-25T01:00:03Z", "completed_at": "2026-08-25T01:00:28Z",
   "steps": [
     {"name": "Report \"could not inspect\" to lifecycle issue", "conclusion": "skipped"},
     {"name": "Report \"passed inspection\" to lifecycle issue (empty signal set, no agent)", "conclusion": "success"}
   ]},
  {"id": 2, "name": "watchdog / diagnose", "conclusion": "skipped",
   "started_at": null, "completed_at": null, "steps": []},
  {"id": 3, "name": "watchdog / report-unhandled-failure", "conclusion": "success",
   "started_at": "2026-08-25T01:00:29Z", "completed_at": "2026-08-25T01:00:33Z",
   "steps": [
     {"name": "Determine failed jobs", "conclusion": "success"},
     {"name": "Report unhandled job failure", "conclusion": "skipped"},
     {"name": "Report unhandled job failure to run summary", "conclusion": "skipped"}
   ]}
]}
JSON
  rm -f "$work/fixtures/artifact.json"
  run_scenario "$script" '' false
  if [ "$rc" = "0" ] && ! grep -q "too fast to have done real work" <<<"$out"; then
    ok "$tag s14: a 33s clean-path run against old-shape (agent-bearing) history still passes -- the floor arm is scoped to diagnose having run"
  else
    fail "$tag s14: expected exit 0 with no floor breach, got rc=$rc: $(tail -5 <<<"$out")"
  fi

  # s15: the SAME 33s duration and the SAME old-shape history, but diagnose
  # actually ran (the base fixture's shape) -- must still FAIL the floor,
  # proving MF-01 scoped the exemption to the clean path and did not just
  # widen the floor for everyone.
  cp "$work/jobs.json.bak_mf01" "$work/fixtures/jobs.json"
  cp "$work/artifact.json.bak_mf01" "$work/fixtures/artifact.json"
  run_scenario "$script" '' false
  if [ "$rc" = "1" ] && grep -q "too fast to have done real work" <<<"$out"; then
    ok "$tag s15: the same 33s duration still fails when diagnose actually ran -- the floor exemption never widened"
  else
    fail "$tag s15: expected exit 1 + 'too fast to have done real work', got rc=$rc: $(tail -5 <<<"$out")"
  fi

  mv "$work/run.json.bak_mf01" "$work/fixtures/run.json"
  rm -f "$work/jobs.json.bak_mf01" "$work/artifact.json.bak_mf01"

  # ── specs/058-per-job-minute-floor: the clean-path healthy shape ──────────
  # An inspection whose aggregate signal set is empty now skips diagnose
  # entirely and posts the pass from collect (FR-011). The whole run is
  # collect plus report-unhandled-failure -- ~33s, which the verifier's old
  # 40s absolute floor would have failed as "too fast to have done real
  # work", and which leaves no execution-output artifact and no metrics
  # record because no agent ran. This is a PASSING shape; s12 and s13 below
  # prove the checks it walks past are still load-bearing.
  cp "$work/fixtures/run.json" "$work/run.json.bak_cp"
  cp "$work/fixtures/jobs.json" "$work/jobs.json.bak_cp"
  cp "$work/fixtures/history.json" "$work/history.json.bak_cp"
  mv "$work/fixtures/artifact.json" "$work/artifact.json.bak_cp"

  cat > "$work/fixtures/run.json" <<'JSON'
{"id": 9001, "conclusion": "success", "workflow_id": 777,
 "run_started_at": "2026-08-25T01:00:00Z", "updated_at": "2026-08-25T01:00:33Z",
 "html_url": "https://example.invalid/runs/9001"}
JSON
  # A history of clean-path runs: the median term lands at 13s, so the
  # ABSOLUTE floor is what these scenarios actually exercise.
  cat > "$work/fixtures/history.json" <<'JSON'
{"workflow_runs": [
  {"id": 8001, "run_started_at": "2026-08-24T01:00:00Z", "updated_at": "2026-08-24T01:00:35Z"},
  {"id": 8002, "run_started_at": "2026-08-23T01:00:00Z", "updated_at": "2026-08-23T01:00:33Z"},
  {"id": 8003, "run_started_at": "2026-08-22T01:00:00Z", "updated_at": "2026-08-22T01:00:36Z"},
  {"id": 8004, "run_started_at": "2026-08-21T01:00:00Z", "updated_at": "2026-08-21T01:00:34Z"}
]}
JSON
  cat > "$work/fixtures/jobs.json" <<'JSON'
{"total_count": 3, "jobs": [
  {"id": 1, "name": "watchdog / collect", "conclusion": "success",
   "started_at": "2026-08-25T01:00:03Z", "completed_at": "2026-08-25T01:00:28Z",
   "steps": [
     {"name": "Report \"could not inspect\" to lifecycle issue", "conclusion": "skipped"},
     {"name": "Report \"passed inspection\" to lifecycle issue (empty signal set, no agent)", "conclusion": "success"}
   ]},
  {"id": 2, "name": "watchdog / diagnose", "conclusion": "skipped",
   "started_at": null, "completed_at": null, "steps": []},
  {"id": 3, "name": "watchdog / report-unhandled-failure", "conclusion": "success",
   "started_at": "2026-08-25T01:00:29Z", "completed_at": "2026-08-25T01:00:33Z",
   "steps": [
     {"name": "Determine failed jobs", "conclusion": "success"},
     {"name": "Report unhandled job failure", "conclusion": "skipped"},
     {"name": "Report unhandled job failure to run summary", "conclusion": "skipped"}
   ]}
]}
JSON

  # s11: the clean path verifies healthy and files nothing -- no agent, no
  # execution-output artifact, no metrics record, 33s end to end.
  run_scenario "$script" '' true
  created="$(grep -c '^issue create' "$work/calls.log" || true)"
  if [ "$rc" = "0" ] && [ "$created" = "0" ] \
     && grep -q "diagnose skipped" <<<"$out" \
     && ! grep -q "too fast to have done real work" <<<"$out"; then
    ok "$tag s11: the clean path (diagnose skipped, pass posted from collect) verifies healthy"
  else
    fail "$tag s11: expected exit 0 with no issue filed, got rc=$rc create=$created: $(tail -5 <<<"$out")"
  fi

  # s12 (revised by MF-01): the same clean shape, but 15s -- under what
  # USED to be the re-scaled absolute floor. MF-01 scopes the floor arm to
  # runs where diagnose actually ran, so a clean-path run this fast now
  # passes too; s14/s15 (below the fixtures reset) are what prove the
  # floor still bites an AGENT-BEARING run this fast, so removing it
  # entirely is still caught.
  sed -i 's/"updated_at": "2026-08-25T01:00:33Z"/"updated_at": "2026-08-25T01:00:15Z"/' "$work/fixtures/run.json"
  run_scenario "$script" '' false
  if [ "$rc" = "0" ] && ! grep -q "too fast to have done real work" <<<"$out"; then
    ok "$tag s12: a 15s clean-path run passes -- MF-01 the floor arm does not apply when diagnose was skipped, at any duration"
  else
    fail "$tag s12: expected exit 0 with no floor breach, got rc=$rc: $(tail -5 <<<"$out")"
  fi
  sed -i 's/"updated_at": "2026-08-25T01:00:15Z"/"updated_at": "2026-08-25T01:00:33Z"/' "$work/fixtures/run.json"

  # s13: diagnose skipped and NEITHER of collect's reporters ran -- the run
  # decided something and recorded nothing. A skipped agent is only healthy
  # when the deterministic pass (or the could-not-inspect degradation) was
  # actually posted.
  sed -i 's/{"name": "Report \\"passed inspection\\" to lifecycle issue (empty signal set, no agent)", "conclusion": "success"}/{"name": "Report \\"passed inspection\\" to lifecycle issue (empty signal set, no agent)", "conclusion": "skipped"}/' "$work/fixtures/jobs.json"
  run_scenario "$script" '' false
  if [ "$rc" = "1" ] && grep -q "neither of collect's reporters ran" <<<"$out"; then
    ok "$tag s13: a silent clean path (agent skipped, nothing posted) fails"
  else
    fail "$tag s13: expected exit 1 + 'neither of collect's reporters ran', got rc=$rc: $(tail -5 <<<"$out")"
  fi

  # s13b: collect itself was skipped (an upstream job such as
  # verify-image-prerequisites failed): no reporter was owed, so the
  # "recorded nothing" reason must not be added on top of the failed job.
  sed -i '/"name": "watchdog \/ collect"/s/"conclusion": "success"/"conclusion": "skipped"/' "$work/fixtures/jobs.json"
  run_scenario "$script" '' false
  if ! grep -q "neither of collect's reporters ran" <<<"$out"; then
    ok "$tag s13b: a skipped collect does not draw the 'recorded nothing' reason"
  else
    fail "$tag s13b: skipped collect still drew 'neither of collect's reporters ran': $(tail -5 <<<"$out")"
  fi

  # s13c: no collect job in the jobs list at all (not skipped): that is not
  # a collect that decided nothing, it is a run whose shape we cannot read,
  # so the "recorded nothing" reason must still fire.
  sed -i '/"name": "watchdog \/ collect"/s/"name": "watchdog \/ collect"/"name": "watchdog \/ other"/' "$work/fixtures/jobs.json"
  run_scenario "$script" '' false
  if grep -q "neither of collect's reporters ran" <<<"$out"; then
    ok "$tag s13c: a missing collect job still draws the 'recorded nothing' reason"
  else
    fail "$tag s13c: missing collect job drew no 'neither of collect's reporters ran': $(tail -5 <<<"$out")"
  fi

  mv "$work/run.json.bak_cp" "$work/fixtures/run.json"
  mv "$work/jobs.json.bak_cp" "$work/fixtures/jobs.json"
  mv "$work/history.json.bak_cp" "$work/fixtures/history.json"
  mv "$work/artifact.json.bak_cp" "$work/fixtures/artifact.json"

  # s24 (spec 110): a 400s diagnose job, 300s of it the diagnose shadow's
  # steps (offset step times, as the REST docs show them). The shadow runs
  # last, acts on nothing and has its own 5-minute bound, so the acting
  # diagnose's 300s stall ceiling is measured without it: healthy.
  # s25: the same 400s job with no shadow step is a stalled acting
  # diagnose, exactly as before spec 110.
  cp "$work/fixtures/run.json" "$work/run.json.bak_sh"
  cp "$work/fixtures/jobs.json" "$work/jobs.json.bak_sh"
  cat > "$work/fixtures/run.json" <<'JSON'
{"id": 9001, "conclusion": "success", "workflow_id": 777,
 "run_started_at": "2026-08-25T01:00:00Z", "updated_at": "2026-08-25T01:08:00Z",
 "display_title": "inspect Wing Commander · 1 intake run 8999 (failure)",
 "html_url": "https://example.invalid/o/r/actions/runs/9001"}
JSON
  shadow_jobs() {
    jq -n --arg shadow "$1" '{"total_count": 2, "jobs": [
      {"id": 2, "name": "watchdog / diagnose", "conclusion": "success",
       "started_at": "2026-08-25T01:00:40Z", "completed_at": "2026-08-25T01:07:20Z",
       "steps": [
         {"number": 15, "name": "Diagnose", "conclusion": "success",
          "started_at": "2026-08-24T18:00:50.000-07:00", "completed_at": "2026-08-24T18:01:10.000-07:00"},
         {"name": "Report \"diagnose failed\" to lifecycle issue", "conclusion": "skipped"},
         {"name": "Read back diagnose outcome", "conclusion": "success"},
         {"number": 30, "name": $shadow, "conclusion": "success",
          "started_at": "2026-08-24T18:01:45.000-07:00", "completed_at": "2026-08-24T18:06:45.000-07:00"}
       ]},
      {"id": 3, "name": "watchdog / report-unhandled-failure", "conclusion": "success",
       "started_at": "2026-08-25T01:07:25Z", "completed_at": "2026-08-25T01:07:35Z",
       "steps": [
         {"name": "Determine failed jobs", "conclusion": "success"},
         {"name": "Report unhandled job failure", "conclusion": "skipped"},
         {"name": "Report unhandled job failure to run summary", "conclusion": "skipped"}
       ]}]}' > "$work/fixtures/jobs.json"
  }
  shadow_jobs "Diagnose shadow"
  run_scenario "$script" '' false
  if [ "$rc" = "0" ] && ! grep -q "the agent stalled" <<<"$out"; then
    ok "$tag s24: 300s of diagnose-shadow steps do not count against the acting diagnose's ceiling"
  else
    fail "$tag s24: expected exit 0 with no stall, got rc=$rc: $(tail -3 <<<"$out")"
  fi
  shadow_jobs "Some other step"
  run_scenario "$script" '' false
  if [ "$rc" = "1" ] && grep -q "the diagnose job ran 400s" <<<"$out"; then
    ok "$tag s25: a 400s diagnose job with no shadow step is still a stalled diagnose"
  else
    fail "$tag s25: expected exit 1 naming the 400s stall, got rc=$rc: $(tail -3 <<<"$out")"
  fi
  # s26 (spec 110): the same healthy shadow-bearing job, but the diagnose
  # shadow crashed: its agent action logged a crash signature after the
  # first shadow step started (01:01:45Z). The shadow acts on nothing, so
  # 8b's crash-signature check must not read it as a crashed diagnose.
  # (a 110s job, so the duration ceiling has nothing to say either way)
  shadow_jobs "Diagnose shadow"
  sed -i 's/"completed_at": "2026-08-25T01:07:20Z"/"completed_at": "2026-08-25T01:02:30Z"/' "$work/fixtures/jobs.json"
  cp "$work/fixtures/diagnose.log" "$work/diagnose.log.bak_sh"
  printf '2026-08-25T01:00:55.0000000Z diagnose ran\n2026-08-25T01:02:00.0000000Z ##[error]Action failed with error: SDK execution error\n' > "$work/fixtures/diagnose.log"
  run_scenario "$script" '' false
  if [ "$rc" = "0" ] && ! grep -q "crash signature" <<<"$out"; then
    ok "$tag s26: a crash signature logged inside the diagnose shadow is not a crashed diagnose"
  else
    fail "$tag s26: expected exit 0 with no crash-signature reason, got rc=$rc: $(tail -3 <<<"$out")"
  fi
  # s27: the same job, but the crash line is stamped AFTER the shadow's
  # last step (01:06:45Z) -- an acting post-step's -- so it is still read.
  printf '2026-08-25T01:00:55.0000000Z diagnose ran\n2026-08-25T01:06:50.0000000Z ##[error]Action failed with error: SDK execution error\n' > "$work/fixtures/diagnose.log"
  run_scenario "$script" '' false
  if [ "$rc" = "1" ] && grep -q "crash signature" <<<"$out"; then
    ok "$tag s27: a crash logged after the shadow's steps is still a crash signature"
  else
    fail "$tag s27: expected exit 1 naming the crash signature, got rc=$rc: $(tail -3 <<<"$out")"
  fi
  # s29: an acting step's crash stamped in the very second the shadow's
  # first step starts (01:01:45Z) is still read: step times are whole
  # seconds, so the boundary second is shared.
  printf '2026-08-25T01:00:55.0000000Z diagnose ran\n2026-08-25T01:01:45.1000000Z ##[error]Action failed with error: SDK execution error\n' > "$work/fixtures/diagnose.log"
  run_scenario "$script" '' false
  if [ "$rc" = "1" ] && grep -q "crash signature" <<<"$out"; then
    ok "$tag s29: a crash in the shadow's first second, from the acting tail, is still read"
  else
    fail "$tag s29: expected exit 1 naming the crash signature, got rc=$rc: $(tail -3 <<<"$out")"
  fi
  # s28: the shadow never ran (its steps skipped, the default), so a crash
  # logged at the time its skipped step reports is the diagnose's own.
  jq '(.jobs[].steps[] | select(.name == "Diagnose shadow") | .conclusion) = "skipped"' \
    "$work/fixtures/jobs.json" > "$work/jobs.json.tmp" && mv "$work/jobs.json.tmp" "$work/fixtures/jobs.json"
  printf '2026-08-25T01:00:55.0000000Z diagnose ran\n2026-08-25T01:02:00.0000000Z ##[error]Action failed with error: SDK execution error\n' > "$work/fixtures/diagnose.log"
  run_scenario "$script" '' false
  if [ "$rc" = "1" ] && grep -q "crash signature" <<<"$out"; then
    ok "$tag s28: a skipped shadow step cuts nothing from the diagnose log"
  else
    fail "$tag s28: expected exit 1 naming the crash signature, got rc=$rc: $(tail -3 <<<"$out")"
  fi
  # s30 (review gate round 9): the shadow's steps are subtracted as one
  # span, gaps between them included. A 400s job whose two shadow steps
  # run 5s each, 300s apart first start to last end, is a healthy acting
  # diagnose; summing the two steps alone leaves 390s, a false stall.
  shadow_jobs "Diagnose shadow"
  jq '(.jobs[0].steps) |= map(if .name == "Diagnose shadow"
        then .started_at = "2026-08-25T01:06:40Z" | .completed_at = "2026-08-25T01:06:45Z"
        else . end)
      | .jobs[0].steps += [{"number": 25, "name": "Prepare the diagnose shadow",
          "conclusion": "success", "started_at": "2026-08-25T01:01:45Z",
          "completed_at": "2026-08-25T01:01:50Z"}]' \
    "$work/fixtures/jobs.json" > "$work/jobs.json.tmp" && mv "$work/jobs.json.tmp" "$work/fixtures/jobs.json"
  printf '2026-08-25T01:00:55.0000000Z diagnose ran\n' > "$work/fixtures/diagnose.log"
  run_scenario "$script" '' false
  if [ "$rc" = "0" ] && ! grep -q "the agent stalled" <<<"$out"; then
    ok "$tag s30: the gaps between the shadow's steps do not count against the acting diagnose's ceiling"
  else
    fail "$tag s30: expected exit 0 with no stall, got rc=$rc: $(tail -3 <<<"$out")"
  fi
  mv "$work/diagnose.log.bak_sh" "$work/fixtures/diagnose.log"
  mv "$work/run.json.bak_sh" "$work/fixtures/run.json"
  mv "$work/jobs.json.bak_sh" "$work/fixtures/jobs.json"

  # s31 (#889): the history runs' times in the shape the REST docs show
  # (fractional seconds, a -07:00 offset). Bare fromdateiso8601 errors the
  # whole history program, so the duration band was silently skipped; read
  # through JQ_EPOCH, the band is computed and a 1-hour run breaches its
  # ceiling.
  cp "$work/fixtures/run.json" "$work/run.json.bak_ts2"
  cp "$work/fixtures/history.json" "$work/history.json.bak_ts2"
  cat > "$work/fixtures/run.json" <<'JSON'
{"id": 9001, "conclusion": "success", "workflow_id": 777,
 "run_started_at": "2026-08-25T01:00:00Z", "updated_at": "2026-08-25T02:00:00Z",
 "display_title": "inspect Wing Commander · 1 intake run 8999 (failure)",
 "html_url": "https://example.invalid/o/r/actions/runs/9001"}
JSON
  sed -i -E 's/"2026-08-(2[1-4])T01:([0-9]{2}):([0-9]{2})Z"/"2026-08-\1T03:\2:\3.250+02:00"/g' \
    "$work/fixtures/history.json"
  run_scenario "$script" '' false
  if [ "$rc" = "1" ] && grep -q "duration band from 4 runs: median=120s" <<<"$out" \
     && grep -qE "over the [0-9]+s ceiling" <<<"$out"; then
    ok "$tag s31: offset/fractional history times still yield the duration band"
  else
    fail "$tag s31: expected the band from 4 runs and a ceiling breach, got rc=$rc: $(tail -3 <<<"$out")"
  fi
  mv "$work/run.json.bak_ts2" "$work/fixtures/run.json"
  mv "$work/history.json.bak_ts2" "$work/fixtures/history.json"

  # s32 (#889): a 400s diagnose job with no shadow step whose own
  # started_at/completed_at carry fractional seconds and an offset is
  # still a stalled diagnose; bare fromdateiso8601 left d_secs empty and
  # the 300s ceiling silently unchecked.
  cp "$work/fixtures/jobs.json" "$work/jobs.json.bak_ts3"
  jq '.jobs |= map(if .name == "watchdog / diagnose"
        then .started_at = "2026-08-24T18:00:40.500-07:00"
           | .completed_at = "2026-08-24T18:07:20.900-07:00" else . end)' \
    "$work/jobs.json.bak_ts3" > "$work/fixtures/jobs.json"
  run_scenario "$script" '' false
  if [ "$rc" = "1" ] && grep -q "the diagnose job ran 400s" <<<"$out"; then
    ok "$tag s32: offset/fractional diagnose job times still meet the 300s ceiling"
  else
    fail "$tag s32: expected exit 1 naming the 400s stall, got rc=$rc: $(tail -3 <<<"$out")"
  fi
  mv "$work/jobs.json.bak_ts3" "$work/fixtures/jobs.json"

  # s33 (#1501): the first full jobs read comes back before GitHub has
  # settled the diagnose job's steps (status pending, conclusion null, as
  # the API serves them for a few seconds after the run ends); the next
  # read is the settled healthy shape. The verifier re-reads and passes --
  # never "read-back step conclusion is 'absent'".
  jq '.jobs |= map(if .name == "watchdog / diagnose"
        then .status = "completed"
           | .steps |= map(.status = "pending" | .conclusion = null) else . end)' \
    "$work/fixtures/jobs.json" > "$work/fixtures/jobs.first.json"
  run_scenario "$script" '' false
  if [ "$rc" = "0" ] && grep -q "unsettled step(s) of completed jobs" <<<"$out" \
     && ! grep -q "read-back step conclusion" <<<"$out"; then
    ok "$tag s33: steps the API has not yet settled are re-read, not read as an absent read-back"
  else
    fail "$tag s33: expected exit 0 after a re-read with no read-back reason, got rc=$rc: $(tail -3 <<<"$out")"
  fi

  # s34 (#1501): steps that never settle still fail check 4 (fail closed).
  cp "$work/fixtures/jobs.json" "$work/jobs.json.bak_settle"
  cp "$work/fixtures/jobs.first.json" "$work/fixtures/jobs.json"
  run_scenario "$script" '' false
  if [ "$rc" = "1" ] && grep -q "read-back step conclusion is 'absent'" <<<"$out"; then
    ok "$tag s34: steps that never settle still fail the read-back check"
  else
    fail "$tag s34: expected exit 1 naming the absent read-back, got rc=$rc: $(tail -3 <<<"$out")"
  fi
  mv "$work/jobs.json.bak_settle" "$work/fixtures/jobs.json"
  rm -f "$work/fixtures/jobs.first.json"
}

# ── The real script must pass every scenario ───────────────────────────────
scenarios "$SCRIPT" "real"

# ── Mutations: each fix must be load-bearing (constitution VIII) ───────────
# run_mutation <mutant-path> <tag> <covering-scenario> <description>
# A kill is strict: the mutant must still be VALID bash (an unparseable
# mutant fails every scenario for reasons that prove nothing - an
# independent review caught exactly that: a half-applied sed produced a
# syntax-error mutant whose crash was scored as a kill), and the covering
# scenario must be the ONLY one that goes red - a broader blast radius
# means the mutation, or the harness, is not testing what it claims.
run_mutation() {
  local mutant="$1" tag="$2" covering="$3" description="$4"
  if cmp -s "$SCRIPT" "$mutant"; then
    fail "$tag did not apply - the guard's shape changed; update this harness"
    return
  fi
  if ! bash -n "$mutant" 2>/dev/null; then
    fail "$tag produced an unparseable mutant - its sed no longer matches the script; update this harness"
    return
  fi
  local before=$bad
  scenarios "$mutant" "$tag" > "$work/$tag.log" 2>&1
  bad=$before
  local failed_scenarios
  failed_scenarios="$(grep -oE "\[FAIL\] $tag s[0-9]+" "$work/$tag.log" | grep -oE 's[0-9]+$' | sort -u | tr '\n' ' ')"
  if [ "$failed_scenarios" = "$covering " ]; then
    ok "$tag: $description - exactly $covering went red"
  else
    fail "$tag: expected exactly $covering to fail, got: '${failed_scenarios:-none}' - $(grep "\[FAIL\]" "$work/$tag.log" | head -2 | tr '\n' ' ')"
  fi
}

# The mutant sits beside copies of every module in .github/scripts, as the
# real script does there - never a hand-kept list of what board_eligibility
# imports today, which a new sibling import would turn into every dedup
# scenario failing for a reason no mutation names.
mkdir -p "$work/scripts"
cp .github/scripts/*.py "$work/scripts/"
mut="$work/scripts/mutated.sh"

# m1: the run-fetch guard degrades to a pass -> s1 must catch it.
sed 's/{ echo "::error::cannot fetch run $RUN_ID"; exit 2; }/{ echo "::error::cannot fetch run $RUN_ID"; exit 0; }/' \
  "$SCRIPT" > "$mut"
run_mutation "$mut" "m1" "s1" "degrading the run-fetch guard to exit 0 is caught"

# m2: the search-failure guard reverts to read-failure-as-empty (the #167
# shape) -> s5 must catch the duplicate filing.
sed 's/--json number,title,state,labels,body)"; then$/--json number,title,state,labels,body || echo "[]")"; then/' \
  "$SCRIPT" > "$mut"
run_mutation "$mut" "m2" "s5" "reverting the search-failure guard files a duplicate again"

# m3 retired (MF-01): it proved the absolute duration floor's 20s clamp
# still bit a fast CLEAN-PATH run (s12) once the median-scaled term alone
# would have let a 15s run pass. MF-01 scopes the whole floor arm --
# clamp included -- to runs where diagnose actually ran, so a clean-path
# run is no longer subject to it at any duration (s12, revised, now
# asserts exactly that); there is no longer a clean-path scenario for
# this specific mutation to be caught by. No replacement mutation: the
# floor arm itself (not just its clamp) is what m4 immediately below,
# and s14/s15 above, already hold load-bearing for the shapes that still
# apply it.

# m4 (spec 058): the skipped-diagnose branch stops requiring that one of
# collect's reporters actually ran, so a run that skipped the agent and said
# nothing at all reads as healthy. s13 must catch it.
sed 's/reason "diagnose was skipped but neither of collect'"'"'s reporters ran — the run decided something and recorded nothing"/note "diagnose was skipped and neither reporter ran"/' \
  "$SCRIPT" > "$mut"
run_mutation "$mut" "m4" "s13" "a skipped agent that recorded nothing must not read as healthy"

# m5: the dedup arm loses the board:stalled exception, so a repeat of a
# failure whose issue the board loop stalled files a new issue every time.
# s16 must catch it.
sed 's/       and not is_excluded(dict(issue, labels=kept, state="OPEN"))\[0\]:$/       and not is_excluded(dict(issue, state="OPEN"))[0]:/' \
  "$SCRIPT" > "$mut"
run_mutation "$mut" "m5" "s16" "filing anew beside a board:stalled issue is caught"

# m22 (#962): the dedup arm stops asking board_eligibility.is_excluded(),
# so a same-fingerprint issue the board excludes for another reason is
# appended to, where nothing reads it. s35 must catch it.
sed 's/       and not is_excluded(dict(issue, labels=kept, state="OPEN"))\[0\]:$/       and True:/' \
  "$SCRIPT" > "$mut"
run_mutation "$mut" "m22" "s35" "appending to an otherwise-excluded issue is caught"

# m23: the board:stalled exception is read off is_excluded()'s reason,
# which names board:stalled ahead of every other exclusion, so an issue
# that is stalled AND settled takes the comment. s35 must catch it.
sed 's/       and not is_excluded(dict(issue, labels=kept, state="OPEN"))\[0\]:$/       and is_excluded(dict(issue, state="OPEN"))[1] in (None, STALLED_LABEL):/' \
  "$SCRIPT" > "$mut"
run_mutation "$mut" "m23" "s35" "a stalled reason masking another exclusion is caught"

# m24: the dedup arm forgets a closed match, so a failure that comes back
# after its issue closed on recovery files a new issue. s36 must catch it.
sed 's/^        closed = issue\["number"\]$/        closed = None/' \
  "$SCRIPT" > "$mut"
run_mutation "$mut" "m24" "s36" "filing anew beside a closed same-fingerprint issue is caught"

# m25: a healthy run no longer closes the verifier's open issues, so they
# outlive the failure they report. s37 must catch it.
sed 's/^  \[ "\${CREATE_ISSUE:-false}" != "true" \] || close_recovered$/  :/' \
  "$SCRIPT" > "$mut"
run_mutation "$mut" "m25" "s37" "leaving recovered issues open is caught"

# m26: the ceiling guard is gone, so a search that may have missed an older
# same-fingerprint issue files a duplicate. s38 must catch it.
sed 's/|| echo 100)" -ge 100 \]; then$/|| echo 100)" -ge 999999999 ]; then/' \
  "$SCRIPT" > "$mut"
run_mutation "$mut" "m26" "s38" "filing at the search ceiling is caught"

# m28: the duplicate search is no longer narrowed to the fingerprint, so
# closed issues for other failures fill its window and, at the ceiling,
# block every new filing. s38 must catch it.
sed 's/ --search "\\"\$title_base\\" \$fingerprint in:title" / --search "\\"$title_base\\" in:title" /' \
  "$SCRIPT" > "$mut"
run_mutation "$mut" "m28" "s38" "an un-narrowed duplicate search is caught"

# m27: close_recovered reads a CRLF marker line as not its own, so a
# hand-edited issue is never closed on recovery. s37 must catch it.
sed 's/ | map(rtrimstr("\\r")) | any(test(/ | any(test(/' \
  "$SCRIPT" > "$mut"
run_mutation "$mut" "m27" "s37" "a CRLF marker line left open on recovery is caught"

# m6 (#962): the dedup arm stops requiring the fingerprint marker, so any
# open issue under the title base absorbs every later failure. s17 must
# catch it, and so must s22, whose candidate also lacks a marker line.
sed 's/^       and marker in (issue.get("body") or "").splitlines() \\$/       and True \\/' \
  "$SCRIPT" > "$mut"
run_mutation "$mut" "m6" "s17 s22" "deduping on title alone is caught"

# m7: the step-locating log fallback never finds the first ##[error] line.
# s18 and s23 must catch it.
sed 's/grep -a -m1 '"'"'##\\\[error\\\]'"'"'/grep -a -m1 '"'"'NO-SUCH-LINE'"'"'/' \
  "$SCRIPT" > "$mut"
run_mutation "$mut" "m7" "s18 s23" "losing the first-error pointer is caught"

# m8: the fingerprint hashes the duration-band reasons too, so whether a
# crash also beat that day's floor splits one defect into two issues. s19
# must catch it.
sed 's/    \[ "\$in_band" = "true" \] || fp_basis+=("\$r")$/    fp_basis+=("$r")/' \
  "$SCRIPT" > "$mut"
run_mutation "$mut" "m8" "s19" "a history-dependent band reason splitting the fingerprint is caught"

# m9: board_eligibility is imported from the caller's cwd again, so a run
# from anywhere but the repo root files nothing. s20 must catch it.
sed 's/^sys.path.insert(0, sys.argv\[3\])$/sys.path.insert(0, ".github\/scripts")/' \
  "$SCRIPT" > "$mut"
run_mutation "$mut" "m9" "s20" "a cwd-relative board_eligibility import is caught"

# m10: the inspected run id is the FIRST "run <digits>" in the title again.
# s21 must catch it.
sed "s/grep -oE 'run \[0-9\]+' | tail -1 |/grep -oE 'run [0-9]+' | head -1 |/" \
  "$SCRIPT" > "$mut"
run_mutation "$mut" "m10" "s21" "taking the first 'run <n>' of the title is caught"

# m11: the marker matches as a substring anywhere in the body again, so
# quoted log text can pass for it. s22 must catch it.
sed 's/ or "")\.splitlines() \\$/ or "") \\/' \
  "$SCRIPT" > "$mut"
run_mutation "$mut" "m11" "s22" "a marker matched inside quoted log text is caught"

# m12: the step times are read with bare fromdateiso8601 again, which
# rejects an offset, so the failed-step pointer silently vanishes, the
# diagnose shadow's step durations and log cut (spec 110) are lost, and the
# history band and the diagnose ceiling (#889) are skipped. s23, s24, s26,
# s31 and s32 must catch it.
sed 's/        | if test("\[+-\]\[0-9\]{2}:\[0-9\]{2}\$")$/        | if false/' \
  "$SCRIPT" > "$mut"
run_mutation "$mut" "m12" "s23 s24 s26 s31 s32" "an offset time losing the failed-step pointer, the shadow's duration or log cut, the history band or the diagnose ceiling is caught"

# m13 (spec 110): the diagnose duration ceiling counts the diagnose
# shadow's span again, so a slow shadow files a stalled-diagnose defect
# against an acting path it never touched. s24 and s30 must catch it.
sed 's/^    d_secs=\$(( d_secs - (shadow_to_epoch - shadow_from_epoch) ))$/    :/' \
  "$SCRIPT" > "$mut"
run_mutation "$mut" "m13" "s24 s30" "counting the diagnose shadow against the acting ceiling is caught"

# m14 (spec 110): the crash-signature check reads the diagnose shadow's
# part of the job log again, so a crashed shadow files a crashed-diagnose
# defect. s26 must catch it.
sed 's/    if \[ -n "\$shadow_span" \]; then$/    if false; then/' \
  "$SCRIPT" > "$mut"
run_mutation "$mut" "m14" "s26" "reading the shadow's crash as the diagnose's is caught"

# m15 (spec 110): the shadow cut drops everything after the shadow's first
# step again. s27 (and s29, its boundary second) must catch it.
sed 's/if (ts > from \&\& ts < to) next/if (ts >= from) next/' \
  "$SCRIPT" > "$mut"
run_mutation "$mut" "m15" "s27 s29" "cutting the log past the shadow's own span is caught"

# m16 (spec 110): skipped shadow steps cut the log again. s28 must catch it.
sed 's/       | select(.conclusion != "skipped")$/       | ./' \
  "$SCRIPT" > "$mut"
run_mutation "$mut" "m16" "s28" "a skipped shadow step cutting the log is caught"

# m17 (spec 110): the shadow span swallows its boundary seconds again.
# s29 must catch it.
sed 's/if (ts > from \&\& ts < to) next/if (ts >= from \&\& ts <= to) next/' \
  "$SCRIPT" > "$mut"
run_mutation "$mut" "m17" "s29" "dropping the shared boundary second is caught"

# m18 (spec 110, review gate round 9): the shadow's span starts at its
# last step, so the gaps between its steps (and every earlier shadow step)
# count against the acting diagnose -- the round 9 defect, where only the
# steps' own durations were subtracted, in the shape the shared span can
# take. s30 must catch it.
sed 's/    else \[(map(.\[0\]) | min), (map(.\[1\]) | max)\]$/    else [(map(.[0]) | max), (map(.[1]) | max)]/' \
  "$SCRIPT" > "$mut"
run_mutation "$mut" "m18" "s30" "a span that drops the gaps between the shadow's steps is caught"

# m19 (#889): the history durations are read with bare fromdateiso8601
# again, so offset or fractional run times skip the duration band. s31
# must catch it.
sed 's/       | ((.updated_at | epoch) - (.run_started_at | epoch))'"'"' \\$/       | ((.updated_at | fromdateiso8601) - (.run_started_at | fromdateiso8601))'"'"' \\/' \
  "$SCRIPT" > "$mut"
run_mutation "$mut" "m19" "s31" "a bare fromdateiso8601 skipping the history band is caught"

# m20 (#889): the diagnose job's duration is read with bare
# fromdateiso8601 again, so offset or fractional job times skip the 300s
# ceiling. s32 must catch it.
sed 's/    | ((.completed_at | epoch) - (.started_at | epoch))$/    | ((.completed_at | fromdateiso8601) - (.started_at | fromdateiso8601))/' \
  "$SCRIPT" > "$mut"
run_mutation "$mut" "m20" "s32" "a bare fromdateiso8601 skipping the diagnose ceiling is caught"

# m21 (#1501): the settle loop never re-reads, so a jobs read taken before
# GitHub settled the steps files a false absent read-back. s33 must catch it.
sed 's/^for (( t = 1; t <= settle_tries; t++ )); do$/for (( t = 1; t <= 0; t++ )); do/' \
  "$SCRIPT" > "$mut"
run_mutation "$mut" "m21" "s33" "reading unsettled steps as final is caught"

# Single home (#889): JQ_EPOCH is the only place the script may call
# fromdateiso8601; a new bare call reintroduces the silent skip above.
bare="$(grep -n 'fromdateiso8601' "$SCRIPT" | grep -v '^[0-9]*:#' \
  | grep -vE '^[0-9]+:( +then \.\[-6:\] as \$o \| \(\.\[:-6\] \+ "Z" \| fromdateiso8601\)| +else fromdateiso8601 end;'"'"')$')"
if [ -z "$bare" ]; then
  ok "single home: fromdateiso8601 appears only inside JQ_EPOCH"
else
  fail "single home: bare fromdateiso8601 outside JQ_EPOCH; use epoch: $bare"
fi

echo "Gate 36: 38 scenario(s) x 28 runs + 27 mutation(s) + 1 single-home check; $bad failure(s)."
exit $([ "$bad" -eq 0 ] && echo 0 || echo 1)

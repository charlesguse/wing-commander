#!/usr/bin/env bash
# Scenarios 2, 3, 4, 11 (+ the awaiting-decision hold from 12, and the #889
# failed-candidate hold, 17): settle's state machine, executed for real against
# the gh stub.
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

seed() { # seed <json-for-issues>
  new_step_env
  printf '%s' "$1" > "$GH_STATE"
}

run_settle() { # run_settle <latest> <release-type> <stabilization-checks>
  GHA_SUBST=()
  export GH_TOKEN=stub LATEST="$1" RELEASE_TYPE="$2" STABILIZATION_CHECKS="$3"
  export LATEST_URL="https://github.com/github/spec-kit/releases/tag/v$1"
  export TRACKING_LABEL="auto-update:tracking" MIGRATION_SCAN_LIMIT="${WC_SCAN_LIMIT:-200}"
  run_step 'auto-update-spec-kit__settle__*state-machine*.sh' >"$WORK/settle.log" 2>&1
  S_SETTLED="$(out settled)"; S_ISSUE="$(out issue-number)"; S_SUMMARY="$(summary)"
  S_LOG="$(cat "$WORK/settle.log")"
}

# Re-run settle against the SAME $GH_STATE (that is the point — it models the
# next day's cron seeing yesterday's issue), but with the per-step files the
# runner would freshly provide: a stale $GITHUB_OUTPUT would let an old
# `settled=` line be read back, and a stale $GH_CALLS would double-count.
rerun_settle() { # rerun_settle <latest> <release-type> <stabilization-checks>
  : > "$GITHUB_OUTPUT"; : > "$GITHUB_STEP_SUMMARY"; : > "$GH_CALLS"
  run_settle "$@"
}

labels_of() { "$PY" -c "import json,sys;print(','.join(json.load(open(sys.argv[1]))['issues'][sys.argv[2]]['labels']))" "$GH_STATE" "$1"; }

issue_body()  { "$PY" -c "import json,sys;print(json.load(open(sys.argv[1]))['issues'][sys.argv[2]]['body'])" "$GH_STATE" "$1"; }
issue_count() { "$PY" -c "import json,sys;print(len(json.load(open(sys.argv[1]))['issues']))" "$GH_STATE"; }
comments()    { "$PY" -c "import json,sys;print('\n'.join(c['body'] for c in json.load(open(sys.argv[1]))['issues'][sys.argv[2]].get('comments',[])))" "$GH_STATE" "$1"; }

MARKER='<!-- wing-commander-auto-update-spec-kit: candidate=%s observed=%s%s -->'
mk_issue() { # mk_issue <num> <candidate> <observed> <extra-marker> <state>
  printf '{"issues":{"%s":{"number":%s,"state":"%s","title":"Auto-update Spec Kit","body":"Spec Kit v%s detected upstream.\\n\\n%s","labels":[],"comments":[]}},"next_issue":300}' \
    "$1" "$1" "${5:-open}" "$2" "$(printf "$MARKER" "$2" "$3" "$4")"
}

echo "--- Scenario 2: first detection -> opens a watching issue, observed=1, no PR ---"
seed '{"issues":{},"next_issue":42}'
run_settle "0.15.1" "minor" "1"
check "S2 settled (does NOT adopt same day)" "$S_SETTLED" "false"
check "S2 one issue now exists" "$(issue_count)" "1"
B="$(issue_body 42)"
check_contains "S2 marker candidate" "$B" "candidate=0.15.1"
check_contains "S2 marker observed=1" "$B" "observed=1"
check_contains "S2 says waiting to settle" "$B" "aiting for the patch stream to settle"
check_contains "S2 records release URL" "$B" "releases/tag/v0.15.1"
check_contains "S2 summary" "$S_SUMMARY" "opened #42 watching v0.15.1"

echo "--- Scenario 3: second unchanged check reaches threshold -> proceeds ---"
seed "$(mk_issue 42 0.15.1 1 '')"
run_settle "0.15.1" "minor" "1"
check "S3 settled=true at observed(1) >= threshold(1)" "$S_SETTLED" "true"
check "S3 hands the issue number forward" "$S_ISSUE" "42"
check_contains "S3 summary names evaluate-path" "$S_SUMMARY" "proceeding to evaluate-path"

echo "--- Scenario 3b: threshold=3, observed=1 -> increments, does not proceed ---"
seed "$(mk_issue 42 0.15.1 1 '')"
run_settle "0.15.1" "minor" "3"
check "S3b not settled yet" "$S_SETTLED" "false"
check_contains "S3b marker incremented to observed=2" "$(issue_body 42)" "observed=2"
check_contains "S3b summary shows progress" "$S_SUMMARY" "(2/3)"

echo "--- Scenario 3c: threshold=3, observed=3 -> settles ---"
seed "$(mk_issue 42 0.15.1 3 '')"
run_settle "0.15.1" "minor" "3"
check "S3c settled" "$S_SETTLED" "true"

echo "--- Scenario 4: superseded candidate resets the settle counter ---"
seed "$(mk_issue 42 0.15.0 2 '')"
run_settle "0.15.1" "patch" "3"
check "S4 not settled (no adoption this cycle)" "$S_SETTLED" "false"
B="$(issue_body 42)"
check_contains "S4 marker now tracks the new candidate" "$B" "candidate=0.15.1"
check_contains "S4 observed reset to 1" "$B" "observed=1"
check_not_contains "S4 old candidate gone from marker" "$B" "candidate=0.15.0"
check_contains "S4 supersession explained in a comment" "$(comments 42)" "superseded the previously-watched v0.15.0"
check_contains "S4 summary" "$S_SUMMARY" "settle count reset to 1"

echo "--- Scenario 11: duplicate-attempt guard -> reuses, never creates a second issue ---"
seed "$(mk_issue 42 0.15.1 1 '')"
run_settle "0.15.1" "minor" "5"
check "S11 still exactly one issue" "$(issue_count)" "1"
check "S11 no gh issue create call" "$(grep -c 'issue create' "$GH_CALLS")" "0"

echo "--- Scenario 11b: closed prior issue does not block a new cycle ---"
seed "$(mk_issue 42 0.14.0 1 '' closed)"
run_settle "0.15.1" "minor" "1"
check "S11b opens a fresh issue (closed one ignored)" "$(issue_count)" "2"
check "S11b not settled on first sighting" "$S_SETTLED" "false"

echo "--- Scenario 11c: >1 open marked issue -> data-integrity hold, no writes ---"
seed '{"issues":{
 "42":{"number":42,"state":"open","body":"x <!-- wing-commander-auto-update-spec-kit: candidate=0.15.1 observed=1 -->","labels":[],"comments":[]},
 "43":{"number":43,"state":"open","body":"y <!-- wing-commander-auto-update-spec-kit: candidate=0.15.1 observed=1 -->","labels":[],"comments":[]}},"next_issue":300}'
run_settle "0.15.1" "minor" "1"
check "S11c not settled" "$S_SETTLED" "false"
check "S11c no new issue" "$(issue_count)" "2"
check "S11c no edit/comment writes" "$(grep -cE 'issue (edit|comment|create)' "$GH_CALLS")" "0"
check_contains "S11c left for a human" "$S_SUMMARY" "data-integrity condition"

echo "--- Scenario 12 hold: awaiting-decision=true issue is left untouched ---"
seed "$(mk_issue 42 0.15.1 1 ' awaiting-decision=true')"
run_settle "0.15.1" "minor" "1"
check "S12 not settled while a question is open" "$S_SETTLED" "false"
# Counts BODY rewrites specifically. `gh issue edit --add-label` is also an
# `issue edit`, and the tracking-label self-heal legitimately makes one; what
# FR-015 forbids is rewriting the marker out from under a pending decision.
check "S12 issue body untouched" "$(grep -c 'issue edit.*--body' "$GH_CALLS")" "0"
check_contains "S12 summary" "$S_SUMMARY" "awaiting a maintainer decision"

echo "--- Scenario 12b: newer candidate while awaiting a decision -> notes it, still holds ---"
seed "$(mk_issue 42 0.15.1 1 ' awaiting-decision=true')"
run_settle "0.16.0" "minor" "1"
check "S12b still not settled" "$S_SETTLED" "false"
check_contains "S12b comment explains the hold" "$(comments 42)" "still awaiting a maintainer decision"
check "S12b marker not rewritten" "$(grep -c 'issue edit.*--body' "$GH_CALLS")" "0"

echo "--- Scenario 13: the #167 regression — a BROKEN lookup must never open an issue ---"
# 2026-08-03: the lookup returned empty because it failed, not because the
# repo was empty, and the empty-means-none branch opened #167 on top of #162.
# The invariant is: an unusable lookup produces NO writes at all.
seed "$(mk_issue 162 0.15.1 1 '')"
# Set/unset explicitly: `VAR=x some_function` leaks VAR into the rest of the
# shell in bash, which would silently break every scenario after this one.
export GH_STUB_FAIL="issue list"
run_settle "0.15.1" "minor" "1"
unset GH_STUB_FAIL
check "S13 still exactly one issue (no duplicate filed)" "$(issue_count)" "1"
check "S13 no gh issue create call" "$(grep -c 'issue create' "$GH_CALLS")" "0"
check "S13 no writes of any kind" "$(grep -cE 'issue (edit|comment|create)' "$GH_CALLS")" "0"
check "S13 not settled" "$S_SETTLED" "false"
check "S13 hands no issue number forward" "$S_ISSUE" ""
check_contains "S13 failure is annotated, not swallowed" "$S_LOG" "::warning::"
check_contains "S13 warning says the state is UNKNOWN" "$S_LOG" "UNKNOWN"
check_contains "S13 summary records the skipped cycle" "$S_SUMMARY" "lookup failed"

echo "--- Scenario 13b: only the migration scan breaks -> still no duplicate ---"
seed "$(mk_issue 162 0.15.1 1 '')"
export GH_STUB_FAIL="issue list 200"
run_settle "0.15.1" "minor" "1"
unset GH_STUB_FAIL
check "S13b no duplicate" "$(issue_count)" "1"
check "S13b not settled" "$S_SETTLED" "false"
check_contains "S13b annotated" "$S_LOG" "::warning::"

echo "--- Scenario 13d: tier-1 label lookup alone breaks -> degrades, but LOUDLY ---"
# The migration scan is a superset of the label lookup, so a broken tier 1 is
# survivable — which is exactly why it must still be annotated. Silent
# degradation means every run quietly does the wide scan and nobody knows the
# cheap path is dead. (Mutation-checked: restoring `2>/dev/null || echo '[]'`
# on the label lookup is invisible to every other assertion in this file.)
seed "$(mk_issue 162 0.15.1 1 '')"
export GH_STUB_FAIL="issue list --label"
run_settle "0.15.1" "minor" "1"
unset GH_STUB_FAIL
check "S13d degrades to the scan and still settles" "$S_SETTLED" "true"
check "S13d found the right issue" "$S_ISSUE" "162"
check "S13d no duplicate" "$(issue_count)" "1"
check_contains "S13d the dead cheap path is annotated" "$S_LOG" "could not list issues labelled"

echo "--- Scenario 13c: recovery — the very next run with a working lookup proceeds ---"
seed "$(mk_issue 162 0.15.1 1 '')"
export GH_STUB_FAIL="issue list"
run_settle "0.15.1" "minor" "1"
unset GH_STUB_FAIL
rerun_settle "0.15.1" "minor" "1"
check "S13c settles on the pre-existing issue" "$S_SETTLED" "true"
check "S13c on the ORIGINAL issue, not a new one" "$S_ISSUE" "162"
check "S13c still exactly one issue" "$(issue_count)" "1"

echo "--- Scenario 14: adoption — an unlabelled tracking issue is found and stamped ---"
seed "$(mk_issue 162 0.15.1 1 '')"
run_settle "0.15.1" "minor" "3"
check "S14 adopted the existing issue" "$(issue_count)" "1"
check_contains "S14 issue now carries the tracking label" "$(labels_of 162)" "auto-update:tracking"
check_contains "S14 adoption is stated in the summary" "$S_SUMMARY" "adopted pre-existing tracking issue #162"
check_contains "S14 state still advanced" "$(issue_body 162)" "observed=2"

echo "--- Scenario 14b: once labelled, the lookup is a single direct read ---"
rerun_settle "0.15.1" "minor" "3"
check "S14b one issue list call, not two (no migration scan)" "$(grep -c 'issue list' "$GH_CALLS")" "1"
check_contains "S14b no second adoption" "$S_SUMMARY" "observed again"
check_not_contains "S14b does not re-adopt" "$S_SUMMARY" "adopted pre-existing"

echo "--- Scenario 15: a newly opened tracking issue is labelled at birth ---"
seed '{"issues":{},"next_issue":42}'
run_settle "0.15.1" "minor" "1"
check_contains "S15 created issue carries the tracking label" "$(labels_of 42)" "auto-update:tracking"
check "S15 label was created first (--force, idempotent)" "$(grep -c 'label create auto-update:tracking' "$GH_CALLS")" "1"

echo "--- Scenario 15b: #162 + #167 as they actually stand -> data-integrity hold ---"
seed '{"issues":{
 "162":{"number":162,"state":"open","body":"x <!-- wing-commander-auto-update-spec-kit: candidate=0.15.1 observed=1 -->","labels":[],"comments":[]},
 "167":{"number":167,"state":"open","body":"y <!-- wing-commander-auto-update-spec-kit: candidate=0.15.1 observed=1 -->","labels":[],"comments":[]}},"next_issue":300}'
run_settle "0.15.1" "minor" "1"
check "S15b not settled" "$S_SETTLED" "false"
check "S15b no third issue" "$(issue_count)" "2"
check "S15b no writes" "$(grep -cE 'issue (edit|comment|create)' "$GH_CALLS")" "0"
check_contains "S15b names #162" "$S_SUMMARY" "162"
check_contains "S15b names #167" "$S_SUMMARY" "167"
check_contains "S15b tells the human what to do" "$S_SUMMARY" "Close all but one"

echo "--- Scenario 16: the migration scan window is real, and truncation is announced ---"
# The scan reads newest-first, so an old unlabelled tracking issue can fall
# outside the window on a busy repo. That is a WARN-and-proceed, not a block:
# blocking would wedge first-sighting forever on any repo with more open
# issues than the window. The one thing it must never be is silent.
# WC_SCAN_LIMIT shrinks the window instead of seeding 200 fixtures.
seed '{"issues":{
 "162":{"number":162,"state":"open","body":"old tracker <!-- wing-commander-auto-update-spec-kit: candidate=0.15.1 observed=1 -->","labels":[],"comments":[]},
 "900":{"number":900,"state":"open","body":"unrelated newer issue","labels":[],"comments":[]}},"next_issue":901}'
export WC_SCAN_LIMIT=1
run_settle "0.15.1" "minor" "1"
unset WC_SCAN_LIMIT
check_contains "S16 truncation is announced" "$S_LOG" "migration scan hit its 1-issue window"
check_contains "S16 warning, not a silent miss" "$S_LOG" "::warning::"
check "S16 the window was actually honoured (marker issue not seen)" "$(issue_count)" "3"

echo "--- Scenario 16b: same fixture, adequate window -> finds it, no duplicate ---"
seed '{"issues":{
 "162":{"number":162,"state":"open","body":"old tracker <!-- wing-commander-auto-update-spec-kit: candidate=0.15.1 observed=1 -->","labels":[],"comments":[]},
 "900":{"number":900,"state":"open","body":"unrelated newer issue","labels":[],"comments":[]}},"next_issue":901}'
run_settle "0.15.1" "minor" "1"
check "S16b no duplicate" "$(issue_count)" "2"
check "S16b settled on the old tracker" "$S_ISSUE" "162"
check_not_contains "S16b no truncation warning" "$S_LOG" "window"


echo "--- Scenario 17: the failed-version hold (#889, option A) ---"
# act labels the tracking issue auto-update:failed when prepare or verify
# fails, and records the version that failed in the marker as `failed=<v>`
# ("Record the failed version in the tracking marker"). settle holds only
# when the label is on AND `failed=` names the latest release. It never
# removes the label and never clears `failed=`. Each case below is tagged
# with the rule it pins (R1-R8, as in the contract), and each rule has one
# in-suite mutation further down.
mk_held() { # mk_held <num> <candidate> <observed> <failed-version|""> <labelled: yes|no>
  local extra="" labels='["auto-update:tracking"]'
  [ -n "$4" ] && extra=" failed=$4"
  [ "$5" = "yes" ] && labels='["auto-update:tracking","auto-update:failed"]'
  mk_issue "$1" "$2" "$3" "$extra" | "$PY" -c 'import json,sys;d=json.load(sys.stdin);d["issues"][sys.argv[1]]["labels"]=json.loads(sys.argv[2]);print(json.dumps(d))' "$1" "$labels"
}
unlabel() { "$PY" -c 'import json,sys;p=sys.argv[1];d=json.load(open(p));d["issues"][sys.argv[2]]["labels"].remove("auto-update:failed");json.dump(d,open(p,"w"))' "$GH_STATE" "$1"; }
writes() { grep -cE 'issue (edit|comment|create)' "$GH_CALLS"; }
removals() { grep -c -- '--remove-label' "$GH_CALLS"; }

RECORD_STEP='auto-update-spec-kit__act__*record-the-failed-version*.sh'
run_record() { # run_record <issue> <candidate> [<label-failed>]  (act's failed= write site)
  GHA_SUBST=()
  export GH_TOKEN=stub ISSUE="$1" CANDIDATE="$2" LABEL_FAILED="${3:-false}"
  run_step "$RECORD_STEP" >"$WORK/record.log" 2>&1
  R_RC=$?
}

echo "--- 17 R1: act records the failed version; the next settle holds it ---"
# An attempt on 0.15.1 failed: act's label step has run (label on, no
# failed= yet), then its record step.
seed "$(mk_held 42 0.15.1 1 '' yes)"
run_record 42 0.15.1
check "17-R1 record step exits 0" "$R_RC" "0"
check_contains "17-R1 marker records failed=0.15.1" "$(issue_body 42)" "candidate=0.15.1 observed=1 failed=0.15.1 -->"
check_not_contains "17-R1 a recorded version posts no not-recorded correction" "$(comments 42)" "could not be recorded"
rerun_settle "0.15.1" "minor" "1"
check "17-R1 settle then holds it" "$S_SETTLED" "false"
check_contains "17-R1 summary says HELD" "$S_SUMMARY" "settle: HELD"
# A later failure overwrites the field rather than adding a second one,
# and keeps every other marker field.
seed "$(mk_held 42 0.16.0 1 0.15.1 yes | sed 's/failed=0.15.1 -->/failed=0.15.1 guard-pr=7 guard-checked=2026-11-30T07:13Z -->/')"
run_record 42 0.16.0
check_contains "17-R1 a later failure overwrites failed=" "$(issue_body 42)" "failed=0.16.0"
check_not_contains "17-R1 ... leaving no stale failed=" "$(issue_body 42)" "failed=0.15.1"
check_contains "17-R1 ... and keeps the other marker fields" "$(issue_body 42)" "guard-pr=7 guard-checked=2026-11-30T07:13Z"
seed "$(mk_held 42 0.15.1 1 '' yes | sed 's/<!-- wing-commander-auto-update-spec-kit:[^>]*-->//')"
run_record 42 0.15.1
check_ne "17-R1 no marker: the record step fails loudly" "$R_RC" "0"
check_contains "17-R1 ... with an error annotation" "$(cat "$WORK/record.log")" "::error::"
seed "$(mk_held 42 0.15.1 1 '' yes)"
run_record 42 '0.15.1|x'
check_ne "17-R1 a non-version candidate is refused" "$R_RC" "0"
check_not_contains "17-R1 ... and nothing is written" "$(issue_body 42)" "failed="
# Every not-recorded path comes after the failure comment said "held":
# the issue itself is corrected (034 FR-010), and the step still fails.
check_contains "17-R1 ... and the issue is told the hold is not in place" "$(comments 42)" "the hold described above is not in place: the next run retries this candidate"
seed "$(mk_held 42 0.15.1 1 '' yes | sed 's/<!-- wing-commander-auto-update-spec-kit:[^>]*-->//')"
run_record 42 0.15.1
check_contains "17-R1 no marker: the issue is told the hold is not in place" "$(comments 42)" "no settle-tracking marker), so the hold described above is not in place"
seed "$(mk_held 42 0.15.1 1 '' yes)"
export GH_STUB_FAIL="issue edit"
run_record 42 0.15.1
unset GH_STUB_FAIL
check_ne "17-R1 marker write fails: the step fails loudly" "$R_RC" "0"
check_contains "17-R1 ... with an error annotation" "$(cat "$WORK/record.log")" "::error::act: the marker write to #42 failed"
check_contains "17-R1 ... and the issue is told the hold is not in place" "$(comments 42)" "marker failed), so the hold described above is not in place"
seed "$(mk_held 42 0.15.1 1 '' yes)"
export GH_STUB_FAIL="issue view"
run_record 42 0.15.1
unset GH_STUB_FAIL
check_ne "17-R1 body read fails: the step fails loudly" "$R_RC" "0"
# The run cannot see whether an earlier failure of this version already
# recorded it, so the issue is told it cannot tell, not "not in place".
check_contains "17-R1 ... and the issue is told this run cannot tell" "$(comments 42)" "could not be read), so this run cannot tell whether the hold described above is in place"
check_not_contains "17-R1 ... never that the hold is not in place" "$(comments 42)" "could not be read), so the hold described above is not in place"
# The correction is itself an API call: when it fails too, the step still
# fails and the log says the issue was not corrected.
seed "$(mk_held 42 0.15.1 1 '' yes)"
export GH_STUB_FAIL="issue view,issue comment"
run_record 42 0.15.1
unset GH_STUB_FAIL
check_ne "17-R1 body read and correction both fail: the step still fails" "$R_RC" "0"
check_contains "17-R1 ... and the log says the correction was not posted" "$(cat "$WORK/record.log")" "::warning::act: could not post the not-recorded correction on #42 either."
# R6's retry failed again: the marker already records this version (the
# maintainer removed the label, settle kept failed=). The hold is back in
# place with the label, so nothing is rewritten, and a write that would
# have failed cannot tell the issue the hold is not in place.
seed "$(mk_held 42 0.15.1 3 0.15.1 yes)"
export GH_STUB_FAIL="issue edit"
run_record 42 0.15.1
unset GH_STUB_FAIL
check "17-R1 already recorded: the step succeeds without a write" "$R_RC" "0"
check_contains "17-R1 ... the marker still records it" "$(issue_body 42)" "failed=0.15.1 -->"
check_not_contains "17-R1 ... and no not-recorded correction is posted" "$(comments 42)" "could not be recorded"

# The label step failed after the failure comment said "held": no label,
# so no hold whatever the marker says. The issue is corrected, nothing is
# written, and the step fails.
seed "$(mk_held 42 0.15.1 1 '' no)"
run_record 42 0.15.1 true
check_ne "17-R1 label step failed: the record step fails loudly" "$R_RC" "0"
check_contains "17-R1 ... and the issue is told the hold is not in place" "$(comments 42)" "the auto-update:failed label could not be applied), so the hold described above is not in place"
check_not_contains "17-R1 ... and nothing is written" "$(issue_body 42)" "failed="
# Even when the marker already records this version: without the label
# settle holds nothing, so "already recorded" must not answer first.
seed "$(mk_held 42 0.15.1 3 0.15.1 no)"
run_record 42 0.15.1 true
check_ne "17-R1 label step failed, version already recorded: still fails" "$R_RC" "0"
check_contains "17-R1 ... and the issue is still told the hold is not in place" "$(comments 42)" "label could not be applied), so the hold described above is not in place"

echo "--- 17 R2: held only when label on AND failed= names the latest release ---"
seed "$(mk_held 42 0.15.1 1 0.15.1 yes)"
run_settle "0.15.1" "minor" "1"
check "17-R2 held: not settled, so evaluate-path (the agent) never runs" "$S_SETTLED" "false"
check "17-R2 held: no issue number handed forward" "$S_ISSUE" ""
check "17-R2 held: no write or comment of any kind" "$(writes)" "0"
check_contains "17-R2 HELD line names the recorded failed version and the issue" "$S_SUMMARY" "v0.15.1 failed its last attempt on #42 (marker failed=0.15.1"
check_contains "17-R2 HELD line says how to release it" "$S_SUMMARY" "remove the label to retry"
rerun_settle "0.15.1" "minor" "1"
check "17-R2 the next day: still held" "$S_SETTLED" "false"
check "17-R2 the next day: still no writes" "$(writes)" "0"
# The failed version is the latest again after a newer candidate was
# tracked (and withdrawn): the comparison is with the latest release, not
# with the marker's candidate.
seed "$(mk_held 42 0.16.0 1 0.15.1 yes)"
run_settle "0.15.1" "minor" "1"
check "17-R2 failed version back as latest: held" "$S_SETTLED" "false"
check_contains "17-R2 ... HELD" "$S_SUMMARY" "settle: HELD — v0.15.1"
check "17-R2 ... no writes" "$(writes)" "0"

echo "--- 17 R3: settle never removes the label and never clears failed= ---"
# Released by a maintainer, but not yet settled (threshold 2): settle's own
# observed-count rewrite carries failed= forward.
seed "$(mk_held 42 0.15.1 1 0.15.1 no)"
run_settle "0.15.1" "minor" "2"
check "17-R3 released, counting" "$S_SETTLED" "false"
check_contains "17-R3 count advanced and failed= carried" "$(issue_body 42)" "candidate=0.15.1 observed=2 failed=0.15.1 -->"
check "17-R3 no label removal call" "$(removals)" "0"

echo "--- 17 R4: a newer release is not held; label and failed= stay ---"
seed "$(mk_held 42 0.15.1 1 0.15.1 yes)"
run_settle "0.16.0" "minor" "1"
check "17-R4 not settled on first sighting" "$S_SETTLED" "false"
check_not_contains "17-R4 not reported as held" "$S_SUMMARY" "HELD"
check_contains "17-R4 marker tracks the newer candidate, failed= kept" "$(issue_body 42)" "candidate=0.16.0 observed=1 failed=0.15.1 -->"
check_contains "17-R4 the failed label stays" "$(labels_of 42)" "auto-update:failed"
check "17-R4 no label removal call" "$(removals)" "0"
check_contains "17-R4 the comment says it is not held" "$(comments 42)" "is not the version that failed (v0.15.1), so it is not held"
check_contains "17-R4 the comment says the label stays" "$(comments 42)" "label stays on this issue until a maintainer removes it"
rerun_settle "0.16.0" "minor" "1"
check "17-R4 the newer release then settles and goes ahead" "$S_SETTLED" "true"
check "17-R4 on the same issue" "$S_ISSUE" "42"
check_contains "17-R4 label still on after it goes ahead" "$(labels_of 42)" "auto-update:failed"
check_contains "17-R4 failed= still as written" "$(issue_body 42)" "failed=0.15.1"

echo "--- 17 R5: a label with no failed= (failed before this shipped) holds nothing ---"
seed "$(mk_held 42 0.15.1 1 '' yes)"
run_settle "0.15.1" "minor" "1"
check "17-R5 attempted normally" "$S_SETTLED" "true"
check "17-R5 on the issue" "$S_ISSUE" "42"
check_not_contains "17-R5 not reported as held" "$S_SUMMARY" "HELD"
check_contains "17-R5 label left on" "$(labels_of 42)" "auto-update:failed"

echo "--- 17 R6: removing the label releases the hold though failed= still names it ---"
seed "$(mk_held 42 0.15.1 1 0.15.1 yes)"
run_settle "0.15.1" "minor" "1"
check "17-R6 held while labelled" "$S_SETTLED" "false"
unlabel 42
rerun_settle "0.15.1" "minor" "1"
check "17-R6 released on the next run" "$S_SETTLED" "true"
check "17-R6 on the same issue" "$S_ISSUE" "42"
check_not_contains "17-R6 no HELD line" "$S_SUMMARY" "HELD"
check_contains "17-R6 failed= still names the version" "$(issue_body 42)" "failed=0.15.1"

echo "--- 17 R7: latest goes backwards (the failed release withdrawn) -> not held ---"
seed "$(mk_held 42 0.16.0 1 0.16.0 yes)"
run_settle "0.15.1" "minor" "1"
check "17-R7 older release not held" "$S_SETTLED" "false"
check_not_contains "17-R7 not reported as held" "$S_SUMMARY" "HELD"
check_contains "17-R7 tracked as a different candidate, failed= kept" "$(issue_body 42)" "candidate=0.15.1 observed=1 failed=0.16.0 -->"
check_not_contains "17-R7 the comment does not call the older release newer" "$(comments 42)" "A newer candidate (v0.15.1)"
check_contains "17-R7 the comment names the latest release" "$(comments 42)" "v0.15.1 is now the latest release, replacing the previously-watched v0.16.0"
rerun_settle "0.15.1" "minor" "1"
check "17-R7 the older release then goes ahead" "$S_SETTLED" "true"
rerun_settle "0.16.0" "minor" "1"
check "17-R7 the failed release back as latest is held again" "$S_SETTLED" "false"
check_contains "17-R7 ... HELD" "$S_SUMMARY" "settle: HELD — v0.16.0"

echo "--- 17 R8: a rollback report on a held issue keeps its flag through a newer release ---"
# The rollback reporter (durable-failure-issue, report) finds its issue by
# auto-update:failed alone, so a held tracking issue receives it. Settle
# never removes the label, so the next regression lands there too, and
# pr-merged's revert summary still finds a flagged issue.
FAILURE_ISSUE_STEP='actions__wing-commander-durable-failure-issue__*'
report_rollback() { # in a subshell: the composite's MARKER would clobber this suite's
  printf 'v0.13.0 is regressing\n' > "$WORK/rollback-body.md"
  ( export GH_TOKEN=stub OPERATION=report LABEL=auto-update:failed LABEL_COLOR=E99695 \
      LABEL_DESCRIPTION="Spec Kit upgrade blocked or rolled back; needs maintainer attention" \
      TITLE="Spec Kit auto-update: v0.13.0 regression" BODY_FILE="$WORK/rollback-body.md" \
      COMMENT_BODY_FILE="" MARKER="" STATE_SCOPE=open
    GHA_SUBST=()
    run_step "$FAILURE_ISSUE_STEP" >"$WORK/rollback.log" 2>&1 )
}
r8_flow() { # the rollback, then a newer release goes ahead, then a second rollback
  seed "$(mk_held 42 0.15.1 1 0.15.1 yes | "$PY" -c 'import json,sys;d=json.load(sys.stdin);d.update(prs={},labels=[]);print(json.dumps(d))')"
  report_rollback
  "$@" 0.16.0; "$@" 0.16.0
  R8_SETTLED="$S_SETTLED"
  report_rollback
}
plain_settle() { rerun_settle "$1" minor 1; }
r8_flow plain_settle
check "17-R8 the first rollback report landed on the held issue" "$(issue_count)" "1"
check "17-R8 the newer release went ahead" "$R8_SETTLED" "true"
check_contains "17-R8 the label survived it" "$(labels_of 42)" "auto-update:failed"
check "17-R8 the second rollback report found the same flagged issue" "$(issue_count)" "1"
check "17-R8 both rollback reports are on #42" "$(comments 42 | grep -c 'is regressing')" "2"

echo "--- 17 boundaries: lookups, awaiting-decision, a closed issue ---"
# The label read rides the same lookup; tier-1 broken -> the migration
# scan's labels still hold it, with no third read.
seed "$(mk_held 42 0.15.1 1 0.15.1 yes)"
export GH_STUB_FAIL="issue list --label"
run_settle "0.15.1" "minor" "1"
unset GH_STUB_FAIL
check "17 tier-1 broken: held via the migration scan's labels" "$S_SETTLED" "false"
check_contains "17 tier-1 broken: summary says HELD" "$S_SUMMARY" "settle: HELD"
check "17 tier-1 broken: exactly the two lookups" "$(grep -c 'issue list' "$GH_CALLS")" "2"
# Whole lookup broken -> no agent, no writes.
seed "$(mk_held 42 0.15.1 1 0.15.1 yes)"
export GH_STUB_FAIL="issue list"
run_settle "0.15.1" "minor" "1"
unset GH_STUB_FAIL
check "17 lookup broken: not settled" "$S_SETTLED" "false"
check "17 lookup broken: no writes" "$(writes)" "0"
# awaiting-decision still outranks the hold.
seed "$(mk_held 42 0.15.1 1 0.15.1 yes | sed 's/failed=0.15.1 -->/failed=0.15.1 awaiting-decision=true -->/')"
run_settle "0.15.1" "minor" "1"
check "17 awaiting: not settled" "$S_SETTLED" "false"
check_contains "17 awaiting: that branch taken" "$S_SUMMARY" "awaiting a maintainer decision"
# A closed labelled issue holds nothing: a fresh tracking issue is opened.
seed "$(mk_held 42 0.15.1 1 0.15.1 yes | sed 's/"state": *"open"/"state": "closed"/')"
run_settle "0.15.1" "minor" "1"
check "17 closed: opens a fresh issue" "$(issue_count)" "2"
check_not_contains "17 closed: not reported as held" "$S_SUMMARY" "HELD"
check_not_contains "17 closed: the new issue carries no failed label" "$(labels_of 300)" "auto-update:failed"

echo "--- Scenario 17 MUTATIONS: each rule, broken, lets its case through ---"
MUT_OLD="$WORK/mut-old.txt"; MUT_NEW="$WORK/mut-new.txt"
mutated() { # mutated <step-glob> <old> <new> <log>  (env already exported)
  printf '%s' "$2" > "$MUT_OLD"; printf '%s' "$3" > "$MUT_NEW"
  : > "$GITHUB_OUTPUT"; : > "$GITHUB_STEP_SUMMARY"; : > "$GH_CALLS"
  GHA_SUBST=()
  run_step_mutated "$1" "$MUT_OLD" "$MUT_NEW" >"$WORK/$4.log" 2>&1
  M_RC=$?
}
settle_mutated() { # settle_mutated <old> <new> <latest> [stabilization]  (state already seeded)
  export GH_TOKEN=stub LATEST="$3" RELEASE_TYPE=minor STABILIZATION_CHECKS="${4:-1}"
  export LATEST_URL="https://github.com/github/spec-kit/releases/tag/v$3"
  export TRACKING_LABEL="auto-update:tracking" MIGRATION_SCAN_LIMIT=200
  mutated 'auto-update-spec-kit__settle__*state-machine*.sh' "$1" "$2" settle-mut
  S_SETTLED="$(out settled)"; S_SUMMARY="$(summary)"
}
HOLD_IF='elif [ "$failed" = "true" ] && [ -n "$failed_version" ] && [ "$failed_version" = "$LATEST" ]; then'
FIELD_SET='[ -n "$failed_version" ] && failed_field=" failed=$failed_version"'
RESET_MARKER='new_marker="<!-- wing-commander-auto-update-spec-kit: candidate=$LATEST observed=1$failed_field -->"'
RECORD_WRITE='gh issue edit "$ISSUE" --body-file "$RUNNER_TEMP/failed-issue-body.md"'

# M1 (R1): the record step never writes failed= -> the failed version is
# not held, the #889 defect itself.
seed "$(mk_held 42 0.15.1 1 '' yes)"
export GH_TOKEN=stub ISSUE=42 CANDIDATE=0.15.1 LABEL_FAILED=false
mutated "$RECORD_STEP" "$RECORD_WRITE" ':' record-mut
check "MUTATION M1 applied" "$M_RC" "0"
rerun_settle "0.15.1" "minor" "1"
check "MUTATION M1 (failed= not recorded): the failed version re-settles" "$S_SETTLED" "true"

# M2 (R2): failed= compared with the marker's candidate, not the latest
# release -> the failed version back as latest is not held.
seed "$(mk_held 42 0.16.0 1 0.15.1 yes)"
settle_mutated "$HOLD_IF" 'elif [ "$failed" = "true" ] && [ -n "$failed_version" ] && [ "$failed_version" = "$candidate" ]; then' 0.15.1
check "MUTATION M2 applied" "$M_RC" "0"
check_not_contains "MUTATION M2 (compared with candidate): the failed latest is not held" "$S_SUMMARY" "HELD"

# M3 (R3): settle drops failed= once the label is off -> a released
# version loses its record on the count rewrite.
seed "$(mk_held 42 0.15.1 1 0.15.1 no)"
settle_mutated "$FIELD_SET" '[ -n "$failed_version" ] && [ "$failed" = "true" ] && failed_field=" failed=$failed_version"' 0.15.1 2
check "MUTATION M3 applied" "$M_RC" "0"
check_not_contains "MUTATION M3 (failed= cleared by settle): the record is gone" "$(issue_body 42)" "failed=0.15.1"

# M4 (R4): the supersession reset drops failed= -> the newer release goes
# ahead but the record of the failed one is lost.
seed "$(mk_held 42 0.15.1 1 0.15.1 yes)"
settle_mutated "$RESET_MARKER" 'new_marker="<!-- wing-commander-auto-update-spec-kit: candidate=$LATEST observed=1 -->"' 0.16.0
check "MUTATION M4 applied" "$M_RC" "0"
check_not_contains "MUTATION M4 (reset drops failed=): the record is gone" "$(issue_body 42)" "failed=0.15.1"

# M5 (R5): a label with no failed= holds -> every issue that failed before
# this shipped holds its current candidate, failed or not.
seed "$(mk_held 42 0.15.1 1 '' yes)"
settle_mutated "$HOLD_IF" 'elif [ "$failed" = "true" ] && { [ -z "$failed_version" ] || [ "$failed_version" = "$LATEST" ]; }; then' 0.15.1
check "MUTATION M5 applied" "$M_RC" "0"
check_contains "MUTATION M5 (missing failed= holds): the never-recorded candidate is held" "$S_SUMMARY" "HELD"

# M6 (R6): the hold ignores the label -> removing it releases nothing.
seed "$(mk_held 42 0.15.1 1 0.15.1 no)"
settle_mutated "$HOLD_IF" 'elif [ -n "$failed_version" ] && [ "$failed_version" = "$LATEST" ]; then' 0.15.1
check "MUTATION M6 applied" "$M_RC" "0"
check "MUTATION M6 (label ignored): the released version stays held" "$S_SETTLED" "false"

# M7 (R7): any recorded failure holds whatever is latest -> the older
# release after a withdrawal is held.
seed "$(mk_held 42 0.16.0 1 0.16.0 yes)"
settle_mutated "$HOLD_IF" 'elif [ "$failed" = "true" ] && [ -n "$failed_version" ]; then' 0.15.1
check "MUTATION M7 applied" "$M_RC" "0"
check_contains "MUTATION M7 (version not compared): the older release is held" "$S_SUMMARY" "HELD"

# M8 (R8): the supersession removes the label (the PR's first design) ->
# the second rollback report finds no flagged issue and opens another.
m8_settle() { settle_mutated "$RESET_MARKER" "$RESET_MARKER"'
              gh issue edit "$issue_num" --remove-label "$failed_label"' "$1"; }
r8_flow m8_settle
check "MUTATION M8 applied" "$M_RC" "0"
check_not_contains "MUTATION M8 (settle removes the label): the flag is gone" "$(labels_of 42)" "auto-update:failed"
check "MUTATION M8 ... and the second rollback report opened a new issue" "$(issue_count)" "2"

report "T2 settle"

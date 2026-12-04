#!/usr/bin/env python3
"""auto-release.yml's poll merges the final PR only after the issue's
current finalize run has completed successfully.

WHY THIS EXISTS
---------------
finalize.yml flips the issue to stage:review first and commits its
metadata (spec-meta.json, stage review) after. The poll merged the final
PR as soon as stage:review was on the issue, so a merge could land before
the run's last write and strand it (specs/143-finalize-merge-ordering).
The poll now looks up the finalize runs of THIS issue (the wrapper's
run-name ends in `(#<issue>)`), takes the newest, and merges only on a
completed success; a non-success ends the attempt without a merge, and a
run that never completes ends it after GATE_BLOCKED_ALLOWANCE_SECONDS.

This harness EXECUTES the shipped poll step (wc_shell_harness.run_step)
against a `gh` stub serving a mergeable final PR and a canned `gh run
list`, on the virtual clock the sibling gate uses (see
verify-auto-release-gate-waits-for-stage.py), and unit-tests the pure
decision script. Each MUTATION reverts one rule and the suite must fail.
It also asserts finalize.yml still flips the label before its metadata
commit and the wrapper still carries the run-name (FR-003, FR-007).

Usage: python3 .github/scripts/verify-auto-release-merge-waits-for-finalize-run.py
Requires: bash, jq.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from wc_shell_harness import ensure_jq, find_step, resolve_bash, run_step, use_utf8_stdout  # noqa: E402

WORKFLOW = ".github/workflows/auto-release.yml"
FINALIZE = ".github/workflows/finalize.yml"
WRAPPER = ".github/workflows/wing-commander-6-finalize.yml"
DECISION = ".github/actions/_shared/auto-release-e2e-finalize-run-decision.sh"
STEP = "Poll the test repository to a verdict"
REPO = "wc-fixture/test-repo"
SHARED = ["auto-release-verdict.sh", "auto-release-e2e-clarify-decision.sh",
          "auto-release-e2e-merge-decision.sh", "auto-release-e2e-gate-allowance-decision.sh",
          "auto-release-e2e-finalize-run-decision.sh"]

BASE_ENV = {
    "GH_TOKEN": "dummy-gh-token", "HARNESS_TOKEN": "dummy-harness-token",
    "HARNESS_LOGIN": "machine-acct", "E2E_REPO": REPO, "DEFAULT_BRANCH": "main",
    "ISSUE": "42", "ISSUE_URL": "https://github.com/{0}/issues/42".format(REPO),
    "HEAD_SHA": "a" * 40, "POLL_BUDGET_SECONDS": "300",
    "GATE_BLOCKED_ALLOWANCE_SECONDS": "1200", "MAX_CLARIFICATION_ROUNDS": "3",
    "MODE": "default-runner",
    # Before every fixture run's completion, so no run reads as stale
    # unless a case moves it.
    "STUB_HEAD_DATE": "2025-12-01T00:00:00Z",
}

# The final (spec/) PR is open and mergeable; STUB_HEAD_DATE is its head
# commit's committer date (FAIL: the read fails); STUB_RUNS is the JSON the
# finalize-run lookup returns; STUB_LABELS one label set per issue view.
STUB_GH = r'''#!/usr/bin/env bash
case "$*" in
  "api repos/wc-fixture/test-repo/issues/42 --jq .user.id")
    printf '1\n'; exit 0 ;;
  "api repos/wc-fixture/test-repo/issues/42/comments --paginate --jq"*)
    exit 0 ;;
  "pr list --repo wc-fixture/test-repo --state open --json headRefName,title")
    printf '%s\n' '[{"headRefName":"spec-draft/070-foo","title":"spec-draft: 070-foo (#42)"}]'; exit 0 ;;
  "pr list --repo wc-fixture/test-repo --head "*" --json number,headRefName,baseRefName,mergeable,mergeStateStatus,isDraft,state,statusCheckRollup")
    head="${6}"
    if [ "${head%%070-foo}" = "spec/" ]; then
      printf '[{"number":9,"headRefName":"%s","baseRefName":"main","mergeable":"MERGEABLE","mergeStateStatus":"CLEAN","isDraft":false,"state":"OPEN","statusCheckRollup":[]}]\n' "$head"
    else
      printf '[]\n'
    fi
    exit 0 ;;
  "api repos/wc-fixture/test-repo/commits/heads/spec/070-foo --jq .commit.committer.date")
    if [ "$STUB_HEAD_DATE" = "FAIL" ]; then echo "head boom" >&2; exit 1; fi
    printf '%s\n' "$STUB_HEAD_DATE"; exit 0 ;;
  "run list --repo wc-fixture/test-repo --workflow wing-commander-6-finalize.yml --json databaseId,attempt,status,conclusion,displayTitle,createdAt,updatedAt --limit 500")
    # One JSON list per line: the Nth listing returns line N (the last
    # line repeats), so a refresh run can appear on a later poll.
    rn="$(cat "$STUB_RUNCOUNT" 2>/dev/null || echo 0)"
    echo $((rn + 1)) > "$STUB_RUNCOUNT"
    rtotal="$(wc -l < "$STUB_RUNS")"
    ridx=$((rn + 1)); [ "$ridx" -gt "$rtotal" ] && ridx="$rtotal"
    line="$(sed -n "${ridx}p" "$STUB_RUNS")"
    if [ "$line" = "FAIL" ]; then echo "boom" >&2; exit 1; fi
    printf '%s\n' "$line"; exit 0 ;;
  "pr merge 9 --merge --repo wc-fixture/test-repo")
    echo merged >> "$STUB_MERGES"; exit 0 ;;
  "issue view 42 --repo wc-fixture/test-repo --json state,labels")
    n="$(cat "$STUB_COUNTER" 2>/dev/null || echo 0)"
    echo $((n + 1)) > "$STUB_COUNTER"
    total="$(wc -l < "$STUB_LABELS")"
    idx=$((n + 1)); [ "$idx" -gt "$total" ] && idx="$total"
    set_="$(sed -n "${idx}p" "$STUB_LABELS")"
    printf '%s' "$set_" | jq -Rc '{state: "OPEN", labels: (split(",") | map(select(length > 0)) | map({name: .}))}'
    exit 0 ;;
  *)
    echo "unexpected gh invocation: $*" >&2; exit 1 ;;
esac
'''

# Every sleep is logged to STUB_SLEEPS so a case can read the re-read
# loop's 10s sleeps.
VIRTUAL_CLOCK = 'sleep() { echo "$1" >> "$STUB_SLEEPS"; SECONDS=$((SECONDS + $1)); }\n'

BASH = None
failures = []


def check(name, cond, detail=""):
    if cond:
        print("[ok] {0}".format(name))
    else:
        failures.append(name)
        print("::error::verify-auto-release-merge-waits-for-finalize-run: {0} -- {1}".format(name, detail))


def runrec(rid, status, conclusion, created, issue=42, attempt=1, updated=None):
    return {"databaseId": rid, "attempt": attempt, "status": status, "conclusion": conclusion,
            "displayTitle": "Wing Commander · 6 finalize (#{0})".format(issue),
            "createdAt": created, "updatedAt": updated or created}


def one(listing):
    """A single listing every poll sees (None: the lookup fails)."""
    return [listing]


# The sleeps (seconds) the last run() call made, in order.
LAST_SLEEPS = []


def run(script, listings, label_seq, **env_over):
    """listings: one entry per `gh run list` call, the last repeating; an
    entry is a list of run records, or None for a failed lookup.
    -> (rc, out, verdict dict, merge count); the sleeps land in LAST_SLEEPS."""
    if not isinstance(listings, list) or not listings or not all(
            x is None or isinstance(x, list) for x in listings):
        raise TypeError("listings must be a non-empty list of listings (lists or None)")
    root = tempfile.mkdtemp(prefix="wc-ar-finalize-wait-")
    try:
        workdir = tempfile.mkdtemp(dir=root)
        runner_temp = tempfile.mkdtemp(dir=root)
        bindir = tempfile.mkdtemp(dir=root)
        shared = os.path.join(workdir, ".github", "actions", "_shared")
        os.makedirs(shared)
        for name in SHARED:
            shutil.copyfile(os.path.join(".github", "actions", "_shared", name),
                            os.path.join(shared, name))
        path = os.path.join(bindir, "gh")
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(STUB_GH)
        os.chmod(path, 0o755)
        files = {}
        for key, body in (("labels", "\n".join(label_seq) + "\n"),
                          ("runs", "\n".join("FAIL" if x is None else json.dumps(x) for x in listings) + "\n"),
                          ("merges", ""), ):
            files[key] = os.path.join(root, key)
            with open(files[key], "w", encoding="utf-8", newline="\n") as fh:
                fh.write(body)
        env = dict(BASE_ENV)
        env.update({"STUB_LABELS": files["labels"], "STUB_RUNS": files["runs"],
                    "STUB_MERGES": files["merges"], "STUB_COUNTER": os.path.join(root, "counter"),
                    "STUB_RUNCOUNT": os.path.join(root, "runcounter"),
                    "STUB_SLEEPS": os.path.join(root, "sleeps")})
        env.update(env_over)
        env["PATH"] = bindir + os.pathsep + os.environ["PATH"]
        rc, out, outputs, _ = run_step(BASH, VIRTUAL_CLOCK + script, workdir, env, runner_temp)
        try:
            verdict = json.loads(outputs.get("verdict", ""))
        except ValueError:
            verdict = {}
        with open(files["merges"], encoding="utf-8") as fh:
            merges = len(fh.read().split())
        LAST_SLEEPS[:] = []
        if os.path.exists(env["STUB_SLEEPS"]):
            with open(env["STUB_SLEEPS"], encoding="utf-8") as fh:
                LAST_SLEEPS[:] = [int(x) for x in fh.read().split()]
        return rc, out, verdict, merges
    finally:
        shutil.rmtree(root, ignore_errors=True)


def decide(*args):
    p = subprocess.run(["bash", DECISION] + list(args), capture_output=True, text=True)
    return p.returncode, p.stdout.strip()


class _Stop(Exception):
    pass


def suite(script, quiet=False):
    failed = []

    def ck(name, cond, detail=""):
        if not cond:
            failed.append(name)
            if quiet:
                raise _Stop()
        if not quiet:
            check(name, cond, detail)

    try:
        cases(script, ck)
    except _Stop:
        pass
    return failed


def cases(script, ck):
    rv = ["stage:review"]
    short = {"GATE_BLOCKED_ALLOWANCE_SECONDS": "0", "POLL_BUDGET_SECONDS": "90"}

    rc, out, v, merges = run(script, one([runrec(7, "completed", "success", "2026-01-01T00:00:00Z")]), rv)
    ck("the final PR merges once the issue's current finalize run completed with success (SC-004)",
       rc == 0 and merges == 1, "rc={0} merges={1}\n{2}".format(rc, merges, out))

    stale = [runrec(5, "completed", "success", "2026-01-01T00:00:00Z"),
             runrec(7, "in_progress", "", "2026-01-01T01:00:00Z")]
    rc, out, v, merges = run(script, one(stale), rv)
    ck("an earlier completed run does not stand in for a later run still in progress (SC-005)",
       rc == 0 and merges == 0, "rc={0} merges={1}\n{2}".format(rc, merges, out))
    rc, out, v, merges = run(script, one(stale), rv, **short)
    ck("... and a run still in progress past the allowance ends fail-wrong-output naming it (SC-007)",
       merges == 0 and v.get("outcome") == "fail-wrong-output"
       and "finalize run 7 " in (v.get("observed") or "") and "in_progress" in (v.get("observed") or ""),
       "merges={0} verdict={1}".format(merges, v))

    other = [runrec(8, "completed", "success", "2026-01-01T02:00:00Z", issue=41)]
    rc, out, v, merges = run(script, one(other), rv, **short)
    ck("a finalize run of another issue is not this attempt's run",
       merges == 0 and v.get("outcome") == "fail-wrong-output", "merges={0} verdict={1}".format(merges, v))

    rc, out, v, merges = run(script, one([]), rv, **short)
    ck("no finalize run visible never merges and is bounded by the allowance",
       merges == 0 and v.get("outcome") == "fail-wrong-output", "merges={0} verdict={1}".format(merges, v))

    rc, out, v, merges = run(script, one(None), rv)
    ck("a finalize run lookup that keeps failing ends the repeated-failure verdict, not a generic timeout, and never merges",
       merges == 0 and v.get("outcome") == "fail-gate-stall" and "listing finalize runs failed" in (v.get("observed") or ""),
       "merges={0} verdict={1}".format(merges, v))

    for conclusion in ("failure", "cancelled", "timed_out", "startup_failure", ""):
        runs = [runrec(7, "completed", conclusion, "2026-01-01T00:00:00Z")]
        rc, out, v, merges = run(script, one(runs), rv)
        ck("a finalize run that completed {0!r} is not merged and is not a stage that never reported (SC-006)"
           .format(conclusion), merges == 0 and v.get("outcome") == "fail-wrong-output"
           and "finalize run 7 " in (v.get("observed") or ""), "merges={0} verdict={1}".format(merges, v))
        rc, out, v, merges = run(script, one(runs), ["stage:review,stage:stalled"])
        ck("... and with stage:stalled on the issue ({0!r}) it ends fail-incomplete, still unmerged".format(conclusion),
           merges == 0 and v.get("outcome") == "fail-incomplete", "merges={0} verdict={1}".format(merges, v))

    # A failed run superseded by a refresh run that is listed one poll later.
    failed7 = [runrec(7, "completed", "failure", "2026-01-01T00:00:00Z")]
    refreshed = failed7 + [runrec(8, "completed", "success", "2026-01-01T00:05:00Z")]
    rc, out, v, merges = run(script, [failed7, refreshed], rv)
    ck("a failed run superseded by a refresh run listed on the next poll merges on the refresh run",
       rc == 0 and merges == 1, "rc={0} merges={1} verdict={2}\n{3}".format(rc, merges, v, out))
    # The failed run is the newest by createdAt even when listed first.
    newest = [runrec(9, "completed", "success", "2026-01-01T00:00:00Z"),
              runrec(8, "completed", "failure", "2026-01-01T03:00:00Z")]
    rc, out, v, merges = run(script, one(newest), rv)
    ck("the newest run by createdAt decides, not an older success",
       merges == 0 and v.get("outcome") == "fail-wrong-output", "merges={0} verdict={1}".format(merges, v))

    # A run with a null displayTitle must not break the lookup for the rest.
    untitled = dict(runrec(6, "completed", "failure", "2026-01-01T02:00:00Z"), displayTitle=None)
    rc, out, v, merges = run(script, one([untitled, runrec(7, "completed", "success", "2026-01-01T00:00:00Z")]), rv)
    ck("a listed run with a null displayTitle is skipped, not a lookup error",
       rc == 0 and merges == 1, "rc={0} merges={1} verdict={2}\n{3}".format(rc, merges, v, out))

    # A re-run keeps the run id and raises the attempt: a failed re-run is
    # confirmed afresh, so the attempt after it can still merge.
    rerun = [[runrec(7, "completed", "failure", "2026-01-01T00:00:00Z", attempt=1)],
             [runrec(7, "completed", "failure", "2026-01-01T00:00:00Z", attempt=2)],
             [runrec(7, "completed", "success", "2026-01-01T00:00:00Z", attempt=3)]]
    rc, out, v, merges = run(script, rerun, rv)
    ck("a failed re-run of the same run id is not confirmed by the earlier attempt's failure",
       rc == 0 and merges == 1, "rc={0} merges={1} verdict={2}\n{3}".format(rc, merges, v, out))

    # A pass that reads the run not failed clears the failed-run record.
    cleared = [[runrec(7, "completed", "failure", "2026-01-01T00:00:00Z")],
               [runrec(7, "in_progress", "", "2026-01-01T00:00:00Z")],
               [runrec(7, "completed", "failure", "2026-01-01T00:00:00Z")],
               [runrec(8, "completed", "success", "2026-01-01T00:05:00Z")]]
    rc, out, v, merges = run(script, cleared, rv)
    ck("a failed run seen again after a pass that read it not failed is confirmed afresh",
       rc == 0 and merges == 1, "rc={0} merges={1} verdict={2}\n{3}".format(rc, merges, v, out))

    # A failed-run record survives no pass between two sightings: a lookup
    # error between them clears it as a wait does.
    errored = [[runrec(7, "completed", "failure", "2026-01-01T00:00:00Z")], None,
               [runrec(7, "completed", "failure", "2026-01-01T00:00:00Z")],
               [runrec(8, "completed", "success", "2026-01-01T00:05:00Z")]]
    rc, out, v, merges = run(script, errored, rv)
    ck("a failed run seen again after a pass whose lookup failed is confirmed afresh (consecutive sightings only)",
       rc == 0 and merges == 1, "rc={0} merges={1} verdict={2}\n{3}".format(rc, merges, v, out))

    # A completed run that finished before the final PR's head commit is
    # stale: a push since (review fixes, then a refresh dispatch not yet
    # listed) is not covered by it, so it licenses no merge.
    head_later = {"STUB_HEAD_DATE": "2026-01-01T00:30:00Z"}
    old_ok = [runrec(7, "completed", "success", "2026-01-01T00:00:00Z", updated="2026-01-01T00:10:00Z")]
    rc, out, v, merges = run(script, one(old_ok), rv, **head_later)
    ck("an older successful run that completed before the head commit does not license the merge (FR-007a)",
       rc == 0 and merges == 0, "rc={0} merges={1} verdict={2}\n{3}".format(rc, merges, v, out))
    rc, out, v, merges = run(script, one(old_ok), rv, **dict(short, **head_later))
    ck("... and past the allowance it ends fail-wrong-output naming the stale run",
       merges == 0 and v.get("outcome") == "fail-wrong-output"
       and "finalize run 7 completed before the final PR's head commit" in (v.get("observed") or ""),
       "merges={0} verdict={1}".format(merges, v))
    stale_failed = [runrec(7, "completed", "failure", "2026-01-01T00:00:00Z", updated="2026-01-01T00:10:00Z")]
    rc, out, v, merges = run(script, one(stale_failed), rv, **head_later)
    ck("an older failed run that completed before the head commit is not this push's verdict either",
       merges == 0 and v.get("outcome") != "fail-wrong-output", "merges={0} verdict={1}".format(merges, v))
    refresh = old_ok + [runrec(8, "completed", "success", "2026-01-01T00:31:00Z", updated="2026-01-01T00:40:00Z")]
    rc, out, v, merges = run(script, [old_ok, old_ok, refresh], rv, **head_later)
    ck("... and the refresh run listed later, completing after the head commit, merges",
       rc == 0 and merges == 1, "rc={0} merges={1} verdict={2}\n{3}".format(rc, merges, v, out))
    own = [runrec(7, "completed", "success", "2026-01-01T00:00:00Z", updated="2026-01-01T00:30:00Z")]
    rc, out, v, merges = run(script, one(own), rv, **head_later)
    ck("a run whose own metadata commit is the head (it completed at or after it) merges",
       rc == 0 and merges == 1, "rc={0} merges={1} verdict={2}\n{3}".format(rc, merges, v, out))
    rc, out, v, merges = run(script, one(own), rv, STUB_HEAD_DATE="FAIL")
    ck("a head-commit read that keeps failing ends the repeated-failure verdict and never merges",
       merges == 0 and v.get("outcome") == "fail-gate-stall"
       and "reading the final PR's head commit failed" in (v.get("observed") or ""),
       "merges={0} verdict={1}".format(merges, v))

    # Error-path failures reach MAX_GATE_FAILURES (3) only when consecutive.
    rc, out, v, merges = run(script, [None, None, own], rv)
    ck("two failed lookups then a readable success still merge (the count resets)",
       rc == 0 and merges == 1, "rc={0} merges={1} verdict={2}\n{3}".format(rc, merges, v, out))
    rc, out, v, merges = run(script, [None, None, None, own], rv)
    ck("three consecutive failed lookups end fail-gate-stall before a later success is read",
       merges == 0 and v.get("outcome") == "fail-gate-stall", "merges={0} verdict={1}".format(merges, v))

    # A failed run that is never confirmed (each pass lists a new attempt)
    # waits under the allowance, then ends naming the run and conclusion,
    # not a generic poll timeout.
    churn = [[runrec(7, "completed", "failure", "2026-01-01T00:00:00Z", attempt=a)] for a in range(1, 30)]
    rc, out, v, merges = run(script, churn, rv, GATE_BLOCKED_ALLOWANCE_SECONDS="60", POLL_BUDGET_SECONDS="900")
    ck("an unconfirmed failed run starts the allowance and ends fail-wrong-output naming its conclusion",
       merges == 0 and v.get("outcome") == "fail-wrong-output"
       and "finalize run 7 completed with conclusion failure" in (v.get("observed") or ""),
       "merges={0} verdict={1}".format(merges, v))

    # The stalled-label re-read: no sleep after its last read.
    rc, out, v, merges = run(script, one([runrec(7, "completed", "failure", "2026-01-01T00:00:00Z")]), rv)
    rereads = [x for x in LAST_SLEEPS if x == 10]
    ck("the stalled-label re-read does not sleep after its last read (two passes, two 10s sleeps each)",
       v.get("outcome") == "fail-wrong-output" and len(rereads) == 4,
       "verdict={0} sleeps={1}".format(v, LAST_SLEEPS))
    # ... and never sleeps past the poll budget.
    # The final PR's gate is reached after the first 30s poll sleep, so a
    # 45s budget leaves room for one 10s re-read sleep, not two.
    rc, out, v, merges = run(script, one([runrec(7, "completed", "failure", "2026-01-01T00:00:00Z")]), rv,
                             POLL_BUDGET_SECONDS="45")
    last = max([i for i, x in enumerate(LAST_SLEEPS) if x == 10] or [-1])
    ck("the stalled-label re-read never sleeps past POLL_BUDGET_SECONDS",
       last >= 0 and sum(LAST_SLEEPS[:last + 1]) < 45 and merges == 0,
       "sleeps={0} merges={1}".format(LAST_SLEEPS, merges))

    # The pure decision script.
    table = [
        (("completed", "success", "false", "", "10", "1200"), "merge"),
        (("completed", "success", "true", "", "10", "1200"), "merge"),
        (("completed", "failure", "false", "", "10", "1200"), "fail-conclusion"),
        (("completed", "", "false", "", "10", "1200"), "fail-conclusion"),
        (("completed", "cancelled", "true", "", "10", "1200"), "stalled"),
        (("in_progress", "", "false", "", "10", "1200"), "start"),
        (("", "", "false", "", "10", "1200"), "start"),
        (("queued", "", "false", "5", "100", "1200"), "wait"),
        (("in_progress", "", "false", "5", "1205", "1200"), "fail-timeout"),
        (("", "", "false", "5", "1205", "1200"), "fail-timeout"),
    ]
    for args, want in table:
        rc, got = decide(*args)
        ck("decision {0!r} -> {1}".format(args, want), rc == 0 and got == want, "rc={0} got={1}".format(rc, got))
    rc, got = decide("completed", "success")
    ck("a missing argument exits non-zero", rc != 0, "rc={0} got={1}".format(rc, got))
    rc, got = decide("completed", "failure", "stage:review,stage:stalled", "", "10", "1200")
    ck("a STALLED other than true/false (e.g. a label list) exits non-zero", rc != 0,
       "rc={0} got={1}".format(rc, got))
    for bad in ("Completed", "done", "completed "):
        rc, got = decide(bad, "success", "false", "", "10", "1200")
        ck("a STATUS outside the run statuses ({0!r}) exits 2".format(bad), rc == 2,
           "rc={0} got={1}".format(rc, got))
    for good in ("requested", "pending", "waiting"):
        rc, got = decide(good, "", "false", "5", "100", "1200")
        ck("a pending run status ({0!r}) waits".format(good), rc == 0 and got == "wait",
           "rc={0} got={1}".format(rc, got))


MUTATIONS = (
    ("the run lookup removed (merge on any token)",
     'if ! finalize_token="$(bash .github/actions/_shared/auto-release-e2e-finalize-run-decision.sh \\\n'
     '                      "$finalize_status"',
     'if ! finalize_token="merge" || ! : "$(bash .github/actions/_shared/auto-release-e2e-finalize-run-decision.sh \\\n'
     '                      "$finalize_status"'),
    ("the run's status ignored",
     '"$finalize_status" "$finalize_conclusion" "$finalize_stalled"', '"completed" "$finalize_conclusion" "$finalize_stalled"'),
    ("a non-success conclusion treated as success",
     '"$finalize_conclusion" "$finalize_stalled" "${gate_finalize_wait_since',
     '"success" "$finalize_stalled" "${gate_finalize_wait_since'),
    ("the null-displayTitle fallback dropped",
     'select((.displayTitle // "") | endswith($suffix))', 'select(.displayTitle | endswith($suffix))'),
    ("the run attempt dropped from the failed-run key",
     'elif [ "${gate_finalize_failed_run[$prefix]}" != "${finalize_run_id}:${finalize_attempt}" ]; then\n'
     '                            gate_finalize_failed_run[$prefix]="${finalize_run_id}:${finalize_attempt}"',
     'elif [ "${gate_finalize_failed_run[$prefix]}" != "${finalize_run_id}" ]; then\n'
     '                            gate_finalize_failed_run[$prefix]="${finalize_run_id}"'),
    ("the failed-run record never cleared",
     '[ -n "$finalize_failed_seen" ] || gate_finalize_failed_run[$prefix]=""', ':'),
    ("the failed-run record kept across a lookup error",
     '[ -n "$finalize_failed_seen" ] || gate_finalize_failed_run[$prefix]=""',
     '[ -n "$finalize_failed_seen" ] || [ "$finalize_token" = "error" ] || gate_finalize_failed_run[$prefix]=""'),
    ("the stale-run check dropped (an older success licenses the merge)",
     '(if .status == "completed" and ((.updatedAt // "") < $head) then "stale" else "" end)', '""'),
    ("the stale-run check compares createdAt, not completion",
     '((.updatedAt // "") < $head)', '((.createdAt // "") < $head)'),
    ("a stale run still decided on its own status",
     'if [ -n "$finalize_stale" ]; then\n                      finalize_status=""', 'if false; then\n                      finalize_status=""'),
    ("an unconfirmed failure never consults the allowance",
     'if [ "$finalize_token" = "unconfirmed" ]; then', 'if false; then'),
    ("an unconfirmed failure past the allowance ends as a generic timeout",
     'elif [ "$finalize_token" = "fail-timeout" ]; then\n                            finalize_token="fail-conclusion"',
     'elif [ "$finalize_token" = "fail-timeout" ]; then\n                            finalize_token="wait"'),
    ("finalize error-path failures never escalated to MAX_GATE_FAILURES",
     'if [ "${gate_finalize_failures[$prefix]}" -ge "$MAX_GATE_FAILURES" ]; then', 'if false; then'),
    ("the stalled-label re-read sleeps after its last read",
     '[ "$_reread" -lt 3 ] && [ $(( SECONDS + 10 )) -lt "$POLL_BUDGET_SECONDS" ] || break',
     '[ $(( SECONDS + 10 )) -lt "$POLL_BUDGET_SECONDS" ] || :'),
    ("the stalled-label re-read ignores the poll budget",
     '[ "$_reread" -lt 3 ] && [ $(( SECONDS + 10 )) -lt "$POLL_BUDGET_SECONDS" ] || break',
     '[ "$_reread" -lt 3 ] || break'),
    ("the issue match on the run title dropped",
     'select((.displayTitle // "") | endswith($suffix))', 'select(true)'),
    ("the newest-run choice reversed to the oldest",
     "sort_by([.createdAt, .databaseId]) | last", "sort_by([.createdAt, .databaseId]) | first"),
    ("the second-pass confirmation of a failed run dropped",
     'elif [ "${gate_finalize_failed_run[$prefix]}" != "${finalize_run_id}:${finalize_attempt}" ]; then',
     'elif false; then'),
    ("the finalize lookup failures never accumulated",
     'gate_finalize_failures[$prefix]=$(( gate_finalize_failures[$prefix] + 1 ))',
     'gate_finalize_failures[$prefix]=0'),
    ("the wait left unbounded",
     'start) gate_finalize_wait_since[$prefix]="$SECONDS" ;;', 'start) ;;'),
)


# The comma-wrapped label match has one home, the poll step's labels_have:
# the decision script takes a precomputed STALLED flag, and the poll step
# matches stage:stalled only through labels_have.
LABEL_MATCH = "printf ',%s,'"


def label_match_single_home_ok(step, decision):
    return (step.count("labels_have() { " + LABEL_MATCH) == 1
            and ",stage:stalled," not in step
            and LABEL_MATCH not in decision and ",stage:stalled," not in decision)


# The finalize lookup's success resets its failure count and the failure
# message the lookup's error branches wrote, together.
FINALIZE_RESET = re.compile(r'gate_finalize_failures\[\$prefix\]=0\n\s*gate_last_failure\[\$prefix\]=""\n')


def finalize_reset_ok(step):
    return len(FINALIZE_RESET.findall(step)) == 1


def step_order_ok(text):
    flip = text.find("- name: Flip stage label")
    commit = text.find("- name: Commit metadata (stage -> review)")
    return 0 <= flip < commit


def wrapper_ok(text):
    return re.search(r'^run-name: "[^"\n]*\(#\$\{\{ inputs\.issue \}\}\)"\s*$', text, re.M) is not None


def main():
    global BASH
    use_utf8_stdout()
    ensure_jq()
    BASH = resolve_bash()
    script = str(find_step(WORKFLOW, STEP)["run"])
    if "${{" in script:
        sys.exit("::error file={0}::the poll step's run: block holds a ${{{{ }}}} expression; "
                 "this harness cannot execute it.".format(WORKFLOW))
    for name, old, _new in MUTATIONS:
        if script.count(old) != 1:
            sys.exit("::error file={0}::mutation {1!r} no longer matches the poll step exactly "
                     "once. Update the mutation with the step.".format(WORKFLOW, name))
    suite(script)
    for name, old, new in MUTATIONS:
        check("mutation caught: " + name, bool(suite(script.replace(old, new), quiet=True)),
              "the suite stayed green with this rule reverted")

    with open(DECISION, encoding="utf-8") as fh:
        decision_text = fh.read()
    check("the comma-wrapped stage:stalled match lives only in the poll step's labels_have",
          label_match_single_home_ok(script, decision_text),
          "a second copy of the label match is in the poll step or the decision script")
    check("mutation caught: a copy of the label match in the decision script",
          not label_match_single_home_ok(script, decision_text + "\nprintf ',%s,' \"$x\" | grep -q ',stage:stalled,'\n"),
          "the single-home check stayed green")
    check("mutation caught: a copy of the stalled match in the poll step",
          not label_match_single_home_ok(script.replace("labels_have stage:stalled; then",
                                                        "printf ',%s,' \"$labels\" | grep -q ',stage:stalled,'; then"),
                                         decision_text), "the single-home check stayed green")
    check("a successful finalize lookup clears the failure message its error branches wrote",
          finalize_reset_ok(script), "gate_last_failure[$prefix] is not cleared beside gate_finalize_failures[$prefix]=0")
    check("mutation caught: the finalize failure message left set on recovery",
          not finalize_reset_ok(script.replace('gate_finalize_failures[$prefix]=0\n', 'gate_finalize_failures[$prefix]=0\n:\n', 1)),
          "the reset check stayed green")

    with open(FINALIZE, encoding="utf-8") as fh:
        finalize_text = fh.read()
    check("finalize.yml flips the stage label before it commits its metadata (FR-003)",
          step_order_ok(finalize_text), "'Flip stage label' must precede 'Commit metadata (stage -> review)'")
    check("mutation caught: a metadata commit ahead of the label flip",
          not step_order_ok(finalize_text.replace("- name: Flip stage label", "- name: ZZ")
                            + "\n- name: Flip stage label"), "the order check stayed green")
    with open(WRAPPER, encoding="utf-8") as fh:
        wrapper_text = fh.read()
    check("wing-commander-6-finalize.yml titles its run with the issue, ending (#<issue>) (FR-007)",
          wrapper_ok(wrapper_text), "run-name missing or not ending in (#${{ inputs.issue }})")
    check("mutation caught: the wrapper's run-name removed",
          not wrapper_ok(re.sub(r"^run-name:.*$", "", wrapper_text, flags=re.M)), "the check stayed green")

    if failures:
        print("verify-auto-release-merge-waits-for-finalize-run: {0} failure(s)".format(len(failures)))
        sys.exit(1)
    print("verify-auto-release-merge-waits-for-finalize-run: ok")


if __name__ == "__main__":
    main()

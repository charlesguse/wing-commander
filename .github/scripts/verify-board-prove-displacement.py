#!/usr/bin/env python3
"""Gate 103 — board_prove_displacement.find_undetected_merges() resolves
FR-010b correctly (specs/060-self-redrive-concurrency research.md D8).
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from board_prove_displacement import find_undetected_merges  # noqa: E402

REPO_ROOT = os.path.dirname(os.path.dirname(HERE))
BOARD_LOOP = os.path.join(REPO_ROOT, ".github", "workflows", "board-loop.yml")
REPO = "owner/repo"
# The displacement step's listing and per-issue reduction end where its
# per-issue comment reads begin; the harness runs the shipped text up to here.
SCAN_END = 'echo \'{}\' > "$RUNNER_TEMP/board-displacement-comments-by-issue.json"'
# `pr list` answers like gh does: each row carries only the fields its
# --json names, so a listing that stops asking for one is seen to lose it.
GH_STUB = """#!/usr/bin/env bash
case "$1 $2" in
  "pr list")
    fields=""
    while [ "$#" -gt 0 ]; do
      [ "$1" = "--json" ] && fields="$2"
      shift
    done
    jq --arg f "$fields" '($f | split(",")) as $k | map(with_entries(select(.key as $x | $k | index($x))))' \\
      "$GH_PR_LIST_JSON" ;;
  "run list") echo '[]' ;;
  *) echo "gh stub: unexpected call: $*" >&2; exit 1 ;;
esac
"""

MARKER = '<!-- wing-commander-board-item: {{"step": "{step}", "round": 0, "pr": null, "branch": null, "base_sha": null}} -->'

BOT_LOGIN = "wing-commander-bot[bot]"
BOT_USER = {"login": BOT_LOGIN, "type": "Bot"}

CASES = [
    # A later prove marker exists -- the run genuinely reached prove-gate/
    # prove and recorded something (whether or not it succeeded); not
    # flagged.
    (
        "later prove marker recorded",
        [{"issue": 1, "pr": 101, "merged_at": "2026-01-01T00:00:00Z"}],
        {1: [{"created_at": "2026-01-01T01:00:00Z",
              "body": "Not proven: -- " + MARKER.format(step="prove"),
              "user": BOT_USER}]},
        (),
        [],
    ),
    # A later proven marker (success) exists; not flagged.
    (
        "later proven marker recorded",
        [{"issue": 2, "pr": 201, "merged_at": "2026-01-01T00:00:00Z"}],
        {2: [{"created_at": "2026-01-01T01:00:00Z",
              "body": "Proven -- " + MARKER.format(step="proven"),
              "user": BOT_USER}]},
        (),
        [],
    ),
    # No marker at all after the merge -- the run never even reached
    # prove-gate/prove; flagged.
    (
        "no marker at all",
        [{"issue": 3, "pr": 301, "merged_at": "2026-01-01T00:00:00Z"}],
        {3: []},
        (),
        [{"issue": 3, "merged_pr": 301, "recorded_reason": "prove run displaced"}],
    ),
    # The latest marker predates the merge (stale, from an earlier board
    # iteration on the same issue) -- still flagged, since nothing recorded
    # anything for THIS merge.
    (
        "marker older than the merge",
        [{"issue": 4, "pr": 401, "merged_at": "2026-01-02T00:00:00Z"}],
        {4: [{"created_at": "2026-01-01T00:00:00Z",
              "body": "Readiness -- " + MARKER.format(step="readiness")}]},
        (),
        [{"issue": 4, "merged_pr": 401, "recorded_reason": "prove run displaced"}],
    ),
    # maintainer review (specs/096-durable-prove-entry FR-005): no marker at
    # all, same as "no marker at all" above, but the merge's own head_ref
    # still has a non-completed board-loop.yml pull_request run -- it is
    # genuinely mid-wait in its own per-PR concurrency group, not displaced
    # from it; deferred to the next tick rather than flagged.
    (
        "own pull_request run still in progress",
        [{"issue": 5, "pr": 501, "merged_at": "2026-01-01T00:00:00Z",
          "head_ref": "fix/issue-5"}],
        {5: []},
        {"fix/issue-5"},
        [],
    ),
    # Same shape, but the in-progress run is on a DIFFERENT branch -- issue
    # 5's own merge is still flagged (the in-progress set does not blanket
    # suppress every undetected merge, only the ones it actually names).
    (
        "in-progress run on an unrelated branch does not suppress this merge",
        [{"issue": 5, "pr": 501, "merged_at": "2026-01-01T00:00:00Z",
          "head_ref": "fix/issue-5"}],
        {5: []},
        {"fix/some-other-issue"},
        [{"issue": 5, "merged_pr": 501, "recorded_reason": "prove run displaced"}],
    ),
]


def scanned_merges(workflow_text, listed):
    """#889 (found by the code review of #1228): run board-loop.yml's own
    displacement step, up to its per-issue reduction, on a `gh pr list`
    reply `listed`, and return the issues it would go on to read (the
    board-recent-merges-by-issue.json rows), or None when the step is
    missing or its script fails."""
    doc = yaml.safe_load(workflow_text) or {}
    steps = (((doc.get("jobs") or {}).get("select") or {}).get("steps")) or []
    step = next((st for st in steps if st.get("id") == "displacement"), None)
    if step is None or SCAN_END not in (step.get("run") or ""):
        return None
    script = step["run"].split(SCAN_END, 1)[0]
    with tempfile.TemporaryDirectory() as work:
        shutil.copytree(os.path.join(REPO_ROOT, ".github", "scripts"),
                        os.path.join(work, ".github", "scripts"),
                        ignore=shutil.ignore_patterns("tests", "fixtures", "__pycache__"))
        bindir = os.path.join(work, "bin")
        os.makedirs(bindir)
        with open(os.path.join(bindir, "gh"), "w", encoding="utf-8", newline="\n") as fh:
            fh.write(GH_STUB)
        os.chmod(os.path.join(bindir, "gh"), 0o755)
        listed_path = os.path.join(work, "listed.json")
        with open(listed_path, "w", encoding="utf-8") as fh:
            json.dump(listed, fh)
        runner_temp = os.path.join(work, "runner_temp")
        os.makedirs(runner_temp)
        env = {"PATH": bindir + os.pathsep + os.environ.get("PATH", "/usr/bin:/bin"),
               "RUNNER_TEMP": runner_temp, "GITHUB_REPOSITORY": REPO,
               "GH_PR_LIST_JSON": listed_path, "GH_TOKEN": "x", "ACTIONS_TOKEN": "x",
               "BOARD_PR_OWNED_JQ": (doc.get("env") or {}).get("BOARD_PR_OWNED_JQ") or ""}
        proc = subprocess.run(["bash", "-c", script], env=env, cwd=work,
                              capture_output=True, text=True, timeout=60)
        if proc.returncode != 0:
            print(proc.stdout + proc.stderr)
            return None
        with open(os.path.join(runner_temp, "board-recent-merges-by-issue.json"), encoding="utf-8") as fh:
            return sorted(row["issue"] for row in json.load(fh))


def _listed(number, issue, cross):
    row = {"number": number, "body": "Board item: #{0}".format(issue),
           "mergedAt": "2026-01-01T00:00:00Z", "headRefName": "fix/issue-{0}".format(issue),
           "labels": [{"name": "board:owned"}]}
    if cross is not None:
        row["isCrossRepository"] = cross
    return row


def displacement_scan_problems(workflow_text):
    """A labelled merge headed in a fork, or one whose listing carries no
    head-repository field, is never the loop's own; a same-repository one is."""
    listed = [_listed(801, 81, False), _listed(802, 82, True), _listed(803, 83, None)]
    got = scanned_merges(workflow_text, listed)
    if got != [81]:
        return ["displacement scan: a board:owned listing of a same-repository merge (#81), a "
                "fork-headed one (#82) and one with no isCrossRepository (#83) scans issues {0!r}, "
                "not [81]".format(got)]
    return []


def closed_issue_problems(workflow_text):
    """The per-issue loop drops a closed issue from the scan, and reads the
    issue's state and labels in ONE `gh api issues/$number` call (not one
    call per field, up to 200 extra calls a tick)."""
    doc = yaml.safe_load(workflow_text) or {}
    steps = (((doc.get("jobs") or {}).get("select") or {}).get("steps")) or []
    step = next((st for st in steps if st.get("id") == "displacement"), None)
    if step is None or SCAN_END not in (step.get("run") or ""):
        return ["displacement step or its per-issue loop is missing"]
    loop = step["run"].split(SCAN_END, 1)[1]
    problems = []
    reads = loop.count('gh api "repos/$GITHUB_REPOSITORY/issues/$number" ')
    if reads != 1:
        problems.append("the per-issue loop reads issues/$number {0} times, not once".format(reads))
    if '[ "$issue_state" = "closed" ]' not in loop or "select(.issue != $n)" not in loop:
        problems.append("the per-issue loop does not drop a closed issue from the scan")
    return problems


def displacement_scan_fixture_cases():
    """Fails on the label-only listing (the pre-fix shape), passes on the
    real board-loop.yml."""
    with open(BOARD_LOOP, encoding="utf-8") as fh:
        real = fh.read()
    split_read = real.replace(
        '            issue_state="${issue_read%% *}"',
        '            gh api "repos/$GITHUB_REPOSITORY/issues/$number" --jq .state\n'
        '            issue_state="${issue_read%% *}"', 1)
    no_drop = real.replace('[ "$issue_state" = "closed" ]', "false", 1)
    problems = []
    for label, text, want in (("the real board-loop.yml", real, False),
                              ("a second issue read", split_read, True),
                              ("no closed-issue drop", no_drop, True)):
        got = bool(closed_issue_problems(text))
        if got != want:
            problems.append("closed-issue fixture {0!r}: problems={1}, expected {2}".format(label, got, want))
        else:
            print("[ok] closed-issue fixture: {0}".format(label))
    return problems + _displacement_scan_fixture_cases(real)


def _displacement_scan_fixture_cases(real):
    doc = yaml.safe_load(real)
    for st in doc["jobs"]["select"]["steps"]:
        if st.get("id") == "displacement":
            st["run"] = st["run"].replace(' | select(\'"$BOARD_PR_OWNED_JQ"\')', "", 1)
    regressed = yaml.safe_dump(doc, allow_unicode=True)
    # Found by review pass 2 of #1404: a listing that stops asking gh for
    # isCrossRepository reads every merge as a fork's and scans nothing.
    unasked = real.replace("headRefName,labels,isCrossRepository", "headRefName,labels", 1)
    problems = []
    for label, text, want in (("the real board-loop.yml", real, False),
                              ("a scan that keeps every board:owned merge", regressed, True),
                              ("a listing that does not ask for isCrossRepository", unasked, True)):
        got = bool(displacement_scan_problems(text))
        if got != want:
            problems.append("displacement-scan fixture {0!r}: problems={1}, expected {2}".format(label, got, want))
        else:
            print("[ok] displacement-scan fixture: {0}".format(label))
    return problems


def run():
    failures = 0
    for problem in displacement_scan_problems(open(BOARD_LOOP, encoding="utf-8").read()) + \
            displacement_scan_fixture_cases():
        failures += 1
        print("::error::verify-board-prove-displacement: {0}".format(problem))
    for name, merged_prs, issues_by_number, in_progress_head_refs, expected in CASES:
        got = find_undetected_merges(
            merged_prs, issues_by_number, BOT_LOGIN, in_progress_head_refs)
        if got != expected:
            failures += 1
            print("::error::verify-board-prove-displacement: {0}: expected "
                  "{1!r}, got {2!r}.".format(name, expected, got))
        else:
            print("[ok] {0}: find_undetected_merges() == {1!r}".format(name, got))

    # spec 097 FR-008: an issue held by board:stalled (an honoured stop) is
    # never re-marked as displaced, even with a stalled (non-proven) newest
    # marker; the same merge without the label is still flagged.
    held = [{"issue": 6, "pr": 601, "merged_at": "2026-01-01T00:00:00Z"}]
    stalled_comments = {6: [{"created_at": "2026-01-01T01:00:00Z",
                             "body": "Stopped -- " + MARKER.format(step="stalled"),
                             "user": BOT_USER}]}
    for name, stalled, expected in (
            ("board:stalled issue not re-marked", {6}, []),
            ("released issue flagged again", set(),
             [{"issue": 6, "merged_pr": 601, "recorded_reason": "prove run displaced"}])):
        got = find_undetected_merges(held, stalled_comments, BOT_LOGIN, (),
                                     stalled_issue_numbers=stalled)
        if got != expected:
            failures += 1
            print("::error::verify-board-prove-displacement: {0}: expected "
                  "{1!r}, got {2!r}.".format(name, expected, got))
        else:
            print("[ok] {0}: find_undetected_merges() == {1!r}".format(name, got))

    # A tick firing before the merge's own pull_request run exists: a merge
    # inside the grace window is deferred; the same merge past it is flagged.
    from datetime import datetime, timezone
    fresh = [{"issue": 7, "pr": 701, "merged_at": "2026-01-01T00:00:00Z"}]
    for name, secs, expected in (
            ("merge inside the grace window deferred", 30, []),
            ("merge past the grace window flagged", 600,
             [{"issue": 7, "merged_pr": 701, "recorded_reason": "prove run displaced"}])):
        now = datetime.fromtimestamp(
            datetime(2026, 1, 1, tzinfo=timezone.utc).timestamp() + secs, timezone.utc)
        got = find_undetected_merges(fresh, {7: []}, BOT_LOGIN, (), now=now)
        if got != expected:
            failures += 1
            print("::error::verify-board-prove-displacement: {0}: expected "
                  "{1!r}, got {2!r}.".format(name, expected, got))
        else:
            print("[ok] {0}: find_undetected_merges() == {1!r}".format(name, got))

    print("verify-board-prove-displacement: {0} failure(s).".format(failures))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(run())

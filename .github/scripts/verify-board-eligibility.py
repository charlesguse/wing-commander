#!/usr/bin/env python3
"""Gate — board_eligibility.py's classify_issue() resolves every FR-064
bullet-2 branch correctly (specs/057-autonomous-board-loop,
contracts/eligibility-and-selection.md), and in_flight_candidate() resolves
every FR-012 fixture case correctly (specs/061-marker-owned-in-flight,
contracts/in-flight-detection.md).

WHY THIS EXISTS
---------------
FR-008's whole point is that eligibility is decided from the `labeled`
timeline event's actor, never from label presence alone. A regression that
went back to "label present == eligible" would look identical to correct
behavior on every case except the one where the bot applies the same label
a maintainer could have -- exactly the branch this gate exists to pin.

FR-011/FR-012's whole point is that "is this issue an in-flight board item
of mine?" has exactly one home (in_flight_candidate()) and that home is
fixture-tested, so a regression that widened the decision back to reading
pull request bodies fails this gate rather than surfacing three weeks later
as a mis-selected issue in production.

Fixtures (FR-064 bullet 2), each a checked-in issue.json + timeline.json
pair under .github/scripts/tests/board-eligibility/<case>/:
  - maintainer-authored-no-label -> "maintainer-authored"
  - maintainer-applied-label     -> "maintainer-labeled"
  - bot-applied-same-label       -> "ineligible" (NOT admitted)
  - pipeline-only-label          -> "pipeline-labeled"

In-flight fixtures (FR-012), each a checked-in open_issues.json +
comments_by_issue.json + pr_state_by_number.json + expected.json set under
.github/scripts/tests/board-eligibility/in-flight/<case>/ -- see
contracts/in-flight-detection.md for the eleven-case list contracts/061
documents, plus the four awaiting-merge-* cases (#532) and
directed-proof-in-flight (specs/060-self-redrive-concurrency FR-017,
Gate 102's own structural check that aimable_jobs cannot widen this
exclusion). A case whose expected.json also carries "select_issue_number"
additionally requires a labeled_events_by_issue.json and gets its result
asserted against select() itself, not just in_flight_candidate() -- used by
prove-no-pr to also pin that select()'s oldest-first fallback, not only
the priority path, skips a stuck `prove` marker (Maintainer Feedback,
board_eligibility.py's select()), by the four awaiting-merge-* cases to pin
that a ready-and-handed-over item never holds the board: never in-flight,
passed over by the fallback while its PR is OPEN (or its state is
unknown), and eligible again once that PR is CLOSED or MERGED (each
awaiting-merge-* case puts the awaiting-merge issue OLDEST, so reverting
the fallback skip makes select() return it and fails the case), and by
directed-proof-in-flight to pin that select() returns None rather than any
issue at all when the only open issue is mid-proof (FR-017,
specs/060-self-redrive-concurrency).

specs/096-durable-prove-entry maintainer review: awaiting-merge-pr-merged
and fix-or-later-pr-merged also each carry a select_issue_number pinning
_merged_fix_holds() -- a fix-or-later marker (including awaiting-merge)
whose PR has since MERGED is held, same as a stuck `prove` marker, rather
than admitted and resolved to a dead-end in-memory `step = "prove"` with
no durable write and no consumer; awaiting-merge-pr-merged's two-issue
shape additionally pins that the hold is scoped to its own issue, moving
on to the next-oldest eligible one rather than returning None entirely.

Marker authorship (#555): markers are read only from the loop's own App
comments (board_item_marker.is_loop_marker_author(); every fixture marker
comment carries `user`, BOT_LOGIN below is the loop's login). The
forged-marker-* cases put markers from an outside (NONE) user, an OWNER
human and a different App's bot on the issues; each must be ignored both
for in-flight detection and for the fallback's prove/awaiting-merge skip.
own-marker-newer-forged-ignored keeps the loop's own marker authoritative
when newer foreign ones follow it. unowned-open-pr: a marker whose PR the
select lookup reported as UNOWNED_OPEN_PR_STATE (open, not the loop's own)
is not in-flight, and the fallback passes its issue over, so the resume
step's no-op hold for it is not re-selected every run. unowned-merged-pr
(#1211): an awaiting-merge marker whose PR the lookup reported as
UNOWNED_MERGED_PR_STATE (merged, not the loop's own) is not held -- no
displacement scan or prove ever reaches it -- so select() admits its
issue, the oldest, for resume to send to a fresh triage;
not-ready-durable-pr-merged-unowned-not-held is the same release for a
readiness marker's durable not-ready record. AUTHOR_MUTATIONS swap weaker
predicates into board_item_marker and must each fail a case, and
board_eligibility.py's main() must refuse a payload with no bot_login.

Last marker per comment (#580): the loop's comments embed agent text ahead
of the loop's own marker. forged-marker-in-own-comment puts a well-formed
`stalled` marker (and `**Run:**` line) in the agent text of the loop's own
comment, before its real `route` marker; forged-marker-unclosed-in-own-
comment puts an unclosed marker opener there. The real marker must be
read in both. MARKER_RULE_MUTATIONS restore the first MARKER_RE match, and
the plain last MARKER_RE.finditer() match (which the unclosed opener
swallows), and each must fail a case.

Fails loudly, not vacuously, if any fixture file is missing.
"""
import contextlib
import glob
import io
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import board_item_marker  # noqa: E402
from board_eligibility import (  # noqa: E402
    AWAITING_MERGE_STEP, FIX_OR_LATER_STEPS, NOT_READY_THRESHOLD, classify_issue,
    in_flight_candidate, not_ready_handover_due, select)

BOT_LOGIN = "wing-commander-bot[bot]"

FIXTURES_DIR = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "tests", "board-eligibility")

IN_FLIGHT_FIXTURES_DIR = os.path.join(FIXTURES_DIR, "in-flight")

EXPECTED = {
    "maintainer-authored-no-label": "maintainer-authored",
    "maintainer-applied-label": "maintainer-labeled",
    "bot-applied-same-label": "ineligible",
    "pipeline-only-label": "pipeline-labeled",
}

IN_FLIGHT_CASES = {
    "no-marker",
    "pre-fix-no-pr",
    "fix-or-later-pr-open",
    "fix-or-later-pr-closed",
    "fix-or-later-pr-merged",
    "terminal-step",
    "excluded-issue",
    "unparsable-marker",
    "two-non-terminal",
    "unrelated-pr-no-marker",
    "prove-no-pr",
    "awaiting-merge-pr-open",
    "awaiting-merge-pr-closed",
    "awaiting-merge-pr-merged",
    "awaiting-merge-pr-unknown",
    "forged-marker-outsider",
    "forged-marker-owner-human",
    "forged-marker-other-app",
    "own-marker-newer-forged-ignored",
    "unowned-open-pr",
    "unowned-merged-pr",
    "forged-marker-in-own-comment",
    "forged-marker-unclosed-in-own-comment",
    "breach-pr-open",
    "breach-pr-closed",
    "directed-proof-in-flight",
    "duplicate-readmitted-spec-closed",
    "duplicate-not-readmitted-spec-open",
    "duplicate-closed-issue-not-admitted",
    "duplicate-readmitted-then-reworked",
    # Board reset of 2026-10-01: a spec-proposal (bot-filed, awaiting the
    # owner) or a spec-request (the owner's, before intake has applied a
    # stage label) is lifecycle work, never a board item -- even after a
    # maintainer labels it. The three older such issues are passed over
    # and the newest ordinary issue is selected.
    "spec-labelled-issues-not-selected",
    # The auto-update stage's settle tracker (auto-update:tracking) is that
    # stage's own state, never a board item, though auto-update:* is a
    # pipeline label; an upgrade it files under another auto-update:*
    # label is still selected.
    "auto-update-tracker-not-selected",
    # auto-release:failed is auto-release.yml's own record of an open
    # failure: only a same-mode pass closes it (#977). Routing it closed
    # it as a duplicate twice (#949 -> #950, #979 -> #980) and erased the
    # failure. Not selected even with a pre-fix marker on it; the newer
    # pipeline-defect is.
    "auto-release-failure-not-selected",
    "not-ready-durable-unmoved-held",
    "not-ready-durable-moved-admitted",
    "not-ready-self-clearing-not-held",
    "not-ready-head-unresolvable",
    "not-ready-two-held-one-eligible",
    # FR-011: a readiness marker naming an nr_class whose record does not
    # parse (nr_count "one", no nr_head_sha) is passed over, not admitted,
    # even with the PR's head resolvable.
    "not-ready-record-unparsable-held",
    # Code review of #1010: a durable record on a PR closed since is not a
    # hold -- the item falls through to resume's fresh triage, as before.
    "not-ready-durable-pr-closed-not-held",
    # #1211: nor is one on a PR merged that is not the loop's own
    # (UNOWNED_MERGED_PR_STATE). A merged head never moves and no
    # displacement scan or prove reaches it, so the hold would be forever.
    "not-ready-durable-pr-merged-unowned-not-held",
    # specs/093 D7 (code review of #1010): a not-ready handover whose PR a
    # human took over (board:owned removed, board:stalled removed) is held
    # as an unowned open PR, not re-selected every run; and the FR-011
    # not-ready report does not claim it.
    "not-ready-handover-pr-taken-over-held",
    # FR-011's report names only items the hold passed over: an issue
    # excluded for its own reason (here board:stalled) is not listed.
    "not-ready-durable-excluded-not-reported",
    # A PR that 404s (no state from select's lookup) can never close or
    # move: not held, so resume triages it as before (code review of #1010).
    "not-ready-pr-gone-not-held",
    # specs/140-red-main-board-handoff FR-010: an open red-main issue is
    # selected before an older eligible backlog issue, but never ahead of
    # the in-flight candidate.
    "select-first",
    "select-behind-in-flight",
}

# (name, replacement for board_item_marker.is_loop_marker_author)
AUTHOR_MUTATIONS = (
    ("reader author check dropped", lambda comment, bot_login: True),
    ("author check on login only (type ignored)",
     lambda comment, bot_login: (comment.get("user") or {}).get("login") == bot_login),
    ("author check on type only (login ignored)",
     lambda comment, bot_login: (comment.get("user") or {}).get("type") == "Bot"),
)


def _last_finditer_match(body, marker_re=None, open_re=None):
    last = None
    for match in board_item_marker.MARKER_RE.finditer(body or ""):
        last = match
    return last


# (name, replacement for board_item_marker.last_marker_match) -- #580.
# find_latest_marker() (T074) always calls last_marker_match() with its
# marker_re/open_re explicitly, so each replacement below must accept
# (and, matching the bug it simulates, ignore) those same two positional
# arguments -- never just `body` alone, which board_eligibility.py's own
# call would satisfy but find_latest_marker()'s would not.
MARKER_RULE_MUTATIONS = (
    ("first marker in a comment read (pre-#580)",
     lambda body, marker_re=None, open_re=None: board_item_marker.MARKER_RE.search(body or "")),
    ("last MARKER_RE.finditer() match read (an unclosed opener swallows the real marker)",
     _last_finditer_match),
)


def _load(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def run_in_flight_cases():
    """Runs every IN_FLIGHT_CASES fixture; returns the failure count."""
    failures = 0
    for case in sorted(IN_FLIGHT_CASES):
        case_dir = os.path.join(IN_FLIGHT_FIXTURES_DIR, case)
        open_issues_path = os.path.join(case_dir, "open_issues.json")
        comments_path = os.path.join(case_dir, "comments_by_issue.json")
        pr_state_path = os.path.join(case_dir, "pr_state_by_number.json")
        pr_head_sha_path = os.path.join(case_dir, "pr_head_sha_by_number.json")
        expected_path = os.path.join(case_dir, "expected.json")
        if not all(os.path.isfile(p) for p in
                   (open_issues_path, comments_path, pr_state_path, expected_path)):
            failures += 1
            print("::error::verify-board-eligibility: {0} is missing one of "
                  "open_issues.json, comments_by_issue.json, "
                  "pr_state_by_number.json, expected.json.".format(case_dir))
            continue

        open_issues = _load(open_issues_path)
        comments_by_issue = {
            int(number): comments
            for number, comments in _load(comments_path).items()
        }
        pr_state_by_number = {
            int(number): state
            for number, state in _load(pr_state_path).items()
        }
        # specs/093-not-ready-board-release D4: optional -- absent means no
        # case in this fixture set needs a PR head SHA (every case that
        # predates this feature).
        pr_head_sha_by_number = {
            int(number): head_sha
            for number, head_sha in (_load(pr_head_sha_path) if os.path.isfile(pr_head_sha_path) else {}).items()
        }
        # spec 108 (contracts/eligibility-and-readmission-delta.md): optional
        # per case, like main()'s own tolerant-default stdin key -- most
        # cases carry no disposition:duplicate issue at all and need none.
        spec_request_state_path = os.path.join(case_dir, "spec_request_state_by_number.json")
        spec_request_state_by_number = (
            {int(number): state for number, state in _load(spec_request_state_path).items()}
            if os.path.isfile(spec_request_state_path) else {}
        )
        expected = _load(expected_path)

        issue_number, multiple_found = in_flight_candidate(
            open_issues, comments_by_issue, pr_state_by_number, BOT_LOGIN,
            spec_request_state_by_number, pr_head_sha_by_number)
        got = {"issue_number": issue_number, "multiple_found": multiple_found}
        expected_in_flight = {
            "issue_number": expected.get("issue_number"),
            "multiple_found": expected.get("multiple_found"),
        }
        if got != expected_in_flight:
            failures += 1
            print("::error::verify-board-eligibility: in-flight/{0}: expected "
                  "{1!r}, got {2!r}.".format(case, expected_in_flight, got))
        else:
            print("[ok] in-flight/{0}: in_flight_candidate() == {1!r}".format(case, got))

        if "select_issue_number" in expected:
            labeled_events_path = os.path.join(case_dir, "labeled_events_by_issue.json")
            if not os.path.isfile(labeled_events_path):
                failures += 1
                print("::error::verify-board-eligibility: {0} declares "
                      "select_issue_number in expected.json but is missing "
                      "labeled_events_by_issue.json.".format(case_dir))
                continue
            labeled_events_by_issue = {
                int(number): events
                for number, events in _load(labeled_events_path).items()
            }
            selected = select(open_issues, labeled_events_by_issue,
                               comments_by_issue, pr_state_by_number, BOT_LOGIN,
                               spec_request_state_by_number, pr_head_sha_by_number)
            expected_selected = expected["select_issue_number"]
            if selected != expected_selected:
                failures += 1
                print("::error::verify-board-eligibility: in-flight/{0}: "
                      "select() expected {1!r}, got {2!r}.".format(
                          case, expected_selected, selected))
            else:
                print("[ok] in-flight/{0}: select() == {1!r} (oldest-first "
                      "fallback)".format(case, selected))

        # specs/093-not-ready-board-release FR-011: main() records which
        # items a not-ready hold passed over, and why.
        if "not_ready_held" in expected:
            script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "board_eligibility.py")
            payload = {"open_issues": open_issues, "labeled_events_by_issue": {},
                       "comments_by_issue": {str(k): v for k, v in comments_by_issue.items()},
                       "pr_state_by_number": {str(k): v for k, v in pr_state_by_number.items()},
                       "pr_head_sha_by_number": {str(k): v for k, v in pr_head_sha_by_number.items()},
                       "bot_login": BOT_LOGIN}
            proc = subprocess.run([sys.executable, script], input=json.dumps(payload),
                                  text=True, capture_output=True)
            try:
                held = [h["issue"] for h in json.loads(proc.stderr).get("not_ready_held", [])
                        if h.get("reason")]
            except (ValueError, AttributeError, KeyError, TypeError):
                held = None
            if held != expected["not_ready_held"]:
                failures += 1
                print("::error::verify-board-eligibility: in-flight/{0}: main() not_ready_held "
                      "expected {1!r}, got {2!r} (stderr {3!r}).".format(
                          case, expected["not_ready_held"], held, proc.stderr[-300:]))
            else:
                print("[ok] in-flight/{0}: main() records not_ready_held == {1!r}".format(case, held))
    return failures


def hold_resolution_check():
    """specs/144-exact-head-evidence FR-008/FR-009/C5: a readiness-step
    marker carries an unresolved durable not-ready record unchanged, a
    self-clearing or already-cleared record is not carried, a clearing for
    one head never covers another, and only a person's removal of
    board:stalled is named as the clearer."""
    import board_eligibility
    bot = "wc[bot]"

    def comment(marker):
        return {"created_at": "2026-01-01T00:00:00Z", "user": {"login": bot, "type": "Bot"},
                "body": "x\n<!-- wing-commander-board-item: {0} -->".format(json.dumps(marker))}

    base = {"step": "readiness", "round": 2, "pr": 7, "branch": "b", "base_sha": "s",
            "nr_head_sha": "a" * 40, "nr_class": "durable", "nr_count": 2}
    problems = []
    carried = board_item_marker.carried_not_ready([comment(base)], bot)
    if carried != {"nr_head_sha": "a" * 40, "nr_class": "durable", "nr_count": 2}:
        problems.append("a durable record is not carried unchanged: {0!r}".format(carried))
    if board_item_marker.carried_not_ready([comment(dict(base, nr_class="self-clearing"))], bot):
        problems.append("a self-clearing record was carried by a directed review")
    if board_item_marker.carried_not_ready([comment(dict(base, nr_cleared_head_sha="a" * 40,
                                                          nr_cleared_by="alice"))], bot):
        problems.append("a record already cleared for its own head was carried")
    if not board_item_marker.carried_not_ready([comment(dict(base, nr_cleared_head_sha="b" * 40,
                                                              nr_cleared_by="alice"))], bot):
        problems.append("a clearing for head B covered the record made for head A")
    # Round 4: a later readiness marker without a record (a converged review
    # after the hold lifted) ends the scan, and a directed review at a head
    # that moved off the record's records it cleared instead of carrying it.
    def dated(marker, created_at):
        return dict(comment(marker), created_at=created_at)
    clean = {"step": "readiness", "round": 3, "pr": 7, "branch": "b", "base_sha": "s"}
    resurrected = board_item_marker.carried_not_ready(
        [dated(base, "2026-01-01T00:00:00Z"), dated(clean, "2026-01-02T00:00:00Z")], bot)
    if resurrected:
        problems.append("a clean readiness marker after the hold did not end the scan: {0!r}".format(resurrected))
    stalled = {"step": "stalled", "round": 3, "pr": 7}
    if not board_item_marker.carried_not_ready(
            [dated(base, "2026-01-01T00:00:00Z"), dated(stalled, "2026-01-02T00:00:00Z")], bot):
        problems.append("a stalled marker after the hold hid the unresolved durable record")
    # Round 5: a stalled handover marker carries nr_head_sha but no nr_class,
    # so a label removal at an unmoved head never re-carries it as a durable hold.
    handover = {"step": "stalled", "round": 3, "pr": 7, "nr_head_sha": "a" * 40}
    if board_item_marker.carried_not_ready(
            [dated(base, "2026-01-01T00:00:00Z"), dated(handover, "2026-01-02T00:00:00Z")], bot):
        problems.append("a stalled handover marker was re-carried as a durable hold")
    moved = board_item_marker.carried_not_ready([comment(base)], bot, live_head="B" * 40)
    if moved != {"nr_cleared_head_sha": "a" * 40, "nr_cleared_by": board_item_marker.HEAD_MOVED_CLEARER}:
        problems.append("a directed review at a moved head re-carried the lifted hold: {0!r}".format(moved))
    if board_item_marker.carried_not_ready([comment(base)], bot, live_head="A" * 40) != carried:
        problems.append("a directed review at the record's own head did not carry it unchanged")
    rendered = board_item_marker.write_marker("readiness", 2, 7, "b", "s", nr_count=2,
                                              nr_head_sha="a" * 40, nr_class="durable",
                                              nr_cleared_head_sha="a" * 40, nr_cleared_by="alice")
    if '"nr_cleared_head_sha": "{0}"'.format("a" * 40) not in rendered or '"nr_cleared_by": "alice"' not in rendered:
        problems.append("write_marker does not record nr_cleared_head_sha / nr_cleared_by")
    person = [{"event": "unlabeled", "created_at": "2026-01-02T00:00:00Z",
               "label": {"name": "board:stalled"}, "actor": {"login": "alice", "type": "User"}}]
    bot_event = [dict(person[0], actor={"login": "wc[bot]", "type": "Bot"})]
    if board_eligibility.hold_cleared_by(person) != "alice":
        problems.append("a person's removal of board:stalled is not named")
    if board_eligibility.hold_cleared_by(bot_event) != board_eligibility.HEAD_MOVED_CLEARER:
        problems.append("a bot actor was named as the person who cleared the hold")
    if board_eligibility.hold_cleared_by([]) != board_eligibility.HEAD_MOVED_CLEARER:
        problems.append("no event did not read as a moved head")
    for problem in problems:
        print("::error::verify-board-eligibility: hold resolution: {0}".format(problem))
    if not problems:
        print("[ok] hold resolution: carry, clearing record and actor rules hold")
    return len(problems)


def author_mutation_check():
    """#555: each AUTHOR_MUTATIONS predicate, swapped into
    board_item_marker, must fail at least one in-flight case."""
    failures = 0
    original = board_item_marker.is_loop_marker_author
    for name, replacement in AUTHOR_MUTATIONS:
        board_item_marker.is_loop_marker_author = replacement
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                caught = run_in_flight_cases()
        finally:
            board_item_marker.is_loop_marker_author = original
        if not caught:
            failures += 1
            print("::error::verify-board-eligibility: mutation '{0}' was NOT caught "
                  "by any in-flight case (#555).".format(name))
        else:
            print("[ok] mutation caught ({0}: fails {1} case(s))".format(name, caught))
    return failures


def marker_rule_mutation_check():
    """#580: each MARKER_RULE_MUTATIONS reader, swapped into
    board_item_marker, must fail at least one in-flight case."""
    failures = 0
    original = board_item_marker.last_marker_match
    for name, replacement in MARKER_RULE_MUTATIONS:
        board_item_marker.last_marker_match = replacement
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                caught = run_in_flight_cases()
        finally:
            board_item_marker.last_marker_match = original
        if not caught:
            failures += 1
            print("::error::verify-board-eligibility: mutation '{0}' was NOT caught "
                  "by any in-flight case (#580).".format(name))
        else:
            print("[ok] mutation caught ({0}: fails {1} case(s))".format(name, caught))
    return failures


def main_requires_bot_login():
    """#555: board_eligibility.py's main() exits non-zero, selecting
    nothing, when its stdin payload has no bot_login, or a bare "[bot]"
    (an empty App slug plus the suffix)."""
    script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "board_eligibility.py")
    failures = 0
    for label, extra in (("no bot_login", {}), ("bot_login \"\"", {"bot_login": ""}),
                         ("bot_login \"[bot]\"", {"bot_login": "[bot]"})):
        payload = {"open_issues": [{"number": 1, "author": {"login": "a"},
                                    "authorAssociation": "OWNER", "labels": [],
                                    "state": "OPEN", "createdAt": "2026-01-01T00:00:00Z"}],
                   "labeled_events_by_issue": {}, "comments_by_issue": {},
                   "pr_state_by_number": {}}
        payload.update(extra)
        proc = subprocess.run([sys.executable, script], input=json.dumps(payload),
                              text=True, capture_output=True)
        if proc.returncode == 0 or proc.stdout.strip():
            failures += 1
            print("::error::verify-board-eligibility: board_eligibility.py accepted a payload "
                  "with {0} (exit {1}, stdout {2!r}) (#555).".format(
                      label, proc.returncode, proc.stdout.strip()))
        else:
            print("[ok] board_eligibility.py refuses a payload with {0}".format(label))
    return failures


def run():
    failures = 0

    if not os.path.isdir(FIXTURES_DIR):
        print("::error::verify-board-eligibility: fixtures directory {0} "
              "does not exist.".format(FIXTURES_DIR))
        return 1

    cases_found = {
        os.path.basename(path)
        for path in glob.glob(os.path.join(FIXTURES_DIR, "*"))
        if os.path.isdir(path)
    }
    missing_cases = sorted(set(EXPECTED) - cases_found)
    if missing_cases:
        print("::error::verify-board-eligibility: missing fixture case(s): "
              "{0}".format(", ".join(missing_cases)))
        return 1

    for case, expected in sorted(EXPECTED.items()):
        case_dir = os.path.join(FIXTURES_DIR, case)
        issue_path = os.path.join(case_dir, "issue.json")
        timeline_path = os.path.join(case_dir, "timeline.json")
        if not os.path.isfile(issue_path) or not os.path.isfile(timeline_path):
            failures += 1
            print("::error::verify-board-eligibility: {0} is missing "
                  "issue.json or timeline.json.".format(case_dir))
            continue
        issue = _load(issue_path)
        timeline = _load(timeline_path)
        got = classify_issue(issue, timeline)
        if got != expected:
            failures += 1
            print("::error::verify-board-eligibility: {0}: expected {1!r}, "
                  "got {2!r}.".format(case, expected, got))
        else:
            print("[ok] {0}: classify_issue() == {1!r}".format(case, got))

    if not os.path.isdir(IN_FLIGHT_FIXTURES_DIR):
        print("::error::verify-board-eligibility: fixtures directory {0} "
              "does not exist.".format(IN_FLIGHT_FIXTURES_DIR))
        return 1

    in_flight_cases_found = {
        os.path.basename(path)
        for path in glob.glob(os.path.join(IN_FLIGHT_FIXTURES_DIR, "*"))
        if os.path.isdir(path)
    }
    missing_in_flight_cases = sorted(IN_FLIGHT_CASES - in_flight_cases_found)
    if missing_in_flight_cases:
        print("::error::verify-board-eligibility: missing in-flight fixture "
              "case(s): {0}".format(", ".join(missing_in_flight_cases)))
        return 1

    failures += run_in_flight_cases()

    # #532: the select job's PR-state lookup pass resolves only PRs named
    # by FIX_OR_LATER_STEPS markers. Without awaiting-merge in that set,
    # _awaiting_merge_holds() only ever sees an unknown state and a
    # handed-over item drops off the board forever, even after its PR
    # closes. (Gate 97 also runs the workflow's lookup heredoc itself.)
    if AWAITING_MERGE_STEP not in FIX_OR_LATER_STEPS:
        failures += 1
        print("::error::verify-board-eligibility: AWAITING_MERGE_STEP is not in "
              "FIX_OR_LATER_STEPS -- the select job would never look up an "
              "awaiting-merge marker's PR, so the item could never become "
              "eligible again (#532).")
    else:
        print("[ok] AWAITING_MERGE_STEP is in FIX_OR_LATER_STEPS (select looks up its PR)")

    # specs/093-not-ready-board-release FR-004(a)/FR-013: the handover
    # threshold is spec 093's stated value (3 not-ready outcomes per PR);
    # the workflow asks not_ready_handover_due(), so a drifted value
    # would silently move when a human is reached.
    if (NOT_READY_THRESHOLD != 3 or not_ready_handover_due(2)
            or not not_ready_handover_due(3)):
        failures += 1
        print("::error::verify-board-eligibility: NOT_READY_THRESHOLD is {0}, or "
              "not_ready_handover_due() disagrees with it -- spec 093 FR-004(a) "
              "hands a PR over on its 3rd not-ready outcome.".format(NOT_READY_THRESHOLD))
    else:
        print("[ok] NOT_READY_THRESHOLD == 3 and not_ready_handover_due() agrees")

    failures += hold_resolution_check()
    failures += author_mutation_check()
    failures += marker_rule_mutation_check()
    failures += main_requires_bot_login()

    print("verify-board-eligibility: {0} failure(s).".format(failures))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(run())

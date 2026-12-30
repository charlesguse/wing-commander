#!/usr/bin/env python3
"""The single home for editing the Maintenance backlog issue body
(specs/121-board-backlog-line-items, contracts/backlog-lines.md, FR-024).

edit() fetches the body, applies a pure function, re-fetches just before the write
(a changed body restarts the attempt), writes it, then re-fetches and checks the change survived; a concurrent writer that dropped it makes the
loop re-apply against the fresh body. On exhaustion the body is left as last
fetched -- never a forced write.

    python .github/scripts/board_backlog_edit.py --issue N --op tick-fixed --line-id ID [--detail TEXT]
"""
import argparse
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import board_backlog_lines as bbl  # noqa: E402
import wc_json_lines  # noqa: E402

APPLIED = "applied"
STAND_DOWN = "stand_down"
FAILED = "failed"
TOO_LARGE = "too_large"  # report_text()'s result for a write gh_write refused
# The largest issue body GitHub keeps. A larger PATCH answers 200 and saves
# nothing, so the read-back in edit() reads it as a concurrent writer
# dropping the change, on every attempt (#889, 2026-12-22: the board loop's
# tick for a merged line was lost that way and the loop stood still).
BODY_LIMIT_BYTES = 262144


class BodyTooLarge(RuntimeError):
    """gh_write() refused a body over BODY_LIMIT_BYTES."""


def failure_of(exc):
    """The report_text() result for an edit that ended in `exc`."""
    return TOO_LARGE if isinstance(exc, BodyTooLarge) else FAILED


def edit(issue, apply_fn, verify_fn, *, fetch, write, max_attempts=5):
    """Returns APPLIED, STAND_DOWN (apply_fn returned None) or FAILED."""
    for attempt in range(max_attempts):
        body = fetch(issue)
        if attempt and verify_fn(body):
            return APPLIED  # an earlier write of ours landed; the read-back was stale
        new_body = apply_fn(body)
        if new_body is None:
            return STAND_DOWN
        if new_body == body:
            return APPLIED
        if fetch(issue) != body:
            continue  # a hand edit landed since our fetch; re-apply to it, never overwrite
        write(issue, new_body)
        if verify_fn(fetch(issue)):
            return APPLIED
    return FAILED


def gh_comments(issue):
    """The issue's comments, as the REST API returns them."""
    out = _gh(["api", _issue_path(issue) + "/comments", "--paginate", "--jq",
               '.[] | {created_at, body: (.body // ""), user: {login: .user.login, type: .user.type}}'])
    return wc_json_lines.parse(out)


def newest_marker(comments, line_id, bot_login=None):
    """The newest loop marker for `line_id` in `comments`, or None. Without
    a `bot_login` it is the one Bot account whose comments carry a board
    item marker; with several, ValueError (a person passes --bot-login).
    An issue no comment of which carries a board item marker has nothing to
    protect, so its lines have no marker (None): a session's plain claim is
    released. A marker no Bot account posted cannot be told from the
    loop's, so it is ValueError too, never "no marker" (round 2). With a
    `bot_login` that posted no marker while markers are on the issue, the
    login is taken for a typo and it is ValueError, never "no marker",
    which would release a live claim (round 4)."""
    import board_item_marker as bim
    if bot_login:
        marked = [c for c in comments or [] if bim.MARKER_OPEN_RE.search(c.get("body") or "")]
        if marked and not any((c.get("user") or {}).get("login") == bot_login for c in marked):
            raise ValueError("board item markers are on the issue but none was posted by {0}; "
                             "check --bot-login".format(bot_login))
    if not bot_login:
        bot_login = bbl.loop_bot_login(comments)
    if not bot_login:
        if any(bim.MARKER_OPEN_RE.search(c.get("body") or "") for c in comments or []):
            raise ValueError("a board item marker is on the issue but no bot account posted it, "
                             "so the loop's claim cannot be told from a session's; pass --bot-login")
        return None
    return bbl._line_markers(comments, bot_login).get(line_id)


def _restore_args(spec):
    option, answer = (str(spec).split(" ") + ["", "0"])[:2]
    return option, int(answer) if answer.isdigit() else 0


def _operations(op, line_id, detail, url="", marker=None, not_proven="", proof_url=""):
    """(apply_fn, verify_fn) for a named CLI operation. `marker` is the
    line's newest loop marker, read by `release` (FR-015). `not_proven` and
    `proof_url` go with `tick-fixed`: a proof outcome already known is written
    with the tick, because a ticked line is never looked at again and a
    separate note that failed would leave it reading as proven (FR-011)."""
    def tick_fixed(body):
        ticked = bbl.tick(body, line_id, "fixed", detail)
        if ticked is None or not not_proven:
            return ticked
        return bbl.note_proof(ticked, line_id, not_proven, proof_url)

    def release(body):
        if released(body):
            return body
        # `marker` may be a callable, re-read on every attempt so a loop claim
        # made after the first read is never judged against a stale marker.
        line = bbl.find_line(body, line_id)
        if line is not None and line["state"] == "in-progress" and not line["checked"]:
            current = marker() if callable(marker) else marker
        else:
            current = None  # only an in-progress line is judged by its marker
        if not bbl.release_allowed(line, current):
            return None
        return bbl.clear_note(body, line_id, ("held", "in-progress"))

    def recover_release(body):
        # The decision (decide_line_item()'s `recover`) already weighed the
        # marker and the closed PR; this only clears the claim or hold.
        return body if released(body) else bbl.clear_note(body, line_id, ("held", "in-progress"))

    def state_of(body):
        hits = [line for line in bbl.parse_lines(body) if line["id"] == line_id]
        return hits[0] if len(hits) == 1 else None

    def released(body):
        return not any(line["id"] == line_id for line in bbl.parse_lines(body))

    table = {
        "claim": (lambda b: bbl.claim(b, line_id, detail), "in-progress", False),
        "progress": (lambda b: bbl.annotate(b, line_id, "in-progress", detail), "in-progress", False),
        "hold": (lambda b: bbl.annotate(b, line_id, "held", detail), "held", False),
        "route-proposal": (lambda b: bbl.annotate(b, line_id, "proposal", detail), "proposal", False),
        "tick-evidence": (lambda b: bbl.tick(b, line_id, "evidence", detail), "evidence", True),
        "tick-fixed": (tick_fixed, "fixed", True),
        "note-proof": (lambda b: bbl.note_proof(b, line_id, detail, url), "fixed", True),
        "release": (release, None, False),
        "recover-release": (recover_release, None, False),
        # One-decision route (specs/149): `ask` takes the line's text in
        # --detail and the question comment id in --url; `answer` takes
        # "<option> <answer comment id>"; `restore` takes the line's text in
        # --detail and "<option> <answer id>" in --url.
        "ask": (lambda b: bbl.ask(b, line_id, detail, url), "asked", False),
        "answer": (lambda b: bbl.annotate(b, line_id, "answered", detail), "answered", False),
        # `ask-claimed`: the route asks about a line the loop already claimed
        # (--detail: the question comment id); the id is kept.
        "ask-claimed": (lambda b: bbl.annotate(b, line_id, "asked", detail), "asked", False),
        "restore": (lambda b: bbl.restore_answered(b, line_id, detail, *_restore_args(url)),
                    "answered", False),
    }
    if op not in table:
        raise SystemExit("unknown --op {0!r}".format(op))
    apply_fn, state, checked = table[op]

    def verify(body):
        if op in ("release", "recover-release"):
            # Releasing removes the id with its annotation, so a released
            # line is one no line carries any more; a release run again, or
            # on a line already released, changes nothing (#1135).
            if op == "release":
                # A held line that carries an answer keeps its id: release
                # restores `answered` (FR-005d), which is its landed form.
                line = state_of(body)
                if line is not None and line["state"] == "answered" and not line["checked"]:
                    return True
            return released(body)
        line = state_of(body)
        if line is None or line["state"] != state or line["checked"] != checked:
            return False
        if op in ("progress", "hold") and bbl.ANSWERED_DETAIL_RE.match(line["detail"] or ""):
            # The answered carry is a prefix; the caller's note follows it.
            return (line["detail"] or "").endswith(bbl._sanitise(detail))
        if op == "ask":
            return (line["detail"] or "") == bbl._sanitise(url)
        if op in ("answer", "ask-claimed"):
            return (line["detail"] or "") == bbl._sanitise(detail)
        if op in ("progress", "hold", "route-proposal", "tick-evidence"):
            return (line["detail"] or "") == bbl._sanitise(detail)
        if op == "tick-fixed":
            return (line["detail"] or "") == bbl.fixed_detail(bbl._sanitise(detail), not_proven)
        if op == "note-proof":
            # Only the note is ours to check; the `by #PR` part is kept.
            reason = bbl._sanitise(detail)
            note = (line["detail"] or "").partition("not-proven: ")
            return (note[2] == reason) if reason else not note[1]
        return True

    return apply_fn, verify


def _gh(args, stdin=None):
    proc = subprocess.run(
        ["gh"] + args,
        input=stdin,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    if proc.returncode != 0:
        raise RuntimeError("gh {0} failed: {1}".format(" ".join(args[:2]), proc.stderr.strip()))
    return proc.stdout


def _issue_path(issue):
    """The REST path of the issue. `gh issue view/edit/comment` go through
    GraphQL, which cloud sessions are refused (`HTTP 403: GitHub GraphQL is
    not available`), so every call here is `gh api` REST. `{owner}/{repo}`
    is gh's own placeholder for the current checkout's repository."""
    repo = os.environ.get("GITHUB_REPOSITORY") or "{owner}/{repo}"
    return "repos/{0}/issues/{1}".format(repo, issue)


def gh_fetch(issue):
    out = _gh(["api", _issue_path(issue), "--jq", '.body // ""'])
    # --jq appends exactly one newline; strip only that one.
    return out[:-1] if out.endswith("\n") else out


def gh_write(issue, body):
    size = len(body.encode("utf-8"))
    if size > BODY_LIMIT_BYTES:
        raise BodyTooLarge("the body of #{0} would be {1} bytes, over the {2} GitHub keeps, and GitHub drops "
                           "such a write without an error -- move finished lines to an archive issue "
                           "first".format(issue, size, BODY_LIMIT_BYTES))
    _gh(["api", "-X", "PATCH", _issue_path(issue), "--input", "-"],
        stdin=json.dumps({"body": body}))


def gh_comment(issue, body):
    _gh(["api", "-X", "POST", _issue_path(issue) + "/comments", "--input", "-"],
        stdin=json.dumps({"body": body}))


def report_text(op, line_id, result):
    """The backlog-issue comment for an edit that did not land: a stand-down
    (FR-016: the line is ticked, gone, or its id no longer names one line)
    or exhausted retries (FR-015). None for an applied edit."""
    if result == STAND_DOWN:
        return ("Board loop: standing down from backlog line `{0}` ({1}) -- the line is "
                "ticked, deleted, or its id no longer names exactly one line. Nothing was "
                "written back; any open fix PR is left for a maintainer.".format(line_id, op))
    if result == FAILED:
        return ("Board loop: could not apply `{0}` to backlog line `{1}` -- concurrent edits "
                "kept dropping it, so the body was left as it is. A maintainer should check "
                "the line.".format(op, line_id))
    if result == TOO_LARGE:
        return ("Board loop: could not apply `{0}` to backlog line `{1}` -- the issue body would pass "
                "the {2} bytes GitHub keeps, so nothing was written. A maintainer should move finished "
                "lines to an archive issue.".format(op, line_id, BODY_LIMIT_BYTES))
    return None


def report(issue, op, line_id, result, comment=None):
    """Posts report_text() on the backlog issue; never raises (the caller
    already fails on the result itself). A size refusal is reported once per op
    and line, since the hourly run retries it."""
    text = report_text(op, line_id, result)
    if text is None:
        return
    if result == TOO_LARGE:
        try:
            if any((c.get("body") or "").strip() == text for c in gh_comments(issue)):
                return
        except (RuntimeError, OSError, ValueError):
            pass  # unreadable comments: a repeated report beats a lost one
    try:
        (comment or gh_comment)(issue, text)
    except (RuntimeError, OSError) as exc:
        print("::warning::board_backlog_edit: could not report on #{0}: {1}".format(issue, exc),
              file=sys.stderr)


def report_refusal(issue, op, line_id, exc):
    """FR-015's report for an edit that ended in `exc`, when that was
    gh_write()'s size refusal. A claim is left out: it mints a new id every
    run, and select-line.sh ends that run red. A `progress` is not: the fix
    job only warns when it cannot put its PR on the line."""
    if failure_of(exc) != TOO_LARGE or op == "claim":
        return
    report(issue, op, line_id, TOO_LARGE)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--issue", type=int, required=True)
    parser.add_argument("--op", required=True)
    parser.add_argument("--line-id", required=True)
    parser.add_argument("--detail", default="")
    parser.add_argument("--url", default="")
    parser.add_argument("--bot-login", default=os.environ.get("BOT_LOGIN", ""),
                        help="with --op release: the loop's bot login, to read the line's newest marker")
    parser.add_argument("--report-text", default=None, metavar="RESULT",
                        help="print report_text() for RESULT (stand_down or failed) and edit nothing")
    args = parser.parse_args()
    if args.report_text is not None:
        print(report_text(args.op, args.line_id, args.report_text) or "")
        return
    marker = None
    if args.op == "release":
        def marker():
            return newest_marker(gh_comments(args.issue), args.line_id, args.bot_login)
    apply_fn, verify = _operations(args.op, args.line_id, args.detail, args.url, marker)
    try:
        result = edit(args.issue, apply_fn, verify, fetch=gh_fetch, write=gh_write)
    except (RuntimeError, ValueError, OSError) as exc:
        print("::error::board_backlog_edit: {0} failed, nothing was written -- {1}".format(args.op, exc),
              file=sys.stderr)
        report_refusal(args.issue, args.op, args.line_id, exc)
        sys.exit(1)
    report(args.issue, args.op, args.line_id, result)
    print(result)
    sys.exit(1 if result == FAILED else 0)


if __name__ == "__main__":
    main()

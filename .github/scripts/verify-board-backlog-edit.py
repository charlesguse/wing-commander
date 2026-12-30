#!/usr/bin/env python3
"""Gate — board_backlog_edit.edit() never loses a concurrent writer's change
and never forces a write (specs/121-board-backlog-line-items, SC-003, FR-024),
and no other script or workflow edits the backlog issue body.

    python3 .github/scripts/verify-board-backlog-edit.py
    python3 .github/scripts/verify-board-backlog-edit.py --self-test
"""
import glob
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import board_backlog_edit as bbe  # noqa: E402

FIXTURES = os.path.join(HERE, "tests", "board-backlog-edit", "*.json")


def run_case(case, max_attempts=5):
    store = {"body": case["initial"]}
    pending = list(case.get("after_write", []))
    writes = []

    stale = {"left": 1 if case.get("stale_read_after_write") else 0, "body": case["initial"]}

    hand = {"body": case.get("hand_edit_after_first_fetch"), "fetches": 0}

    def fetch(_issue):
        hand["fetches"] += 1
        if hand["fetches"] == 2 and hand["body"] is not None:
            store["body"] = hand["body"]  # saved between our fetch and our write
        if writes and stale["left"]:
            stale["left"] -= 1
            return stale["body"]
        return store["body"]

    def write(_issue, body):
        writes.append(body)
        store["body"] = body
        if pending:
            store["body"] = pending.pop(0)

    # `marker`: the line's newest loop marker, which `release` reads (FR-015).
    apply_fn, verify = bbe._operations(case["op"], case["line_id"], case.get("detail", ""),
                                       marker=case.get("marker"))
    result = bbe.edit(1, apply_fn, verify, fetch=fetch, write=write, max_attempts=max_attempts)
    errors = []
    if result != case["expect"]:
        errors.append("result {0!r} != {1!r}".format(result, case["expect"]))
    if "expect_writes" in case and len(writes) != case["expect_writes"]:
        errors.append("{0} writes != {1}".format(len(writes), case["expect_writes"]))
    for needle in case.get("final_contains", []):
        if needle not in store["body"]:
            errors.append("final body lost {0!r}".format(needle))
    if case.get("final_equals_initial") and store["body"] != case["initial"]:
        errors.append("body changed")
    if "final_equals" in case and store["body"] != case["final_equals"]:
        errors.append("final body {0!r}".format(store["body"]))
    return "; ".join(errors) or None


EDIT_RE = re.compile(
    r"gh\s+issue\s+edit\b[^\n]*--body"
    r"|gh\s+api\b[^\n]*(?:-X|--method)[\s=]+PATCH"
    r"|gh\s+api\b[^\n]*PATCH", re.I)
BACKLOG_RE = re.compile(r"backlog", re.I)


def statements(text):
    """(line number, joined text) per statement: backslash-continued lines
    are joined so a multi-line `gh issue edit ... \\ --body-file` is one."""
    out, buf, start = [], [], 1
    for number, line in enumerate(text.split("\n"), 1):
        if not buf:
            start = number
        if line.rstrip().endswith("\\"):
            buf.append(line.rstrip()[:-1])
            continue
        buf.append(line)
        out.append((start, " ".join(buf)))
        buf = []
    if buf:
        out.append((start, " ".join(buf)))
    return out


def single_home_violations(root):
    """Files other than board_backlog_edit.py that edit an issue body in a
    statement that names the maintenance backlog (a continued line counts as
    one statement; `gh api ... PATCH` and `--body-file` forms included)."""
    hits = []
    for pattern in ("scripts/*.py", "scripts/*.sh", "workflows/*.yml", "actions/**/*.yml", "actions/**/*.sh"):
        for path in glob.glob(os.path.join(root, pattern), recursive=True):
            if os.path.basename(path) in ("board_backlog_edit.py", "verify-board-backlog-edit.py"):
                continue
            with open(path, encoding="utf-8") as fh:
                text = fh.read()
            for number, stmt in statements(text):
                if EDIT_RE.search(stmt) and BACKLOG_RE.search(stmt):
                    hits.append("{0}:{1}".format(os.path.relpath(path, root), number))
    return hits


def rest_only_errors():
    """gh_fetch/gh_write/gh_comment go through `gh api` REST: `gh issue
    view/edit/comment` need GraphQL, which cloud sessions are refused (#889).
    The body round-trips through the JSON each call sends and reads."""
    calls, errors = [], []
    saved = bbe._gh

    def fake(args, stdin=None):
        calls.append((list(args), stdin))
        return "line one\nline two\n\n"

    bbe._gh = fake
    try:
        got = bbe.gh_fetch(889)
        bbe.gh_write(889, "new\nbody")
        bbe.gh_comment(889, "a note")
    finally:
        bbe._gh = saved
    for args, _stdin in calls:
        if args[:1] != ["api"] or not any(a.endswith("/issues/889") or a.endswith("/issues/889/comments") for a in args):
            errors.append("not a REST issue call: gh {0}".format(" ".join(args)))
    if got != "line one\nline two\n":
        errors.append("gh_fetch returned {0!r}".format(got))
    sent = []
    for _args, stdin in calls[1:]:
        try:
            sent.append(json.loads(stdin or ""))
        except ValueError:
            sent.append(stdin)
    if sent != [{"body": "new\nbody"}, {"body": "a note"}]:
        errors.append("write/comment sent {0!r}".format(sent))
    return errors


def gh_encoding_errors():
    """_gh() decodes gh's output as UTF-8 on every machine: without an
    explicit encoding, text=True uses the locale's (cp1252 on Windows) and
    a non-ASCII backlog body is read back garbled or fails to decode."""
    seen = {}
    saved = bbe.subprocess.run

    class Done:
        returncode = 0
        stdout = "café\n"
        stderr = ""

    def fake(cmd, **kw):
        seen.update(kw)
        return Done()

    bbe.subprocess.run = fake
    try:
        out = bbe._gh(["api", "x"], stdin="y")
    finally:
        bbe.subprocess.run = saved
    errors = []
    if seen.get("encoding") != "utf-8":
        errors.append("_gh() ran gh with encoding={0!r}, not 'utf-8'".format(seen.get("encoding")))
    if out != "café\n":
        errors.append("_gh() returned {0!r}".format(out))
    return errors


def body_limit_errors():
    """#889, 2026-12-22: GitHub answers 200 to a body over its limit and
    saves nothing, so edit() read the loss as a concurrent writer's. A write
    over the limit is refused before it is sent, naming the size, and the
    CLI ends 1 with that reason; a body at the limit is sent. Bytes count,
    not characters."""
    import contextlib
    import io
    errors, calls = [], []
    limit = bbe.BODY_LIMIT_BYTES
    saved = (bbe._gh, bbe.gh_fetch, bbe.gh_comment, sys.argv, bbe.gh_comments, sys.stdin)
    posted = []
    bbe._gh = lambda args, stdin=None: calls.append(stdin) or ""
    try:
        for name, body, sent in (("a body at the limit", "x" * limit, True),
                                 ("a body one byte over", "x" * (limit + 1), False),
                                 ("two-byte characters over the limit", "\u00e9" * (limit // 2 + 1), False)):
            del calls[:]
            try:
                bbe.gh_write(889, body)
                refused = ""
            except RuntimeError as exc:
                refused = str(exc)
            if bool(calls) != sent or bool(refused) == sent:
                errors.append("{0}: sent {1}, refused {2!r}".format(name, bool(calls), refused))
            if refused and (str(len(body.encode("utf-8"))) not in refused or "#889" not in refused):
                errors.append("{0}: the refusal names neither the issue nor the size: {1!r}".format(name, refused))
        del calls[:]
        head = "- [ ] a [wc:bl-1 in-progress]\n"
        bbe.gh_fetch = lambda _issue: head + "x" * (limit - len(head))
        bbe.gh_comment = lambda _issue, comment: posted.append(comment)
        bbe.gh_comments = lambda _issue: [{"body": text} for text in posted]
        sys.argv = ["board_backlog_edit.py", "--issue", "889", "--op", "tick-fixed", "--line-id", "bl-1",
                    "--detail", "by #7 decided: merged"]
        out, code = io.StringIO(), 0
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(out):
            try:
                bbe.main()
            except SystemExit as exc:
                code = exc.code or 0
        if code != 1 or calls or "::error::" not in out.getvalue() or str(limit) not in out.getvalue():
            errors.append("a tick past the limit: exit {0}, {1} write(s), said {2!r}".format(
                code, len(calls), out.getvalue()))
        # FR-015: the refusal is reported on the issue with its own reason, by
        # both CLIs and by a hold, and a retried op reports it once.
        import board_backlog_lines as bbl
        import board_item_marker as bim
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            for op, line_id in (("tick-fixed", "bl-1"), ("tick-evidence", "bl-1"), ("progress", "bl-1"),
                                ("claim", "bl-2")):
                sys.argv = ["board_backlog_lines.py"]
                sys.stdin = io.StringIO(json.dumps({
                    "op": op, "issue": 889, "line_id": line_id, "detail": "b" if op == "claim" else "by #7 decided: merged"}))
                if op == "claim":
                    bbe.gh_fetch = lambda _issue: "- [ ] b\n" + "x" * (limit - 8)
                try:
                    bbl.main()
                    errors.append("{0} past the limit through board_backlog_lines ended 0".format(op))
                except SystemExit as exc:
                    if exc.code != 1:
                        errors.append("{0} past the limit ended {1}".format(op, exc.code))
            bbe.gh_fetch = lambda _issue: head + "x" * (limit - len(head))
            # Twice: the next hourly run resumes the line and meets the same refusal.
            bim._hold_line(889, "bl-1", "a reason long enough to grow the line")
            bim._hold_line(889, "bl-1", "a reason long enough to grow the line")
            import board_duplicate_disposition as bdd
            for _run in range(2):
                bdd.route_line(889, "bl-1", 123456789, "u", "r", repository="o/r")
        ops = [text.split("`")[1] for text in posted]
        if ops != ["tick-fixed", "tick-evidence", "progress", "hold", "route-proposal"] or any(
                "concurrent" in text or str(limit) not in text for text in posted):
            errors.append("refused writes were reported as {0!r}".format(posted))
    finally:
        bbe._gh, bbe.gh_fetch, bbe.gh_comment, sys.argv, bbe.gh_comments, sys.stdin = saved
    return errors


def release_cli_errors():
    """specs/139 FR-015 through the CLI (`--op release`), with gh stubbed:
    an issue no board item marker is on releases a session's in-progress
    line (exit 0; the round-3 review of #1517 found it exited 1); a marker
    no Bot posted, or markers from two Bots, refuse with exit 1 and write
    nothing (round 2); a qualifying loop marker refuses the release."""
    import contextlib
    import io
    import board_item_marker as bim
    line = "- [ ] a [wc:bl-1 in-progress]\n- [ ] b"

    def marker(login, kind, step="review"):
        return {"created_at": "2026-01-01T00:00:00Z", "user": {"login": login, "type": kind},
                "body": bim.write_marker(step, 0, 7, None, None, line="bl-1")}

    cases = [
        ("no marker on the issue", [], 0, "- [ ] a\n- [ ] b"),
        ("a marker no bot posted", [marker("someone", "User")], 1, line),
        ("markers from two bots", [marker("a[bot]", "Bot"), marker("b[bot]", "Bot")], 1, line),
        ("a qualifying loop marker", [marker("bot[bot]", "Bot")], 0, line),
        ("a let-go loop marker", [marker("bot[bot]", "Bot", "recovered")], 0, "- [ ] a\n- [ ] b"),
        # The round-4 review of #1517: a mistyped --bot-login that posted no
        # marker must not read a live claim as unmarked and release it.
        ("a wrong --bot-login", [marker("bot[bot]", "Bot")], 1, line, ["--bot-login", "typo[bot]"]),
        ("the right --bot-login", [marker("bot[bot]", "Bot")], 0, line, ["--bot-login", "bot[bot]"]),
        ("the right --bot-login, let go", [marker("bot[bot]", "Bot", "recovered")], 0,
         "- [ ] a\n- [ ] b", ["--bot-login", "bot[bot]"]),
    ]
    errors = []
    saved = (bbe.gh_fetch, bbe.gh_write, bbe.gh_comment, bbe.gh_comments, sys.argv)
    saved_login = os.environ.pop("BOT_LOGIN", None)
    try:
        for name, comments, want_code, want_body, *extra in cases:
            store = {"body": line}
            bbe.gh_fetch = lambda _issue: store["body"]
            bbe.gh_write = lambda _issue, body: store.__setitem__("body", body)
            bbe.gh_comment = lambda _issue, _body: None
            bbe.gh_comments = lambda _issue, c=comments: list(c)
            sys.argv = (["board_backlog_edit.py", "--issue", "889", "--op", "release", "--line-id", "bl-1"]
                        + (extra[0] if extra else []))
            code = 0
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                try:
                    bbe.main()
                except SystemExit as exc:
                    code = exc.code or 0
            if code != want_code or store["body"] != want_body:
                errors.append("release with {0}: exit {1}, body {2!r}; want exit {3}, body {4!r}".format(
                    name, code, store["body"], want_code, want_body))
    finally:
        bbe.gh_fetch, bbe.gh_write, bbe.gh_comment, bbe.gh_comments, sys.argv = saved
        if saved_login is not None:
            os.environ["BOT_LOGIN"] = saved_login
    return errors


def run():
    failures = 0
    for error in release_cli_errors():
        failures += 1
        print("::error::verify-board-backlog-edit: {0}".format(error))
    for error in rest_only_errors() + gh_encoding_errors() + body_limit_errors():
        failures += 1
        print("::error::verify-board-backlog-edit: {0}".format(error))
    for path in sorted(glob.glob(FIXTURES)):
        with open(path, encoding="utf-8") as fh:
            error = run_case(json.load(fh))
        if error:
            failures += 1
            print("::error::verify-board-backlog-edit: {0}: {1}".format(os.path.basename(path), error))
        else:
            print("[ok] {0}".format(os.path.basename(path)))
    for hit in single_home_violations(os.path.dirname(HERE)):
        failures += 1
        print("::error::verify-board-backlog-edit: {0} edits the backlog body outside board_backlog_edit.py (FR-024)".format(hit))
    return failures


def self_test():
    """A forced-write retry loop (ignoring verify) must fail the exhaustion case."""
    case = json.load(open(os.path.join(HERE, "tests", "board-backlog-edit", "concurrent-append.json"), encoding="utf-8"))
    original = bbe._operations

    def lax(op, line_id, detail, *rest, **kw):
        apply_fn, _verify = original(op, line_id, detail, *rest, **kw)
        return apply_fn, lambda _body: True

    bbe._operations = lax
    try:
        error = run_case(case)
    finally:
        bbe._operations = original
    if error is None:
        print("::error::verify-board-backlog-edit --self-test: a verify-less editor kept the concurrent writer's change")
        return 1
    return 0


def main(argv):
    if argv == ["--self-test"]:
        return self_test()
    if argv:
        sys.exit("takes --self-test or nothing.")
    failures = run()
    print("verify-board-backlog-edit: {0} failure(s).".format(failures))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

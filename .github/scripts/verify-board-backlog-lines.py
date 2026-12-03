#!/usr/bin/env python3
"""Gate — board_backlog_lines.py parses, selects and annotates Maintenance
backlog lines exactly as the fixtures under
.github/scripts/tests/board-backlog-lines/ say (specs/121-board-backlog-line-items,
FR-019).

    python3 .github/scripts/verify-board-backlog-lines.py
    python3 .github/scripts/verify-board-backlog-lines.py --self-test
"""
import glob
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import board_backlog_lines as bbl  # noqa: E402

FIXTURES = os.path.join(HERE, "tests", "board-backlog-lines", "*.json")
LINE_ENV = "BOARD_LINE_ID"  # board_item_marker.LINE_ENV

OPS = {
    "claim": bbl.claim,
    "annotate": bbl.annotate,
    "tick": bbl.tick,
    "clear": bbl.clear_note,
    "note_proof": bbl.note_proof,
}


def _subset(expected, actual):
    if isinstance(expected, dict):
        return isinstance(actual, dict) and all(
            key in actual and _subset(value, actual[key]) for key, value in expected.items())
    if isinstance(expected, list):
        return (isinstance(actual, list) and len(expected) == len(actual)
                and all(_subset(e, a) for e, a in zip(expected, actual)))
    return expected == actual


def run_case(case):
    """Returns an error string or None."""
    op = case["op"]
    body = case.get("body", "")
    if op == "parse":
        actual = bbl.parse_lines(body)
        return None if _subset(case["expect"], actual) else "parse: got {0!r}".format(actual)
    if op == "select":
        actual = bbl.select_line(body)
        return None if _subset(case["expect"], actual) else "select: got {0!r}".format(actual)
    if op == "tick_record":
        # FR-017: the ticked line carries `by #PR decided: ... (link)`.
        actual = bbl.tick_record(case["pr"], case.get("decided", "merged"), case.get("url", ""))
        if actual != case["expect"]:
            return "tick_record: got {0!r}".format(actual)
        ticked = bbl.tick(case["body"], case["line_id"], "fixed", actual)
        line = bbl.parse_lines(ticked)[0] if ticked else None
        if line is None or line["detail"] != case["expect"]:
            return "tick_record: ticked line detail {0!r}".format(line and line["detail"])
        return None
    if op == "resolve":
        actual = list(bbl.resolve_backlog(case["issues"], case["bot"], case.get("maintainers", ())))
        return None if actual == case["expect"] else "resolve: got {0!r}".format(actual)
    if op == "gate":
        actual = list(bbl.selection_gate(case["env"]))
        return None if actual == case["expect"] else "gate: got {0!r}".format(actual)
    if op == "title":
        actual = bbl.title_for(case["text"])
        if len(actual) > 200 or ("max_len" in case and len(actual) > case["max_len"]):
            return "title too long: {0}".format(len(actual))
        if case.get("no_closing") and bbl.closing_keyword_hits(actual, "", []):
            return "title carries a closing keyword: {0!r}".format(actual)
        return None if actual.startswith(case["expect_prefix"]) else "title: got {0!r}".format(actual)
    if op == "branch":
        actual = bbl.branch_for(case["issue"], case["line_id"])
        return None if actual == case["expect"] else "branch: got {0!r}".format(actual)
    if op == "closing":
        actual = bbl.closing_keyword_hits(case["title"], case["body"], case["commits"])
        return None if bool(actual) == case["expect_hit"] else "closing: got {0!r}".format(actual)
    if op == "render":
        actual = bbl.render_line_text_for_body(case["text"])
        return None if not bbl.closing_keyword_hits("", actual, []) else "render: keyword survived {0!r}".format(actual)
    if op == "marker":
        import board_item_marker as bim
        text = bim.write_marker("fix", 1, None, case["branch"], "abc", line=case.get("line"))
        comments = [{"created_at": "2026-01-01T00:00:00Z", "body": text,
                     "user": {"login": case["bot"], "type": "Bot"}}]
        found = bim.find_latest_marker(comments, case["bot"])
        read_back = found[1].get("line") if found else None
        issue_path = bim.read_marker(comments, case["bot"])
        if read_back != case.get("line"):
            return "marker: line round trip got {0!r}".format(read_back)
        if (issue_path is None) != case["issue_path_ignores"]:
            return "marker: issue path read {0!r}".format(issue_path)
        matching = bim.find_latest_marker_matching(comments, case["bot"], lambda m: True)
        if (matching is None) != case["issue_path_ignores"]:
            return "marker: matching reader read {0!r}".format(matching)
        return None
    if op == "context":
        fn = getattr(bbl, "line_context", None)
        # The run list is this repository's ($GITHUB_REPOSITORY) alone: a
        # case names it, or runs with none (never CI's own value).
        saved = os.environ.pop("GITHUB_REPOSITORY", None)
        if case.get("repository"):
            os.environ["GITHUB_REPOSITORY"] = case["repository"]
        try:
            body = body.replace("{PAD}", "x" * case.get("pad", 0))
            actual = fn(body, case["issue"], case["line_id"]) if fn else "<no line_context()>"
        finally:
            os.environ.pop("GITHUB_REPOSITORY", None)
            if saved is not None:
                os.environ["GITHUB_REPOSITORY"] = saved
        if case.get("expect_none"):
            return None if actual is None else "context: expected None, got {0!r}".format(actual)
        errors = ["context lacks {0!r}".format(n) for n in case["contains"] if n not in (actual or "")]
        errors += ["context carries {0!r}".format(n) for n in case.get("absent", []) if n in (actual or "")]
        if "cited_run" in case or "unfenced_absent" in case:
            # FR-012: triage's evidence read sees the line's run; FR-008:
            # none of the line's prose leaves the fence for it.
            import board_triage
            cited = case.get("cited_run")
            if cited:
                got = board_triage.find_cited_run(actual or "", cited["repository"])
                if got != cited["expect"]:
                    errors.append("triage's find_cited_run() read {0!r} from the line context, "
                                  "want {1!r}".format(got, cited["expect"]))
            unfenced = board_triage._unquoted_unfenced(actual or "")
            errors += ["line prose {0!r} is outside the fence".format(n)
                       for n in case.get("unfenced_absent", []) if n in unfenced]
        return "; ".join(errors) or None
    if op == "pr-ref":
        return run_pr_ref(case)
    if op == "pre-push":
        return run_pre_push(case)
    if op == "keyword-hold":
        return run_keyword_hold(case)
    if op == "release-attempt":
        return run_release_attempt(case)
    if op == "route-line":
        return run_route_line(case)
    if op == "line-item":
        return run_line_item(case)
    if op == "stall":
        return run_stall(case)
    if op == "line-readers":
        return run_line_readers(case)
    if op == "chain":
        for number, step in enumerate(case["steps"]):
            new_body = OPS[step["op"]](body, *step["args"])
            if new_body != case["expect_after"][number]:
                return "step {0} ({1}): got {2!r}".format(number, step["op"], new_body)
            if new_body is not None:
                body = new_body
        return None
    return "unknown op {0!r}".format(op)


class _Env:
    """Sets BOARD_LINE_ID (board_item_marker.LINE_ENV) for one case."""

    def __init__(self, line_id):
        self.line_id = line_id

    def __enter__(self):
        self.saved = os.environ.get(LINE_ENV)
        if self.line_id is None:
            os.environ.pop(LINE_ENV, None)
        else:
            os.environ[LINE_ENV] = self.line_id

    def __exit__(self, *exc):
        if self.saved is None:
            os.environ.pop(LINE_ENV, None)
        else:
            os.environ[LINE_ENV] = self.saved


def run_stall(case):
    """The stall rule under BOARD_LINE_ID (specs/121 FR-014/FR-016/FR-017):
    a line is held by its annotation, the backlog issue is never labelled,
    and a line that is gone stands down with a report on the backlog."""
    import board_backlog_edit as bbe
    import board_item_marker as bim
    store = {"body": case["body"]}
    labelled, comments = [], []
    saved = (bbe.gh_fetch, bbe.gh_write, getattr(bbe, "gh_comment", None))
    bbe.gh_fetch = lambda _issue: store["body"]
    bbe.gh_write = lambda _issue, body: store.__setitem__("body", body)
    bbe.gh_comment = lambda issue, body: comments.append(body)

    class _Proc:
        returncode = 0

    def run_label(cmd, **_kw):
        labelled.append(cmd)
        return _Proc()

    # A per-run file, never a fixed path: the gate and its --self-test run
    # in parallel under run-local-gates.py --jobs, and a shared path let one
    # truncate the other's summary mid-case.
    import tempfile
    fd, summary = tempfile.mkstemp(prefix="bbl-stall-summary-", suffix=".txt")
    os.close(fd)
    saved_summary = os.environ.get("GITHUB_STEP_SUMMARY")
    os.environ["GITHUB_STEP_SUMMARY"] = summary
    saved_repo = os.environ.get("GITHUB_REPOSITORY")
    os.environ["GITHUB_REPOSITORY"] = "o/r"
    open(summary, "w").close()
    import contextlib
    import io
    try:
        with _Env(case.get("line_id")), contextlib.redirect_stderr(io.StringIO()):
            ok = bim.add_stalled_label(889, "board:stalled", run=run_label)
            if ok:
                bim.record_stall_summary(889, case.get("from_step", "fix (gate suite red)"))
            marker = bim.write_marker("stalled", 0, None, None, None)
    finally:
        bbe.gh_fetch, bbe.gh_write, bbe.gh_comment = saved
        for key, value in (("GITHUB_STEP_SUMMARY", saved_summary), ("GITHUB_REPOSITORY", saved_repo)):
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
    errors = []
    if ok != case["expect_ok"]:
        errors.append("add_stalled_label returned {0!r}".format(ok))
    if bool(labelled) != case["expect_labelled"]:
        errors.append("labelled the issue: {0!r}".format(labelled))
    if "expect_body" in case and store["body"] != case["expect_body"]:
        errors.append("body {0!r}".format(store["body"]))
    if bool(comments) != case.get("expect_report", False):
        errors.append("backlog report {0!r}".format(comments))
    line_key = '"line": "{0}"'.format(case["line_id"]) if case.get("line_id") else '"line"'
    if (line_key in marker) != bool(case.get("line_id")):
        errors.append("marker line key: {0!r}".format(marker))
    with open(summary, encoding="utf-8") as fh:
        text = fh.read()
    os.unlink(summary)
    for needle in case.get("summary_contains", []):
        if needle not in text:
            errors.append("summary lacks {0!r}: {1!r}".format(needle, text))
    return "; ".join(errors) or None


def run_pr_ref(case):
    """FR-017/FR-021: a line-born PR's body names its line by the
    non-closing reference; an issue-born `Fixes #N` body names none."""
    fn = getattr(bbl, "pr_line", None)
    if fn is None:
        return "no pr_line()"
    errors = []
    got = fn(case["pr_body"])
    want = tuple(case["expect"]) if case["expect"] else None
    if got != want:
        errors.append("pr_line: got {0!r}, want {1!r}".format(got, want))
    if "text" in case:
        body = bbl.pr_body(889, "bl-0a1b2c3d", case["text"], "fix/889-bl-0a1b2c3d", "abc")
        if bbl.closing_keyword_hits("", body, []):
            errors.append("pr_body carries a closing keyword: {0!r}".format(body))
        if bbl.pr_line(body) != (889, "bl-0a1b2c3d"):
            errors.append("pr_body does not name its line: {0!r}".format(body))
    # #889: an issue-born PR names its issue by the non-closing `Board item:
    # #N` reference (an older PR's `Fixes #N` is still read), and neither its
    # title nor its body closes an issue at the merge, so prove runs on an
    # open issue instead of standing down on one GitHub just closed.
    if "expect_issue" in case:
        issue_fn = getattr(bbl, "pr_issue", None)
        if issue_fn is None:
            errors.append("no pr_issue()")
        elif issue_fn(case["pr_body"]) != case["expect_issue"]:
            errors.append("pr_issue: got {0!r}, want {1!r}".format(issue_fn(case["pr_body"]),
                                                                   case["expect_issue"]))
    if "issue_title" in case:
        render = getattr(bbl, "issue_pr", None)
        if render is None:
            errors.append("no issue_pr()")
        else:
            title, body = render(12, case["issue_title"], "fix/12-thing", "abc")
            hits = bbl.closing_keyword_hits(title, body, [])
            if hits:
                errors.append("issue_pr carries a closing keyword {0!r}: {1!r} / {2!r}".format(hits, title, body))
            if getattr(bbl, "pr_issue", lambda _b: None)(body) != 12 or bbl.pr_line(body) is not None:
                errors.append("issue_pr's body does not name issue #12 alone: {0!r}".format(body))
    return "; ".join(errors) or None


def run_pre_push(case):
    """FR-017 before a push: the line's PR title and the branch's commits."""
    fn = getattr(bbl, "pre_push_check", None)
    if fn is None:
        return "no pre_push_check()"
    got = fn(889, case["line_id"], case["body"], case["commits"])
    errors = []
    if bool(got["hits"]) != case["expect_hit"]:
        errors.append("hits {0!r}".format(got["hits"]))
    if "title_prefix" in case and not (got["title"] or "").startswith(case["title_prefix"]):
        errors.append("title {0!r}".format(got["title"]))
    return "; ".join(errors) or None


class _Proc:
    def __init__(self, rc=0, out=""):
        self.returncode, self.stdout, self.stderr = rc, out, ""


def _stub_backlog(store, comments):
    import board_backlog_edit as bbe
    saved = (bbe.gh_fetch, bbe.gh_write, getattr(bbe, "gh_comment", None))
    bbe.gh_fetch = lambda _issue: store["body"]
    bbe.gh_write = lambda _issue, body: store.__setitem__("body", body)
    bbe.gh_comment = lambda issue, body: comments.append(body)
    return saved


def _unstub_backlog(saved):
    import board_backlog_edit as bbe
    bbe.gh_fetch, bbe.gh_write, bbe.gh_comment = saved


def run_keyword_hold(case):
    """FR-017 refusal: a hit holds the line through the stall rule (never a
    label on the backlog issue) and posts the refusal; a clean branch is
    "clear" with nothing written."""
    import contextlib
    import io
    fn = getattr(bbl, "keyword_hold", None)
    if fn is None:
        return "no keyword_hold()"
    store, notes, calls = {"body": case["body"]}, [], []

    def run(cmd, **_kw):
        calls.append(cmd)
        return _Proc()

    saved = _stub_backlog(store, notes)
    try:
        with _Env(case["line_id"]), contextlib.redirect_stderr(io.StringIO()):
            got = fn(889, case["line_id"], "fix", "fix/889-" + case["line_id"], "abc",
                     run=run, commits=case["commits"])
    finally:
        _unstub_backlog(saved)
    errors = []
    if got != case["expect"]:
        errors.append("result {0!r}".format(got))
    if any("--add-label" in cmd for cmd in calls):
        errors.append("labelled the backlog issue: {0!r}".format(calls))
    if "expect_body" in case and store["body"] != case["expect_body"]:
        errors.append("body {0!r}".format(store["body"]))
    posted = [cmd for cmd in calls if cmd[:3] == ["gh", "issue", "comment"]]
    if bool(posted) != (case["expect"] == "held"):
        errors.append("refusal comment {0!r}".format(posted))
    # #1135: the hold comment says how to release the line and what
    # releasing does (its held PR is closed, the line claimed fresh).
    text = " ".join(" ".join(cmd) for cmd in posted)
    errors += ["refusal comment lacks {0!r}".format(n) for n in case.get("comment_contains", []) if n not in text]
    errors += ["refusal comment carries {0!r}".format(n) for n in case.get("comment_absent", []) if n in text]
    return "; ".join(errors) or None


def run_release_attempt(case):
    """#1135 option (c): release_attempt() closes a released line's open
    pull request (on its own branch, in this repository, citing the line)
    without deleting the branch, and posts one record whose stood-down
    marker takes the id out of decide_line_item()'s `released`; a close the
    token refuses names the maintainer's command; a failed read or record
    post is not final (None)."""
    import contextlib
    import io
    import board_item_marker as bim
    fn = getattr(bbl, "release_attempt", None)
    if fn is None:
        return "no release_attempt()"
    calls = []

    def run(cmd, **_kw):
        calls.append(cmd)
        if cmd[:2] == ["gh", "api"]:
            return _Proc(case.get("list_rc", 0),
                         "".join(json.dumps(pr) + "\n" for pr in case.get("prs", [])))
        if cmd[:3] == ["gh", "pr", "close"]:
            # `close_rcs`: the exit of each close in turn (the last repeats).
            rcs = case.get("close_rcs") or [case.get("close_rc", 0)]
            tries = sum(1 for c in calls if c[:3] == ["gh", "pr", "close"])
            return _Proc(rcs[min(tries, len(rcs)) - 1])
        if cmd[:3] == ["gh", "pr", "comment"]:
            return _Proc(case.get("note_rc", 0))
        if cmd[:3] == ["gh", "issue", "comment"]:
            return _Proc(case.get("post_rc", 0))
        return _Proc(1)

    line_id = case["line_id"]
    import time
    real_sleep, time.sleep = time.sleep, lambda _s: None  # a retried close waits for nothing here
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            got = fn(889, line_id, run=run, repository="o/r")
    finally:
        time.sleep = real_sleep
    errors = []
    want = case["expect"]
    if (got is None) != (want is None) or (want is not None and want not in got):
        errors.append("outcome {0!r}, want {1!r}".format(got, want))
    lists = [cmd for cmd in calls if cmd[:2] == ["gh", "api"]]
    if not lists or "head=o:fix/889-{0}".format(line_id) not in lists[0] or "state=open" not in lists[0]:
        errors.append("did not list the open pull requests on the line's own branch: {0!r}".format(lists))
    closes = [cmd for cmd in calls if cmd[:3] == ["gh", "pr", "close"]]
    if [int(cmd[3]) for cmd in closes] != case.get("expect_closes", []):
        errors.append("closed {0!r}, want {1!r}".format([cmd[3] for cmd in closes], case.get("expect_closes", [])))
    for cmd in closes:
        if "--delete-branch" in cmd or "-d" in cmd:
            errors.append("deleted the attempt's branch: {0!r}".format(cmd))
    # One release note per closed PR and none on a refused one, whether it
    # rode on a close (`--comment`, which gh posts before it closes, so
    # every retry repeats it) or was posted on its own after the close.
    notes = {}
    for cmd in calls:
        flag = {"close": "--comment", "comment": "--body"}.get(cmd[2] if cmd[:2] == ["gh", "pr"] else None)
        if flag and flag in cmd:
            note = cmd[cmd.index(flag) + 1]
            if line_id not in note or "released" not in note:
                errors.append("PR note does not say the line was released: {0!r}".format(note))
            notes[int(cmd[3])] = notes.get(int(cmd[3]), 0) + 1
    want_notes = {n: 1 for n in case.get("expect_noted", [])}
    if notes != want_notes:
        errors.append("release notes per PR {0!r}, want {1!r}".format(notes, want_notes))
    posts = [cmd for cmd in calls if cmd[:3] == ["gh", "issue", "comment"]]
    if len(posts) != (1 if case["expect_record"] else 0):
        errors.append("{0} backlog records, want {1}".format(len(posts), 1 if case["expect_record"] else 0))
    if posts:
        body = posts[0][posts[0].index("--body") + 1]
        errors += ["record lacks {0!r}".format(n) for n in case.get("record_contains", []) if n not in body]
        # Once only: with the record newest, the id is no longer released.
        decision = bbl.decide_line_item({
            "tracking_issues": [{"number": 889, "title": "Maintenance backlog", "state": "OPEN",
                                 "labels": [{"name": "disposition:tracking"}],
                                 "author": {"login": "owner"}, "authorAssociation": "OWNER",
                                 "body": "- [ ] a\n"}],
            "comments": [
                {"created_at": "2026-01-01T00:00:00Z", "user": {"login": "bot[bot]", "type": "Bot"},
                 "body": bim.write_marker("stalled", 0, None, None, None, line=line_id)},
                {"created_at": "2026-01-02T00:00:00Z", "user": {"login": "bot[bot]", "type": "Bot"},
                 "body": body}],
            "bot_login": "bot[bot]", "issue_selected": True})
        if line_id in decision.get("released", []):
            errors.append("the record leaves {0} released, so every run would end it again".format(line_id))
    return "; ".join(errors) or None


def run_route_line(case):
    """FR-013: a spec-shaped line points at its proposal; the backlog issue
    is never closed or labelled, and a gone line refuses."""
    import contextlib
    import io
    import board_backlog_edit as bbe
    import board_duplicate_disposition as bdd
    if not hasattr(bdd, "route_line"):
        return "no board_duplicate_disposition.route_line()"
    store, notes, calls = {"body": case["body"]}, [], []

    def run(cmd, **_kw):
        calls.append(cmd)
        return _Proc()

    def edit(issue, apply_fn, verify):
        return bbe.edit(issue, apply_fn, verify, fetch=lambda _i: store["body"],
                        write=lambda _i, b: store.__setitem__("body", b))

    saved = _stub_backlog(store, notes)
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            ok = bdd.route_line(889, case["line_id"], 1210, "https://example.test/issues/1210",
                                "Routed", repository="o/r", run=run, edit=edit)
    finally:
        _unstub_backlog(saved)
    errors = []
    if ok != case["expect_ok"]:
        errors.append("route_line returned {0!r}".format(ok))
    if store["body"] != case["expect_body"]:
        errors.append("body {0!r}".format(store["body"]))
    if any("close" in cmd or "--add-label" in cmd or "PATCH" in cmd for cmd in calls):
        errors.append("touched the backlog issue's state or labels: {0!r}".format(calls))
    if ok and not any('"line": "{0}"'.format(case["line_id"]) in " ".join(cmd) for cmd in calls):
        errors.append("no line-keyed record comment: {0!r}".format(calls))
    if bool(notes) != (not case["expect_ok"]):
        errors.append("backlog report {0!r}".format(notes))
    return "; ".join(errors) or None


def run_line_item(case):
    """board_backlog_lines.decide_line_item() over a fixture request; the
    backlog comments are built from (step, line) pairs as loop markers."""
    import board_item_marker as bim
    fn = getattr(bbl, "decide_line_item", None)
    if fn is None:
        return "no decide_line_item()"
    base = {
        "tracking_issues": [{"number": 889, "title": "Maintenance backlog (one tracking issue)",
                             "labels": [{"name": "disposition:tracking"}], "state": "OPEN",
                             "author": {"login": "owner"}, "authorAssociation": "OWNER",
                             "body": case["body"]}],
        "bot_login": "bot[bot]", "issue_selected": False, "switch": "true", "paused": "false",
        "constitution_text": "### X. Bounded autonomy\nA Maintenance backlog line is an entry.\n### XI. Next\n",
    }
    base.update(case.get("request", {}))
    base["tracking_issues"] = base["tracking_issues"] + case.get("extra_issues", [])
    base["comments"] = [
        {"created_at": "2026-01-0{0}T00:00:00Z".format(n + 1),
         "body": bim.write_marker(entry[0], 0, entry[2] if len(entry) > 2 else None, None, None,
                                  line=entry[1]),
         "user": {"login": base["bot_login"], "type": "Bot"}}
        for n, entry in enumerate(case.get("markers", []))]
    actual = fn(base)
    want = dict(case["expect"])
    errors = []
    if want.pop("line_id_minted", False):
        if not re.fullmatch(r"bl-[0-9a-f]{8}", actual.get("line_id") or ""):
            errors.append("minted id {0!r}".format(actual.get("line_id")))
        actual = dict(actual, line_id=None)
    for key, value in want.items():
        if actual.get(key) != value:
            errors.append("{0}: got {1!r}, want {2!r}".format(key, actual.get(key), value))
    return "; ".join(errors) or None


def run_line_readers(case):
    """Issue-path marker readers under BOARD_LINE_ID read only that line's
    markers; with it unset they skip every line marker (specs/121 D5)."""
    import board_item_marker as bim
    comments = []
    for number, marker in enumerate(case["markers"]):
        line = marker.get("line")
        text = bim.write_marker(marker["step"], 0, None, None, None, line=line or None) if line else (
            "<!-- wing-commander-board-item: {0} -->".format(json.dumps(
                {"step": marker["step"], "round": 0, "pr": None, "branch": None, "base_sha": None})))
        comments.append({"created_at": "2026-01-0{0}T00:00:00Z".format(number + 1), "body": text,
                         "user": {"login": "bot[bot]", "type": "Bot"}})
    errors = []
    for line_id, expect in case["expect"].items():
        with _Env(None if line_id == "-" else line_id):
            got = bim.read_marker(comments, "bot[bot]")
            matching = bim.find_latest_marker_matching(comments, "bot[bot]", lambda m: True)
        step = got.get("step") if got else None
        mstep = matching[1].get("step") if matching else None
        if step != expect or mstep != expect:
            errors.append("{0}: read {1!r}/{2!r}, want {3!r}".format(line_id, step, mstep, expect))
    for branch, line_id, want in case.get("branches", []):
        if getattr(bim, "is_line_branch", lambda *a: None)(branch, 889, line_id) != want:
            errors.append("is_line_branch({0!r}, {1!r}) != {2}".format(branch, line_id, want))
    return "; ".join(errors) or None


ISSUE_CONTEXT = os.path.join(os.path.dirname(HERE), "actions", "wing-commander-issue-context", "action.yml")


def issue_context_wiring():
    """The issue-context composite stages a line only through its
    line-id-gated step, and its issue path is skipped only then (FR-007,
    FR-020: with line-id unset the composite is unchanged)."""
    with open(ISSUE_CONTEXT, encoding="utf-8") as fh:
        text = fh.read()
    errors = []
    if "      id: fetch\n      if: inputs.line-id == ''\n" not in text:
        errors.append("the trust-filter step is not gated on line-id being unset")
    if "      id: line\n      if: inputs.line-id != ''\n" not in text:
        errors.append("the line step is not gated on line-id being set")
    if 'board_backlog_lines.py" --line-context' not in text:
        errors.append("the line step does not stage board_backlog_lines.line_context()")
    return errors


BOARD_LOOP = os.path.join(os.path.dirname(HERE), "workflows", "board-loop.yml")
LINE_JOB_ENV = "${{ needs.select.outputs.line-id }}"
LINE_JOBS = ("triage", "route", "fix-agent", "fix", "review", "review-fixup-publish", "readiness", "merge")
LINE_GUARD = 'if [ -n "${BOARD_LINE_ID:-}" ]'
# A closing keyword followed by a shell- or printf-rendered issue number.
INLINE_CLOSING_RE = re.compile(r"(?i)\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\b[:\s]+#(?:\$|%s|%d|\{)")


def unguarded_closes(run_text):
    """Lines of a run: block that close the item issue without a backlog
    line guard (FR-017, SC-005): a close must sit in the `else` arm of
    `if [ -n "${BOARD_LINE_ID:-}" ]`, after such a block that exits, or
    behind `[ -n "${BOARD_LINE_ID:-}" ] ||` on its own line."""
    lines = run_text.split("\n")
    bad = []
    for number, line in enumerate(lines):
        if "gh issue close" not in line or line.lstrip().startswith("#"):
            continue
        if line.lstrip().startswith('[ -n "${BOARD_LINE_ID:-}" ] ||'):
            continue
        indent = len(line) - len(line.lstrip())
        guarded = False
        depth_else = None
        for back in range(number - 1, -1, -1):
            text = lines[back]
            stripped = text.strip()
            ind = len(text) - len(text.lstrip())
            if ind < indent and stripped == "else":
                depth_else = ind
            if stripped.startswith(LINE_GUARD):
                if depth_else is not None and ind == depth_else:
                    guarded = True
                    break
                block = "\n".join(lines[back:number])
                if ind <= indent and "exit 0" in block and "\n" + " " * ind + "fi" in block:
                    guarded = True
                    break
        if not guarded:
            bad.append(line.strip())
    return bad


def board_loop_wiring(path=BOARD_LOOP):
    """specs/121 T034 and FR-020's gating, over board-loop.yml itself."""
    import yaml
    with open(path, encoding="utf-8") as fh:
        doc = yaml.safe_load(fh)
    jobs = doc.get("jobs") or {}
    errors = []
    for name in LINE_JOBS:
        if (jobs.get(name, {}).get("env") or {}).get("BOARD_LINE_ID") != LINE_JOB_ENV:
            errors.append("job {0} does not carry BOARD_LINE_ID from select's line-id".format(name))
    if (jobs.get("prove", {}).get("env") or {}).get("BOARD_LINE_ID") != "${{ needs.prove-gate.outputs.line-id }}":
        errors.append("job prove does not carry BOARD_LINE_ID from prove-gate's line-id")
    if "line-id" not in (jobs.get("select", {}).get("outputs") or {}):
        errors.append("select has no line-id output")
    for job_name, job in jobs.items():
        for step in job.get("steps") or []:
            where = "{0}/{1}".format(job_name, step.get("name") or step.get("id"))
            run = step.get("run") or ""
            for line in unguarded_closes(run):
                errors.append("{0} closes the item issue with no backlog-line guard: {1}".format(where, line))
            for line in run.split("\n"):
                code = line.split(" #", 1)[0]
                if "gh issue edit" in code and not line.strip().startswith("#"):
                    errors.append("{0} edits an issue directly -- a line's backlog issue must never be "
                                  "labelled or retitled (FR-017): {1}".format(where, line.strip()))
                if '--add-label "board:stalled"' in code and not any(
                        helper in code for helper in ("board_item_marker.py", "board_workflow_scope_hold.py", "stall_args=")):
                    errors.append("{0} labels board:stalled outside the line-aware stall rule: {1}".format(
                        where, line.strip()))
                # #889: an issue-born PR's title and body come from
                # board_backlog_lines.issue_pr(); a closing keyword written
                # into a run block (`Fix #$ISSUE_NUMBER: `, `Fixes #%s.`)
                # closes the issue at the merge and prove stands down on it.
                # Matched on the whole line: `code` above is cut at " #".
                if not line.strip().startswith("#") and INLINE_CLOSING_RE.search(line):
                    errors.append("{0} writes a closing keyword into a PR it opens: {1}".format(
                        where, line.strip()))
            uses = step.get("uses") or ""
            with_ = step.get("with") or {}
            if (uses.endswith("wing-commander-issue-context")
                    and "needs.select.outputs.issue-number" in str(with_.get("issue-number"))
                    and with_.get("line-id") != LINE_JOB_ENV):
                errors.append("{0} reads the item through issue-context without its line-id".format(where))
            if step.get("id") == "keyword-hold" and "env.BOARD_LINE_ID != ''" not in str(step.get("if")):
                errors.append("{0} is not gated on a line item (FR-020)".format(where))
    decide = next((st for st in jobs.get("prove", {}).get("steps") or [] if st.get("id") == "decide"), {})
    if 'if target == "board-loop.yml" and not os.environ.get("BOARD_LINE_ID"):' not in (decide.get("run") or ""):
        errors.append("prove's decide step can aim a directed run at the backlog issue for a line")
    # FR-020/FR-023: the switch gates new claims only -- select's line step
    # is its one reader, so a merge's tick and prove entry never wait on it.
    for job_name, job in jobs.items():
        for step in job.get("steps") or []:
            if "WING_COMMANDER_BOARD_BACKLOG_LINES" in json.dumps(step) and not (
                    job_name == "select" and step.get("id") == "line"):
                errors.append("{0}/{1} reads the backlog-lines switch; only select's line step "
                              "may (FR-020)".format(job_name, step.get("name")))
    line_step = next((st for st in jobs.get("select", {}).get("steps") or [] if st.get("id") == "line"), None)
    if line_step is None:
        errors.append("select has no `line` step")
    elif line_step.get("continue-on-error") is not True:
        errors.append("select's line step can fail the select job while the feature is dark (FR-020)")
    if line_step is not None:
        # #1135 option (c): a released line's attempt is ended before a
        # claim, and no claim is made while one is not ended yet.
        run = line_step.get("run") or ""
        claim_at = run.find('{op: "claim"')
        release_at = run.find("--release-attempt")
        arm = re.search(r"(?m)^\s*claim\)\s*$", run)
        if release_at < 0 or claim_at < 0 or release_at > claim_at:
            errors.append("select's line step does not end a released line's attempt "
                          "(board_backlog_lines.py --release-attempt) before it claims (#1135)")
        elif arm is None or '"$release_pending" = true' not in run[arm.end():claim_at]:
            errors.append("select's line step claims a line while a released line's attempt "
                          "is not ended (#1135)")
    errors.extend(item_wiring(jobs))
    return errors


# #557: the select job's item has one home, select's `item` step, which
# stands down unless the line step succeeded. Only these steps may read the
# line step's outputs or select's issue-number directly.
ITEM_OUTPUTS = {"issue-number": "${{ steps.item.outputs.issue-number }}",
                "line-id": "${{ steps.item.outputs.line-id }}"}
ITEM_READERS = ("line", "item")
ITEM_FAIL_IF = "${{ !cancelled() && steps.item.outputs.stood-down == 'true' }}"
ITEM_RAW_RE = re.compile(r"steps\.line\.outputs\.|steps\.select\.outputs\.issue-number")
# (line outcome, line issue, line id, selected issue) -> expected
# (issue-number, line-id); None means no item is started, and the step
# then says stood-down=true so the job's last step fails the run.
ITEM_CASES = (
    (("failure", "", "", "42"), None),
    (("failure", "889", "bl-1", "42"), None),
    (("cancelled", "", "", "42"), None),
    (("", "", "", "42"), None),
    (("success", "", "", "42"), ("42", "")),
    (("success", "889", "bl-1", "42"), ("889", "bl-1")),
    (("success", "889", "bl-1", ""), ("889", "bl-1")),
    (("success", "", "", ""), ("", "")),
)
# The metrics label names only the item the item step settled.
LABEL_WIRED = {"ITEM_OUTCOME": "${{ steps.item.outcome }}",
               "ITEM_STOOD_DOWN": "${{ steps.item.outputs.stood-down }}",
               "ITEM_ISSUE": "${{ steps.item.outputs.issue-number }}",
               "ITEM_LINE_ID": "${{ steps.item.outputs.line-id }}"}
LABEL_ENV = {"KILLSWITCH_STATUS": "ok", "STAND_DOWN_STATUS": "idle", "SELECT_OUTCOME": "success",
             "RESUME_OUTCOME": "success", "ITEM_OUTCOME": "success", "ITEM_STOOD_DOWN": "",
             "ITEM_ISSUE": "", "ITEM_LINE_ID": ""}
LABEL_CASES = (
    ({"ITEM_STOOD_DOWN": "true"}, "backlog line step failed"),
    ({"ITEM_OUTCOME": "failure"}, "no item settled (item step failure)"),
    ({"ITEM_OUTCOME": "skipped", "RESUME_OUTCOME": "skipped"}, "no item settled (item step skipped)"),
    ({"ITEM_OUTCOME": "", "RESUME_OUTCOME": ""}, "no item settled (item step not run)"),
    ({"ITEM_ISSUE": "42", "RESUME_OUTCOME": "skipped"}, "selected issue #42"),
    ({"ITEM_ISSUE": "889", "ITEM_LINE_ID": "bl-1"}, "selected backlog line bl-1 on #889"),
    ({"ITEM_ISSUE": "42", "RESUME_OUTCOME": "failure"}, "resume failed for issue #42"),
    ({"RESUME_OUTCOME": "skipped"}, "no eligible issue"),
)
# (action, backlog, line_id) -> the line step's decision check exits 0.
DECISION_CASES = (
    (("none", "", ""), True),
    (("none", "889", ""), True),
    (("resume", "889", "bl-1"), True),
    (("claim", "889", "bl-1"), True),
    (("", "", ""), False),
    (("null", "889", ""), False),
    (("bogus", "889", "bl-1"), False),
    (("resume", "889", ""), False),
    (("resume", "", "bl-1"), False),
    (("claim", "", ""), False),
)


def _bash(script, env):
    import subprocess
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        out = os.path.join(tmp, "output")
        summary = os.path.join(tmp, "summary")
        open(out, "w").close()
        full = dict(os.environ, GITHUB_OUTPUT=out, GITHUB_STEP_SUMMARY=summary, **env)
        proc = subprocess.run(["bash", "-c", script], env=full, capture_output=True, text=True)
        with open(out, encoding="utf-8") as fh:
            pairs = dict(line.split("=", 1) for line in fh.read().splitlines() if "=" in line)
        return proc.returncode, pairs


def _decision_check(run):
    """The line step's first `case "$action" in` ... `esac` block, or None."""
    match = re.search(r'(?m)^([ \t]*)case "\$action" in[ \t]*$', run)
    if match is None:
        return None
    end = re.search(r"(?m)^" + re.escape(match.group(1)) + r"esac[ \t]*$", run[match.end():])
    return None if end is None else run[match.start():match.end() + end.end()]


def item_wiring(jobs):
    """#557: a failed or unreadable line step is never read as "no line
    claimed" -- the run starts no item instead (fail closed)."""
    errors = []
    select = jobs.get("select") or {}
    outputs = select.get("outputs") or {}
    for key, want in ITEM_OUTPUTS.items():
        if outputs.get(key) != want:
            errors.append("select's {0} output is not read from the item step ({1}), so a failed "
                          "line step can start an issue (#557)".format(key, want))
    steps = select.get("steps") or []
    for step in steps:
        if step.get("id") not in ITEM_READERS and ITEM_RAW_RE.search(json.dumps(step)):
            errors.append("select/{0} reads the line step's outputs or select's issue-number "
                          "directly; read the item step's outputs (#557)".format(step.get("name") or step.get("id")))
    resume = next((st for st in steps if st.get("id") == "resume"), {})
    renv = resume.get("env") or {}
    if ("steps.item.outputs.issue-number != ''" not in str(resume.get("if"))
            or renv.get("ISSUE_NUMBER") != ITEM_OUTPUTS["issue-number"]
            or renv.get("BOARD_LINE_ID") != ITEM_OUTPUTS["line-id"]):
        errors.append("select's resume step does not take its item from the item step (#557)")
    item = next((st for st in steps if st.get("id") == "item"), None)
    outcome = next((st for st in steps if st.get("id") == "outcome"), {})
    outcome_run = outcome.get("run") or ""
    oenv = outcome.get("env") or {}
    for key, want in LABEL_WIRED.items():
        if oenv.get(key) != want:
            errors.append("select's metrics label does not take {0} from {1} (#557)".format(key, want))
    if item is None:
        errors.append("select has no `item` step (#557)")
    else:
        ienv = item.get("env") or {}
        wired = {"LINE_OUTCOME": "${{ steps.line.outcome }}",
                 "LINE_ISSUE": "${{ steps.line.outputs.issue-number }}",
                 "LINE_ID": "${{ steps.line.outputs.line-id }}",
                 "SELECTED_ISSUE": "${{ steps.select.outputs.issue-number }}"}
        for key, want in wired.items():
            if ienv.get(key) != want:
                errors.append("select's item step does not take {0} from {1} (#557)".format(key, want))
        if item.get("continue-on-error"):
            errors.append("select's item step continues on error, so its failure reads as no item (#557)")
        for (outcome, line_issue, line_id, selected), want in ITEM_CASES:
            code, got = _bash(item.get("run") or "", {"LINE_OUTCOME": outcome, "LINE_ISSUE": line_issue,
                                                      "LINE_ID": line_id, "SELECTED_ISSUE": selected})
            seen = None if "issue-number" not in got else (got["issue-number"], got.get("line-id"))
            if code != 0 or seen != want or (got.get("stood-down") == "true") != (want is None):
                errors.append("select's item step with line outcome {0!r}, line #{1!r} {2!r} and "
                              "selected #{3!r} gives {4!r} (exit {5}, stood-down {7!r}), not {6!r} "
                              "(#557)".format(outcome, line_issue, line_id, selected, seen, code, want,
                                              got.get("stood-down")))
        for env, want in LABEL_CASES:
            code, got = _bash(outcome_run, dict(LABEL_ENV, **env))
            if code != 0 or got.get("label") != want:
                errors.append("select's metrics label with {0} is {1!r}, not {2!r} (#557)".format(
                    env, got.get("label"), want))
    # A stood-down run ends red, as a failed select read does, so a line
    # step that keeps failing is never a board gone quiet behind green runs.
    fail_at = next((i for i, st in enumerate(steps) if st.get("if") == ITEM_FAIL_IF), None)
    if (fail_at is None or fail_at != len(steps) - 1
            or _bash(steps[fail_at].get("run") or "", {})[0] == 0):
        errors.append("select does not end a stood-down run red in its last step, gated "
                      "{0} (#557)".format(ITEM_FAIL_IF))
    line = next((st for st in steps if st.get("id") == "line"), {})
    run = line.get("run") or ""
    check = _decision_check(run)
    if check is None or run.find(check) > run.find("mapfile -t stand_downs"):
        errors.append("select's line step does not check its decision before it acts on it (#557)")
    else:
        for (action, backlog, line_id), ok in DECISION_CASES:
            code, _ = _bash(check, {"action": action, "backlog": backlog, "line_id": line_id})
            if (code == 0) != ok:
                errors.append("select's line step decision check {0} action {1!r} (issue {2!r}, line "
                              "{3!r}) (#557)".format("refuses" if ok else "accepts", action, backlog, line_id))
    return errors


def run_link_single_home(path=os.path.join(HERE, "board_backlog_lines.py")):
    """CLAUDE.md "Shared logic has exactly one home": the run-link pattern
    lives in board_triage.run_url_pattern(); board_backlog_lines.py must
    not carry a copy of its own (found by the code review of #1131)."""
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    if re.search(r"actions/runs", text):
        return ["board_backlog_lines.py carries its own run-link pattern -- use "
                "board_triage.run_url_pattern()"]
    return []


CLOSING_ALTERNATION_RE = re.compile(r"close\[sd\]|fix\((?:\?:)?e\[sd\]\)|resolve\[sd\]")


def closing_keyword_single_home(path=os.path.join(HERE, "verify-pr-closing-keywords.py"), text=None):
    """CLAUDE.md "Shared logic has exactly one home": the closing-keyword
    pattern lives in board_backlog_lines.CLOSING_RE; Gate 182's
    verify-pr-closing-keywords.py and wc_merge_evidence.py read it through
    closing_keyword_refs() and carry no keyword alternation of their own
    (found by the code review of #1314)."""
    if text is None:
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
    name = os.path.basename(path)
    errors = []
    if CLOSING_ALTERNATION_RE.search(text):
        errors.append("{0} carries its own closing-keyword pattern -- "
                      "use board_backlog_lines.closing_keyword_refs()".format(name))
    if "from board_backlog_lines import closing_keyword_refs" not in text:
        errors.append("{0} does not read board_backlog_lines.closing_keyword_refs()".format(name))
    return errors


def closing_re_single_reader(paths=None, sources=None):
    """CLAUDE.md "Shared logic has exactly one home", the decoding half:
    which issue a CLOSING_RE hit names is read by
    board_backlog_lines.closing_keyword_refs() alone. Another script that
    reads CLOSING_RE itself (wc_proof_list.closing_targets() once split
    the match by hand) is a second decoder that can drift (found by the
    code review of #1314). `sources` maps a name to its text, for the
    self-test."""
    import ast
    if sources is None:
        sources = {}
        for path in paths or sorted(glob.glob(os.path.join(HERE, "*.py"))):
            if os.path.basename(path) in ("board_backlog_lines.py", "verify-board-backlog-lines.py"):
                continue
            with open(path, encoding="utf-8") as fh:
                sources[os.path.basename(path)] = fh.read()
    errors = []
    for name, text in sorted(sources.items()):
        for node in ast.walk(ast.parse(text)):
            if ((isinstance(node, ast.Name) and node.id == "CLOSING_RE")
                    or (isinstance(node, ast.Attribute) and node.attr == "CLOSING_RE")
                    or (isinstance(node, ast.alias) and node.name == "CLOSING_RE")):
                errors.append("{0} reads board_backlog_lines.CLOSING_RE itself -- "
                              "use closing_keyword_refs()".format(name))
                break
    return errors


# Scripts that may carry the closing-keyword stems in a pattern of their
# own, each with why. verify-proof-list.py: its research D6 scan of
# wc_proof_list.py carries a pasted copy as a self-test seed.
# (wc_merge_evidence.py's _LINKED_ISSUE_RE was exempt here until PR #1319
# removed it; the file is guarded like any other now.)
CLOSING_COPY_EXEMPT = {
    "verify-proof-list.py": "self-test seed of its own D6 scan",
}
# Two closing-keyword stems joined by a regex alternation, each stem
# perhaps carrying its tense suffix: `close[sd]?|fix(?:e[sd])?`, `closes|fixes`.
CLOSING_STEMS_RE = re.compile(
    r"(?i)\b(?:close|fix|resolve)[\w\[\]()?:]*\|(?:\(\?:)?(?:close|fix|resolve)")


def closing_pattern_copies(text):
    """Line numbers of string constants in `text` (docstrings are prose and
    are not read) that spell a closing-keyword pattern: two of the stems
    close, fix and resolve joined by an alternation, and either an issue
    reference `#` or a tense suffix (CLOSING_ALTERNATION_RE), so a keyword
    list kept in a constant of its own -- the seed Gate 182's check uses --
    is a copy too, while a shell `closed|CLOSED)` state case is not.
    wc_shared_review.py's _CLOSES_RE (`closes|fixes|resolves|fix|close|resolve`)
    was a fourth such copy, missing the past tenses and every reference
    form but a bare #N (found by the code review of #1314)."""
    import ast
    import warnings
    with warnings.catch_warnings():
        # Another script's invalid escape is its own gate's business.
        warnings.simplefilter("ignore", SyntaxWarning)
        tree = ast.parse(text)
    docstrings = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            body = node.body
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
                docstrings.add(id(body[0].value))
    lines = []
    for node in ast.walk(tree):
        if (isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstrings
                and ("#" in node.value or CLOSING_ALTERNATION_RE.search(node.value))
                and CLOSING_STEMS_RE.search(node.value)):
            lines.append(node.lineno)
    return sorted(lines)


def closing_pattern_single_home(paths=None, sources=None, exempt=None):
    """CLAUDE.md "Shared logic has exactly one home", the pattern half: no
    script but board_backlog_lines.py spells the closing-keyword pattern;
    each reads it through closing_keyword_refs(). `sources` maps a name to
    its text, for the self-test."""
    exempt = CLOSING_COPY_EXEMPT if exempt is None else exempt
    if sources is None:
        sources = {}
        for path in paths or sorted(glob.glob(os.path.join(HERE, "*.py"))):
            if os.path.basename(path) in ("board_backlog_lines.py", "verify-board-backlog-lines.py"):
                continue
            with open(path, encoding="utf-8") as fh:
                sources[os.path.basename(path)] = fh.read()
    errors = []
    for name, text in sorted(sources.items()):
        lines = closing_pattern_copies(text)
        if lines and name not in exempt:
            errors.append("{0}:{1} carries its own closing-keyword pattern -- use "
                          "board_backlog_lines.closing_keyword_refs()".format(name, lines[0]))
    return errors


def run(fixtures=None, verbose=True):
    failures = 0
    paths = sorted(glob.glob(FIXTURES)) if fixtures is None else fixtures
    if not paths:
        print("::error::verify-board-backlog-lines: no fixtures found")
        return 1
    if fixtures is None:
        for error in board_loop_wiring():
            failures += 1
            print("::error::verify-board-backlog-lines: board-loop.yml: {0}".format(error))
        for error in (run_link_single_home() + closing_keyword_single_home()
                      + closing_keyword_single_home(os.path.join(HERE, "wc_merge_evidence.py"))
                      + closing_re_single_reader()):
            failures += 1
            print("::error::verify-board-backlog-lines: {0}".format(error))
        for error in issue_context_wiring():
            failures += 1
            print("::error::verify-board-backlog-lines: wing-commander-issue-context: {0}".format(error))
        for error in closing_pattern_single_home():
            failures += 1
            print("::error::verify-board-backlog-lines: {0}".format(error))
    for path in paths:
        with open(path, encoding="utf-8") as fh:
            case = json.load(fh)
        error = run_case(case)
        name = os.path.basename(path)
        if error:
            failures += 1
            print("::error::verify-board-backlog-lines: {0}: {1}".format(name, error))
        elif verbose:
            print("[ok] {0}".format(name))
    return failures


def self_test():
    """A parser that ignores fences must fail the structure fixture, and the
    close-guard check must catch an unguarded close (T034)."""
    unguarded = 'set -uo pipefail\ngh issue comment "$N" --body x\ngh issue close "$N" -R "$R"\n'
    guarded = ('if [ -n "${BOARD_LINE_ID:-}" ]; then\n  echo line\nelse\n'
               '  gh issue close "$N" -R "$R"\nfi\n')
    exits = ('if [ -n "${BOARD_LINE_ID:-}" ]; then\n  echo line\n  exit 0\nfi\n'
             'gh issue close "$N" -R "$R"\n')
    if not unguarded_closes(unguarded) or unguarded_closes(guarded) or unguarded_closes(exits):
        print("::error::verify-board-backlog-lines --self-test: the close-guard check misreads a run block")
        return 1
    # #1314: a copy of the keyword alternation pasted back into Gate 182's
    # script must fail the single-home check.
    with open(os.path.join(HERE, "verify-pr-closing-keywords.py"), encoding="utf-8") as fh:
        source = fh.read()
    seed = 'KEYWORD = r"(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)"\n'
    if closing_keyword_single_home(text=source) or not closing_keyword_single_home(text=source + seed):
        print("::error::verify-board-backlog-lines --self-test: the closing-keyword single-home check "
              "misreads verify-pr-closing-keywords.py")
        return 1
    # #1314: a script decoding CLOSING_RE matches by hand must fail; one
    # going through closing_keyword_refs() must pass.
    by_hand = "from board_backlog_lines import CLOSING_RE\nhits = CLOSING_RE.finditer(text)\n"
    via_refs = "from board_backlog_lines import closing_keyword_refs\nhits = closing_keyword_refs(text, repo)\n"
    if (not closing_re_single_reader(sources={"seed.py": by_hand})
            or closing_re_single_reader(sources={"seed.py": via_refs})):
        print("::error::verify-board-backlog-lines --self-test: the CLOSING_RE single-reader check "
              "misreads a script")
        return 1
    # The code review of #1314: wc_shared_review.py's drifted _CLOSES_RE,
    # pasted back, must fail; the real tree must pass; an exempt script
    # keeps its copy.
    with open(os.path.join(HERE, "wc_shared_review.py"), encoding="utf-8") as fh:
        source = fh.read()
    drifted = '_CLOSES_RE = re.compile(r"\\b(?:closes|fixes|resolves|fix|close|resolve)[:\\s]+#(\\d+)", re.I)\n'
    if (closing_pattern_single_home(sources={"wc_shared_review.py": source}, exempt={})
            or not closing_pattern_single_home(sources={"wc_shared_review.py": source + drifted}, exempt={})
            or closing_pattern_single_home(sources={"x.py": source + drifted}, exempt={"x.py": "seed"})
            # Pass 1 of the review of #1323: the keyword list alone, with
            # no `#` in the same constant, is still a copy...
            or not closing_pattern_single_home(sources={"x.py": source + seed}, exempt={})
            # ...and a shell state case is not.
            or closing_pattern_single_home(sources={"x.py": source + 'CASE = "  closed|CLOSED)\\n"\n'},
                                           exempt={})
            or closing_pattern_single_home()):
        print("::error::verify-board-backlog-lines --self-test: the closing-keyword pattern single-home "
              "check misreads a script")
        return 1
    # #557: each way back to reading a failed line step as "no line
    # claimed" must fail the wiring check.
    with open(BOARD_LOOP, encoding="utf-8") as fh:
        workflow = fh.read()
    item_run_guard = 'if [ "$LINE_OUTCOME" != "success" ]; then'
    old_item = "${{ steps.line.outputs.issue-number || steps.select.outputs.issue-number }}"
    mutations = {
        "the job output falls back to the selected issue":
            ("      issue-number: ${{ steps.item.outputs.issue-number }}\n",
             "      issue-number: " + old_item + "\n"),
        "resume falls back to the selected issue":
            ("          ISSUE_NUMBER: ${{ steps.item.outputs.issue-number }}\n          BOT_LOGIN",
             "          ISSUE_NUMBER: " + old_item + "\n          BOT_LOGIN"),
        "the item step reads only a hard failure": (item_run_guard, 'if [ "$LINE_OUTCOME" = "failure" ]; then'),
        "the item step never stands down": (item_run_guard, "if false; then"),
        "the decision check accepts any action":
            ('              echo "::error::board-loop: the backlog line decision is unreadable',
             '              exit 0\n              echo "::error::board-loop: the backlog line decision is unreadable'),
        "the item step does not say it stood down":
            ('            echo "stood-down=true" >> "$GITHUB_OUTPUT"\n', ""),
        "a stood-down run stays green":
            ("the whole board waits until that step succeeds again (#557).\"\n          exit 1\n",
             "the whole board waits until that step succeeds again (#557).\"\n          exit 0\n"),
        "the metrics label reads the selected issue past the item step":
            ("          ITEM_ISSUE: ${{ steps.item.outputs.issue-number }}\n          ITEM_LINE_ID",
             "          ITEM_ISSUE: ${{ steps.line.outputs.issue-number || steps.select.outputs.issue-number }}\n"
             "          ITEM_LINE_ID"),
        "the metrics label names an item the item step never settled":
            ('          elif [ "$ITEM_OUTCOME" != "success" ]; then\n', '          elif false; then\n'),
        "the decision check accepts a resume naming no line":
            ('if [ -z "$backlog" ] || [ -z "$line_id" ]; then', 'if [ -z "$backlog" ]; then'),
    }
    import tempfile
    for what, (find, replace) in mutations.items():
        if workflow.count(find) != 1:
            print("::error::verify-board-backlog-lines --self-test: the #557 mutation '{0}' no longer "
                  "applies to board-loop.yml".format(what))
            return 1
        with tempfile.NamedTemporaryFile("w", suffix=".yml", delete=False, encoding="utf-8") as fh:
            fh.write(workflow.replace(find, replace))
        try:
            caught = board_loop_wiring(fh.name)
        finally:
            os.unlink(fh.name)
        if not any("#557" in error for error in caught):
            print("::error::verify-board-backlog-lines --self-test: board-loop.yml passed with {0} "
                  "(#557)".format(what))
            return 1
    original = bbl.FENCE_RE
    try:
        import re
        bbl.FENCE_RE = re.compile(r"^never-matches$")
        broken = run(verbose=False)
    finally:
        bbl.FENCE_RE = original
    if not broken:
        print("::error::verify-board-backlog-lines --self-test: a parser ignoring fences passed")
        return 1
    return 0


def main(argv):
    if argv == ["--self-test"]:
        return self_test()
    if argv:
        sys.exit("takes --self-test or nothing.")
    failures = run()
    print("verify-board-backlog-lines: {0} failure(s).".format(failures))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

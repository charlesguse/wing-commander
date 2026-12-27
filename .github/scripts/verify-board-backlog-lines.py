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
from wc_workflow_step_scripts import read_workflow_text  # noqa: E402

FIXTURES = os.path.join(HERE, "tests", "board-backlog-lines", "*.json")
LINE_ENV = "BOARD_LINE_ID"  # board_item_marker.LINE_ENV

OPS = {
    "claim": bbl.claim,
    "annotate": bbl.annotate,
    "tick": bbl.tick,
    "clear": bbl.clear_note,
    "note_proof": bbl.note_proof,
    "ask": bbl.ask,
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
    if op == "active-runs":
        # The round-4 review of #1517: the run list the merged-line wait reads.
        errors = []
        for sub in [case] + case.get("also", []):
            got = bbl.active_run_summary(sub["runs"], sub.get("own_run_id", case.get("own_run_id")))
            if got != sub["expect"]:
                errors.append("active_run_summary: got {0!r}, want {1!r}".format(got, sub["expect"]))
        return "; ".join(errors) or None
    if op == "recovery-table":
        return run_recovery_table(case)
    if op == "recovery-text":
        return run_recovery_text(case)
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
    if not lists or "head=o:fix/889-{0}".format(line_id) not in lists[0] or "state=all" not in lists[0]:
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


def _question_body(match):
    """A `{QUESTION:id:text}` fixture stand-in: the one-decision question for
    the backlog line `text`, its `The line` part derived as the Ask step
    derives it (--line-title, then bda.one_line())."""
    import board_decision_answer as bda
    import wc_message_parts as mp
    options = bda.options_text([{"key": "a", "summary": "first"}, {"key": "b", "summary": "second"}])
    return mp.render_question({"line": bda.one_line(bbl.title_for(match.group(2), prefix="")),
                               "options": options, "evidence": "- `docs`: not an option"},
                              match.group(1))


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
    if "pr_states" in case:  # specs/139: {pr: state}; an absent PR is unreadable
        base["pr_states"] = case["pr_states"]
    if "active_runs" in case:
        base["active_runs"] = case["active_runs"]
    if "pr_branches" in case:  # {pr: head branch}, read with the PR's state
        base["pr_branches"] = case["pr_branches"]
    base["tracking_issues"] = base["tracking_issues"] + case.get("extra_issues", [])
    base["comments"] = [
        {"created_at": "2026-01-0{0}T00:00:00Z".format(n + 1),
         # The sentence around a marker, when the fixture gives one.
         "body": (entry[4] + "\n\n" if len(entry) > 4 else "") + bim.write_marker(entry[0], 0, entry[2] if len(entry) > 2 else None, None, None,
                                  line=entry[1], outcome_reason=entry[3] if len(entry) > 3 else None),
         "user": {"login": base["bot_login"], "type": "Bot"}}
        for n, entry in enumerate(case.get("markers", []))]
    # App-authored one-decision records (specs/149): raw comment bodies; a
    # `"by"` other than the App logs the comment as that person's.
    import board_decision_answer as bda
    for entry in case.get("extra_comments", []):
        base["comments"].append({
            "created_at": entry.get("at", "2026-02-01T00:00:00Z"),
            # `{KEY:text}` stands for bda.text_key("text"), a hash a fixture cannot spell;
            # `{QUESTION:id:text}` for the question render_question() posts about the
            # line `text` (as board-loop.yml's Ask step renders it).
            "body": re.sub(r"\{KEY:([^}]*)\}", lambda m: bda.text_key(m.group(1)),
                           re.sub(r"\{QUESTION:([^:}]*):([^}]*)\}", _question_body, entry["body"])),
            "user": {"login": entry.get("by", base["bot_login"]),
                     "type": "Bot" if entry.get("by", base["bot_login"]) == base["bot_login"] else "User"}})
    actual = fn(base)
    want = dict(case["expect"])
    errors = []
    if any(entry[0] in bbl.PROOF_STEPS and len(entry) > 2 and entry[2] for entry in case.get("markers", [])):
        # The prove job names no PR on its markers (prove_marker_errors()); a
        # fixture that did hid the 2026-12-22 stall from this gate (#889).
        errors.append("a prove or proven marker in a fixture names a PR, which the prove job never writes")
    if want.pop("line_id_minted", False):
        if not re.fullmatch(r"bl-[0-9a-f]{8}", actual.get("line_id") or ""):
            errors.append("minted id {0!r}".format(actual.get("line_id")))
        actual = dict(actual, line_id=None)
    for key, value in want.items():
        if actual.get(key) != value:
            errors.append("{0}: got {1!r}, want {2!r}".format(key, actual.get(key), value))
    return "; ".join(errors) or None


# specs/139 FR-013: the decision table's axes. Marker names map to one loop
# marker step; "none" and "let-go" carry no qualifying step.
TABLE_LINE_STATES = ("in-progress", "held")
TABLE_MARKERS = {"none": None, "active": "review", "awaiting": "awaiting-merge",
                 "held": "stalled", "merged": "merged", "let-go": "recovered"}
TABLE_PR_STATES = ("open", "merged", "closed", "unreadable", "none")
TABLE_OUTCOMES = ("resume", "claimed-outside", "release", "tick", "wait", "unrecorded-hold")


def table_outcome(decision, line_id):
    """The one outcome a decision gave `line_id`, read from its outputs;
    ValueError when the outputs name it twice."""
    hits = []
    if line_id in decision.get("claimed_outside", []):
        hits.append("claimed-outside")
    if line_id in decision.get("unrecorded_holds", []):
        hits.append("unrecorded-hold")
    hits += [r["action"] for r in decision.get("recover", []) if r["line_id"] == line_id]
    if decision.get("action") == "resume" and decision.get("line_id") == line_id:
        hits.append("resume")
    if len(hits) > 1:
        raise ValueError("{0} has several outcomes {1!r}".format(line_id, hits))
    return hits[0] if hits else "wait"


def run_recovery_table(case):
    """FR-013/SC-005: every line state x marker x PR state cell has exactly
    one fixture outcome, and decide_line_item() gives it."""
    import board_item_marker as bim
    errors = []
    rows = case["rows"]
    line_id = "bl-0a1b2c3d"
    for line_state in TABLE_LINE_STATES:
        for marker_name, step in TABLE_MARKERS.items():
            row = rows.get("{0}/{1}".format(line_state, marker_name))
            if not isinstance(row, dict):
                errors.append("no fixture row for {0}/{1}".format(line_state, marker_name))
                continue
            for extra in sorted(set(row) - set(TABLE_PR_STATES)):
                errors.append("{0}/{1}: unknown PR state {2!r}".format(line_state, marker_name, extra))
            for pr_state in TABLE_PR_STATES:
                want = row.get(pr_state)
                cell = "{0}/{1}/{2}".format(line_state, marker_name, pr_state)
                if want not in TABLE_OUTCOMES:
                    errors.append("{0}: no fixture outcome (got {1!r})".format(cell, want))
                    continue
                note = "" if line_state == "in-progress" else " reason"
                body = "- [ ] a [wc:{0} {1}{2}]\n".format(line_id, line_state, note)
                pr = 7 if pr_state != "none" else None
                comments = []
                if step is not None:
                    comments.append({"created_at": "2026-01-01T00:00:00Z",
                                     "body": bim.write_marker(step, 0, pr, None, None, line=line_id),
                                     "user": {"login": "bot[bot]", "type": "Bot"}})
                states = {"7": pr_state} if pr_state in ("open", "merged", "closed") else {}
                try:
                    got = table_outcome(bbl.decide_line_item({
                        "tracking_issues": [{"number": 889, "title": "Maintenance backlog",
                                             "labels": [{"name": "disposition:tracking"}], "state": "OPEN",
                                             "author": {"login": "owner"}, "authorAssociation": "OWNER",
                                             "body": body}],
                        "comments": comments, "bot_login": "bot[bot]", "issue_selected": True,
                        "pr_states": states, "active_runs": []}), line_id)
                except ValueError as exc:
                    got = str(exc)
                if got != want:
                    errors.append("{0}: got {1!r}, want {2!r}".format(cell, got, want))
    for key in sorted(set(rows) - {"{0}/{1}".format(s, m) for s in TABLE_LINE_STATES for m in TABLE_MARKERS}):
        errors.append("fixture row {0!r} is not a cell of the table".format(key))
    return "; ".join(errors) or None


def run_recovery_text(case):
    """FR-014: every note and recovery record the decision gives names the
    line id and the PR and carries no closing keyword."""
    import board_item_marker as bim
    line_id = "bl-0a1b2c3d"
    decision = bbl.decide_line_item({
        "tracking_issues": [{"number": 889, "title": "Maintenance backlog",
                             "labels": [{"name": "disposition:tracking"}], "state": "OPEN",
                             "author": {"login": "owner"}, "authorAssociation": "OWNER",
                             "body": "- [ ] a [wc:{0} in-progress]\n".format(line_id)}],
        "comments": [{"created_at": "2026-01-01T00:00:00Z",
                      "body": bim.write_marker(case.get("step", "review"), 0, 7, None, None, line=line_id),
                      "user": {"login": "bot[bot]", "type": "Bot"}}],
        "bot_login": "bot[bot]", "issue_selected": True,
        "pr_states": {"7": case["pr_state"]}, "active_runs": case.get("active_runs", []),
        "pr_branches": case.get("pr_branches", {})})
    errors = []
    texts = list(decision["notes"])
    if case.get("expect_no_note"):
        # The round-3 review of #1517: a line the loop still works says
        # nothing about its open PR, run after run.
        return None if not texts else "routine line noted: {0!r}".format(texts)
    if not texts:
        errors.append("no note for PR state {0!r}".format(case["pr_state"]))
    for text in texts:
        if line_id not in text or "#7" not in text:
            errors.append("note does not name the line and PR: {0!r}".format(text))
        if bbl.closing_keyword_hits("", text, []):
            errors.append("note carries a closing keyword: {0!r}".format(text))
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
LINE_STEP = "Take a Maintenance backlog line when no issue is waiting (FR-001)"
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


CLOSE_GUARD = "board_backlog_lines.py --backlog-close-guard"


def unchecked_backlog_closes(run_text):
    """`gh issue close` lines of a run: block with no backlog close guard on
    the same line or in the six lines above it (the round-4 review of
    #1517: no close path may close the Maintenance backlog issue)."""
    lines = run_text.split("\n")
    bad = []
    for number, line in enumerate(lines):
        if "gh issue close" not in line or line.lstrip().startswith("#"):
            continue
        if not any(CLOSE_GUARD in text for text in lines[max(0, number - 6):number + 1]):
            bad.append(line.strip())
    return bad


def _stub_gh(tmp, routes):
    """A `gh` on PATH that prints routes[args] (a file's text) or fails,
    logging every call to tmp/calls."""
    import stat
    script = ["#!/bin/bash", 'printf \'%s\\n\' "$*" >> "{0}"'.format(os.path.join(tmp, "calls")), 'case "$*" in']
    for number, (pattern, text) in enumerate(routes.items()):
        body = os.path.join(tmp, "route-{0}".format(number))
        with open(body, "w", encoding="utf-8") as fh:
            fh.write(text)
        script.append('  {0}) cat "{1}" ;;'.format(pattern, body))
    script += ['  "issue comment "*) ;;', "  *) exit 1 ;;", "esac", ""]
    path = os.path.join(tmp, "gh")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(script))
    os.chmod(path, os.stat(path).st_mode | stat.S_IEXEC)
    open(os.path.join(tmp, "calls"), "a").close()


BACKLOG_ISSUE = {"number": 889, "title": "Maintenance backlog", "state": "open",
                 "labels": [{"name": "disposition:tracking"}]}
ORDINARY_ISSUE = {"number": 12, "title": "a defect", "state": "open", "labels": [{"name": "bug"}]}


def close_guard_errors():
    """The round-4 review of #1517: `--backlog-close-guard` refuses the
    backlog issue with no line id and an issue it cannot read, and passes
    an ordinary issue, and the backlog issue under a line id."""
    import subprocess
    import tempfile
    script = os.path.join(HERE, "board_backlog_lines.py")
    cases = [("the backlog issue, no line id", BACKLOG_ISSUE, None, 1),
             ("the backlog issue under a line id", BACKLOG_ISSUE, "bl-0a1b2c3d", 0),
             ("an ordinary issue", ORDINARY_ISSUE, None, 0),
             ("an issue that cannot be read", None, None, 1)]
    errors = []
    for name, issue, line_id, want in cases:
        with tempfile.TemporaryDirectory(prefix="bbl-guard-") as tmp:
            number = (issue or {}).get("number", 889)
            routes = {}
            if issue is not None:
                routes['"api repos/o/r/issues/{0}"'.format(number)] = json.dumps(issue)
            _stub_gh(tmp, routes)
            env = dict(os.environ, PATH=tmp + os.pathsep + os.environ["PATH"], GITHUB_REPOSITORY="o/r")
            env.pop("BOARD_LINE_ID", None)
            if line_id:
                env["BOARD_LINE_ID"] = line_id
            proc = subprocess.run([sys.executable, script, "--backlog-close-guard", str(number)], env=env,
                                  capture_output=True, text=True, timeout=60)
        if proc.returncode != want:
            errors.append("--backlog-close-guard on {0}: exit {1}, want {2} ({3})".format(
                name, proc.returncode, want, proc.stderr.strip()[-200:]))
    return errors


def prove_gate_step(path=BOARD_LOOP):
    """(prove-gate's gate step run text, the workflow's top-level env)."""
    import yaml
    doc = yaml.safe_load(read_workflow_text(path))
    job = (doc.get("jobs") or {}).get("prove-gate", {})
    step = next((st for st in job.get("steps") or [] if st.get("id") == "gate"), {})
    return step.get("run") or "", doc.get("env") or {}


def prove_gate_shell(path=BOARD_LOOP):
    """The runner's argv template ({0} = script file) for prove-gate's gate
    step, from the one home of the shell mapping (wc_shell_harness)."""
    import yaml
    from wc_shell_harness import production_shell
    doc = yaml.safe_load(read_workflow_text(path))
    job = (doc.get("jobs") or {}).get("prove-gate", {})
    step = next((st for st in job.get("steps") or [] if st.get("id") == "gate"), {})
    return production_shell(step, job, doc)


def prove_gate_dispatch_errors(run_text=None):
    """The round-4 review of #1517: runs prove-gate's gate step as a
    directed workflow_dispatch prove aimed at the backlog issue, with gh
    stubbed. A line-born PR's proof is a line proof (line-id set, eligible,
    no second tick); a PR naming the backlog issue as an ordinary item
    never enters prove, even when an issue-path marker sits on it."""
    import subprocess
    import tempfile
    import board_item_marker as bim
    if run_text is None:
        run_text, top_env = prove_gate_step()
    else:
        top_env = prove_gate_step()[1]
    if not run_text:
        return ["board-loop.yml's prove-gate has no `gate` step"]
    pr_owned = {"number": 7, "merged": True, "labels": [{"name": "board:owned"}],
                "head": {"repo": {"full_name": "o/r"}, "ref": "fix/889-bl-0a1b2c3d"}}
    line_marker = {"created_at": "2026-01-01T00:00:00Z", "user": {"login": "bot[bot]", "type": "Bot"},
                   "body": bim.write_marker("merged", 0, 7, None, None, line="bl-0a1b2c3d")}
    issue_marker = {"created_at": "2026-01-02T00:00:00Z", "user": {"login": "bot[bot]", "type": "Bot"},
                    "body": "<!-- wing-commander-board-item: {0} -->".format(json.dumps(
                        {"step": "merged", "round": 0, "pr": 7, "branch": None, "base_sha": None}))}
    cases = [
        ("a line-born PR", bbl.pr_reference(889, "bl-0a1b2c3d"), [line_marker],
         {"line-id": "bl-0a1b2c3d", "eligible": "true"}),
        ("a PR naming the backlog issue as an item", "Board item: #889", [line_marker, issue_marker],
         {"line-id": None, "eligible": None}),
    ]
    errors = []
    for name, body, comments, want in cases:
        with tempfile.TemporaryDirectory(prefix="bbl-prove-gate-") as tmp:
            _stub_gh(tmp, {
                '"api repos/o/r/pulls/7"': json.dumps(dict(pr_owned, body=body)),
                '"api repos/o/r/issues/889/comments --paginate --jq "*': "".join(
                    json.dumps(c) + "\n" for c in comments),
                '"api repos/o/r/issues/889"': json.dumps(BACKLOG_ISSUE),
            })
            out = os.path.join(tmp, "out")
            env = dict(os.environ, PATH=tmp + os.pathsep + os.environ["PATH"], GITHUB_REPOSITORY="o/r",
                       EVENT_NAME="workflow_dispatch", PR_NUMBER="7", DIRECTED_ISSUE="889",
                       BOT_LOGIN="bot[bot]", RUNNER_TEMP=tmp, GITHUB_OUTPUT=out,
                       GITHUB_STEP_SUMMARY=os.path.join(tmp, "summary"),
                       GITHUB_EVENT_PATH=os.path.join(tmp, "event.json"), PR_BODY="", MERGED_EVENT="",
                       BOARD_PR_OWNED_JQ=top_env.get("BOARD_PR_OWNED_JQ", ""))
            env.pop("BOARD_LINE_ID", None)
            script = os.path.join(tmp, "gate-step.sh")
            with open(script, "w", encoding="utf-8") as fh:
                fh.write(run_text)
            argv = [a.format(script) for a in prove_gate_shell()]
            proc = subprocess.run(argv,
                                  cwd=os.path.dirname(os.path.dirname(HERE)), env=env,
                                  capture_output=True, text=True, timeout=120)
            outputs = {}
            if os.path.exists(out):
                with open(out, encoding="utf-8") as fh:
                    for line in fh.read().splitlines():
                        key, _sep, value = line.partition("=")
                        outputs[key] = value
            with open(os.path.join(tmp, "calls"), encoding="utf-8") as fh:
                closes = [c for c in fh.read().splitlines() if c.startswith("issue close")]
        got = {"line-id": outputs.get("line-id") or None, "eligible": outputs.get("eligible")
               if outputs.get("eligible") == "true" else None}
        if got != want or closes:
            errors.append("prove-gate on a directed prove of {0}: got {1!r}, want {2!r} (exit {3}: {4})".format(
                name, got, want, proc.returncode, proc.stderr.strip()[-300:]))
    return errors


def board_loop_wiring(path=BOARD_LOOP):
    """specs/121 T034 and FR-020's gating, over board-loop.yml itself."""
    import yaml
    doc = yaml.safe_load(read_workflow_text(path))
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
    for job_name, job in jobs.items():
        for step in job.get("steps") or []:
            for line in unchecked_backlog_closes(step.get("run") or ""):
                errors.append("{0}/{1} closes an issue without board_backlog_lines.py --backlog-close-guard "
                              "first (round-4 review of #1517): {2}".format(
                                  job_name, step.get("name") or step.get("id"), line))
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
        # specs/139 FR-012 (CLAUDE.md "Shared logic has exactly one home"):
        # the marker and PR-state rule is decide_line_item() alone; the
        # step reads the live PR states and acts on `recover[]`, and may
        # not decide on a PR's state itself.
        run = line_step.get("run") or ""
        if '{op: "line-item"' not in run or "recover[]" not in run:
            errors.append("select's line step does not take its decision and `recover[]` from "
                          "board_backlog_lines.decide_line_item() (specs/139 FR-012)")
        # FR-005: a claim whose first marker cannot be rendered or posted is
        # released again in the same run, before the step ends.
        claim_at = run.find('--step triage --line "$line_id"')
        if claim_at < 0 or run.count('unclaim "$line_id"') < 2 or run.find('unclaim "$line_id"', claim_at) < 0:
            errors.append("select's line step does not release a claim whose first marker could not "
                          "be rendered or posted (specs/139 FR-005)")
        # The round-4 review of #1517: the merged-line wait reads every
        # page of board-loop's non-completed runs, workflow_dispatch prove
        # runs included, never the displacement step's 50-row
        # pull_request-only list, which can drop an older active run.
        if ("board-displacement-runs.json" in run or "actions/workflows/board-loop.yml/runs" not in run
                or "--paginate" not in run[run.find("actions/workflows/board-loop.yml/runs") - 200:][:400]
                or '{op: "active-runs"' not in run):
            errors.append("select's line step does not read board-loop's active runs in full through "
                          "board_backlog_lines.active_run_summary() (round-4 review of #1517)")
        for copy in ("tick_if_merged", '"$pr_state" = "merged"', '"$pr_state" = "closed"',
                     "'.merged'", "--jq '.merged'"):
            if copy in run:
                errors.append("select's line step carries its own PR-state decision ({0}) -- the "
                              "rule is decide_line_item()'s (specs/139 FR-012)".format(copy))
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
# A directed dispatch names its own issue and never takes a line, so a
# failed line step does not hold it (review of #1483).
ITEM_FAIL_IF = ("${{ !cancelled() && steps.item.outputs.stood-down == 'true' "
                "&& inputs.directed-issue == '' }}")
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


def recovery_case_block(path=BOARD_LOOP):
    """The select job's recovery `case "$ract" in ... esac` block, as bash."""
    import yaml
    doc = yaml.safe_load(read_workflow_text(path))
    for step in (doc.get("jobs") or {}).get("select", {}).get("steps") or []:
        match = re.search(r'(?ms)^([ \t]*)case "\$ract" in\n.*?^\1esac\n', step.get("run") or "")
        if match:
            return match.group(0)
    return None


def recovery_tick_writes(requests):
    """The backlog bodies written when the select job's logged JSON
    `requests` run through this script's own main(), in order, against a
    backlog holding the one claimed line; the last body is run once more, as a
    retry would, and must be written no further."""
    import contextlib
    import io
    import board_backlog_edit as bbe
    parsed, decoder, rest = [], json.JSONDecoder(), requests.strip()
    while rest.startswith("{"):
        request, end = decoder.raw_decode(rest)
        parsed.append(request)
        rest = rest[end:].strip()
    writes, store = [], {"body": "- [ ] a [wc:bl-0a1b2c3d in-progress]"}
    saved = (bbe.gh_fetch, bbe.gh_write, bbe.gh_comment, sys.argv, sys.stdin)

    def write(_issue, body):
        store["body"] = body
        writes.append(body)

    bbe.gh_fetch, bbe.gh_write, bbe.gh_comment = lambda _i: store["body"], write, lambda _i, _b: None
    sys.argv = ["board_backlog_lines.py"]
    try:
        for request in parsed + parsed[-1:]:
            sys.stdin = io.StringIO(json.dumps(request))
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                try:
                    bbl.main()
                except SystemExit as exc:
                    writes.append("exit {0}".format(exc.code))
    finally:
        bbe.gh_fetch, bbe.gh_write, bbe.gh_comment, sys.argv, sys.stdin = saved
    return writes


def tick_dispatch_errors(block=None):
    """Round 2 and the round-3 review of #1517: the recovery tick drives its
    proof run only when the tick printed "applied". Runs the select job's
    own recovery block with python3 and gh stubbed, once with the tick
    standing down and once applied, and counts the `gh workflow run` calls."""
    import subprocess
    import tempfile
    if block is None:
        block = recovery_case_block()
    if block is None:
        return ['board-loop.yml\'s select job has no recovery `case "$ract" in` block']
    prelude = (
        'python3() {\n'
        '  if [ "${1:-}" = ".github/scripts/board_item_marker.py" ]; then echo marker; return 0; fi\n'
        '  cat >/dev/null; printf \'%s\\n\' "$STUB_TICK"\n'
        '}\n'
        'gh() { printf \'gh %s\\n\' "$*" >> "$CALLS"; }\n'
        'backlog=889; rid=bl-0a1b2c3d; rpr=7; ract=tick; rproof=true; rproof_url=https://run/1; rnot_proven=\n'
        'for _once in 1; do\n')
    errors = []
    # specs/121 FR-011: a tick recovered from a prove marker carries the
    # outcome the prove job could not note, in the tick's own write; a proven
    # one gets no note.
    noting = prelude.replace("cat >/dev/null;", 'cat >> "$CALLS";').replace("rproof=true", "rproof=false")
    for reason in ("nothing-reaches", ""):
        with tempfile.TemporaryDirectory(prefix="bbl-note-") as tmp:
            calls = os.path.join(tmp, "calls")
            open(calls, "w").close()
            env = dict(os.environ, STUB_TICK='"applied"', CALLS=calls, RUN_TOKEN="t",
                       GITHUB_REPOSITORY="o/r", GITHUB_STEP_SUMMARY=os.path.join(tmp, "summary"))
            subprocess.run(["bash", "-c", noting.replace("rnot_proven=\n", "rnot_proven=" + reason + "\n")
                            + block + "done\n"], env=env, capture_output=True, text=True, timeout=60)
            with open(calls, encoding="utf-8") as fh:
                log = fh.read()
        # One write carries both: a note written after the tick can fail, and
        # a ticked line is never looked at again.
        want = "- [x] a [wc:bl-0a1b2c3d fixed by #7 decided: merged; the merge run did not tick it{0}]{1}".format(
            " not-proven: " + reason if reason else "", " [run](https://run/1)" if reason else "")
        writes = recovery_tick_writes(log)
        if writes != [want] or "gh workflow run" in log:
            errors.append("board-loop.yml's recovery tick with a recorded proof outcome {0!r} wrote {1!r}, "
                          "want the one write {2!r}; it asked for {3!r}".format(reason, writes, want, log[-400:]))
    for tick_out, want in (('"stand_down"', 0), ('"failed"', 0), ('"applied"', 1)):
        with tempfile.TemporaryDirectory(prefix="bbl-tick-") as tmp:
            calls = os.path.join(tmp, "calls")
            env = dict(os.environ, STUB_TICK=tick_out, CALLS=calls, RUN_TOKEN="t",
                       GITHUB_REPOSITORY="o/r", GITHUB_STEP_SUMMARY=os.path.join(tmp, "summary"))
            open(calls, "w").close()
            proc = subprocess.run(["bash", "-c", prelude + block + "done\n"], env=env,
                                  capture_output=True, text=True, timeout=60)
            with open(calls, encoding="utf-8") as fh:
                dispatched = [c for c in fh.read().splitlines() if c.startswith("gh workflow run")]
        if len(dispatched) != want:
            errors.append("board-loop.yml's recovery tick drove {0} proof run(s) when the tick printed {1}, "
                          "want {2} (exit {3}: {4})".format(len(dispatched), tick_out, want, proc.returncode,
                                                            proc.stderr.strip()[-200:]))
    return errors


def prove_marker_errors(text=None):
    """#889: _line_markers() gives a prove or proven marker the PR of the
    marker before it because board-loop.yml writes none on them, and the
    resume step reads "prove with no PR" as a merged fix awaiting its proof.
    Every render of the two steps in board-loop.yml, read whole across its
    continued lines, must still name no PR."""
    text = read_workflow_text(BOARD_LOOP) if text is None else text
    calls = re.findall(r"board_item_marker\.py\"? --step (?:prove|proven)\b(?:[^\n]*\\\n)*[^\n]*", text)
    if not calls:
        return ["board-loop.yml renders no prove or proven marker, so nothing ties the fixtures to it"]
    return ["board-loop.yml writes a PR on a prove-job marker: {0!r}".format(" ".join(call.split())[:160])
            for call in calls if re.search(r"--pr\b", call)]


def proof_link_errors(text=None):
    """specs/121 FR-011: _proof_run_url() reads the proof run's link from the
    prove job's own comment, so each arm of "Record the proof outcome" named
    in LINKED_PROOF_REASONS must post $RUN_URL ahead of its marker."""
    text = read_workflow_text(BOARD_LOOP) if text is None else text
    errors = []
    for reason in bbl.LINKED_PROOF_REASONS:
        arm = re.search(r"(?ms)^ *{0}\)\n(.*?)^ *;;$".format(re.escape(reason)), text)
        if not arm or not re.search(r'"\$RUN_URL" "\$marker"', arm.group(1)):
            errors.append("board-loop.yml's {0} proof comment does not link the proof run before its "
                          "marker".format(reason))
    # The same step's `url=` arm is the other list of linked outcomes; an
    # outcome added to one alone loses its link on a recovered line.
    arm = re.search(r'case "\$reason" in ([a-z|-]+)\) url="\$RUN_URL"', text)
    if not arm or sorted(arm.group(1).split("|")) != sorted(bbl.LINKED_PROOF_REASONS):
        errors.append("board-loop.yml links the proof run for {0}, LINKED_PROOF_REASONS names {1}".format(
            arm.group(1) if arm else "no outcome", "|".join(bbl.LINKED_PROOF_REASONS)))
    return errors


def claim_write_errors(script=None):
    """A claim whose write failed ends the line step red, so the run is not
    one more green run that did nothing (#889); a claim whose line went away
    in the meantime (stand_down) takes nothing and stays green; an applied
    one hands the line on."""
    import subprocess
    import tempfile
    from wc_shell_harness import step_shell
    if script is None:
        with open(os.path.join(HERE, "board-loop-steps", "select-line.sh"), encoding="utf-8") as fh:
            script = fh.read()
    start = script.rfind('case "$action" in')
    if start < 0 or "  claim)\n" not in script[start:]:
        return ["select-line.sh has no final claim block"]
    prelude = (
        'set -uo pipefail\n'
        'python3() {\n'
        '  if [ "${1:-}" = ".github/scripts/board_item_marker.py" ]; then echo marker; return 0; fi\n'
        '  cat >/dev/null; printf \'%s\\n\' "$STUB_CLAIM"; return "$STUB_RC"\n'
        '}\n'
        'gh() { :; }\n'
        'unclaim() { echo "unclaimed $1"; return "$STUB_UNCLAIM"; }\n'
        'action=claim; backlog=889; line_id=bl-0a1b2c3d; release_pending=false; reason=\n'
        'decision="$STUB_DECISION"\n')
    errors = []
    fresh = '{"text": "a line", "answered": null}'
    answered = '{"text": "a line", "answered": {"option": "a", "answer": 5}}'
    # `released`: a failed fresh claim may have landed unread, so it is
    # released (specs/139 FR-005); an answered line's would lose its answer.
    # Its error names the answer instead.
    for claim, rc, want_exit, handed_on, decision, unclaim_rc, released in (
            ('"failed"', 1, 1, False, fresh, 0, True), ("", 1, 1, False, fresh, 0, True),
            ("", 1, 1, False, fresh, 1, True), ("", 1, 1, False, answered, 0, False),
            ('"stand_down"', 0, 0, False, fresh, 0, False), ('"applied"', 0, 0, True, fresh, 0, False)):
        with tempfile.TemporaryDirectory(prefix="bbl-claim-") as tmp:
            output = os.path.join(tmp, "output")
            open(output, "w").close()
            env = dict(os.environ, STUB_CLAIM=claim, STUB_RC=str(rc), GITHUB_REPOSITORY="o/r",
                       STUB_DECISION=decision, STUB_UNCLAIM=str(unclaim_rc),
                       GITHUB_STEP_SUMMARY=os.path.join(tmp, "summary"), GITHUB_OUTPUT=output)
            step = os.path.join(tmp, "step.sh")
            with open(step, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(prelude + script[start:])
            # Under the step's own shell, whose -e is the one the step's
            # `run:` hands select-line.sh.
            proc = subprocess.run([a.format(step) for a in step_shell(BOARD_LOOP, LINE_STEP)], env=env,
                                  capture_output=True, text=True, timeout=60)
            with open(output, encoding="utf-8") as fh:
                got = "line-id=bl-0a1b2c3d" in fh.read()
        if proc.returncode != want_exit or got != handed_on or (want_exit and "::error::" not in proc.stdout):
            errors.append("select-line.sh with a claim that printed {0!r} (exit {1}): step exit {2}, line handed "
                          "on {3}; want exit {4}, {5}: {6}".format(
                              claim, rc, proc.returncode, got, want_exit, handed_on, proc.stderr.strip()[-200:]))
        if ("unclaimed bl-0a1b2c3d" in proc.stdout) != released or \
                ("may be left claimed" in proc.stdout) != bool(unclaim_rc or (rc and decision == answered)) or \
                ("answered a 5" in proc.stdout) != bool(rc and decision == answered):
            errors.append("select-line.sh with a claim that printed {0!r} for {1} (release exit {2}) said: "
                          "{3!r}".format(claim, decision, unclaim_rc, proc.stdout[-300:]))
    return errors


def release_render_errors(block=None):
    """The round-4 review of #1517: a recovered marker that cannot be
    rendered skips that one release and the step goes on (the other
    recoveries, then the claim or resume); it never ends the line step. A
    marker that renders is released and posted with that marker."""
    import subprocess
    import tempfile
    if block is None:
        block = recovery_case_block()
    if block is None:
        return ['board-loop.yml\'s select job has no recovery `case "$ract" in` block']
    prelude = (
        'python3() {\n'
        '  if [ "${1:-}" = ".github/scripts/board_item_marker.py" ]; then\n'
        '    [ "$RENDER" = ok ] || return 1; echo "<!-- rendered-marker -->"; return 0; fi\n'
        '  cat >/dev/null; printf \'"applied"\\n\'\n'
        '}\n'
        'gh() { printf \'gh %s\\n\' "$*" >> "$CALLS"; }\n'
        'unclaim() { printf \'unclaim %s\\n\' "$1" >> "$CALLS"; }\n'
        'backlog=889; rid=bl-0a1b2c3d; rpr=7; ract=release; rproof=false\n'
        'for _once in 1 2; do\n')
    errors = []
    for render in ("fails", "ok"):
        with tempfile.TemporaryDirectory(prefix="bbl-release-") as tmp:
            calls = os.path.join(tmp, "calls")
            open(calls, "w").close()
            env = dict(os.environ, CALLS=calls, RUN_TOKEN="t", GITHUB_REPOSITORY="o/r", RENDER=render,
                       RUNNER_TEMP=tmp, GITHUB_STEP_SUMMARY=os.path.join(tmp, "summary"))
            proc = subprocess.run(["bash", "-c", prelude + block + "done\necho step-went-on\n"], env=env,
                                  capture_output=True, text=True, timeout=60)
            with open(calls, encoding="utf-8") as fh:
                made = fh.read().splitlines()
        if proc.returncode != 0 or "step-went-on" not in proc.stdout:
            errors.append("board-loop.yml's recovery release ended the line step when its recovered marker "
                          "{0} to render (exit {1})".format(render, proc.returncode))
        if render == "fails" and made:
            errors.append("board-loop.yml's recovery release acted with no recovered marker: {0!r}".format(made))
        if render == "ok" and (sum(c.startswith("unclaim ") for c in made) != 2
                               or "\n".join(made).count("rendered-marker") != 2
                               or sum(c.startswith("gh issue comment ") for c in made) != 2):
            errors.append("board-loop.yml's recovery release did not release and post its rendered marker: "
                          "{0!r}".format(made))
    return errors


def run(fixtures=None, verbose=True):
    failures = 0
    if fixtures is None:
        for error in (release_render_errors() + close_guard_errors() + prove_gate_dispatch_errors()):
            failures += 1
            print("::error::verify-board-backlog-lines: {0}".format(error))
        for error in tick_dispatch_errors() + prove_marker_errors() + proof_link_errors() + claim_write_errors():
            failures += 1
            print("::error::verify-board-backlog-lines: {0}".format(error))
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
    # #889: a PR written on a prove-job marker must fail its check, as must
    # a claim whose failed write ends the step green.
    pr_named = "board_item_marker.py --step prove \\\n  --outcome-reason x \\\n  --pr 7)\"\n"
    nested = "board_item_marker.py --step prove --outcome-reason \"$(jq -r .r)\" --pr 7)\"\n"
    # Beside a plain render, as in board-loop.yml, so only the misread fails.
    quoted = ("board_item_marker.py --step proven)\"\n"
              "board_item_marker.py\" --step prove --pr 7)\"\n")
    if not prove_marker_errors(quoted):
        print("::error::verify-board-backlog-lines --self-test: a snapshot-path prove render is not read")
        return 1
    if not proof_link_errors(read_workflow_text(BOARD_LOOP).replace('"$RUN_URL" "$marker"', '"$marker"')):
        print("::error::verify-board-backlog-lines --self-test: a proof comment with no run link passes")
        return 1
    if not proof_link_errors(read_workflow_text(BOARD_LOOP).replace(
            "failure|not-started|unfinished) url=", "failure|not-started|unfinished|displaced) url=")):
        print("::error::verify-board-backlog-lines --self-test: a linked proof outcome the reader does not "
              "know passes")
        return 1
    if not prove_marker_errors(pr_named) or not prove_marker_errors(nested) or prove_marker_errors(pr_named.replace("  --pr 7", "  -y")) \
            or not prove_marker_errors("nothing"):
        print("::error::verify-board-backlog-lines --self-test: the prove-marker check misreads a render")
        return 1
    with open(os.path.join(HERE, "board-loop-steps", "select-line.sh"), encoding="utf-8") as fh:
        line_step = fh.read()
    if not claim_write_errors(line_step.replace('if [ "$claim" = "failed" ]; then', "if false; then")):
        print("::error::verify-board-backlog-lines --self-test: a claim whose write failed can end green")
        return 1
    # #557: each way back to reading a failed line step as "no line
    # claimed" must fail the wiring check.
    workflow = read_workflow_text(BOARD_LOOP)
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
        "a failed line step holds a directed dispatch":
            ("steps.item.outputs.stood-down == 'true' && inputs.directed-issue == '' }}",
             "steps.item.outputs.stood-down == 'true' }}"),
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
    # The round-3 review of #1517: the recovery block passes as it stands,
    # and fails once its proof dispatch is moved above the "applied" check.
    block = recovery_case_block()
    tick_arm = re.search(r"(?m)^[ \t]*tick\)\n", block or "")
    moved = None
    if tick_arm:
        moved = (block[:tick_arm.end()] + 'GH_TOKEN="$RUN_TOKEN" gh workflow run board-loop.yml '
                 '-f directed-stage=prove -f directed-pr="$rpr"\n' + block[tick_arm.end():])
    if tick_dispatch_errors(block) or moved is None or not tick_dispatch_errors(moved):
        print("::error::verify-board-backlog-lines --self-test: the recovery tick's proof-dispatch check "
              "misreads board-loop.yml's recovery block")
        return 1
    # The round-4 review of #1517: a close with no backlog guard above it
    # is caught, and the guarded forms pass.
    bare = 'gh issue comment "$N" --body x\ngh issue close "$N" -R "$R"\n'
    checked = ('python3 .github/scripts/board_backlog_lines.py --backlog-close-guard "$N" || exit 1\n'
               'gh issue close "$N" -R "$R"\n')
    if not unchecked_backlog_closes(bare) or unchecked_backlog_closes(checked):
        print("::error::verify-board-backlog-lines --self-test: the backlog close-guard check misreads a run block")
        return 1
    # ...and prove-gate's dispatch path, with its line derivation cut out,
    # is caught taking a line-born PR's proof as an issue proof.
    gate_run = prove_gate_step()[0]
    cut = re.sub(r'(?m)^(\s*)export BOARD_LINE_ID="\$\{line_ref#\* \}"\n(\s*fi\n\s*else\n)',
                 r"\1:\n\2", gate_run, count=1)
    if prove_gate_dispatch_errors(gate_run) or cut == gate_run or not prove_gate_dispatch_errors(cut):
        print("::error::verify-board-backlog-lines --self-test: the directed prove-gate check misreads "
              "prove-gate's gate step")
        return 1
    original = bbl.FENCE_RE
    try:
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

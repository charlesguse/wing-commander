#!/usr/bin/env python3
"""Gate (unnumbered) -- the feature health diagnosis observes and records
once per episode, and writes nothing else (specs/152-feature-health-diagnosis,
SC-001 to SC-010).

Checks (fixtures under fixtures/feature-diagnosis/):
  sequences  reports/sequences.json driven build by build: one record per
             episode (SC-001), none on a second run (SC-004)
  evidence   runs/failing.json through gather_one: every FR-004 item, the
             no-last-good case, an unreadable item (SC-002, SC-007)
  episodes   episodes/cases.json: first run, lost record, unreadable proof,
             reports unreadable, kill switch (SC-007)
  agent      agent/cases.json: forged markers, mentions, ungathered links,
             an entry for a feature not due (SC-010); agent failure, the
             board loop, the daily cap and the agent-day rule (SC-009)
  stale      builder staleness and the Board status staleness check
             (SC-006, SC-008) from board-body/cases.json
  workflow   wing-commander-feature-diagnosis.yml holds only the writes of
             FR-010 and gives the agent no write token (SC-005); workflow/
             cases.json are the negative fixtures
A self-check changes the code's input and confirms the fixtures notice.
"""
import datetime
import json
import os
import re
import sys
import traceback

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, HERE)
import wc_feature_diagnosis as fd  # noqa: E402

FIXTURES = os.path.join(HERE, "fixtures", "feature-diagnosis")
WORKFLOW = os.path.join(REPO, ".github", "workflows", "wing-commander-feature-diagnosis.yml")
# FR-010: the writes each job may hold, and nothing else.
ALLOWED_WRITES = {"gather": set(), "claim": {"issues"}, "agent": set(), "post": {"issues", "contents"}, "staleness": {"issues"}}
DISALLOWED_COMMANDS = ("gh workflow run", "gh run rerun", "gh run cancel", "gh pr merge", "gh pr close",
                       "gh pr edit", "gh issue close", "gh issue edit", "gh label", "gh variable set",
                       "git push", "gh api -X DELETE", "gh api --method DELETE")


def load(*parts):
    with open(os.path.join(FIXTURES, *parts), encoding="utf-8") as fp:
        return json.load(fp)


class StubIo:
    def __init__(self, backlog_error=None):
        self.comments, self.backlog, self.saves, self.backlog_error = [], [], 0, backlog_error
        self.episodes_before_post = None

    def posted_markers(self):
        out = set()
        for body in self.comments:
            out |= set(re.findall(r"<!-- ({0}:[^>]+?) -->".format(fd.RECORD_MARKER), body))
        return out

    def post_comment(self, body):
        self.comments.append(body)
        return "https://example.test/c/{0}".format(len(self.comments))

    def patch_comment(self, url, body):
        self.comments[int(url.rsplit("/", 1)[-1]) - 1] = body

    def add_backlog(self, line):
        if self.backlog_error:
            return self.backlog_error
        self.backlog.append(line)
        return None

    def save_episodes(self, episodes):
        self.saves += 1
        self.saved = json.loads(json.dumps(episodes))


def sequence(case):
    """Drive one fixture day by day through plan_run and post_records the way
    the workflow does; returns (records, io)."""
    start = datetime.date.fromisoformat(case["start"])
    reports, io, raw = [], StubIo(), None
    for i, state in enumerate(case["builds"]):
        date = (start + datetime.timedelta(days=i)).isoformat()
        if state is not None:
            states = {case["feature"]: {"state": state, "reason": ""}} if state not in ("healthy", "idle") else {}
            reports.insert(0, {"date": date, "states": states})
        markers = "some" if io.comments else "none"
        plan = fd.plan_run(raw, markers, reports[:2], set(), today=date)
        if plan["episodes"] is None:
            raise AssertionError("episodes unreadable on {0}: {1}".format(date, plan["skip"]))
        fd.post_records(plan["due"], {}, {"valid": {}, "invalid": {}}, "owner", io, plan["episodes"],
                        agent_ran=False)
        raw = fd.dump_episodes(plan["episodes"])
    return io, raw


def check_sequences(problems):
    for name, case in load("reports", "sequences.json").items():
        io, raw = sequence(case)
        starts = [re.search(r"{0}:[^:]+:(\S+) -->".format(fd.RECORD_MARKER), c).group(1) for c in io.comments]
        if len(io.comments) != case["expect_records"] or starts != case["expect_starts"]:
            problems.append("sequences/{0}: records {1}, want {2} at {3}".format(
                name, starts, case["expect_records"], case["expect_starts"]))
    # SC-004: a second run over the same reports and episode record posts nothing.
    case = load("reports", "sequences.json")["sc001"]
    io, raw = sequence(case)
    before = len(io.comments)
    again = fd.plan_run(raw, "some", [{"date": "2026-12-10", "states": {"demo": {"state": "failing", "reason": ""}}},
                                      {"date": "2026-12-09", "states": {"demo": {"state": "failing", "reason": ""}}}],
                        set(), today="2026-12-10")
    if again["due"]:
        problems.append("sc004: a second run over the same inputs produced {0}".format(again["due"]))
    del before


def stub_gh(responses, refuse=None, drop_run=None):
    def gh(path, method=None, fields=None):
        if refuse and refuse in path:
            raise RuntimeError("HTTP 403: refused")
        for key, body in responses.items():
            if key in path:
                if drop_run and key.endswith("/runs"):
                    body = {"workflow_runs": [r for r in body["workflow_runs"] if r["id"] != drop_run]}
                return body
        raise AssertionError("fixture has no response for {0}".format(path))
    return gh


def check_evidence(problems):
    fx = load("runs", "failing.json")
    ev = fd.gather_one(fx["entry"], fx["due"], "own/repo", datetime.datetime(2026, 12, 25), stub_gh(fx["responses"]))
    want = fx["expect"]
    got = {"last_good": ev.get("last_good", {}).get("id"), "first_bad": ev.get("first_bad", {}).get("id"),
           "jobs_good": len(ev.get("jobs_good") or []), "jobs_bad": len(ev.get("jobs_bad") or []),
           "annotations": len(ev.get("annotations") or []), "commits": len(ev.get("commits") or []),
           "open_prs": len(ev.get("open_prs") or []), "own_records": len(ev.get("own_records") or []),
           "unreadable": len(ev["unreadable_items"])}
    if got != want:
        problems.append("evidence/failing: got {0}, want {1}".format(got, want))
    text = "\n".join(fd.render_evidence(ev))
    for needle in ("runs/1", "runs/2", "Raise the timeout", "exit code 1", "pull/7", "c/1"):
        if needle not in text:
            problems.append("evidence/failing: rendered record lacks {0}".format(needle))
    ev = fd.gather_one(fx["entry"], fx["due"], "own/repo", datetime.datetime(2026, 12, 25),
                       stub_gh(fx["responses"], drop_run=fx["no_last_good"]["drop_run"]))
    if not ev.get(fx["no_last_good"]["expect_flag"]) or ev.get("last_good"):
        problems.append("evidence/no_last_good: the record invents or hides the missing last good run")
    ev = fd.gather_one(fx["entry"], fx["due"], "own/repo", datetime.datetime(2026, 12, 25),
                       stub_gh(fx["responses"], refuse=fx["unreadable_item"]["refuse"]))
    items = [u["item"] for u in ev["unreadable_items"]]
    if items != [fx["unreadable_item"]["expect_item"]]:
        problems.append("evidence/unreadable_item: {0}".format(items))
    rendered = fd.render_record({"feature": "demo", "state": "failing", "called_out_since": "2026-12-23"},
                                ev, None, "failed", "x", "owner")
    if "unreadable: annotations of job 21 — " not in rendered:
        problems.append("evidence/unreadable_item: the record does not name the unreadable item")
    for state in ("not running", "quiet", "unreadable"):
        e = fd.gather_one(fx["entry"], dict(fx["due"], state=state), "own/repo",
                          datetime.datetime(2026, 12, 25), stub_gh(fx["responses"]))
        if state == "not running" and not e.get("missed_cadence"):
            problems.append("evidence/not running: no missed cadence")
        if state == "quiet" and not e.get("runs"):
            problems.append("evidence/quiet: no runs since the signal")
        if state == "unreadable" and not e.get("last_readable_build"):
            problems.append("evidence/unreadable: no last readable build")


def check_stale_evidence(problems):
    """FR-004, FR-012 (MF-005, MF-007, MF-009): a stale builder whose nightly
    runs were all cancelled carries failing evidence naming the first
    cancelled run after the last good build; with no run since, not-running."""
    def run(i, day, conclusion):
        return {"id": i, "html_url": "https://example.test/runs/{0}".format(i), "created_at": "2026-12-{0:02d}T05:00:00Z".format(day),
                "run_started_at": "2026-12-{0:02d}T05:00:00Z".format(day), "conclusion": conclusion}
    entry = {"workflows": [{"file": "w.yml"}]}
    due = {"feature": "demo", "state": "stale", "called_out_since": "2026-12-25"}
    now = datetime.datetime(2026, 12, 25)
    base = {"/jobs": {"jobs": []}, "/commits": [], "/pulls": []}
    since = dict(base, **{"workflows/w.yml/runs": {"workflow_runs": [run(1, 1, "success"), run(2, 10, "cancelled"), run(3, 11, "cancelled")]}})
    ev = fd.gather_one(entry, due, "own/repo", now, stub_gh(since))
    if (ev.get("first_bad") or {}).get("id") != 2 or (ev.get("last_good") or {}).get("id") != 1:
        problems.append("stale-evidence/cancelled: first bad {0}, last good {1}; want run 2 after run 1".format(
            (ev.get("first_bad") or {}).get("id"), (ev.get("last_good") or {}).get("id")))
    none_since = dict(base, **{"workflows/w.yml/runs": {"workflow_runs": [run(1, 1, "success")]}})
    ev = fd.gather_one(entry, due, "own/repo", now, stub_gh(none_since))
    if ev.get("first_bad") or not ev.get("missed_cadence"):
        problems.append("stale-evidence/no-run-since: want not-running evidence")


def check_episodes(problems):
    for name, case in load("episodes", "cases.json").items():
        eps, status = fd.read_episodes(case["raw"], case["markers"])
        if not status.startswith(case["expect_status"]):
            problems.append("episodes/{0}: status {1!r}".format(name, status))
        if case.get("expect_notice") and case["expect_notice"] not in status:
            problems.append("episodes/{0}: the notice does not name the way back".format(name))
    report = {"date": "2026-12-24", "states": {"demo": {"state": "failing", "reason": ""}}}
    older = {"date": "2026-12-23", "states": {"demo": {"state": "failing", "reason": ""}}}
    skip = fd.plan_run(None, "some", [report, older], set())
    if skip["due"] or not skip["skip"] or "fresh_episode_record" not in skip["skip"]["why"]:
        problems.append("episodes/lost: a lost record must skip every feature and name the way back")
    fresh = fd.plan_run(None, "some", [report, older], set(), fresh=True)
    if [d["feature"] for d in fresh["due"]] != ["demo"]:
        problems.append("episodes/fresh: a fresh episode record must write one record for the due feature")
    unreadable = fd.plan_run("{}", "some", [], set())
    if unreadable["due"] or not unreadable["skip"]:
        problems.append("episodes/unreadable-file: must skip")
    no_reports = fd.plan_run(fd.dump_episodes({}), "some", [], {"feature health"}, last_good_run="2026-12-01",
                             today="2026-12-25")
    if [d["feature"] for d in no_reports["due"]] != ["feature health"] or not no_reports["skip"]:
        problems.append("episodes/reports-unreadable: only a stale builder is diagnosed, with the skip noticed")
    both = fd.plan_run(None, "some", [], {"feature health"})
    if both["due"]:
        problems.append("episodes/reports-and-record-unreadable: nothing may be diagnosed")
    paused = fd.plan_run(None, "none", [report, older], set(), paused=True)
    if paused["due"] or not paused["paused"] or paused["episodes"] is not None:
        problems.append("episodes/paused: the kill switch must stop every write")
    # SC-007: the episode record is created before any diagnosis record is posted.
    io = StubIo()
    plan = fd.plan_run(None, "none", [report, older], set())
    fd.post_records(plan["due"], {}, None, "owner", io, plan["episodes"], agent_ran=False)
    if not io.saves or "demo" not in io.saved:
        problems.append("episodes/first-run: the episode record was not saved")
    # FR-002 (MF-021): a manual build after the scheduled one is one day.
    manual = {"date": "2026-12-24", "states": {"demo": {"state": "failing", "reason": ""}}}
    same_day = fd.plan_run(None, "none", [manual, dict(manual)], set())
    if same_day["due"]:
        problems.append("episodes/same-day: two builds on one day were counted as two consecutive daily builds")
    # FR-012 (MF-008, MF-010): a stale builder read quiet is still stale.
    quiet = {"date": "2026-12-24", "states": {"merge evidence audit": {"state": "quiet", "reason": "no output"}}}
    quiet2 = {"date": "2026-12-23", "states": {"merge evidence audit": {"state": "quiet", "reason": "no output"}}}
    sq = fd.plan_run(None, "none", [quiet, quiet2], {"merge evidence audit"}, today="2026-12-25")
    if [d["state"] for d in sq["due"]] != ["stale"]:
        problems.append("episodes/stale-quiet: a stale builder reported quiet must be diagnosed as stale, got {0}".format(
            [d["state"] for d in sq["due"]]))
    # FR-004 (MF-022): a stale builder's episode starts the day it was first seen stale.
    old = {"date": "2026-12-20", "states": {}}
    seen = fd.plan_run(None, "none", [old], {"feature health"}, today="2026-12-25")
    if [d["called_out_since"] for d in seen["due"]] != ["2026-12-25"]:
        problems.append("episodes/stale-start: the episode did not start on the day the builder was first seen stale: {0}".format(
            seen["due"]))
    # an evidence item that cannot be read never reads as complete
    ev = {"unreadable_items": [{"item": "commits", "reason": "refused"}]}
    if "unreadable: commits — refused" not in fd.render_record(
            {"feature": "demo", "state": "failing", "called_out_since": "2026-12-23"}, ev, None, "failed", "x", "o"):
        problems.append("episodes/unreadable-evidence: record does not name the item")


def due_names(n):
    return [{"feature": "f{0}".format(i), "state": "failing", "called_out_since": "2026-12-{0:02d}".format(i + 1),
             "reason": "two-build", "fresh": False} for i in range(n)]


def check_agent(problems):
    cases = load("agent", "cases.json")
    f = cases["forged"]
    ok, bad = fd.validate_agent(f["raw"], f["due"], f["links"])
    cause = ok.get("demo", {})
    text = json.dumps(cause)
    if "other" in ok or "evil.test" in text or "<!--" in text or "@octocat" in text.replace("@\\u200b", ""):
        problems.append("agent/forged: an unsafe element survived validation: {0}".format(text))
    if "#99" in cause.get("cause", "") and "closes #99" in cause["cause"]:
        problems.append("agent/forged: a closing keyword is live")
    if cause.get("links") != ["https://example.test/runs/2"]:
        problems.append("agent/forged: links {0}".format(cause.get("links")))
    if "<!--" in fd.inert(f["evidence_text"]) or "fixes #12" in fd.inert(f["evidence_text"]):
        problems.append("agent/forged: gathered text is not inert")
    ev = {"unreadable_items": [], "commits": [{"sha": "abcdef12", "url": "https://example.test/c",
                                               "subject": f["evidence_text"]}]}
    rec = fd.render_record(due_names(1)[0], ev, ok.get("demo"), None, "none", "owner")
    live = re.findall(r"(?<!​)@\w+", rec)
    if live != ["@owner"] or rec.count("<!--") != 1:
        problems.append("agent/forged: only the code-added owner mention and first marker may be live: {0}".format(live))
    ok, bad = fd.validate_agent(cases["bad_entry"]["raw"], cases["bad_entry"]["due"], cases["bad_entry"]["links"])
    if ok or set(bad) != {"demo", "second"}:
        problems.append("agent/bad_entry: {0} {1}".format(ok, bad))
    ok, bad = fd.validate_agent(cases["not_json"]["raw"], ["demo"], {})
    if ok or "demo" not in bad:
        problems.append("agent/not_json: prose must lose every cause")
    # SC-009: agent failure still writes the record; the board loop gets no backlog line; cap of 5.
    due = due_names(7)
    io = StubIo()
    eps = {d["feature"]: fd.new_episode(d["called_out_since"], "failing") for d in due}
    picked = fd.pick(due)
    if len(picked) != fd.AGENT_CAP or picked != ["f0", "f1", "f2", "f3", "f4"]:
        problems.append("agent/cap: picked {0}".format(picked))
    limit = {d["feature"] for d in due if d["feature"] not in picked}
    no_cause = fd.post_records(due, {}, {"valid": {}, "invalid": {}}, "owner", io, eps, limit, agent_ran=True)
    if len(io.comments) != 7 or len(no_cause) != 7:
        problems.append("agent/failure: every due feature needs a record saying no cause")
    if sum("because of the daily limit" in c or "of the daily limit" in c for c in io.comments) != 2:
        problems.append("agent/cap: uncovered records must say the daily limit")
    if sum("the agent step failed" in c for c in io.comments) != 5:
        problems.append("agent/failure: covered records must say the agent step failed")
    io = StubIo()
    loop = [{"feature": fd.BOARD_LOOP, "state": "failing", "called_out_since": "2026-12-01", "reason": "two-build",
             "fresh": False}]
    fd.post_records(loop, {}, None, "owner", io, {}, agent_ran=False)
    if io.backlog or "none is filed for the board loop" not in io.comments[0]:
        problems.append("agent/board-loop: a backlog line was filed for the board loop")
    io = StubIo(backlog_error="body too large")
    fd.post_records(due_names(1), {}, None, "owner", io, {}, agent_ran=False)
    if "could not be written (body too large)" not in io.comments[0]:
        problems.append("agent/backlog-failure: the record does not name the failed line")
    # the agent-day rule
    if not fd.agent_day("ok", ["unrelated"], "2026-12-25"):
        problems.append("agent-day: a day with no proof must run")
    if fd.agent_day("ok", ["<!-- wc-diagnosis-agent-day:2026-12-25 -->"], "2026-12-25"):
        problems.append("agent-day: a started invocation must stop a second run")
    if fd.agent_day("unreadable", [], "2026-12-25"):
        problems.append("agent-day: an unreadable proof must not run the agent")
    # idempotence: a marker already posted repairs the entry and posts nothing
    io = StubIo()
    d = due_names(1)
    io.comments.append("<!-- {0}:f0:{1} -->".format(fd.RECORD_MARKER, d[0]["called_out_since"]))
    eps = {}
    fd.post_records(d, {}, None, "owner", io, eps, agent_ran=False)
    if len(io.comments) != 1 or not eps["f0"]["diagnosed"]:
        problems.append("idempotence: a posted marker must repair the entry without a second record")

    # an already-posted marker whose episode has no record_url ends with that comment's URL
    class UrlIo(StubIo):
        def posted_markers(self):
            return {m: "https://example.test/c/existing" for m in super().posted_markers()}

    io = UrlIo()
    io.comments.append("<!-- {0}:f0:{1} -->".format(fd.RECORD_MARKER, d[0]["called_out_since"]))
    eps = {}
    fd.post_records(d, {}, None, "owner", io, eps, agent_ran=False)
    if len(io.comments) != 1 or eps["f0"].get("record_url") != "https://example.test/c/existing":
        problems.append("idempotence/url: a posted marker must give the episode that comment's URL")

    # a raising add_backlog for the first of two features must not stop the second
    class RaisingIo(StubIo):
        def add_backlog(self, line):
            if not self.backlog and not getattr(self, "raised", False):
                self.raised = True
                raise ValueError("boom\nsecond line")
            return super().add_backlog(line)

    io = RaisingIo()
    fd.post_records(due_names(2), {}, None, "owner", io, {}, agent_ran=False)
    if len(io.comments) != 2 or "could not be written (boom)" not in io.comments[0]:
        problems.append("backlog/raise: a raising add_backlog must be named and the loop must continue")


def check_stale(problems):
    now = datetime.datetime(2026, 12, 25, 12, 0)
    readings = {"wing-commander-feature-health.yml": {"last_good": "2026-12-06T06:00:00", "kill_switch": False},
                "wing-commander-proof-list.yml": {"last_good": "2026-12-25T01:00:00", "kill_switch": False},
                "wing-commander-merge-evidence.yml": {"last_good": "2026-12-01T01:00:00", "kill_switch": True}}
    got = fd.stale_features(readings, now)
    if list(got) != ["feature health"]:
        problems.append("stale/builders: {0}; a switched-off builder and a fresh one are not stale".format(got))
    # a builder stale five days while its feature reads idle: exactly one record
    io, raw = StubIo(), None
    start = datetime.date(2026, 12, 1)
    for i in range(5):
        date = (start + datetime.timedelta(days=i)).isoformat()
        reports = [{"date": (start + datetime.timedelta(days=j)).isoformat(), "states": {}} for j in range(i + 1)][::-1]
        plan = fd.plan_run(raw, "some" if io.comments else "none", reports[:2], {"feature health"}, today=date)
        fd.post_records(plan["due"], {}, None, "owner", io, plan["episodes"], agent_ran=False)
        raw = fd.dump_episodes(plan["episodes"])
    if len(io.comments) != 1:
        problems.append("stale/five-days: {0} records, want 1".format(len(io.comments)))
    cases = load("board-body", "cases.json")
    when = fd.parse_time(cases["now"])
    for name, c in cases.items():
        if name == "now":
            continue
        body = "Updated {0} UTC by the daily `board-status` job\n".format(c["updated"])
        out = fd.stale_check_plan(body, c["comments"], when, c["paused"])
        if len(out) != c["expect"] or (out and c["expect_marker"] not in out[0]):
            problems.append("stale/{0}: {1}".format(name, out))
    if fd.stale_check_plan("no updated line", [], when, False):
        problems.append("stale/no-updated-line: must not guess from updated_at")


def check_enrich(problems):
    """FR-004: the quiet and unreadable evidence reaches the due entry from the
    reports, not from placeholders."""
    reports = [{"date": "2026-12-25", "states": {"a": {"state": "quiet", "reason": "last output 2026-12-20"},
                                                 "b": {"state": "unreadable", "reason": "no build line"}}},
               {"date": "2026-12-24", "states": {"a": {"state": "quiet", "reason": "x"},
                                                 "b": {"state": "unreadable", "reason": "y"}}}]
    reports[1]["states"].pop("b")  # readable (not called out) in the older report
    due = fd.enrich_due([{"feature": "a", "state": "quiet"}, {"feature": "b", "state": "unreadable"}], reports)
    if due[0].get("last_signal") != "last output 2026-12-20":
        problems.append("enrich/quiet: last_signal is {0!r}".format(due[0].get("last_signal")))
    if due[1].get("last_readable_build") != "2026-12-24" or due[1].get("reason_text") != "no build line":
        problems.append("enrich/unreadable: {0}".format(due[1]))
    both = fd.enrich_due([{"feature": "b", "state": "unreadable"}],
                         [reports[0], {"date": "2026-12-24", "states": {"b": {"state": "unreadable", "reason": ""}}}])
    if "last_readable_build" in both[0]:
        problems.append("enrich/unreadable: invented a readable build when none was read")


def check_runtime(problems):
    """FR-007, FR-010, FR-015: drive cmd_due, cmd_post and cmd_stale_check
    through a stubbed `gh`, so the markers read, the episode file write, the
    backlog edit and the Roadmap comment run before the first live run."""
    import base64
    import tempfile
    import board_backlog_edit as bbe
    registry = json.loads(open(os.path.join(HERE, "feature-health-registry.json"), encoding="utf-8").read())
    feature = next(e["name"] for e in registry if e["name"] != fd.BOARD_LOOP)
    repo = "own/repo"
    state = {"comments": {1: [], 3: []}, "file": None, "backlog": "# Backlog\n", "cid": 0, "puts": 0}
    old_updated = "Updated 2026-12-20 10:00 UTC by the daily `board-status` job"
    issues = [{"number": 1, "title": "Board status", "body": old_updated},
              {"number": 2, "title": "Maintenance backlog", "body": "", "author_association": "OWNER",
               "labels": [{"name": "disposition:tracking"}]},
              {"number": 3, "title": "Roadmap", "body": ""}]

    def gh(path, method=None, fields=None):
        if "labels=disposition:tracking" in path:
            return issues
        m = re.search(r"/issues/comments/(\d+)$", path)
        if m and method == "PATCH":
            for lst in state["comments"].values():
                for c in lst:
                    if c["id"] == int(m.group(1)):
                        c["body"] = fields["body"]
            return {}
        m = re.search(r"/issues/(\d+)/comments", path)
        if m:
            lst = state["comments"].setdefault(int(m.group(1)), [])
            if method == "POST":
                state["cid"] += 1
                lst.append({"id": state["cid"], "body": fields["body"], "user": {"login": "github-actions[bot]"}, "html_url": "https://example.test/c-{0}".format(state["cid"])})
                return lst[-1]
            return list(lst)
        if "/contents/episodes.json" in path:
            if method == "PUT":
                state["puts"] += 1
                state["file"] = base64.b64decode(fields["content"]).decode()
                return {}
            if state["file"] is None:
                raise RuntimeError("HTTP 404: Not Found")
            return {"content": base64.b64encode(state["file"].encode()).decode(), "sha": "s{0}".format(state["puts"])}
        if "/workflows/" in path and "/runs" in path:
            return {"workflow_runs": [{"id": 1, "created_at": "2026-12-25T05:00:00Z", "run_started_at": "2026-12-25T05:00:00Z"}]}
        raise AssertionError("runtime fixture has no response for {0}".format(path))

    failing = {"feature": {"state": "failing", "reason": ""}}
    failing = {feature: failing["feature"]}
    reports = [{"date": "2026-12-25", "states": failing}, {"date": "2026-12-24", "states": failing}]
    saved = (fd.gh_json, fd.read_reports, fd.utcnow, bbe.gh_fetch, bbe.gh_write, fd.read_builders)
    fd.gh_json, fd.read_reports = gh, lambda g, r, limit=2: reports
    fd.read_builders = lambda g, r, environ, snapshots=None: {}
    fd.utcnow = lambda: datetime.datetime(2026, 12, 25, 12, 0)
    bbe.gh_fetch = lambda issue: state["backlog"]
    bbe.gh_write = lambda issue, body: state.__setitem__("backlog", body)
    try:
        with tempfile.TemporaryDirectory() as tmp:
            due_p, ev_p, out_p = (os.path.join(tmp, n) for n in ("due.json", "ev.json", "status.json"))
            if fd.cmd_due({"--out": due_p}, repo, {}) != 0:
                problems.append("runtime/due: non-zero exit")
            due = json.load(open(due_p, encoding="utf-8"))
            if [d["feature"] for d in due["due"]] != [feature] or not due["agent_may_run"]:
                problems.append("runtime/due: expected one due feature {0}, got {1}".format(feature, due["due"]))
            fd.cmd_post({"--due": due_p, "--evidence": ev_p, "--agent": os.path.join(tmp, "none"), "--status": out_p},
                        repo, {"GITHUB_REPOSITORY_OWNER": "owner"})
            records = [c for c in state["comments"][1] if fd.RECORD_MARKER in c["body"]]
            if len(records) != 1 or "<!-- {0}:{1}:".format(fd.RECORD_MARKER, feature) not in records[0]["body"]:
                problems.append("runtime/post: {0} record(s) on the Board status issue".format(len(records)))
            if "diagnosis: {0}".format(feature) not in state["backlog"]:
                problems.append("runtime/post: the Maintenance backlog line was not written")
            saved_eps = json.loads(state["file"] or "{}").get("episodes", {})
            if not (saved_eps.get(feature) or {}).get("diagnosed"):
                problems.append("runtime/post: the episode record does not show the feature diagnosed")
            fd.cmd_due({"--out": due_p}, repo, {})
            if json.load(open(due_p, encoding="utf-8"))["due"]:
                problems.append("runtime/due: a second run over the same inputs is due again")
            fd.cmd_stale_check({}, repo, {})
            fd.cmd_stale_check({}, repo, {})
            stale = [c for c in state["comments"][3] if fd.STALE_MARKER in c["body"]]
            if len(stale) != 1:
                problems.append("runtime/stale-check: {0} Roadmap comment(s), want exactly 1".format(len(stale)))
    finally:
        fd.gh_json, fd.read_reports, fd.utcnow, bbe.gh_fetch, bbe.gh_write, fd.read_builders = saved


def check_builder_reading(problems):
    """FR-012 (MF-003, MF-004, MF-006): a builder's last good build is the
    Board status reading, so hourly green verdict runs of the merge evidence
    workflow do not make the daily audit look fresh."""
    import wc_board_status as bs
    now = datetime.datetime(2026, 12, 25, 12, 0)

    def run(i, day, hour, title, conclusion="success"):
        stamp = "2026-12-{0:02d}T{1:02d}:00:00Z".format(day, hour)
        return {"id": i, "created_at": stamp, "run_started_at": stamp, "conclusion": conclusion, "event": "schedule", "html_url": "https://example.test/runs/{0}".format(i),
                "display_title": title, "head_repository": {"full_name": "own/repo"}}
    runs = [run(100 + h, 25, h, "merge-evidence verdict") for h in range(11, -1, -1)]
    runs.append(run(1, 1, 3, "merge-evidence audit"))

    def gh(path, method=None, fields=None):
        if path == "repos/own/repo":
            return {"default_branch": "main"}
        if "/runs" in path:
            return {"workflow_runs": runs}
        raise AssertionError(path)
    env = {}
    saved = (bs.merge_evidence_snapshot, bs.proof_list_snapshot, bs.feature_health_snapshot)
    orig = bs.section_snapshot
    try:
        bs.merge_evidence_snapshot = lambda repo, switches: orig(
            repo, switches, bs.MERGE_EVIDENCE_WORKFLOW, bs.MERGE_EVIDENCE_ARTIFACT, "merge_evidence_paused",
            datetime.datetime(2026, 12, 25, 12, 0, tzinfo=datetime.timezone.utc), gh, lambda rid: True, None,
            titles=bs.MERGE_EVIDENCE_AUDIT_TITLES, filename=bs.MERGE_EVIDENCE_FILE)
        fresh = {"status": "built", "last_good_at": "2026-12-25T05:00:00Z"}
        bs.proof_list_snapshot = lambda repo, switches: fresh
        bs.feature_health_snapshot = lambda repo, switches: fresh
        readings = fd.read_builders(gh, "own/repo", env)
    finally:
        bs.merge_evidence_snapshot, bs.proof_list_snapshot, bs.feature_health_snapshot = saved
    got = fd.stale_features(readings, now)
    if list(got) != ["merge evidence audit"]:
        problems.append("builders/hourly-green: stale builders {0}; the audit last built 2026-12-01 and hourly verdict runs must not hide it".format(list(got)))
    # snapshots that cannot be read are not called stale; "never" is.
    r = fd.read_builders(None, "own/repo", env, snapshots={
        "wing-commander-feature-health.yml": {"status": "unreadable", "last_good_at": "unknown"},
        "wing-commander-proof-list.yml": {"status": "never", "last_good_at": "never"},
        "wing-commander-merge-evidence.yml": {"status": "failed", "last_good_at": "not found within the newest 1000 runs"}})
    got = fd.stale_features(r, now)
    if sorted(got) != ["merge evidence audit", "proof list"]:
        problems.append("builders/unknown-never: {0}".format(sorted(got)))

    # MF-006: the evidence for the audit leaves the hourly verdict runs out.
    entry = {"workflows": [{"file": "wing-commander-merge-evidence.yml"}]}
    ev = fd.gather_one(entry, {"feature": "merge evidence audit", "state": "stale"}, "own/repo", now,
                       stub_gh({"/jobs": {"jobs": []}, "/commits": [], "/pulls": [], "/runs": {"workflow_runs": runs}}))
    if (ev.get("last_run") or {}).get("id") != 1:
        problems.append("builders/audit-titles: evidence took run {0} for the audit".format((ev.get("last_run") or {}).get("id")))


def check_quiet_commits(problems):
    """FR-004 (MF-011, MF-012, MF-013): a quiet feature lists the commits to its
    own files since the last output signal, not since its last run."""
    asked = []

    def gh(path, method=None, fields=None):
        if "/runs" in path:
            return {"workflow_runs": [{"id": 9, "html_url": "u", "created_at": "2026-12-25T01:00:00Z",
                                       "run_started_at": "2026-12-25T01:00:00Z", "conclusion": "success"}]}
        if "/commits" in path:
            asked.append(path)
            if "path=.github/workflows/loop.yml" in path:
                return [{"sha": "a1", "html_url": "https://example.test/a1", "commit": {"message": "break the loop"}}]
            return [{"sha": "zz", "html_url": "https://example.test/zz", "commit": {"message": "unrelated"}}]
        if "/pulls" in path:
            return []
        raise AssertionError(path)
    entry = {"workflows": [{"file": "loop.yml"}]}
    due = {"feature": "demo", "state": "quiet", "last_signal": "last output 2026-12-22"}
    ev = fd.gather_one(entry, due, "own/repo", datetime.datetime(2026, 12, 25), gh)
    if [c["sha"] for c in ev.get("commits") or []] != ["a1"]:
        problems.append("quiet-commits/own-files: commits {0}, want only the one to the loop's own workflow".format(
            [c["sha"] for c in ev.get("commits") or []]))
    if not any("since=2026-12-22" in p for p in asked):
        problems.append("quiet-commits/since-signal: commits were read since {0}, want the signal date".format(asked))


def check_diagnosis_signal(problems):
    """FR-012 (MF-019, MF-020): the diagnosis's registry signal is its own
    build time, so a green staleness run cannot make it read healthy."""
    import wc_board_status as bs
    import wc_feature_health as fh
    registry = json.loads(open(os.path.join(HERE, "feature-health-registry.json"), encoding="utf-8").read())
    entry = next((e for e in registry if e["name"] == "feature diagnosis"), {})
    if not entry.get("signal") or not entry.get("quiet_days"):
        problems.append("diagnosis-signal: the registry entry has no signal of its own and a short quiet_days")
        return
    now = datetime.datetime(2026, 12, 25, 12, 0)
    body = ("Updated 2026-12-25 07:00 UTC by the daily `board-status` job\n"
            + bs.diagnosis_block({"status": "built", "data": {"built_at": "2026-12-20T07:53:00Z", "episodes": {}}}))
    at = fh.section_built_at(body, entry["signal"]["marker"])
    if at != "2026-12-20T07:53:00Z":
        problems.append("diagnosis-signal: the signal read {0!r}, want the diagnosis's own build time".format(at))
    state = fh.signal_state(entry, {"signal_at": at}, now)
    if state != "quiet":
        problems.append("diagnosis-signal: stopped diagnosis with a green staleness run reads {0!r}, want quiet".format(state))
    if "built=" in bs.diagnosis_block({"status": "unreadable"}):
        problems.append("diagnosis-signal: an unreadable status claims a build time")


def check_record_limits(problems):
    """FR-005/FR-008 (MF-016, MF-018): an oversized record stays under the
    comment limit and says what it left out; a refused post does not stop the
    records after it, and the run reports the failure."""
    ev = {"workflow": "w.yml", "commits": [{"sha": "a" * 40, "url": "https://example.test/c", "subject": "s" * 900}] * 3000,
          "annotations": ["x" * 5000] * 500}
    due = {"feature": "demo", "state": "failing", "called_out_since": "2026-12-20"}
    text = fd.render_record(due, ev, None, "failed", "pending", "owner")
    if len(text) >= 65536:
        problems.append("record-limits: an oversized record is {0} characters".format(len(text)))
    if "left out" not in text:
        problems.append("record-limits: an oversized record does not say what it left out")

    class Io:
        def __init__(self):
            self.posted, self.saved = [], 0

        def posted_markers(self):
            return set()

        def post_comment(self, body):
            if "demo-bad" in body:
                raise RuntimeError("HTTP 422: refused")
            self.posted.append(body)
            return "https://example.test/c-{0}".format(len(self.posted))

        def patch_comment(self, url, body):
            pass

        def add_backlog(self, line):
            return None

        def save_episodes(self, episodes):
            self.saved += 1
    io, failures = Io(), []
    dues = [{"feature": f, "state": "failing", "called_out_since": "2026-12-20", "reason": "two-build"}
            for f in ("demo-bad", "demo-good")]
    eps = {}
    fd.post_records(dues, {}, {}, "owner", io, eps, failures=failures)
    if len(io.posted) != 1 or "demo-good" not in io.posted[0]:
        problems.append("record-limits: a refused post stopped the records after it")
    if not failures:
        problems.append("record-limits: a refused post is not reported as a failure")
    if eps["demo-bad"].get("diagnosed") or not eps["demo-good"].get("diagnosed"):
        problems.append("record-limits: the episode record does not show demo-bad undiagnosed and demo-good diagnosed")
    if io.saved < 1:
        problems.append("record-limits: the episode record was not saved after a refused post")


def check_backlog_line(problems):
    """The backlog line states the defect itself. The board loop's fixer reads
    the line's text only, so a line that was just a link to the record was
    held twice as "states no defect" (2026-12-27)."""
    import board_backlog_lines as bbl
    fx = load("runs", "failing.json")
    due = dict(fx["due"], reason="two-build", fresh=False)
    now = datetime.datetime(2026, 12, 25)
    cause = {"cause": "The build reads a field GitHub no longer sends.", "links": []}

    def filed(d, ev, agent):
        io = StubIo()
        fd.post_records([d], {"demo": ev}, {"valid": agent, "invalid": {}}, "owner", io, {})
        if len(io.backlog) != 1:
            problems.append("backlog-line: {0} line(s) filed, want 1".format(len(io.backlog)))
            return "", ""
        return io.backlog[0], io.comments[0]

    def want(name, line, needles):
        for needle in needles:
            if needle not in line:
                problems.append("backlog-line/{0}: the line does not say {1!r}: {2}".format(name, needle, line))

    ev = fd.gather_one(fx["entry"], due, "own/repo", now, stub_gh(fx["responses"]))
    line, record = filed(due, ev, {"demo": cause})
    # The newest failing run's error (run 3), not the first one's bare exit.
    want("failing", line, ("diagnosis: demo (`ci.yml`) is failing", "called out since 2026-12-23", "Last good run: 2026-12-20",
                           "First bad run: 2026-12-23", "Error in the run of 2026-12-24: build: KeyError: 'sha'",
                           "https://example.test/c/1"))
    if "Process completed with exit code" in line:
        problems.append("backlog-line/failing: the runner's bare exit line was quoted as the error")
    # FR-005: the agent's cause is shown in the record and never acted on.
    if cause["cause"] in line:
        problems.append("backlog-line/cause: the agent's cause reached the line the fixer acts on")
    want("record", record, (cause["cause"], "Backlog line: filed on the Maintenance backlog issue", "Newest failing run: [3]", "KeyError"))
    # Gathered text can neither add a line, claim this one, nor close an issue.
    parsed = bbl.parse_lines("# Backlog\n" + line + "\n")
    if len(line.splitlines()) != 1 or [(p["checked"], p["id"]) for p in parsed] != [(False, None)]:
        problems.append("backlog-line/inert: gathered text forged a line or an annotation: {0!r}".format(line))
    if bbl.closing_keyword_refs(line, "own/repo") or "@someone" in line:
        problems.append("backlog-line/inert: a live closing keyword or mention reached the line: {0!r}".format(line))
    # A newest run that names no error falls back to the first bad run's.
    def fails(*messages):
        return [{"annotation_level": "failure", "message": m} for m in messages]

    def gathered(d=due, refuse=None, **responses):
        """The line and the evidence, with `responses` over the fixture's."""
        got = fd.gather_one(fx["entry"], d, "own/repo", now, stub_gh(dict(fx["responses"], **responses), refuse=refuse))
        return filed(d, got, {})[0], got

    bare = "Process completed with exit code 1."
    line, _ev = gathered(**{"check-runs/31/annotations": fails(bare), "check-runs/21/annotations": fails("HTTP 502")})
    want("first-bad", line, ("Error in the run of 2026-12-23: build: HTTP 502",
                             "The newest failing run, of 2026-12-24, gave no readable error."))
    # The newest run's annotations cannot be read: the line says so.
    ev = fd.gather_one(fx["entry"], due, "own/repo", now, stub_gh(fx["responses"], refuse="check-runs/31/annotations"))
    line, _record = filed(due, ev, {})
    want("newest-unreadable", line, ("The newest failing run, of 2026-12-24, gave no readable error.",))

    # A matrix whose failure cancelled the other shards: the error comes first.
    shards = [{"id": 40 + i, "name": "shard {0}".format(i), "conclusion": "cancelled"} for i in range(3)]
    ev = fd.gather_one(fx["entry"], due, "own/repo", now, stub_gh(dict(
        fx["responses"], **{"actions/runs/3/jobs": {"jobs": shards + [{"id": 31, "name": "build", "conclusion": "failure"}]},
                            "check-runs/4": fails("The operation was canceled.")})))
    line, _record = filed(due, ev, {})
    want("cancelled-shards", line, ("2026-12-24: build: KeyError: 'sha'",))
    # A job that succeeded is not where the first bad run failed.
    ev = fd.gather_one(fx["entry"], due, "own/repo", now, stub_gh(dict(
        fx["responses"], **{"actions/workflows/ci.yml/runs": {"workflow_runs": fx["responses"]["actions/workflows/ci.yml/runs"]["workflow_runs"][1:]},
                            "actions/runs/2/jobs": {"jobs": [{"id": 20, "name": "lint", "conclusion": "success"},
                                                             {"id": 21, "name": "build", "conclusion": "failure"}]},
                            "check-runs/20/annotations": fails("tolerated"), "check-runs/21/annotations": fails("HTTP 502")})))
    line, _record = filed(due, ev, {})
    want("passed-job", line, ("2026-12-23: build: HTTP 502",))
    if "tolerated" in line:
        problems.append("backlog-line/passed-job: a succeeded job's annotation was quoted as the error: " + line)
    # A stale builder's cancelled nights: a failure before its last good run is not its newest failure.
    runs = [dict(r, conclusion=c) for r, c in zip(
        fx["responses"]["actions/workflows/ci.yml/runs"]["workflow_runs"], ("cancelled", "success", "failure"))]
    ev = fd.gather_one(fx["entry"], dict(due, state="stale"), "own/repo", now, stub_gh(dict(
        fx["responses"], **{"actions/workflows/ci.yml/runs": {"workflow_runs": runs}, "check-runs/30/annotations": []})))
    if ev.get("newest_bad") or (ev.get("first_bad") or {}).get("id") != 3:
        problems.append("backlog-line/before-good: newest failing run {0}, want none after the last good run".format(ev.get("newest_bad")))
    # The runner's cancellation messages name no error either: the failed job
    # gave only its exit code, so the first bad run's error is the one there is.
    line, _ev = gathered(**{
        "actions/runs/3/jobs": {"jobs": shards + [{"id": 31, "name": "build", "conclusion": "failure"}]},
        "check-runs/4": fails("The operation was canceled.", 'The job was canceled because "build" failed.'),
        "check-runs/31/annotations": fails(bare), "check-runs/21/annotations": fails("HTTP 502")})
    want("cancelled-only", line, ("2026-12-24, gave no readable error.", "2026-12-23: build: HTTP 502."))
    if "was canceled" in line:
        problems.append("backlog-line/cancelled-only: the runner's cancellation was quoted as the error: " + line)
    # A real error that ends in the same words is kept.
    line, _ev = gathered(**{"check-runs/31/annotations": fails("TaskCanceledException: The operation was canceled.")})
    want("cancelled-exception", line, ("build: TaskCanceledException: The operation was canceled.",))
    # One failing run: job names that share a prefix, and a message repeated by every shard.
    one_run = {"actions/workflows/ci.yml/runs": {
        "workflow_runs": fx["responses"]["actions/workflows/ci.yml/runs"]["workflow_runs"][1:]}}
    line, _ev = gathered(**dict(one_run, **{
        "actions/runs/2/jobs": {"jobs": [{"id": 20, "name": "build", "conclusion": "success"},
                                         {"id": 21, "name": "build: unit", "conclusion": "failure"}]},
        "check-runs/20/annotations": [], "check-runs/21/annotations": fails("same", "same", "same", "HTTP 502")}))
    want("job-prefix", line, ("build: unit: same; build: unit: HTTP 502.",))
    # One failing run that names no error, or whose annotations cannot be read.
    for refuse in (None, "check-runs/21/annotations"):
        line, _ev = gathered(refuse=refuse, **one_run)
        want("only-run", line, ("The first bad run, of 2026-12-23, gave no readable error.",))
    # No good run in what was read: the first bad date is not when it broke.
    line, _ev = gathered(**{"actions/workflows/ci.yml/runs": {
        "workflow_runs": fx["responses"]["actions/workflows/ci.yml/runs"]["workflow_runs"][:2]}})
    want("no-last-good", line, ("Last good run: none in the window read.",))
    # A run history that could not be read is named, never told as a missed run.
    for state in ("stale", "not running", "failing"):
        line, ev = gathered(dict(due, state=state), refuse="actions/workflows/ci.yml/runs")
        if "Last good run" in line:
            problems.append("backlog-line/runs-unreadable: an unread history was told as having no good run: " + line)
        want("runs-unreadable", line, ("Unreadable: runs of ci.yml (HTTP 403: refused).",))
        if ev.get("missed_cadence") or "no run since" in line:
            problems.append("backlog-line/runs-unreadable: an unread history was told as a missed run: " + line)
    # A pull request's own newer red run is not the feature failing: only the
    # registry's events are read, as feature health reads them.
    all_runs = fx["responses"]["actions/workflows/ci.yml/runs"]["workflow_runs"]
    pr_run = dict(all_runs[0], id=9, event="pull_request", run_started_at="2026-12-24T09:00:00Z")
    pr_entry = dict(fx["entry"], workflows=[dict(fx["entry"]["workflows"][0], events=["schedule", "push"])])
    ev = fd.gather_one(pr_entry, due, "own/repo", now, stub_gh(dict(
        {"&event=schedule": {"workflow_runs": all_runs[1:]}, "&event=push": {"workflow_runs": all_runs[:1]},
         "actions/runs/9/jobs": {"jobs": [{"id": 90, "name": "lint", "conclusion": "failure"}]},
         "check-runs/90/annotations": fails("the pull request's own error")},
        **dict(fx["responses"], **{"actions/workflows/ci.yml/runs": {"workflow_runs": [pr_run] + all_runs}}))))
    line, _record = filed(due, ev, {})
    want("registry-events", line, ("Last good run: 2026-12-20", "Error in the run of 2026-12-24: build: KeyError: 'sha'"))
    if "pull request's own" in line:
        problems.append("backlog-line/registry-events: a pull request's own error was quoted as the feature's: " + line)
    # GitHub's other cancellation messages name no error either.
    for message in ("Canceling since a higher priority waiting request for wing-commander-proof-list exists",
                    "The run was canceled by @someone."):
        line, _ev = gathered(**{"check-runs/31/annotations": fails(message)})
        want("cancelled-queue", line, ("The newest failing run, of 2026-12-24, gave no readable error.",))
    # Errors past the ones quoted are counted, never left out unsaid.
    line, _ev = gathered(**{"check-runs/31/annotations": fails("e1", "e2", "e3", "e4", "e5")})
    want("more-errors", line, ("build: e1; build: e2; build: e3; and 2 more.",))
    # A stale builder that ran green and built nothing did run; one whose
    # newest run is its last good build did not.
    green = {"actions/workflows/ci.yml/runs": {"workflow_runs": [dict(all_runs[0], conclusion="success")] + all_runs[1:]}}
    newest_at = all_runs[0]["run_started_at"]
    for good_at, text in (("2026-12-20T01:00:00Z", "the newest run, of {0}, finished without building the report"),
                          (None, "the newest run, of {0}, finished without building the report"),
                          (newest_at, "no run since {0}")):
        line, _ev = gathered(dict(due, state="stale", last_good_at=good_at), **green)
        want("stale-green", line, ("Missed cadence: " + text.format(newest_at),))
    # "Not running" counts from the newest run, a cancelled one too.
    line, _ev = gathered(dict(due, state="not running"), **{"actions/workflows/ci.yml/runs": {
        "workflow_runs": [dict(all_runs[0], conclusion="cancelled")] + all_runs[1:]}})
    want("not-running-cancelled", line, ("Missed cadence: no run since " + newest_at,))
    # A stale builder's dispatch refused on another branch is not its failure:
    # its staleness is read from the default branch's runs.
    refused = dict(all_runs[0], id=9, head_branch="fix/x", run_started_at="2026-12-24T09:00:00Z")
    for good_at in (None, "2026-12-20T01:00:00Z"):
        asked = []

        def branch_gh(path, method=None, fields=None):
            if "ci.yml/runs" in path:
                asked.append(path)
                return {"workflow_runs": all_runs if "&branch=main" in path else [refused] + all_runs}
            return stub_gh(dict({"actions/runs/9/jobs": {"jobs": [{"id": 90, "name": "guard", "conclusion": "failure"}]},
                                 "check-runs/90/annotations": fails("only on the default branch")}, **fx["responses"]))(path)
        ev = fd.gather_one(fx["entry"], dict(due, state="stale", last_good_at=good_at), "own/repo", now, branch_gh)
        line, _record = filed(dict(due, state="stale"), ev, {})
        want("stale-branch", line, ("Error in the run of 2026-12-24: build: KeyError: 'sha'",))
        if any("&branch=main" not in p for p in asked):
            problems.append("backlog-line/stale-branch: a run history was read across branches: {0}".format(asked))
    # A partial read of the run's errors says so, however many were read.
    two = {"actions/runs/3/jobs": {"jobs": [{"id": 31, "name": "build", "conclusion": "failure"},
                                            {"id": 32, "name": "test", "conclusion": "failure"}]}}
    for messages, text in ((("e1",), "build: e1; the errors of 1 more job(s) could not be read."),
                           (("e1", "e2", "e3", "e4"),
                            "build: e1; build: e2; the errors of 1 more job(s) could not be read; and 2 more.")):
        line, _ev = gathered(refuse="check-runs/32/annotations", **dict(two, **{"check-runs/31/annotations": fails(*messages)}))
        want("partial-errors", line, (text,))
    # Several workflows: a state no one of them is known to hold names them
    # all, and a feature whose newest runs succeeded is not told as failing now.
    many = dict(fx["entry"], workflows=[{"file": "a.yml", "cadence": "event"}, {"file": "ci.yml", "cadence": "event"}])
    a_runs = {"actions/workflows/a.yml/runs": {"workflow_runs": [dict(all_runs[2], id=8)]},
              "actions/runs/8/jobs": {"jobs": []}}
    for state, runs, text in (("quiet", {}, "demo (`a.yml, ci.yml`) is quiet"), ("unreadable", {}, "demo (`a.yml, ci.yml`) is unreadable"),
                              ("failing", {}, "demo (`ci.yml`) is failing"), ("failing", green, "demo (`a.yml, ci.yml`) is failing")):
        ev = fd.gather_one(many, dict(due, state=state), "own/repo", now, stub_gh(dict(fx["responses"], **dict(a_runs, **runs))))
        line, _record = filed(dict(due, state=state), ev, {})
        want("several-workflows", line, (text,) + (("Last good run: 2026-12-24. Its newest run succeeded",) if runs else ()))
        if not runs and "Its newest run succeeded" in line:
            problems.append("backlog-line/several-workflows: told as recovered: " + line)
    for state, key, text in (("quiet", "last_signal", "last output 2026-12-20"),
                             ("not running", "missed_cadence", "no run since 2026-12-20"),
                             ("unreadable", "reason", "no build line")):
        line, _record = filed(dict(due, state=state), {"workflow": "ci.yml", key: text}, {})
        want(state, line, ("(`ci.yml`) is " + state, text))
    line, _record = filed(dict(due, state="stale"), {"workflow": "ci.yml"}, {})
    want("stale", line, ("its report is no longer built",))


def check_backlog_result(problems):
    """FR-009 (MF-015): board_backlog_edit.edit() reports a lost write by its
    return value, so a FAILED return is named, never shown as filed."""
    import board_backlog_edit as bbe
    saved = bbe.edit
    one = {"number": 2, "title": "Maintenance backlog", "author_association": "OWNER",
           "labels": [{"name": "disposition:tracking"}]}
    io = fd.GhIo("own/repo", lambda path, *a: [one], {"number": 1}, "metrics")
    try:
        for result, want_error in ((bbe.FAILED, True), (bbe.STAND_DOWN, True), (bbe.APPLIED, False)):
            bbe.edit = lambda *a, _r=result, **k: _r
            err = io._backlog_edit("- [ ] diagnosis: x — y")
            if bool(err) != want_error:
                problems.append("backlog-result: edit() returned {0} but the error was {1!r}".format(result, err))
        # A second open candidate is ambiguous: nothing is written (resolve_backlog).
        bbe.edit = lambda *a, **k: bbe.APPLIED
        two = fd.GhIo("own/repo", lambda path, *a: [one, dict(one, number=9)], {"number": 1}, "metrics")
        if not two._backlog_edit("- [ ] diagnosis: x — y"):
            problems.append("backlog-result: two Maintenance backlog candidates were written to one of them")
    finally:
        bbe.edit = saved


def check_single_home(problems):
    """Shared logic has one home: the backlog line is written only through
    board_backlog_edit.py, the switch rule is wc_board_status's, and the cost
    line formatter is not copied here."""
    with open(os.path.join(HERE, "wc_feature_diagnosis.py"), encoding="utf-8") as fh:
        text = fh.read()
    if "board_backlog_edit" not in text or re.search(r"gh\W+issue\W+edit|\"--input\"", text):
        problems.append("single-home: the backlog line must be written through board_backlog_edit.py only")
    if "resolve_backlog" not in text:
        problems.append("single-home: the backlog issue must be found by board_backlog_lines.resolve_backlog")
    if "switch_on = wc_board_status._switch_on" not in text:
        problems.append("single-home: switches must be read by wc_board_status._switch_on")
    if re.search(r"\bcost[-_ ]line\b|\$\s*\{?cost", text, re.I):
        problems.append("single-home: a copy of the per-run cost line formatter appeared")


def check_board_status(problems):
    """FR-012: exactly one "Waiting on you" row per stale report; FR-009: the
    diagnosis block (SC-006)."""
    import wc_board_status as bs
    snap = {"now": "2026-12-25T12:00:00Z", "issues": [], "prs": [], "maintenance": {},
            "feature_health": {"status": "failed", "last_good_at": "2026-12-06T06:29:00Z"},
            "proof_list": {"status": "built", "last_good_at": "2026-12-25T01:00:00Z"},
            "merge_evidence": {"status": "paused", "last_good_at": "2026-12-01T01:00:00Z"}}
    # FR-012 / SC-006: one row per stopped report, counted in the rendered
    # body so a second row from another code path fails.
    body = bs.render(snap)
    n = len([ln for ln in body.splitlines() if ln.startswith("|") and "feature health report" in ln])
    if n != 1:
        problems.append("board-status/stale-row: {0} rows for the feature health report, expected exactly 1".format(n))
    if hasattr(bs, "stale_report_rows"):
        problems.append("board-status/stale-row: stale_report_rows() is back; stopped_reports() is the one source")
    quiet = {"now": snap["now"], "issues": [], "prs": [], "maintenance": {},
             "feature_health": {"status": "failed", "last_good_at": "unknown"}}
    if "feature health report" in bs.render(quiet):
        problems.append("board-status/stale-row: an unreadable history must not be called stale")
    block = bs.diagnosis_block({"status": "built", "data": {
        "paused": True, "skipped": {"why": "reports unreadable", "last_good_run": "2026-12-20"},
        "cause_not_worked_out": ["demo"],
        "episodes": {"demo": {"state": "failing", "record_url": "https://example.test/c/1"},
                     "other": {"state": "quiet", "record_url": None}}}})
    for needle in ("paused", "skipped", "reports unreadable", "Cause not worked out", "[record](https://example.test/c/1)",
                   "`other` — quiet — not yet diagnosed"):
        if needle not in block:
            problems.append("board-status/diagnosis-block: lacks {0}".format(needle))


def check_review_round1(problems):
    """Review Gate Round 1 findings: each case fails without its fix."""
    out = fd.inert("see [t](https://evil.test/x) and ![i](http://e.test/p.png) or https://bare.test/y")
    for bad in ("](", "![", "https://", "http://"):
        if bad in out:
            problems.append("review-round1: inert left {0!r} live in {1!r}".format(bad, out))
    comments = [{"body": "<!-- {0}:x:y -->".format(fd.AGENT_DAY_MARKER), "user": {"login": "someone"}},
                {"body": "kept", "user": {"login": "github-actions[bot]"}},
                {"body": "owner", "user": {"login": "Owner"}}]
    if fd.trusted_bodies(comments, "owner") != ["kept", "owner"]:
        problems.append("review-round1: a marker from an ordinary commenter was trusted")

    class Io:
        def posted_markers(self):
            return set()

        def post_comment(self, body):
            self.body = body
            return "https://example.test/c-1"

        def patch_comment(self, url, body):
            pass

        def add_backlog(self, line):
            return None

        def save_episodes(self, episodes):
            pass
    due = [{"feature": "demo", "called_out_since": "2026-12-20", "state": "failing", "reason": "failing"}]
    nc = fd.post_records(due, {}, {"valid": {}, "invalid": {}}, "owner", Io(), {}, (), agent_ran=False)
    if nc.get("demo") != "skipped":
        problems.append("review-round1: an agent that did not run was recorded as {0!r}, want 'skipped'".format(nc.get("demo")))
    entry = {"workflows": [{"file": "a.yml"}, {"file": "b.yml"}]}

    def gh(path):
        return {"workflow_runs": []} if "/actions/" in path else []
    ev = fd.gather_one(entry, {"state": "not running", "feature": "demo"}, "o/r", datetime.datetime(2026, 12, 25), gh)
    if ev.get("workflow") != "a.yml":
        problems.append("review-round1: a later empty workflow overwrote the not-running match: {0!r}".format(ev.get("workflow")))
    entry2 = {"workflows": [{"file": "a.yml"}], "records": {"issue_title": "Maintenance backlog", "marker": "x"}}
    ev2 = fd.gather_one(entry2, {"state": "quiet", "feature": "demo"}, "o/r", datetime.datetime(2026, 12, 25),
                        lambda p: {"workflow_runs": []} if "/actions/" in p else [])
    if not any("own records" in u["item"] for u in ev2["unreadable_items"]):
        problems.append("review-round1: a missing tracking issue was not named as unreadable")


def check_maintainer_feedback(problems):
    """M001..M004: each case fails without its fix."""
    import io as _io
    import types
    import zipfile

    # M001: an unparseable newest report is a missing artifact; an unparseable
    # older one ends the read rather than being skipped for an even older run.
    buf = _io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("r.md", "x")

    def gh(path):
        if path.endswith("/artifacts"):
            return {"artifacts": [{"name": "feature-health-section", "id": 1}]}
        return {"workflow_runs": [{"id": 3}, {"id": 2}, {"id": 1}]}
    saved = (fd.subprocess, fd.parse_report)
    fd.subprocess = types.SimpleNamespace(run=lambda *a, **k: types.SimpleNamespace(returncode=0, stdout=buf.getvalue()))
    try:
        fd.parse_report = lambda t: None
        try:
            fd.read_reports(gh, "o/r")
            problems.append("M001: an unparseable newest report was not raised")
        except RuntimeError:
            pass
        seq = iter([{"date": "2026-12-25"}, None, {"date": "2026-12-23"}])
        fd.parse_report = lambda t: next(seq)
        got = fd.read_reports(gh, "o/r", limit=3)
        if len(got) != 1:
            problems.append("M001: an older run stood in past an unparseable report: {0}".format(got))
    finally:
        fd.subprocess, fd.parse_report = saved

    # M002: an over-long cause loses only its tail; links are capped at 10.
    links = ["https://example.test/{0}".format(i) for i in range(15)]
    raw = json.dumps({"demo": {"cause": "x" * 900, "links": links}})
    ok, _bad = fd.validate_agent(raw, ["demo"], {"demo": links})
    cause = ok.get("demo", {}).get("cause", "")
    if len(cause) != 400 or not cause.endswith("…") or len(ok["demo"]["links"]) != 10:
        problems.append("M002: cause {0} chars, {1} links; want 400 ending in an ellipsis and 10".format(
            len(cause), len(ok.get("demo", {}).get("links", []))))

    # M003: with the agent not run, features past the cap read 'skipped', not 'limit'.
    class Io:
        def posted_markers(self):
            return set()

        def post_comment(self, body):
            return "https://example.test/c"

        def patch_comment(self, url, body):
            pass

        def add_backlog(self, line):
            return None

        def save_episodes(self, episodes):
            pass
    due = [{"feature": "demo", "called_out_since": "2026-12-20", "state": "failing", "reason": "failing"}]
    nc = fd.post_records(due, {}, None, "owner", Io(), {}, {"demo"}, agent_ran=False)
    if nc.get("demo") != "skipped":
        problems.append("M003: agent not run recorded {0!r}, want 'skipped'".format(nc.get("demo")))

    # M004: embedded newlines collapse to one line before the cut.
    text = "\n".join(fd.render_evidence({
        "annotations": ["a\n\n  b"], "commits": [{"sha": "abcdef012", "url": "https://example.test/c", "subject": "s\nt"}],
        "open_prs": [{"number": 1, "url": "https://example.test/p", "title": "p\r\nq"}]}))
    for want in ("Annotation: a b", "s t", "p q"):
        if want not in text:
            problems.append("M004: {0!r} not found in the rendered evidence".format(want))


def check_round_fixes(problems):
    """MF-028..MF-035: stale evidence read back to the last good build, script
    paths from the workflows, the diagnosis's quiet_days, completed runs."""
    import wc_board_status as bs

    # MF-028/MF-029: the last good run is on page 2; a bound hit is labelled.
    def run(i, day, conclusion):
        t = "2026-12-{0:02d}T05:00:00Z".format(day)
        return {"id": i, "html_url": "https://example.test/runs/{0}".format(i), "created_at": t,
                "run_started_at": t, "conclusion": conclusion}
    entry = {"workflows": [{"file": "w.yml"}]}
    due = {"feature": "demo", "state": "stale", "called_out_since": "2026-12-25", "last_good_at": "2026-12-01T05:00:00Z"}
    now = datetime.datetime(2026, 12, 25)
    pages = {1: [run(10 + d, d, "failure") for d in range(20, 2, -1)], 2: [run(2, 2, "failure"), run(1, 1, "success")]}

    def paged(path, method=None, fields=None):
        if "/runs?" in path:
            if "created=2026-12-01..2026-12-03" in path:
                return {"workflow_runs": pages[2]}
            return {"workflow_runs": pages[1]}
        if "/jobs" in path:
            return {"jobs": []}
        return []
    ev = fd.gather_one(entry, due, "own/repo", now, paged)
    if (ev.get("last_good") or {}).get("id") != 1 or (ev.get("first_bad") or {}).get("id") != 2:
        problems.append("round-fixes/stale-paging: last good {0}, first bad {1}; want runs 1 and 2 read from page 2".format(
            (ev.get("last_good") or {}).get("id"), (ev.get("first_bad") or {}).get("id")))
    pages[2] = [run(2, 2, "failure")]  # the last good run is never reached
    ev = fd.gather_one(entry, due, "own/repo", now, paged)
    text = "\n".join(fd.render_evidence(ev))
    if "Oldest failing run read" not in text or "First bad run" in text:
        problems.append("round-fixes/stale-bound: a bound hit before the last good run must say 'Oldest failing run read'")

    # MF-036..MF-040: one window read on the real merge-evidence file name;
    # hourly verdict runs between the audits are filtered out.
    def mrun(i, start, title, conclusion):
        return {"id": i, "html_url": "https://example.test/runs/{0}".format(i), "created_at": start,
                "run_started_at": start, "conclusion": conclusion, "display_title": title}
    window = [mrun(46585747149, "2026-12-01T05:49:12Z", "merge-evidence audit", "success"),
              mrun(46819926072, "2026-12-02T05:49:25Z", "merge-evidence audit", "failure")]
    window += [mrun(900 + h, "2026-12-01T{0:02d}:10:00Z".format(h), "merge-evidence verdict", "failure") for h in range(6, 24)]
    recent = [mrun(5000 + d, "2026-12-{0:02d}T05:49:00Z".format(d), "merge-evidence audit", "failure") for d in range(24, 5, -1)]

    def mgh(path, method=None, fields=None):
        if "/runs?" in path:
            if "page=" in path and "page=1" not in path:
                raise AssertionError("paged read: " + path)
            return {"workflow_runs": window if "created=2026-12-01..2026-12-03" in path else recent}
        return {"jobs": []} if "/jobs" in path else []
    ev = fd.gather_one({"workflows": [{"file": "wing-commander-merge-evidence.yml"}]},
                       {"feature": "merge evidence", "state": "stale", "last_good_at": "2026-12-01T05:49:12Z"},
                       "own/repo", now, mgh)
    if (ev.get("last_good") or {}).get("id") != 46585747149 or (ev.get("first_bad") or {}).get("id") != 46819926072:
        problems.append("round-fixes/window: last good {0}, first bad {1}; want 46585747149 and 46819926072".format(
            (ev.get("last_good") or {}).get("id"), (ev.get("first_bad") or {}).get("id")))
    if hasattr(fd, "STALE_MAX_PAGES"):
        problems.append("round-fixes/window: STALE_MAX_PAGES is unused and must go")

    # MF-042..MF-044: a wrapper that only calls a stage file lists the stage
    # file's paths; a bare `.github/actions/` adds none.
    import tempfile
    with tempfile.TemporaryDirectory() as root:
        wf = os.path.join(root, ".github", "workflows")
        os.makedirs(wf)
        with open(os.path.join(wf, "wrap.yml"), "w", encoding="utf-8") as fh:
            fh.write("jobs:\n  a:\n    uses: ./.github/workflows/stage.yml\n# see .github/actions/ here\n")
        with open(os.path.join(wf, "stage.yml"), "w", encoding="utf-8") as fh:
            fh.write("run: python .github/scripts/stage_tool.py\n")
        got = fd.workflow_scripts(["wrap.yml"], root=root)
    if ".github/workflows/stage.yml" not in got or ".github/scripts/stage_tool.py" not in got:
        problems.append("round-fixes/wrapper: a called workflow and its scripts were not followed: {0}".format(got))
    if any(p.rstrip("/") == ".github/actions" for p in got):
        problems.append("round-fixes/wrapper: a bare .github/actions/ reference added a path: {0}".format(got))

    # MF-030/MF-031: the script list comes from the workflow files.
    got = fd.workflow_scripts(["wing-commander-feature-diagnosis.yml"])
    if ".github/scripts/wc_feature_diagnosis.py" not in got:
        problems.append("round-fixes/scripts: workflow_scripts() missed a script the workflow runs: {0}".format(got))
    asked = []

    def quiet_gh(path, method=None, fields=None):
        if "/runs" in path:
            return {"workflow_runs": [run(9, 24, "success")]}
        if "/commits" in path:
            asked.append(path)
            return []
        return []
    fd.gather_one({"workflows": [{"file": "wing-commander-feature-diagnosis.yml"}]},
                  {"feature": "demo", "state": "not running", "last_signal": "last output 2026-12-22"},
                  "own/repo", now, quiet_gh)
    if not any("path=.github/scripts/wc_feature_diagnosis.py" in p for p in asked):
        problems.append("round-fixes/scripts: a not-running feature's script commits were not read")

    # MF-032/MF-033: about 47 hours old on a good day (feature health builds
    # ~06:37, reads Board status from 07:17 the day before, which carries the
    # diagnosis built ~07:53 the day before that), so 2 days would flap.
    registry = json.loads(open(os.path.join(HERE, "feature-health-registry.json"), encoding="utf-8").read())
    diag = next((e for e in registry if e["name"] == "feature diagnosis"), {})
    if diag.get("quiet_days") != 3:
        problems.append("round-fixes/quiet-days: the diagnosis's quiet_days is {0}, want 3 (a good day's signal is ~47 hours old)".format(
            diag.get("quiet_days")))

    # MF-034/MF-035: completed runs, so a run that ended red after uploading is read.
    urls = []

    def snap_gh(path, method=None, fields=None):
        urls.append(path)
        return {"workflow_runs": []}
    bs.diagnosis_snapshot("own/repo", gh_obj=snap_gh)
    if not urls or "status=completed" not in urls[0] or "status=success" in urls[0]:
        problems.append("round-fixes/snapshot: diagnosis_snapshot() must read completed runs, got {0}".format(urls[:1]))


def check_multi_workflow_and_paused(problems):
    """MF-007..MF-014: the evidence names the workflow that is failing; a
    stale builder is never left paused."""
    def run(i, day, conclusion):
        t = "2026-12-{0:02d}T05:00:00Z".format(day)
        return {"id": i, "html_url": "https://example.test/runs/{0}".format(i), "created_at": t,
                "run_started_at": t, "conclusion": conclusion}
    first = [run(1, 24, "skipped"), run(2, 20, "success")]
    second = [run(13, 24, "failure"), run(12, 23, "failure"), run(11, 22, "failure"), run(10, 20, "success")]

    def gh(path, method=None, fields=None):
        if "/workflows/a.yml/runs" in path:
            return {"workflow_runs": first}
        if "/workflows/b.yml/runs" in path:
            return {"workflow_runs": second}
        return {"jobs": []} if "/jobs" in path else []
    entry = {"workflows": [{"file": "a.yml", "cadence": "event"}, {"file": "b.yml", "cadence": "event"}]}
    ev = fd.gather_one(entry, {"feature": "demo", "state": "failing"}, "own/repo", datetime.datetime(2026, 12, 25), gh)
    if (ev.get("workflow"), (ev.get("last_good") or {}).get("id"), (ev.get("first_bad") or {}).get("id")) != ("b.yml", 10, 11):
        problems.append("multi-workflow/failing: evidence names {0}, last good {1}, first bad {2}; want b.yml, 10, 11".format(
            ev.get("workflow"), (ev.get("last_good") or {}).get("id"), (ev.get("first_bad") or {}).get("id")))

    # a truncated completed read is completed by one read per conclusion
    asked = []

    def cut(path, method=None, fields=None):
        if "/runs" in path:
            asked.append(path)
            if "status=completed" in path:
                return {"total_count": 150, "workflow_runs": [run(1, 24, "success")]}
            if "status=failure" in path:
                return {"workflow_runs": [run(2, 25, "failure")]}
            return {"workflow_runs": []}
        return []
    fd.gather_one({"workflows": [{"file": "a.yml"}]}, {"feature": "demo", "state": "quiet"}, "own/repo",
                  datetime.datetime(2026, 12, 25), cut)
    if not any("status=failure" in p for p in asked):
        problems.append("multi-workflow/truncated: a cut-off completed read was not completed per status")

    # a paused episode whose builder is stale is due, as stale
    eps = {"feature health": {"start": "2026-12-20", "state": "paused", "diagnosed": False, "record_url": None,
                              "clean_builds": 0, "stale": False, "last_build": "2026-12-23"}}
    fd.apply_build(eps, {"date": "2026-12-24", "states": {}}, {"feature health"}, today="2026-12-25")
    due = fd.compute_due(eps, [{"date": "2026-12-24", "states": {}}], {"feature health"})
    if eps["feature health"]["state"] != "stale" or [d["state"] for d in due] != ["stale"]:
        problems.append("paused-stale: a stale builder's paused episode must be due as stale, got {0} / {1}".format(
            eps["feature health"]["state"], due))


def check_workflow_text(text, problems, label):
    doc = yaml.safe_load(text)
    for job, allowed in ALLOWED_WRITES.items():
        j = (doc.get("jobs") or {}).get(job)
        if j is None:
            problems.append("{0}: job {1} is missing".format(label, job))
            continue
        perms = j.get("permissions")
        if perms is None:
            problems.append("{0}: job {1} has no permissions of its own".format(label, job))
            continue
        for scope, level in (perms or {}).items():
            if level == "write" and scope not in allowed:
                problems.append("{0}: job {1} holds {2}: write".format(label, job, scope))
    for job, j in (doc.get("jobs") or {}).items():
        for step in j.get("steps") or []:
            run = step.get("run") or ""
            for cmd in DISALLOWED_COMMANDS:
                if cmd in run:
                    problems.append("{0}: job {1} runs `{2}`".format(label, job, cmd))
    agent = (doc.get("jobs") or {}).get("agent") or {}
    for step in agent.get("steps") or []:
        env = json.dumps(step.get("env") or {}) + json.dumps(step.get("with") or {})
        # The action's own github_token is the job's token, which holds contents: read only.
        secrets = set(re.findall(r"secrets\.(\w+)", env)) - {"CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY"}
        if "app-token" in env.lower() or "GH_TOKEN" in env or secrets:
            problems.append("{0}: the agent step is given a write token".format(label))
        with_ = step.get("with") or {}
        if "default-allowed-tools" in with_ and re.search(r"Web(Fetch|Search)", with_["default-allowed-tools"]):
            problems.append("{0}: the agent step allows web tools".format(label))
        if "default-disallowed-tools" in with_ and not re.search(r"WebFetch", with_["default-disallowed-tools"]):
            problems.append("{0}: the agent step does not disallow web tools".format(label))
        if re.search(r"Write\(", str(with_.get("default-allowed-tools", ""))):
            problems.append("{0}: the agent step allows a Write(<path>) rule, which Claude Code never matches".format(label))
        if "actions/upload-artifact" in str(step.get("uses", "")) and with_.get("name") == "diagnosis-agent":
            cond = str(step.get("if", ""))
            if "agent-verdict.outputs.verdict == 'healthy'" not in cond:
                problems.append("{0}: the agent output upload is not conditioned on a healthy agent verdict".format(label))


def check_workflow(problems):
    if not os.path.exists(WORKFLOW):
        problems.append("workflow: wing-commander-feature-diagnosis.yml is missing")
        return
    with open(WORKFLOW, encoding="utf-8") as fh:
        text = fh.read()
    check_workflow_text(text, problems, "workflow")
    doc = yaml.safe_load(text)
    on = doc.get("on", doc.get(True)) or {}
    inputs = ((on.get("workflow_dispatch") or {}).get("inputs") or {})
    if "fresh_episode_record" not in inputs:
        problems.append("workflow: no fresh_episode_record input")
    if "if" in ((doc.get("jobs") or {}).get("staleness") or {}) and "FEATURE_DIAGNOSIS_PAUSED" in str(doc["jobs"]["staleness"]["if"]):
        problems.append("workflow: the diagnosis kill switch must not gate the staleness job")
    if (doc["jobs"]["staleness"].get("needs")):
        problems.append("workflow: the staleness job must depend on neither report")
    for token in ("claude-sonnet-5-5", "intended-turns: '8'","47 17 * * *", "53 7 * * *"):
        if token not in text:
            problems.append("workflow: lacks {0}".format(token))
    for name, case in load("workflow", "cases.json").items():
        found = []
        check_workflow_text(case["yaml"], found, name)
        if not any(case["expect_problem"] in p for p in found):
            problems.append("workflow/{0}: the check does not notice ({1})".format(name, case["expect_problem"]))


def self_check(problems):
    """Change the code's input and confirm a fixture notices (a gate that
    cannot fail its subject proves nothing)."""
    saved = fd.CLOSE_AFTER
    try:
        fd.CLOSE_AFTER = 3
        found = []
        io, _raw = sequence(load("reports", "sequences.json")["sc001"])
        if len(io.comments) == 2:
            found.append("a changed close rule did not change the fixture's record count")
        problems.extend("self-check: " + p for p in found)
    finally:
        fd.CLOSE_AFTER = saved
    saved_inert = fd.inert
    fd.inert = lambda t: str(t)
    try:
        ok, _bad = fd.validate_agent(load("agent", "cases.json")["forged"]["raw"], ["demo"],
                                     {"demo": ["https://example.test/runs/2"]})
        if "<!--" not in json.dumps(ok):
            problems.append("self-check: removing inert text did not show a live marker")
    finally:
        fd.inert = saved_inert


def main():
    problems = []
    for check in (check_sequences, check_evidence, check_stale_evidence, check_episodes, check_agent, check_stale,
                  check_enrich, check_runtime, check_builder_reading, check_quiet_commits, check_diagnosis_signal, check_record_limits, check_backlog_line, check_backlog_result, check_single_home, check_board_status, check_round_fixes, check_review_round1, check_maintainer_feedback, check_multi_workflow_and_paused, check_workflow, self_check):
        try:
            check(problems)
        except Exception as exc:  # noqa: BLE001 -- a crashing check is a finding
            where = traceback.extract_tb(exc.__traceback__)[-1]
            problems.append("{0} crashed: {1!r} at {2}:{3}".format(
                check.__name__, exc, os.path.basename(where.filename), where.lineno))
    if problems:
        print("verify-feature-diagnosis: FAIL")
        for p in problems:
            print("  - " + p)
        return 1
    print("verify-feature-diagnosis: ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""Feature health diagnosis (specs/152-feature-health-diagnosis): when a
feature stays called out by feature health, gather the evidence with code,
leave one record per episode, and never act on anything.

Usage:
  wc_feature_diagnosis.py due --reports DIR --episodes-state FILE --out due.json
  wc_feature_diagnosis.py gather --due due.json --out evidence.json
  wc_feature_diagnosis.py validate-agent --due due.json --evidence evidence.json
                                         --agent agent.json --out agent-valid.json
  wc_feature_diagnosis.py post --due due.json --evidence evidence.json
                               --agent agent-valid.json --status diagnosis-status.json
  wc_feature_diagnosis.py stale-check

The pure half (reports, episodes, due, pick, agent-day, inert, validate,
render, stale_check_plan) takes already-read data and an injected `now` and
does no I/O, so verify-feature-diagnosis.py drives every branch from
checked-in JSON. The runtime half reads through `gh` and writes only what
FR-010 allows: the record comment, its Maintenance backlog line, the episode
record and the Roadmap staleness comments.
"""
import base64
import datetime
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

DIAGNOSABLE = ("failing", "quiet", "not running", "unreadable")
CLOSE_AFTER = 2          # consecutive non-called-out builds that end an episode
STALE_DAYS = 2           # a daily builder is stale beyond cadence + one interval
AGENT_CAP = 5            # features handed to the agent step in one UTC day
AGENT_MODEL = "claude-sonnet-5-5"
AGENT_MAX_TURNS = 8
EPISODES_FILE = "episodes.json"
RECORD_MARKER = "wc-diagnosis-record"
AGENT_DAY_MARKER = "wc-diagnosis-agent-day"
STALE_MARKER = "wc-board-stale"
RECOVERED_MARKER = "wc-board-recovered"
BOARD_LOOP = "board loop"
MAX_RECORD_CHARS = 60000   # a comment holds 65,536; leave room for the fixed text
LIST_CAP = 25              # items shown per evidence list
ITEM_CHARS = 400           # characters shown per free-text item
LINE_ERRORS = 3            # error annotations quoted in a backlog line
# The three builders whose own staleness is read from their run history
# (FR-012): builder workflow file -> (registry feature, kill switch).
BUILDERS = {
    "wing-commander-feature-health.yml": ("feature health", "WING_COMMANDER_FEATURE_HEALTH_PAUSED"),
    "wing-commander-proof-list.yml": ("proof list", "WING_COMMANDER_PROOF_LIST_PAUSED"),
    "wing-commander-merge-evidence.yml": ("merge evidence audit", "WING_COMMANDER_MERGE_EVIDENCE_PAUSED"),
}
REASON_NO_CAUSE = {
    "failed": "the agent step failed",
    "limit": "of the daily limit",
    "invalid": "the agent's entry for it was invalid",
    "skipped": "the agent step did not run",
}
CALLOUT_RE = re.compile(r"^- `([^`]+)` — (failing|quiet|not running|paused|unreadable)\b(?:: (.*))?$", re.M)
BUILT_RE = re.compile(r"\*\*Feature health\*\* — built (\d{4}-\d\d-\d\d)")
UPDATED_RE = re.compile(r"^Updated (\d{4}-\d\d-\d\d \d\d:\d\d) UTC by the daily `board-status` job", re.M)


import wc_board_status  # noqa: E402
import wc_feature_health  # noqa: E402

# The one switch rule (owner decision 2026-11-27): a switch is on when its
# value is "true", case-blind and untrimmed. verify-board-status.py runs this.
switch_on = wc_board_status._switch_on


def parse_time(text):
    return datetime.datetime.strptime(text[:19], "%Y-%m-%dT%H:%M:%S")


def parse_day(text):
    return datetime.datetime.strptime(text[:10], "%Y-%m-%d").date()


# --------------------------------------------------------------------------
# Pure half
# --------------------------------------------------------------------------
def parse_report(text):
    """{"date", "states": {feature: {"state", "reason"}}} from a feature
    health section, or None when it carries no built line (unreadable)."""
    built = BUILT_RE.search(text or "")
    if not built:
        return None
    states = {name: {"state": state, "reason": reason or ""}
              for name, state, reason in CALLOUT_RE.findall(text)}
    return {"date": built.group(1), "states": states}


def called_out(report, feature):
    return (report["states"].get(feature) or {}).get("state")


def read_episodes(raw, markers_status):
    """(episodes, status). `raw` is the episodes.json text or None when the
    file does not exist; `markers_status` is "none" (no posted-record marker),
    "some" or "unreadable" (the marker read was incomplete). Missing file:
    empty only when no marker exists, else unreadable (FR-007, FR-011)."""
    if markers_status == "unreadable":
        return None, "unreadable: the posted-record proof could not be read completely"
    if raw is None:
        if markers_status == "none":
            return {}, "empty"
        return None, ("missing: the episode record is missing after a diagnosis record was posted; "
                      "start the diagnosis by hand once with fresh_episode_record")
    try:
        data = json.loads(raw)
        if data.get("version") != 1 or not isinstance(data.get("episodes"), dict):
            raise ValueError("unexpected shape")
    except (ValueError, AttributeError) as exc:
        return None, "unreadable: episodes.json does not parse ({0})".format(exc)
    return data["episodes"], "ok"


def dump_episodes(episodes):
    return json.dumps({"version": 1, "episodes": episodes}, indent=1, sort_keys=True) + "\n"


def apply_build(episodes, report, stale, today=None):
    """One build's effect on the episodes (FR-006), in place. Idempotent per
    build date through `last_build`. `stale` is the set of features whose
    builder is stale: staleness counts as called out and its builds do not
    count toward closing."""
    date = report["date"]
    features = set(episodes) | set(report["states"]) | set(stale)
    for name in sorted(features):
        ep = episodes.get(name)
        state = called_out(report, name)
        if ep is not None and ep.get("last_build", "") >= date:
            continue
        if name in stale:
            if ep is None:
                # The episode starts the day the diagnosis first saw the
                # builder stale, not on an older report's date (FR-004).
                ep = episodes[name] = new_episode(today or date, "stale")
            ep.update(stale=True, clean_builds=0, last_build=date)
            if ep.get("state") == "paused":
                ep["state"] = "stale"
            continue
        if ep is not None:
            ep["stale"] = False
        if state in DIAGNOSABLE:
            if ep is None:
                ep = episodes[name] = new_episode(date, state)
            ep.update(state=state, clean_builds=0, last_build=date)
        elif state == "paused":
            if ep is not None:
                ep.update(state="paused", clean_builds=0, last_build=date)
        elif ep is not None:
            ep["clean_builds"] = min(ep.get("clean_builds", 0) + 1, CLOSE_AFTER)
            ep["last_build"] = date
            if ep["clean_builds"] >= CLOSE_AFTER:
                del episodes[name]
    return episodes


def new_episode(date, state):
    return {"start": date, "state": state, "diagnosed": False, "record_url": None,
            "clean_builds": 0, "stale": state == "stale"}


def compute_due(episodes, reports, stale, fresh=False):
    """The due list from the episodes already updated by apply_build. A
    feature is due when its episode is open, undiagnosed, and it is in a
    diagnosable state in the two newest reports or its builder is stale; with
    `fresh` the diagnosed flag is ignored (FR-007a). Never paused."""
    due = []
    newest = reports[:2]
    for name in sorted(episodes):
        ep = episodes[name]
        if ep.get("diagnosed") and not fresh:
            continue
        is_stale = name in stale
        if ep["state"] == "paused" and not is_stale:
            continue
        twice = (len(newest) == 2 and all(called_out(r, name) in DIAGNOSABLE for r in newest))
        if not (is_stale or twice):
            continue
        # A stale builder is "stale" even when its newest report says quiet:
        # the report is old, and "quiet" would send the evidence to the wrong
        # reading (FR-012).
        if is_stale:
            state = "stale"
        elif newest and called_out(newest[0], name) in DIAGNOSABLE:
            state = called_out(newest[0], name)
        else:
            state = ep["state"]
        due.append({"feature": name, "state": state, "called_out_since": ep["start"],
                    "reason": "stale" if is_stale and not twice else "two-build", "fresh": bool(fresh)})
    return due


def enrich_due(due, reports):
    """Put the report-derived evidence on each due entry (FR-004), in place.
    `reports` is newest first. `reason_text` and `last_signal` come from the
    feature's call-out line in the newest report (a quiet feature's reason
    names its last output signal); `last_readable_build` is the date of the
    newest report in which the feature was not called out *unreadable*, and
    is left unset when no report read shows that."""
    for d in due:
        name = d["feature"]
        newest = (reports[0]["states"].get(name) or {}) if reports else {}
        d["reason_text"] = newest.get("reason", "")
        if d.get("state") == "quiet" and d["reason_text"]:
            d["last_signal"] = d["reason_text"]
        for r in reports:
            if called_out(r, name) != "unreadable":
                d["last_readable_build"] = r["date"]
                break
    return due


def plan_run(raw_episodes, markers_status, reports, stale, paused=False, fresh=False,
             last_good_run=None, today="1970-01-01"):
    """The whole `due` decision. Returns {"skip": None | {"why", "last_good_run"},
    "paused": bool, "due": [...], "episodes": {...}|None}. FR-003/FR-011/FR-013:
    unreadable reports skip every feature but a stale builder; an unreadable
    episode record skips everything."""
    if paused:
        return {"skip": None, "paused": True, "due": [], "episodes": None}
    eps, status = ({}, "empty") if fresh else read_episodes(raw_episodes, markers_status)
    if eps is None:
        return {"skip": {"why": status, "last_good_run": last_good_run}, "paused": False,
                "due": [], "episodes": None}
    reports = [r for r in reports if r]
    reports.sort(key=lambda r: r["date"], reverse=True)  # stable: newest run first within a day
    # One build per day: a manual build after the scheduled one is the same
    # day's reading, not a second consecutive daily build (FR-002).
    reports = list({r["date"]: r for r in reversed(reports)}.values())[::-1]
    reports_ok = len(reports) >= 1
    eps = json.loads(json.dumps(eps))
    if reports_ok:
        for report in reversed(reports[:2]):
            apply_build(eps, report, stale, today)
        due = compute_due(eps, reports, stale, fresh)
        skip = None
    else:
        for name in sorted(stale):
            if name not in eps:
                eps[name] = new_episode(today, "stale")
        # unreadable reports: only a stale builder is diagnosed (FR-011).
        due = [d for d in compute_due(eps, [], stale, fresh) if d["feature"] in stale]
        skip = {"why": "the feature-health reports could not be read", "last_good_run": last_good_run}
    return {"skip": skip, "paused": False, "due": due, "episodes": eps}


def builder_stale(last_good, now, kill_switch_on):
    """FR-012: stale when its last good build is more than STALE_DAYS old; a
    builder whose own kill switch is set is never stale. `last_good` None
    (never built in the window) is stale."""
    if kill_switch_on:
        return False
    if last_good is None:
        return True
    return now - parse_time(last_good) > datetime.timedelta(days=STALE_DAYS)


def stale_features(builder_readings, now):
    """{feature: last_good} for stale builders. `builder_readings` maps a
    builder workflow file to {"last_good": iso|None, "kill_switch": bool}."""
    out = {}
    for file, (feature, _switch) in BUILDERS.items():
        r = builder_readings.get(file)
        if r is not None and builder_stale(r.get("last_good"), now, r.get("kill_switch")):
            out[feature] = r.get("last_good")
    return out


def pick(due, cap=AGENT_CAP):
    """At most `cap` due features for the agent, longest called out first."""
    return [d["feature"] for d in sorted(due, key=lambda d: (d["called_out_since"], d["feature"]))][:cap]


def agent_day(comments_status, comments, utc_date):
    """True when the agent step may run today: its proof was not found and the
    read was complete (FR-008). A read that cannot be completed says no."""
    if comments_status != "ok":
        return False
    needle = "<!-- {0}:{1} -->".format(AGENT_DAY_MARKER, utc_date)
    return not any(needle in (c or "") for c in comments)


def trusted_bodies(comments, owner=None):
    """Bodies of the comments whose author may write a marker: the owner or a
    bot account. Any other commenter's marker is not proof (FR-008)."""
    owner = (owner if owner is not None else os.environ.get("GITHUB_REPOSITORY_OWNER", "")).lower()
    out = []
    for c in comments:
        login = ((c.get("user") or {}).get("login") or "").lower()
        if login and (login.endswith("[bot]") or login == owner):
            out.append(c.get("body") or "")
    return out


def inert(text):
    """Neutralise what is not the script's own: mentions, HTML comments,
    pipeline markers and closing keywords before #N (FR-005, SC-010)."""
    t = str(text if text is not None else "")
    t = t.replace("<!--", "&lt;!--").replace("-->", "--&gt;")
    t = re.sub(r"@(?=[A-Za-z0-9_])", "@\u200b", t)
    t = re.sub(r"\b(wing-commander|wc)-([a-z][a-z-]*)(?=:)", lambda m: m.group(1) + "\u200b-" + m.group(2), t)
    # A `[wc:<id> held]` token in gathered text would claim or hold the line
    # it lands in (board_backlog_lines.ANNOTATION_RE).
    t = t.replace("[wc:", "[wc\u200b:")
    # Every `#N` and `GH-N` is broken, not only those after a keyword: the
    # closing-keyword pattern has one home (board_backlog_lines.CLOSING_RE).
    t = re.sub(r"#(?=\d)", "#\u200b", t)
    # Links and images the script did not gather: break `](`, `![` and the
    # scheme of a bare URL so nothing renders live (SC-010, FR-005).
    t = t.replace("](", "]\u200b(").replace("![", "!\u200b[")
    t = re.sub(r"(?i)\b([a-z][a-z0-9+.-]*):(?=//)", lambda m: m.group(1) + ":\u200b", t)
    t = re.sub(r"(?i)\bwww\.", "www\u200b.", t)
    t = re.sub(r"\bGH-(?=\d)", "GH-\u200b", t, flags=re.I)
    return t


def validate_agent(raw, due_names, links_by_feature):
    """({feature: {"cause", "links"}}, {feature: reason}) from the agent's raw
    text: strict JSON, given features only, links kept only when gathered; a
    bad entry loses only that feature's cause (data-model.md AgentResult)."""
    try:
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError("not an object")
    except (ValueError, TypeError):
        return {}, {n: "invalid" for n in due_names}
    ok, bad = {}, {}
    for name in due_names:
        entry = data.get(name)
        if (not isinstance(entry, dict) or set(entry) - {"cause", "links"}
                or not isinstance(entry.get("cause"), str) or not entry["cause"].strip()
                or not isinstance(entry.get("links", []), list)
                or not all(isinstance(x, str) for x in entry.get("links", []))):
            bad[name] = "invalid"
            continue
        allowed = set(links_by_feature.get(name, []))
        cause = " ".join(entry["cause"].split())
        if len(cause) > 400:
            cause = cause[:399] + "…"
        ok[name] = {"cause": inert(cause),
                    "links": [x for x in entry.get("links", []) if x in allowed][:10]}
    return ok, bad


def _link(item):
    return "[{0}]({1})".format(inert(item.get("label") or item["url"]), item["url"]) if item.get("url") else inert(item.get("label", ""))


def _one_line(text):
    """Gathered text on one line: whitespace runs collapsed, neutralised,
    then cut to ITEM_CHARS."""
    return inert(" ".join(str(text).split()))[:ITEM_CHARS]


def render_evidence(ev):
    """The state's evidence section as Markdown lines (FR-004); every item
    carries its link, every unreadable item is named."""
    out, one = [], _one_line

    def capped(items):
        """The first LIST_CAP items; a final line says how many were left out."""
        items = list(items or [])
        if len(items) > LIST_CAP:
            out_left.append(len(items) - LIST_CAP)
        return items[:LIST_CAP]

    out_left = []
    if ev.get("no_last_good"):
        out.append("- Last good run: none in the window read")
    if ev.get("last_good"):
        out.append("- Last good run: [{0}]({1}) started {2}".format(ev["last_good"]["id"], ev["last_good"]["url"],
                                                                     ev["last_good"]["start"]))
    if ev.get("first_bad"):
        out.append("- {0}: [{1}]({2}) started {3}".format(
            "Oldest failing run read" if ev.get("oldest_failing_read") else "First bad run",
            ev["first_bad"]["id"], ev["first_bad"]["url"], ev["first_bad"]["start"]))
    for key, label in (("jobs_good", "Jobs, last good run"), ("jobs_bad", "Jobs, first bad run")):
        if ev.get(key):
            out.append("- {0}: ".format(label) + "; ".join(
                "{0} {1}".format(inert(j["name"]), inert(j["conclusion"])) for j in ev[key]))
    for a in capped(ev.get("annotations")):
        out.append("- Annotation: {0}".format(one(a)))
    if ev.get("newest_bad"):
        out.append("- Newest failing run: [{0}]({1}) started {2}".format(
            ev["newest_bad"]["id"], ev["newest_bad"]["url"], ev["newest_bad"]["start"]))
    for a in capped(ev.get("newest_annotations")):
        out.append("- Annotation, newest failing run: {0}".format(one(a)))
    if ev.get("last_run"):
        out.append("- Last run: [{0}]({1}) started {2}".format(ev["last_run"]["id"], ev["last_run"]["url"],
                                                               ev["last_run"]["start"]))
    if ev.get("missed_cadence"):
        out.append("- Missed cadence: {0}".format(inert(ev["missed_cadence"])))
    if ev.get("last_signal"):
        out.append("- Last output signal: {0}".format(inert(ev["last_signal"])))
    for r in capped(ev.get("runs")):
        out.append("- Run since: [{0}]({1}) {2}".format(r["id"], r["url"], inert(r["conclusion"])))
    if ev.get("reason"):
        out.append("- Reason feature health recorded: {0}".format(inert(ev["reason"])))
    if ev.get("last_readable_build"):
        out.append("- Last build in which it was readable: {0}".format(inert(ev["last_readable_build"])))
    for c in capped(ev.get("commits")):
        out.append("- Commit: [{0}]({1}) {2}".format(c["sha"][:7], c["url"], one(c["subject"])))
    for r in capped(ev.get("own_records")):
        out.append("- Own record: {0}".format(_link(r)))
    for p in capped(ev.get("open_prs")):
        out.append("- Open pull request: [#{0}]({1}) {2}".format(p["number"], p["url"], one(p["title"])))
    for u in capped(ev.get("unreadable_items")):
        out.append("- unreadable: {0} — {1}".format(one(u["item"]), one(u["reason"])))
    if out_left:
        out.append("- {0} more item(s) left out of the lists above (each list shows at most {1})".format(
            sum(out_left), LIST_CAP))
    return out


def render_record(due, ev, cause, no_cause_reason, backlog, owner):
    """The record comment (contracts/diagnosis-record.md items 1 to 7)."""
    name, start = due["feature"], due["called_out_since"]
    lines = ["<!-- {0}:{1}:{2} -->".format(RECORD_MARKER, name, start),
             "### Diagnosis: {0} — {1} ({2})".format(inert(name), due["state"], inert(ev.get("workflow") or "no workflow")),
             "", "Called out since: {0}".format(start), "", "**Evidence**"]
    evidence_lines = render_evidence(ev) or ["- nothing gathered"]
    # A comment holds 65,536 characters; keep the whole record under
    # MAX_RECORD_CHARS by dropping evidence lines from the end and saying how
    # many were left out (FR-005, FR-008).
    fixed = len("\n".join(lines)) + 2000 + len(cause["cause"] if cause else "") + sum(len(x) + 3 for x in (cause or {}).get("links", []))
    budget, kept, used = MAX_RECORD_CHARS - fixed, [], 0
    for ln in evidence_lines:
        if used + len(ln) + 1 > budget:
            break
        kept.append(ln)
        used += len(ln) + 1
    if len(kept) < len(evidence_lines):
        kept.append("- {0} more evidence line(s) left out to keep the record under the comment size limit".format(
            len(evidence_lines) - len(kept)))
    lines += kept
    lines.append("")
    if cause:
        lines.append("Likely cause (proposal, not acted on): {0}".format(cause["cause"]))
        lines += ["- {0}".format(x) for x in cause["links"]]
    else:
        lines.append("Likely cause (proposal, not acted on): cause not worked out — {0}".format(
            REASON_NO_CAUSE.get(no_cause_reason, "the agent step did not run")))
    lines += ["", "Backlog line: {0}".format(backlog), "", "cc @{0}".format(owner)]
    return "\n".join(lines) + "\n"


# The runner's own messages under a failed step or a cancelled job, matched
# whole: they name no error. A longer message that ends the same way
# ("TaskCanceledException: The operation was canceled.") is a real one.
_NO_ERROR = re.compile(r"Process completed with exit code -?\d+\.?|The operation was canceled\.?"
                       r"|The (?:job|strategy configuration) was canceled because .*"
                       r"|The run was canceled by @\S+"
                       r"|Canceling since a higher priority waiting request for .* exists", re.S)


def backlog_line(due, ev, url):
    """The Maintenance backlog line (contracts/diagnosis-record.md "Backlog
    line"). It states the defect itself: the board loop's fixer reads this
    text only and cannot open the record it links, so a line that was just a
    link was held as "no defect stated" (2026-12-27). The newest failing run's
    error comes before the first one's, since the first may be a different
    failure, long fixed. The agent's cause stays in the record: the system
    must not act on it (FR-005), and the fixer acts on this text. Always one
    line, with no annotation token."""
    where = " (`{0}`)".format(inert(ev["workflow"])) if ev.get("workflow") else ""
    state = "stale (its report is no longer built)" if due["state"] == "stale" else inert(due["state"])
    parts = ["{0}{1} is {2}, called out since {3}.".format(
        inert(due["feature"]), where, state, due["called_out_since"])]
    if ev.get("last_good"):
        parts.append("Last good run: {0}.".format(ev["last_good"]["start"][:10]))
    elif ev.get("no_last_good"):
        parts.append("Last good run: none in the window read.")
    if ev.get("recovered"):
        parts.append("Its newest run succeeded, so it may have recovered since the report that called it out.")
    first = "Oldest failing run read" if ev.get("oldest_failing_read") else "First bad run"
    if ev.get("first_bad"):
        parts.append("{0}: {1}.".format(first, ev["first_bad"]["start"][:10]))
    for run, key, label in (("newest_bad", "newest_errors", "Newest failing run"), ("first_bad", "errors", first)):
        if not ev.get(run):
            continue
        day, errors = ev[run]["start"][:10], ev.get(key) or []
        if errors:
            shown = [_one_line(e) for e in errors[:LINE_ERRORS]]
            if len(errors) > LINE_ERRORS:
                shown.append("and {0} more".format(len(errors) - LINE_ERRORS))
            parts.append("Error in the run of {0}: {1}.".format(day, "; ".join(shown)))
            break
        # Said, so an older error below is not read as the current one, nor a
        # line with no error as one that forgot it (FR-005).
        parts.append("The {0}, of {1}, gave no readable error.".format(label[0].lower() + label[1:], day))
    for key, label in (("missed_cadence", "Missed cadence"), ("last_signal", "Last output signal"),
                       ("reason", "Reason feature health recorded")):
        if ev.get(key):
            parts.append("{0}: {1}.".format(label, _one_line(ev[key])))
    for u in ev.get("unreadable_items") or []:
        # Without its run history the line rests on nothing read: say so.
        if u["item"].startswith("runs of "):
            parts.append("Unreadable: {0} ({1}).".format(_one_line(u["item"]), _one_line(u["reason"])))
    return "- [ ] diagnosis: {0} Record: {1}".format(" ".join(parts), url)


def stale_check_plan(body, comments, now, paused):
    """The Roadmap comments the staleness check writes (FR-015): a list of
    comment bodies, empty when there is nothing to say. Reads the body's
    Updated line, never updated_at."""
    if paused:
        return []
    m = UPDATED_RE.search(body or "")
    if not m:
        return []
    updated = parse_time(m.group(1).replace(" ", "T") + ":00")
    day = updated.strftime("%Y-%m-%d")
    stale_tag = "<!-- {0}:{1} -->".format(STALE_MARKER, day)
    recovered_tag = "<!-- {0}:{1} -->".format(RECOVERED_MARKER, day)
    seen = "\n".join(comments or [])
    if now - updated > datetime.timedelta(days=STALE_DAYS):
        if stale_tag in seen:
            return []
        return [stale_tag + "\nBoard status has not been rewritten since {0} UTC (more than {1} days).".format(
            updated.strftime("%Y-%m-%d %H:%M"), STALE_DAYS)]
    if stale_tag_any(seen) and not recovered_after(seen):
        return [recovered_tag + "\nBoard status is being rewritten again (updated {0} UTC).".format(
            updated.strftime("%Y-%m-%d %H:%M"))]
    return []


def stale_tag_any(seen):
    return "<!-- {0}:".format(STALE_MARKER) in seen


def recovered_after(seen):
    """True when the newest stale marker already has a recovery after it."""
    last_stale = seen.rfind("<!-- {0}:".format(STALE_MARKER))
    return seen.rfind("<!-- {0}:".format(RECOVERED_MARKER)) > last_stale


def status_block(episodes, plan, no_cause_features, built_at=None):
    """The data the Board status diagnosis block reads (diagnosis-status.json).
    `built_at` (ISO, UTC) is the registry signal of the feature diagnosis."""
    return {"built_at": built_at, "skipped": plan.get("skip"), "paused": bool(plan.get("paused")),
            "cause_not_worked_out": sorted(no_cause_features),
            "episodes": {n: {"state": e["state"], "record_url": e.get("record_url")}
                         for n, e in sorted((episodes or {}).items())}}


def post_records(due, evidence, agent, owner, io, episodes, daily_limit_features=(), agent_ran=True,
                failures=None):
    """Write each due feature's record in the safe order (research D3): the
    episode record first, then the comment (its marker is the proof), then
    the backlog line, then the comment's final text. `io` offers
    posted_markers(), post_comment(body)->url, patch_comment(url, body),
    add_backlog(line)->error|None, save_episodes(episodes). Returns the
    features that carry no cause."""
    no_cause = {}
    failures = failures if failures is not None else []
    posted = io.posted_markers()
    for d in due:
        name = d["feature"]
        ep = episodes.setdefault(name, new_episode(d["called_out_since"], d["state"]))
        ep.update(state=d["state"], stale=d["reason"] == "stale")
        marker = "{0}:{1}:{2}".format(RECORD_MARKER, name, d["called_out_since"])
        if marker in posted and not d.get("fresh"):
            ep["diagnosed"] = True
            if not ep.get("record_url") and isinstance(posted, dict) and posted.get(marker):
                ep["record_url"] = posted[marker]
            continue
        cause = (agent or {}).get("valid", {}).get(name)
        why = None
        if not cause:
            why = ((agent or {}).get("invalid", {}).get(name)
                   or ("skipped" if not agent_ran
                       else "limit" if name in daily_limit_features else "failed"))
            no_cause[name] = why
        ev = evidence.get(name, {})
        ep["diagnosed"] = False
        try:
            io.save_episodes(episodes)
            url = io.post_comment(render_record(d, ev, cause, why, "pending", owner))
        except (RuntimeError, ValueError, OSError) as exc:
            # One refused post must not hold back the other records (MF-017):
            # the feature stays undiagnosed, so the next run tries it again.
            failures.append("{0}: {1}".format(name, exc))
            continue
        ep.update(diagnosed=True, record_url=url)
        if name == BOARD_LOOP:
            backlog = "none is filed for the board loop"
        else:
            try:
                err = io.add_backlog(backlog_line(d, ev, url))
            except Exception as exc:  # noqa: BLE001 -- named in the record, never stops the loop
                err = (str(exc).strip().splitlines() or [type(exc).__name__])[0]
            backlog = ("could not be written ({0})".format(inert(err)) if err
                       else "filed on the Maintenance backlog issue as \"diagnosis: {0}\"".format(inert(name)))
        try:
            try:
                io.patch_comment(url, render_record(d, ev, cause, why, backlog, owner))
            except (RuntimeError, ValueError, OSError):
                io.patch_comment(url, render_record(d, ev, cause, why, backlog, owner))  # one retry
        except (RuntimeError, ValueError, OSError) as exc:
            failures.append("{0}: the posted record could not be completed ({1})".format(name, exc))
    try:
        io.save_episodes(episodes)
    except (RuntimeError, ValueError, OSError) as exc:
        failures.append("episode record: {0}".format(exc))
    return no_cause


# --------------------------------------------------------------------------
# Runtime half
# --------------------------------------------------------------------------
def gh_json(path, method=None, fields=None):
    cmd = ["gh", "api", path]
    if method:
        cmd += ["--method", method]
    for k, v in (fields or {}).items():
        cmd += ["-f", "{0}={1}".format(k, v)]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(((r.stderr or r.stdout).strip().splitlines() or ["gh api failed"])[-1])
    return json.loads(r.stdout) if r.stdout.strip() else {}


def list_pages(gh, path, max_pages=20):
    """Every item of a list endpoint, or RuntimeError when it cannot be
    completed (an incomplete read is an unreadable one)."""
    items = []
    for page in range(1, max_pages + 1):
        got = gh("{0}{1}per_page=100&page={2}".format(path, "&" if "?" in path else "?", page))
        items.extend(got)
        if len(got) < 100:
            return items
    raise RuntimeError("more than {0} items".format(max_pages * 100))


def link_set(ev):
    urls = []
    for key in ("last_good", "first_bad", "newest_bad", "last_run"):
        if ev.get(key):
            urls.append(ev[key]["url"])
    for key in ("runs", "commits", "open_prs", "own_records"):
        urls += [x["url"] for x in ev.get(key) or [] if x.get("url")]
    return sorted(set(urls))


def _run_ref(run):
    return {"id": run["id"], "url": run["html_url"], "start": run.get("run_started_at") or run["created_at"],
            "conclusion": run.get("conclusion") or "other"}


_SCRIPT_REF = re.compile(r"(?:\./)?\.github/(scripts|actions)/([A-Za-z0-9_./-]+)")


_CALLED_WORKFLOW = re.compile(r"uses:\s*\./\.github/workflows/([A-Za-z0-9_.-]+\.ya?ml)")


def workflow_scripts(workflows, root=None):
    """Every `.github/scripts/<name>` and `./.github/actions/<name>` the
    feature's workflow files in the checkout reference (FR-004). The list is
    read from the workflows, so the registry carries no second hand-kept one."""
    root = root or os.path.dirname(os.path.dirname(HERE))
    found = []
    files = list(workflows)
    texts = {}
    for w in list(files):
        try:
            with open(os.path.join(root, ".github", "workflows", w), encoding="utf-8") as fh:
                texts[w] = fh.read()
        except OSError:
            continue
        # A wrapper that only calls a stage file: follow it one level.
        for called in _CALLED_WORKFLOW.findall(texts[w]):
            if called not in files:
                files.append(called)
                try:
                    with open(os.path.join(root, ".github", "workflows", called), encoding="utf-8") as fh:
                        texts[called] = fh.read()
                except OSError:
                    pass
    for called in files[len(workflows):]:
        path = ".github/workflows/" + called
        if called in texts and path not in found:
            found.append(path)
    for w in files:
        text = texts.get(w)
        if text is None:
            continue
        for kind, rest in _SCRIPT_REF.findall(text):
            rest = rest.rstrip("./-")
            if kind == "actions":
                rest = "/".join(rest.split("/")[:1])
            if not rest:
                continue
            path = ".github/{0}/{1}".format(kind, rest)
            if path not in found:
                found.append(path)
    return found


def gather_one(entry, due, repo, now, gh, default_branch="main"):
    """Evidence for one due feature, using only the workflow that made the
    feature called out (spec 126 FR-018). Each failed read becomes an
    unreadable item; nothing here writes."""
    ev = {"unreadable_items": [], "workflow": None}

    def attempt(item, fn, default=None):
        try:
            return fn()
        except (RuntimeError, KeyError, ValueError, TypeError, OSError) as exc:
            ev["unreadable_items"].append({"item": item, "reason": str(exc) or "read failed"})
            return default

    state = due["state"]
    ev["state"] = state
    workflows = [w["file"] for w in entry["workflows"]]
    # Only the events feature health counts: a pull request's own red run is
    # not this feature failing.
    events = {w["file"]: w.get("events") or (None,) for w in entry["workflows"]}
    file = workflows[0]
    runs_by_file = {}
    # A builder's staleness is read from its default-branch runs
    # (wc_board_status.section_snapshot): a dispatch refused on another branch
    # is not its failure.
    on_branch = "&branch={0}".format(default_branch) if state == "stale" else ""

    def read_runs(f):
        rows = {}
        for event in events[f]:
            base = "repos/{0}/actions/workflows/{1}/runs?per_page=100".format(repo, f) + on_branch
            if event:
                base += "&event={0}".format(event)
            bodies = [gh(base + "&status=completed")]
            if (bodies[0].get("total_count") or 0) > len(bodies[0].get("workflow_runs") or []):
                # A cut-off read: also read each conclusion's newest page, as
                # wc_feature_health.fetch_runs does, and merge by run id.
                bodies += [gh(base + "&status={0}".format(s)) for s in wc_feature_health.RUN_STATUSES]
            for body in bodies:
                rows.update((r["id"], r) for r in body.get("workflow_runs") or [])
        return list(rows.values())

    def started_of(r):
        return r.get("run_started_at") or r["created_at"]

    for f in workflows:
        runs = attempt("runs of {0}".format(f), lambda f=f: read_runs(f), [])
        if f == "wing-commander-merge-evidence.yml":
            # Only the daily audit's runs build the report; an hourly verdict run is not the audit (FR-012).
            runs = [r for r in runs if r.get("display_title") in wc_board_status.MERGE_EVIDENCE_AUDIT_TITLES]
        runs_by_file[f] = sorted(runs, key=started_of, reverse=True)
    found = None
    if state == "failing":
        cutoff = now - datetime.timedelta(days=wc_feature_health.WINDOW_DAYS)
        counted = {}
        for f in workflows:
            counted[f] = [r for r in runs_by_file[f]
                          if r.get("conclusion") not in wc_feature_health.NOT_QUALIFYING
                          and parse_time(started_of(r)) >= cutoff]
        found = (next((f for f in workflows
                       if counted[f] and all(r.get("conclusion") != "success"
                                             for r in counted[f][:wc_feature_health.FAILING_WINDOW])), None)
                 or next((f for f in workflows
                          if counted[f] and counted[f][0].get("conclusion") != "success"), None))
        if found:
            file = found
        elif any(counted.values()):
            # Called out by an earlier report, and no workflow read fails now.
            file = max((f for f in workflows if counted[f]), key=lambda f: started_of(counted[f][0]))
            ev["recovered"] = not ev["unreadable_items"]
    elif state == "not running":
        scheduled = [w["file"] for w in entry["workflows"] if w.get("cadence") == "schedule"]
        if scheduled:
            file = (next((f for f in scheduled if not runs_by_file[f]), None)
                    or min(scheduled, key=lambda f: started_of(runs_by_file[f][0])))
    # Every workflow, when no one of them is known to be the called-out one.
    ev["workflow"] = file if found or state in ("not running", "stale") else ", ".join(workflows)
    runs = runs_by_file.get(file, [])
    # A history that could not be read shows no missed run and no missing
    # good run (FR-005).
    unread = any(u["item"] == "runs of {0}".format(file) for u in ev["unreadable_items"])
    good_at = due.get("last_good_at")
    window_pair = None
    if state == "stale" and good_at and runs:
        # Read further pages back to the builder's last good build, bounded
        # (FR-004, FR-012); past the bound the first bad run is only the
        # oldest failing run read.
        def started(r):
            return r.get("run_started_at") or r["created_at"]
        # One read of the window that opens on the last good build's day and
        # runs two days past it, not a page walk (FR-004, FR-012).
        def window_runs():
            day = datetime.datetime.strptime(good_at[:10], "%Y-%m-%d")
            end = (day + datetime.timedelta(days=2)).strftime("%Y-%m-%d")
            got = gh("repos/{0}/actions/workflows/{1}/runs?status=completed&created={2}..{3}&per_page=100".format(
                repo, file, good_at[:10], end) + on_branch).get("workflow_runs") or []
            if file == "wing-commander-merge-evidence.yml":
                got = [r for r in got if r.get("display_title") in wc_board_status.MERGE_EVIDENCE_AUDIT_TITLES]
            return sorted(got, key=started)
        window = attempt("runs of {0} around {1}".format(file, good_at), window_runs, [])
        # Compare parsed instants, not strings: formats may differ in
        # fractions or offset suffix.
        good_t = parse_time(good_at)
        wgood = next((r for r in window if parse_time(started(r)) == good_t and r.get("conclusion") == "success"), None)
        wbad = None
        if wgood:
            wbad = next((r for r in window if parse_time(started(r)) > good_t and r.get("conclusion") not in ("success", None)), None)
        if wgood and wbad:
            window_pair = (wgood, wbad)
        elif parse_time(started(runs[-1])) > good_t:
            ev["oldest_failing_read"] = True
    qualifying = [r for r in runs if r.get("conclusion") not in ("skipped", "cancelled", "neutral")]
    commits_since = None
    if state == "stale":
        # A stale builder's nightly runs may all be cancelled; a run after the
        # last good build that did not build the report is the bad run, so
        # cancelled and skipped runs stay in (FR-004, FR-012).
        qualifying = [r for r in runs if r.get("conclusion") is not None]
    if state == "failing" or (state == "stale" and qualifying and (qualifying[0].get("conclusion") != "success")):
        good = next((r for r in qualifying if r["conclusion"] == "success"), None)
        bad = [r for r in qualifying if r["conclusion"] != "success"]
        first_bad = None
        for r in reversed(bad):
            if good is None or (r.get("run_started_at") or r["created_at"]) > (good.get("run_started_at") or good["created_at"]):
                first_bad = r
                break
        if window_pair:
            good, first_bad = window_pair
        if good:
            ev["last_good"] = _run_ref(good)
        elif not unread:
            ev["no_last_good"] = True
        if first_bad:
            ev["first_bad"] = _run_ref(first_bad)

        def failure_annotations(jobs):
            """(every error annotation, for the record; the distinct ones that
            name an error, for the backlog line), failed jobs' before
            cancelled ones'. A job that succeeded holds no error of the run,
            whatever a continue-on-error step in it annotated. A job whose
            annotations could not be read is counted among the quoted
            errors, so a partial read is not told as the whole (FR-005)."""
            ann, errors, unread_jobs = [], {}, 0
            for j in sorted(jobs, key=lambda j: j.get("conclusion") in ("cancelled", "success", "skipped")):
                got = attempt("annotations of job {0}".format(j["id"]), lambda j=j: gh(
                    "repos/{0}/check-runs/{1}/annotations?per_page=100".format(repo, j["id"])) or [])
                if got is None:
                    unread_jobs += j.get("conclusion") not in ("success", "skipped")
                for a in got or []:
                    if a.get("annotation_level") != "failure":
                        continue
                    message = str(a.get("message") or "").strip()
                    ann.append("{0}: {1}".format(j["name"], message))
                    if (message and j.get("conclusion") not in ("success", "skipped")
                            and not _NO_ERROR.fullmatch(message)):
                        errors.setdefault(message, ann[-1])
            quoted = list(errors.values())
            if quoted and unread_jobs:
                quoted.insert(LINE_ERRORS - 1, "the errors of {0} more job(s) could not be read".format(unread_jobs))
            return ann, quoted

        for key, run in (("jobs_good", good), ("jobs_bad", first_bad)):
            if run:
                jobs = attempt("jobs of run {0}".format(run["id"]), lambda run=run: gh(
                    "repos/{0}/actions/runs/{1}/jobs?per_page=100".format(repo, run["id"])).get("jobs") or [], [])
                ev[key] = [{"name": j["name"], "conclusion": j.get("conclusion") or "other"} for j in jobs]
                if key == "jobs_bad":
                    ev["annotations"], ev["errors"] = failure_annotations(jobs)
        # A feature that has failed for weeks may fail for another reason now:
        # what the newest failing run says is what a fix has to answer.
        # Only a run after the last good one: an older failure was fixed.
        newest = next((r for r in bad if r["conclusion"] not in ("skipped", "cancelled")
                       and (good is None or started_of(r) > started_of(good))), None)
        if newest and first_bad and newest["id"] != first_bad["id"]:
            ev["newest_bad"] = _run_ref(newest)
            jobs = attempt("jobs of run {0}".format(newest["id"]), lambda: gh(
                "repos/{0}/actions/runs/{1}/jobs?per_page=100".format(repo, newest["id"])).get("jobs") or [], [])
            ev["newest_annotations"], ev["newest_errors"] = failure_annotations(
                [j for j in jobs if j.get("conclusion") not in ("success", "skipped")])
        commits_since = (ev.get("last_good") or {}).get("start")
        commits_until = (ev.get("first_bad") or {}).get("start")
    else:
        # "Not running" is judged on the newest run whatever its conclusion.
        ev_run = qualifying[0] if qualifying and state != "not running" else (runs[0] if runs else None)
        if ev_run:
            ev["last_run"] = _run_ref(ev_run)
            commits_since = ev["last_run"]["start"]
        if state in ("not running", "stale") and not unread:
            ev["missed_cadence"] = "no run since {0}".format((ev.get("last_run") or {}).get("start", "the window"))
            if state == "stale" and ev_run and not (good_at and parse_time(started_of(ev_run)) <= parse_time(good_at)):
                # Green, but after the last good build: it ran and built nothing.
                ev["missed_cadence"] = "the newest run, of {0}, finished without building the report".format(
                    ev["last_run"]["start"])
        if state == "quiet":
            ev["last_signal"] = due.get("last_signal") or "see the feature health report"
            ev["runs"] = [_run_ref(r) for r in runs[:5]]
            # Commits since the last output signal, not since the last run: a
            # loop that ran green for days without output broke earlier (FR-004).
            day = re.search(r"\d{4}-\d\d-\d\d", ev["last_signal"])
            if day:
                commits_since = day.group(0) + "T00:00:00Z"
            elif runs:
                commits_since = min(r.get("run_started_at") or r["created_at"] for r in runs)
        if state == "unreadable":
            ev["reason"] = due.get("reason_text") or "not recorded"
            ev["last_readable_build"] = due.get("last_readable_build") or "not known"
        commits_until = None
    if commits_since:
        path = "repos/{0}/commits?sha={1}&since={2}&per_page=100".format(repo, default_branch, commits_since)
        if commits_until:
            path += "&until={0}".format(commits_until)
        if state in ("quiet", "not running"):
            # Only commits to the feature's own workflow or script files (FR-004).
            own_files = [".github/workflows/" + w for w in workflows] + workflow_scripts(workflows)

            def own_commits():
                seen, merged = set(), []
                for f in own_files:
                    for c in list_pages(gh, path + "&path=" + f):
                        if c["sha"] not in seen:
                            seen.add(c["sha"])
                            merged.append(c)
                return merged
            got = attempt("commits", own_commits, [])
        else:
            got = attempt("commits", lambda: list_pages(gh, path), [])
        ev["commits"] = [{"sha": c["sha"], "url": c["html_url"],
                          "subject": (c["commit"]["message"].splitlines() or [""])[0]} for c in got]
    own = entry.get("records")
    ev["own_records"] = []
    if own:
        def own_comments():
            issues = list_pages(gh, "repos/{0}/issues?state=open&labels=disposition:tracking".format(repo))
            num = next((i["number"] for i in issues if (i.get("title") or "").startswith(own["issue_title"])), None)
            if num is None:
                raise RuntimeError("no open {0} issue".format(own["issue_title"]))
            return list_pages(gh, "repos/{0}/issues/{1}/comments".format(repo, num))
        got = attempt("own records", own_comments, [])
        pat = re.compile(own["marker"])
        ev["own_records"] = [{"label": (c.get("body") or "").splitlines()[0][:100], "url": c["html_url"]}
                             for c in got if pat.search(c.get("body") or "")][-5:]
    stems = {os.path.splitext(w)[0] for w in workflows}
    prs = attempt("open pull requests", lambda: list_pages(gh, "repos/{0}/pulls?state=open".format(repo)), [])
    ev["open_prs"] = [{"number": p["number"], "url": p["html_url"], "title": p["title"]} for p in prs
                      if any(s in (p["title"] or "") or s in p["head"]["ref"] for s in stems)]
    ev["links"] = link_set(ev)
    return ev


def metrics_branch():
    return os.environ.get("METRICS_BRANCH") or "metrics"


def read_file_from_branch(gh, repo, path, branch):
    """The text of `path` on `branch`, None when it does not exist (404)."""
    try:
        got = gh("repos/{0}/contents/{1}?ref={2}".format(repo, path, branch))
    except RuntimeError as exc:
        if "404" in str(exc) or "Not Found" in str(exc):
            return None, None
        raise
    return base64.b64decode(got["content"]).decode("utf-8"), got["sha"]


def board_status_issue(gh, repo):
    for i in list_pages(gh, "repos/{0}/issues?state=open&labels=disposition:tracking".format(repo)):
        if (i.get("title") or "").startswith("Board status"):
            return i
    raise RuntimeError("no open Board status issue")


class GhIo:
    """The writes of FR-010, each through `gh`."""

    def __init__(self, repo, gh, board, branch):
        self.repo, self.gh, self.board, self.branch = repo, gh, board, branch
        self._sha = None

    def posted_markers(self):
        got = list_pages(self.gh, "repos/{0}/issues/{1}/comments".format(self.repo, self.board["number"]))
        out = {}
        for c in got:
            for body in trusted_bodies([c]):
                for m in re.findall(r"<!-- ({0}:[^>]+?) -->".format(RECORD_MARKER), body):
                    out.setdefault(m, c.get("html_url"))
        return out

    def post_comment(self, body):
        return self.gh("repos/{0}/issues/{1}/comments".format(self.repo, self.board["number"]), "POST",
                       {"body": body})["html_url"]

    def patch_comment(self, url, body):
        cid = url.rsplit("-", 1)[-1]
        self.gh("repos/{0}/issues/comments/{1}".format(self.repo, cid), "PATCH", {"body": body})

    def add_backlog(self, line):
        r = subprocess.run([sys.executable, os.path.join(HERE, "board_backlog_edit.py"), "--help"],
                           capture_output=True, text=True)
        if r.returncode != 0:
            return "board_backlog_edit.py unavailable"
        return self._backlog_edit(line)

    def _backlog_edit(self, line):
        # The one home of the lookup: exactly one open issue, written by a
        # maintainer or the App (board_backlog_lines.resolve_backlog).
        import board_backlog_lines as bbl
        tracking = [dict(i, author=(i.get("user") or {}).get("login"))
                    for i in list_pages(self.gh, "repos/{0}/issues?state=open&labels=disposition:tracking"
                                        .format(self.repo))
                    if "pull_request" not in i]
        issue, reason = bbl.resolve_backlog(tracking, os.environ.get("BOT_LOGIN") or "")
        if issue is None:
            return reason
        import board_backlog_edit as bbe
        try:
            result = bbe.edit(issue, lambda body: body.rstrip("\n") + "\n" + line + "\n",
                              lambda body: line in body, fetch=bbe.gh_fetch, write=bbe.gh_write)
        except Exception as exc:  # noqa: BLE001 -- named in the record, never fails it
            return str(exc).splitlines()[0] if str(exc) else "write failed"
        # edit() reports a refused or lost write by its return, not by raising
        # (FR-009): anything but APPLIED is named, never shown as filed.
        return None if result == bbe.APPLIED else "the backlog edit returned {0}".format(result)

    def save_episodes(self, episodes):
        text, sha = read_file_from_branch(self.gh, self.repo, EPISODES_FILE, self.branch)
        fields = {"message": "diagnosis: update episode record", "branch": self.branch,
                  "content": base64.b64encode(dump_episodes(episodes).encode()).decode()}
        if sha:
            fields["sha"] = sha
        self.gh("repos/{0}/contents/{1}".format(self.repo, EPISODES_FILE), "PUT", fields)


def read_reports(gh, repo, limit=2):
    """The newest `limit` feature-health reports that exist, from the
    `feature-health-section` artifact of successful scheduled runs."""
    runs = gh("repos/{0}/actions/workflows/wing-commander-feature-health.yml/runs?status=success&per_page=10".format(repo))
    out = []
    for run in runs.get("workflow_runs") or []:
        arts = gh("repos/{0}/actions/runs/{1}/artifacts".format(repo, run["id"])).get("artifacts") or []
        art = next((a for a in arts if a["name"] == "feature-health-section" and not a.get("expired")), None)
        if not art:
            if not out:
                raise RuntimeError("the newest successful run {0} has no readable report artifact".format(run["id"]))
            break  # a gap: an older run must not stand in as a consecutive build
        r = subprocess.run(["gh", "api", "repos/{0}/actions/artifacts/{1}/zip".format(repo, art["id"])],
                           capture_output=True)
        if r.returncode != 0:
            # An incomplete read must not let an older run stand in for a newer one.
            raise RuntimeError("could not download the report artifact of run {0}".format(run["id"]))
        import io
        import zipfile
        try:
            with zipfile.ZipFile(io.BytesIO(r.stdout)) as z:
                report = parse_report(z.read(z.namelist()[0]).decode("utf-8"))
        except (zipfile.BadZipFile, UnicodeDecodeError, IndexError) as exc:
            raise RuntimeError("unreadable report artifact of run {0}: {1}".format(run["id"], exc))
        if report is None:
            if not out:
                raise RuntimeError("the newest successful run {0} has no readable report".format(run["id"]))
            break  # a gap: an older run must not stand in as a consecutive build
        if report["date"] not in {r["date"] for r in out}:
            out.append(report)  # runs come newest first: the first of a day is its newest
        if len(out) >= limit:
            break
    return out


def read_builders(gh, repo, environ, snapshots=None):
    """Each builder's last good build, from the Board status reading
    (section_snapshot: the run's build step succeeded, and for the merge
    evidence audit only the daily audit's titles count), never from the newest
    green run: hourly verdict runs are green without building the audit
    (FR-012). `snapshots` maps a builder file to a snapshot, for the gate."""
    if snapshots is None:
        switches = {"feature_health_paused": environ.get("FEATURE_HEALTH_PAUSED"),
                    "proof_list_paused": environ.get("PROOF_LIST_PAUSED"),
                    "merge_evidence_paused": environ.get("MERGE_EVIDENCE_PAUSED")}
        snapshots = {
            "wing-commander-feature-health.yml": wc_board_status.feature_health_snapshot(repo, switches),
            "wing-commander-proof-list.yml": wc_board_status.proof_list_snapshot(repo, switches),
            "wing-commander-merge-evidence.yml": wc_board_status.merge_evidence_snapshot(repo, switches)}
    readings = {}
    for file, (_feature, switch) in BUILDERS.items():
        on = switch_on(environ.get(switch[len("WING_COMMANDER_"):]))
        snap = snapshots.get(file) or {}
        last = str(snap.get("last_good_at") or "")
        if re.match(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d", last):
            readings[file] = {"last_good": last, "kill_switch": on}
        elif last == "never" or last.startswith("not found"):
            readings[file] = {"last_good": None, "kill_switch": on}
        # "unknown": the history could not be read; not said to be stale.
    return readings


def _write_json(path, data):
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=1, sort_keys=True)
        fh.write("\n")


def _read_json(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def _args(argv):
    return dict(zip(argv[2::2], argv[3::2]))


def utcnow():
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0, tzinfo=None)


def cmd_due(a, repo, environ):
    now = utcnow()
    paused = switch_on(environ.get("FEATURE_DIAGNOSIS_PAUSED"))
    fresh = environ.get("FRESH_EPISODE_RECORD") == "true" and environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch"
    board = board_status_issue(gh_json, repo)
    comments = []
    try:
        comments = list_pages(gh_json, "repos/{0}/issues/{1}/comments".format(repo, board["number"]))
        comments = [{"body": b, "user": {"login": "trusted[bot]"}} for b in trusted_bodies(comments)]
        markers = "some" if any("<!-- {0}:".format(RECORD_MARKER) in (c.get("body") or "") for c in comments) else "none"
    except RuntimeError:
        markers = "unreadable"
    raw, _sha = None, None
    try:
        raw, _sha = read_file_from_branch(gh_json, repo, EPISODES_FILE, metrics_branch())
    except RuntimeError:
        markers = "unreadable"
    try:
        reports = read_reports(gh_json, repo)
    except RuntimeError:
        reports = []
    stale = stale_features(read_builders(gh_json, repo, environ), now)
    plan = plan_run(raw, markers, reports, set(stale), paused, fresh,
                    last_good_run=(reports[0]["date"] if reports else None),
                    today=now.strftime("%Y-%m-%d"))
    enrich_due(plan["due"], sorted((r for r in reports if r), key=lambda r: r["date"], reverse=True))
    for d in plan["due"]:
        if d.get("state") == "stale" and stale.get(d["feature"]):
            d["last_good_at"] = stale[d["feature"]]
    plan["agent_features"] = pick(plan["due"])
    plan["agent_may_run"] = bool(plan["due"]) and not plan["paused"]
    if plan["agent_may_run"]:
        plan["agent_may_run"] = agent_day("ok" if markers != "unreadable" else "unreadable",
                                          [c.get("body") for c in comments] if markers != "unreadable" else [],
                                          now.strftime("%Y-%m-%d"))
    _write_json(a["--out"], plan)
    print("diagnosis: {0} due, skip={1}, paused={2}".format(len(plan["due"]), bool(plan["skip"]), plan["paused"]))
    return 0


def cmd_gather(a, repo, environ):
    plan = _read_json(a["--due"])
    registry = {e["name"]: e for e in _read_json(os.path.join(HERE, "feature-health-registry.json"))}
    evidence = {}
    for d in plan["due"]:
        evidence[d["feature"]] = gather_one(registry[d["feature"]], d, repo, utcnow(), gh_json)
    _write_json(a["--out"], evidence)
    print("diagnosis: gathered {0} feature(s)".format(len(evidence)))
    return 0


def cmd_validate(a, repo, environ):
    plan = _read_json(a["--due"])
    evidence = _read_json(a["--evidence"])
    names = plan.get("agent_features") or []
    try:
        with open(a["--agent"], encoding="utf-8") as fh:
            raw = fh.read()
    except OSError:
        raw = ""
    valid, bad = validate_agent(raw, names, {n: e.get("links", []) for n, e in evidence.items()})
    if not plan.get("agent_may_run"):
        valid, bad = {}, {}  # the agent step did not run: the daily limit says why
    elif not raw:
        bad = {n: "failed" for n in names}
    _write_json(a["--out"], {"valid": valid, "invalid": bad})
    print("diagnosis: {0} cause(s) kept, {1} dropped".format(len(valid), len(bad)))
    return 0


def cmd_post(a, repo, environ):
    plan = _read_json(a["--due"])
    if plan.get("paused") or (plan.get("skip") and not plan.get("due")) or plan.get("episodes") is None:
        _write_json(a["--status"], status_block(plan.get("episodes"), plan, [], built_at=utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")))
        return 0
    evidence = _read_json(a["--evidence"]) if os.path.exists(a["--evidence"]) else {}
    agent = _read_json(a["--agent"]) if os.path.exists(a["--agent"]) else {"valid": {}, "invalid": {}}
    covered = set(plan.get("agent_features") or [])
    limit = {d["feature"] for d in plan["due"] if d["feature"] not in covered}
    io = GhIo(repo, gh_json, board_status_issue(gh_json, repo), metrics_branch())
    episodes = plan["episodes"]
    failures = []
    no_cause = post_records(plan["due"], evidence, agent, environ.get("GITHUB_REPOSITORY_OWNER", "owner"),
                            io, episodes, limit, agent_ran=bool(plan.get("agent_may_run")) and os.path.exists(a["--agent"]), failures=failures)
    _write_json(a["--status"], status_block(episodes, plan, no_cause, built_at=utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")))
    for f in failures:
        print("::error::diagnosis: {0}".format(f))
    return 1 if failures else 0


def cmd_stale_check(a, repo, environ):
    paused = switch_on(environ.get("BOARD_STATUS_PAUSED"))
    board = board_status_issue(gh_json, repo)
    roadmap = next((i for i in list_pages(gh_json, "repos/{0}/issues?state=open&labels=disposition:tracking".format(repo))
                    if (i.get("title") or "").startswith("Roadmap")), None)
    if roadmap is None:
        print("::warning::diagnosis: no open Roadmap issue; the staleness check wrote nothing")
        return 0
    comments = trusted_bodies(list_pages(gh_json, "repos/{0}/issues/{1}/comments".format(repo, roadmap["number"])))
    for body in stale_check_plan(board.get("body"), comments, utcnow(), paused):
        gh_json("repos/{0}/issues/{1}/comments".format(repo, roadmap["number"]), "POST", {"body": body})
    return 0


def cmd_claim(a, repo, environ):
    """Post the agent-day proof before the agent starts (FR-008)."""
    board = board_status_issue(gh_json, repo)
    today = utcnow().strftime("%Y-%m-%d")
    comments = trusted_bodies(list_pages(gh_json, "repos/{0}/issues/{1}/comments".format(repo, board["number"])))
    if not agent_day("ok", comments, today):
        raise SystemExit("diagnosis: an agent invocation already started on {0}".format(today))
    gh_json("repos/{0}/issues/{1}/comments".format(repo, board["number"]), "POST",
            {"body": "<!-- {0}:{1} -->\nFeature diagnosis agent step started for {1} UTC.".format(AGENT_DAY_MARKER, today)})
    return 0


COMMANDS = {"claim-agent-day": cmd_claim, "due": cmd_due, "gather": cmd_gather, "validate-agent": cmd_validate,
            "post": cmd_post, "stale-check": cmd_stale_check}


def main(argv):
    if len(argv) < 2 or argv[1] not in COMMANDS:
        sys.stderr.write(__doc__)
        return 2
    return COMMANDS[argv[1]](_args(argv), os.environ.get("GITHUB_REPOSITORY", ""), os.environ)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
